package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func TestBridgeListenerIP(t *testing.T) {
	for _, host := range []string{"127.0.0.1", "::1", "10.1.1.1", "192.168.77.10", "169.254.77.10", "fd00::42", "::ffff:172.29.41.122"} {
		if !bridgeListenerIP(netip.MustParseAddr(host)) {
			t.Errorf("rejected %s", host)
		}
	}
	for _, host := range []string{"", "::", "0.0.0.0", "192.0.2.10", "2001:db8::1", "fe80::1", "224.0.0.1", "ff02::1"} {
		ip, _ := netip.ParseAddr(host)
		if bridgeListenerIP(ip) {
			t.Errorf("accepted %s", host)
		}
	}
}

func TestBridgeStatusRetry(t *testing.T) {
	// Match the read-only management operation in the shipped desktop service.
	for _, mode := range []string{"recover", "dropped", "truncated", "rejected", "cancel"} {
		t.Run(mode, func(t *testing.T) {
			t.Parallel()
			var calls atomic.Int32
			ctx, cancel := context.WithCancel(t.Context())
			defer cancel()
			var route bridgeRoute
			if mode == "recover" {
				route.source.Store(&net.TCPAddr{IP: net.ParseIP("127.0.0.2")})
			}
			box := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				attempt := calls.Add(1)
				if mode == "recover" {
					if host, _, _ := net.SplitHostPort(r.RemoteAddr); host != "127.0.0.2" {
						t.Errorf("retry %d reached box from %s", attempt, host)
					}
				}
				if r.Method != "GET" || r.URL.Path != "/file_bridge/status" {
					t.Error("unexpected management request")
				}
				switch {
				case mode == "cancel" || mode == "dropped" || mode == "recover" && attempt < 3:
					conn, _, err := w.(http.Hijacker).Hijack()
					if err != nil {
						t.Error(err)
						return
					}
					if mode == "cancel" {
						cancel()
					}
					conn.Close()
				case mode == "truncated":
					w.Header().Set("Content-Length", "100")
					io.WriteString(w, "{}")
				case mode == "rejected":
					w.WriteHeader(http.StatusServiceUnavailable)
				default:
					io.WriteString(w, `{"schema_version":3,"status":"error","error_code":60003,"msg":"busy"}`)
				}
			}))
			defer box.Close()
			addr := box.Listener.Addr().(*net.TCPAddr)
			peer := bridgeBinding{DiscoveryID: "test"}
			start := time.Now()
			failure, remote := route.readStatus(ctx, &peer, addr.IP.String(), addr.Port, "fixture")
			if source := route.source.Load(); source == nil || source.IP.IsUnspecified() || source.Port != 0 {
				t.Fatalf("management route did not retain its local IP: %v", source)
			}
			switch mode {
			case "recover":
				if remote != 60003 || failure.code != 46003 {
					t.Fatal(failure, remote)
				}
			case "dropped":
				if failure != bridgeTransportFailure {
					t.Fatal(failure)
				}
			case "truncated":
				if failure != bridgeReadFailure {
					t.Fatal(failure)
				}
			case "rejected":
				if calls.Load() != 1 || failure.message != "box management HTTP request was rejected" {
					t.Fatal(calls.Load(), failure)
				}
				return
			case "cancel":
				if calls.Load() != 1 || failure != bridgeManagementCanceled {
					t.Fatal(calls.Load(), failure)
				}
				return
			}
			if calls.Load() != 3 || time.Since(start) < 2*time.Second {
				t.Fatal("unexpected retry count or timing", calls.Load(), time.Since(start))
			}
		})
	}
}

func TestBridgeDeviceBinding(t *testing.T) {
	profile := t.TempDir()
	t.Setenv("TIINY_DATA_DIR", profile)
	var first, restarted fileBridgeState
	dir := filepath.Join(profile, "file-bridge")
	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(dir, "workspaces.json")
	old := `{"version":1,"sequence":7,"workspaces":[{"workspace_id":"ws_00000000-0000-4000-8000-000000000001","name":"Demo","local_path":"/demo","virtual_path":"/ws_00000000-0000-4000-8000-000000000001","mode":"ro","enabled":true,"device_id":"reserved"}]}`
	if err := os.WriteFile(path, []byte(strings.Replace(old, `"enabled":true`, `"enabled":null`, 1)), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := first.configSnapshot(); !errors.Is(err, bridgeConfigUnavailable) {
		t.Fatal("invalid legacy permission accepted", err)
	}
	if err := os.WriteFile(path, []byte(old), 0600); err != nil {
		t.Fatal(err)
	}
	peer := bridgeBinding{"found", "canonical", "found"}
	if err := first.bindDevice(t.Context(), peer); err != nil {
		t.Fatal(err)
	}
	backup, err := os.ReadFile(path)
	if err != nil || string(backup) != old {
		t.Fatal("legacy registry was not preserved", err)
	}
	path = filepath.Join(profile, "file_bridge.json")
	info, err := os.Stat(path)
	if err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		peer    bridgeBinding
		message string
	}{
		{peer, ""},
		{bridgeBinding{"found", "different", "found"}, "box identity changed; device mapping requires confirmation"},
		{bridgeBinding{"canonical", "canonical", "serial"}, "ambiguous device mapping requires confirmation"},
		{bridgeBinding{"another", "canonical", "another"}, "ambiguous device mapping requires confirmation"},
		{bridgeBinding{"unbound", "reserved", "unbound"}, "box identity conflicts with an unresolved workspace binding"},
	} {
		err := restarted.bindDevice(t.Context(), tc.peer)
		if tc.message == "" && err != nil || tc.message != "" && !errors.Is(err, bridgeFailure{46003, tc.message}) {
			t.Fatalf("unexpected bind result: %v", err)
		}
	}
	if after, err := os.Stat(path); err != nil || !os.SameFile(info, after) {
		t.Fatal("repeat or rejected binding modified registry")
	}
	var reg workspaceRegistry
	raw, err := os.ReadFile(path)
	if err != nil || json.Unmarshal(raw, &reg) != nil || !reg.valid() || reg.Sequence != 7 ||
		len(reg.Entries) != 1 || reg.Entries[0].Device != "reserved" || reg.Entries[0].Path != "/demo" ||
		!reflect.DeepEqual(reg.Devices, []bridgeBinding{peer}) {
		t.Fatal("workspace registry did not survive binding and restart", err)
	}
	if err := os.WriteFile(path, []byte("damaged"), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := restarted.configSnapshot(); !errors.Is(err, bridgeConfigUnavailable) {
		t.Fatal("damaged current registry fell back to the stale backup", err)
	}
}

func TestBridgeDiscoveryIDConflict(t *testing.T) {
	t.Setenv("TIINY_DATA_DIR", t.TempDir())
	var calls atomic.Int32
	box := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	defer box.Close()
	addr := box.Listener.Addr().(*net.TCPAddr)
	server := func(id string) *httptest.Server {
		s := newState(config{DeviceTTL: defaultDeviceTTL})
		s.observe(&device{DeviceID: id, IPv4Addresses: []ipOnIface{{Address: addr.IP.String()}}})
		httpServer := httptest.NewServer(serviceMux(s, addr.Port))
		t.Cleanup(httpServer.Close)
		return httpServer
	}
	const key = "Bearer fixture"
	good := server("serial")
	add := fmt.Sprintf(`{"name":"Demo","local_path":%q,"mode":"ro"}`, t.TempDir())
	entry := workspaceCall(t, good, "POST", "add_workspace", add, key)["workspace"].(map[string]any)
	id := entry["workspace_id"].(string)
	var bridge fileBridgeState
	if err := bridge.bindDevice(t.Context(), bridgeBinding{"serial", "canonical", "serial"}); err != nil {
		t.Fatal(err)
	}
	ambiguous := server("canonical")
	patch := func(enabled bool) string { return fmt.Sprintf(`{"workspace_id":%q,"enabled":%t}`, id, enabled) }
	if got := workspaceCall(t, ambiguous, "POST", "update_workspace", patch(false), key); got["error_code"] != float64(0) {
		t.Fatal(got)
	}
	for _, req := range []struct{ route, body string }{{"add_workspace", add}, {"update_workspace", patch(true)}, {"connect", "{}"}} {
		got := workspaceCall(t, ambiguous, "POST", req.route, req.body, key)
		if got["error_code"] != float64(46003) || got["msg"] != "discovery ID conflicts with another device identity" {
			t.Errorf("%s: %v", req.route, got)
		}
	}
	if calls.Load() != 0 {
		t.Error("conflicted device received a management request")
	}
	if got := workspaceCall(t, good, "POST", "update_workspace", patch(true), key); got["error_code"] != float64(0) {
		t.Fatal(got)
	}
	if got := workspaceCall(t, good, "GET", "workspaces", "", key); got["count"] != float64(1) {
		t.Fatal(got)
	}
	// Registrations made after identity verification use the canonical ID.
	second := fmt.Sprintf(`{"name":"Second","local_path":%q,"mode":"ro"}`, t.TempDir())
	entry = workspaceCall(t, good, "POST", "add_workspace", second, key)["workspace"].(map[string]any)
	id = entry["workspace_id"].(string)
	reg, err := bridge.configSnapshot()
	if err != nil || len(reg.Entries) != 2 || reg.Entries[0].Device != "serial" || reg.Entries[1].Device != "canonical" {
		t.Fatal("registration did not preserve the old binding and use the verified ID for the new one", err)
	}
	for _, body := range []string{add, second} {
		if got := workspaceCall(t, good, "POST", "add_workspace", body, key); got["error_code"] != float64(46005) {
			t.Fatal("duplicate registration", got)
		}
	}
	if got := workspaceCall(t, good, "POST", "update_workspace", patch(false), key); got["error_code"] != float64(0) {
		t.Fatal(got)
	}
	if got := workspaceCall(t, server("unrelated"), "POST", "update_workspace", patch(true), key); got["error_code"] != float64(46003) {
		t.Fatal("unrelated device could enable the workspace", got)
	}
	if got := workspaceCall(t, server("serial"), "POST", "update_workspace", patch(true), key); got["error_code"] != float64(0) {
		t.Fatal("could not re-enable a canonical workspace after restart", got)
	}
}

func workspaceCall(t *testing.T, server *httptest.Server, method, path, body string, keys ...string) map[string]any {
	t.Helper()
	return workspaceHTTP(t, server, 200, method, path, body, keys...)
}

func TestBridgeConnectNegotiation(t *testing.T) {
	t.Setenv("TIINY_DATA_DIR", t.TempDir())
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	srv := httptest.NewServer(serviceMux(s, 80))
	defer srv.Close()
	const key = "Bearer fixture"
	for _, tc := range []struct {
		body, msg    string
		status, code int
	}{
		{"{", "invalid JSON request", 400, 46001},
		{`{"extra":1}`, "unknown connect field", 400, 46001},
		{"{}", "selected device context is missing or unavailable", 200, 46007},
	} {
		got := workspaceHTTP(t, srv, tc.status, "POST", "connect", tc.body, key)
		if got["msg"] != tc.msg || got["error_code"] != float64(tc.code) {
			t.Fatal(got)
		}
	}
	started, release := make(chan struct{}), make(chan struct{})
	box := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Host != deviceServiceHosts["managed-compose"] || r.URL.Path != "/file_bridge/status" || r.Method != "GET" || r.Header.Get("Authorization") != key {
			t.Error("unexpected File Bridge status request")
		}
		close(started)
		<-release
		io.WriteString(w, `{"schema_version":3,"status":"error","error_code":60003,"msg":"private remote detail"}`)
	}))
	defer box.Close()
	defer func() {
		select {
		case <-release:
		default:
			close(release)
		}
	}()
	addr := box.Listener.Addr().(*net.TCPAddr)
	s.observe(&device{DeviceID: "fixture", IPv4Addresses: []ipOnIface{{Address: addr.IP.String()}}})
	handler := serviceMux(s, addr.Port)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	startReq := httptest.NewRequest("POST", "http://127.0.0.1/file_bridge/connect", strings.NewReader("{}")).WithContext(ctx)
	startReq.RemoteAddr = "127.0.0.1:12345"
	startReq.Header.Set("Authorization", key)
	result := httptest.NewRecorder()
	waiter := make(chan struct{})
	go func() {
		defer close(waiter)
		handler.ServeHTTP(result, startReq)
	}()
	select {
	case <-started:
	case <-time.After(5 * time.Second):
		t.Fatal("missing status request")
	}
	cancel()
	<-waiter
	var stoppedWait map[string]any
	if json.Unmarshal(result.Body.Bytes(), &stoppedWait) != nil || stoppedWait["error_code"] != float64(56003) ||
		stoppedWait["msg"] != "connection result wait was canceled; inspect file bridge status" {
		t.Fatal(result.Body.String())
	}
	status := s.bridge.status()
	if status["ready"] != false || status["peer_status"] != "pending" || status["local"].(map[string]any)["connection"].(map[string]string)["state"] != "connecting" {
		t.Fatal(status)
	}
	busy := workspaceCall(t, srv, "POST", "connect", "{}", key)
	if busy["reason"] != "connection_busy" || busy["connection_state"] != "connecting" {
		t.Fatal(busy)
	}
	if got := workspaceCall(t, srv, "GET", "workspaces", "", "Bearer other"); got["error_code"] != float64(46007) {
		t.Fatal(got)
	}
	req := httptest.NewRequest("POST", "http://127.0.0.1/file_bridge/disconnect", strings.NewReader("{}")).WithContext(ctx)
	req.RemoteAddr = "127.0.0.1:12345"
	req.Header.Set("Authorization", "Bearer disconnect-fixture")
	w := httptest.NewRecorder()
	handler.ServeHTTP(w, req)
	var cancelled map[string]any
	if json.Unmarshal(w.Body.Bytes(), &cancelled) != nil || cancelled["error_code"] != float64(56003) ||
		cancelled["msg"] != "disconnect result wait was canceled; inspect file bridge status" {
		t.Fatal(cancelled)
	}
	active := s.bridge.attempt.Load()
	close(release)
	select {
	case <-active.done:
	case <-time.After(5 * time.Second):
		t.Fatal("status request did not finish")
	}
	last := s.bridge.status()["last_error"].(map[string]any)
	if last["source"] != "box" || last["remote_error_code"] != 60003 || last["error_code"] != 46003 || last["msg"] != "box management operation was rejected" {
		t.Fatal(last)
	}
}

func TestBridgeConnectTracksOriginalRoute(t *testing.T) {
	t.Setenv("TIINY_DATA_DIR", t.TempDir())
	requests := make(chan context.Context, 2)
	release := make(chan struct{}, 1)
	box := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests <- r.Context()
		select {
		case <-r.Context().Done():
		case <-release:
			io.WriteString(w, `{"schema_version":3,"status":"error","error_code":60003,"msg":"fixture"}`)
		}
	}))
	defer box.Close()
	defer close(release)
	addr := box.Listener.Addr().(*net.TCPAddr)
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	observe := func(id, iface string) {
		s.observe(&device{DeviceID: id, DeviceName: id, IPv4Addresses: []ipOnIface{{Address: addr.IP.String(), Interface: iface}}})
	}
	observe("original", "lan")
	target := *s.current().Data.EffectiveDevice
	start := func() <-chan error {
		done := make(chan error, 1)
		go func() { done <- s.connectBridge(t.Context(), target, addr.Port, "fixture") }()
		return done
	}
	waitRequest := func() context.Context {
		t.Helper()
		select {
		case pending := <-requests:
			return pending
		case <-time.After(3 * time.Second):
			t.Fatal("device did not receive status request")
			return nil
		}
	}
	waitResult := func(done <-chan error, expected bridgeFailure) {
		t.Helper()
		select {
		case err := <-done:
			if !errors.Is(err, expected) {
				t.Fatalf("got %v, want %v", err, expected)
			}
		case <-time.After(3 * time.Second):
			t.Fatal("connection did not finish")
		}
	}
	rejected := bridgeFailure{46003, "box management operation was rejected"}
	done := start()
	waitRequest()
	observe("other", "lan")
	srv := httptest.NewServer(serviceMux(s, addr.Port))
	defer srv.Close()
	if _, res := call(t, srv, "POST", "/select_device", `{"device_id":"other"}`); res["status"] != "ok" {
		t.Fatal(res)
	}
	observe("original", "lan")
	release <- struct{}{}
	waitResult(done, rejected)

	done = start()
	pending := waitRequest()
	observe("original", "different-lan")
	waitResult(done, bridgeRouteChanged)
	select {
	case <-pending.Done():
	case <-time.After(3 * time.Second):
		t.Fatal("retired device connection is still open")
	}
	reg, err := s.bridge.configSnapshot()
	if err != nil || len(reg.Devices) != 0 {
		t.Fatal("unexpected device mapping", reg.Devices, err)
	}
	observe("original", "lan")
	done = start()
	waitRequest()
	release <- struct{}{}
	waitResult(done, rejected)
}

func TestBridgePeerStatus(t *testing.T) {
	report := `"report":{"connection":{"state":"idle","retry":{"used":0,"max":5,"next_retry_at":null}},"fuse":{"state":"stopped","mount_path":"/data/backend/webapp/mnt/pc","retry_count":0,"next_retry_at":null},"config":{"state":"pending","applied_revision":null},"audit":{"state":"healthy","write_failures":0},"last_error":null}`
	envelope := `{"schema_version":3,"status":"ok","error_code":0,"msg":"","box_runtime_id":"fixture","status_seq":1,` + report
	box := `,"box":{"device_id":"fixture","serial_number":"serial","device_name":"Fixture","target_uid":1000,"target_gid":1000}}`
	for _, tc := range []struct {
		status        int
		body, message string
	}{
		{302, "", "box management HTTP request was rejected"},
		{204, "", "box management HTTP request was rejected"},
		{200, `{}`, "unsupported box management schema; upgrade both services together"},
		{200, envelope + "}", "box metadata is missing"},
		{200, envelope + strings.Replace(box, `"device_id":"fixture"`, `"device_id":"other"`, 1), "box identity differs from the selected device"},
		{200, envelope + strings.Replace(box, `"fixture","serial_number":"serial"`, `"other","serial_number":"fixture"`, 1), ""},
		{200, envelope + strings.Replace(box, `"Fixture"`, `"bad\u0000name"`, 1), "invalid box metadata"},
		{200, envelope + strings.Replace(box, "Fixture", strings.Repeat("界", 43), 1), "invalid box metadata"},
		{200, envelope + strings.Replace(box, "target_uid", "TARGET_UID", 1), "invalid box metadata"},
		{200, envelope + strings.Replace(box, `"target_uid":1000`, `"target_uid":4294967296`, 1), "invalid box metadata"},
		{200, envelope + strings.Replace(box, `"box":`, `"box":null,"box":`, 1), "invalid box management response"},
		{200, envelope + `,"extra":[{"x":null,"\u0078":1}]` + box, "invalid box management response"},
		{200, envelope + `,"request_id":null` + box, "unsupported box management schema; upgrade both services together"},
		{200, envelope + `,"extra":{"request_id":1}` + box, ""},
		{200, envelope + `,"extra":` + strings.Repeat("[", 63) + "0" + strings.Repeat("]", 63) + box, ""},
		{200, envelope + `,"extra":` + strings.Repeat("[", 64) + "0" + strings.Repeat("]", 64) + box, "invalid box management response"},
		{200, strings.Replace(envelope, `"used":0`, `"used":6`, 1) + box, "invalid box status report"},
		{200, strings.Replace(envelope, `"next_retry_at":null`, `"next_retry_at":"later"`, 1) + box, "invalid box status report"},
		{200, strings.Replace(envelope, `"state":"pending"`, `"state":"applied"`, 1) + box, "invalid box status report"},
		{200, strings.Replace(envelope, `"write_failures":0`, `"write_failures":0.0`, 1) + box, "invalid box status report"},
		{200, strings.Replace(envelope, `"last_error":null`, `"last_error":{}`, 1) + box, "invalid box status report"},
		{200, strings.Replace(envelope, `"applied_revision":null`, `"applied_revision":{"pc_service_version":"1","box_service_version":"2","sequence":3}`, 1) + box, ""},
		{200, envelope + box, ""},
	} {
		t.Run(tc.message, func(t *testing.T) {
			box := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.URL.Path != "/file_bridge/status" || r.Method != "GET" {
					t.Error("unexpected device request")
					return
				}
				if tc.status == 302 {
					w.Header().Set("Location", "/redirected")
				}
				w.WriteHeader(tc.status)
				io.WriteString(w, tc.body)
			}))
			defer box.Close()
			addr := box.Listener.Addr().(*net.TCPAddr)
			peer := bridgeBinding{DiscoveryID: "fixture"}
			var route bridgeRoute
			err, _ := route.readStatus(t.Context(), &peer, addr.IP.String(), addr.Port, "fixture")
			if err.message != tc.message {
				t.Fatal(err)
			}
			if tc.message == "box identity differs from the selected device" && err.code != 46003 {
				t.Fatalf("unexpected identity mismatch code %d", err.code)
			}
		})
	}
}

func workspaceHTTP(t *testing.T, server *httptest.Server, wantHTTP int, method, path, body string, keys ...string) map[string]any {
	t.Helper()
	req, err := http.NewRequest(method, server.URL+"/file_bridge/"+path, strings.NewReader(body))
	if err != nil {
		t.Fatal(err)
	}
	for _, key := range keys {
		req.Header.Add("Authorization", key)
	}
	res, err := server.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer res.Body.Close()
	raw, err := io.ReadAll(res.Body)
	if err != nil || res.StatusCode != wantHTTP {
		t.Fatalf("bridge HTTP %d, %v", res.StatusCode, err)
	}
	var result map[string]any
	if err = json.Unmarshal(raw, &result); err != nil {
		t.Fatal(err)
	}
	return result
}

func TestWorkspaceRegistrationLifecycle(t *testing.T) {
	profile := t.TempDir()
	t.Setenv("TIINY_DATA_DIR", profile)
	const key = "Bearer workspace-test-only"
	restart := func(id string) *httptest.Server {
		s := newState(config{DeviceTTL: defaultDeviceTTL})
		if id != "" {
			s.observe(&device{DeviceID: id, IPv4Addresses: []ipOnIface{{Address: "192.0.2.1"}}})
		}
		server := httptest.NewServer(serviceMux(s, 80))
		t.Cleanup(server.Close)
		return server
	}
	server := restart("one")
	call := func(method, path, body string, code int) map[string]any {
		t.Helper()
		resp := workspaceCall(t, server, method, path, body, key)
		if resp["error_code"] != float64(code) || (code != 0 && (resp["status"] != "error" || len(resp) != 3)) {
			t.Fatalf("%s %s got %+v", method, path, resp)
		}
		return resp
	}
	dir := t.TempDir()
	sentinel := filepath.Join(dir, "keep.txt")
	if err := os.WriteFile(sentinel, []byte("keep"), 0600); err != nil {
		t.Fatal(err)
	}
	add := fmt.Sprintf(`{"name":" Work ","local_path":%q,"mode":"ro"}`, dir)
	body := call("GET", "workspaces", "", 0)
	if body["count"] != float64(0) || len(body["items"].([]any)) != 0 {
		t.Fatal(body)
	}
	body = call("POST", "add_workspace", add, 0)
	w := body["workspace"].(map[string]any)
	id := w["workspace_id"].(string)
	if len(w) != 6 || w["name"] != "Work" || w["mode"] != "ro" || w["local_path"] != dir || w["virtual_path"] != "/"+id || w["enabled"] != true {
		t.Fatal(w)
	}
	file := filepath.Join(profile, "file_bridge.json")
	config := func() string {
		data, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		return string(data)
	}
	first := config()
	if strings.Contains(first, "workspace-test-only") {
		t.Fatal("credential persisted")
	}
	alias := filepath.Join(t.TempDir(), "alias")
	if err := os.Symlink(dir, alias); err != nil {
		t.Fatal(err)
	}
	call("POST", "add_workspace", strings.Replace(add, dir, alias, 1), 46005)
	change := func(fragment string, code int) map[string]any {
		return call("POST", "update_workspace", fmt.Sprintf(`{"workspace_id":%q,%s}`, id, fragment), code)
	}
	change(`"mode":"ro"`, 0)
	if config() != first {
		t.Fatal("unchanged operation updated the registry")
	}
	server.Close()
	server = restart("")
	change(`"name":"Renamed","enabled":false`, 0)
	change(`"enabled":true`, 46007)
	call("POST", "update_workspace", `{"workspace_id":"missing","enabled":true}`, 46006)
	restored := call("GET", "workspaces", "", 0)["items"].([]any)[0].(map[string]any)
	if restored["name"] != "Renamed" || restored["virtual_path"] != "/"+id || restored["enabled"] != false {
		t.Fatal(restored)
	}
	server.Close()
	server = restart("two")
	change(`"enabled":true`, 46003)
	server.Close()
	server = restart("one")
	before := config()
	moved := filepath.Join(t.TempDir(), "moved")
	if err := os.Rename(dir, moved); err != nil {
		t.Fatal(err)
	}
	rejected := change(`"enabled":true,"mode":"rw","name":"Lost"`, 46001)
	if rejected["msg"] != "workspace directory is not permitted" || config() != before {
		t.Fatalf("missing workspace update: %v", rejected)
	}
	if err := os.Symlink(moved, dir); err != nil {
		t.Fatal(err)
	}
	change(`"enabled":true`, 46001)
	if err := os.Remove(dir); err != nil {
		t.Fatal(err)
	}
	if err := os.Rename(moved, dir); err != nil {
		t.Fatal(err)
	}
	change(`"enabled":true,"mode":"rw"`, 0)
	call("DELETE", "workspaces?workspace_id="+id, "", 0)
	last := config()
	call("DELETE", "workspaces?workspace_id="+id, "", 0)
	if last != config() {
		t.Fatal("delete advanced revision twice")
	}
	data, err := os.ReadFile(sentinel)
	if err != nil || string(data) != "keep" {
		t.Fatal("removed workspace contents")
	}
}

func TestWorkspaceEventLimit(t *testing.T) {
	profile := t.TempDir()
	t.Setenv("TIINY_DATA_DIR", profile)
	dir := filepath.Join(profile, "file-bridge")
	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	reg := workspaceRegistry{Schema: 2, bridgeRevision: bridgeRevision{PCVersion: versionString(), Sequence: 7}, Devices: []bridgeBinding{}}
	for i := range 1136 {
		id := fmt.Sprintf("ws_00000000-0000-0000-0000-%012x", i+1)
		w := workspace{ID: id, Virtual: "/" + id, Name: strings.Repeat("<", 128), Path: fmt.Sprintf("/fixture/%d", i), Mode: "ro"}
		reg.Entries = append(reg.Entries, registration{workspace: w, Device: "one"})
	}
	// The reference workspace event is exactly 1 MiB with these names.
	reg.Entries[0].Name = "one"
	reg.Entries[1134].Name = "short"
	reg.Entries[1135].Name = strings.Repeat("<", 108) + "aaaa"
	file := filepath.Join(profile, "file_bridge.json")
	save := func() []byte {
		t.Helper()
		raw, err := json.Marshal(reg)
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(file, raw, 0600); err != nil {
			t.Fatal(err)
		}
		return raw
	}
	initial := save()
	srv := httptest.NewServer(serviceMux(newState(config{DeviceTTL: defaultDeviceTTL}), 80))
	defer srv.Close()
	update := func(name string) map[string]any {
		return workspaceCall(t, srv, "POST", "update_workspace", fmt.Sprintf(`{"workspace_id":%q,"name":%q}`, reg.Entries[0].ID, name), "Bearer fixture")
	}
	if got := update("two"); got["error_code"] != float64(0) {
		t.Fatal(got)
	}
	prior, err := os.ReadFile(file)
	if err != nil || string(prior) == string(initial) {
		t.Fatal("boundary-sized edit was not saved", err)
	}
	if got := update("four"); got["error_code"] != float64(46001) || got["msg"] != invalidBridgeConfig.message {
		t.Fatal(got)
	}
	current, err := os.ReadFile(file)
	if err != nil || string(current) != string(prior) {
		t.Fatal("over-limit update changed registry", err)
	}
	reg.Entries[1].Device = "two"
	save()
	if got := update("four"); got["error_code"] != float64(0) {
		t.Fatal("separate device counted against the limit", got)
	}
	// Once this discovery ID is bound, both sets belong in the same peer event.
	reg.Devices = []bridgeBinding{{"two", "one", "two"}}
	save()
	if got := update("four"); got["error_code"] != float64(46001) {
		t.Fatal("mapping split a single peer across two event budgets", got)
	}
	if got := update("two"); got["error_code"] != float64(0) {
		t.Fatal("boundary-sized event rejected after binding", got)
	}
}

func TestBridgeRegistryValidation(t *testing.T) {
	profile := t.TempDir()
	t.Setenv("TIINY_DATA_DIR", profile)
	dir := filepath.Join(profile, "file-bridge")
	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	file := filepath.Join(profile, "file_bridge.json")
	server := httptest.NewServer(serviceMux(newState(config{}), 80))
	defer server.Close()
	const id = "00000000-0000-4000-8000-000000000001"
	for _, tc := range []struct {
		name, id, label, device, path string
		ok                            bool
	}{
		{"generated", "ws_" + id, "Test", "serial", "/demo", true},
		{"legacy UUID", id, "Test", "serial", "/demo", true},
		{"compact UUID", strings.ReplaceAll(id, "-", ""), "Test", "serial", "/demo", true},
		{"braced UUID", "{" + id + "}", "Test", "serial", "/demo", true},
		{"invalid ID", "ws_example", "Test", "serial", "/demo", false},
		{"path in ID", "/" + id + "}", "Test", "serial", "/demo", false},
		{"padded name", id, " Test", "serial", "/demo", false},
		{"invalid device", id, "Test", "s\n", "/demo", false},
		{"invalid directory", id, "Test", "serial", "/demo\x00", false},
		{"duplicate directory", id, "Test", "serial", "/other/./dir", false},
		{"independent directory", id, "Test", "unrelated", "/other/./dir", true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			other := "ws_00000000-0000-4000-8000-000000000002"
			reg := workspaceRegistry{Schema: 2, bridgeRevision: bridgeRevision{PCVersion: versionString(), Sequence: 7}, Devices: []bridgeBinding{{"serial", "canonical", "serial"}}, Entries: []registration{
				{workspace: workspace{tc.id, tc.label, tc.path, "/" + tc.id, "ro", true}, Device: tc.device},
				{workspace: workspace{other, "Other", "/other/dir", "/" + other, "rw", false}, Device: "canonical"},
			}}
			raw, err := json.Marshal(reg)
			if err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(file, raw, 0600); err != nil {
				t.Fatal(err)
			}
			got := workspaceCall(t, server, "GET", "workspaces", "", "Bearer fixture")
			if tc.ok {
				if got["error_code"] != float64(0) || got["count"] != float64(2) {
					t.Fatal(got)
				}
				return
			}
			if got["error_code"] != float64(56004) {
				t.Fatalf("list accepted incompatible registry: %v", got)
			}
			got = workspaceCall(t, server, "DELETE", "workspaces?workspace_id="+other, "", "Bearer fixture")
			after, err := os.ReadFile(file)
			if got["error_code"] != float64(56004) || err != nil || string(after) != string(raw) {
				t.Fatal("an edit changed an incompatible registry", got, err)
			}
		})
	}
}

func TestBridgeManifestView(t *testing.T) {
	reg := workspaceRegistry{
		bridgeRevision: bridgeRevision{Sequence: 9},
		Entries: []registration{
			{workspace: workspace{"ws_first", "First", "/host/private", "/ws_first", "rw", true}, Device: "serial"},
			{workspace: workspace{"ws_second", "Second", "/host/other", "/ws_second", "ro", false}, Device: "canonical"},
			{workspace: workspace{"ws_third", "Another device", "/elsewhere", "/ws_third", "rw", true}, Device: "other"},
		},
		Devices: []bridgeBinding{{"serial", "canonical", "serial"}},
	}
	views, ok := reg.deviceWorkspaces()
	if !ok {
		t.Fatal("valid workspaces rejected")
	}
	got, err := json.Marshal(workspaceDocument{Schema: 1, Revision: bridgeRevision{"pc", "box", reg.Sequence}, Workspaces: views["canonical"]})
	want := `{"schema_version":1,"revision":{"pc_service_version":"pc","box_service_version":"box","sequence":9},"workspaces":[{"workspace_id":"ws_first","name":"First","virtual_path":"/ws_first","mode":"rw","enabled":true},{"workspace_id":"ws_second","name":"Second","virtual_path":"/ws_second","mode":"ro","enabled":false}]}`
	if err != nil || string(got) != want {
		t.Fatalf("unexpected manifest: %s (%v)", got, err)
	}
}

func TestBridgeWorkspaceConfirmation(t *testing.T) {
	profile := t.TempDir()
	t.Setenv("TIINY_DATA_DIR", profile)
	dir := filepath.Join(profile, "file-bridge")
	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	const id = "ws_00000000-0000-4000-8000-000000000001"
	folder := filepath.Join(t.TempDir(), "restored")
	raw := fmt.Sprintf(`{"schema_version":2,"revision":{"pc_service_version":"1.0.91.20261204","box_service_version":"1.0","sequence":8},"devices":[],"workspaces":[{"workspace_id":%q,"name":"Restored","local_path":%q,"virtual_path":%q,"mode":"ro","enabled":true,"device_id":"device","needs_confirmation":true}]}`, id, folder, "/"+id)
	if err := os.WriteFile(filepath.Join(dir, "config.json"), []byte(raw), 0600); err != nil {
		t.Fatal(err)
	}
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	s.observe(&device{DeviceID: "device", IPv4Addresses: []ipOnIface{{Address: "192.0.2.1"}}})
	srv := httptest.NewServer(serviceMux(s, 80))
	defer srv.Close()
	change := func(field string, code int) {
		t.Helper()
		body := fmt.Sprintf(`{"workspace_id":%q,%s}`, id, field)
		if got := workspaceCall(t, srv, "POST", "update_workspace", body, "Bearer fixture"); got["error_code"] != float64(code) {
			t.Fatal(got)
		}
	}
	change(`"name":"Renamed"`, 0)
	if old, err := os.ReadFile(filepath.Join(dir, "config.json")); err != nil || string(old) != raw {
		t.Fatal("migration changed the previous Linux registry", err)
	}
	change(`"enabled":true`, 46001)
	reg, err := s.bridge.configSnapshot()
	views, ok := reg.deviceWorkspaces()
	if err != nil || !ok || len(views["device"]) != 0 || reg.Sequence != 9 || !reg.Entries[0].NeedsConfirmation {
		t.Fatal("unconfirmed folder became publishable", err)
	}
	warnings := s.bridge.status()["warnings"].([]any)
	if len(warnings) != 1 || warnings[0].(map[string]any)["error_code"] != 46003 ||
		!reflect.DeepEqual(warnings, s.bridge.status()["warnings"]) {
		t.Fatal("missing or unstable workspace warning", warnings)
	}
	if err := os.Mkdir(folder, 0700); err != nil {
		t.Fatal(err)
	}
	change(`"enabled":true`, 0)
	change(`"enabled":true`, 0)
	reg, err = s.bridge.configSnapshot()
	views, ok = reg.deviceWorkspaces()
	if err != nil || !ok || len(views["device"]) != 1 || reg.Sequence != 10 ||
		reg.Entries[0].NeedsConfirmation || len(s.bridge.status()["warnings"].([]any)) != 0 {
		t.Fatal("explicit confirmation did not publish exactly one new revision", err)
	}
}

func TestWorkspaceValidation(t *testing.T) {
	profile := t.TempDir()
	t.Setenv("TIINY_DATA_DIR", profile)
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	s.observe(&device{DeviceID: "one", IPv4Addresses: []ipOnIface{{Address: "192.0.2.1"}}})
	server := httptest.NewServer(serviceMux(s, 80))
	defer server.Close()
	dir := t.TempDir()
	add := fmt.Sprintf(`{"name":"test","local_path":%q,"mode":"ro"}`, dir)
	for _, headers := range [][]string{nil, {"Bearer "}, {"Bearer a", "Bearer b"}, {"Bearer a b"}, {"Basic a"}, {"Bearer a,b"}} {
		r := workspaceCall(t, server, "POST", "add_workspace", add, headers...)
		if r["error_code"] != float64(46007) {
			t.Fatal(r)
		}
	}
	const key = "Bearer fixture"
	private := filepath.Join(dir, ".ssh", "nested")
	if err := os.MkdirAll(private, 0700); err != nil {
		t.Fatal(err)
	}
	alias := filepath.Join(dir, "alias")
	if err := os.Symlink(private, alias); err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct{ op, body, msg string }{
		{"add_workspace", `{"local_path":"/","mode":"ro"}`, "workspace name is required"},
		{"add_workspace", `{"name":"  ","local_path":"/","mode":"ro"}`, "invalid workspace name"},
		{"add_workspace", `{"name":"Work","local_path":"/"}`, "invalid workspace mode"},
		{"add_workspace", `{"name":"Work","mode":"ro"}`, "native absolute directory path is required"},
		{"add_workspace", `{"extra":true}`, "unknown workspace field"},
		{"add_workspace", strings.Replace(add, dir, filepath.Join(dir, "absent"), 1), "workspace directory cannot be opened"},
		{"add_workspace", strings.Replace(add, dir, private, 1), "workspace directory is not permitted"},
		{"update_workspace", `{"workspace_id":"missing"}`, "update fields are missing or unknown"},
		{"update_workspace", `{"workspace_id":"missing","local_path":"relative"}`, "update fields are missing or unknown"},
		{"update_workspace", `{"enabled":false,"mode":"rw"}`, "required field is missing or invalid"},
		{"update_workspace", `{"workspace_id":"missing","enabled":"yes"}`, "enabled must be a boolean"},
		{"update_workspace", `{"workspace_id":"missing","name":{"x":1}}`, "invalid workspace name"},
	} {
		response := workspaceCall(t, server, "POST", tc.op, tc.body, key)
		if response["error_code"] != float64(46001) || response["msg"] != tc.msg {
			t.Errorf("%s %s: %v", tc.op, tc.body, response)
		}
	}
	for _, input := range []string{
		strings.Replace(add, "test", "  ", 1), strings.Replace(add, `"name":`, `"name":null,"name":`, 1),
		strings.Replace(add, `"name":`, `"unexpected":true,"name":`, 1), strings.Replace(add, dir, "relative", 1),
		strings.Replace(add, dir, "/", 1), strings.Replace(add, dir, profile, 1), strings.Replace(add, dir, alias, 1), strings.Replace(add, "ro", "invalid", 1),
	} {
		r := workspaceCall(t, server, "POST", "add_workspace", input, key)
		if r["error_code"] != float64(46001) {
			t.Fatalf("invalid workspace accepted: %+v", r)
		}
	}
	for _, input := range []string{add + "{}", "[]", "null", "", "\v{}"} {
		if resp := workspaceHTTP(t, server, 400, "POST", "add_workspace", input, key); resp["error_code"] != float64(46001) {
			t.Fatal(resp)
		}
	}
	req, _ := http.NewRequest("POST", server.URL+"/file_bridge/add_workspace", strings.NewReader(add))
	req.Header.Set("Origin", "https://example.org")
	req.Header.Set("Authorization", key)
	res, err := server.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	res.Body.Close()
	if res.StatusCode != 403 {
		t.Fatal("external origin reached workspace handler")
	}
	req, _ = http.NewRequest("OPTIONS", server.URL+"/file_bridge/add_workspace", nil)
	res, err = server.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	res.Body.Close()
	if res.StatusCode != 204 || res.Header.Get("Access-Control-Allow-Headers") != "Content-Type, Authorization, X-Requested-With, X-Request-Id, X-File-Bridge-Runtime-Id, X-File-Bridge-Pairing-Id" {
		t.Fatal(res.StatusCode)
	}
}

func TestConcurrentWorkspaceRegistration(t *testing.T) {
	base := t.TempDir()
	t.Setenv("TIINY_DATA_DIR", base)
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	s.observe(&device{DeviceID: "one", IPv4Addresses: []ipOnIface{{Address: "192.0.2.1"}}})
	srv := httptest.NewServer(serviceMux(s, 80))
	defer srv.Close()
	const key = "Bearer fixture"
	add := fmt.Sprintf(`{"name":"shared","local_path":%q,"mode":"ro"}`, t.TempDir())
	var wg sync.WaitGroup
	codes := make(chan float64, 8)
	for range cap(codes) {
		wg.Add(1)
		go func() {
			defer wg.Done()
			codes <- workspaceCall(t, srv, "POST", "add_workspace", add, key)["error_code"].(float64)
		}()
	}
	wg.Wait()
	close(codes)
	counts := map[float64]int{}
	for code := range codes {
		counts[code]++
	}
	if counts[0] != 1 || counts[46005] != 7 {
		t.Fatal(counts)
	}
	file := filepath.Join(base, "file_bridge.json")
	if err := os.WriteFile(file, []byte("null"), 0600); err != nil {
		t.Fatal(err)
	}
	if r := workspaceCall(t, srv, "POST", "add_workspace", add, key); r["error_code"] != float64(56004) {
		t.Fatal(r)
	}
	if got, _ := os.ReadFile(file); string(got) != "null" {
		t.Fatal("overwrote invalid state")
	}
}

func TestBridgeStatusAndIdleDisconnect(t *testing.T) {
	profile := t.TempDir()
	t.Setenv("TIINY_DATA_DIR", profile)
	start := func() *httptest.Server {
		s := httptest.NewServer(serviceMux(newState(config{}), 80))
		t.Cleanup(s.Close)
		return s
	}
	srv := start()
	read := func(seq float64, state string) map[string]any {
		t.Helper()
		_, response := call(t, srv, "GET", "/status", "")
		status := response["file_bridge"].(map[string]any)
		config := status["local"].(map[string]any)["config"].(map[string]any)
		revision := config["revision"].(map[string]any)
		if status["ready"] != false || status["peer_status"] != "unknown" || config["ack_state"] != "pending" ||
			config["state"] != state || revision["sequence"] != seq || revision["pc_service_version"] != versionString() {
			t.Fatal(status)
		}
		return status
	}
	first := read(0, "valid")
	const key = "Bearer fixture"
	for _, raw := range []string{"{}", "{\n \t}"} {
		resp := workspaceCall(t, srv, "POST", "disconnect", raw, key)
		if resp["connection_state"] != "idle" || resp["peer_status"] != "unknown" || resp["error_code"] != float64(0) {
			t.Fatal(resp)
		}
	}
	if got := workspaceCall(t, srv, "POST", "disconnect", "invalid"); got["error_code"] != float64(46007) {
		t.Fatal(got)
	}
	for _, raw := range []string{"null", "[]", "", "{}{}", `{"workspace_id":"old"}`} {
		if got := workspaceHTTP(t, srv, 400, "POST", "disconnect", raw, key); got["error_code"] != float64(46001) {
			t.Fatal(got)
		}
	}
	dir := filepath.Join(profile, "file-bridge")
	if _, err := os.Stat(dir); !os.IsNotExist(err) || !reflect.DeepEqual(first, read(0, "valid")) {
		t.Fatal("idle reads or disconnects changed state")
	}
	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	file := filepath.Join(profile, "file_bridge.json")
	save := func(text string) {
		t.Helper()
		if err := os.WriteFile(file, []byte(text), 0600); err != nil {
			t.Fatal(err)
		}
	}
	valid := fmt.Sprintf(`{"schema_version":2,"revision":{"pc_service_version":%q,"box_service_version":"","sequence":7},"workspaces":[],"devices":[]}`, versionString())
	save(valid)
	read(7, "valid")
	if err := os.Chmod(file, 0640); err != nil {
		t.Fatal(err)
	}
	read(0, "error")
	if err := os.Chmod(file, 0600); err != nil {
		t.Fatal(err)
	}
	read(7, "valid")
	save(strings.Replace(valid, ":7", ":8", 1))
	read(8, "valid")
	save("broken")
	problem := read(0, "error")["last_error"].(map[string]any)
	if problem["error_code"] != float64(56001) || problem["occurred_at"] == "" ||
		!reflect.DeepEqual(problem, read(0, "error")["last_error"]) {
		t.Fatal(problem)
	}
	if got := workspaceCall(t, srv, "POST", "disconnect", "{}", key); got["error_code"] != float64(56004) {
		t.Fatal(got)
	}
	save(valid)
	if read(7, "valid")["last_error"] != nil {
		t.Fatal("repaired registry still has a config error")
	}
	srv.Close()
	srv = start()
	if id := read(7, "valid")["runtime_id"]; id == first["runtime_id"] || id == "" {
		t.Fatal("bridge generation did not change on restart")
	}
}

func TestBridgeStoredFields(t *testing.T) {
	profile := t.TempDir()
	t.Setenv("TIINY_DATA_DIR", profile)
	file := filepath.Join(profile, "file_bridge.json")
	srv := httptest.NewServer(serviceMux(newState(config{}), 80))
	defer srv.Close()
	const id = "ws_00000000-0000-4000-8000-000000000001"
	const valid = `{"schema_version":2,"revision":{"pc_service_version":"test","box_service_version":"","sequence":0},"workspaces":[{"workspace_id":"` + id + `","name":"Test","local_path":"/work","virtual_path":"/` + id + `","mode":"ro","enabled":false,"device_id":"test"}],"devices":[]}`
	for _, tc := range []struct {
		before, after string
		ok            bool
	}{
		{`"enabled":false`, `"enabled":false,"needs_confirmation":false`, true},
		{`"enabled":false`, `"needs_confirmation":true,"enabled":true`, true},
		{`"enabled":false`, `"enabled":null`, false},
		{`"enabled":false,`, "", false},
		{`"enabled":false`, `"enabled":true,"needs_confirmation":null`, false},
		{`"enabled":false`, `"enabled":false,"\u0065nabled":true`, false},
		{`"enabled":false`, `"Enabled":false`, false},
		{`"enabled":false`, `"enabled":false,"Enabled":true`, false},
		{`"sequence":0`, `"Sequence":0`, false},
		{`,"sequence":0`, "", false},
		{`"sequence":0`, `"sequence":null`, false},
		{`"box_service_version":"",`, "", false},
		{`"box_service_version":""`, `"box_service_version":null`, false},
		{`"devices":[]`, `"devices":[],"devices":[]`, false},
	} {
		raw := strings.Replace(valid, tc.before, tc.after, 1)
		if err := os.WriteFile(file, []byte(raw), 0600); err != nil {
			t.Fatal(err)
		}
		got := workspaceCall(t, srv, "GET", "workspaces", "", "Bearer fixture")
		if tc.ok {
			if got["count"] != float64(1) {
				t.Errorf("valid %q: %v", tc.after, got)
			}
			continue
		}
		edit := workspaceCall(t, srv, "POST", "update_workspace", `{"workspace_id":"`+id+`","name":"Edit"}`, "Bearer fixture")
		after, err := os.ReadFile(file)
		if got["error_code"] != float64(56004) || edit["error_code"] != float64(56004) || err != nil || string(after) != raw {
			t.Errorf("%q => %q: read %v, edit %v, preserved %t", tc.before, tc.after, got["error_code"], edit["error_code"], string(after) == raw)
		}
	}
}
