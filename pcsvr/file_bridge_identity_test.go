package main

import (
	"bytes"
	"crypto/ed25519"
	"crypto/x509"
	"encoding/pem"
	"golang.org/x/sys/unix"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sync"
	"testing"
)

func TestBridgeIdentitySurvivesConcurrentStartsAndRestart(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "file-bridge")
	var workers sync.WaitGroup
	keys := make([]ed25519.PrivateKey, 12)
	for i := range keys {
		workers.Go(func() {
			key, err := loadBridgeIdentity(dir)
			if err != nil {
				t.Errorf("initializing service identity: %v", err)
				return
			}
			keys[i] = key
		})
	}
	workers.Wait()
	if t.Failed() {
		return
	}
	data, err := os.ReadFile(filepath.Join(dir, "host.pem"))
	if err != nil {
		t.Fatal(err)
	}
	block, tail := pem.Decode(data)
	if block == nil || block.Type != "PRIVATE KEY" || len(tail) != 0 {
		t.Fatal("invalid host key encoding")
	}
	saved, err := x509.ParsePKCS8PrivateKey(block.Bytes)
	if err != nil {
		t.Fatal(err)
	}
	msg := []byte("isolated File Bridge handshake")
	restarted, err := loadBridgeIdentity(dir)
	if err != nil {
		t.Fatal(err)
	}
	for _, key := range append(keys, restarted) {
		if !ed25519.Verify(saved.(ed25519.PrivateKey).Public().(ed25519.PublicKey), msg, ed25519.Sign(key, msg)) {
			t.Fatal("services presented different host identities")
		}
	}
	items, err := os.ReadDir(dir)
	if err != nil || len(items) != 1 {
		t.Fatal("unexpected identity store contents", err)
	}
}

func TestBridgeIdentityRejectsUnusableStore(t *testing.T) {
	for _, setup := range []string{"malformed", "extra PEM", "permissions", "hard link", "symbolic link", "directory link", "writable directory", "pipe"} {
		t.Run(setup, func(t *testing.T) {
			root := t.TempDir()
			dir := filepath.Join(root, "file-bridge")
			if _, err := loadBridgeIdentity(dir); err != nil {
				t.Fatal(err)
			}
			keyPath := filepath.Join(dir, "host.pem")
			must := func(err error) {
				t.Helper()
				if err != nil {
					t.Fatal(err)
				}
			}
			switch setup {
			case "malformed":
				must(os.WriteFile(keyPath, []byte("invalid"), 0600))
			case "extra PEM":
				b, err := os.ReadFile(keyPath)
				must(err)
				must(os.WriteFile(keyPath, append(b, b...), 0600))
			case "permissions":
				must(os.Chmod(keyPath, 0640))
			case "hard link":
				must(os.Link(keyPath, filepath.Join(root, "original")))
			case "symbolic link":
				must(os.Rename(keyPath, filepath.Join(root, "original")))
				must(os.Symlink(filepath.Join(root, "original"), keyPath))
			case "directory link":
				other := filepath.Join(root, "original")
				must(os.Rename(dir, other))
				must(os.Symlink(other, dir))
			case "writable directory":
				must(os.Chmod(dir, 0777))
			case "pipe":
				must(os.Remove(keyPath))
				must(unix.Mkfifo(keyPath, 0600))
			}
			if _, err := loadBridgeIdentity(dir); err == nil {
				t.Fatal("accepted unusable identity")
			}
			if setup == "malformed" {
				b, err := os.ReadFile(keyPath)
				must(err)
				if !bytes.Equal(b, []byte("invalid")) {
					t.Fatal("damaged identity was replaced")
				}
			}
		})
	}
}

func TestBridgeIdentityErrorAfterDeviceValidation(t *testing.T) {
	profile := t.TempDir()
	t.Setenv("TIINY_DATA_DIR", profile)
	dir := filepath.Join(profile, "file-bridge")
	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	file := filepath.Join(dir, "host.pem")
	if err := os.WriteFile(file, []byte("damaged identity"), 0600); err != nil {
		t.Fatal(err)
	}
	box := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "GET" || r.URL.Path != "/file_bridge/status" {
			t.Errorf("unexpected request %s %s", r.Method, r.URL.Path)
			return
		}
		io.WriteString(w, `{"schema_version":3,"status":"ok","error_code":0,"msg":"","box_runtime_id":"fixture","status_seq":1,"report":{"connection":{"state":"idle","retry":{"used":0,"max":5,"next_retry_at":null}},"fuse":{"state":"stopped","mount_path":"","retry_count":0,"next_retry_at":null},"config":{"state":"pending","applied_revision":null},"audit":{"state":"healthy","write_failures":0},"last_error":null},"box":{"device_id":"fixture","serial_number":"serial","device_name":"Fixture","target_uid":1000,"target_gid":1000}}`)
	}))
	defer box.Close()
	addr := box.Listener.Addr().(*net.TCPAddr)
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	s.observe(&device{DeviceID: "fixture", IPv4Addresses: []ipOnIface{{Address: addr.IP.String()}}})
	server := httptest.NewServer(serviceMux(s, addr.Port))
	defer server.Close()
	for _, expected := range []int{56002, 56004} {
		result := workspaceCall(t, server, "POST", "connect", "{}", "Bearer fixture")
		if result["error_code"] != float64(expected) {
			t.Fatal(result)
		}
		if expected == 56002 {
			if result["msg"] != bridgeIdentityUnavailable.message {
				t.Fatal(result)
			}
			if err := os.Remove(file); err != nil {
				t.Fatal(err)
			}
		}
	}
}
