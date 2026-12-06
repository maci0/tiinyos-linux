package main

import (
	"encoding/json"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"time"
)

func TestTradingAgentsDefaultContext(t *testing.T) {
	for _, data := range []string{
		`[{"id":"a","context_window":16384}]`,
		`[{"id":"a","aliases":["default"],"context_window":0}]`,
		`[{"id":"a","aliases":["default"],"context_window":8192},{"id":"b","aliases":["default"],"context_window":4096}]`,
		`[{"id":"a","aliases":["default"],"context_window":8192},{"id":"default","max_model_len":4096}]`,
	} {
		body := `{"data":` + data + `}`
		if got := string(tradingAgentsModels([]byte(body))); got != body {
			t.Fatalf("unexpected model projection for %s", data)
		}
	}
	raw := []byte(`{"data":[{"id":"default","context_window":8192}]}`)
	if got := string(tradingAgentsModels(raw)); got != `{"data":[{"context_window":8192,"id":"default","max_model_len":8192}]}` {
		t.Fatalf("explicit default model: %s", got)
	}
}

func TestModelGrantLifecycle(t *testing.T) {
	t.Setenv("PCSVR_AUTH_DIR", t.TempDir())
	const parent = "account-key-for-fixture"
	stop := make(chan struct{})
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Host != "api.tiiny" || r.Header.Get("Authorization") != "Bearer "+parent || r.Header.Get("Cookie") != "" {
			t.Error("model request was routed with incorrect authority")
		}
		switch r.URL.Path {
		case "/v1/models":
			w.Header().Set("Content-Type", "application/json")
			io.WriteString(w, `{"data":[{"id":"fixture-model","context_window":65536,"aliases":["default"]}]}`)
		case "/v1/chat/completions":
			if r.URL.Query().Get("test") != "stream" {
				t.Error("missing query")
			}
			w.Header().Set("Content-Type", "text/event-stream")
			io.WriteString(w, "data: first\n\n")
			w.(http.Flusher).Flush()
			<-r.Context().Done()
			close(stop)
		default:
			t.Error("unexpected model route")
			w.WriteHeader(404)
		}
	}))
	defer up.Close()
	addr := up.Listener.Addr().(*net.TCPAddr)
	var stateUnderTest *state
	start := func() *httptest.Server {
		s := newState(config{DeviceTTL: time.Hour})
		stateUnderTest = s
		s.observe(&device{DeviceID: "unit", IPv4Addresses: []ipOnIface{{Address: addr.IP.String()}}})
		return httptest.NewServer(serviceMux(s, addr.Port))
	}
	srv := start()
	defer func() { srv.Close() }()
	_, status := call(t, srv, http.MethodGet, "/status", "")
	if !slices.Contains(status["api_capabilities"].([]any), "agent-model-grants-v1") {
		t.Fatal("service does not advertise its model grant API")
	}
	request := func(method, path, body, key string, expected int) string {
		t.Helper()
		r, err := http.NewRequest(method, srv.URL+path, strings.NewReader(body))
		if err != nil {
			t.Fatal(err)
		}
		if key != "" {
			r.Header.Set("Authorization", "Bearer "+key)
		}
		r.Header.Set("Content-Type", "application/json")
		r.Header.Set("Cookie", "fixture-cookie=private")
		resp, err := srv.Client().Do(r)
		if err != nil {
			t.Fatal(err)
		}
		defer resp.Body.Close()
		raw, err := io.ReadAll(resp.Body)
		if err != nil {
			t.Fatal(err)
		}
		if resp.StatusCode != expected {
			t.Fatalf("%s %s: wanted %d, got %d", method, path, expected, resp.StatusCode)
		}
		return string(raw)
	}
	login := func(key string) {
		t.Helper()
		raw := request("POST", "/account/update_auth_key", `{"device_id":"unit","auth_key":"`+key+`"}`, "", 200)
		if !strings.Contains(raw, `"status":"ok"`) {
			t.Fatal("fixture account update failed")
		}
	}
	scope := func(id string) string { return `{"agentId":"` + id + `","deviceId":"unit","local":false}` }
	issue := func(id, key string) string {
		t.Helper()
		var rec struct {
			APIKey  string    `json:"apiKey"`
			Expires time.Time `json:"expiresAt"`
		}
		raw := request("POST", "/agent-model/grants", scope(id), key, 201)
		if json.Unmarshal([]byte(raw), &rec) != nil || len(rec.APIKey) != 64 || time.Until(rec.Expires) < 23*time.Hour {
			t.Fatal("invalid model receipt")
		}
		return rec.APIKey
	}
	models := "/agent-model/v1/models"
	login(parent)
	request("POST", "/agent-model/grants", scope("cline"), "", 401)
	request("POST", "/agent-model/grants", scope("cline"), "unrelated-fixture", 401)
	request("POST", "/agent-model/grants", `{"deviceId":"unit","local":false}`, parent, 400)
	cline, goose := issue("cline", parent), issue("goose", parent)
	if cline == goose || cline != issue("cline", parent) {
		t.Fatal("agent grant isolation or reuse failed")
	}
	if list := request("GET", models, "", cline, 200); !strings.Contains(list, "fixture-model") || strings.Contains(list, "max_model_len") {
		t.Fatal("unrelated model list changed")
	}
	if list := request("GET", models, "", issue("tradingagents", parent), 200); !strings.Contains(list, `"id":"default"`) || !strings.Contains(list, `"max_model_len":65536`) {
		t.Fatal("TradingAgents did not receive the selected model's reported context")
	}
	request("GET", models, "", parent, 401)
	request("POST", "/agent-model/grants", scope("goose"), cline, 401)
	request("POST", "/agent-model/v1/images/generations", "{}", cline, 404)
	reg := filepath.Join(authDir(), "agent_model", grantFile)
	raw, err := os.ReadFile(reg)
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(raw), parent) || strings.Contains(string(raw), cline) || strings.Contains(string(raw), goose) {
		t.Fatal("grant registry contains a usable credential")
	}
	srv.Close()
	srv = start()
	request("GET", models, "", cline, 200)
	fresh := issue("cline", parent)
	if fresh == cline {
		t.Fatal("raw token survived service restart")
	}
	stateUnderTest.observe(&device{DeviceID: "other", IPv4Addresses: []ipOnIface{{Address: addr.IP.String()}}})
	for _, id := range []string{"other", "unit"} {
		body := request("POST", "/select_device", `{"device_id":"`+id+`","local":false}`, "", 200)
		if !strings.Contains(body, `"status":"ok"`) {
			t.Fatal("could not change selected fixture")
		}
		if id == "other" {
			request("GET", models, "", cline, 401)
			request("POST", "/agent-model/grants", scope("cline"), parent, 401)
		}
	}
	request("GET", models, "", cline, 200)
	r, _ := http.NewRequest("POST", srv.URL+"/agent-model/v1/chat/completions?test=stream", strings.NewReader("{}"))
	r.Header.Set("Authorization", "Bearer "+cline)
	resp, err := srv.Client().Do(r)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	first := make([]byte, len("data: first\n\n"))
	if _, err := io.ReadFull(resp.Body, first); err != nil || string(first) != "data: first\n\n" {
		t.Fatal("first model event did not stream")
	}
	request("DELETE", "/agent-model/grants", scope("cline"), parent, 204)
	select {
	case <-stop:
	case <-time.After(3 * time.Second):
		t.Fatal("revocation left inference stream active")
	}
	request("GET", models, "", cline, 401)
	request("GET", models, "", fresh, 401)
	request("GET", models, "", goose, 200)
	login("replacement-account-key")
	request("GET", models, "", goose, 401)
	login(parent)
	request("GET", models, "", goose, 401)
	last := issue("goose", parent)
	request("DELETE", "/account/auth_keys", `{"device_id":"unit"}`, "", 200)
	login(parent)
	request("GET", models, "", last, 401)
	if err = os.WriteFile(reg, []byte("null"), 0600); err != nil {
		t.Fatal(err)
	}
	request("POST", "/agent-model/grants", scope("cline"), parent, 503)
	if raw, err = os.ReadFile(reg); err != nil || string(raw) != "null" {
		t.Fatal("corrupt store was overwritten")
	}
}
