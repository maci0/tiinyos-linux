package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

// Exercise the real exit and exec paths with an isolated home.
func TestCLI(t *testing.T) {
	if os.Getenv("TIINY_TEST_CHILD") == "1" {
		os.Args = os.Args[2:]
		main()
		os.Exit(0)
	}
	home := t.TempDir()
	run := func(code int, args ...string) string {
		t.Helper()
		cmd := exec.Command(os.Args[0], append([]string{"-test.run=^TestCLI$", "--"}, args...)...)
		cmd.Env = append(os.Environ(), "TIINY_TEST_CHILD=1", "HOME="+home, "XDG_DATA_HOME="+home)
		var stdout, stderr bytes.Buffer
		cmd.Stdout, cmd.Stderr = &stdout, &stderr
		cmd.Run()
		if cmd.ProcessState.ExitCode() != code {
			t.Fatalf("%v: %v %s", args, cmd.ProcessState, stderr.String())
		}
		if code != 0 {
			if stdout.Len() != 0 {
				t.Fatalf("unexpected stdout %q", stdout.String())
			}
			return stderr.String()
		}
		return stdout.String()
	}
	if !strings.Contains(run(0, "agents", "run", "--help"), "agents run NAME") {
		t.Fatal("missing run help")
	}
	if !strings.Contains(run(0, "-V"), version) {
		t.Fatal("missing version")
	}
	var schema struct{ Commands []command }
	if err := json.Unmarshal([]byte(run(0, "schema", "agents", "list")), &schema); err != nil || len(schema.Commands) != 1 || schema.Commands[0].Name != "agents list" {
		t.Fatalf("schema: %v %v", schema, err)
	}
	if _, err := os.Stat(filepath.Join(home, ".local")); !os.IsNotExist(err) {
		t.Fatal("introspection unpacked payload")
	}
	for _, args := range [][]string{{"agents", "list", "extra"}, {"agents", "uninstall"}, {"agents", "device", "install", "unknown"}, {"--output", "xml"}, {"bogus"}} {
		out := run(2, append([]string{"--json"}, args...)...)
		if !json.Valid([]byte(out)) || !strings.Contains(out, `"kind":"usage"`) {
			t.Fatalf("error: %s", out)
		}
	}
	var list struct {
		Items []struct{ Name, Version string }
	}
	raw := run(0, "agents", "list", "-o", "json")
	if err := json.Unmarshal([]byte(raw), &list); err != nil || len(list.Items) == 0 {
		t.Fatalf("list: %s", raw)
	}
	var text strings.Builder
	for _, row := range list.Items {
		text.WriteString(row.Name + "\t" + row.Version + "\n")
	}
	if run(0, "agents", "list") != text.String() {
		t.Fatal("text and JSON disagree")
	}
	out := run(0, "agents", "device", "uninstall", "gauntlet", "--dry-run", "--json")
	if !strings.Contains(out, `"dry_run":true`) {
		t.Fatalf("preview: %s", out)
	}
	run(0, "agents", "install", "gauntlet", "--dry-run")
	if _, err := os.Stat(filepath.Join(home, ".local")); !os.IsNotExist(err) {
		t.Fatal("list or dry run unpacked payload")
	}
	out = run(1, "--json", "agents", "run", "gauntlet", "--help")
	lines := strings.Split(strings.TrimSpace(out), "\n")
	if !json.Valid([]byte(lines[len(lines)-1])) {
		t.Fatalf("failure: %s", out)
	}
}

func TestForwardFlags(t *testing.T) {
	for _, args := range [][]string{
		{"agents", "run", "gauntlet", "--help", "--json"},
		{"agents", "run", "microagent", "--version"},
		{"desktop", "--disable-gpu", "--help"},
		{"models", "export", "muse_glimmer_1_5_30b", "ckpt", "out", "--context-length", "128K", "--dflash2", "df"},
	} {
		if got := parse(args); strings.Join(got, " ") != strings.Join(args, " ") {
			t.Fatalf("%v became %v", args, got)
		}
	}
}

func TestServiceDiagnostics(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/status":
			fmt.Fprint(w, `{"service_status":"running","version":{"version":"test"},"ssh_proxy":{"running":true}}`)
		case "/devices_list":
			fmt.Fprint(w, `{"effective_device":{"device_ip":"192.0.2.1"}}`)
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()
	svc, running, route := localStatus(srv.URL)
	if !running || route == "" || !svc.SSH.Running || svc.Version.Version != "test" {
		t.Fatal(svc)
	}
	_, running, route = localStatus(srv.URL + "/missing")
	if running || route != "" {
		t.Fatal("unavailable service reported as running")
	}
}

func TestDesktopSelection(t *testing.T) {
	dir := t.TempDir()
	for _, v := range []string{"1.0.2", "1.0.10", "1.1.0"} {
		if err := os.Mkdir(filepath.Join(dir, v), 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(dir, v, "app.asar"), []byte("test"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := selectDesktop(dir, "pin", "../1.1.0"); err == nil {
		t.Fatal("accepted path")
	}
	for _, tc := range []struct{ action, input, want string }{{"pin", "1.1.0", "1.1.0"}, {"rollback", "", "1.0.10"}, {"unpin", "", "automatic"}} {
		if got, err := selectDesktop(dir, tc.action, tc.input); got != tc.want || err != nil {
			t.Fatal(got, err)
		}
	}
	if _, err := os.Stat(filepath.Join(dir, ".pinned")); !os.IsNotExist(err) {
		t.Fatal("still pinned")
	}
}

func TestConversionRequirements(t *testing.T) {
	for _, tc := range []struct{ source, base, file, want string }{
		{"example/tune", `"org/base"`, "weights.safetensors", ""},
		{"example/tune", `["org/base"]`, "weights.safetensors", ""},
		{"org/base", `null`, "weights.safetensors", ""},
		{"example/tune", `"org/base-next"`, "weights.safetensors", "no device import toolkit"},
		{"example/tune", `["a/b","c/d"]`, "weights.safetensors", "no single declared base"},
		{"example/tune", `"org/base"`, "weights.gguf", "no top-level SafeTensors"},
	} {
		var m checkpoint
		if err := json.Unmarshal([]byte(fmt.Sprintf(`{"id":%q,"cardData":{"base_model":%s},"siblings":[{"rfilename":%q}]}`, tc.source, tc.base, tc.file)), &m); err != nil {
			t.Fatal(err)
		}
		base, err := m.inspect("Supported base models:\n    org/base\n")
		if tc.want == "" && (err != nil || base != "org/base") || tc.want != "" && (err == nil || !strings.Contains(err.Error(), tc.want)) {
			t.Errorf("%v: %q, %v", tc, base, err)
		}
	}
}

func TestNativeExport(t *testing.T) {
	dir := t.TempDir()
	write := func(name, contents string) {
		t.Helper()
		if err := os.WriteFile(filepath.Join(dir, name), []byte(contents), 0600); err != nil {
			t.Fatal(err)
		}
	}
	write("artifacts.json", `{"model_type":"test","components":{"llm":[{"active_hmm":"decode.hmm"}]},"weight_packages":{"llm":{"index":"weights.json","data":"weights.bin"}}}`)
	write("config.json", "{}")
	write("weights.json", "{}")
	write("decode.hmm", "graph")
	if verifyExport(dir, "test") == nil {
		t.Fatal("missing weights accepted")
	}
	write("weights.bin", "weights")
	if err := verifyExport(dir, "test"); err != nil {
		t.Fatal(err)
	}
	if verifyExport(dir, "other") == nil {
		t.Fatal("wrong model accepted")
	}
	write("decode.hmm", "")
	if verifyExport(dir, "test") == nil {
		t.Fatal("empty graph accepted")
	}
	if err := exportModel("test", dir, dir); err == nil || !strings.Contains(err.Error(), "already exists") {
		t.Fatalf("existing directory: %v", err)
	}
	if got, err := validateExportArgs("muse_glimmer_1_5_30b", []string{"--", "--context-length", "128K", "--dflash2", "/tmp/df"}); err != nil || strings.Join(got, " ") != "--context-length 128K --dflash2 /tmp/df" {
		t.Fatalf("extra flags: %v, %v", got, err)
	}
	if _, err := validateExportArgs("muse_glimmer_1_5_30b", []string{"--output-name=other"}); err == nil {
		t.Fatal("reserved export flag accepted")
	}
	if _, err := validateExportArgs("qwen4_35b_a3b", []string{"--context-length", "128K"}); err == nil {
		t.Fatal("extra flags accepted for qwen4_35b_a3b")
	}
}
