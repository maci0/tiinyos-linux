package main

import (
	"bytes"
	"crypto/sha256"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"fetch/terminal/terminaltest"
)

func TestDownloadNotices(t *testing.T) {
	data := electronZipBytes(t, "")
	broken := false
	srv := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch {
		case r.URL.Path == "/check":
			http.Error(w, "unavailable", http.StatusServiceUnavailable)
		case r.URL.Path == "/desktop.exe" && broken:
			http.Error(w, "unavailable", http.StatusServiceUnavailable)
		case r.URL.Path == "/desktop.exe":
			fmt.Fprint(w, fakeInstaller)
		case strings.HasSuffix(r.URL.Path, "SHASUMS256.txt"):
			fmt.Fprintf(w, "%x *%s\n", sha256.Sum256(data), electronZip)
		default:
			w.Write(data)
		}
	}))
	defer srv.Close()

	// start runs the two downloads of one launch and returns the notifications sent.
	start := func(t *testing.T, root, stub string, extra ...string) string {
		t.Helper()
		dir := t.TempDir()
		sent := filepath.Join(dir, "sent")
		body := "#!/bin/sh\n" + stub + "\nfor a in \"$@\"; do case \"$a\" in --app-name*|--icon*|--|--print-id) ;; *) printf '%s|' \"$a\" ;; esac; done >> '" + sent + "'\necho >> '" + sent + "'\necho 42\n"
		if stub != "absent" {
			if err := os.WriteFile(filepath.Join(dir, "notify-send"), []byte(body), 0o700); err != nil {
				t.Fatal(err)
			}
		}
		notice := filepath.Join(dir, "notice")
		for _, operation := range []string{"electron", "app"} {
			cmd := fetchChild(srv.URL, operation+"\n"+root, append([]string{"PATH=" + dir, "DBUS_SESSION_BUS_ADDRESS=stub", "TIINY_NOTICE=" + notice}, extra...)...)
			var stderr bytes.Buffer
			cmd.Stderr = &stderr
			if cmd.Run() != nil {
				break
			}
		}
		if _, err := os.Lstat(notice); !os.IsNotExist(err) {
			t.Error("notice file left behind")
		}
		text, _ := os.ReadFile(sent)
		return string(text)
	}

	root := t.TempDir()
	first := "Setting up TiinyOS|Downloading TiinyOS and Electron, 1 kB. The window opens when this is done.|\n"
	if got := start(t, root, ""); got != first+"--replace-id=42|TiinyOS is ready|The window opens now.|\n" {
		t.Errorf("first start sent %q", got)
	}
	if got := start(t, root, ""); got != "" {
		t.Errorf("an installed desktop sent %q", got)
	}
	if err := os.RemoveAll(filepath.Join(root, "electron-"+electronVersion)); err != nil {
		t.Fatal(err)
	}
	if got := start(t, root, ""); !strings.HasPrefix(got, "Updating TiinyOS|Downloading Electron "+electronVersion+", ") || !strings.Contains(got, "TiinyOS is ready") {
		t.Errorf("a runtime repair sent %q", got)
	}
	// notify-send before 0.8 has no IDs, so the outcome is a second message.
	if got := start(t, t.TempDir(), `case "$1" in --print-id) exit 1 ;; esac`); got != first+"TiinyOS is ready|The window opens now.|\n" {
		t.Errorf("old notify-send sent %q", got)
	}
	for name, extra := range map[string][]string{
		"not a launch":   {"TIINY_NOTICE="},
		"no session bus": {"DBUS_SESSION_BUS_ADDRESS=", "XDG_RUNTIME_DIR=/nonexistent"},
	} {
		if got := start(t, t.TempDir(), "", extra...); got != "" {
			t.Errorf("%s sent %q", name, got)
		}
	}
	start(t, t.TempDir(), "absent")
	broken = true
	if got := start(t, t.TempDir(), ""); got != first+"--replace-id=42|TiinyOS could not be installed|Check the network and free disk space, then start it again. Run tiinyos in a terminal to see the reason.|\n" {
		t.Errorf("a failed start sent %q", got)
	}
	if got := start(t, t.TempDir(), "", "TIINY_TEST_SERVER=https://127.0.0.1:1"); !strings.HasPrefix(got, "TiinyOS could not be installed|") {
		t.Errorf("an offline start sent %q", got)
	}

	// The desktop has an older version, and the newer one cannot be downloaded.
	old := t.TempDir()
	if err := os.Mkdir(filepath.Join(old, "1.0.0"), 0o755); err != nil {
		t.Fatal(err)
	}
	asarWith(t, filepath.Join(old, "1.0.0", "app.asar"), map[string][]byte{"dist/main/index.js": nil})
	if err := os.Symlink("1.0.0", filepath.Join(old, "current")); err != nil {
		t.Fatal(err)
	}
	if got := start(t, old, ""); !strings.HasPrefix(got, "Updating TiinyOS|") || !strings.HasSuffix(got, "\n--replace-id=42|TiinyOS was not updated|Version 1.0.0 opens instead.|\n") {
		t.Errorf("a failed update sent %q", got)
	}

	// A terminal shows the progress line instead.
	cmd := fetchChild(srv.URL, "electron\n"+t.TempDir(), "PATH=/nonexistent", "DBUS_SESSION_BUS_ADDRESS=stub", "TIINY_NOTICE="+filepath.Join(root, "notice"))
	if _, code := terminaltest.Run(t, 80, cmd); code != 0 {
		t.Errorf("exit %d", code)
	}
	if _, err := os.Lstat(filepath.Join(root, "notice")); !os.IsNotExist(err) {
		t.Error("announced on a terminal")
	}
}
