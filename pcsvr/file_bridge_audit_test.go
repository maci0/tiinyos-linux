package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/google/uuid"
)

func TestWorkspaceAuditThroughHTTP(t *testing.T) {
	profile := t.TempDir()
	t.Setenv("TIINY_DATA_DIR", profile)
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	s.observe(&device{DeviceID: "fixture", IPv4Addresses: []ipOnIface{{Address: "192.0.2.1"}}})
	server := httptest.NewServer(serviceMux(s, 80))
	defer server.Close()
	const key = "Bearer fixture-credential"
	dir := t.TempDir()
	row := workspaceCall(t, server, "POST", "add_workspace", fmt.Sprintf(`{"name":"test folder","local_path":%q,"mode":"ro"}`, dir), key)
	id := row["workspace"].(map[string]any)["workspace_id"].(string)
	workspaceCall(t, server, "POST", "update_workspace", fmt.Sprintf(`{"workspace_id":%q,"name":"test update"}`, id), key)
	workspaceCall(t, server, "DELETE", "workspaces?workspace_id="+id, "", key)
	workspaceCall(t, server, "POST", "update_workspace", `{"workspace_id":"/private/path","name":"test update"}`, key)
	workspaceCall(t, server, "POST", "add_workspace", "{}", key)
	workspaceCall(t, server, "GET", "workspaces", "", key)
	workspaceCall(t, server, "POST", "add_workspace", "{}", "")
	path := filepath.Join(profile, "audit", auditFilename)
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	for _, secret := range []string{dir, "test folder", "test update", "fixture-credential", "/private/path"} {
		if bytes.Contains(raw, []byte(secret)) {
			t.Fatal("sensitive data in audit log")
		}
	}
	lines := strings.Split(strings.TrimSuffix(string(raw), "\n"), "\n")
	want := []struct {
		op   string
		id   any
		code int
	}{
		{"add_workspace", id, 0}, {"update_workspace", id, 0}, {"workspaces", id, 0},
		{"update_workspace", "[redacted]", 46006}, {"add_workspace", nil, 46001},
	}
	if len(lines) != len(want) {
		t.Fatalf("got %d records", len(lines))
	}
	seen := map[string]bool{}
	for i, line := range lines {
		var rec auditEntry
		if err := json.Unmarshal([]byte(line), &rec); err != nil {
			t.Fatal(err)
		}
		req := rec.Fields["request_id"].(string)
		if rec.Operation != want[i].op || rec.Fields["workspace_id"] != want[i].id || rec.Fields["error_code"] != float64(want[i].code) || rec.Fields["source"] != "pc" || rec.Timestamp.Format(time.RFC3339Nano) != rec.Fields["occurred_at"] || uuid.Validate(req) != nil || seen[req] || rec.Dropped != 0 {
			t.Fatal(line)
		}
		seen[req] = true
	}
}

func TestAuditStorageRecovery(t *testing.T) {
	profile := t.TempDir()
	t.Setenv("TIINY_DATA_DIR", profile)
	s := newState(config{})
	a := &s.bridge.audit
	a.update(nil)
	dir := filepath.Join(profile, "audit")
	file := filepath.Join(dir, auditFilename)
	fixture := filepath.Join(dir, "keep")
	if err := os.Rename(file, fixture); err != nil {
		t.Fatal(err)
	}
	for _, link := range []func(string, string) error{os.Symlink, os.Link} {
		if err := link(fixture, file); err != nil {
			t.Fatal(err)
		}
		a.record("add_workspace", "", "", invalidWorkspace)
		if err := os.Remove(file); err != nil {
			t.Fatal(err)
		}
	}
	w := s.bridge.status()["warnings"].([]any)
	if len(w) != 1 || w[0].(map[string]any)["error_code"] != 56004 {
		t.Fatal(w)
	}
	if st, err := os.Stat(fixture); err != nil || st.Size() != 0 {
		t.Fatal("changed link target")
	}
	a.record("update_workspace", "secret", "secret", nil)
	raw, err := os.ReadFile(file)
	if err != nil {
		t.Fatal(err)
	}
	var rec auditEntry
	if err := json.Unmarshal(raw, &rec); err != nil || rec.Dropped != 2 || rec.Fields["workspace_id"] != "[redacted]" || a.warning() != "" {
		t.Fatal(string(raw), err)
	}
}

func TestAuditRotationAndRetention(t *testing.T) {
	for _, by := range []string{"age", "size", "interrupted write"} {
		t.Run(by, func(t *testing.T) {
			dir := t.TempDir()
			if err := os.Chmod(dir, 0700); err != nil {
				t.Fatal(err)
			}
			now := time.Now().UTC()
			start := now
			if by == "age" {
				start = now.Add(-time.Hour)
			}
			line := []byte(fmt.Sprintf("{\"timestamp\":%q}\n", start.Format(time.RFC3339Nano)))
			file := filepath.Join(dir, auditFilename)
			if err := os.WriteFile(file, line, 0600); err != nil {
				t.Fatal(err)
			}
			if by == "size" {
				f, err := os.OpenFile(file, os.O_WRONLY, 0)
				if err != nil {
					t.Fatal(err)
				}
				_, err = f.WriteAt([]byte{'\n'}, (8<<20)-1)
				f.Close()
				if err != nil {
					t.Fatal(err)
				}
			}
			if by == "interrupted write" {
				if err := os.Truncate(file, int64(len(line)-1)); err != nil {
					t.Fatal(err)
				}
			}
			expired := filepath.Join(dir, fmt.Sprintf("%s.archive-%020d-000000000000abcd.jsonl", auditFilename, now.Add(-8*24*time.Hour).UnixNano()))
			if err := os.WriteFile(expired, line, 0600); err != nil {
				t.Fatal(err)
			}
			if err := writeBridgeAudit(dir, line, now); err != nil {
				t.Fatal(err)
			}
			if _, err := os.Stat(expired); !os.IsNotExist(err) {
				t.Fatal("expired archive retained", err)
			}
			files, err := os.ReadDir(dir)
			if err != nil || len(files) != 2 || !auditArchive.MatchString(files[1].Name()) {
				t.Fatal(files, err)
			}
			if data, err := os.ReadFile(file); err != nil || !bytes.Equal(data, line) {
				t.Fatal("active file", err)
			}
		})
	}
}

func TestAuditArchiveBudget(t *testing.T) {
	dir := t.TempDir()
	if err := os.Chmod(dir, 0700); err != nil {
		t.Fatal(err)
	}
	now := time.Now().UTC()
	var oldest string
	for age := 1; age <= 9; age++ {
		path := filepath.Join(dir, fmt.Sprintf("%s.archive-%020d-000000000000abcd.jsonl", auditFilename, now.Add(-time.Duration(age)*time.Hour).UnixNano()))
		f, err := os.OpenFile(path, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
		if err != nil {
			t.Fatal(err)
		}
		err = f.Truncate(8 << 20)
		f.Close()
		if err != nil {
			t.Fatal(err)
		}
		oldest = path
	}
	if err := writeBridgeAudit(dir, nil, now); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(oldest); !os.IsNotExist(err) {
		t.Fatalf("oldest archive survived the budget: %v", err)
	}
	files, err := os.ReadDir(dir)
	if err != nil || len(files) != 9 {
		t.Fatal(files, err)
	}
}
