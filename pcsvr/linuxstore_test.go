package main

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"testing"
	"time"
)

const storeDoc = `{"categories":["Develop"],"app":[
 {"app_id":"opencode","app_name":"opencode","platforms":[{"name":"darwin-arm64","app_type":"cli","app_version":"v1.18.20","blob_url":"https://example/mac.zip","sha256sum":"aa"}]},
 {"app_id":"wa-n8n","platforms":[{"name":"web"}]}],
"integration_body":[
 {"app_id":"opencode","platforms":[{"name":"darwin-arm64","app_type":"cli","artifact":{"version":"v1.18.35","url":"https://example/mac-artifact.zip"},"integration":{"bundle_url":"https://example/bundle.zip","engine":"script-bundle"}}]},
 {"app_id":"wa-n8n","platforms":[{"name":"web"}]}]}`

type storePlatform struct {
	Kind        string            `json:"app_type"`
	Name        string            `json:"name"`
	BlobURL     string            `json:"blob_url"`
	SHA256      string            `json:"sha256sum"`
	Artifact    map[string]any    `json:"artifact"`
	Integration map[string]string `json:"integration"`
}

type storeEntry struct {
	AppID     string          `json:"app_id"`
	Platforms []storePlatform `json:"platforms"`
}

func decodeStore(t *testing.T, raw []byte) (apps, bodies []storeEntry, other map[string]json.RawMessage) {
	t.Helper()
	var doc struct {
		App             []storeEntry `json:"app"`
		IntegrationBody []storeEntry `json:"integration_body"`
	}
	if err := json.Unmarshal(raw, &doc); err != nil {
		t.Fatal(err)
	}
	json.Unmarshal(raw, &other)
	return doc.App, doc.IntegrationBody, other
}

func TestLinuxIntegrationAdded(t *testing.T) {
	out, added, err := withLinuxIntegrations([]byte(storeDoc), true)
	if err != nil || strings.Join(added, ",") != "opencode" {
		t.Fatalf("added %v, err %v", added, err)
	}
	apps, bodies, other := decodeStore(t, out)
	if string(other["categories"]) != `["Develop"]` {
		t.Fatalf("unknown field lost: %s", other["categories"])
	}
	art := linuxArtifacts[0]
	app := apps[0].Platforms
	if len(app) != 2 || app[1].Name != linuxPlatform || app[1].BlobURL != art.url || app[1].SHA256 != art.sha256 {
		t.Fatalf("app platforms %+v", app)
	}
	body := bodies[0].Platforms
	if len(body) != 2 || body[1].Name != linuxPlatform || body[1].Artifact["url"] != art.url ||
		body[1].Artifact["sha256"] != art.sha256 || body[1].Artifact["size"] != float64(art.size) || body[1].Integration["bundle_url"] != "https://example/bundle.zip" {
		t.Fatalf("integration platforms %+v", body)
	}
	if len(apps[1].Platforms) != 1 || len(bodies[1].Platforms) != 1 {
		t.Fatal("an app without a Linux build changed")
	}
	again, added, _ := withLinuxIntegrations(out, true)
	if len(added) != 0 || string(again) != string(out) {
		t.Fatal("second pass changed the document")
	}
}

func TestLinuxIntegrationSkipsOtherVersion(t *testing.T) {
	doc := strings.Replace(storeDoc, `"version":"v1.18.35"`, `"version":"v1.19.0"`, 1)
	out, added, err := withLinuxIntegrations([]byte(doc), true)
	if err != nil || len(added) != 0 {
		t.Fatalf("added %v, err %v", added, err)
	}
	apps, bodies, _ := decodeStore(t, out)
	if len(apps[0].Platforms) != 1 || len(bodies[0].Platforms) != 1 {
		t.Fatal("Linux entry added for a bundle of another version")
	}
}

func TestCurrentDesktopGetsLinuxPackagesWithoutMacInstallHooks(t *testing.T) {
	out, added, err := withLinuxIntegrations([]byte(storeDoc), false)
	if err != nil || len(added) != 1 {
		t.Fatalf("added %v, err %v", added, err)
	}
	apps, bodies, _ := decodeStore(t, out)
	if len(apps[0].Platforms) != 2 || apps[0].Platforms[1].SHA256 != linuxArtifacts[0].sha256 ||
		len(bodies[0].Platforms) != 1 || bodies[0].Platforms[0].Name != bundlePlatform {
		t.Fatal("expected a Linux catalog listing with the original publisher manifest")
	}
}

func TestLinuxListingUsesInstallKindAndHonorsWithdrawals(t *testing.T) {
	for _, legacy := range []bool{false, true} {
		raw := strings.Replace(storeDoc, `"app_type":"cli"`, `"app_type":"desktop"`, 1)
		out, added, err := withLinuxIntegrations([]byte(raw), legacy)
		if err != nil || len(added) != 1 {
			t.Fatal(added, err)
		}
		apps, _, _ := decodeStore(t, out)
		if apps[0].Platforms[0].Kind != "desktop" || apps[0].Platforms[1].Kind != "cli" {
			t.Fatal(apps[0])
		}
		for _, blocked := range []string{
			strings.Replace(raw, `"integration_body":[`, `"integration_body":[{"app_id":"other","catalog_app_id":"OpenCode","platforms":[]},`, 1),
			strings.Replace(raw, `"integration":{`, `"integration":{"enabled":false,`, 1),
			strings.Replace(raw, `"integration":{`, `"integration":{"enabled":"true",`, 1),
			strings.Replace(raw, `"app_name":"opencode"`, `"coming_soon":true,"app_name":"opencode"`, 1),
		} {
			out, added, err := withLinuxIntegrations([]byte(blocked), legacy)
			if err != nil || len(added) != 0 || strings.Contains(string(out), linuxArtifacts[0].url) {
				t.Fatalf("withdrawn release advertised: %v %v", added, err)
			}
		}
	}
}

func TestPublisherLinuxPlatformWinsOnEitherCatalogRow(t *testing.T) {
	for _, name := range []string{"linux-x64", "linux-amd64", "linux-x86_64", "linux-x86-64"} {
		for _, section := range []string{"app", "integration_body"} {
			var doc map[string]json.RawMessage
			if err := json.Unmarshal([]byte(storeDoc), &doc); err != nil {
				t.Fatal(err)
			}
			var rows []map[string]json.RawMessage
			if err := json.Unmarshal(doc[section], &rows); err != nil {
				t.Fatal(err)
			}
			platforms, err := platformList(rows[0])
			if err != nil {
				t.Fatal(err)
			}
			native := map[string]json.RawMessage{}
			setJSON(native, "name", name)
			setJSON(rows[0], "platforms", append(platforms, native))
			setJSON(doc, section, rows)
			raw, err := json.Marshal(doc)
			if err != nil {
				t.Fatal(err)
			}
			out, added, err := withLinuxIntegrations(raw, true)
			if err != nil || len(added) != 0 || strings.Contains(string(out), linuxArtifacts[0].url) {
				t.Fatalf("%s/%s: publisher release shadowed: %v %v", section, name, added, err)
			}
		}
	}
}

func TestBrokenListingDoesNotRemoveOtherLinuxOffers(t *testing.T) {
	for _, legacy := range []bool{false, true} {
		for _, tc := range []struct{ listing, manifest string }{
			{`"invalid"`, `[{"name":"darwin-arm64"}]`},
			{`[{"name":"darwin-arm64"}]`, `"invalid"`},
			{`[]`, `[{"name":"darwin-arm64","integration":{},"artifact":{"version":"v1.54.0"}}]`},
			{`[{"name":"windows-x86-64"}]`, `[{"name":"darwin-arm64","integration":{},"artifact":{"version":"v1.54.0"}}]`},
			{`[{"name":"darwin-arm64"}]`, `[{"name":"darwin-arm64","integration":{},"artifact":{"version":"v1.54.0"}},{"name":"darwin-arm64"}]`},
		} {
			doc := strings.Replace(storeDoc, `"app":[`, `"app":[{"app_id":"goose","platforms":`+tc.listing+`},`, 1)
			doc = strings.Replace(doc, `"integration_body":[`, `"integration_body":[{"app_id":"goose","platforms":`+tc.manifest+`},`, 1)
			out, added, err := withLinuxIntegrations([]byte(doc), legacy)
			if err != nil || strings.Join(added, ",") != "opencode" {
				t.Fatalf("legacy=%t listing=%s manifest=%s: added %v: %v", legacy, tc.listing, tc.manifest, added, err)
			}
			var result struct {
				Apps   []struct{ Platforms json.RawMessage } `json:"app"`
				Bodies []struct{ Platforms json.RawMessage } `json:"integration_body"`
			}
			if err := json.Unmarshal(out, &result); err != nil {
				t.Fatal(err)
			}
			if string(result.Apps[0].Platforms) != tc.listing || string(result.Bodies[0].Platforms) != tc.manifest {
				t.Fatal("broken listing or manifest was modified")
			}
		}
	}
}

func TestStoreMetadataPatchedOnlyWhenPlain(t *testing.T) {
	resp := func(encoding string) *http.Response {
		r := &http.Response{StatusCode: http.StatusOK, Header: http.Header{}, Body: io.NopCloser(strings.NewReader(storeDoc))}
		if encoding != "" {
			r.Header.Set("Content-Encoding", encoding)
		}
		return r
	}
	plain := resp("")
	if err := patchStoreMetadata(plain, true); err != nil {
		t.Fatal(err)
	}
	body, _ := io.ReadAll(plain.Body)
	if !strings.Contains(string(body), linuxPlatform) || plain.ContentLength != int64(len(body)) {
		t.Fatalf("plain body not patched (%d bytes, length %d)", len(body), plain.ContentLength)
	}
	gz := resp("gzip")
	patchStoreMetadata(gz, true)
	body, _ = io.ReadAll(gz.Body)
	if string(body) != storeDoc {
		t.Fatal("encoded body changed")
	}
	bad := &http.Response{StatusCode: http.StatusOK, Header: http.Header{}, Body: io.NopCloser(strings.NewReader("not json"))}
	patchStoreMetadata(bad, true)
	body, _ = io.ReadAll(bad.Body)
	if string(body) != "not json" {
		t.Fatal("unparseable body changed")
	}
}

func TestLinuxIntegrationReusesNeutralDownload(t *testing.T) {
	doc := `{"app":[{"app_id":"Openclaw","platforms":[{"name":"darwin-arm64","blob_url":"https://example/install.sh"}]}],
"integration_body":[{"app_id":"Openclaw","platforms":[{"name":"darwin-arm64","artifact":{"version":"v2026.9.9","url":"https://example/install.sh"},"integration":{"bundle_url":"https://example/b.zip"}}]}]}`
	out, added, err := withLinuxIntegrations([]byte(doc), true)
	if err != nil || strings.Join(added, ",") != "Openclaw" {
		t.Fatalf("added %v, err %v", added, err)
	}
	apps, bodies, _ := decodeStore(t, out)
	linuxApp, linuxBody := apps[0].Platforms[1], bodies[0].Platforms[1]
	if linuxApp.Name != linuxPlatform || linuxApp.BlobURL != "https://example/install.sh" ||
		linuxBody.Name != linuxPlatform || linuxBody.Artifact["url"] != "https://example/install.sh" {
		t.Fatalf("app %+v, body %+v", linuxApp, linuxBody)
	}
}

func TestOversizedCatalogPassesThrough(t *testing.T) {
	body := strings.Repeat("a", maxStoreMetadata) + "final catalog entry"
	for _, length := range []int64{-1, int64(len(body))} {
		resp := &http.Response{
			StatusCode: http.StatusOK, Header: make(http.Header),
			ContentLength: length, Body: io.NopCloser(strings.NewReader(body)),
		}
		if err := patchStoreMetadata(resp, true); err != nil {
			t.Fatal(err)
		}
		got, err := io.ReadAll(resp.Body)
		resp.Body.Close()
		if err != nil || string(got) != body || resp.ContentLength != length {
			t.Fatalf("catalog length %d: received %d bytes, content length %d, error %v", length, len(got), resp.ContentLength, err)
		}
	}
}

func TestPublisherCatalogFallback(t *testing.T) {
	t.Chdir(t.TempDir())
	var calls atomic.Int32
	var payload atomic.Value
	const published = `{"app":[{"app_id":"publisher","app_name":"Published","platforms":[]}],"integration_body":[]}`
	payload.Store(published)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/apps/metadata" || r.URL.RawQuery != "" || r.Method != "GET" ||
			r.Header.Get("Authorization") != "" || r.Header.Get("Cookie") != "" || r.Header.Get("X-Device-Id") != "" {
			t.Error("unexpected public metadata request")
		}
		calls.Add(1)
		io.WriteString(w, payload.Load().(string))
	}))
	defer server.Close()
	publisher := &publisherCatalog{url: server.URL + "/apps/metadata"}
	fallback := func(status int, authorized bool) *http.Response {
		req := httptest.NewRequest("GET", "http://localhost"+storeMetadataPath, nil)
		req.Header.Set("X-Device-Id", "test-device")
		req.Header.Set("Cookie", "session=test")
		if authorized {
			req.Header.Set("Authorization", "Bearer test-device")
		}
		resp := &http.Response{Request: req, StatusCode: status, Body: http.NoBody}
		if err := serveStoreMetadata(resp, publisher); err != nil {
			t.Error(err)
		}
		return resp
	}
	for _, status := range []int{http.StatusForbidden, http.StatusUnauthorized} {
		if res := fallback(status, true); res.StatusCode != status {
			t.Error("credential rejection hidden", res.StatusCode)
		}
	}
	if res := fallback(502, false); res.StatusCode != 502 || calls.Load() != 0 {
		t.Fatal("fallback without an authorized request")
	}
	var wg sync.WaitGroup
	for range 8 {
		wg.Go(func() {
			res := fallback(502, true)
			defer res.Body.Close()
			body, _ := io.ReadAll(res.Body)
			if res.StatusCode != 200 || res.Header.Get("X-Tiiny-Catalog-Source") != "publisher" || !strings.Contains(string(body), "Published") {
				t.Error("missing public listing")
			}
			if res.Header.Get("Access-Control-Expose-Headers") != serviceSourceHeader+", X-Tiiny-Catalog-Source" {
				t.Error("the workspace cannot distinguish an offline catalog from a device response")
			}
		})
	}
	wg.Wait()
	if calls.Load() != 1 {
		t.Fatal("concurrent fetches", calls.Load())
	}
	if saved, source := fallbackStoreCatalog(); source != "snapshot" || string(saved) != published {
		t.Fatal("restarting offline would lose the current public listing")
	}
	for _, bad := range []string{`{"error":"unavailable"}`, `{"app":[{}],"integration_body":[]}`,
		`{"app":[],"integration_body":[],"carousel":{}}`, strings.Repeat("x", maxStoreSnapshot+1)} {
		payload.Store(bad)
		publisher.nextCheck = time.Time{}
		res := fallback(502, true)
		body, err := io.ReadAll(res.Body)
		res.Body.Close()
		if got := res.Header.Get("X-Tiiny-Catalog-Source"); got != "snapshot" {
			t.Fatalf("expired catalog after failed refresh: source = %q, want snapshot", got)
		}
		if err != nil || !strings.Contains(string(body), "Published") {
			t.Fatal("last catalog lost")
		}
	}
	payload.Store(`{"app":[],"integration_body":[]}`)
	publisher.nextCheck = time.Time{}
	res := fallback(502, true)
	body, err := io.ReadAll(res.Body)
	res.Body.Close()
	if err != nil || res.Header.Get("X-Tiiny-Catalog-Source") != "publisher" || strings.Contains(string(body), "Published") {
		t.Fatal("withdrawn listing retained")
	}
	if saved, source := fallbackStoreCatalog(); source != "snapshot" || strings.Contains(string(saved), "Published") {
		t.Fatal("a withdrawn listing reappeared offline")
	}
	empty := &publisherCatalog{url: server.URL + "/apps/metadata"}
	payload.Store("invalid")
	if raw, _ := empty.read(); raw != nil {
		t.Fatal("invalid initial catalog accepted")
	}
}

func TestLiveStoreRefreshesPublicSnapshotWithoutWaiting(t *testing.T) {
	t.Chdir(t.TempDir())
	started, release := make(chan struct{}), make(chan struct{})
	const catalog = `{"app":[{"app_id":"public","app_name":"Published"}],"integration_body":[]}`
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		close(started)
		<-release
		io.WriteString(w, catalog)
	}))
	defer server.Close()
	publisher := &publisherCatalog{url: server.URL}
	req := httptest.NewRequest("GET", "http://localhost"+storeMetadataPath, nil)
	req.Header.Set("Authorization", "Bearer test-device")
	resp := &http.Response{Request: req, StatusCode: 200, Header: make(http.Header),
		Body: io.NopCloser(strings.NewReader(`{"app":[{"app_id":"device-only"}],"integration_body":[]}`))}
	done := make(chan error, 1)
	go func() { done <- serveStoreMetadata(resp, publisher) }()
	select {
	case err := <-done:
		if err != nil {
			close(release)
			t.Fatal(err)
		}
	case <-time.After(time.Second):
		close(release)
		t.Fatal("live catalog waited for the publisher")
	}
	defer resp.Body.Close()
	select {
	case <-started:
	case <-time.After(time.Second):
		close(release)
		t.Fatal("public catalog refresh did not start")
	}
	close(release)
	publisher.read()
	if saved, source := fallbackStoreCatalog(); source != "snapshot" || string(saved) != catalog {
		t.Fatal("offline snapshot differs from the public catalog")
	}
}

func TestStoreOpensWhilePublisherRefreshIsStalled(t *testing.T) {
	t.Chdir(t.TempDir())
	const saved = `{"app":[{"app_id":"saved","app_name":"Saved"}],"integration_body":[]}`
	const fresh = `{"app":[{"app_id":"fresh","app_name":"Fresh"}],"integration_body":[]}`
	if err := os.WriteFile(storeSnapshot, []byte(saved), 0600); err != nil {
		t.Fatal(err)
	}
	started, release := make(chan struct{}), make(chan struct{})
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		close(started)
		<-release
		io.WriteString(w, fresh)
	}))
	defer server.Close()
	releaseRefresh := sync.OnceFunc(func() { close(release) })
	defer releaseRefresh()
	publisher := &publisherCatalog{url: server.URL}
	publisher.refreshInBackground()
	<-started
	req := httptest.NewRequest(http.MethodGet, "http://localhost"+storeMetadataPath, nil)
	req.Header.Set("Authorization", "Bearer fixture")
	resp := &http.Response{Request: req, StatusCode: http.StatusBadGateway, Body: http.NoBody}
	done := make(chan error, 1)
	go func() { done <- serveStoreMetadata(resp, publisher) }()
	select {
	case err := <-done:
		if err != nil {
			t.Fatal(err)
		}
	case <-time.After(2 * time.Second):
		releaseRefresh()
		<-done
		t.Fatal("offline Store waited for the stalled publisher")
	}
	defer resp.Body.Close()
	body, err := io.ReadAll(resp.Body)
	if err != nil || resp.Header.Get("X-Tiiny-Catalog-Source") != "snapshot" || !strings.Contains(string(body), `"app_id":"saved"`) {
		t.Fatal("offline Store lost its saved catalog")
	}
	releaseRefresh()
	if raw, source := publisher.read(); source != "publisher" || !strings.Contains(string(raw), `"app_id":"fresh"`) {
		t.Fatal("completed refresh did not replace the offline catalog")
	}
}

func TestStoreCatalogWithBusyProfile(t *testing.T) {
	t.Chdir(t.TempDir())
	const saved = `{"app":[{"app_id":"saved","app_name":"Saved"}],"integration_body":[]}`
	const live = `{"app":[{"app_id":"live","app_name":"Live"}],"integration_body":[]}`
	if err := os.WriteFile(storeSnapshot, []byte(saved), 0600); err != nil {
		t.Fatal(err)
	}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { io.WriteString(w, live) }))
	defer server.Close()
	dir, err := os.Open(".")
	if err != nil {
		t.Fatal(err)
	}
	defer dir.Close()
	if err := syscall.Flock(int(dir.Fd()), syscall.LOCK_EX); err != nil {
		t.Fatal(err)
	}
	publisher := &publisherCatalog{url: server.URL}
	request := httptest.NewRequest("GET", "http://localhost"+storeMetadataPath, nil)
	request.Header.Set("Authorization", "Bearer test")
	resp := &http.Response{Request: request, StatusCode: 502, Body: http.NoBody}
	done := make(chan error, 1)
	go func() { done <- serveStoreMetadata(resp, publisher) }()
	select {
	case err := <-done:
		if err != nil {
			t.Fatal(err)
		}
	case <-time.After(time.Second):
		syscall.Flock(int(dir.Fd()), syscall.LOCK_UN)
		<-done
		t.Fatal("Store waited for the offline cache lock")
	}
	defer resp.Body.Close()
	raw, err := io.ReadAll(resp.Body)
	if err != nil || resp.Header.Get("X-Tiiny-Catalog-Source") != "publisher" || !strings.Contains(string(raw), `"app_id":"live"`) {
		t.Fatalf("Store lost its fresh catalog: %s, %v", raw, err)
	}
	if raw, source := fallbackStoreCatalog(); source != "snapshot" || string(raw) != saved {
		t.Fatal("previous offline copy changed while locked")
	}
	if err := syscall.Flock(int(dir.Fd()), syscall.LOCK_UN); err != nil {
		t.Fatal(err)
	}
	if time.Until(publisher.retrySave) > time.Minute {
		t.Fatal("cache write failure was not scheduled for retry")
	}
	server.Close()
	publisher.retrySave = time.Time{}
	if _, source := publisher.read(); source != "publisher" {
		t.Fatal("retrying the offline write refetched the public catalog")
	}
	if raw, source := fallbackStoreCatalog(); source != "snapshot" || string(raw) != live {
		t.Fatal("offline copy did not recover after unlock")
	}
}

func TestOfflineCatalogReadsOnlyRegularSnapshots(t *testing.T) {
	t.Chdir(t.TempDir())
	if err := syscall.Mkfifo(storeSnapshot, 0600); err != nil {
		t.Fatal(err)
	}
	result := make(chan string, 1)
	go func() {
		_, source := fallbackStoreCatalog()
		result <- source
	}()
	select {
	case source := <-result:
		if source != "packaged" {
			t.Fatal(source)
		}
	case <-time.After(time.Second):
		// Release a blocking reader before reporting the regression.
		writer, err := os.OpenFile(storeSnapshot, os.O_RDWR|syscall.O_NONBLOCK, 0)
		if err != nil {
			t.Fatal(err)
		}
		writer.Close()
		t.Fatal("offline catalog waited on a pipe")
	}
	if err := os.Remove(storeSnapshot); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile("other.json", packagedStoreCatalog, 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink("other.json", storeSnapshot); err != nil {
		t.Fatal(err)
	}
	if _, source := fallbackStoreCatalog(); source != "packaged" {
		t.Fatal(source)
	}
}
