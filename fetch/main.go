// Command fetch installs official TiinyOS and Electron into a data directory.
//
//	fetch app <dir>       newest TiinyOS; prints version directory
//	fetch electron <dir>  pinned Electron; prints binary path
//
// app checks /update/check_update (Windows x64) against Tiiny Help's version.
// If newer than installed, it downloads from Tiiny's CDN and extracts app.asar
// and app.asar.unpacked into <dir>/<version> using adjacent 7zz. <dir>/current
// selects the active version; previous remains. Failed checks/downloads keep
// the installed version. TIINY_APP_UPDATE=0 skips checking when installed so
// current can pin an older version. Users download directly; nothing is redistributed.
//
// Older Windows builds lack Linux sharp; the native addon's bundled GLib clashes
// with Electron's and segfaults. Best-effort install puts @img/sharp-wasm32 and
// @emnapi/runtime (sha512-verified) in <dir>/<version>/node_modules (searched
// after asar). Without it, OcrUtils warns and uses the original image. App logo
// is copied to <dir>/<version>/icon.png for the desktop entry.
package main

import (
	"archive/tar"
	"archive/zip"
	"bytes"
	"compress/gzip"
	"context"
	"crypto/sha256"
	"crypto/sha512"
	"encoding/base64"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fetch/runtimecheck"
	"fetch/terminal"
	"fmt"
	"io"
	"io/fs"
	"net/http"
	"os"
	"os/exec"
	"path"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"syscall"
	"time"
)

const (
	packagePlatform = "windows"
	packageArch     = "amd64"
	// Before first install, request an always-outdated version so the reply includes the
	// download URL.
	noVersion    = "0.0.0"
	httpTimeout  = 60 * time.Second
	keepVersions = 2
	// Match the Electron release used by the TiinyOS 1.1.5 bundle.
	electronVersion = runtimecheck.Version
	sharpWasm       = "@img/sharp-wasm32"
	emnapi          = "@emnapi/runtime"
	iconInAsar      = "out/main/tiiny-logo.png"
	userAgent       = "tiinyos-linux"
	maxJSONBytes    = 1 << 20
	maxNpmTarball   = 64 << 20
)

// Endpoints; tests point them at local servers.
var (
	checkURL     = "https://service.online.tiiny-svr.com/update/check_update"
	electronBase = "https://github.com/electron/electron/releases/download/v" + electronVersion
	npmRegistry  = "https://registry.npmjs.org"
	// shortcut: Tiiny's update endpoint offers 1.1.0; refresh this floor when Tiiny Help publishes a newer supported build.
	publishedRelease = release{
		version: "1.1.5",
		url:     "https://files.tiinycdn.com/update/blobs/tiinyos-1.1.5-windows-amd64.exe",
		size:    147772792,
		sha256:  "ff8d2dcd50447bb2841d5279cf81231ad76de018cb8dc55c0d0bacb4c51d8e19",
	}
	// No overall timeout for installer size. The server must start responding within httpTimeout.
	client = &http.Client{Transport: &http.Transport{Proxy: http.ProxyFromEnvironment, ResponseHeaderTimeout: httpTimeout}}
	// extractPackage stages app.asar and its unpacked tree from the installer. Tests
	// replace it.
	extractPackage = extractWindows
)

var metadataTimeout = 10 * time.Second
var transferIdleTimeout = 90 * time.Second

var electronZip = "electron-v" + electronVersion + "-linux-x64.zip"

// versionKey parses 1.0.3, ignoring a leading v and any -/+ suffix.
func versionKey(version string) ([]int, error) {
	core := strings.TrimLeft(strings.TrimSpace(version), "vV")
	core, _, _ = strings.Cut(core, "-")
	core, _, _ = strings.Cut(core, "+")
	var key []int
	for part := range strings.SplitSeq(core, ".") {
		n, err := strconv.Atoi(part)
		if err != nil || n < 0 || part == "" || strings.TrimLeft(part, "0123456789") != "" {
			return nil, fmt.Errorf("not a version: %q", version)
		}
		key = append(key, n)
	}
	return key, nil
}

// newer reports whether version a sorts after b; both must parse.
func newer(a, b string) bool {
	ka, _ := versionKey(a)
	kb, _ := versionKey(b)
	for i := 0; i < len(ka) || i < len(kb); i++ {
		x, y := 0, 0
		if i < len(ka) {
			x = ka[i]
		}
		if i < len(kb) {
			y = kb[i]
		}
		if x != y {
			return x > y
		}
	}
	return false
}

func get(ctx context.Context, url string, body []byte) (*http.Response, error) {
	method := http.MethodGet
	var reader io.Reader
	if body != nil {
		method, reader = http.MethodPost, bytes.NewReader(body)
	}
	req, err := http.NewRequestWithContext(ctx, method, url, reader)
	if err != nil {
		return nil, err
	}
	req.Header.Set("User-Agent", userAgent)
	req.Header.Set("Accept", "application/json")
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	resp, err := client.Do(req)
	if err != nil {
		return nil, err
	}
	if resp.StatusCode != http.StatusOK {
		resp.Body.Close()
		return nil, fmt.Errorf("%s: HTTP %d", url, resp.StatusCode)
	}
	return resp, nil
}

func getJSON(url string, body []byte, into any) error {
	ctx, cancel := context.WithTimeout(context.Background(), metadataTimeout)
	defer cancel()
	resp, err := get(ctx, url, body)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	return json.NewDecoder(io.LimitReader(resp.Body, maxJSONBytes)).Decode(into)
}

type release struct {
	version, url string
	size         int64
	sha256       string
}

// latest returns the newer package offered by the update service, or nil.
func latest(installed string) (*release, error) {
	body, _ := json.Marshal(map[string]string{
		"arch": packageArch, "platform": packagePlatform, "now_version": installed,
		"current_os_version": installed, "current_service_version": installed,
	})
	var doc struct {
		NeedUpdate    bool   `json:"need_update"`
		NewestVersion string `json:"newest_version"`
		DownloadsURL  string `json:"downloads_url"`
		TotalBytes    int64  `json:"total_bytes"`
	}
	if err := getJSON(checkURL, body, &doc); err != nil {
		return nil, fmt.Errorf("update check: %w", err)
	}
	if !doc.NeedUpdate {
		return nil, nil
	}
	if !strings.HasPrefix(doc.DownloadsURL, "https://") || doc.TotalBytes <= 0 {
		return nil, fmt.Errorf("update check: incomplete reply %+v", doc)
	}
	if _, err := versionKey(doc.NewestVersion); err != nil || strings.ContainsAny(doc.NewestVersion, "/\\") || strings.HasPrefix(doc.NewestVersion, ".") {
		return nil, fmt.Errorf("update check: bad version %q", doc.NewestVersion)
	}
	return &release{version: doc.NewestVersion, url: doc.DownloadsURL, size: doc.TotalBytes}, nil
}

// Large downloads have no total deadline. Bound the wait for headers and each body read.
type artifactBody struct {
	io.ReadCloser
	size   int64 // Negative when the server does not say.
	timer  *time.Timer
	cancel context.CancelCauseFunc
}

func (b *artifactBody) Read(p []byte) (int, error) {
	b.timer.Reset(transferIdleTimeout)
	n, err := b.ReadCloser.Read(p)
	b.timer.Stop()
	return n, err
}

func (b *artifactBody) Close() error {
	defer b.cancel(nil)
	return b.ReadCloser.Close()
}

func getArtifact(url string) (*artifactBody, error) {
	ctx, cancel := context.WithCancelCause(context.Background())
	timer := time.AfterFunc(transferIdleTimeout, func() { cancel(errors.New("download timed out waiting for data")) })
	resp, err := get(ctx, url, nil)
	timer.Stop()
	if err != nil {
		cancel(nil)
		return nil, err
	}
	return &artifactBody{ReadCloser: resp.Body, size: resp.ContentLength, timer: timer, cancel: cancel}, nil
}

// download writes url to dest via dest.part; size < 0 skips the check.
func download(m *meter, url, dest string, size int64) error {
	if m.screen == nil {
		logf("downloading %s", url)
	}
	body, err := getArtifact(url)
	if err != nil {
		return err
	}
	defer body.Close()
	part := dest + ".part"
	out, err := os.Create(part)
	if err != nil {
		return err
	}
	total := size
	if total < 0 {
		total = body.size
	}
	m.begin(url, total)
	got, copyErr := io.Copy(io.MultiWriter(out, m), body)
	if err := errors.Join(copyErr, out.Close()); err != nil {
		os.Remove(part)
		return err
	}
	if size >= 0 && got != size {
		os.Remove(part)
		return fmt.Errorf("%s: got %d bytes, expected %d", url, got, size)
	}
	return os.Rename(part, dest)
}

func installedVersion(root string) string {
	link, err := os.Readlink(filepath.Join(root, "current"))
	if err != nil {
		return ""
	}
	if info, err := os.Stat(filepath.Join(root, link, "app.asar")); err != nil || !info.Mode().IsRegular() {
		return ""
	}
	return link
}

// asarFile reads one file from an asar archive (fs.ErrNotExist when absent).
func asarFile(asar, inner string) ([]byte, error) {
	f, err := os.Open(asar)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	// Pickle: 4-byte header pickle size, then its 4-byte payload size, 4-byte JSON length,
	// JSON and padding.
	var prefix [16]byte
	if _, err := io.ReadFull(f, prefix[:]); err != nil {
		return nil, fmt.Errorf("%s: %w", asar, err)
	}
	info, err := f.Stat()
	if err != nil {
		return nil, err
	}
	pickleSize := int64(binary.LittleEndian.Uint32(prefix[4:8]))
	jsonLen := int64(binary.LittleEndian.Uint32(prefix[12:16]))
	if jsonLen > info.Size() {
		return nil, fmt.Errorf("%s: header longer than the file", asar)
	}
	header := make([]byte, jsonLen)
	if _, err := io.ReadFull(f, header); err != nil {
		return nil, fmt.Errorf("%s: header: %w", asar, err)
	}
	type node struct {
		Files  map[string]*node `json:"files"`
		Offset string           `json:"offset"`
		Size   int64            `json:"size"`
	}
	var root node
	if err := json.Unmarshal(header, &root); err != nil {
		return nil, fmt.Errorf("%s: header: %w", asar, err)
	}
	cur := &root
	for part := range strings.SplitSeq(inner, "/") {
		next := cur.Files[part]
		if next == nil {
			return nil, fmt.Errorf("%s in %s: %w", inner, asar, fs.ErrNotExist)
		}
		cur = next
	}
	offset, err := strconv.ParseInt(cur.Offset, 10, 64)
	if err != nil || cur.Files != nil {
		return nil, fmt.Errorf("%s in %s: %w", inner, asar, fs.ErrNotExist)
	}
	if cur.Size < 0 || offset < 0 || cur.Size > info.Size() {
		return nil, fmt.Errorf("%s in %s: bad size or offset", inner, asar)
	}
	data := make([]byte, cur.Size)
	if _, err := f.ReadAt(data, 8+pickleSize+offset); err != nil {
		return nil, fmt.Errorf("%s in %s: %w", inner, asar, err)
	}
	return data, nil
}

type npmPackage struct {
	Name         string            `json:"name"`
	Version      string            `json:"version"`
	Dependencies map[string]string `json:"dependencies"`
	Dist         struct {
		Tarball   string `json:"tarball"`
		Integrity string `json:"integrity"`
	} `json:"dist"`
}

func npmMeta(name, version string) (*npmPackage, error) {
	var meta npmPackage
	if err := getJSON(npmRegistry+"/"+name+"/"+version, nil, &meta); err != nil {
		return nil, err
	}
	return &meta, nil
}

// npmInstall unpacks one registry package into modules/<name> after
// checking its sha512 integrity.
func npmInstall(meta *npmPackage, modules string) error {
	algo, want, _ := strings.Cut(meta.Dist.Integrity, "-")
	if algo != "sha512" {
		return fmt.Errorf("%s: unsupported integrity %q", meta.Name, algo)
	}
	body, err := getArtifact(meta.Dist.Tarball)
	if err != nil {
		return err
	}
	data, err := io.ReadAll(io.LimitReader(body, maxNpmTarball))
	body.Close()
	if err != nil {
		return err
	}
	sum := sha512.Sum512(data)
	if base64.StdEncoding.EncodeToString(sum[:]) != want {
		return fmt.Errorf("%s: tarball does not match its integrity", meta.Name)
	}
	dest := filepath.Join(modules, filepath.FromSlash(meta.Name))
	if err := os.RemoveAll(dest); err != nil {
		return err
	}
	gz, err := gzip.NewReader(bytes.NewReader(data))
	if err != nil {
		return err
	}
	tr := tar.NewReader(gz)
	for {
		hdr, err := tr.Next()
		if errors.Is(err, io.EOF) {
			return nil
		}
		if err != nil {
			return err
		}
		rel, ok := strings.CutPrefix(hdr.Name, "package/")
		if !ok || hdr.Typeflag != tar.TypeReg {
			continue
		}
		target, err := within(dest, rel)
		if err != nil {
			return fmt.Errorf("%s: %w", meta.Name, err)
		}
		if err := writeFile(target, tr, 0o644); err != nil {
			return err
		}
	}
}

// within joins rel under root and rejects paths outside it.
func within(root, rel string) (string, error) {
	clean := path.Clean(rel)
	if path.IsAbs(rel) || clean == "." || clean == ".." || strings.HasPrefix(clean, "../") {
		return "", fmt.Errorf("unsafe path %q", rel)
	}
	return filepath.Join(root, filepath.FromSlash(clean)), nil
}

func writeFile(target string, src io.Reader, mode fs.FileMode) error {
	if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
		return err
	}
	out, err := os.OpenFile(target, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, mode)
	if err != nil {
		return err
	}
	_, copyErr := io.Copy(out, src)
	return errors.Join(copyErr, out.Close())
}

// caretOK reports whether version satisfies wanted (^X.Y.Z or exact).
func caretOK(version, wanted string) bool {
	low, ok := strings.CutPrefix(wanted, "^")
	if !ok {
		return version == wanted
	}
	have, err1 := versionKey(version)
	min, err2 := versionKey(low)
	return err1 == nil && err2 == nil && have[0] == min[0] && !newer(low, version)
}

func addSharpWasm(versionDir string) error {
	raw, err := asarFile(filepath.Join(versionDir, "app.asar"), "node_modules/sharp/package.json")
	if err != nil {
		return err
	}
	var sharp struct {
		Version string `json:"version"`
	}
	if err := json.Unmarshal(raw, &sharp); err != nil {
		return err
	}
	wasm, err := npmMeta(sharpWasm, sharp.Version)
	if err != nil {
		return err
	}
	runtime, err := npmMeta(emnapi, "latest")
	if err != nil {
		return err
	}
	if wanted := wasm.Dependencies[emnapi]; !caretOK(runtime.Version, wanted) {
		return fmt.Errorf("%s %s does not satisfy %q", emnapi, runtime.Version, wanted)
	}
	stage := filepath.Join(versionDir, ".node_modules.tmp")
	os.RemoveAll(stage)
	if err := npmInstall(wasm, stage); err != nil {
		return err
	}
	if err := npmInstall(runtime, stage); err != nil {
		return err
	}
	final := filepath.Join(versionDir, "node_modules")
	if err := os.RemoveAll(final); err != nil {
		return err
	}
	logf("added %s %s and %s %s", sharpWasm, sharp.Version, emnapi, runtime.Version)
	return os.Rename(stage, final)
}

// addExtras adds the icon and WebAssembly sharp, each once per version.
func addExtras(versionDir string) {
	icon := filepath.Join(versionDir, "icon.png")
	if _, err := os.Stat(icon); err != nil {
		asar := filepath.Join(versionDir, "app.asar")
		data, err := asarFile(asar, "dist/main/product-icon.png")
		if errors.Is(err, fs.ErrNotExist) {
			data, err = asarFile(asar, iconInAsar)
		}
		if err == nil {
			err = os.WriteFile(icon, data, 0o644)
		}
		if err != nil {
			logf("no icon: %v", err)
		}
	}
	// The new bundle no longer includes sharp.
	if _, err := asarFile(filepath.Join(versionDir, "app.asar"), "dist/main/index.js"); err == nil {
		return
	}
	if _, err := os.Stat(filepath.Join(versionDir, "node_modules", filepath.FromSlash(sharpWasm))); err != nil {
		if err := addSharpWasm(versionDir); err != nil {
			logf("image module not added, the app runs without it: %v", err)
		}
	}
}

func sha256File(name string) (string, int64, error) {
	f, err := os.Open(name)
	if err != nil {
		return "", 0, err
	}
	defer f.Close()
	h := sha256.New()
	n, err := io.Copy(h, f)
	return hex.EncodeToString(h.Sum(nil)), n, err
}

func unpackApp(pkg, stage string, rel *release) (map[string]any, error) {
	if rel.sha256 != "" {
		got, _, err := sha256File(pkg)
		if err != nil {
			return nil, err
		}
		if got != rel.sha256 {
			return nil, fmt.Errorf("%s: SHA-256 mismatch", pkg)
		}
	}
	manifest, err := extractPackage(pkg, stage)
	if err != nil {
		return nil, err
	}
	asar := filepath.Join(stage, "app.asar")
	_, err = asarFile(asar, "dist/main/index.js")
	if errors.Is(err, fs.ErrNotExist) {
		_, err = asarFile(asar, "out/main/index.js")
	}
	if err != nil {
		return nil, fmt.Errorf("app.asar main entry: %w", err)
	}
	return manifest, nil
}

func install(root string, rel *release) error {
	m := watch("TiinyOS " + rel.version)
	defer m.stop()
	m.started = func(total int64) { announceDownload(root, "TiinyOS "+rel.version, total) }
	downloads := filepath.Join(root, "download")
	if err := os.MkdirAll(downloads, 0o755); err != nil {
		return err
	}
	pkg := filepath.Join(downloads, path.Base(rel.url))
	stage := filepath.Join(root, "."+rel.version+".tmp")
	defer os.RemoveAll(stage)
	info, err := os.Stat(pkg)
	cached := err == nil && info.Mode().IsRegular() && info.Size() == rel.size
	marker := filepath.Join(downloads, ".incompatible")
	electron := os.Getenv("TIINY_ELECTRON")
	if cached && rel.sha256 == "" && electron != "" && rejected(marker, rejectionKey(rel, pkg, electron)) {
		return fmt.Errorf("TiinyOS %s previously failed compatibility checks, retry within 24 hours", rel.version)
	}
	var manifest map[string]any
	for {
		if err := os.RemoveAll(stage); err != nil {
			return err
		}
		if !cached {
			if err := download(m, rel.url, pkg, rel.size); err != nil {
				return err
			}
		}
		m.work("unpacking")
		manifest, err = unpackApp(pkg, stage, rel)
		if err == nil {
			break
		}
		if removeErr := os.Remove(pkg); removeErr != nil {
			return errors.Join(err, removeErr)
		}
		if !cached {
			return err
		}
		logf("cached installer rejected, fetching a fresh copy: %v", err)
		cached = false
	}
	// Only probe unpinned updates. Keep the installer for a later launcher retry.
	if electron != "" && rel.sha256 == "" {
		m.work("checking")
		self, err := os.Executable()
		if err != nil {
			return err
		}
		ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
		defer cancel()
		cmd := exec.CommandContext(ctx, electron, "--experimental-vm-modules",
			filepath.Join(filepath.Dir(self), "check-update.js"), filepath.Join(stage, "app.asar"))
		cmd.Env = append(os.Environ(), "ELECTRON_RUN_AS_NODE=1")
		if output, err := cmd.CombinedOutput(); err != nil {
			if cmd.ProcessState != nil && cmd.ProcessState.ExitCode() == 42 {
				if key := rejectionKey(rel, pkg, electron); key != "" {
					if err := saveRejection(marker, key); err != nil {
						logf("cannot save compatibility result: %v", err)
					}
				}
			}
			return fmt.Errorf("TiinyOS %s compatibility check: %w: %.1000s", rel.version, err, output)
		}
	}
	if electron != "" && rel.sha256 == "" {
		os.Remove(marker)
	}
	manifest["version"], manifest["url"] = rel.version, rel.url
	doc, _ := json.MarshalIndent(manifest, "", "  ")
	if err := os.WriteFile(filepath.Join(stage, "manifest.json"), append(doc, '\n'), 0o644); err != nil {
		return err
	}
	final := filepath.Join(root, rel.version)
	if err := os.RemoveAll(final); err != nil {
		return err
	}
	if err := os.Rename(stage, final); err != nil {
		return err
	}
	link := filepath.Join(root, ".current.tmp")
	os.Remove(link)
	if err := os.Symlink(rel.version, link); err != nil {
		return err
	}
	if err := os.Rename(link, filepath.Join(root, "current")); err != nil {
		return err
	}
	m.done("installed")
	if err := os.Remove(pkg); err != nil {
		logf("could not remove installed package: %v", err)
	}
	return nil
}

// prune keeps current and the keepVersions newest version directories.
func prune(root string) error {
	entries, err := os.ReadDir(root)
	if err != nil {
		return err
	}
	var versions []string
	for _, e := range entries {
		if _, err := versionKey(e.Name()); err == nil && e.IsDir() {
			versions = append(versions, e.Name())
		}
	}
	sort.Slice(versions, func(i, j int) bool { return newer(versions[i], versions[j]) })
	keep := map[string]bool{installedVersion(root): true}
	for i := 0; i < len(versions) && i < keepVersions; i++ {
		keep[versions[i]] = true
	}
	for _, v := range versions {
		if !keep[v] {
			if err := os.RemoveAll(filepath.Join(root, v)); err != nil {
				return err
			}
		}
	}
	return nil
}

// App and Electron installs share downloads and staging paths across launchers.
func lockInstallRoot(root string) (*os.File, error) {
	if err := os.MkdirAll(root, 0o755); err != nil {
		return nil, err
	}
	dir, err := os.Open(root)
	if err != nil {
		return nil, err
	}
	if terminal.On(os.Stderr) != nil && syscall.Flock(int(dir.Fd()), syscall.LOCK_EX|syscall.LOCK_NB) == syscall.EWOULDBLOCK {
		logf("waiting for another TiinyOS start to finish its download")
	}
	if err := syscall.Flock(int(dir.Fd()), syscall.LOCK_EX); err != nil {
		dir.Close()
		return nil, err
	}
	return dir, nil
}

func app(root string) (string, error) {
	dirLock, err := lockInstallRoot(root)
	if err != nil {
		return "", err
	}
	defer dirLock.Close()
	have := installedVersion(root)
	_, pinErr := os.Lstat(filepath.Join(root, ".pinned"))
	if have == "" || os.IsNotExist(pinErr) && os.Getenv("TIINY_APP_UPDATE") != "0" {
		err := func() error {
			from := have
			if from == "" {
				from = noVersion
			}
			rel, err := latest(from)
			if publishedRelease.version != "" && newer(publishedRelease.version, from) &&
				(rel == nil || !newer(rel.version, publishedRelease.version)) {
				rel, err = &publishedRelease, nil
			}
			if err != nil || rel == nil || have != "" && !newer(rel.version, have) {
				return err
			}
			if err := install(root, rel); err != nil {
				if have != "" && announced() {
					settleNotice("TiinyOS was not updated", "Version "+have+" opens instead.")
				}
				if have != "" || publishedRelease.sha256 == "" || !newer(rel.version, publishedRelease.version) {
					return err
				}
				logf("first install of %s failed, trying verified release %s: %v", rel.version, publishedRelease.version, err)
				if fallbackErr := install(root, &publishedRelease); fallbackErr != nil {
					return errors.Join(err, fallbackErr)
				}
			}
			if err := prune(root); err != nil {
				logf("could not prune old versions: %v", err)
			}
			return nil
		}()
		if err != nil && have == "" {
			return "", fmt.Errorf("no TiinyOS installed and the download failed: %w", err)
		}
		if err != nil {
			logf("update failed, staying on %s: %v", have, err)
		}
	}
	version := installedVersion(root)
	if version == "" {
		return "", errors.New("no TiinyOS installed")
	}
	dir := filepath.Join(root, version)
	addExtras(dir)
	return dir, nil
}

func electron(root string) (string, error) {
	dirLock, err := lockInstallRoot(root)
	if err != nil {
		return "", err
	}
	defer dirLock.Close()
	target := filepath.Join(root, "electron-"+electronVersion)
	binary := filepath.Join(target, "electron")
	if runtimecheck.Check(target) == nil {
		return binary, nil
	}
	// Rename a runtime to ready only after verification and extraction. An interrupted
	// replacement can finish offline on the next start.
	ready := filepath.Join(root, ".electron-"+electronVersion+".ready")
	m := watch("Electron " + electronVersion)
	defer m.stop()
	if runtimecheck.Check(ready) != nil {
		if err := prepareElectron(m, root, ready); err != nil {
			return "", err
		}
	}
	if err := os.RemoveAll(target); err != nil {
		return "", err
	}
	if err := os.Rename(ready, target); err != nil {
		return "", err
	}
	m.done("installed")
	return binary, nil
}

func prepareElectron(m *meter, root, ready string) error {
	archive := filepath.Join(root, electronZip)
	m.started = func(total int64) { announceDownload(root, "Electron "+electronVersion, total) }
	if err := download(m, electronBase+"/"+electronZip, archive, -1); err != nil {
		return err
	}
	m.work("unpacking")
	defer os.Remove(archive)
	ctx, cancel := context.WithTimeout(context.Background(), metadataTimeout)
	defer cancel()
	resp, err := get(ctx, electronBase+"/SHASUMS256.txt", nil)
	if err != nil {
		return err
	}
	sums, err := io.ReadAll(io.LimitReader(resp.Body, maxJSONBytes))
	resp.Body.Close()
	if err != nil {
		return err
	}
	want := ""
	for line := range strings.SplitSeq(string(sums), "\n") {
		if fields := strings.Fields(line); len(fields) == 2 && fields[1] == "*"+electronZip {
			want = fields[0]
		}
	}
	got, _, err := sha256File(archive)
	if err != nil {
		return err
	}
	if want == "" || got != want {
		return fmt.Errorf("%s does not match SHASUMS256.txt", electronZip)
	}
	stage := filepath.Join(root, ".electron-"+electronVersion+".tmp")
	if err := os.RemoveAll(stage); err != nil {
		return err
	}
	defer os.RemoveAll(stage)
	if err := unzip(archive, stage); err != nil {
		return err
	}
	if err := runtimecheck.Check(stage); err != nil {
		return fmt.Errorf("unusable Electron package: %w", err)
	}
	if err := os.RemoveAll(ready); err != nil {
		return err
	}
	return os.Rename(stage, ready)
}

// unzip extracts into dest, preserves modes and symlinks, and rejects paths outside
// dest.
func unzip(archive, dest string) error {
	zr, err := zip.OpenReader(archive)
	if err != nil {
		return err
	}
	defer zr.Close()
	for _, f := range zr.File {
		target, err := within(dest, f.Name)
		if err != nil {
			return err
		}
		mode := f.Mode()
		switch {
		case mode.IsDir():
			err = os.MkdirAll(target, 0o755)
		case mode&fs.ModeSymlink != 0:
			err = unzipLink(f, target)
		default:
			err = unzipFile(f, target, mode.Perm())
		}
		if err != nil {
			return err
		}
	}
	return nil
}

func unzipFile(f *zip.File, target string, perm fs.FileMode) error {
	src, err := f.Open()
	if err != nil {
		return err
	}
	defer src.Close()
	if perm == 0 {
		perm = 0o644
	}
	return writeFile(target, src, perm)
}

func unzipLink(f *zip.File, target string) error {
	src, err := f.Open()
	if err != nil {
		return err
	}
	dest, err := io.ReadAll(io.LimitReader(src, 4096))
	src.Close()
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
		return err
	}
	return os.Symlink(string(dest), target)
}

// sevenZip is the 7zz shipped next to this executable.
func sevenZip() (string, error) {
	self, err := os.Executable()
	if err != nil {
		return "", err
	}
	return filepath.Join(filepath.Dir(self), "7zz"), nil
}

// run7z invokes 7-Zip (7zz) beside fetch because Go has no NSIS reader.
func run7z(args ...string) error {
	bin, err := sevenZip()
	if err != nil {
		return err
	}
	out, err := exec.Command(bin, args...).CombinedOutput()
	if err != nil {
		return fmt.Errorf("7zz %s: %v: %s", strings.Join(args, " "), err, strings.TrimSpace(string(out)))
	}
	return nil
}

// extractWindows stages app.asar and app.asar.unpacked from the NSIS installer and
// reports its findings.
func extractWindows(pkg, stage string) (map[string]any, error) {
	head := make([]byte, 2)
	if f, err := os.Open(pkg); err == nil {
		_, err = io.ReadFull(f, head)
		f.Close()
		if err != nil || string(head) != "MZ" {
			return nil, fmt.Errorf("%s is not a Windows installer", pkg)
		}
	} else {
		return nil, err
	}
	// Extract beside stage to keep hundreds of MB out of /tmp.
	work, err := os.MkdirTemp(filepath.Dir(stage), ".tiiny-extract-")
	if err != nil {
		return nil, err
	}
	defer os.RemoveAll(work)
	if err := run7z("x", "-y", "-o"+work, pkg, "$PLUGINSDIR/app-64.7z"); err != nil {
		return nil, err
	}
	archives := findNamed(work, func(name string, dir bool) bool { return !dir && strings.HasSuffix(name, ".7z") })
	if len(archives) != 1 {
		return nil, fmt.Errorf("expected one payload archive, found %v", archives)
	}
	appRoot := filepath.Join(work, "app")
	if err := run7z("x", "-y", "-o"+appRoot, archives[0]); err != nil {
		return nil, err
	}
	asars := findNamed(appRoot, func(name string, dir bool) bool { return !dir && name == "app.asar" })
	if len(asars) != 1 {
		return nil, fmt.Errorf("expected one app.asar, found %v", asars)
	}
	if err := os.MkdirAll(stage, 0o755); err != nil {
		return nil, err
	}
	if err := copyTree(asars[0], filepath.Join(stage, "app.asar")); err != nil {
		return nil, err
	}
	manifest := map[string]any{"kind": "windows-nsis", "package": filepath.Base(pkg)}
	manifest["app.asar"], _ = filepath.Rel(appRoot, asars[0])
	manifest["app.asar.unpacked"] = ""
	if unpacked := findNamed(appRoot, func(name string, dir bool) bool { return dir && name == "app.asar.unpacked" }); len(unpacked) > 0 {
		if err := copyTree(unpacked[0], filepath.Join(stage, "app.asar.unpacked")); err != nil {
			return nil, err
		}
		manifest["app.asar.unpacked"], _ = filepath.Rel(appRoot, unpacked[0])
	}
	installer := filepath.Join(appRoot, nestedService)
	if _, err := os.Stat(installer); err == nil {
		if err := unpackServiceDocs(installer, work, filepath.Join(stage, "service-docs")); err != nil {
			logf("service docs unavailable: %v", err)
		}
	}
	var errs []error
	manifest["asar_sha256"], manifest["asar_bytes"], err = sha256File(asars[0])
	errs = append(errs, err)
	manifest["package_sha256"], manifest["package_bytes"], err = sha256File(pkg)
	errs = append(errs, err)
	return manifest, errors.Join(errs...)
}

func findNamed(root string, match func(name string, dir bool) bool) []string {
	var found []string
	filepath.WalkDir(root, func(p string, d fs.DirEntry, err error) error {
		if err == nil && match(d.Name(), d.IsDir()) {
			found = append(found, p)
		}
		return err
	})
	return found
}

// copyTree copies a file or directory, keeping modes and symlinks.
func copyTree(src, dst string) error {
	return filepath.WalkDir(src, func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		rel, _ := filepath.Rel(src, p)
		target := filepath.Join(dst, rel)
		info, err := d.Info()
		if err != nil {
			return err
		}
		switch {
		case d.IsDir():
			return os.MkdirAll(target, 0o755)
		case info.Mode()&fs.ModeSymlink != 0:
			link, err := os.Readlink(p)
			if err != nil {
				return err
			}
			return os.Symlink(link, target)
		default:
			in, err := os.Open(p)
			if err != nil {
				return err
			}
			defer in.Close()
			return writeFile(target, in, info.Mode().Perm())
		}
	})
}

func main() {
	if len(os.Args) == 4 && os.Args[1] == "check" {
		if err := json.NewEncoder(os.Stdout).Encode(checkUpdates(os.Args[2], os.Args[3])); err != nil {
			logf("%v", err)
			os.Exit(1)
		}
		return
	}
	if len(os.Args) > 4 && os.Args[1] == "curl" {
		os.Exit(followCurl(os.Args[2], os.Args[3], os.Args[4:]))
	}
	if len(os.Args) != 3 {
		fmt.Fprintln(os.Stderr, "usage: fetch app|electron|docs|candidate|pinned DIR or fetch check DIR VERSION or fetch curl NAME FILE ARGS...")
		os.Exit(2)
	}
	root, err := filepath.Abs(os.Args[2])
	if err == nil {
		var out string
		switch os.Args[1] {
		case "app":
			out, err = app(root)
		case "docs":
			client.Timeout = 3 * time.Minute
			err = restoreServiceDocs(root)
			out = filepath.Join(root, "service-docs")
		case "candidate", "pinned":
			out, err = probe(root, os.Args[1] == "pinned")
		case "electron":
			out, err = electron(root)
		default:
			fmt.Fprintln(os.Stderr, "unknown fetch operation")
			os.Exit(2)
		}
		if err == nil {
			if os.Args[1] == "app" && announced() {
				settleNotice("TiinyOS is ready", "The window opens now.")
			}
			fmt.Println(out)
			return
		}
		settleNotice("TiinyOS could not be installed", "Check the network and free disk space, then start it again. Run tiinyos in a terminal to see the reason.")
	}
	logf("%v", err)
	os.Exit(1)
}
