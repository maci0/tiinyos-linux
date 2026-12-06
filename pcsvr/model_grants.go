package main

import (
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"maps"
	"net/http"
	"net/http/httputil"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"sync"
	"syscall"
	"time"
)

type modelScope struct {
	Agent  string `json:"agentId"`
	Device string `json:"deviceId"`
	Local  bool   `json:"local"`
}

type modelGrant struct {
	modelScope
	Parent    string    `json:"parentFingerprint"`
	TokenHash string    `json:"tokenHash"`
	Expires   time.Time `json:"expiresAt"`
}

type modelLease struct {
	grant  modelGrant
	cancel context.CancelFunc
}

type modelGrants struct {
	mu     sync.Mutex
	active map[*modelLease]bool
	issued map[modelGrant]string
}

var (
	modelID             = regexp.MustCompile(`^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$`)
	errGrantUnavailable = errors.New("model grant store unavailable")
	errNoModelGrant     = errors.New("model authorization required")
)

func keyFingerprint(key string) string {
	sum := sha256.Sum256([]byte(key))
	return hex.EncodeToString(sum[:])
}

const grantFile = "linux-grants.json"

func grantTransaction(write bool, apply func(*[]modelGrant) (bool, error)) error {
	return editProfileFile(filepath.Join(authDir(), "agent_model"), grantFile, write, func(f *os.File, err error) ([]byte, error) {
		reg := struct {
			Version int          `json:"version"`
			Grants  []modelGrant `json:"grants"`
		}{}
		if err == nil {
			info, err := f.Stat()
			if err != nil || !info.Mode().IsRegular() || info.Size() > 1<<20 {
				return nil, errGrantUnavailable
			}
			raw, err := io.ReadAll(io.LimitReader(f, (1<<20)+1))
			if err != nil || len(raw) > 1<<20 || json.Unmarshal(raw, &reg) != nil || reg.Version != 1 || reg.Grants == nil || len(reg.Grants) > 512 {
				return nil, errGrantUnavailable
			}
		} else if !os.IsNotExist(err) {
			return nil, err
		}
		reg.Version = 1
		changed, err := apply(&reg.Grants)
		if err != nil || !changed {
			return nil, err
		}
		return json.Marshal(reg)
	})
}

func modelBearer(r *http.Request) string {
	values := r.Header.Values("Authorization")
	if len(values) != 1 || len(values[0]) > 4103 {
		return ""
	}
	key, ok := strings.CutPrefix(values[0], "Bearer ")
	if !ok || !validProxyToken(key) {
		return ""
	}
	return key
}

func validProxyToken(key string) bool {
	if len(key) == 0 || len(key) > 4096 {
		return false
	}
	for i := range len(key) {
		if key[i] <= 32 || key[i] >= 127 || key[i] == ',' {
			return false
		}
	}
	return true
}

// Callers hold g.mu across the account change and retirement of its model leases.
func (g *modelGrants) retireDevice(device, currentKey string) error {
	parent := keyFingerprint(currentKey)
	obsolete := func(v modelGrant) bool { return v.Device == device && (currentKey == "" || v.Parent != parent) }
	for v := range g.issued {
		if obsolete(v) {
			delete(g.issued, v)
		}
	}
	for lease := range g.active {
		if obsolete(lease.grant) {
			lease.cancel()
		}
	}
	_, err := os.Lstat(filepath.Join(authDir(), "agent_model", grantFile))
	if os.IsNotExist(err) || errors.Is(err, syscall.ENOTDIR) {
		return nil
	}
	if err != nil {
		return err
	}
	return grantTransaction(true, func(rows *[]modelGrant) (bool, error) {
		before := len(*rows)
		*rows = slices.DeleteFunc(*rows, obsolete)
		return before != len(*rows), nil
	})
}

func (s *state) manageModelGrant(w http.ResponseWriter, r *http.Request, key string) {
	var input struct {
		Agent  string `json:"agentId"`
		Device string `json:"deviceId"`
		Local  *bool  `json:"local"`
	}
	dec := json.NewDecoder(http.MaxBytesReader(w, r.Body, 4096))
	dec.DisallowUnknownFields()
	if dec.Decode(&input) != nil || dec.Decode(new(any)) != io.EOF || !modelID.MatchString(input.Agent) || !modelID.MatchString(input.Device) || input.Local == nil {
		http.Error(w, "Invalid model grant request", 400)
		return
	}
	scope := modelScope{input.Agent, input.Device, *input.Local}
	g := &s.model
	g.mu.Lock()
	defer g.mu.Unlock()
	info, ok := loadAuthFile(scope.Device)
	target := s.current().Data.EffectiveDevice
	now := time.Now().UTC()
	if !ok || !now.Before(info.ExpireTime) || !hmac.Equal([]byte(key), []byte(info.AuthKey)) || target == nil || target.DeviceID != scope.Device || target.Local != scope.Local {
		http.Error(w, "Model authorization required", 401)
		return
	}
	var issued modelGrant
	var token string
	parent := keyFingerprint(key)
	err := grantTransaction(true, func(rows *[]modelGrant) (bool, error) {
		before := len(*rows)
		*rows = slices.DeleteFunc(*rows, func(v modelGrant) bool {
			return !v.Expires.After(now) || v.Device == scope.Device && v.Parent != parent || v.modelScope == scope && r.Method == http.MethodDelete
		})
		retained := make(map[modelGrant]bool, len(*rows))
		for _, v := range *rows {
			retained[v] = true
			if v.modelScope == scope && g.issued[v] != "" && (v.Expires.Sub(now) > time.Minute || !v.Expires.Before(info.ExpireTime)) {
				issued, token = v, g.issued[v]
			}
		}
		maps.DeleteFunc(g.issued, func(v modelGrant, _ string) bool { return !retained[v] })
		if r.Method == http.MethodDelete || token != "" {
			return before != len(*rows), nil
		}
		if len(*rows) >= 512 {
			return false, errGrantUnavailable
		}
		expiry := now.Add(24 * time.Hour)
		if info.ExpireTime.Before(expiry) {
			expiry = info.ExpireTime.UTC()
		}
		var random [32]byte
		rand.Read(random[:])
		token = hex.EncodeToString(random[:])
		issued = modelGrant{scope, parent, keyFingerprint(token), expiry}
		*rows = append(*rows, issued)
		return true, nil
	})
	if err != nil {
		http.Error(w, "Model grant store unavailable", 503)
		return
	}
	if r.Method == http.MethodDelete {
		for lease := range g.active {
			if lease.grant.modelScope == scope {
				lease.cancel()
			}
		}
		w.WriteHeader(204)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	if g.issued == nil {
		g.issued = make(map[modelGrant]string)
	}
	g.issued[issued] = token
	w.WriteHeader(201)
	json.NewEncoder(w).Encode(map[string]any{"apiKey": token, "expiresAt": issued.Expires})
}

func resolveModelGrant(target *published, key string) (modelGrant, authFileInfo, error) {
	if target == nil || !modelID.MatchString(target.DeviceID) || len(key) != 64 {
		return modelGrant{}, authFileInfo{}, errNoModelGrant
	}
	info, ok := loadAuthFile(target.DeviceID)
	now := time.Now()
	if !ok || !now.Before(info.ExpireTime) {
		return modelGrant{}, authFileInfo{}, errNoModelGrant
	}
	parent := keyFingerprint(info.AuthKey)
	digest := keyFingerprint(key)
	var found modelGrant
	err := grantTransaction(false, func(rows *[]modelGrant) (bool, error) {
		for _, v := range *rows {
			if v.Device == target.DeviceID && v.Local == target.Local && v.Parent == parent && v.Expires.After(now) && hmac.Equal([]byte(v.TokenHash), []byte(digest)) {
				found = v
				return false, nil
			}
		}
		return false, errNoModelGrant
	})
	return found, info, err
}

type modelUpstreamKey struct{}

// TradingAgents probes its configured model by exact ID and reads vLLM's max_model_len.
func tradingAgentsModels(raw []byte) []byte {
	var doc map[string]json.RawMessage
	var rows []map[string]json.RawMessage
	if json.Unmarshal(raw, &doc) != nil || json.Unmarshal(doc["data"], &rows) != nil {
		return raw
	}
	var match map[string]json.RawMessage
	aliasCount := 0
	for _, row := range rows {
		var id string
		var aliases []string
		if json.Unmarshal(row["id"], &id) != nil || id == "" {
			continue
		}
		if id == "default" {
			match, aliasCount = row, 0
			break
		}
		if json.Unmarshal(row["aliases"], &aliases) == nil && slices.Contains(aliases, "default") {
			match = row
			aliasCount++
		}
	}
	if match == nil || aliasCount > 1 {
		return raw
	}
	var window int64
	if json.Unmarshal(match["max_model_len"], &window) != nil || window <= 0 {
		if json.Unmarshal(match["context_window"], &window) != nil || window <= 0 {
			return raw
		}
	} else if aliasCount == 0 {
		return raw
	}
	if aliasCount == 1 {
		match = maps.Clone(match)
		setJSON(match, "id", "default")
		delete(match, "aliases")
		rows = append(rows, match)
	}
	setJSON(match, "max_model_len", window)
	setJSON(doc, "data", rows)
	out, _ := json.Marshal(doc)
	return out
}

func (s *state) registerModelGrants(mux *http.ServeMux, transport *deviceTransport) {
	port := transport.port
	proxy := &httputil.ReverseProxy{
		Transport: transport, FlushInterval: -1,
		Rewrite: func(req *httputil.ProxyRequest) {
			ctx := req.In.Context()
			req.Out.URL.Scheme = "http"
			req.Out.URL.Host = ctx.Value(deviceRouteKey{}).(deviceRoute).address
			req.Out.URL.Path = strings.TrimPrefix(req.In.URL.Path, "/agent-model")
			req.Out.URL.RawPath = ""
			req.Out.Host = deviceServiceHosts["api"]
			req.Out.Header = make(http.Header)
			for _, h := range []string{"Accept", "Content-Type"} {
				if v := req.In.Header.Get(h); v != "" {
					req.Out.Header.Set(h, v)
				}
			}
			req.Out.Header.Set("Authorization", "Bearer "+ctx.Value(modelUpstreamKey{}).(string))
		},
		ModifyResponse: func(resp *http.Response) error {
			if resp.StatusCode >= 300 && resp.StatusCode < 400 {
				return errors.New("unexpected model redirect")
			}
			head := make(http.Header)
			for _, h := range []string{"Content-Type", "Content-Encoding", "Content-Length", "Retry-After"} {
				if v := resp.Header.Get(h); v != "" {
					head.Set(h, v)
				}
			}
			head.Set("Cache-Control", "no-store")
			resp.Header = head
			resp.Trailer = nil
			return nil
		},
		ErrorHandler: func(w http.ResponseWriter, r *http.Request, err error) {
			http.Error(w, "Model request unavailable", 502)
		},
	}
	mux.HandleFunc("/agent-model/", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		key := modelBearer(r)
		if key == "" || len(r.Header.Values("Origin")) != 0 || r.Header.Get("Upgrade") != "" {
			http.Error(w, "Model authorization required", 401)
			return
		}
		path := r.URL.EscapedPath()
		if path == "/agent-model/grants" && (r.Method == http.MethodPost || r.Method == http.MethodDelete) {
			s.manageModelGrant(w, r, key)
			return
		}
		switch r.Method + " " + path {
		case "GET /agent-model/v1/models", "POST /agent-model/v1/chat/completions", "POST /agent-model/v1/completions", "POST /agent-model/v1/embeddings", "POST /agent-model/v1/responses":
		default:
			http.Error(w, "Model operation unavailable", 404)
			return
		}
		g := &s.model
		g.mu.Lock()
		list := s.current().Data
		grant, info, err := resolveModelGrant(list.EffectiveDevice, key)
		if err != nil {
			g.mu.Unlock()
			if errors.Is(err, errNoModelGrant) {
				http.Error(w, "Model authorization required", 401)
			} else {
				http.Error(w, "Model grant store unavailable", 503)
			}
			return
		}
		concurrent := 0
		for lease := range g.active {
			if lease.grant == grant {
				concurrent++
			}
		}
		if concurrent >= 4 || len(g.active) >= 128 {
			g.mu.Unlock()
			http.Error(w, "Model service busy", http.StatusTooManyRequests)
			return
		}
		route := list.route(port)
		ctx, cancel := context.WithDeadline(r.Context(), grant.Expires)
		lease := &modelLease{grant, cancel}
		if g.active == nil {
			g.active = make(map[*modelLease]bool)
		}
		g.active[lease] = true
		g.mu.Unlock()
		defer func() {
			cancel()
			g.mu.Lock()
			delete(g.active, lease)
			g.mu.Unlock()
		}()
		ctx = context.WithValue(ctx, deviceRouteKey{}, route)
		ctx = context.WithValue(ctx, modelUpstreamKey{}, info.AuthKey)
		// A second process can revoke the persisted grant while a stream is open.
		go func() {
			tick := time.NewTicker(time.Second)
			defer tick.Stop()
			for {
				select {
				case <-ctx.Done():
					return
				case <-tick.C:
					if _, _, err := resolveModelGrant(s.current().Data.EffectiveDevice, key); err != nil {
						cancel()
						return
					}
				}
			}
		}()
		handler := proxy
		if grant.Agent == "tradingagents" && path == "/agent-model/v1/models" {
			models := *proxy
			models.ModifyResponse = func(resp *http.Response) error {
				if err := proxy.ModifyResponse(resp); err != nil {
					return err
				}
				return patchJSONResponse(resp, 1<<20, tradingAgentsModels)
			}
			handler = &models
		}
		handler.ServeHTTP(w, r.WithContext(ctx))
	})
}
