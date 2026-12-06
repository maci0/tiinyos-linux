package main

import (
	"bytes"
	_ "embed"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"maps"
	"net/http"
	"os"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
)

// Linux entries for Agent Store integrations. The box's store metadata
// (agent-services /api/services/apps/metadata) lists desktop
// integrations for macOS and Windows only. For a tool with an official
// Linux build, pcsvr adds a linux-x86-64 platform: Tiiny's macOS script
// bundle (the app downloads it from Tiiny, as on macOS) with the tool
// download pointed at the project's own Linux release. main.js swaps in
// this launcher's Linux scripts where the macOS ones cannot run. An entry
// is added only while Tiiny's macOS bundle is for the pinned version.

const (
	storeMetadataHost = "agent-services.api.tiiny"
	storeMetadataPath = "/api/services/apps/metadata"
	linuxPlatform     = "linux-x86-64"
	bundlePlatform    = "darwin-arm64"
	maxStoreMetadata  = 8 << 20
	storeSnapshot     = "agent-store-snapshot.json"
	maxStoreSnapshot  = 1 << 20
)

//go:embed store-catalog.json
var packagedStoreCatalog []byte

// linuxArtifact is a tool's official Linux build. bundleVersion is the
// version of Tiiny's macOS bundle (its artifact.version) it pairs with;
// version is the upstream release. An entry without a url reuses the
// macOS bundle's download, for a platform-neutral installer.
type linuxArtifact struct {
	appID, bundleVersion, version, filename, url, sha256 string
	size                                                 int64
}

var linuxArtifacts = []linuxArtifact{
	{
		appID: "opencode", bundleVersion: "v1.18.35", version: "v1.18.35", filename: "opencode-linux-x64.tar.gz",
		url:    "https://github.com/anomalyco/opencode/releases/download/v1.18.35/opencode-linux-x64.tar.gz",
		sha256: "c8f888b451f5494a18f858fffb0e0b68f4e4baa9c241761c5f206884f0fa640d", size: 60669097,
	},
	{
		appID: "pi", bundleVersion: "v1.1.0", version: "v1.1.0", filename: "pi-linux-x64.tar.gz",
		url:    "https://github.com/earendil-works/pi/releases/download/v1.1.0/pi-linux-x64.tar.gz",
		sha256: "3faa94666cd3849d37af320ff749407d0271b07a9b94f420c87e30866e10e289", size: 42576785,
	},
	{
		appID: "goose", bundleVersion: "v1.54.0", version: "v1.54.0", filename: "goose_1.54.0_amd64.deb",
		url:    "https://github.com/aaif-goose/goose/releases/download/v1.54.0/goose_1.54.0_amd64.deb",
		sha256: "3ae99baeb83b5544571e4a443952a81a11b27de97964ad5c4dce10334cf83f0a", size: 167300616,
	},
	{
		appID: "cline", bundleVersion: "v0.0.48", version: "v0.0.48", filename: "Cline_0.0.48_amd64.deb",
		url:    "https://github.com/cline/cline/releases/download/desktop-v0.0.48/Cline_0.0.48_amd64.deb",
		sha256: "72cb599004b4cbba2643b0a0344ddde3fe8d8569b1f59de6f3d559561b42a520", size: 170534396,
	},
	// The Meeting launcher pairs the shared Electron app with its Linux runtime.
	{appID: "tiiny-meeting", bundleVersion: "1.1.2", version: "1.1.2", filename: "TiinyMeeting-1.1.2-mac-arm64.zip",
		url: "https://tiiny-agent-store-public.tiiny.cloud/aibox-app/blobs/desktop-releases/68230f399a8e90da2234ba266bd9b342efdf155b9b77ecbaeab565b5c56d4292/TiinyMeeting-1.1.2-mac-arm64.zip", sha256: "68230f399a8e90da2234ba266bd9b342efdf155b9b77ecbaeab565b5c56d4292", size: 132001050},
	// The download is OpenClaw's own install script, which supports Linux.
	{appID: "Openclaw", bundleVersion: "v2026.9.9"},
}

func isStoreMetadata(req *http.Request) bool {
	return hostOnly(req.Host) == storeMetadataHost && req.URL.Path == storeMetadataPath
}

// The firmware reads public Store metadata here. Package downloads have a separate device API.
const publicCatalogURL = "https://webagent.tiinycdn.com/apps/metadata"

type publisherCatalog struct {
	url         string
	mu          sync.Mutex
	refreshing  chan struct{}
	nextCheck   time.Time
	pendingSave []byte
	retrySave   time.Time
	raw         []byte
	source      string
}

var publisherClient = &http.Client{
	Timeout:       4 * time.Second,
	CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
}

func (c *publisherCatalog) read() ([]byte, string) {
	if c == nil {
		return nil, ""
	}
	if done := c.refreshInBackground(); done != nil {
		select {
		case <-done:
		case <-time.After(750 * time.Millisecond):
		}
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.raw, c.source
}

// Keep the offline copy current without delaying a working device response.
func (c *publisherCatalog) refreshInBackground() <-chan struct{} {
	if c == nil {
		return nil
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.refreshing != nil {
		return c.refreshing
	}
	check := !time.Now().Before(c.nextCheck)
	if !check && (c.pendingSave == nil || time.Now().Before(c.retrySave)) {
		return nil
	}
	if check {
		c.source = "snapshot"
	}
	done := make(chan struct{})
	c.refreshing = done
	go func() {
		var published, patched []byte
		if check {
			published, patched = c.fetch()
		}
		// Only this worker accesses pending saves until the refresh completes.
		if published != nil {
			c.pendingSave = published
			c.retrySave = time.Time{}
		}
		c.saveSnapshot()
		c.mu.Lock()
		if patched != nil {
			c.raw, c.source = patched, "publisher"
			c.nextCheck = time.Now().Add(15 * time.Minute)
		} else if check {
			c.nextCheck = time.Now().Add(time.Minute)
		}
		c.refreshing = nil
		close(done)
		c.mu.Unlock()
	}()
	return done
}

func (c *publisherCatalog) fetch() ([]byte, []byte) {
	// This request carries no device headers, credentials, or query parameters.
	res, err := publisherClient.Get(c.url)
	if err != nil {
		return nil, nil
	}
	defer res.Body.Close()
	if res.StatusCode != http.StatusOK || res.ContentLength > maxStoreSnapshot {
		return nil, nil
	}
	raw, err := io.ReadAll(io.LimitReader(res.Body, maxStoreSnapshot+1))
	if err != nil || !validStoreSnapshot(raw, false) {
		return nil, nil
	}
	patched, _, err := withLinuxIntegrations(raw, false)
	if err != nil || len(patched) > maxStoreSnapshot {
		return nil, nil
	}
	return raw, patched
}

// Persist the public document so future launchers can apply their own Linux package pins.
func (c *publisherCatalog) saveSnapshot() {
	if c.pendingSave == nil || time.Now().Before(c.retrySave) {
		return
	}
	raw := c.pendingSave
	if err := editProfileFileWithLock(".", storeSnapshot, syscall.LOCK_EX|syscall.LOCK_NB, func(f *os.File, err error) ([]byte, error) {
		if os.IsNotExist(err) {
			return raw, nil
		}
		if err != nil {
			return nil, err
		}
		info, err := f.Stat()
		if err != nil {
			return nil, err
		}
		if !info.Mode().IsRegular() {
			return nil, fmt.Errorf("catalog snapshot is not a regular file")
		}
		saved, err := io.ReadAll(io.LimitReader(f, maxStoreSnapshot+1))
		if err != nil || bytes.Equal(saved, raw) {
			return nil, err
		}
		return raw, nil
	}); err != nil {
		c.retrySave = time.Now().Add(time.Minute)
		log.Printf("store: unable to save public catalog: %v", err)
		return
	}
	c.pendingSave = nil
}

// serveStoreMetadata falls back to publisher metadata when the box catalog is unavailable. Authentication failures pass through.
func serveStoreMetadata(resp *http.Response, publisher *publisherCatalog) error {
	switch resp.StatusCode {
	case http.StatusOK:
		if strings.HasPrefix(resp.Request.Header.Get("Authorization"), "Bearer ") {
			publisher.refreshInBackground()
		}
		return patchStoreMetadata(resp, false)
	case http.StatusNotFound, http.StatusBadGateway, http.StatusServiceUnavailable, http.StatusGatewayTimeout:
	default:
		return nil
	}
	if !strings.HasPrefix(resp.Request.Header.Get("Authorization"), "Bearer ") {
		return nil
	}
	raw, source := publisher.read()
	if raw == nil {
		raw, source = fallbackStoreCatalog()
		if patched, _, err := withLinuxIntegrations(raw, false); err == nil && len(patched) <= maxStoreSnapshot {
			raw = patched
		}
	}
	resp.Body.Close()
	resp.StatusCode = http.StatusOK
	resp.Status = "200 OK"
	resp.Body = io.NopCloser(bytes.NewReader(raw))
	resp.ContentLength = int64(len(raw))
	resp.Header = http.Header{
		"Content-Type":                  {"application/json"},
		"Content-Length":                {strconv.Itoa(len(raw))},
		"Cache-Control":                 {"no-store"},
		serviceSourceHeader:             {"pc-service"},
		"X-Tiiny-Catalog-Source":        {source},
		"Access-Control-Expose-Headers": {serviceSourceHeader + ", X-Tiiny-Catalog-Source"},
	}
	log.Printf("store: served %s catalog", source)
	return nil
}

func validStoreSnapshot(raw []byte, allowLegacy bool) bool {
	var catalog struct {
		Apps []struct {
			ID   string `json:"app_id"`
			Name string `json:"app_name"`
		} `json:"app"`
		Bodies   []json.RawMessage `json:"integration_body"`
		Carousel []json.RawMessage `json:"carousel"`
	}
	// The desktop accepts an omitted carousel as empty and rejects an explicit null.
	catalog.Carousel = []json.RawMessage{}
	if len(raw) > maxStoreSnapshot || json.Unmarshal(raw, &catalog) != nil ||
		catalog.Apps == nil || len(catalog.Apps) > 512 || catalog.Carousel == nil || len(catalog.Carousel) > 32 {
		return false
	}
	legacy := allowLegacy && catalog.Bodies == nil && len(catalog.Apps) > 0
	if !legacy && catalog.Bodies == nil {
		return false
	}
	seen := make(map[string]bool, len(catalog.Apps))
	for _, app := range catalog.Apps {
		if app.ID == "" || (!legacy && app.Name == "") || seen[app.ID] {
			return false
		}
		seen[app.ID] = true
	}
	return true
}

func fallbackStoreCatalog() ([]byte, string) {
	file, err := os.OpenFile(storeSnapshot, os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
	if err == nil {
		defer file.Close()
		info, err := file.Stat()
		if err != nil || !info.Mode().IsRegular() || info.Size() > maxStoreSnapshot {
			return packagedStoreCatalog, "packaged"
		}
		raw, err := io.ReadAll(io.LimitReader(file, maxStoreSnapshot+1))
		if err == nil && validStoreSnapshot(raw, true) {
			return raw, "snapshot"
		}
	}
	return packagedStoreCatalog, "packaged"
}

// hostOnly is host without a port.
func hostOnly(host string) string {
	if name, _, ok := strings.Cut(host, ":"); ok {
		return name
	}
	return host
}

// patchStoreMetadata replaces resp's body with the metadata plus the
// Linux entries. A body it cannot read as plain JSON passes unchanged.
func patchStoreMetadata(resp *http.Response, legacyBundles bool) error {
	return patchJSONResponse(resp, maxStoreMetadata, func(raw []byte) []byte {
		out, added, err := withLinuxIntegrations(raw, legacyBundles)
		if err != nil {
			log.Printf("store: metadata left unchanged: %v", err)
			return raw
		}
		if len(added) > 0 {
			log.Printf("store: added %s for %s", linuxPlatform, strings.Join(added, ", "))
		}
		return out
	})
}

func patchJSONResponse(resp *http.Response, limit int64, patch func([]byte) []byte) error {
	if resp.StatusCode != http.StatusOK || resp.Header.Get("Content-Encoding") != "" || resp.ContentLength > limit {
		return nil
	}
	raw, err := io.ReadAll(io.LimitReader(resp.Body, limit+1))
	if err != nil {
		return err
	}
	if int64(len(raw)) > limit {
		// Replay the inspected prefix, then stream the remaining upstream body.
		resp.Body = struct {
			io.Reader
			io.Closer
		}{io.MultiReader(bytes.NewReader(raw), resp.Body), resp.Body}
		return nil
	}
	resp.Body.Close()
	out := patch(raw)
	resp.Body = io.NopCloser(bytes.NewReader(out))
	resp.ContentLength = int64(len(out))
	resp.Header.Set("Content-Length", strconv.Itoa(len(out)))
	return nil
}

// Add the pinned Linux listing once, preserving any publisher-provided entry.
func withLinuxIntegrations(raw []byte, legacyBundles bool) ([]byte, []string, error) {
	var doc map[string]json.RawMessage
	if err := json.Unmarshal(raw, &doc); err != nil {
		return nil, nil, err
	}
	var apps, bodies []map[string]json.RawMessage
	if err := json.Unmarshal(doc["app"], &apps); err != nil {
		return nil, nil, fmt.Errorf("app: %w", err)
	}
	if err := json.Unmarshal(doc["integration_body"], &bodies); err != nil {
		return nil, nil, fmt.Errorf("integration_body: %w", err)
	}
	var added []string
	for _, art := range linuxArtifacts {
		body := findByAppID(bodies, art.appID)
		app := findByAppID(apps, art.appID)
		if body == nil || app == nil || string(app["coming_soon"]) == "true" {
			continue
		}
		platforms, err := platformList(app)
		if err != nil {
			continue
		}
		// A publisher-provided Linux listing owns its installer as well.
		base := platformNamed(platforms, bundlePlatform)
		if base == nil || platformNamed(platforms, linuxPlatform) != nil {
			continue
		}
		manifest := addLinuxIntegration(body, art, legacyBundles)
		if manifest == nil {
			continue
		}
		addLinuxAppPlatform(app, platforms, base, manifest, art)
		added = append(added, art.appID)
	}
	var err error
	if doc["app"], err = json.Marshal(apps); err != nil {
		return nil, nil, err
	}
	if doc["integration_body"], err = json.Marshal(bodies); err != nil {
		return nil, nil, err
	}
	out, err := json.Marshal(doc)
	return out, added, err
}

func findByAppID(list []map[string]json.RawMessage, id string) map[string]json.RawMessage {
	var match map[string]json.RawMessage
	for _, item := range list {
		var got, bound string
		_ = json.Unmarshal(item["app_id"], &got)
		_ = json.Unmarshal(item["catalog_app_id"], &bound)
		if !strings.EqualFold(got, id) && !strings.EqualFold(bound, id) {
			continue
		}
		if match != nil || got != id || (bound != "" && bound != id) {
			return nil
		}
		match = item
	}
	return match
}

// platformList decodes item["platforms"] and finds the named entries.
func platformList(item map[string]json.RawMessage) ([]map[string]json.RawMessage, error) {
	var platforms []map[string]json.RawMessage
	err := json.Unmarshal(item["platforms"], &platforms)
	return platforms, err
}

func platformNamed(platforms []map[string]json.RawMessage, name string) map[string]json.RawMessage {
	var match map[string]json.RawMessage
	for _, p := range platforms {
		var got string
		if json.Unmarshal(p["name"], &got) != nil {
			continue
		}
		switch got {
		case "linux-x64", "linux-amd64", "linux-x86_64":
			got = linuxPlatform
		}
		if got == name {
			if name == linuxPlatform {
				return p
			}
			// An ambiguous publisher bundle cannot supply a Linux template.
			if match != nil {
				return nil
			}
			match = p
		}
	}
	return match
}

func setJSON(m map[string]json.RawMessage, key string, value any) {
	m[key], _ = json.Marshal(value)
}

// addLinuxIntegration adds the linux platform to an integration_body
// entry and returns the publisher manifest used for the listing.
func addLinuxIntegration(body map[string]json.RawMessage, art linuxArtifact, legacyBundles bool) map[string]json.RawMessage {
	platforms, err := platformList(body)
	if err != nil {
		return nil
	}
	base := platformNamed(platforms, bundlePlatform)
	if base == nil || platformNamed(platforms, linuxPlatform) != nil {
		return nil
	}
	var integration map[string]json.RawMessage
	if json.Unmarshal(base["integration"], &integration) != nil || integration == nil {
		return nil
	}
	if enabled := integration["enabled"]; enabled != nil && string(enabled) != "true" {
		return nil
	}
	var baseArtifact struct {
		Version string `json:"version"`
		SHA256  string `json:"sha256"`
	}
	json.Unmarshal(base["artifact"], &baseArtifact)
	if art.appID == "tiiny-meeting" && (baseArtifact.SHA256 != art.sha256 || legacyBundles) {
		return nil
	}
	if baseArtifact.Version != art.bundleVersion {
		log.Printf("store: %s bundle is %s, Linux build pinned for %s; no Linux entry", art.appID, baseArtifact.Version, art.bundleVersion)
		return nil
	}
	// The modern runner executes verified ZIP members directly. Only the
	// legacy client loads our Linux hooks from an unpacked macOS bundle.
	if !legacyBundles && art.url != "" {
		return base
	}
	linux := maps.Clone(base)
	setJSON(linux, "name", linuxPlatform)
	if art.url == "" {
		setJSON(body, "platforms", append(platforms, linux))
		return base
	}
	setJSON(linux, "artifact", map[string]any{
		"filename": art.filename, "kind": "archive", "size": art.size, "url": art.url, "version": art.version, "sha256": art.sha256,
	})
	setJSON(linux, "artifact_url", art.url)
	setJSON(body, "platforms", append(platforms, linux))
	return base
}

// addLinuxAppPlatform adds the linux platform to the app list entry the
// store page shows (size, version, download).
func addLinuxAppPlatform(app map[string]json.RawMessage, platforms []map[string]json.RawMessage, base, manifest map[string]json.RawMessage, art linuxArtifact) {
	linux := maps.Clone(base)
	if kind := manifest["app_type"]; string(kind) == `"cli"` || string(kind) == `"desktop"` {
		linux["app_type"] = kind
	}
	setJSON(linux, "name", linuxPlatform)
	if art.url == "" {
		setJSON(app, "platforms", append(platforms, linux))
		return
	}
	setJSON(linux, "app_size", art.size)
	setJSON(linux, "app_version", art.version)
	setJSON(linux, "blob", art.filename)
	setJSON(linux, "blob_url", art.url)
	setJSON(linux, "sha256sum", art.sha256)
	setJSON(app, "platforms", append(platforms, linux))
}
