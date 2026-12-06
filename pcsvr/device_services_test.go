package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"strconv"
	"strings"
	"testing"
	"time"
)

func TestDeviceProxyStreamsUploadsAndSSE(t *testing.T) {
	first := make(chan struct{})
	release := make(chan struct{})
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.Host {
		case "presenton.managed.tiiny":
			buf := make([]byte, 5)
			if _, err := io.ReadFull(r.Body, buf); err == nil && string(buf) == "first" {
				close(first)
			}
			io.Copy(w, r.Body)
		case "title-model.api.tiiny":
			w.Header().Set("Content-Type", "text/event-stream")
			io.WriteString(w, "data: first\n\n")
			w.(http.Flusher).Flush()
			select {
			case <-release:
			case <-r.Context().Done():
			}
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer upstream.Close()
	addr := upstream.Listener.Addr().(*net.TCPAddr)
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	s.observe(&device{DeviceID: "fixture", IPv4Addresses: []ipOnIface{{Address: addr.IP.String()}}})
	srv := httptest.NewServer(serviceMux(s, addr.Port))
	defer srv.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	r, w := io.Pipe()
	defer w.Close()
	go func() {
		if _, err := io.WriteString(w, "first"); err == nil {
			select {
			case <-first:
				io.WriteString(w, "second")
			case <-ctx.Done():
			}
		}
		w.Close()
	}()
	req, _ := http.NewRequestWithContext(ctx, "POST", srv.URL+"/services/presenton/api/v1/upload", r)
	req.Header.Set("Content-Type", "application/octet-stream")
	resp, err := srv.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	result, err := io.ReadAll(resp.Body)
	resp.Body.Close()
	if err != nil || resp.StatusCode != 200 || string(result) != "second" {
		t.Fatalf("streamed upload: %d %q %v", resp.StatusCode, result, err)
	}
	req, _ = http.NewRequestWithContext(ctx, "POST", srv.URL+"/device-proxy/v1/services/title-model/v1/chat/completions", nil)
	req.Header.Set(deviceIDHeader, "fixture")
	req.Header.Set("Accept", "text/event-stream")
	resp, err = srv.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	defer close(release)
	if line, err := bufio.NewReader(resp.Body).ReadString('\n'); err != nil || line != "data: first\n" || resp.StatusCode != 200 {
		t.Fatalf("incremental SSE: %d %q %v", resp.StatusCode, line, err)
	}
}

func TestPublisherServiceRoutes(t *testing.T) {
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = io.WriteString(w, r.Host+r.URL.RequestURI())
	}))
	defer upstream.Close()
	addr := upstream.Listener.Addr().(*net.TCPAddr)
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	s.observe(&device{DeviceID: "box", IPv4Addresses: []ipOnIface{{Address: addr.IP.String()}}})
	mux := http.NewServeMux()
	s.registerDeviceServices(mux, newDeviceTransport(s, addr.Port))
	for service, host := range map[string]string{
		"title-model": "title-model.api.tiiny", "tts": "tts.api.tiiny", "presenton": "presenton.managed.tiiny",
		"managed-kb": "kb-service.managed.tiiny", "managed-model": "tiiny-model.managed.tiiny",
		"managed-compose": "compose-manager.managed.tiiny", "conversation-service": "conversation-service.managed.tiiny",
	} {
		for _, prefix := range []string{servicePath, guardedServicePath} {
			const path = "/v1/items/a%2Fb?version=1"
			req := httptest.NewRequest(http.MethodGet, "http://localhost"+prefix+service+path, nil)
			req.RemoteAddr = "127.0.0.1:1234"
			req.Header.Set(deviceIDHeader, "box")
			w := httptest.NewRecorder()
			mux.ServeHTTP(w, req)
			if w.Code != 200 || w.Body.String() != host+path {
				t.Fatalf("%s%s: %d %s", prefix, service, w.Code, w.Body)
			}
		}
	}
}

func TestDeviceRootRoutes(t *testing.T) {
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Host != r.Context().Value(http.LocalAddrContextKey).(net.Addr).String() || r.Header.Get("Authorization") != "Bearer test" {
			t.Error("root request lost its default device host or caller credentials")
		}
		w.Header().Set("Device-Path", r.URL.RequestURI())
		w.WriteHeader(http.StatusAccepted)
		_, _ = io.Copy(w, r.Body)
	}))
	defer upstream.Close()
	addr := upstream.Listener.Addr().(*net.TCPAddr)
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	s.observe(&device{DeviceID: "box", IPv4Addresses: []ipOnIface{{Address: addr.IP.String()}}})
	mux := http.NewServeMux()
	s.registerDeviceServices(mux, newDeviceTransport(s, addr.Port))
	for _, tc := range []struct{ method, path, body string }{
		{"GET", "/health", ""}, {"GET", "/v1/models?limit=10", ""},
		{"POST", "/v1/chat/completions", `{"stream":true}`},
		{"POST", "/v1/embeddings", `{"input":"hello"}`},
		{"POST", "/v1/responses", `{"input":"hello","stream":true}`},
		{"POST", "/listen", "audio"}, {"POST", "/rerank", `{"query":"hello"}`},
		{"GET", "/agents/demo/", ""}, {"GET", "/agents/demo/icon%20large.png?size=2", ""},
		{"POST", "/agents/demo/api/query", `{"query":"hello"}`},
		{"POST", "/kb/retrieve", `{"query":"hello"}`}, {"GET", "/kb/files/test.pdf", ""},
		{"GET", "/api/v1/sys/storage", ""}, {"GET", "/upgrade/status", ""}, {"GET", "/connectors/list", ""},
		{"POST", "/api/v1/file/upload_file", strings.Repeat("x", maxBody+1)},
	} {
		req := httptest.NewRequest(tc.method, "http://localhost"+tc.path, strings.NewReader(tc.body))
		req.RemoteAddr = "127.0.0.1:1234"
		req.Header.Set("Authorization", "Bearer test")
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, req)
		if w.Code != http.StatusAccepted || w.Header().Get("Device-Path") != tc.path ||
			w.Header().Get(serviceSourceHeader) != "device-upstream" || w.Body.String() != tc.body {
			t.Errorf("%s: status %d, received %d bytes", tc.path, w.Code, w.Body.Len())
		}
	}
}

func TestAgentBrowserOrigin(t *testing.T) {
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Set-Cookie", "theme=dark; Path=/agents/notes/")
		w.Header().Set("Location", "/agents/notes/detail")
		w.WriteHeader(http.StatusFound)
	}))
	defer upstream.Close()
	addr := upstream.Listener.Addr().(*net.TCPAddr)
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	s.observe(&device{DeviceID: "fixture", IPv4Addresses: []ipOnIface{{Address: addr.IP.String()}}})
	mux := serviceMux(s, addr.Port)
	request := func(host, path, mode string) *httptest.ResponseRecorder {
		req := httptest.NewRequest("GET", "http://"+host+path, nil)
		req.RemoteAddr = "127.0.0.1:52123"
		req.Header.Set("Sec-Fetch-Mode", mode)
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, req)
		return w
	}
	const page = "/agents/notes/detail%20page?lang=en"
	scope := agentOriginHost("fixture", "notes") + ":60000"
	landing := request("localhost:60000", page, "navigate")
	if landing.Code != 307 || landing.Header().Get("Location") != "http://"+scope+page || landing.Header().Get("Set-Cookie") != "" {
		t.Fatalf("browser landing: %d %v", landing.Code, landing.Header())
	}
	scoped := request(scope, page, "navigate")
	if scoped.Code != 302 || scoped.Header().Get("Set-Cookie") == "" || scoped.Header().Get("Location") != "/agents/notes/detail" || scoped.Header().Get("Content-Security-Policy") != "" {
		t.Fatalf("agent response: %d %v", scoped.Code, scoped.Header())
	}
	for _, other := range []string{agentOriginHost("other", "notes"), agentOriginHost("fixture", "music")} {
		if w := request(other+":60000", page, "cors"); w.Code != 404 {
			t.Errorf("unrelated app or device received %d", w.Code)
		}
	}
	if w := request(scope, "/healthz", "cors"); w.Code != 302 || w.Header().Get("Location") != "/agents/notes/detail" {
		t.Errorf("app health check escaped its upstream: %d", w.Code)
	}
	if w := request("localhost:60000", page, ""); w.Code != 302 || w.Header().Get("Content-Security-Policy") != "sandbox" {
		t.Errorf("direct caller: %d %v", w.Code, w.Header())
	}
}

func TestAgentAbsoluteResourcePaths(t *testing.T) {
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if host, _, _ := net.SplitHostPort(r.Host); host != "127.0.0.1" {
			t.Errorf("unexpected upstream host %q", r.Host)
		}
		body, _ := io.ReadAll(r.Body)
		writeJSON(w, []string{r.Method, r.URL.RequestURI(), string(body)})
	}))
	defer upstream.Close()
	addr := upstream.Listener.Addr().(*net.TCPAddr)
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	s.observe(&device{DeviceID: "fixture", IPv4Addresses: []ipOnIface{{Address: addr.IP.String()}}})
	mux := serviceMux(s, addr.Port)
	host := agentOriginHost("fixture", "tiinymusic")
	call := func(host, method, path, body string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(method, "http://"+host+path, strings.NewReader(body))
		req.RemoteAddr = "127.0.0.1:4321"
		req.Header.Set("Origin", "http://"+host)
		rec := httptest.NewRecorder()
		mux.ServeHTTP(rec, req)
		return rec
	}
	if got := call(host, "GET", "/agents/tiinymusic/", "").Code; got != 200 {
		t.Fatalf("opening agent returned %d", got)
	}
	for _, tc := range []struct{ method, path, body string }{
		{"GET", "/assets/index.js", ""}, {"GET", "/tiiny%20music.png?v=1", ""},
		{"GET", "/api/music/models", ""}, {"POST", "/api/music/generate", "{}"},
		{"GET", "/services/model/example", ""}, {"GET", "/healthz", ""},
	} {
		rec := call(host, tc.method, tc.path, tc.body)
		want, _ := json.Marshal([]string{tc.method, "/agents/tiinymusic" + tc.path, tc.body})
		if rec.Code != 200 || strings.TrimSpace(rec.Body.String()) != string(want) {
			t.Errorf("%s %s returned %d %s", tc.method, tc.path, rec.Code, rec.Body.String())
		}
	}
	other := agentOriginHost("fixture", "other")
	if got := call(other, "GET", "/api/music/models", "").Code; got != 404 {
		t.Errorf("unopened origin returned %d", got)
	}
	s.observe(&device{DeviceID: "second", IPv4Addresses: []ipOnIface{{Address: addr.IP.String()}}})
	s.mu.Lock()
	s.selected = "second"
	s.mu.Unlock()
	if got := call(host, "GET", "/api/music/models", "").Code; got != 404 {
		t.Errorf("previous device's open page returned %d", got)
	}
}

func TestDeviceServiceStoreFallback(t *testing.T) {
	t.Chdir(t.TempDir())
	const snapshot = `{"app":[{"app_id":"snapshot-app"}]}`
	if err := os.WriteFile(storeSnapshot, []byte(snapshot), 0600); err != nil {
		t.Fatal(err)
	}
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.Header.Get("Authorization") {
		case "Bearer live":
			writeJSON(w, map[string]any{"app": []map[string]string{{"app_id": "live-app"}}})
		case "Bearer rejected":
			w.WriteHeader(http.StatusUnauthorized)
		default:
			w.WriteHeader(http.StatusBadGateway)
		}
	}))
	defer upstream.Close()
	addr := upstream.Listener.Addr().(*net.TCPAddr)
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	s.observe(&device{DeviceID: "box", IPv4Addresses: []ipOnIface{{Address: addr.IP.String()}}})
	mux := http.NewServeMux()
	s.registerDeviceServices(mux, newDeviceTransport(s, addr.Port))
	for _, tc := range []struct {
		auth, body, source string
		status             int
	}{
		{"Bearer live", "live-app", "device-upstream", http.StatusOK},
		{"Bearer fallback", "snapshot-app", "pc-service", http.StatusOK},
		{"Bearer rejected", "", "device-upstream", http.StatusUnauthorized},
		{"", "", "device-upstream", http.StatusBadGateway},
	} {
		req := httptest.NewRequest(http.MethodGet, "http://localhost/services/agent-services"+storeMetadataPath, nil)
		req.RemoteAddr = "127.0.0.1:1234"
		req.Header.Set("Authorization", tc.auth)
		resp := httptest.NewRecorder()
		mux.ServeHTTP(resp, req)
		if resp.Code != tc.status || resp.Header().Get(serviceSourceHeader) != tc.source ||
			!strings.Contains(resp.Body.String(), tc.body) {
			t.Errorf("%q: status=%d source=%q body=%s", tc.auth, resp.Code, resp.Header().Get(serviceSourceHeader), resp.Body)
		}
	}
}

func TestWorkspaceCanIdentifyDownloadFailureSource(t *testing.T) {
	received := make(chan string, 1)
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, err := io.ReadAll(r.Body)
		if err != nil {
			t.Error(err)
		}
		received <- string(body)
		panic(http.ErrAbortHandler)
	}))
	defer upstream.Close()
	addr := upstream.Listener.Addr().(*net.TCPAddr)
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	mux := http.NewServeMux()
	s.registerDeviceServices(mux, newDeviceTransport(s, addr.Port))
	request := httptest.NewRequest(http.MethodPost, "http://localhost"+guardedServicePath+"agent-services/api/services/download/stream", nil)
	request.RemoteAddr = "127.0.0.1:1234"
	request.Header.Set(deviceIDHeader, "test-box")
	response := httptest.NewRecorder()
	mux.ServeHTTP(response, request)
	if response.Code != http.StatusServiceUnavailable || response.Header().Get(serviceErrorHeader) != "DEVICE_NOT_SELECTED" ||
		response.Header().Get("Access-Control-Expose-Headers") != serviceSourceHeader || response.Header().Get(serviceSourceHeader) != "pc-service" {
		t.Fatalf("unexpected download failure: %d %v", response.Code, response.Header())
	}
	s.observe(&device{DeviceID: "test-box", IPv4Addresses: []ipOnIface{{Address: addr.IP.String()}}})
	const payload = `{"app_id":"tiinymusic"}`
	request = httptest.NewRequest(http.MethodPost, request.URL.String(), strings.NewReader(payload))
	request.RemoteAddr = "127.0.0.1:1234"
	request.Header.Set(deviceIDHeader, "test-box")
	response = httptest.NewRecorder()
	mux.ServeHTTP(response, request)
	if response.Code != http.StatusBadGateway || response.Header().Get(serviceSourceHeader) != "pc-service" ||
		response.Header().Get(serviceErrorHeader) != "DEVICE_UPSTREAM_UNAVAILABLE" {
		t.Fatalf("unexpected interrupted download response: %d %v", response.Code, response.Header())
	}
	select {
	case value := <-received:
		if value != payload {
			t.Fatalf("device received %q", value)
		}
	default:
		t.Fatal("proxy returned 502 before forwarding the download")
	}
}

func TestDeviceServiceSelectionAndProxy(t *testing.T) {
	const box = "test-box"
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Host != "auth.api.tiiny" || r.URL.Path != "/v1/data/state" || r.URL.RawQuery != "detail=true" || r.Header.Get("Authorization") != "Bearer example" {
			t.Errorf("unexpected upstream request: %s %s, authorization present=%t", r.Host, r.URL, r.Header.Get("Authorization") != "")
		}
		w.Header().Set(serviceErrorHeader, "FORGED")
		w.WriteHeader(http.StatusUnauthorized)
	}))
	defer upstream.Close()
	host, portText, err := net.SplitHostPort(upstream.Listener.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	port, err := strconv.Atoi(portText)
	if err != nil {
		t.Fatal(err)
	}
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	s.observe(&device{DeviceID: box, SerialNumber: "test-serial", IPv4Addresses: []ipOnIface{{Address: host}}})
	mux := http.NewServeMux()
	register(mux, s)
	s.registerDeviceServices(mux, newDeviceTransport(s, port))

	for _, tc := range []struct {
		origin string
		status int
	}{
		{"http://localhost", http.StatusNoContent},
		{"https://example.com", http.StatusForbidden},
	} {
		request := httptest.NewRequest(http.MethodOptions, "http://localhost/services/agent-services"+storeMetadataPath, nil)
		request.RemoteAddr = "127.0.0.1:1234"
		request.Header.Set("Origin", tc.origin)
		request.Header.Set("Access-Control-Request-Method", http.MethodGet)
		request.Header.Set("Access-Control-Request-Headers", "x-tiiny-agent-request")
		response := httptest.NewRecorder()
		mux.ServeHTTP(response, request)
		if response.Code != tc.status || response.Header().Get("Access-Control-Allow-Origin") != "" {
			t.Errorf("preflight from %q: status=%d headers=%v", tc.origin, response.Code, response.Header())
		}
	}

	selectRequest := httptest.NewRequest(http.MethodPost, "http://localhost/select_device", strings.NewReader(`{"device_id":"test-box","local":false}`))
	response := httptest.NewRecorder()
	mux.ServeHTTP(response, selectRequest)
	if !strings.Contains(response.Body.String(), `"status":"ok"`) {
		t.Fatal(response.Body.String())
	}
	response = httptest.NewRecorder()
	mux.ServeHTTP(response, httptest.NewRequest(http.MethodGet, "http://localhost/devices_list", nil))
	var list struct {
		Effective *published `json:"effective_device"`
	}
	if err := json.Unmarshal(response.Body.Bytes(), &list); err != nil || list.Effective == nil || list.Effective.DeviceID != box || list.Effective.Local || !list.Effective.Reachable {
		t.Fatalf("effective device: %s", response.Body.String())
	}

	for _, tc := range []struct {
		prefix, id, origin, code string
		status                   int
	}{
		{servicePath, "", "", "", http.StatusUnauthorized},
		{servicePath, "test-serial", "", "", http.StatusUnauthorized},
		{guardedServicePath, box, "", "", http.StatusUnauthorized},
		{guardedServicePath, "", "", "INVALID_DEVICE_TARGET", http.StatusBadRequest},
		{guardedServicePath, strings.Repeat("a", 257), "", "INVALID_DEVICE_TARGET", http.StatusBadRequest},
		{guardedServicePath, "non-ascii-ß", "", "INVALID_DEVICE_TARGET", http.StatusBadRequest},
		{guardedServicePath, "test-serial", "", "DEVICE_TARGET_MISMATCH", http.StatusConflict},
		{servicePath, "other-box", "", "DEVICE_TARGET_MISMATCH", http.StatusConflict},
		{servicePath, "", "https://example.com", "LOCAL_ACCESS_REQUIRED", http.StatusForbidden},
	} {
		request := httptest.NewRequest(http.MethodGet, "http://localhost"+tc.prefix+"auth/v1/data/state?detail=true", nil)
		request.RemoteAddr = "127.0.0.1:1234"
		request.Header.Set("Authorization", "Bearer example")
		if tc.id != "" {
			request.Header.Set(deviceIDHeader, tc.id)
		}
		if tc.origin != "" {
			request.Header.Set("Origin", tc.origin)
		}
		response := httptest.NewRecorder()
		mux.ServeHTTP(response, request)
		source := "device-upstream"
		if tc.code != "" {
			source = "pc-service"
			var payload struct {
				Error struct{ Code, Message string }
			}
			if err := json.Unmarshal(response.Body.Bytes(), &payload); err != nil || payload.Error.Code != tc.code || payload.Error.Message == "" {
				t.Errorf("incomplete proxy error: %s", response.Body)
			}
		}
		if response.Code != tc.status || response.Header().Get(serviceErrorHeader) != tc.code || response.Header().Get(serviceSourceHeader) != source {
			t.Errorf("%s target %q: status=%d headers=%v body=%s", tc.prefix, tc.id, response.Code, response.Header(), response.Body)
		}
	}
}

func TestFirstRunStoreFallback(t *testing.T) {
	t.Chdir(t.TempDir())
	req := httptest.NewRequest(http.MethodGet, "http://localhost"+storeMetadataPath, nil)
	req.Header.Set("Authorization", "Bearer example")
	resp := &http.Response{Request: req, StatusCode: http.StatusBadGateway, Body: http.NoBody}
	if err := serveStoreMetadata(resp, nil); err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK || resp.Header.Get("X-Tiiny-Catalog-Source") != "packaged" {
		t.Fatalf("fresh profile received %d, source %q", resp.StatusCode, resp.Header.Get("X-Tiiny-Catalog-Source"))
	}
	var catalog struct {
		Apps []storeEntry `json:"app"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&catalog); err != nil {
		t.Fatal(err)
	}
	for _, entry := range catalog.Apps {
		if entry.AppID == "opencode" {
			for _, platform := range entry.Platforms {
				if platform.Name == linuxPlatform {
					return
				}
			}
		}
	}
	t.Fatal("packaged catalog lacks the opencode Linux integration")
}

func TestDamagedStoreSnapshotFallsBackToPackaged(t *testing.T) {
	t.Chdir(t.TempDir())
	for _, damaged := range []string{
		`{"app":[`, `{"app":[null]}`, `{"app":[{"app_id":"a"},{"app_id":"a"}]}`,
		`{"app":[{"app_id":"a"}],"carousel":null}`,
	} {
		if err := os.WriteFile(storeSnapshot, []byte(damaged), 0600); err != nil {
			t.Fatal(err)
		}
		if _, source := fallbackStoreCatalog(); source != "packaged" {
			t.Errorf("catalog %s returned source %q", damaged, source)
		}
	}
}

func TestDeviceServiceModelWarningStream(t *testing.T) {
	const path = "/v1/model/check/ws"
	const protocols = "bearer, example-key"
	var frame bytes.Buffer
	if err := writeWSText(&frame, []byte(`{"type":"model_unavailable","api":"chat","requested_model":"default","error":"not loaded","ts":1,"seq":1}`)); err != nil {
		t.Fatal(err)
	}
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Host != deviceServiceHosts["model"] || r.URL.Path != path || r.Header.Get("Sec-WebSocket-Protocol") != protocols {
			http.Error(w, "invalid model warning handshake", http.StatusBadRequest)
			return
		}
		w.Header().Set("Connection", "Upgrade")
		w.Header().Set("Upgrade", "websocket")
		w.Header().Set("Sec-WebSocket-Accept", websocketAccept(r.Header.Get("Sec-WebSocket-Key")))
		w.Header().Set("Sec-WebSocket-Protocol", "bearer")
		w.WriteHeader(http.StatusSwitchingProtocols)
		conn, rw, err := http.NewResponseController(w).Hijack()
		if err != nil {
			t.Error(err)
			return
		}
		defer conn.Close()
		if _, err = rw.Write(frame.Bytes()); err == nil {
			err = rw.Flush()
		}
		if err != nil {
			t.Error(err)
		}
	}))
	defer upstream.Close()
	addr := upstream.Listener.Addr().(*net.TCPAddr)
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	s.observe(&device{DeviceID: "box", IPv4Addresses: []ipOnIface{{Address: addr.IP.String()}}})
	mux := http.NewServeMux()
	s.registerDeviceServices(mux, newDeviceTransport(s, addr.Port))
	service := httptest.NewServer(mux)
	defer service.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, service.URL+"/services/model"+path, nil)
	if err != nil {
		t.Fatal(err)
	}
	req.Header.Set("Connection", "Upgrade")
	req.Header.Set("Upgrade", "websocket")
	req.Header.Set("Sec-WebSocket-Key", "dGhlIHNhbXBsZSBub25jZQ==")
	req.Header.Set("Sec-WebSocket-Version", "13")
	req.Header.Set("Sec-WebSocket-Protocol", protocols)
	resp, err := service.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusSwitchingProtocols || resp.Header.Get("Sec-WebSocket-Protocol") != "bearer" {
		t.Fatalf("warning subscription rejected: HTTP %d", resp.StatusCode)
	}
	got := make([]byte, frame.Len())
	if _, err := io.ReadFull(resp.Body, got); err != nil || !bytes.Equal(got, frame.Bytes()) {
		t.Fatalf("warning frame changed or incomplete: %v", err)
	}
}

func TestMacProxyRequestClasses(t *testing.T) {
	for _, tc := range []struct {
		method, path, accept, content string
		want                          proxyClass
	}{
		{"GET", "/api/services/download/pkg/status", "", "", ordinary},
		{"GET", "/api/services/download/pkg/status", "text/event-stream", "", stream},
		{"POST", "/api/services/download/stream", "", "", stream},
		{"GET", "/kb/files/doc", "", "", transfer},
		{"POST", "/kb/upload/stream", "text/event-stream", "", transfer},
		{"GET", "/api/backup", "", "", transfer},
		{"POST", "/v1/messages", "", "", stream},
		{"GET", "/api/services", "", "", ordinary},
		{"POST", "/v1/jobs", "", "application/octet-stream", transfer},
	} {
		r := httptest.NewRequest(tc.method, tc.path, nil)
		r.Header.Set("Accept", tc.accept)
		r.Header.Set("Content-Type", tc.content)
		if got := deviceRequestClass(r); got != tc.want {
			t.Errorf("%s: got %d, want %d", tc.path, got, tc.want)
		}
		r.Header.Set("Upgrade", "websocket")
		if deviceRequestClass(r) != websocket {
			t.Fatal("websocket must have its own pool")
		}
	}
}

func TestBusyTransferStillAcceptsStatus(t *testing.T) {
	entered := make(chan struct{}, 16)
	release := make(chan struct{})
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/download" {
			entered <- struct{}{}
			<-release
		}
		w.WriteHeader(200)
	}))
	defer upstream.Close()
	addr := upstream.Listener.Addr().(*net.TCPAddr)
	s := newState(config{DeviceTTL: time.Minute})
	s.observe(&device{DeviceID: "box", IPv4Addresses: []ipOnIface{{Address: addr.IP.String()}}})
	server := httptest.NewServer(serviceMux(s, addr.Port))
	defer server.Close()
	defer close(release)
	for i := 0; i < cap(entered); i++ {
		go func() {
			res, err := server.Client().Get(server.URL + "/services/agent-services/download")
			if err == nil {
				res.Body.Close()
			}
		}()
	}
	for i := 0; i < cap(entered); i++ {
		select {
		case <-entered:
		case <-time.After(5 * time.Second):
			t.Fatal("transfer did not reach upstream")
		}
	}
	res, err := server.Client().Get(server.URL + "/services/agent-services/download/status")
	if err != nil {
		t.Fatal(err)
	}
	res.Body.Close()
	if res.StatusCode != 200 {
		t.Fatalf("status got %d", res.StatusCode)
	}
	res, err = server.Client().Get(server.URL + "/services/agent-services/download")
	if err != nil {
		t.Fatal(err)
	}
	defer res.Body.Close()
	if res.StatusCode != 503 || res.Header.Get(serviceErrorHeader) != "DEVICE_PROXY_BUSY" {
		t.Fatalf("extra transfer got %d", res.StatusCode)
	}
}
