package main

import (
	"net"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"
)

func TestControlCenterOnlyServesInterface(t *testing.T) {
	handler := controlCenterMux(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { w.Header().Set("X-Path", r.URL.Path) }))
	for _, tc := range []struct {
		method, path, forward string
		status                int
	}{
		{"GET", "/", "/webui", 200}, {"HEAD", "/assets/favicon.png", "/assets/favicon.png", 200},
		{"GET", "/assets/app.js", "/assets/app.js", 200}, {"GET", "/assets/unlisted", "", 404},
		{"GET", "/status", "", 404}, {"POST", "/select_device", "", 404}, {"POST", "/", "", 405},
	} {
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, httptest.NewRequest(tc.method, tc.path, nil))
		if rec.Code != tc.status || rec.Header().Get("X-Path") != tc.forward {
			t.Errorf("%s %s returned %d %q", tc.method, tc.path, rec.Code, rec.Header().Get("X-Path"))
		}
	}
}

func TestServiceDocumentationPreflight(t *testing.T) {
	t.Setenv("TIINY_ASAR", "/fixture/1.1.2/app.asar")
	mux := serviceMux(newState(config{}), 80)
	for _, path := range []string{"/docs", "/docs/swagger", "/docs/openapi", "/docs/box-openapi"} {
		req := httptest.NewRequest(http.MethodOptions, "http://127.0.0.1:60000"+path, nil)
		req.RemoteAddr = "127.0.0.1:32111"
		req.Header.Set("Origin", "http://127.0.0.1:60001")
		req.Header.Set("Access-Control-Request-Method", "GET")
		req.Header.Set("Access-Control-Request-Headers", "Content-Type")
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, req)
		if w.Code != 200 || w.Body.Len() != 0 || w.Header().Get("Access-Control-Allow-Origin") != req.Header.Get("Origin") ||
			!slices.Contains(strings.Split(w.Header().Get("Access-Control-Allow-Methods"), ", "), "GET") ||
			!slices.Contains(strings.Split(w.Header().Get("Access-Control-Allow-Headers"), ", "), "Content-Type") {
			t.Errorf("%s: %d %v", path, w.Code, w.Header())
		}
	}
}

func TestControlCenterDiagnosticOrigin(t *testing.T) {
	const origin = "http://127.0.0.1:60001"
	box := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Host == "hardware-upgrade.api.tiiny" {
			if r.URL.Path == "/docs" {
				http.Redirect(w, r, "/docs/", 303)
			} else if r.URL.Path != "/docs/" {
				t.Error(r.URL.Path)
			}
			return
		}
		if r.URL.Path != "/docs" || r.Host != "api.tiiny" {
			t.Errorf("forwarded %s %s", r.Host, r.URL.Path)
		}
		w.Header().Set("Access-Control-Allow-Origin", "*")
		w.WriteHeader(http.StatusUnauthorized)
	}))
	defer box.Close()
	addr := box.Listener.Addr().(*net.TCPAddr)
	s := newState(config{WebUI: true, WebUIPort: 60001, DeviceTTL: defaultDeviceTTL})
	s.observe(&device{DeviceID: "box", IPv4Addresses: []ipOnIface{{Address: addr.IP.String()}}})
	mux := serviceMux(s, addr.Port)
	for _, tc := range []struct {
		method, path, origin, header string
		allowed                      bool
	}{
		{"GET", "/services/api/docs", origin, "", true}, {"GET", "/services/api/docs?a=b", origin, "", false},
		{"POST", "/services/api/docs", origin, "", false}, {"GET", "/services/api/status", origin, "", false},
		{"GET", "/services/api/docs", "http://127.0.0.1:60002", "", false},
		{"GET", "/services/api/docs", origin, "Authorization", false}, {"GET", "/services/api/docs", origin, "Cookie", false},
	} {
		req := httptest.NewRequest(tc.method, "http://127.0.0.1:60000"+tc.path, nil)
		req.RemoteAddr = "127.0.0.1:32111"
		req.Header.Set("Origin", tc.origin)
		if tc.header != "" {
			req.Header.Set(tc.header, "fixture")
		}
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, req)
		origins := w.Header().Values("Access-Control-Allow-Origin")
		if tc.allowed {
			if w.Code != 401 || len(origins) != 1 || origins[0] != origin {
				t.Fatalf("probe: %d %q", w.Code, origins)
			}
		} else if w.Code != 403 || len(origins) != 0 {
			t.Fatalf("unexpected access for %+v", tc)
		}
	}
	for _, tc := range []struct {
		path     string
		status   int
		location string
	}{
		{"/services/hardware-upgrade/docs", 303, "docs/"},
		{"/services/hardware-upgrade/docs/", 200, ""},
	} {
		req := httptest.NewRequest("GET", "http://127.0.0.1:60000"+tc.path, nil)
		req.RemoteAddr = "127.0.0.1:32111"
		req.Header.Set("Origin", origin)
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, req)
		if w.Code != tc.status || w.Header().Get("Location") != tc.location || w.Header().Get("Access-Control-Allow-Origin") != origin {
			t.Fatalf("redirect %d %q", w.Code, w.Header().Get("Location"))
		}
	}
}
