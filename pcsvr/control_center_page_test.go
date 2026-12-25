package main

import (
	"net/http"
	"net/http/httptest"
	"regexp"
	"strings"
	"testing"
)

func TestFallbackControlCenterPage(t *testing.T) {
	t.Setenv("TIINY_ASAR", "/fixture/1.0.4/app.asar")
	s := newState(config{Port: 60000, WebUI: true, WebUIPort: 60001, DeviceTTL: defaultDeviceTTL})
	api := serviceMux(s, 80)
	get := func(handler http.Handler, url string) (string, string) {
		t.Helper()
		req := httptest.NewRequest(http.MethodGet, url, nil)
		req.RemoteAddr = "127.0.0.1:32111"
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, req)
		if rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != "no-store" || rec.Header().Get("X-Content-Type-Options") != "nosniff" {
			t.Fatalf("%s: %d %v", url, rec.Code, rec.Header())
		}
		return rec.Body.String(), rec.Header().Get("Content-Security-Policy")
	}

	body, policy := get(api, "http://127.0.0.1:60000/webui")
	for _, want := range []string{"<h1>No Tiiny is connected</h1>", "Running, version " + versionString(),
		`href="http://127.0.0.1:60000/status"`, `href="http://127.0.0.1:60000/docs"`} {
		if !strings.Contains(body, want) {
			t.Errorf("idle page lacks %q", want)
		}
	}
	if strings.Contains(body, `<main class="on">`) {
		t.Error("the light is on without a device")
	}
	// Every inline block carries the nonce of this response, and nothing else may run.
	nonce := regexp.MustCompile(`script-src 'nonce-([A-Z2-7]+)'`).FindStringSubmatch(policy)
	if nonce == nil || strings.Contains(policy, "unsafe") || !strings.HasPrefix(policy, "default-src 'none';") {
		t.Fatalf("policy %q", policy)
	}
	if strings.Count(body, "<script") != 1 || strings.Count(body, "<style") != 1 || strings.Count(body, `nonce="`+nonce[1]+`"`) != 2 {
		t.Error("an inline block does not carry the nonce")
	}
	if _, again := get(api, "http://127.0.0.1:60000/webui"); again == policy {
		t.Error("the nonce repeats")
	}

	s.observe(&device{DeviceID: "box", DeviceName: `<img src=x onerror=alert(1)>`, IPv4Addresses: []ipOnIface{{Address: "192.168.1.20"}}})
	body, _ = get(controlCenterMux(api), "http://127.0.0.1:60001/")
	if strings.Contains(body, "<img") || !strings.Contains(body, "&lt;img src=x onerror=alert(1)&gt; is connected</h1>") {
		t.Error("the device name is not escaped")
	}
	if !strings.Contains(body, "Over the network at <code>192.168.1.20</code>") || !strings.Contains(body, `<main class="on">`) {
		t.Error("the connected page lacks the route or the light")
	}
}
