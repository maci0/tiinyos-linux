package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	servicePath         = "/services/"
	agentPath           = "/agents/"
	guardedServicePath  = "/device-proxy/v1/services/"
	serviceSourceHeader = "X-PC-Service-Response-Source"
	serviceErrorHeader  = "X-PC-Service-Error"
	deviceIDHeader      = "X-Device-Id"
)

var deviceServiceHosts = map[string]string{
	"agent-services":       "agent-services.api.tiiny",
	"api":                  "api.tiiny",
	"auth":                 "auth.api.tiiny",
	"backup":               "backup.managed.tiiny",
	"chat-history":         "chat-history.api.tiiny",
	"connector":            "connector.api.tiiny",
	"conversation-service": "conversation-service.managed.tiiny",
	"hardware-upgrade":     "hardware-upgrade.api.tiiny",
	"kb":                   "kb.api.tiiny",
	"managed-compose":      "compose-manager.managed.tiiny",
	"managed-kb":           "kb-service.managed.tiiny",
	"managed-model":        "tiiny-model.managed.tiiny",
	"model":                "p8800.api.tiiny",
	"presenton":            "presenton.managed.tiiny",
	"skill-host":           "skill-host.managed.tiiny",
	"title-model":          "title-model.api.tiiny",
	"tts":                  "tts.api.tiiny",
	"wifi":                 "wifi.api.tiiny",
}

type controlCenterProbeKey struct{}

// Each browser app gets its own origin so its documents and cookies stay
// separate from local PC service pages and other devices' apps.
func agentOriginHost(device, id string) string {
	digest := sha256.Sum256([]byte(device + "\x00" + id))
	return "agent-" + hex.EncodeToString(digest[:16]) + ".localhost"
}

func admitAgentPath(w http.ResponseWriter, r *http.Request, device, host, port string) bool {
	rawID, _, _ := strings.Cut(strings.TrimPrefix(r.URL.EscapedPath(), agentPath), "/")
	id, err := url.PathUnescape(rawID)
	if err != nil || id == "" || strings.ContainsAny(id, "/\\") || strings.Contains(r.URL.Path, "\\") {
		deviceServiceError(w, http.StatusNotFound, "UNKNOWN_DEVICE_SERVICE")
		return false
	}
	for segment := range strings.SplitSeq(r.URL.Path, "/") {
		if segment == "." || segment == ".." {
			deviceServiceError(w, http.StatusNotFound, "UNKNOWN_DEVICE_SERVICE")
			return false
		}
	}
	scopedHost := agentOriginHost(device, id)
	if host == scopedHost {
		return true
	}
	if strings.HasSuffix(host, ".localhost") {
		deviceServiceError(w, http.StatusNotFound, "UNKNOWN_DEVICE_SERVICE")
		return false
	}
	if r.Header.Get("Sec-Fetch-Mode") != "" {
		location := *r.URL
		location.Scheme, location.Host = "http", scopedHost
		if port != "" {
			location.Host = net.JoinHostPort(scopedHost, port)
		}
		w.Header().Set("Cache-Control", "no-store")
		http.Redirect(w, r, location.String(), http.StatusTemporaryRedirect)
		return false
	}
	// Browsers without fetch metadata must also isolate directly viewed documents.
	w.Header().Add("Content-Security-Policy", "sandbox")
	return true
}

func (s *state) controlCenterProbe(r *http.Request, host, origin string) bool {
	if !s.cfg.WebUI || r.Method != http.MethodGet || origin != "http://"+net.JoinHostPort(host, strconv.Itoa(s.cfg.WebUIPort)) ||
		r.URL.RawQuery != "" || r.Header.Get("Authorization") != "" || r.Header.Get("Cookie") != "" {
		return false
	}
	switch strings.TrimSuffix(r.URL.EscapedPath(), "/") {
	case "/services/api/docs", "/services/kb/docs", "/services/chat-history/docs", "/services/agent-services/docs", "/services/tts/docs", "/services/hardware-upgrade/docs":
		return true
	}
	return false
}

type proxyClass int

const (
	ordinary proxyClass = iota
	stream
	transfer
	websocket
)

func deviceRequestClass(r *http.Request) proxyClass {
	if strings.EqualFold(r.Header.Get("Upgrade"), "websocket") {
		return websocket
	}
	p := strings.ToLower(r.URL.Path)
	content := r.Header.Get("Content-Type")
	if r.Method == http.MethodGet && (strings.HasPrefix(p, "/kb/files/") || strings.HasPrefix(p, "/app_data/")) ||
		strings.HasPrefix(content, "multipart/") || content == "application/octet-stream" || r.ContentLength > 1<<20 {
		return transfer
	}
	sse := strings.Contains(r.Header.Get("Accept"), "text/event-stream")
	for _, suffix := range []string{"/cancel", "/pause", "/stop", "/resume", "/status", "/health"} {
		if !sse && strings.HasSuffix(p, suffix) {
			return ordinary
		}
	}
	if r.Method == "POST" || r.Method == "PUT" || r.Method == "PATCH" {
		for _, part := range []string{"/upload", "/restore", "/import"} {
			if strings.Contains(p, part) {
				return transfer
			}
		}
	}
	if sse || strings.Contains(p, "/stream") || strings.HasSuffix(p, "/sse") ||
		strings.HasSuffix(p, "/chat/completions") || strings.HasSuffix(p, "/generate") {
		return stream
	}
	switch p {
	case "/v1/messages", "/api/chat", "/v1/completions", "/v1/responses":
		return stream
	}
	for _, part := range []string{"upload", "download", "import", "backup", "restore"} {
		if strings.Contains(p, part) {
			return transfer
		}
	}
	return ordinary
}

func (s *state) registerDeviceServices(mux *http.ServeMux, transport *deviceTransport) http.HandlerFunc {
	port := transport.port
	// Browsers request /assets and /api from the page's origin. Remember the
	// canonical mount only after a request on that origin passes the device check.
	var originsMu sync.Mutex
	mounts := make(map[string]string)
	proxy := &httputil.ReverseProxy{
		Rewrite: func(req *httputil.ProxyRequest) {
			req.Out.Host = req.In.Host
			if req.Out.Method == http.MethodGet && isStoreMetadata(req.Out) {
				req.Out.Header.Del("Accept-Encoding")
			}
		},
		Transport:     transport,
		FlushInterval: -1,
		ModifyResponse: func(resp *http.Response) error {
			// Keep the box's canonical documentation URL inside its service mount.
			if resp.Request.URL.Path == "/docs" && resp.StatusCode >= 300 && resp.StatusCode < 400 && resp.Header.Get("Location") == "/docs/" {
				resp.Header.Set("Location", "docs/")
			}
			if resp.Request.Context().Value(controlCenterProbeKey{}) == true {
				resp.Header.Del("Access-Control-Allow-Origin")
				resp.Header.Del("Access-Control-Allow-Credentials")
			}
			resp.Header.Set(serviceSourceHeader, "device-upstream")
			resp.Header.Del(serviceErrorHeader)
			if resp.Request.Method == http.MethodGet && isStoreMetadata(resp.Request) {
				return serveStoreMetadata(resp, s.publisher)
			}
			return nil
		},
		ErrorHandler: func(w http.ResponseWriter, _ *http.Request, err error) {
			var networkError *net.OpError
			if errors.As(err, &networkError) && networkError.Op == "dial" {
				deviceServiceError(w, http.StatusServiceUnavailable, "DEVICE_UPSTREAM_CONNECT_FAILED")
				return
			}
			var timeout net.Error
			if errors.As(err, &timeout) && timeout.Timeout() {
				deviceServiceError(w, http.StatusGatewayTimeout, "DEVICE_UPSTREAM_TIMEOUT")
				return
			}
			deviceServiceError(w, http.StatusBadGateway, "DEVICE_UPSTREAM_UNAVAILABLE")
		},
	}

	// Separate pools keep a saturated package queue from blocking its own controls.
	slots := [...]chan struct{}{make(chan struct{}, 128), make(chan struct{}, 64), make(chan struct{}, 16), make(chan struct{}, 64)}
	handle := func(w http.ResponseWriter, r *http.Request) {
		peer, _, _ := net.SplitHostPort(r.RemoteAddr)
		host, hostPort, err := net.SplitHostPort(r.Host)
		if err != nil {
			host = r.Host
		}
		host = strings.Trim(host, "[]")
		agent := r.Pattern == agentPath
		agentHost := strings.HasPrefix(host, "agent-") && strings.HasSuffix(host, ".localhost")
		origin := r.Header.Get("Origin")
		probe := s.controlCenterProbe(r, host, origin)
		if len(r.Header.Values("Origin")) > 1 || !net.ParseIP(peer).IsLoopback() || (host != "localhost" && !net.ParseIP(host).IsLoopback() && !agentHost) ||
			(origin != "" && origin != "http://"+r.Host && !probe) {
			deviceServiceError(w, http.StatusForbidden, "LOCAL_ACCESS_REQUIRED")
			return
		}
		if probe {
			w.Header().Add("Vary", "Origin")
			w.Header().Set("Access-Control-Allow-Origin", origin)
			r = r.WithContext(context.WithValue(r.Context(), controlCenterProbeKey{}, true))
		}
		prefix := r.Pattern
		if agentHost && !agent {
			originsMu.Lock()
			mount := mounts[host]
			originsMu.Unlock()
			if mount == "" {
				deviceServiceError(w, http.StatusNotFound, "UNKNOWN_DEVICE_SERVICE")
				return
			}
			raw := agentPath + url.PathEscape(mount) + r.URL.EscapedPath()
			r.URL.Path, r.URL.RawPath = agentPath+mount+r.URL.Path, raw
			prefix, agent = agentPath, true
		}
		upstreamHost := ""
		if prefix == servicePath || prefix == guardedServicePath {
			service, _, _ := strings.Cut(strings.TrimPrefix(r.URL.Path, prefix), "/")
			upstreamHost = deviceServiceHosts[service]
			if upstreamHost == "" {
				deviceServiceError(w, http.StatusNotFound, "UNKNOWN_DEVICE_SERVICE")
				return
			}
		}
		// TiinyOS validates the workspace request and rewrites its origin
		// to loopback. Chromium's preflight carries no device credentials.
		if !agent && r.Method == http.MethodOptions && origin != "" {
			switch r.Header.Get("Access-Control-Request-Method") {
			case http.MethodGet, http.MethodHead, http.MethodPost, http.MethodPut, http.MethodPatch, http.MethodDelete:
				w.WriteHeader(http.StatusNoContent)
				return
			}
		}
		ids := r.Header.Values(deviceIDHeader)
		id := r.Header.Get(deviceIDHeader)
		if len(ids) > 1 || (len(ids) == 1 && !validProxyTarget(id)) ||
			(prefix == guardedServicePath && id == "") {
			deviceServiceError(w, http.StatusBadRequest, "INVALID_DEVICE_TARGET")
			return
		}
		if prefix == guardedServicePath && r.Method == http.MethodPost && r.URL.Path == guardedServicePath+"agent-services/api/services/download/stream" {
			w.Header().Add("Access-Control-Expose-Headers", serviceSourceHeader)
		}
		list := s.current().Data
		target := list.EffectiveDevice
		route := list.route(port)
		if route.address == "" {
			deviceServiceError(w, http.StatusServiceUnavailable, "DEVICE_NOT_SELECTED")
			return
		}
		if id != "" && id != target.DeviceID && (prefix == guardedServicePath || id != target.SerialNumber) {
			deviceServiceError(w, http.StatusConflict, "DEVICE_TARGET_MISMATCH")
			return
		}
		if agent && !admitAgentPath(w, r, route.id, host, hostPort) {
			return
		}
		if agentHost && r.Pattern == agentPath {
			mount, _, _ := strings.Cut(strings.TrimPrefix(r.URL.Path, agentPath), "/")
			originsMu.Lock()
			if _, known := mounts[host]; !known && len(mount) <= 128 {
				if len(mounts) >= 512 {
					for old := range mounts {
						delete(mounts, old)
						break
					}
				}
				mounts[host] = strings.Clone(mount)
			}
			originsMu.Unlock()
		}
		if !agent && upstreamHost == "" {
			// A device file opened in the browser must not inherit the PC service origin.
			w.Header().Add("Content-Security-Policy", "sandbox")
		}

		// Bind this request to the snapshot used for target validation.
		r.URL.Scheme = "http"
		r.URL.Host = route.address
		r.Host = r.URL.Host
		if upstreamHost != "" {
			r.Host = upstreamHost
			_, path, _ := strings.Cut(strings.TrimPrefix(r.URL.Path, prefix), "/")
			_, rawPath, _ := strings.Cut(strings.TrimPrefix(r.URL.EscapedPath(), prefix), "/")
			r.URL.Path, r.URL.RawPath = "/"+path, "/"+rawPath
		}
		class := deviceRequestClass(r)
		wait := time.NewTimer(3 * time.Second)
		defer wait.Stop()
		select {
		case slots[class] <- struct{}{}:
			defer func() { <-slots[class] }()
		case <-wait.C:
			deviceServiceError(w, http.StatusServiceUnavailable, "DEVICE_PROXY_BUSY")
			return
		case <-r.Context().Done():
			return
		}
		if class == ordinary {
			ctx, cancel := context.WithTimeout(r.Context(), 310*time.Second)
			defer cancel()
			r = r.WithContext(ctx)
		}
		ctx := context.WithValue(r.Context(), deviceRouteKey{}, route)
		proxy.ServeHTTP(w, r.WithContext(ctx))
	}
	for _, pattern := range []string{servicePath, guardedServicePath, agentPath, "/health", "/listen", "/rerank",
		"/v1", "/v1/", "/api", "/api/", "/kb", "/kb/", "/upgrade", "/upgrade/", "/connectors", "/connectors/"} {
		mux.HandleFunc(pattern, handle)
	}
	return handle
}

func validProxyTarget(id string) bool {
	if id == "" || len(id) > 256 {
		return false
	}
	for i := range len(id) {
		if id[i] < '!' || id[i] > '~' || id[i] == ',' {
			return false
		}
	}
	return true
}

var proxyErrorMessages = map[string]string{
	"UNKNOWN_DEVICE_SERVICE":         "unknown device service or path",
	"DEVICE_NOT_SELECTED":            "no selected device connection",
	"INVALID_DEVICE_TARGET":          "one valid X-Device-Id is required",
	"DEVICE_TARGET_MISMATCH":         "selected device does not match X-Device-Id",
	"DEVICE_UPSTREAM_CONNECT_FAILED": "device upstream connection failed; the request was not sent",
	"DEVICE_UPSTREAM_UNAVAILABLE":    "device upstream connection failed",
	"DEVICE_UPSTREAM_TIMEOUT":        "device upstream timed out",
	"DEVICE_PROXY_BUSY":              "device connection capacity reached",
	"LOCAL_ACCESS_REQUIRED":          "untrusted local API caller",
}

func deviceServiceError(w http.ResponseWriter, status int, code string) {
	w.Header().Set(serviceSourceHeader, "pc-service")
	w.Header().Set(serviceErrorHeader, code)
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	writeJSON(w, map[string]any{"error": map[string]string{"code": code, "message": proxyErrorMessages[code]}})
}
