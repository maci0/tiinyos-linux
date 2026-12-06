package main

import (
	"bytes"
	"context"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"strconv"
	"sync/atomic"
	"testing"
	"time"
)

func serveOn(t *testing.T, ip string, port int, handler http.HandlerFunc) *httptest.Server {
	t.Helper()
	listener, err := net.Listen("tcp4", net.JoinHostPort(ip, strconv.Itoa(port)))
	if err != nil {
		t.Fatal(err)
	}
	server := httptest.NewUnstartedServer(handler)
	server.Listener.Close()
	server.Listener = listener
	server.Start()
	t.Cleanup(server.Close)
	return server
}

func TestSameDeviceFailover(t *testing.T) {
	const primary, alternate = "127.0.0.2", "127.0.0.1"
	var probes, delivered atomic.Int32
	var wrongID, redirect atomic.Bool
	metadata := serveOn(t, alternate, 0, func(w http.ResponseWriter, r *http.Request) {
		probes.Add(1)
		if r.URL.Path != "/device.json" || r.Header.Get("Authorization") != "" || r.Header.Get("Cookie") != "" || r.Method != "GET" {
			t.Error("unexpected discovery request")
		}
		if redirect.Load() {
			http.Redirect(w, r, "/other", http.StatusFound)
			return
		}
		id := "fixture"
		if wrongID.Load() {
			id = "other"
		}
		writeJSON(w, map[string]string{"device_id": id})
	})
	body := bytes.Repeat([]byte("unbuffered upload "), 20000)
	box := serveOn(t, alternate, 0, func(w http.ResponseWriter, r *http.Request) {
		delivered.Add(1)
		if r.Host != "api.tiiny" || r.URL.RequestURI() != "/upload/a%2Fb?mode=test" || r.Header.Get("Authorization") != "Bearer fixture" {
			t.Errorf("alternate request: %s %s", r.Host, r.URL.RequestURI())
		}
		got, err := io.ReadAll(r.Body)
		if err != nil || !bytes.Equal(got, body) {
			t.Error("upload changed")
		}
		w.WriteHeader(http.StatusCreated)
	})
	port := box.Listener.Addr().(*net.TCPAddr).Port
	s := newState(config{DeviceTTL: defaultDeviceTTL, DiscoverHTTP: metadata.Listener.Addr().(*net.TCPAddr).Port, DevicePath: "/device.json"})
	// Only the USB view is visible. Wi-Fi came from that device's metadata.
	s.observe(&device{DeviceID: "fixture", probedIP: primary, USB: &usbLink{Active: 1, DeviceIP: primary}, IPv4Addresses: []ipOnIface{{Address: alternate}, {Address: primary}}})
	transport := newDeviceTransport(s, port)
	var seconds atomic.Int64
	transport.now = func() time.Time { return time.Unix(seconds.Load(), 0) }
	server := httptest.NewServer(proxyOrLocal(serviceMuxWithTransport(s, transport), http.NewServeMux(), func() deviceRoute {
		return s.current().Data.route(port)
	}, transport))
	defer server.Close()
	post := func(want int, legacy bool) {
		t.Helper()
		// Omit a content length and GetBody so a replay would need buffering.
		req, _ := http.NewRequest("POST", server.URL+guardedServicePath+"api/upload/a%2Fb?mode=test", io.NopCloser(bytes.NewReader(body)))
		if legacy {
			req.URL.Path, req.URL.RawPath = "/upload/a/b", "/upload/a%2Fb"
			req.Host = "api.tiiny"
		}
		req.Header.Set(deviceIDHeader, "fixture")
		req.Header.Set("Authorization", "Bearer fixture")
		res, err := server.Client().Do(req)
		if err != nil {
			t.Fatal(err)
		}
		defer res.Body.Close()
		if res.StatusCode != want {
			t.Errorf("got %d, want %d", res.StatusCode, want)
		}
	}
	post(201, true)
	post(201, false)
	if s.targetIP() != primary || delivered.Load() != 2 || probes.Load() != 2 {
		t.Fatal("alternate changed selection or delivery count")
	}
	wrongID.Store(true)
	post(503, false)
	wrongID.Store(false)
	redirect.Store(true)
	post(503, false)
	redirect.Store(false)
	if delivered.Load() != 2 || probes.Load() != 4 {
		t.Fatal("alternate identity check failed")
	}

	// Once accepted by primary TCP, neither an HTTP failure nor a lost
	// response after reading the upload may send the request to Wi-Fi.
	var drop atomic.Bool
	var primaryRequests atomic.Int32
	serveOn(t, primary, port, func(w http.ResponseWriter, r *http.Request) {
		primaryRequests.Add(1)
		_, _ = io.Copy(io.Discard, r.Body)
		if drop.Load() {
			conn, _, err := http.NewResponseController(w).Hijack()
			if err != nil {
				t.Error(err)
				return
			}
			conn.Close()
			return
		}
		w.WriteHeader(502)
	})
	post(201, false) // The primary is now available but still cooling down.
	seconds.Store(120)
	post(502, false)
	drop.Store(true)
	post(502, false)
	if delivered.Load() != 3 || primaryRequests.Load() != 2 || probes.Load() != 5 {
		t.Fatal("upstream failure replayed the upload")
	}
}

func TestProxyRouteUsesSelectedDeviceOnly(t *testing.T) {
	target := &published{DeviceID: "A", DeviceIP: "192.0.2.1", Local: false, Reachable: true}
	list := deviceList{EffectiveDevice: target, Devices: []published{*target}, LocalDevices: []published{{DeviceID: "B", DeviceIP: "192.0.2.3", Local: true, Reachable: true}}}
	if list.route(80).alternate != "" {
		t.Fatal("another device offered as fallback")
	}
	list.LocalDevices = append(list.LocalDevices, published{DeviceID: "A", DeviceIP: "192.0.2.4", Local: true, Reachable: true})
	if list.route(80).alternate != "192.0.2.4" {
		t.Fatal("missing USB alternative")
	}
}

func TestCancelledDeviceRequestSkipsFailover(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	req := httptest.NewRequest("GET", "http://127.0.0.2/health", nil)
	req = req.WithContext(context.WithValue(ctx, deviceRouteKey{}, deviceRoute{id: "fixture", alternate: "127.0.0.1"}))
	transport := newDeviceTransport(nil, 80)
	if _, err := transport.RoundTrip(req); err == nil {
		t.Fatal("cancelled request succeeded")
	}
}

func TestExplicitUSBSelectionSurvivesInterfaceLoss(t *testing.T) {
	const usb, lan = "172.29.41.121", "192.0.2.5"
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	cable := func() *device {
		return &device{DeviceID: "fixture", DeviceName: "Pocket", probedIP: usb, USB: &usbLink{Active: 1, DeviceIP: usb}, IPv4Addresses: []ipOnIface{{Address: usb}, {Address: lan}}}
	}
	s.observe(cable())
	server := httptest.NewServer(serviceMux(s, 80))
	defer server.Close()
	_, selection := call(t, server, "POST", "/select_device", `{"device_id":"fixture","local":true}`)
	if selection["status"] != "ok" {
		t.Fatal(selection)
	}
	s.observe(&device{DeviceID: "fixture", DeviceName: "Pocket", lanPeer: lan, IPv4Addresses: []ipOnIface{{Address: lan}}})
	s.observe(&device{DeviceID: "other", lanPeer: "192.0.2.9", IPv4Addresses: []ipOnIface{{Address: "192.0.2.9"}}})
	list := s.current().Data
	if list.SelectedDevice == nil || !list.SelectedDevice.Local || list.SelectedDevice.Reachable || list.SelectedDevice.DeviceName != "Pocket" || list.EffectiveDevice == nil || list.EffectiveDevice.DeviceIP != lan || list.EffectiveDevice.DeviceID != "fixture" {
		t.Fatalf("unplugged: %+v", list)
	}
	s.observe(cable())
	list = s.current().Data
	if list.SelectedDevice == nil || !list.SelectedDevice.Reachable || list.EffectiveDevice == nil || list.EffectiveDevice.DeviceIP != usb {
		t.Fatalf("reconnected: %+v", list)
	}
}

func TestLANDiscoveryUsesResponderAfterDHCPChange(t *testing.T) {
	const oldIP, usb = "127.0.0.2", "172.29.41.121"
	box := serveOn(t, "127.0.0.1", 0, func(w http.ResponseWriter, r *http.Request) {
		if r.Host != "agent-services.api.tiiny" || r.URL.Path != "/api/services" {
			t.Errorf("unexpected service request %s %s", r.Host, r.URL.Path)
		}
		w.WriteHeader(http.StatusOK)
	})
	peer := box.Listener.Addr().(*net.TCPAddr)
	lan := peer.IP.String()
	for _, advertised := range [][]ipOnIface{nil, {{Interface: "wlan0", Address: oldIP}}} {
		s := newState(config{DeviceTTL: defaultDeviceTTL})
		s.observe(&device{DeviceID: "box", lanPeer: lan, IPv4Addresses: advertised})
		server := httptest.NewServer(serviceMux(s, peer.Port))
		t.Cleanup(server.Close)
		_, selected := call(t, server, "POST", "/select_device", `{"device_id":"box","local":false}`)
		if selected["device_ip"] != lan {
			t.Fatalf("LAN selection with advertised addresses %v: %v", advertised, selected)
		}
		// The next USB discovery can carry the same outdated interface list.
		s.observe(&device{DeviceID: "box", probedIP: usb, USB: &usbLink{Active: 1, DeviceIP: usb}, IPv4Addresses: advertised})
		list := s.current().Data
		if len(list.Devices) != 1 || len(list.LocalDevices) != 1 || list.Devices[0].IPv4[0] != lan ||
			list.EffectiveDevice == nil || list.EffectiveDevice.DeviceIP != lan {
			t.Fatalf("lost observed LAN path after USB probe: %+v", list)
		}
		req, _ := http.NewRequest("GET", server.URL+guardedServicePath+"agent-services/api/services", nil)
		req.Header.Set(deviceIDHeader, "box")
		resp, err := server.Client().Do(req)
		if err != nil {
			t.Fatal(err)
		}
		resp.Body.Close()
		if resp.StatusCode != http.StatusOK {
			t.Fatalf("agent inventory through LAN returned %d", resp.StatusCode)
		}
		s.mu.Lock()
		s.found["box"].lanExpires = time.Now().Add(-time.Second)
		s.mu.Unlock()
		list = s.current().Data
		if len(list.Devices) != 0 || list.EffectiveDevice == nil || list.EffectiveDevice.DeviceIP != usb {
			t.Fatalf("continued routing to an expired LAN address: %+v", list)
		}
	}
}

func TestOpenDiscoverySocketFollowsSelectedDeviceAcrossLinks(t *testing.T) {
	const usb, lan = "172.29.41.121", "192.0.2.5"
	for _, tc := range []struct {
		name  string
		local bool
	}{{"USB", true}, {"LAN", false}} {
		t.Run(tc.name, func(t *testing.T) {
			s := newState(config{DeviceTTL: defaultDeviceTTL})
			both := func() *device {
				return &device{DeviceID: "fixture", probedIP: usb, lanPeer: lan, USB: &usbLink{Active: 1, DeviceIP: usb},
					IPv4Addresses: []ipOnIface{{Address: usb}, {Address: lan}}}
			}
			s.observe(both())
			s.observe(&device{DeviceID: "other", lanPeer: "192.0.2.6", IPv4Addresses: []ipOnIface{{Address: "192.0.2.6"}}})
			server := httptest.NewServer(serviceMux(s, 80))
			defer server.Close()
			_, selection := call(t, server, "POST", "/select_device", `{"device_id":"fixture","local":`+strconv.FormatBool(tc.local)+`}`)
			if selection["status"] != "ok" {
				t.Fatal(selection)
			}
			ws := dialWS(t, server, "/devices_list/ws")
			defer ws.Close()
			first := readWSJSON(t, ws)
			if first["data"].(map[string]any)["effective_device"].(map[string]any)["local"] != tc.local {
				t.Fatal(first)
			}
			if tc.local {
				s.observe(&device{DeviceID: "fixture", lanPeer: lan, IPv4Addresses: []ipOnIface{{Address: lan}}})
			} else {
				s.mu.Lock()
				s.found["fixture"].lanExpires = time.Now().Add(-time.Second)
				s.mu.Unlock()
				s.publishChange()
			}
			readSelection := func(local bool) {
				t.Helper()
				for {
					event := readWSJSON(t, ws)
					if event["event"] == "device_unreachable" {
						t.Fatal("desktop lost its selected route before receiving the available route", event)
					}
					if event["event"] == "device_selected" {
						data := event["data"].(map[string]any)
						list := s.current().Data
						if data["device_id"] != "fixture" || data["reachable"] != true || data["local"] != local ||
							data["device_ip"] != list.EffectiveDevice.DeviceIP || list.SelectedDevice.Local != tc.local {
							t.Fatalf("stream selection %+v, current device list %+v", data, list)
						}
						break
					}
				}
			}
			readSelection(!tc.local)
			gone := readWSJSON(t, ws)
			if gone["event"] != "device_unreachable" || gone["data"].(map[string]any)["local"] != tc.local {
				t.Fatal(gone)
			}
			s.observe(both())
			readSelection(tc.local)
		})
	}
}

func TestRouteHealthDeadlines(t *testing.T) {
	tr := newDeviceTransport(nil, 80)
	pool := tr.poolFor("A")
	now := time.Unix(10, 0)
	tr.now = func() time.Time { return now }
	route := deviceRoute{id: "A", alternate: "b", usb: "b"}
	for _, seconds := range []int{5, 10, 20, 40, 60, 60} {
		tr.observeRoute(pool, "a", "b", nil, true)
		if !tr.preferAlternate(pool, route, "a") {
			t.Fatal("failed primary preferred")
		}
		now = now.Add(time.Duration(seconds) * time.Second)
		if tr.preferAlternate(pool, route, "a") {
			t.Fatal("backoff outlived deadline", seconds)
		}
	}
	tr.observeRoute(pool, "a", "b", &http.Response{StatusCode: 502}, false)
	tr.observeRoute(pool, "b", "b", &http.Response{StatusCode: 101}, false)
	if !tr.preferAlternate(pool, route, "a") {
		t.Fatal("missing USB preference")
	}
	now = now.Add(5 * time.Second)
	if tr.preferAlternate(pool, route, "a") {
		t.Fatal("USB preference outlived deadline")
	}
	tr.observeRoute(pool, "a", "b", nil, true)
	if tr.failures["a"].delay != 5*time.Second {
		t.Fatal("HTTP success did not reset dial backoff")
	}
	next := tr.poolFor("B")
	tr.observeRoute(pool, "a", "b", nil, true)
	if tr.preferAlternate(next, route, "a") {
		t.Fatal("different device inherited failure")
	}
}
