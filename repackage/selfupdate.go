package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	goversion "go/version"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"syscall"
	"time"
)

const (
	updateLimit = 10 * time.Minute
	// A larger launcher is a mistake or an attack.
	maxLauncherBytes = 256 << 20
)

// Tests point this at a local server.
var releases = "https://github.com/maci0/tiinyos-linux/releases"

var releaseTag = regexp.MustCompile(`^v[0-9]+\.[0-9]+\.[0-9]+$`)

// Release files come from GitHub over HTTPS, also after a redirect.
func trustedURL(u *url.URL) error {
	host := u.Hostname()
	if base, err := url.Parse(releases); err == nil && u.Scheme == base.Scheme && u.Host == base.Host {
		return nil
	}
	if u.Scheme == "https" && (host == "github.com" || strings.HasSuffix(host, ".githubusercontent.com")) {
		return nil
	}
	return fmt.Errorf("release redirected to an untrusted address on %q", host)
}

var releaseClient = &http.Client{CheckRedirect: func(req *http.Request, via []*http.Request) error {
	if len(via) >= 10 {
		return errors.New("too many redirects")
	}
	return trustedURL(req.URL)
}}

// latestLauncher reads the tag from the release page's redirect, which the GitHub API's
// hourly limit does not cover.
func latestLauncher(ctx context.Context) (string, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodHead, releases+"/latest", nil)
	if err != nil {
		return "", err
	}
	once := &http.Client{CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	resp, err := once.Do(req)
	if err != nil {
		return "", err
	}
	resp.Body.Close()
	target, err := resp.Location()
	if err != nil {
		return "", fmt.Errorf("%s/latest answered %s without a release", releases, resp.Status)
	}
	tag, ok := strings.CutPrefix(target.String(), releases+"/tag/")
	if !ok || !releaseTag.MatchString(tag) {
		return "", fmt.Errorf("%s/latest does not lead to a release", releases)
	}
	return strings.TrimPrefix(tag, "v"), nil
}

// fetchRelease copies one release file to w and returns its SHA-256.
func fetchRelease(ctx context.Context, tag, name string, limit int64, w io.Writer) (string, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, releases+"/download/"+tag+"/"+name, nil)
	if err != nil {
		return "", err
	}
	resp, err := releaseClient.Do(req)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return "", fmt.Errorf("%s: %s", name, resp.Status)
	}
	sum := sha256.New()
	n, err := io.Copy(io.MultiWriter(w, sum), io.LimitReader(resp.Body, limit+1))
	if err != nil {
		return "", fmt.Errorf("%s: %w", name, err)
	}
	if n > limit {
		return "", fmt.Errorf("%s is larger than %d bytes", name, limit)
	}
	return hex.EncodeToString(sum.Sum(nil)), nil
}

func listedSum(listing, name string) (string, error) {
	for line := range strings.Lines(listing) {
		if f := strings.Fields(line); len(f) == 2 && strings.TrimPrefix(f[1], "*") == name && len(f[0]) == sha256.Size*2 {
			return strings.ToLower(f[0]), nil
		}
	}
	return "", fmt.Errorf("SHA256SUMS does not list %s", name)
}

// launcherPath is the file that starts this launcher: the AppImage, or the executable.
func launcherPath() (path string, image bool, err error) {
	if image := os.Getenv("TIINY_APPIMAGE_PATH"); filepath.IsAbs(image) && image == os.Getenv("APPIMAGE") {
		return image, true, nil
	}
	path, err = os.Executable()
	return path, false, err
}

// packaged reports whether a package manager owns path.
func packaged(path string) bool {
	return strings.HasPrefix(path, "/usr/") && !strings.HasPrefix(path, "/usr/local/")
}

// replaceLauncher installs a verified release over path and keeps the old file as
// path.previous. A failure leaves path as it was.
func replaceLauncher(ctx context.Context, path, latest string, image bool) error {
	asset := "tiinyos"
	if image {
		asset = "TiinyOS-" + latest + "-x86_64.AppImage"
	}
	dir := filepath.Dir(path)
	lock, err := os.Open(dir)
	if err != nil {
		return err
	}
	defer lock.Close()
	if err := syscall.Flock(int(lock.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		return fmt.Errorf("another update of %s is running: %w", path, err)
	}
	var listing strings.Builder
	if _, err := fetchRelease(ctx, "v"+latest, "SHA256SUMS", 1<<20, &listing); err != nil {
		return err
	}
	want, err := listedSum(listing.String(), asset)
	if err != nil {
		return err
	}
	next, err := os.CreateTemp(dir, ".tiinyos-update-*")
	if err != nil {
		return err
	}
	defer os.Remove(next.Name()) // Gone already once renamed.
	got, err := fetchRelease(ctx, "v"+latest, asset, maxLauncherBytes, next)
	if err == nil && got != want {
		err = fmt.Errorf("%s does not match its checksum", asset)
	}
	if err == nil {
		err = next.Chmod(0o755)
	}
	if err == nil {
		err = next.Sync()
	}
	if err := errors.Join(err, next.Close()); err != nil {
		return err
	}
	// A second link keeps path in place at every moment.
	previous := path + ".previous"
	if err := os.Remove(previous); err != nil && !os.IsNotExist(err) {
		return err
	}
	if err := os.Link(path, previous); err != nil {
		return fmt.Errorf("cannot keep the old launcher: %w", err)
	}
	return os.Rename(next.Name(), path)
}

func updateLauncher() {
	ctx, cancel := context.WithTimeout(context.Background(), updateLimit)
	defer cancel()
	stop := func(err error) {
		fail(1, "failed", "update failed: "+err.Error(), "The installed launcher is unchanged. Check the network, or download it from "+releasePage)
	}
	latest, err := latestLauncher(ctx)
	if err != nil {
		stop(err)
	}
	installed := version
	updated := goversion.Compare("go"+latest, "go"+version) > 0
	path, image, err := launcherPath()
	if err == nil {
		path, err = filepath.EvalSymlinks(path)
	}
	if err != nil {
		stop(err)
	}
	if updated {
		if !image && packaged(path) {
			fail(1, "failed", latest+" is available, but a package manager owns "+path, "Install the new package from "+releasePage)
		}
		if !structured {
			fmt.Fprintf(os.Stderr, "Downloading launcher %s\n", latest)
		}
		if err := replaceLauncher(ctx, path, latest, image); err != nil {
			stop(err)
		}
		installed = latest
	}
	switch p := openPage(); {
	case structured:
		emit(object{"items": []object{{"component": "launcher", "installed": installed, "latest": latest, "available": false, "updated": updated}}})
	case p != nil && updated:
		p.text("Updated the launcher from " + version + " to " + latest + ". The next start uses it.")
		p.text("The old one is " + path + ".previous.")
		p.print()
	case p != nil:
		p.text("The launcher is current (" + version + "). TiinyOS updates itself when it starts.")
		p.print()
	default:
		fmt.Printf("launcher  installed %s  latest %s  updated %t\n", installed, latest, updated)
	}
}
