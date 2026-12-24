package main

import (
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"strings"
	"testing"
	"time"
)

func TestContainerGateway(t *testing.T) {
	t.Setenv("PCSVR_AUTH_DIR", t.TempDir())
	const parent = "account-key-for-fixture"
	box := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer "+parent {
			t.Error("wrong upstream key")
		}
		io.WriteString(w, `{"data":[]}`)
	}))
	defer box.Close()
	addr := box.Listener.Addr().(*net.TCPAddr)
	s := newState(config{DeviceTTL: time.Hour})
	s.observe(&device{DeviceID: "unit", IPv4Addresses: []ipOnIface{{Address: addr.IP.String()}}})
	transport := newDeviceTransport(s, addr.Port)
	local := httptest.NewServer(serviceMuxWithTransport(s, transport))
	defer local.Close()
	networks := []containerNetwork{{"br-0123456789ab", netip.MustParsePrefix("172.20.0.1/16")}, {"docker0", netip.MustParsePrefix("172.17.0.1/16")}}
	grants := http.NewServeMux()
	s.registerModelGrants(grants, transport)
	gateway := &containerGateway{s, grants, func() []containerNetwork { return networks }}

	manage := func(method, agent string) string {
		t.Helper()
		req, _ := http.NewRequest(method, local.URL+"/agent-model/grants", strings.NewReader(`{"agentId":"`+agent+`","deviceId":"unit","local":false}`))
		req.Header.Set("Authorization", "Bearer "+parent)
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		defer resp.Body.Close()
		raw, _ := io.ReadAll(resp.Body)
		if resp.StatusCode/100 != 2 {
			t.Fatalf("%s %s: %d %s", method, agent, resp.StatusCode, raw)
		}
		_, token, _ := strings.Cut(string(raw), `"apiKey":"`)
		token, _, _ = strings.Cut(token, `"`)
		return token
	}
	call(t, local, http.MethodPost, "/account/update_auth_key", `{"device_id":"unit","auth_key":"`+parent+`"}`)
	other := manage(http.MethodPost, "opencode")
	if got := gateway.address(60000); got != "" {
		t.Fatalf("opened %s without a Decepticon grant", got)
	}
	token := manage(http.MethodPost, containerAgent)
	if got := gateway.address(60000); got != "172.17.0.1:60000" {
		t.Fatalf("address = %q", got)
	}

	const container, models = "172.20.0.5:4000", "/agent-model/v1/models"
	for _, tc := range []struct {
		name, method, path, peer, key string
		want                          int
	}{
		{"container", "GET", models, container, token, 200},
		{"local network peer", "GET", models, "192.168.1.9:4000", token, 403},
		{"loopback peer", "GET", models, "127.0.0.1:4000", token, 403},
		{"no key", "GET", models, container, "", 401},
		{"another agent's grant", "GET", models, container, other, 401},
		{"account key", "GET", models, container, parent, 401},
		{"grant management", "POST", "/agent-model/grants", container, parent, 404},
		{"encoded grant management", "POST", "/agent-model/v1/%2e%2e/grants", container, token, 404},
		{"service API", "GET", "/devices_list", container, token, 404},
		{"unknown model route", "GET", "/agent-model/v1/files", container, token, 404},
	} {
		req := httptest.NewRequest(tc.method, "http://host.docker.internal:60000"+tc.path, nil)
		req.RemoteAddr = tc.peer
		if tc.key != "" {
			req.Header.Set("Authorization", "Bearer "+tc.key)
		}
		w := httptest.NewRecorder()
		gateway.ServeHTTP(w, req)
		if w.Code != tc.want {
			t.Errorf("%s: %d %s, want %d", tc.name, w.Code, w.Body, tc.want)
		}
	}

	manage(http.MethodDelete, containerAgent)
	if got := gateway.address(60000); got != "" {
		t.Fatalf("still open on %s after revocation", got)
	}
}
