package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"
)

const selfTailnetIP = "100.64.0.1"

func tailnetFixture(peers ...tailscaleNode) []byte {
	byKey := map[string]tailscaleNode{}
	for i, peer := range peers {
		byKey[strconv.Itoa(i)] = peer
	}
	raw, _ := json.Marshal(map[string]any{
		"BackendState":   "Running",
		"Self":           tailscaleNode{ID: "self", UserID: 7, TailscaleIPs: []string{"fd7a::1", selfTailnetIP}},
		"Peer":           byKey,
		"CurrentTailnet": map[string]string{"Name": "home"},
	})
	return raw
}

func tailnetBox(id, ip string) tailscaleNode {
	return tailscaleNode{ID: id, UserID: 7, TailscaleIPs: []string{ip}, Online: true}
}

func TestParseTailscaleStatus(t *testing.T) {
	change := func(ip string, edit func(*tailscaleNode)) tailscaleNode {
		node := tailnetBox("node"+ip, ip)
		edit(&node)
		return node
	}
	status, err := parseTailscaleStatus(tailnetFixture(
		tailnetBox("box", "100.64.0.2"),
		change("100.64.0.3", func(n *tailscaleNode) { n.UserID = 8 }),
		change("100.64.0.4", func(n *tailscaleNode) { n.Tags = []string{"tag:server"} }),
		change("100.64.0.5", func(n *tailscaleNode) { n.AltSharerUserID = 9 }),
		change("100.64.0.6", func(n *tailscaleNode) { n.ShareeNode = true }),
		change("100.64.0.7", func(n *tailscaleNode) { n.Expired = true }),
		change("100.64.0.8", func(n *tailscaleNode) { n.ID = "" }),
		change("192.168.1.9", func(n *tailscaleNode) {}),
		change("100.64.0.10", func(n *tailscaleNode) { n.ID = "first" }),
		change("100.64.0.10", func(n *tailscaleNode) { n.ID, n.UserID = "second", 8 }),
		tailnetBox("mirror", selfTailnetIP),
	))
	if err != nil || status.source != selfTailnetIP || !slices.Equal(status.peers, []tailnetNode{{"box", "100.64.0.2", true}}) {
		t.Fatalf("status = %+v, %v", status, err)
	}
	for _, raw := range []string{"", "[]", `{"BackendState":"Running"}`, `{"BackendState":"Running","Self":{"ID":"self"}}`} {
		if _, err := parseTailscaleStatus([]byte(raw)); err == nil {
			t.Errorf("accepted %q", raw)
		}
	}
	for _, raw := range []string{`{"BackendState":"Stopped"}`, `{"BackendState":"Running","Self":{"ID":"self","UserID":7}}`} {
		if status, err := parseTailscaleStatus([]byte(raw)); err != nil || status.source != "" || status.peers != nil {
			t.Errorf("%s = %+v, %v", raw, status, err)
		}
	}
}

type fakeTailnet struct {
	mu      sync.Mutex
	status  []byte
	err     error
	devices map[string]string
	probed  []string
}

func newFakeTailnet(s *state, status []byte, devices map[string]string) (*fakeTailnet, *tailnetDiscovery) {
	fake := &fakeTailnet{status: status, devices: devices}
	discovery := newTailnetDiscovery(s)
	discovery.status = func(context.Context) ([]byte, error) { return fake.status, fake.err }
	discovery.fetch = func(_ context.Context, source, ip string) (*device, bool) {
		fake.mu.Lock()
		defer fake.mu.Unlock()
		fake.probed = append(fake.probed, source+">"+ip)
		id := fake.devices[ip]
		return &device{DeviceID: id, DeviceName: "Box", probedIP: ip, IPv4Addresses: []ipOnIface{
			{Interface: "wlan0", Address: "192.168.1.20"}, {Interface: "tailscale0", Address: ip},
		}}, id != ""
	}
	return fake, discovery
}

func TestTailnetDevice(t *testing.T) {
	ctx := context.Background()
	const ip = "100.64.0.2"
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	fake, discovery := newFakeTailnet(s, tailnetFixture(tailnetBox("box", ip)), map[string]string{ip: "fixture"})
	now := time.Now()
	discovery.refresh(ctx, now)

	data := s.current().Data
	if data.DeviceCount != 1 || len(data.Devices) != 1 || data.EffectiveDevice == nil || data.EffectiveDevice.DeviceIP != ip || data.EffectiveDevice.Local {
		t.Fatalf("remote device = %+v", data)
	}
	want := []deviceEndpoint{{"tailscale0", "vpn", "ipv4", ip, true}, {"wlan0", "wifi", "ipv4", "192.168.1.20", false}}
	if got := data.Devices[0].Endpoints; !slices.Equal(got, want) {
		t.Fatalf("endpoints = %+v", got)
	}
	if route := data.route(80); route.address != ip+":80" || route.tailnet != ip || route.alternate != "" {
		t.Fatalf("remote route = %+v", route)
	}

	// A local network view replaces the remote one and keeps it as the last route.
	s.observeOn(&device{DeviceID: "fixture", lanPeer: "192.168.1.20", IPv4Addresses: []ipOnIface{{"wlan0", "192.168.1.20"}, {"tailscale0", ip}}}, nil)
	data = s.current().Data
	if data.DeviceCount != 1 || data.EffectiveDevice.DeviceIP != "192.168.1.20" || data.route(80).tailnet != ip {
		t.Fatalf("local route = %+v", data.route(80))
	}
	if got := data.Devices[0].Endpoints[0]; got.Address != ip || !got.Reachable {
		t.Fatalf("local endpoints = %+v", data.Devices[0].Endpoints)
	}

	// Leaving that network returns to the remote route.
	s.mu.Lock()
	s.found["fixture"].seen = now.Add(-time.Minute)
	s.mu.Unlock()
	if got := s.current().Data.EffectiveDevice; got == nil || got.DeviceIP != ip {
		t.Fatalf("after leaving = %+v", got)
	}

	// One lost answer is tolerated. The second removes the device.
	fake.devices = nil
	discovery.refresh(ctx, now.Add(2*time.Second))
	if len(s.current().Data.Devices) != 1 {
		t.Fatal("one lost answer removed the device")
	}
	discovery.refresh(ctx, now.Add(4*time.Second))
	if len(s.current().Data.Devices) != 0 {
		t.Fatal("silent device remained")
	}

	// It returns within five seconds, and a stopped tunnel removes it at once.
	fake.devices = map[string]string{ip: "fixture"}
	discovery.refresh(ctx, now.Add(9*time.Second))
	if len(s.current().Data.Devices) != 1 {
		t.Fatal("device did not return")
	}
	fake.err = errors.New("stopped")
	discovery.refresh(ctx, now.Add(11*time.Second))
	if len(s.current().Data.Devices) != 0 {
		t.Fatal("device survived a stopped tunnel")
	}
}

func TestTailnetInterval(t *testing.T) {
	const ip = "100.64.0.2"
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	fake, discovery := newFakeTailnet(s, tailnetFixture(tailnetBox("box", ip)), nil)
	expect := func(when string, want time.Duration) {
		t.Helper()
		if got := discovery.interval(); got != want {
			t.Errorf("%s: interval %v, want %v", when, got, want)
		}
	}
	now := time.Now()
	discovery.refresh(t.Context(), now)
	expect("no Tiiny", tailnetIdleEvery)

	fake.devices = map[string]string{ip: "fixture"}
	now = now.Add(tailnetIdleEvery)
	discovery.refresh(t.Context(), now)
	expect("reachable Tiiny", tailnetEvery)

	fake.status = []byte(`{"BackendState":"Stopped"}`)
	discovery.refresh(t.Context(), now.Add(tailnetEvery))
	expect("stopped tunnel", tailnetIdleEvery)

	s.mu.Lock()
	s.found["fixture"] = &device{DeviceID: "fixture", IPv4Addresses: []ipOnIface{{Interface: "tailscale0", Address: ip}}}
	s.mu.Unlock()
	expect("advertised by a local Tiiny", tailnetEvery)
}

func TestTailnetIdentity(t *testing.T) {
	ctx, now := context.Background(), time.Now()
	const first, second = "100.64.0.2", "100.64.0.3"
	devices := func(s *state) int { return len(s.current().Data.Devices) }

	t.Run("offline peers", func(t *testing.T) {
		s := newState(config{DeviceTTL: defaultDeviceTTL})
		node := tailnetBox("box", first)
		node.Online = false
		fake, discovery := newFakeTailnet(s, tailnetFixture(node), map[string]string{first: "fixture"})
		discovery.refresh(ctx, now)
		if len(fake.probed) != 0 {
			t.Fatalf("probed %v", fake.probed)
		}
		s.observeOn(&device{DeviceID: "fixture", IPv4Addresses: []ipOnIface{{"tailscale0", first}}}, nil)
		discovery.refresh(ctx, now)
		if !slices.Equal(fake.probed, []string{selfTailnetIP + ">" + first}) {
			t.Fatalf("known offline peer: probed %v", fake.probed)
		}
	})
	t.Run("wrong device", func(t *testing.T) {
		s := newState(config{DeviceTTL: defaultDeviceTTL})
		s.observeOn(&device{DeviceID: "fixture", lanPeer: "192.168.1.20", IPv4Addresses: []ipOnIface{{"wlan0", "192.168.1.20"}, {"tailscale0", first}}}, nil)
		_, discovery := newFakeTailnet(s, tailnetFixture(tailnetBox("box", first)), map[string]string{first: "other"})
		discovery.refresh(ctx, now)
		if data := s.current().Data; data.DeviceCount != 1 || data.EffectiveDevice.DeviceID != "fixture" || data.route(80).tailnet != "" {
			t.Fatalf("accepted another device: %+v", data)
		}
	})
	t.Run("changed device", func(t *testing.T) {
		s := newState(config{DeviceTTL: defaultDeviceTTL})
		fake, discovery := newFakeTailnet(s, tailnetFixture(tailnetBox("box", first)), map[string]string{first: "fixture"})
		discovery.refresh(ctx, now)
		fake.devices = map[string]string{first: "other"}
		discovery.refresh(ctx, now.Add(2*time.Second))
		if devices(s) != 0 {
			t.Fatal("peer changed its device id")
		}
	})
	t.Run("two claims", func(t *testing.T) {
		s := newState(config{DeviceTTL: defaultDeviceTTL})
		_, discovery := newFakeTailnet(s, tailnetFixture(tailnetBox("a", first), tailnetBox("b", second)), map[string]string{first: "fixture", second: "fixture"})
		discovery.refresh(ctx, now)
		if devices(s) != 0 {
			t.Fatal("two peers claimed one device")
		}
	})
	t.Run("other peers are probed less often", func(t *testing.T) {
		s := newState(config{DeviceTTL: defaultDeviceTTL})
		fake, discovery := newFakeTailnet(s, tailnetFixture(tailnetBox("phone", first)), nil)
		for i := range 60 {
			discovery.refresh(ctx, now.Add(time.Duration(i)*2*time.Second))
		}
		if len(fake.probed) != 6 {
			t.Fatalf("%d probes in two minutes", len(fake.probed))
		}
	})
	t.Run("selection", func(t *testing.T) {
		s := newState(config{DeviceTTL: defaultDeviceTTL})
		_, discovery := newFakeTailnet(s, tailnetFixture(tailnetBox("box", first)), map[string]string{first: "fixture"})
		discovery.refresh(ctx, now)
		usb := true
		s.mu.Lock()
		s.selected, s.selectedLocal, s.autoSelect = "fixture", &usb, false
		s.mu.Unlock()
		data := s.current().Data
		if data.SelectedDevice.Reachable || data.EffectiveDevice == nil || data.EffectiveDevice.DeviceIP != first {
			t.Fatalf("USB selection = %+v, effective %+v", data.SelectedDevice, data.EffectiveDevice)
		}
	})
}

func TestTailnetDial(t *testing.T) {
	const ip, source = "127.0.0.2", "127.0.0.5"
	id := "fixture"
	from := make(chan string, 4)
	metadata := serveOn(t, ip, 0, func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, map[string]string{"device_id": id})
	})
	box := serveOn(t, ip, 0, func(w http.ResponseWriter, r *http.Request) {
		host, _, _ := net.SplitHostPort(r.RemoteAddr)
		from <- host
	})
	port := func(l net.Listener) int { return l.Addr().(*net.TCPAddr).Port }
	s := newState(config{DeviceTTL: defaultDeviceTTL, DiscoverHTTP: port(metadata.Listener), DevicePath: "/device.json"})
	s.tailnet = map[string]*tailnetPeer{id: {&device{DeviceID: id, probedIP: ip}, source}}
	get := func(route deviceRoute) error {
		req, _ := http.NewRequestWithContext(context.WithValue(t.Context(), deviceRouteKey{}, route), "GET", "http://"+route.address, nil)
		resp, err := newDeviceTransport(s, port(box.Listener)).RoundTrip(req)
		if err == nil {
			io.Copy(io.Discard, resp.Body)
			resp.Body.Close()
		}
		return err
	}
	// The direct address refuses the connection, then the Tailscale route answers.
	dead := net.JoinHostPort("127.0.0.3", strconv.Itoa(port(box.Listener)))
	if err := get(deviceRoute{id: id, address: dead, tailnet: ip}); err != nil || <-from != source {
		t.Fatalf("Tailscale fallback: %v", err)
	}
	id = "other"
	if err := get(deviceRoute{id: "fixture", address: dead, tailnet: ip}); err == nil {
		t.Fatal("fallback reached another device")
	}
	if _, err := s.dialDevice(t.Context(), "tcp", "100.64.0.9:80"); err == nil || !strings.Contains(err.Error(), "no verified Tailscale route") {
		t.Fatalf("unverified address: %v", err)
	}
}

func TestFindTailscaleRejectsUserFiles(t *testing.T) {
	if os.Getuid() == 0 {
		t.Skip("needs a file that root does not own")
	}
	previous := tailscalePaths
	t.Cleanup(func() { tailscalePaths = previous })
	path := filepath.Join(t.TempDir(), "tailscale")
	if err := os.WriteFile(path, []byte("#!/bin/sh\n"), 0o755); err != nil {
		t.Fatal(err)
	}
	tailscalePaths = []string{path}
	if got := findTailscale(); got != "" {
		t.Fatalf("accepted %s", got)
	}
}
