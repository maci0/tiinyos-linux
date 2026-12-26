package main

import (
	"crypto/sha256"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

const nextLauncher = "#!/bin/sh\necho new\n"

// releaseServer publishes one release and counts downloads of the launcher.
func releaseServer(t *testing.T, tag, sums string) (string, *int) {
	t.Helper()
	downloads := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch base := "/download/" + tag + "/"; r.URL.Path {
		case "/latest":
			http.Redirect(w, r, "/tag/"+tag, http.StatusFound)
		case base + "SHA256SUMS":
			fmt.Fprint(w, sums)
		case base + "tiinyos", base + "TiinyOS-99.0.0-x86_64.AppImage":
			downloads++
			fmt.Fprint(w, nextLauncher)
		default:
			http.NotFound(w, r)
		}
	}))
	t.Cleanup(srv.Close)
	return srv.URL, &downloads
}

func TestUpdateReplacesLauncher(t *testing.T) {
	good := fmt.Sprintf("%x", sha256.Sum256([]byte(nextLauncher)))
	const image = "TiinyOS-99.0.0-x86_64.AppImage"
	for _, tc := range []struct {
		name, tag, sums, args string
		image                 bool
		code, downloads       int
		says                  string
	}{
		{"new release", "v99.0.0", good + "  tiinyos\n", "update", false, 0, 1, "launcher  installed 99.0.0  latest 99.0.0  updated true\n"},
		{"alias", "v99.0.0", good + "  tiinyos\n", "upgrade", false, 0, 1, "updated true"},
		{"json", "v99.0.0", good + "  tiinyos\n", "update --json", false, 0, 1, `"updated":true`},
		{"AppImage", "v99.0.0", good + "  tiinyos\n" + good + "  " + image + "\n", "update", true, 0, 1, "updated true"},
		{"current", "v" + version, "", "update", false, 0, 0, "updated false"},
		{"older release", "v0.0.1", "", "update", false, 0, 0, "updated false"},
		{"wrong checksum", "v99.0.0", strings.Repeat("0", 64) + "  tiinyos\n", "update", false, 1, 1, "does not match its checksum"},
		{"not listed", "v99.0.0", good + "  other\n", "update", false, 1, 0, "does not list tiinyos"},
		{"bad tag", "v99.0.0-evil", "", "update", false, 1, 0, "does not lead to a release"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			server, downloads := releaseServer(t, tc.tag, tc.sums)
			dir := t.TempDir()
			// The test binary stands in for the launcher, reached through a link as from PATH.
			path := filepath.Join(dir, "tiinyos")
			self, err := os.ReadFile(os.Args[0])
			if err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(path, self, 0o755); err != nil {
				t.Fatal(err)
			}
			link := filepath.Join(t.TempDir(), "tiinyos")
			if err := os.Symlink(path, link); err != nil {
				t.Fatal(err)
			}
			cmd := readout(t.TempDir(), noService, tc.args, "TIINY_TEST_RELEASES="+server)
			cmd.Path = link
			target, old := path, string(self)
			if tc.image {
				target, old = filepath.Join(dir, "Tiiny.AppImage"), "old image"
				if err := os.WriteFile(target, []byte(old), 0o755); err != nil {
					t.Fatal(err)
				}
				cmd.Env = append(cmd.Env, "APPIMAGE="+target, "TIINY_APPIMAGE_PATH="+target)
			}
			stdout, stderr, code := piped(t, cmd)
			if code != tc.code || !strings.Contains(stdout+stderr, tc.says) || *downloads != tc.downloads {
				t.Fatalf("exit %d after %d downloads: %s%s", code, *downloads, stdout, stderr)
			}
			want := old
			if tc.code == 0 && tc.downloads > 0 {
				want = nextLauncher
				if kept, err := os.ReadFile(target + ".previous"); err != nil || string(kept) != old {
					t.Fatalf("previous launcher not kept: %v", err)
				}
			}
			got, err := os.ReadFile(target)
			if err != nil || string(got) != want {
				t.Fatalf("launcher has %d bytes, want %d: %v", len(got), len(want), err)
			}
			if info, _ := os.Stat(target); info.Mode().Perm() != 0o755 {
				t.Fatalf("launcher mode %v", info.Mode())
			}
			if left, _ := filepath.Glob(filepath.Join(dir, ".tiinyos-update-*")); len(left) != 0 {
				t.Fatalf("left %v", left)
			}
		})
	}
}

func TestPackagedPaths(t *testing.T) {
	for path, want := range map[string]bool{"/usr/bin/tiinyos": true, "/usr/local/bin/tiinyos": false, "/home/a/.local/bin/tiinyos": false} {
		if packaged(path) != want {
			t.Errorf("packaged(%q) = %t", path, !want)
		}
	}
}
