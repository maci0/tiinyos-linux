package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"io/fs"
	"log"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"time"
)

var controlCenterAssets = []string{"app.js", "styles.css", "favicon.svg", "favicon.png"}

func registerServicePages(mux *http.ServeMux, asar, toolsDir string, s *state) {
	versionDir := filepath.Dir(asar)
	if asar == "" || strings.HasPrefix(filepath.Base(versionDir), "1.0.") {
		mux.HandleFunc("GET /webui", s.webUI)
		mux.HandleFunc("GET /docs", s.swagger)
		mux.HandleFunc("GET /docs/swagger", s.swagger)
		return
	}
	for _, file := range []string{"swagger-ui.css", "swagger-ui-bundle.js"} {
		mux.HandleFunc("GET /docs/assets/"+file, func(w http.ResponseWriter, r *http.Request) {
			http.ServeFile(w, r, filepath.Join(toolsDir, "swagger-ui", file))
		})
	}
	var mu sync.Mutex
	var retryAfter time.Time
	recoverFiles := func(file string) bool {
		mu.Lock()
		defer mu.Unlock()
		if _, err := os.Stat(file); err == nil {
			return true
		}
		if time.Now().Before(retryAfter) {
			return false
		}
		// Finish populating the cache even if the browser closes the first tab.
		cmd := exec.Command(filepath.Join(toolsDir, "fetch"), "docs", versionDir)
		cmd.Stderr = os.Stderr
		if err := cmd.Run(); err != nil {
			log.Printf("restoring service files: %v", err)
			retryAfter = time.Now().Add(time.Minute)
			return false
		}
		return true
	}
	available := func(w http.ResponseWriter, file string) bool {
		if _, err := os.Stat(file); errors.Is(err, fs.ErrNotExist) && !recoverFiles(file) {
			http.Error(w, "The service files could not be loaded from the installed release.", http.StatusServiceUnavailable)
			return false
		}
		w.Header().Set("X-Content-Type-Options", "nosniff")
		return true
	}
	uiDir := filepath.Join(versionDir, "service-webui")
	for _, name := range controlCenterAssets {
		file := filepath.Join(uiDir, name)
		mux.HandleFunc("GET /assets/"+name, func(w http.ResponseWriter, r *http.Request) {
			if available(w, file) {
				http.ServeFile(w, r, file)
			}
		})
	}
	mux.HandleFunc("GET /webui", func(w http.ResponseWriter, r *http.Request) {
		file := filepath.Join(uiDir, "index.html")
		if !available(w, file) {
			return
		}
		page, err := os.ReadFile(file)
		if err != nil {
			http.Error(w, "Control center unavailable", 503)
			return
		}
		runtime, _ := json.Marshal(map[string]any{"apiPort": s.cfg.Port, "webUIPort": s.cfg.WebUIPort, "defaultLanguage": "en", "swaggerPath": "/docs"})
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		w.Header().Set("Cache-Control", "no-store")
		w.Header().Set("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self' http: https: ws: wss:; frame-ancestors 'none'; base-uri 'none'")
		_, _ = w.Write(bytes.Replace(page, []byte("{{.RuntimeConfig}}"), runtime, 1))
	})
	for path, name := range map[string]string{"/docs": "index.html", "/docs/openapi": "openapi.json", "/docs/box-openapi": "box-openapi.json", "/docs/swagger": "swagger.json"} {
		file := filepath.Join(versionDir, "service-docs", name)
		mux.HandleFunc("OPTIONS "+path, corsOptions)
		mux.HandleFunc("GET "+path, func(w http.ResponseWriter, r *http.Request) {
			if !available(w, file) {
				return
			}
			if name == "index.html" {
				w.Header().Set("Content-Security-Policy", "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self' http: https:; frame-ancestors 'none'; base-uri 'none'")
			}
			http.ServeFile(w, r, file)
		})
	}
}

// The control center listener only serves its page and four public assets.
// API calls still go through the API listener's access checks.
func controlCenterMux(api http.Handler) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /{$}", func(w http.ResponseWriter, r *http.Request) {
		next := r.Clone(r.Context())
		next.URL.Path = "/webui"
		api.ServeHTTP(w, next)
	})
	for _, file := range controlCenterAssets {
		mux.Handle("GET /assets/"+file, api)
	}
	return mux
}
