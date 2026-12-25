package main

import (
	"archive/tar"
	"archive/zip"
	"bytes"
	"compress/gzip"
	"crypto/sha256"
	"crypto/sha512"
	"encoding/base64"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

// asarWith builds an asar holding contents (path -> bytes).
func asarWith(t *testing.T, name string, contents map[string][]byte) {
	t.Helper()
	files := map[string]any{}
	var body []byte
	names := make([]string, 0, len(contents))
	for n := range contents {
		names = append(names, n)
	}
	sort.Strings(names)
	for _, n := range names {
		node := files
		parts := strings.Split(n, "/")
		for _, dir := range parts[:len(parts)-1] {
			next, ok := node[dir].(map[string]any)
			if !ok {
				next = map[string]any{"files": map[string]any{}}
				node[dir] = next
			}
			node = next["files"].(map[string]any)
		}
		node[parts[len(parts)-1]] = map[string]any{"size": len(contents[n]), "offset": strconv.Itoa(len(body))}
		body = append(body, contents[n]...)
	}
	raw, _ := json.Marshal(map[string]any{"files": files})
	pad := (4 - len(raw)%4) % 4
	var out bytes.Buffer
	for _, v := range []int{4, 8 + len(raw) + pad, 4 + len(raw) + pad, len(raw)} {
		binary.Write(&out, binary.LittleEndian, uint32(v))
	}
	out.Write(raw)
	out.Write(make([]byte, pad))
	out.Write(body)
	if err := os.WriteFile(name, out.Bytes(), 0o644); err != nil {
		t.Fatal(err)
	}
}

const fakeInstaller = "MZ fake installer"

// service simulates the updater and Tiiny's CDN.
type service struct {
	mu     sync.Mutex
	newest string
	asked  []string
}

func (s *service) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if r.Method == http.MethodGet {
		fmt.Fprint(w, fakeInstaller)
		return
	}
	var body struct {
		NowVersion string `json:"now_version"`
	}
	json.NewDecoder(r.Body).Decode(&body)
	s.asked = append(s.asked, body.NowVersion)
	doc := map[string]any{"need_update": newer(s.newest, body.NowVersion)}
	if doc["need_update"] == true {
		doc["newest_version"] = s.newest
		doc["total_bytes"] = len(fakeInstaller)
		doc["downloads_url"] = "https://" + r.Host + "/blobs/tiinyos-" + s.newest + ".exe"
	}
	json.NewEncoder(w).Encode(doc)
}

// withServer points the update check and the HTTP client at srv.
func withServer(t *testing.T, h http.Handler) *httptest.Server {
	t.Helper()
	srv := httptest.NewTLSServer(h)
	savedPublished := publishedRelease
	publishedRelease = release{}
	saved := []any{checkURL, npmRegistry, electronBase, client, extractPackage}
	checkURL, npmRegistry, electronBase, client = srv.URL+"/update/check_update", srv.URL+"/npm", srv.URL+"/electron", srv.Client()
	t.Cleanup(func() {
		srv.Close()
		publishedRelease = savedPublished
		checkURL, npmRegistry, electronBase = saved[0].(string), saved[1].(string), saved[2].(string)
		client = saved[3].(*http.Client)
		extractPackage = saved[4].(func(string, string) (map[string]any, error))
	})
	return srv
}

func fakeExtract(t *testing.T, withEntry bool) func(string, string) (map[string]any, error) {
	return func(pkg, stage string) (map[string]any, error) {
		if data, _ := os.ReadFile(pkg); string(data) != fakeInstaller {
			t.Errorf("package %q", data)
		}
		os.MkdirAll(stage, 0o755)
		contents := map[string][]byte{"out/other.js": nil}
		if withEntry {
			contents = map[string][]byte{"out/main/index.js": nil}
		}
		asarWith(t, filepath.Join(stage, "app.asar"), contents)
		return map[string]any{"kind": "windows-nsis"}, nil
	}
}

func versionDirs(t *testing.T, root string) []string {
	t.Helper()
	entries, _ := os.ReadDir(root)
	var out []string
	for _, e := range entries {
		if _, err := versionKey(e.Name()); err == nil {
			out = append(out, e.Name())
		}
	}
	sort.Strings(out)
	return out
}

func mustApp(t *testing.T, root, want string) {
	t.Helper()
	got, err := app(root)
	if err != nil || got != filepath.Join(root, want) {
		t.Fatalf("app() = %q, %v; want %s", got, err, want)
	}
}

func TestAppInstallUpdatePruneOffline(t *testing.T) {
	svc := &service{newest: "1.0.3"}
	srv := withServer(t, svc)
	extractPackage = fakeExtract(t, true)
	root := t.TempDir()

	mustApp(t, root, "1.0.3")
	var manifest map[string]any
	raw, _ := os.ReadFile(filepath.Join(root, "current", "manifest.json"))
	if json.Unmarshal(raw, &manifest); manifest["version"] != "1.0.3" || svc.asked[0] != noVersion {
		t.Fatalf("manifest %v, asked %v", manifest, svc.asked)
	}
	mustApp(t, root, "1.0.3") // current: no download
	if len(svc.asked) != 2 || svc.asked[1] != "1.0.3" {
		t.Fatalf("asked %v", svc.asked)
	}
	for _, v := range []string{"1.0.10", "1.1.0"} {
		svc.newest = v
		mustApp(t, root, v)
	}
	if got := versionDirs(t, root); strings.Join(got, ",") != "1.0.10,1.1.0" {
		t.Fatalf("kept %v", got)
	}
	if left, _ := os.ReadDir(filepath.Join(root, "download")); len(left) != 0 {
		t.Fatalf("download left %v", left)
	}

	// Pinned: current stays on the selected older version.
	os.Remove(filepath.Join(root, "current"))
	os.Symlink("1.0.10", filepath.Join(root, "current"))
	if err := os.Mkdir(filepath.Join(root, ".pinned"), 0700); err != nil {
		t.Fatal(err)
	}
	mustApp(t, root, "1.0.10")
	if err := os.Remove(filepath.Join(root, ".pinned")); err != nil {
		t.Fatal(err)
	}
	t.Setenv("TIINY_APP_UPDATE", "0")
	mustApp(t, root, "1.0.10")
	os.Unsetenv("TIINY_APP_UPDATE")
	mustApp(t, root, "1.1.0")

	srv.Close() // service unreachable: the installed version is used
	mustApp(t, root, "1.1.0")
}

func TestPublishedReleaseBridgesStaleService(t *testing.T) {
	svc := &service{newest: "1.0.3"}
	srv := withServer(t, svc)
	extractPackage = fakeExtract(t, true)
	root := t.TempDir()
	mustApp(t, root, "1.0.3")

	svc.newest = "1.1.0"
	publishedRelease = release{version: "1.1.2", url: srv.URL + "/published.exe", size: int64(len(fakeInstaller))}
	mustApp(t, root, "1.1.2")
	mustApp(t, t.TempDir(), "1.1.2")

	svc.newest = "1.1.3"
	mustApp(t, root, "1.1.3")
}

func TestBadPackageKeepsCurrent(t *testing.T) {
	svc := &service{newest: "1.0.3"}
	withServer(t, svc)
	extractPackage = fakeExtract(t, true)
	root := t.TempDir()
	mustApp(t, root, "1.0.3")
	svc.newest = "2.0.0"
	extractPackage = fakeExtract(t, false)
	mustApp(t, root, "1.0.3")
	if got := versionDirs(t, root); strings.Join(got, ",") != "1.0.3" {
		t.Fatalf("left %v", got)
	}
}

func TestRejectedCachedInstallerIsFetchedAgain(t *testing.T) {
	for _, verified := range []bool{false, true} {
		t.Run(fmt.Sprintf("checksum=%t", verified), func(t *testing.T) {
			gets := 0
			svc := &service{newest: "1.1.2"}
			srv := withServer(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method == http.MethodGet {
					gets++
				}
				svc.ServeHTTP(w, r)
			}))
			root := t.TempDir()
			pkg := filepath.Join(root, "download", "tiinyos-1.1.2.exe")
			if err := os.Mkdir(filepath.Dir(pkg), 0755); err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(pkg, bytes.Repeat([]byte("X"), len(fakeInstaller)), 0644); err != nil {
				t.Fatal(err)
			}
			if verified {
				publishedRelease = release{version: "1.1.2", url: srv.URL + "/blobs/tiinyos-1.1.2.exe", size: int64(len(fakeInstaller)), sha256: fmt.Sprintf("%x", sha256.Sum256([]byte(fakeInstaller)))}
			}
			extractPackage = func(pkg, stage string) (map[string]any, error) {
				raw, err := os.ReadFile(pkg)
				if err != nil || string(raw) != fakeInstaller {
					return nil, fmt.Errorf("unreadable installer")
				}
				return fakeExtract(t, true)(pkg, stage)
			}
			mustApp(t, root, "1.1.2")
			if gets != 1 {
				t.Fatalf("download requests = %d, want 1", gets)
			}
		})
	}
}

func TestFirstInstallFallsBackWhenNewerDownloadFails(t *testing.T) {
	svc := &service{newest: "1.2.0"}
	var downloads []string
	srv := withServer(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodGet {
			downloads = append(downloads, r.URL.Path)
			if r.URL.Path != "/published.exe" {
				http.Error(w, "unavailable", http.StatusServiceUnavailable)
				return
			}
		}
		svc.ServeHTTP(w, r)
	}))
	extractPackage = fakeExtract(t, true)
	publishedRelease = release{version: "1.1.2", url: srv.URL + "/published.exe", size: int64(len(fakeInstaller)), sha256: fmt.Sprintf("%x", sha256.Sum256([]byte(fakeInstaller)))}
	root := t.TempDir()
	mustApp(t, root, "1.1.2")
	mustApp(t, root, "1.1.2")
	if want := "/blobs/tiinyos-1.2.0.exe,/published.exe,/blobs/tiinyos-1.2.0.exe"; strings.Join(downloads, ",") != want {
		t.Fatalf("downloads = %v", downloads)
	}
	publishedRelease.sha256 = strings.Repeat("0", 64)
	empty := t.TempDir()
	_, err := app(empty)
	if err == nil || !strings.Contains(err.Error(), "HTTP 503") || !strings.Contains(err.Error(), "SHA-256 mismatch") || installedVersion(empty) != "" {
		t.Fatalf("failed fallback left current %q, error %v", installedVersion(empty), err)
	}
}

func TestSimultaneousStartsShareOneInstaller(t *testing.T) {
	svc := &service{newest: "1.1.2"}
	var downloads atomic.Int32
	withServer(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodGet {
			downloads.Add(1)
		}
		svc.ServeHTTP(w, r)
	}))
	extractPackage = fakeExtract(t, true)
	root := t.TempDir()
	start := make(chan struct{})
	var group sync.WaitGroup
	for range 4 {
		group.Go(func() {
			<-start
			if dir, err := app(root); err != nil || dir != filepath.Join(root, svc.newest) {
				t.Errorf("app = %q, %v", dir, err)
			}
		})
	}
	close(start)
	group.Wait()
	if n := downloads.Load(); n != 1 {
		t.Fatalf("download requests = %d, want 1", n)
	}
}

func TestStalledUpdateBodyReleasesInstalledApp(t *testing.T) {
	serverCancelled := make(chan bool, 1)
	withServer(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprint(w, `{"need_update":`)
		w.(http.Flusher).Flush()
		select {
		case <-r.Context().Done():
			serverCancelled <- true
		case <-time.After(2 * time.Second):
			serverCancelled <- false
		}
	}))
	savedTimeout := metadataTimeout
	metadataTimeout = 100 * time.Millisecond
	t.Cleanup(func() { metadataTimeout = savedTimeout })
	root := t.TempDir()
	dir := filepath.Join(root, "1.1.2")
	if err := os.Mkdir(dir, 0755); err != nil {
		t.Fatal(err)
	}
	asarWith(t, filepath.Join(dir, "app.asar"), map[string][]byte{"dist/main/index.js": nil})
	if err := os.Symlink("1.1.2", filepath.Join(root, "current")); err != nil {
		t.Fatal(err)
	}
	mustApp(t, root, "1.1.2")
	if !<-serverCancelled {
		t.Fatal("launcher waited for the stalled server to close")
	}
}

func TestStalledInstallerReleasesInstalledApp(t *testing.T) {
	previous := transferIdleTimeout
	transferIdleTimeout = 150 * time.Millisecond
	t.Cleanup(func() { transferIdleTimeout = previous })
	stopped := make(chan bool, 1)
	svc := &service{newest: "1.1.3"}
	server := withServer(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/progress" {
			for range 10 {
				fmt.Fprint(w, "x")
				w.(http.Flusher).Flush()
				time.Sleep(30 * time.Millisecond)
			}
			return
		}
		if r.Method == http.MethodPost {
			svc.ServeHTTP(w, r)
			return
		}
		fmt.Fprint(w, "x")
		w.(http.Flusher).Flush()
		select {
		case <-r.Context().Done():
			stopped <- true
		case <-time.After(2 * time.Second):
			stopped <- false
		}
	}))
	root := t.TempDir()
	releaseDir := filepath.Join(root, "1.1.2")
	if err := os.Mkdir(releaseDir, 0755); err != nil {
		t.Fatal(err)
	}
	asarWith(t, filepath.Join(releaseDir, "app.asar"), map[string][]byte{"dist/main/index.js": nil})
	if err := os.Symlink("1.1.2", filepath.Join(root, "current")); err != nil {
		t.Fatal(err)
	}
	mustApp(t, root, "1.1.2")
	if !<-stopped {
		t.Error("launcher waited for the stalled installer server to close")
	}
	if files, err := os.ReadDir(filepath.Join(root, "download")); err != nil || len(files) != 0 {
		t.Fatalf("partial installer left behind: %v, %v", files, err)
	}
	if err := download(watch("progress"), server.URL+"/progress", filepath.Join(root, "slow"), 10); err != nil {
		t.Fatalf("interrupted a progressing download: %v", err)
	}
}

func TestNoInstallNoServiceFails(t *testing.T) {
	srv := withServer(t, &service{newest: "1.0.3"})
	srv.Close()
	if _, err := app(t.TempDir()); err == nil || !strings.Contains(err.Error(), "no TiinyOS installed") {
		t.Fatalf("err %v", err)
	}
}

func tgz(t *testing.T, files map[string]string) []byte {
	t.Helper()
	var buf bytes.Buffer
	gz := gzip.NewWriter(&buf)
	tw := tar.NewWriter(gz)
	for name, data := range files {
		tw.WriteHeader(&tar.Header{Name: name, Mode: 0o644, Size: int64(len(data)), Typeflag: tar.TypeReg})
		tw.Write([]byte(data))
	}
	tw.Close()
	gz.Close()
	return buf.Bytes()
}

func integrity(data []byte) string {
	sum := sha512.Sum512(data)
	return "sha512-" + base64.StdEncoding.EncodeToString(sum[:])
}

// registry serves @img/sharp-wasm32 and @emnapi/runtime metadata and
// tarballs; corrupt breaks the wasm tarball's integrity.
func registry(t *testing.T, corrupt bool) http.Handler {
	wasm := tgz(t, map[string]string{"package/package.json": `{"name":"@img/sharp-wasm32"}`, "package/lib/sharp.wasm": "wasm"})
	runtime := tgz(t, map[string]string{"package/package.json": `{"name":"@emnapi/runtime"}`})
	wasmSum := integrity(wasm)
	if corrupt {
		wasmSum = integrity([]byte("other"))
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		base := "https://" + r.Host + "/npm"
		switch r.URL.Path {
		case "/npm/@img/sharp-wasm32/0.34.1":
			json.NewEncoder(w).Encode(map[string]any{"name": sharpWasm, "version": "0.34.1",
				"dependencies": map[string]string{emnapi: "^1.4.0"},
				"dist":         map[string]string{"tarball": base + "/wasm.tgz", "integrity": wasmSum}})
		case "/npm/@emnapi/runtime/latest":
			json.NewEncoder(w).Encode(map[string]any{"name": emnapi, "version": "1.5.0",
				"dist": map[string]string{"tarball": base + "/runtime.tgz", "integrity": integrity(runtime)}})
		case "/npm/wasm.tgz":
			w.Write(wasm)
		case "/npm/runtime.tgz":
			w.Write(runtime)
		default:
			http.NotFound(w, r)
		}
	})
}

func versionWithSharp(t *testing.T) string {
	dir := t.TempDir()
	asarWith(t, filepath.Join(dir, "app.asar"), map[string][]byte{
		"out/main/index.js":               nil,
		iconInAsar:                        []byte("png"),
		"node_modules/sharp/package.json": []byte(`{"version":"0.34.1"}`),
	})
	return dir
}

func TestExtrasAddIconAndSharpWasm(t *testing.T) {
	withServer(t, registry(t, false))
	dir := versionWithSharp(t)
	addExtras(dir)
	if icon, _ := os.ReadFile(filepath.Join(dir, "icon.png")); string(icon) != "png" {
		t.Fatalf("icon %q", icon)
	}
	for _, f := range []string{"@img/sharp-wasm32/lib/sharp.wasm", "@emnapi/runtime/package.json"} {
		if _, err := os.Stat(filepath.Join(dir, "node_modules", f)); err != nil {
			t.Fatal(err)
		}
	}
}

func TestBadIntegrityLeavesAppRunnable(t *testing.T) {
	withServer(t, registry(t, true))
	dir := versionWithSharp(t)
	addExtras(dir)
	if _, err := os.Stat(filepath.Join(dir, "node_modules")); !os.IsNotExist(err) {
		t.Fatal("node_modules added despite a bad integrity")
	}
	if _, err := os.Stat(filepath.Join(dir, "icon.png")); err != nil {
		t.Fatal(err)
	}
}

func TestVersions(t *testing.T) {
	if !newer("1.0.10", "1.0.9") || !newer("v2.0.0-beta", "1.9") || newer("1.0", "1.0.0") {
		t.Fatal("ordering")
	}
	for _, bad := range []string{"", "1..0", "1.x", "-1.0", "1.0/2", "1. 0"} {
		if _, err := versionKey(bad); err == nil {
			t.Errorf("accepted %q", bad)
		}
	}
	for v, want := range map[string]bool{"1.5.0": true, "1.4.0": true, "1.3.9": false, "2.0.0": false} {
		if caretOK(v, "^1.4.0") != want {
			t.Errorf("caretOK(%s)", v)
		}
	}
}

func TestWithinRejectsEscapes(t *testing.T) {
	for _, bad := range []string{"../x", "a/../../x", "/etc/passwd", "..", "."} {
		if _, err := within("/root", bad); err == nil {
			t.Errorf("accepted %q", bad)
		}
	}
	if got, err := within("/root", "a/b/../c"); err != nil || got != "/root/a/c" {
		t.Fatalf("%q %v", got, err)
	}
}

// electronZipBytes builds a runtime fixture with an optional missing file.
func electronZipBytes(t *testing.T, omit string) []byte {
	var buf bytes.Buffer
	zw := zip.NewWriter(&buf)
	add := func(name string, mode os.FileMode, data string) {
		if name == omit {
			return
		}
		h := &zip.FileHeader{Name: name, Method: zip.Deflate}
		h.SetMode(mode)
		w, _ := zw.CreateHeader(h)
		w.Write([]byte(data))
	}
	add("electron", 0o755, "#!bin")
	add("chrome_crashpad_handler", 0o755, "helper")
	for _, name := range []string{"libffmpeg.so", "icudtl.dat", "resources.pak", "v8_context_snapshot.bin", "snapshot_blob.bin"} {
		add(name, 0o644, "data")
	}
	add("resources/default_app.asar", 0o644, "asar")
	add("libfoo.so", os.ModeSymlink|0o777, "libfoo.so.1")
	zw.Close()
	return buf.Bytes()
}

func TestElectronChecksAndUnpacks(t *testing.T) {
	data := electronZipBytes(t, "")
	sum := sha256.Sum256(data)
	sums := hex.EncodeToString(sum[:]) + " *" + electronZip + "\n"
	var requests atomic.Int32
	withServer(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests.Add(1)
		switch r.URL.Path {
		case "/electron/" + electronZip:
			w.Write(data)
		case "/electron/SHASUMS256.txt":
			fmt.Fprint(w, sums)
		}
	}))
	root := t.TempDir()
	bin, err := electron(root)
	if err != nil {
		t.Fatal(err)
	}
	if info, err := os.Stat(bin); err != nil || info.Mode().Perm() != 0o755 {
		t.Fatalf("electron binary %v %v", info, err)
	}
	if link, err := os.Readlink(filepath.Join(filepath.Dir(bin), "libfoo.so")); err != nil || link != "libfoo.so.1" {
		t.Fatalf("symlink %q %v", link, err)
	}
	if _, err := os.Stat(filepath.Join(root, electronZip)); !os.IsNotExist(err) {
		t.Fatal("zip left behind")
	}

	dir := filepath.Dir(bin)
	for _, damage := range []func() error{
		func() error { return os.Remove(filepath.Join(dir, "libffmpeg.so")) },
		func() error { return os.Chmod(bin, 0644) },
		func() error { return os.Truncate(filepath.Join(dir, "icudtl.dat"), 0) },
		func() error { return os.Remove(bin) },
	} {
		if err := damage(); err != nil {
			t.Fatal(err)
		}
		if _, err := electron(root); err != nil {
			t.Fatal(err)
		}
		for _, name := range []string{"electron", "libffmpeg.so", "icudtl.dat"} {
			info, err := os.Stat(filepath.Join(dir, name))
			if err != nil || info.Size() == 0 || (name == "electron" && info.Mode()&0100 == 0) {
				t.Fatalf("runtime repair left %s unusable", name)
			}
		}
	}

	// Simulate interruption after archive verification but before the final rename.
	if err := os.Rename(dir, filepath.Join(root, ".electron-"+electronVersion+".ready")); err != nil {
		t.Fatal(err)
	}
	before := requests.Load()
	if restored, err := electron(root); err != nil || restored != bin || before != requests.Load() {
		t.Fatalf("offline runtime recovery returned %q, %v (%d new requests)", restored, err, requests.Load()-before)
	}
	if err := os.Remove(filepath.Join(dir, "icudtl.dat")); err != nil {
		t.Fatal(err)
	}
	data = electronZipBytes(t, "libffmpeg.so")
	sum = sha256.Sum256(data)
	sums = hex.EncodeToString(sum[:]) + " *" + electronZip + "\n"
	if _, err := electron(root); err == nil {
		t.Fatal("published incomplete runtime")
	}
	if _, err := os.Stat(filepath.Join(dir, "libffmpeg.so")); err != nil {
		t.Fatalf("failed repair discarded existing runtime: %v", err)
	}

	sums = strings.Repeat("0", 64) + " *" + electronZip + "\n"
	if _, err := electron(t.TempDir()); err == nil || !strings.Contains(err.Error(), "SHASUMS256") {
		t.Fatalf("bad checksum accepted: %v", err)
	}
}

func FuzzAsarFile(f *testing.F) {
	dir := f.TempDir()
	seed := filepath.Join(dir, "seed.asar")
	tt := &testing.T{}
	asarWith(tt, seed, map[string][]byte{"out/main/index.js": []byte("x")})
	data, _ := os.ReadFile(seed)
	f.Add(data)
	f.Add([]byte{1, 2, 3})
	f.Fuzz(func(t *testing.T, data []byte) {
		name := filepath.Join(t.TempDir(), "f.asar")
		os.WriteFile(name, data, 0o644)
		asarFile(name, "out/main/index.js")
	})
}

func TestIncompatibleUpdateKeepsCurrent(t *testing.T) {
	svc := &service{newest: "1.1.2"}
	withServer(t, svc)
	extractPackage = fakeExtract(t, true)
	root := t.TempDir()
	t.Setenv("TIINY_ELECTRON", "")
	mustApp(t, root, "1.1.2")
	t.Setenv("TIINY_ELECTRON", "/bin/false")
	svc.newest = "2.0.0"
	mustApp(t, root, "1.1.2")
	if got := strings.Join(versionDirs(t, root), ","); got != "1.1.2" {
		t.Fatalf("unexpected installations: %s", got)
	}
}

func TestRejectedUpdateSkipsExtractionUntilRuntimeChanges(t *testing.T) {
	svc := &service{newest: "1.1.2"}
	withServer(t, svc)
	root := t.TempDir()
	extractPackage = fakeExtract(t, true)
	t.Setenv("TIINY_ELECTRON", "")
	mustApp(t, root, "1.1.2")
	svc.newest = "1.2.0"
	checker := filepath.Join(root, "checker")
	if err := os.WriteFile(checker, []byte("#!/bin/sh\nexit 42\n"), 0700); err != nil {
		t.Fatal(err)
	}
	t.Setenv("TIINY_ELECTRON", checker)
	count := 0
	extract := extractPackage
	extractPackage = func(pkg, stage string) (map[string]any, error) { count++; return extract(pkg, stage) }
	mustApp(t, root, "1.1.2")
	mustApp(t, root, "1.1.2")
	if count != 1 {
		t.Fatalf("extracted %d times", count)
	}
	if err := os.WriteFile(checker, []byte("#!/bin/sh\nexit 0\n"), 0700); err != nil {
		t.Fatal(err)
	}
	mustApp(t, root, "1.2.0")
}

func TestCheckBothChannels(t *testing.T) {
	svc := &service{newest: "1.2.3"}
	srv := withServer(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/launcher" {
			fmt.Fprint(w, `{"tag_name":"v0.10.0"}`)
			return
		}
		svc.ServeHTTP(w, r)
	}))
	old := launcherURL
	t.Cleanup(func() { launcherURL = old })
	launcherURL = srv.URL + "/launcher"
	root := t.TempDir()
	got := checkUpdates(root, "0.9.0")
	if !got[0].Available || !got[1].Available || got[1].Latest != "1.2.3" {
		t.Fatal(got)
	}
	launcherURL = srv.URL + "/missing"
	got = checkUpdates(root, "0.9.0")
	if got[0].Error == "" || !got[1].Available {
		t.Fatal(got)
	}
}

func TestRejectionExpires(t *testing.T) {
	marker := filepath.Join(t.TempDir(), "cached")
	if err := saveRejection(marker, "test"); err != nil {
		t.Fatal(err)
	}
	if !rejected(marker, "test") || rejected(marker, "other") {
		t.Fatal("rejection key mismatch")
	}
	expired := time.Now().Add(-25 * time.Hour)
	if err := os.Chtimes(marker, expired, expired); err != nil {
		t.Fatal(err)
	}
	if rejected(marker, "test") {
		t.Fatal("expired result skipped retry")
	}
}
