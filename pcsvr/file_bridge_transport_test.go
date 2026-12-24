package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"testing/synctest"
	"time"

	"github.com/pkg/sftp"
	"golang.org/x/crypto/ssh"
)

func TestBridgeMountedTransfer(t *testing.T) {
	t.Setenv("TIINY_DATA_DIR", t.TempDir())
	shared := t.TempDir()
	must := func(err error) {
		t.Helper()
		if err != nil {
			t.Fatal(err)
		}
	}
	must(os.WriteFile(filepath.Join(shared, "hello.txt"), []byte("from Linux"), 0600))
	must(os.Mkdir(filepath.Join(shared, ".ssh"), 0700))
	must(os.Symlink("/etc", filepath.Join(shared, "elsewhere")))
	must(os.Link(filepath.Join(shared, "hello.txt"), filepath.Join(shared, "linked")))
	must(os.Rename(filepath.Join(shared, "hello.txt"), filepath.Join(shared, "link-source")))
	must(os.WriteFile(filepath.Join(shared, "hello.txt"), []byte("from Linux"), 0600))
	const status = `{"schema_version":3,"status":"ok","error_code":0,"msg":"","connection_state":"connecting","box_runtime_id":"fixture-runtime","status_seq":1,"report":{"connection":{"state":"connecting","retry":{"used":0,"max":5,"next_retry_at":null}},"fuse":{"state":"mounting","mount_path":"/mnt","retry_count":0,"next_retry_at":null},"config":{"state":"pending","applied_revision":null},"audit":{"state":"healthy","write_failures":0},"last_error":null},"box":{"device_id":"fixture","serial_number":"serial","device_name":"Fixture","target_uid":1000,"target_gid":1000}}`
	const key = "Bearer fixture"
	address := make(chan string, 1)
	box := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != key || r.Host != deviceServiceHosts["managed-compose"] {
			t.Error("incorrect management headers")
			return
		}
		switch r.URL.Path {
		case "/file_bridge/status":
			io.WriteString(w, status)
		case "/file_bridge/connect":
			var body struct {
				Schema int `json:"schema_version"`
				PC     struct {
					SSH struct {
						IPv4, IPv6 string
						Port       int
					}
				}
			}
			if json.NewDecoder(r.Body).Decode(&body) != nil || body.Schema != 3 || body.PC.SSH.IPv4 != "127.0.0.1" || body.PC.SSH.IPv6 != "" || r.Method != "POST" {
				t.Error("bad connect envelope")
				return
			}
			address <- net.JoinHostPort(body.PC.SSH.IPv4, strconv.Itoa(body.PC.SSH.Port))
			reply := decodeBridgeObject([]byte(status))
			delete(reply, "report")
			delete(reply, "status_seq")
			delete(reply, "box_runtime_id")
			json.NewEncoder(w).Encode(reply)
		case "/file_bridge/disconnect":
			io.WriteString(w, strings.Replace(status, `"connection_state":"connecting"`, `"connection_state":"idle"`, 1))
		default:
			t.Error("unexpected management request")
		}
	}))
	box.Listener.Close()
	var err error
	box.Listener, err = net.Listen("tcp4", "127.0.0.2:0")
	must(err)
	box.Start()
	defer box.Close()
	s := newState(config{DeviceTTL: time.Minute})
	s.observe(&device{DeviceID: "fixture", IPv4Addresses: []ipOnIface{{Address: "127.0.0.2"}}})
	local := httptest.NewServer(serviceMux(s, box.Listener.Addr().(*net.TCPAddr).Port))
	defer local.Close()
	add := workspaceCall(t, local, "POST", "add_workspace", fmt.Sprintf(`{"local_path":%q,"mode":"ro","name":"Transfer"}`, shared), key)
	ws := add["workspace"].(map[string]any)
	id := ws["workspace_id"].(string)
	done := make(chan map[string]any, 1)
	go func() { done <- workspaceCall(t, local, "POST", "connect", "{}", key) }()
	var addr string
	select {
	case addr = <-address:
	case res := <-done:
		t.Fatal(res)
	case <-time.After(time.Second * 3):
		t.Fatal("missing management connect")
	}
	defer func() {
		if a := s.bridge.attempt.Load(); a != nil {
			a.cancel(errBridgeDisconnected)
			<-a.ended
		}
	}()
	host, err := ssh.NewPublicKey(s.bridge.hostKey.Public())
	must(err)
	dialer := net.Dialer{LocalAddr: &net.TCPAddr{IP: net.ParseIP("127.0.0.2")}}
	connectSSH := func() *ssh.Client {
		t.Helper()
		c, err := dialer.DialContext(t.Context(), "tcp", addr)
		must(err)
		conn, chs, reqs, err := ssh.NewClientConn(c, addr, &ssh.ClientConfig{User: "pc-bridge", Auth: []ssh.AuthMethod{ssh.Password("fixture")}, HostKeyCallback: ssh.FixedHostKey(host)})
		must(err)
		return ssh.NewClient(conn, chs, reqs)
	}
	client := connectSSH()
	defer client.Close()
	// The physical device opens SFTP before starting the event stream.
	ft, err := sftp.NewClient(client)
	must(err)
	defer ft.Close()
	// Some clients inspect the mount before starting the event subsystem.
	early := make(chan error, 1)
	go func() {
		f, err := ft.Open(bridgeManifestPath)
		if err == nil {
			defer f.Close()
			var manifest workspaceDocument
			err = json.NewDecoder(f).Decode(&manifest)
			if err == nil && (manifest.Revision.BoxVersion != "" || len(manifest.Workspaces) != 1 || manifest.Workspaces[0].ID != id) {
				err = errors.New("wrong pre-greeting workspace manifest")
			}
		}
		if err == nil {
			f, err = ft.Create("/" + id + "/denied-before-hello")
			if err == nil {
				f.Close()
				err = errors.New("wrote to read-only workspace")
			} else if errors.Is(err, os.ErrPermission) {
				err = nil
			}
		}
		early <- err
	}()
	select {
	case err := <-early:
		must(err)
	case <-time.After(3 * time.Second):
		t.Fatal("SFTP waited for the event greeting")
	}
	subscribe := func(client *ssh.Client) (*ssh.Session, io.WriteCloser, io.Reader, bridgeFields) {
		t.Helper()
		session, err := client.NewSession()
		must(err)
		in, err := session.StdinPipe()
		must(err)
		out, err := session.StdoutPipe()
		must(err)
		must(session.RequestSubsystem("file-bridge-events"))
		must(writeBridgeFrame(in, map[string]any{"schema_version": 3, "type": "hello", "box_service_version": "fixture-3", "box_runtime_id": "fixture-runtime"}))
		sub, err := readBridgeFrame(out)
		must(err)
		update, err := readBridgeFrame(out)
		must(err)
		if sub["type"] != "subscribed" || update["type"] != "workspaces_updated" {
			t.Fatal(sub, update)
		}
		return session, in, out, update
	}
	session, in, out, update := subscribe(client)
	if !update.object("revision").integer("sequence", 0, 0) {
		t.Fatal(update)
	}
	manifest := func() []byte {
		f, err := ft.Open(bridgeManifestPath)
		must(err)
		defer f.Close()
		b, err := io.ReadAll(f)
		must(err)
		return b
	}
	if raw := manifest(); bytes.Contains(raw, []byte(shared)) || !bytes.Contains(raw, []byte(id)) {
		t.Fatal("incorrect public manifest")
	}
	assertReady := func(want bool) {
		t.Helper()
		if got := s.bridge.status()["ready"]; got != want {
			t.Fatalf("ready=%v, want %v", got, want)
		}
	}
	assertReady(false)
	ack := func(update bridgeFields, seq int) {
		must(writeBridgeFrame(in, map[string]any{"type": "workspaces_ack", "schema_version": 3, "status": "ok", "revision": update["revision"], "error_code": 0, "msg": ""}))
		report := decodeBridgeObject([]byte(status)).object("report")
		report.object("connection")["state"] = "connected"
		report.object("fuse")["state"] = "mount_ready"
		report.object("config")["state"] = "applied"
		report.object("config")["applied_revision"] = update["revision"]
		must(writeBridgeFrame(in, map[string]any{"type": "bridge_status", "schema_version": 3, "box_runtime_id": "fixture-runtime", "status_seq": seq, "report": report}))
	}
	ack(update, 2)
	select {
	case res := <-done:
		if res["status"] != "ok" || res["connection_state"] != "connected" {
			t.Fatal(res)
		}
	case <-time.After(3 * time.Second):
		t.Fatal("mount remained pending")
	}
	assertReady(true)
	space, err := ft.StatVFS("/" + id)
	must(err)
	if space.TotalSpace() == 0 || space.Flag&1 == 0 {
		t.Fatal("invalid read-only filesystem capacity", space)
	}
	names, err := ft.ReadDir("/" + id)
	must(err)
	if len(names) != 1 || names[0].Name() != "hello.txt" {
		t.Fatal(names)
	}
	owner := names[0].Sys().(*sftp.FileStat)
	if owner.UID != 1000 || owner.GID != 1000 || names[0].Mode().Perm() != 0444 {
		t.Fatal("wrong device file ownership", owner)
	}
	f, err := ft.Open("/" + id + "/hello.txt")
	must(err)
	defer f.Close()
	data, err := io.ReadAll(f)
	must(err)
	if string(data) != "from Linux" {
		t.Fatal(string(data))
	}
	if f, err := ft.Create("/" + id + "/denied"); err == nil {
		f.Close()
		t.Fatal("read-only upload succeeded")
	}
	for _, name := range []string{"elsewhere/passwd", ".ssh", "linked"} {
		if _, err := ft.Stat("/" + id + "/" + name); err == nil {
			t.Fatal("exposed", name)
		}
	}
	edit := func(fields string) {
		res := workspaceCall(t, local, "POST", "update_workspace", fmt.Sprintf(`{"workspace_id":%q,%s}`, id, fields), key)
		if res["status"] != "ok" {
			t.Fatal(res)
		}
	}
	edit(`"mode":"rw"`)
	update, err = readBridgeFrame(out)
	must(err)
	ack(update, 3)
	dirs, err := ft.ReadDir("/")
	must(err)
	for _, d := range dirs {
		if d.Name() == id && d.Mode().Perm() != 0755 {
			t.Fatal("incorrect writable directory mode", d.Mode())
		}
	}
	upload, err := ft.Create("/" + id + "/new.txt")
	must(err)
	_, err = upload.Write([]byte("from box"))
	must(err)
	got, err := os.ReadFile(filepath.Join(shared, "new.txt"))
	must(err)
	if string(got) != "from box" {
		t.Fatal(string(got))
	}
	// Drop the event channel during an open transfer, leaving the old SFTP channel open.
	must(session.Close())
	waitFor := func(check func() bool) {
		t.Helper()
		limit := time.Now().Add(4 * time.Second)
		for !check() {
			if time.Now().After(limit) {
				t.Fatal("unexpected bridge state", s.bridge.status())
			}
			time.Sleep(5 * time.Millisecond)
		}
	}
	waitFor(func() bool {
		status := s.bridge.status()
		local := status["local"].(map[string]any)
		conn := local["connection"].(map[string]string)
		return status["ready"] == false && conn["state"] == "connecting" && conn["ssh_state"] == "disconnected" && local["config"].(map[string]any)["ack_state"] == "pending"
	})
	if _, err = upload.WriteAt([]byte("stale"), 0); err == nil {
		t.Fatal("old transfer survived the transport interruption")
	}
	edit(`"name":"Recovered transfer"`)
	client = connectSSH()
	defer client.Close()
	ft, err = sftp.NewClient(client)
	must(err)
	defer ft.Close()
	session, in, out, update = subscribe(client)
	if !update.object("revision").integer("sequence", 2, 2) || !bytes.Contains(manifest(), []byte("Recovered transfer")) {
		t.Fatal("wrong recovery revision", update)
	}
	assertReady(false)
	ack(update, 4)
	waitFor(func() bool { return s.bridge.status()["ready"] == true })
	upload, err = ft.OpenFile("/"+id+"/new.txt", os.O_WRONLY)
	must(err)
	_, err = upload.WriteAt([]byte(" resumed"), 8)
	must(err)
	got, err = os.ReadFile(filepath.Join(shared, "new.txt"))
	must(err)
	if string(got) != "from box resumed" {
		t.Fatalf("resumed contents %q", got)
	}
	must(ft.Truncate("/"+id+"/new.txt", 4))
	must(ft.Chmod("/"+id+"/new.txt", 0640))
	when := time.Unix(123456, 0)
	must(ft.Chtimes("/"+id+"/new.txt", when, when))
	fi, err := os.Stat(filepath.Join(shared, "new.txt"))
	must(err)
	if fi.Size() != 4 || fi.Mode().Perm() != 0640 || !fi.ModTime().Equal(when) {
		t.Fatal("wrong SFTP file attributes", fi)
	}
	must(os.Rename(filepath.Join(shared, "new.txt"), filepath.Join(shared, "moved")))
	if _, err := upload.Write([]byte("past rename")); err == nil {
		t.Fatal("renamed file stayed writable")
	}
	must(os.Rename(filepath.Join(shared, "moved"), filepath.Join(shared, "new.txt")))
	temp, err := ft.Create("/" + id + "/temp")
	must(err)
	_, err = temp.Write([]byte("replacement"))
	must(err)
	must(temp.Close())
	if err := ft.Rename("/"+id+"/temp", "/"+id+"/new.txt"); err == nil {
		t.Fatal("ordinary rename overwrote an existing file")
	}
	must(ft.PosixRename("/"+id+"/temp", "/"+id+"/new.txt"))
	got, err = os.ReadFile(filepath.Join(shared, "new.txt"))
	must(err)
	if string(got) != "replacement" {
		t.Fatal("atomic replacement failed")
	}
	must(upload.Close())
	upload, err = ft.OpenFile("/"+id+"/new.txt", os.O_WRONLY)
	must(err)
	reader, err := ft.Open("/" + id + "/hello.txt")
	must(err)
	defer reader.Close()
	edit(`"enabled":false`)
	assertReady(false)
	if _, err := upload.Write([]byte("after disable")); err == nil {
		t.Fatal("revoked writer still writable")
	}
	upload.Close()
	if _, err := reader.ReadAt(make([]byte, 1), 0); err == nil {
		t.Fatal("revoked reader still readable")
	}
	select {
	case <-address:
		t.Fatal("reconnection sent a second management connect")
	default:
	}
	res := workspaceCall(t, local, "POST", "disconnect", "{}", key)
	if res["status"] != "ok" {
		t.Fatal(res)
	}
	ctx, cancel := context.WithTimeout(t.Context(), time.Second)
	defer cancel()
	if c, err := dialer.DialContext(ctx, "tcp", addr); err == nil {
		c.Close()
		t.Fatal("disconnected listener still open")
	}
	raw, err := os.ReadFile(filepath.Join(os.Getenv("TIINY_DATA_DIR"), "audit", auditFilename))
	must(err)
	if bytes.Contains(raw, []byte(shared)) || bytes.Contains(raw, []byte("hello.txt")) || bytes.Contains(raw, []byte("denied-before-hello")) {
		t.Fatal("audit log contains a filename or local path")
	}
	wantRead := fmt.Sprintf("%x", sha256.Sum256([]byte("/"+id+"/hello.txt")))
	wantDenied := fmt.Sprintf("%x", sha256.Sum256([]byte("/"+id+"/denied-before-hello")))
	var read, denied bool
	for _, line := range bytes.Split(bytes.TrimSpace(raw), []byte{'\n'}) {
		var e auditEntry
		must(json.Unmarshal(line, &e))
		if e.Operation == "read" && e.Fields["virtual_path_sha256"] == wantRead && e.Fields["bytes"] == float64(len("from Linux")) && e.Fields["result"] == "success" {
			read = e.Fields["workspace_id"] == id && e.Fields["device_id"] == "fixture" && e.Fields["session_id"] != ""
		}
		if e.Operation == "open" && e.Fields["virtual_path_sha256"] == wantDenied && e.Fields["result"] == "denied" && e.Fields["error_code"] == float64(3) {
			denied = true
		}
	}
	if !read || !denied {
		t.Fatalf("missing transfer audit: read %t, denied %t", read, denied)
	}

}

func TestBridgeOutboundConnection(t *testing.T) {
	const key = "Bearer fixture"
	for _, tc := range []struct {
		name, transport, want string
	}{
		{"connects", `{"mode":"pc_outbound","port":%d}`, "SSH connection closed; connect again explicitly"},
		{"disconnects", `{"mode":"pc_outbound","port":%d}`, ""},
		{"no transport", `null`, "box did not provide an outbound data transport"},
		{"invalid port", `{"mode":"pc_outbound","port":65536}`, "box returned an invalid outbound data port"},
		{"refused", `{"mode":"pc_outbound","port":%d}`, "data transport could not start"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Setenv("TIINY_DATA_DIR", t.TempDir())
			must := func(err error) {
				t.Helper()
				if err != nil {
					t.Fatal(err)
				}
			}
			const status = `{"schema_version":3,"status":"ok","error_code":0,"msg":"","connection_state":"connecting","box_runtime_id":"fixture-runtime","status_seq":1,"transport":%s,"report":{"connection":{"state":"connecting","retry":{"used":0,"max":5,"next_retry_at":null}},"fuse":{"state":"mounting","mount_path":"/mnt","retry_count":0,"next_retry_at":null},"config":{"state":"pending","applied_revision":null},"audit":{"state":"healthy","write_failures":0},"last_error":null},"box":{"device_id":"fixture","serial_number":"serial","device_name":"Fixture","target_uid":1000,"target_gid":1000}}`
			// Reserve a port, then open it only after the PC has been told to dial.
			reserved, err := net.Listen("tcp4", "127.0.0.2:0")
			must(err)
			data := reserved.Addr().String()
			must(reserved.Close())
			transport := tc.transport
			if strings.Contains(transport, "%d") {
				transport = fmt.Sprintf(transport, reserved.Addr().(*net.TCPAddr).Port)
			}
			var client net.Conn
			accepted := make(chan error, 1)
			var closeData func()
			box := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				switch r.URL.Path {
				case "/file_bridge/status":
					fmt.Fprintf(w, status, `{"mode":"pc_outbound"}`)
				case "/file_bridge/connect":
					var body struct {
						Transport string
						PC        struct{ SSH struct{ Port int } }
					}
					if json.NewDecoder(r.Body).Decode(&body) != nil || body.Transport != "pc_outbound" || body.PC.SSH.Port != 60023 {
						t.Error("bad outbound connect request", body)
					}
					fmt.Fprintf(w, status, transport)
					if tc.name != "connects" && tc.name != "disconnects" {
						return
					}
					go func() {
						time.Sleep(150 * time.Millisecond)
						l, err := net.Listen("tcp4", data)
						if err == nil {
							client, err = l.Accept()
							l.Close()
						}
						accepted <- err
					}()
				case "/file_bridge/disconnect":
					// Firmware closes the data connection before it answers.
					closeData()
					time.Sleep(50 * time.Millisecond)
					io.WriteString(w, strings.Replace(fmt.Sprintf(status, "null"), `"connecting","box`, `"idle","box`, 1))
				}
			}))
			box.Listener.Close()
			box.Listener, err = net.Listen("tcp4", "127.0.0.2:0")
			must(err)
			box.Start()
			defer box.Close()
			s := newState(config{DeviceTTL: time.Minute})
			s.observe(&device{DeviceID: "fixture", IPv4Addresses: []ipOnIface{{Address: "127.0.0.2"}}})
			local := httptest.NewServer(serviceMux(s, box.Listener.Addr().(*net.TCPAddr).Port))
			defer local.Close()
			done := make(chan map[string]any, 1)
			go func() { done <- workspaceCall(t, local, "POST", "connect", "{}", key) }()
			lastError := func() string {
				s.bridge.mu.Lock()
				defer s.bridge.mu.Unlock()
				message, _ := s.bridge.lastConnectionError["msg"].(string)
				return message
			}
			if tc.name != "connects" && tc.name != "disconnects" {
				select {
				case res := <-done:
					if res["status"] == "ok" || lastError() != tc.want {
						t.Fatal(res, lastError())
					}
				case <-time.After(8 * time.Second):
					t.Fatal("connect did not fail")
				}
				return
			}
			select {
			case err := <-accepted:
				must(err)
			case <-time.After(3 * time.Second):
				t.Fatal("PC did not open the data connection")
			}
			if ip := client.RemoteAddr().(*net.TCPAddr).IP.String(); ip != "127.0.0.1" {
				t.Fatal("data connection left the management route", ip)
			}
			attempt := s.bridge.attempt.Load()
			host, err := ssh.NewPublicKey(s.bridge.hostKey.Public())
			must(err)
			conn, chans, reqs, err := ssh.NewClientConn(client, data, &ssh.ClientConfig{User: "pc-bridge", Auth: []ssh.AuthMethod{ssh.Password("fixture")}, HostKeyCallback: ssh.FixedHostKey(host)})
			must(err)
			remote := ssh.NewClient(conn, chans, reqs)
			closeData = func() { remote.Close() }
			session, err := remote.NewSession()
			must(err)
			in, err := session.StdinPipe()
			must(err)
			out, err := session.StdoutPipe()
			must(err)
			must(session.RequestSubsystem("file-bridge-events"))
			must(writeBridgeFrame(in, map[string]any{"schema_version": 3, "type": "hello", "box_service_version": "fixture-3", "box_runtime_id": "fixture-runtime"}))
			_, err = readBridgeFrame(out)
			must(err)
			update, err := readBridgeFrame(out)
			must(err)
			must(writeBridgeFrame(in, map[string]any{"type": "workspaces_ack", "schema_version": 3, "status": "ok", "revision": update["revision"], "error_code": 0, "msg": ""}))
			report := decodeBridgeObject([]byte(fmt.Sprintf(status, "null"))).object("report")
			report.object("connection")["state"] = "connected"
			report.object("fuse")["state"] = "mount_ready"
			report.object("config")["state"] = "applied"
			report.object("config")["applied_revision"] = update["revision"]
			must(writeBridgeFrame(in, map[string]any{"type": "bridge_status", "schema_version": 3, "box_runtime_id": "fixture-runtime", "status_seq": 2, "report": report}))
			select {
			case res := <-done:
				if res["status"] != "ok" || s.bridge.status()["listen_address"] != nil {
					t.Fatal(res, s.bridge.status()["listen_address"])
				}
			case <-time.After(3 * time.Second):
				t.Fatal("outbound mount remained pending")
			}
			if tc.name == "connects" {
				closeData()
			} else if res := workspaceCall(t, local, "POST", "disconnect", "{}", key); res["status"] != "ok" {
				t.Fatal(res)
			}
			select {
			case <-attempt.ended:
			case <-time.After(3 * time.Second):
				t.Fatal("attempt outlived its data connection")
			}
			if got := lastError(); got != tc.want {
				t.Fatalf("last error %q, want %q", got, tc.want)
			}
		})
	}
}

func TestBridgeRecoveryDeadline(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		ctx, cancel := context.WithCancelCause(t.Context())
		defer cancel(nil)
		mount := &bridgeMount{ssh: true, event: true, acked: true, ready: true, statusSeq: 8}
		tr := &bridgeTransport{ctx: ctx, b: &fileBridgeState{}, a: &bridgeAttempt{mount: mount, cancel: cancel}}
		tr.session = tr.newSession(bridgeFiles{})
		retired := tr.session
		start := time.Now()
		retired.retireLocked(io.EOF)
		if retired.view.ctx.Err() == nil || mount.recoverySeq != 8 || mount.ready || mount.acked || mount.ssh || tr.session == retired {
			t.Fatal("old session survived interruption")
		}
		time.Sleep(20 * time.Second)
		tr.session.retireLocked(io.ErrUnexpectedEOF)
		if mount.recoverUntil.Sub(start) != 30*time.Second {
			t.Fatal("repeated drop renewed the deadline")
		}
		if mount.recoveryExpired(time.Now()) || !mount.recoveryExpired(start.Add(30*time.Second)) {
			t.Fatal("incorrect timeout with no device retry")
		}
		retry := bridgeFields{"next_retry_at": start.Add(time.Minute).Format(time.RFC3339Nano)}
		mount.report = bridgeFields{"connection": bridgeFields{"retry": retry}}
		mount.trackScheduledRetry()
		if !mount.recoveryExpired(start.Add(30 * time.Second)) {
			t.Fatal("accepted a retry outside the recovery window")
		}
		retry["next_retry_at"] = mount.recoverUntil.Format(time.RFC3339Nano)
		mount.trackScheduledRetry()
		retry["next_retry_at"] = nil
		if mount.recoveryExpired(start.Add(30*time.Second)) || !mount.recoveryExpired(start.Add(31*time.Second)) {
			t.Fatal("scheduled retry grace was lost or unbounded")
		}
		retired.retireLocked(bridgeProtocolFailure)
		if ctx.Err() != nil {
			t.Fatal("stale channel invalidated the new session")
		}
		tr.session.retireLocked(bridgeProtocolFailure)
		if !errors.Is(context.Cause(ctx), bridgeProtocolFailure) {
			t.Fatal("invalid current peer was allowed to retry")
		}
	})
}
