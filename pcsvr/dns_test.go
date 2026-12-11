package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"
)

func TestAnswerDNSWildcard(t *testing.T) {
	req := dnsQuery("api.tiiny.local", 1)
	reply := answerDNS(req, "tiiny.local", dnsTTL, func(string) string { return "172.17.7.177" })
	if reply == nil {
		t.Fatal("no reply")
	}
	if binary.BigEndian.Uint16(reply[2:4])&0x8000 == 0 {
		t.Fatal("response flag not set")
	}
	if binary.BigEndian.Uint16(reply[6:8]) != 1 {
		t.Fatalf("ancount %d", binary.BigEndian.Uint16(reply[6:8]))
	}
	ip := net.IP(reply[len(reply)-4:])
	if ip.String() != "172.17.7.177" {
		t.Fatalf("ip %s", ip)
	}
}

func TestAnswerDNSOutsideZone(t *testing.T) {
	reply := answerDNS(dnsQuery("example.com", 1), "tiiny.local", dnsTTL, func(string) string { return "172.17.7.177" })
	if reply == nil {
		t.Fatal("no reply")
	}
	if binary.BigEndian.Uint16(reply[2:4])&0x000F != 3 {
		t.Fatalf("rcode %d", binary.BigEndian.Uint16(reply[2:4])&0x000F)
	}
	if binary.BigEndian.Uint16(reply[6:8]) != 0 {
		t.Fatal("expected no answers")
	}
}

func TestAnswerDNSBareTiinyName(t *testing.T) {
	reply := answerDNS(dnsQuery("api.tiiny", 1), "tiiny.local", dnsTTL, func(string) string { return "172.29.41.121" })
	if reply == nil {
		t.Fatal("no reply")
	}
	if binary.BigEndian.Uint16(reply[6:8]) != 1 {
		t.Fatal("api.tiiny was not answered")
	}
	ip := net.IP(reply[len(reply)-4:])
	if ip.String() != "172.29.41.121" {
		t.Fatalf("ip %s", ip)
	}
}

func TestAnswerDNSNoDevice(t *testing.T) {
	reply := answerDNS(dnsQuery("api.tiiny", 1), "tiiny.local", dnsTTL, func(string) string { return "" })
	if reply == nil {
		t.Fatal("no reply")
	}
	if binary.BigEndian.Uint16(reply[6:8]) != 0 {
		t.Fatal("answered without a device address")
	}
}

func TestDNSRecordLifecycleOverUDP(t *testing.T) {
	path := filepath.Join(t.TempDir(), "pcsvr.yaml")
	if err := os.WriteFile(path, []byte("DNS:\n  ListenPort: 0\n  TTLSeconds: 7\n"), 0600); err != nil {
		t.Fatal(err)
	}
	cfg := loadConfig(path)
	s := newState(cfg)
	ctx, cancel := context.WithCancel(t.Context())
	done := make(chan struct{})
	go func() { defer close(done); serveDNS(ctx, cfg, s) }()
	defer func() { cancel(); <-done }()
	var addr string
	deadline := time.Now().Add(3 * time.Second)
	for addr == "" {
		s.mu.Lock()
		addr = s.dnsListenAddr
		s.mu.Unlock()
		if time.Now().After(deadline) {
			t.Fatal("DNS listener did not bind")
		}
		time.Sleep(time.Millisecond)
	}
	udp, err := net.Dial("udp4", addr)
	if err != nil {
		t.Fatal(err)
	}
	defer udp.Close()
	query := func(host string) string {
		t.Helper()
		udp.SetDeadline(time.Now().Add(time.Second))
		if _, err := udp.Write(dnsQuery(host, 1)); err != nil {
			t.Fatal(err)
		}
		buf := make([]byte, 512)
		n, err := udp.Read(buf)
		if err != nil || n < 12 {
			t.Fatalf("DNS reply: %d bytes, %v", n, err)
		}
		if binary.BigEndian.Uint16(buf[6:8]) == 0 {
			return ""
		}
		if n < 10 || binary.BigEndian.Uint32(buf[n-10:n-6]) != 7 {
			t.Fatalf("unexpected DNS record TTL in %x", buf[:n])
		}
		return net.IP(buf[n-4 : n]).String()
	}
	mux := http.NewServeMux()
	register(mux, s)
	server := httptest.NewServer(mux)
	defer server.Close()
	set := func(host, ip string) map[string]any {
		_, reply := call(t, server, http.MethodPost, "/dns/update_record", fmt.Sprintf(`{"fqdn":%q,"ipv4":%q}`, host, ip))
		return reply
	}
	const host = "api.tiiny.local"
	if set(host, "192.0.2.17")["status"] != "ok" || query(host) != "192.0.2.17" {
		t.Fatal("explicit record unavailable before discovery")
	}
	s.observe(&device{DeviceID: "fixture", IPv4Addresses: []ipOnIface{{Address: "192.0.2.55"}}})
	if ip := query("API.TIINY"); ip != "192.0.2.55" {
		t.Fatal("mixed-case device alias:", ip)
	}
	if set("API.Tiiny.Local.", "192.0.2.18")["status"] != "ok" || query("Api.Tiiny.Local") != "192.0.2.18" {
		t.Fatal("record update lost to wildcard")
	}
	_, resolved := call(t, server, http.MethodPost, "/dns/resolve", `{"name":"API.TIINY.LOCAL."}`)
	rows := resolved["records"].([]any)
	if len(rows) != 1 || rows[0].(map[string]any)["ipv4"] != query(host) || rows[0].(map[string]any)["ttl"] != float64(7) {
		t.Fatal("conflicting API records:", rows)
	}
	if set(host, "not-an-ip")["status"] != "error" || query(host) != "192.0.2.18" {
		t.Fatal("invalid address replaced working record")
	}
	_, removed := call(t, server, http.MethodPost, "/dns/update_record", `{"action":"delete","fqdn":"api.tiiny.local"}`)
	if removed["status"] != "ok" || query(host) != "192.0.2.55" {
		t.Fatal("deleting override did not restore discovered address")
	}
}

func TestParseDeviceAndPublishUSB(t *testing.T) {
	raw := []byte(`{
		"device_id":"abc","device_name":"pocket",
		"ipv4_addresses":[{"interface":"wlan0","address":"192.168.1.9"}],
		"usb":{"interface":"usb0","active":1,"device_ip":"127.0.0.1","host_ip":"127.0.0.1"}
	}`)
	dev, ok := parseDevice(raw)
	if !ok {
		t.Fatal("parse")
	}
	if dev.DeviceID != "abc" {
		t.Fatalf("id %s", dev.DeviceID)
	}
	pub := publish(dev)
	if !pub.Local || !pub.USB || pub.DeviceIP != "127.0.0.1" {
		t.Fatalf("published %+v", pub)
	}
}

func TestPublishSkipsUSBWhenHostAddressMissing(t *testing.T) {
	raw := []byte(`{
		"device_id":"abc","device_name":"pocket",
		"ipv4_addresses":[{"interface":"usb0","address":"172.29.41.121"},{"interface":"wlan0","address":"192.168.1.9"}],
		"usb":{"interface":"usb0","active":1,"network":"172.29.41.120/30","device_ip":"172.29.41.121","host_ip":"203.0.113.22"}
	}`)
	dev, ok := parseDevice(raw)
	if !ok {
		t.Fatal("parse")
	}
	pub := publish(dev)
	if pub.Local || pub.USB || pub.DeviceIP != "192.168.1.9" || len(pub.IPv4) != 1 || pub.IPv4[0] != pub.DeviceIP {
		t.Fatalf("published %+v", pub)
	}
	dev.IPv4Addresses = dev.IPv4Addresses[:1]
	if pub := publish(dev); pub.Reachable {
		t.Fatalf("published disconnected USB as LAN: %+v", pub)
	}
}

func TestDevicesListPublishesBothObservedPaths(t *testing.T) {
	const usb, wifi = "172.29.41.121", "192.0.2.19"
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	s.observe(&device{
		DeviceID: "both", probedIP: usb, lanPeer: wifi,
		USB:           &usbLink{Active: 1, DeviceIP: usb},
		IPv4Addresses: []ipOnIface{{Address: usb}, {Address: wifi}, {Address: usb}, {Address: "invalid"}},
	})
	mux := http.NewServeMux()
	register(mux, s)
	server := httptest.NewServer(mux)
	defer server.Close()
	for _, tc := range []struct{ selectBody, want string }{
		{"", usb},
		{`{"device_id":"both","local":false}`, wifi},
	} {
		if tc.selectBody != "" {
			_, selected := call(t, server, http.MethodPost, "/select_device", tc.selectBody)
			if selected["status"] != "ok" {
				t.Fatal(selected)
			}
		}
		_, list := call(t, server, http.MethodGet, "/devices_list", "")
		effective := list["effective_device"].(map[string]any)
		if list["device_count"] != float64(2) || effective["device_ip"] != tc.want || effective["ipv4"] != nil {
			t.Fatal(list)
		}
		for key, expected := range map[string]string{"local_devices": usb, "devices": wifi} {
			view := list[key].([]any)[0].(map[string]any)
			ips := view["ipv4"].([]any)
			_, hasUp := view["interface_up"].(bool)
			_, hasAddress := view["address_present"].(bool)
			if len(ips) != 2 || ips[0] != expected || view["device_ip"] != expected ||
				view["metadata_url"] != metadataURL(expected) || !hasUp || !hasAddress {
				t.Fatal(view)
			}
		}
	}
	s.mu.Lock()
	s.found["both"].lanExpires = time.Now().Add(-time.Second)
	s.mu.Unlock()
	list := s.current().Data
	if len(list.Devices) != 0 || list.SelectedDevice == nil || list.SelectedDevice.DeviceIP != wifi ||
		list.EffectiveDevice == nil || list.EffectiveDevice.DeviceIP != usb {
		t.Fatalf("expired Wi-Fi observation %+v", list)
	}
}

func TestNetworkSelectionWithOnlyUSBDiscovery(t *testing.T) {
	const usb, wifi = "172.29.41.121", "192.0.2.19"
	for _, advertisedLAN := range []string{"", wifi} {
		s := newState(config{DeviceTTL: defaultDeviceTTL})
		dev := &device{DeviceID: "box", probedIP: usb, USB: &usbLink{Active: 1, DeviceIP: usb}}
		expected := usb
		if advertisedLAN != "" {
			expected = advertisedLAN
			dev.IPv4Addresses = []ipOnIface{{Address: advertisedLAN}}
		}
		s.observe(dev)
		server := httptest.NewServer(serviceMux(s, 80))
		defer server.Close()
		for _, body := range []string{`{"device_id":" box "}`, `{"device_id":"box","local":false}`} {
			_, reply := call(t, server, "POST", "/select_device", body)
			if reply["status"] != "ok" || reply["device_ip"] != expected || reply["local"] != false {
				t.Fatalf("selection %v", reply)
			}
			list := s.current().Data
			if list.DeviceCount != 1 || len(list.Devices) != 0 || list.SelectedDevice == nil ||
				list.SelectedDevice.DeviceIP != expected || list.SelectedDevice.Local || !list.SelectedDevice.Reachable ||
				list.EffectiveDevice == nil || list.EffectiveDevice.DeviceIP != usb || !list.EffectiveDevice.Local {
				t.Fatalf("USB-only discovery %+v", list)
			}
		}
		_, reply := call(t, server, "POST", "/select_device", `{"device_id":"  ","local":true}`)
		list := s.current().Data
		if len(reply) != 5 || reply["local"] != false || reply["msg"] != "cleared selected device" ||
			list.DeviceCount != 1 || list.SelectedDevice != nil || list.EffectiveDevice != nil {
			t.Fatalf("clear returned %v with %+v", reply, list)
		}
	}
}

func TestExpiredExplicitSelectionNeverRoutesToOtherBox(t *testing.T) {
	s := newState(config{DeviceTTL: defaultDeviceTTL})
	mux := http.NewServeMux()
	register(mux, s)
	server := httptest.NewServer(mux)
	defer server.Close()
	for _, id := range []string{"first", "second"} {
		s.observe(&device{DeviceID: id, IPv4Addresses: []ipOnIface{{Address: "192.0.2.19"}}})
	}
	_, selected := call(t, server, http.MethodPost, "/select_device", `{"device_id":"second"}`)
	if selected["status"] != "ok" {
		t.Fatal(selected)
	}
	s.mu.Lock()
	s.found["second"].seen = time.Now().Add(-2 * defaultDeviceTTL)
	s.mu.Unlock()
	if ip := s.targetIP(); ip != "" {
		t.Fatalf("expired selection routed to %s", ip)
	}
}

func TestParseDeviceUsesSerialAsID(t *testing.T) {
	raw := []byte(`{"device_id":"3823133a","device_name":"pocket","serial_number":"TNYM000000000000000","ipv4_addresses":[{"interface":"wlan0","address":"192.168.1.9"}]}`)
	dev, ok := parseDevice(raw)
	if !ok {
		t.Fatal("parse")
	}
	if dev.DeviceID != "TNYM000000000000000" {
		t.Fatalf("id %s", dev.DeviceID)
	}
}

func TestParseDeviceLANOnly(t *testing.T) {
	raw := []byte(`{"device_id":"abc","device_name":"pocket","ipv4_addresses":[{"interface":"wlan0","address":"192.168.1.9"}]}`)
	dev, ok := parseDevice(raw)
	if !ok {
		t.Fatal("parse")
	}
	pub := publish(dev)
	if pub.Local || pub.DeviceIP != "192.168.1.9" {
		t.Fatalf("published %+v", pub)
	}
}

func TestPointToPointPeer(t *testing.T) {
	_, n, err := net.ParseCIDR("172.17.7.178/30")
	if err != nil {
		t.Fatal(err)
	}
	n.IP = net.ParseIP("172.17.7.178")
	peer := pointToPointPeer(n)
	if peer == nil || peer.String() != "172.17.7.177" {
		t.Fatalf("peer %v", peer)
	}
	_, wide, _ := net.ParseCIDR("192.168.1.20/24")
	wide.IP = net.ParseIP("192.168.1.20")
	if pointToPointPeer(wide) != nil {
		t.Fatal("a /24 must not be treated as the gadget link")
	}
}

func TestCatalogRoutes(t *testing.T) {
	s := newState(config{DeviceTTL: defaultDeviceTTL, Domain: defaultDomain, DNS: true})
	mux := http.NewServeMux()
	register(mux, s)
	// The binary serves the mux through proxyOrLocal. Catalog paths
	// stay local. A device that refuses the connection must not turn
	// those paths into a gateway error.
	srv := httptest.NewServer(proxyOrLocal(mux, mux, func() deviceRoute { return deviceRoute{address: "127.0.0.1:1"} }, http.DefaultTransport))
	defer srv.Close()

	// Sign-in belongs to the box; the catalog has no stand-in for it.
	code, _ := call(t, srv, http.MethodPost, "/api/v1/connect", `{"device_id":"TNYM000000000000000"}`)
	if code != http.StatusNotFound {
		t.Fatalf("connect is not a catalog route: %d", code)
	}
	code, docsBody := call(t, srv, http.MethodGet, "/docs", "")
	paths, _ := docsBody["paths"].(map[string]any)
	if code != 200 || docsBody["swagger"] != "2.0" || len(paths) == 0 {
		t.Fatalf("docs through proxy %d %+v", code, docsBody)
	}
	code, week := call(t, srv, http.MethodGet, "/api/v1/statistics/week_usage?start_date=2026-11-03", "")
	if code != 200 || week == nil {
		t.Fatalf("week usage %d %+v", code, week)
	}
	code, appsWeek := call(t, srv, http.MethodGet, "/api/v1/statistics/app_week_usage?start_date=2026-11-03", "")
	if code != 200 || len(appsWeek) != 0 {
		t.Fatalf("app week %d %+v", code, appsWeek)
	}
	chatReq, err := http.NewRequest(http.MethodGet, srv.URL+"/v1/chat/conversations", nil)
	if err != nil {
		t.Fatal(err)
	}
	chatResp, err := srv.Client().Do(chatReq)
	if err != nil {
		t.Fatal(err)
	}
	chatRaw, _ := io.ReadAll(chatResp.Body)
	chatResp.Body.Close()
	var chats []any
	if chatResp.StatusCode != 200 || json.Unmarshal(chatRaw, &chats) != nil {
		t.Fatalf("chat conversations %d %s", chatResp.StatusCode, chatRaw)
	}
	code, body := call(t, srv, http.MethodGet, "/api/v1/apps", "")
	apps, _ := body["app"].([]any)
	if code != 200 || apps == nil || body["categories"] == nil || body["carousel"] == nil {
		t.Fatalf("apps %d %+v", code, body)
	}
	code, body = call(t, srv, http.MethodGet, "/api/v1/apps/icons", "")
	if code != 200 || body == nil {
		t.Fatalf("icons %d %+v", code, body)
	}
	code, body = call(t, srv, http.MethodGet, "/api/v1/models/online_models", "")
	models, _ := body["models"].([]any)
	dataModels, _ := body["data"].([]any)
	if code != 200 || models == nil || dataModels == nil {
		t.Fatalf("models %d %+v", code, body)
	}
	// The agent store list is the box's; no local stand-in.
	code, _ = call(t, srv, http.MethodGet, "/api/services/apps/metadata", "")
	if code != http.StatusNotFound {
		t.Fatalf("metadata is not a catalog route: %d", code)
	}
	code, body = call(t, srv, http.MethodGet, "/api/services/resource-usage", "")
	if code != 200 || body["cpu_percent"] != float64(0) || body["memory_percent"] != float64(0) || body["npu_percent"] != float64(0) {
		t.Fatalf("usage %d %+v", code, body)
	}
	req, err := http.NewRequest(http.MethodGet, srv.URL+"/v1/chat/conversations", nil)
	if err != nil {
		t.Fatal(err)
	}
	resp, err := srv.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	raw, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	var conv []any
	if resp.StatusCode != 200 || json.Unmarshal(raw, &conv) != nil || len(conv) != 0 {
		t.Fatalf("conversations %d %s", resp.StatusCode, raw)
	}
}

func TestOptionsPreflight(t *testing.T) {
	s := newState(config{DeviceTTL: defaultDeviceTTL, Domain: defaultDomain, DNS: true})
	mux := serviceMux(s, 80)
	srv := httptest.NewServer(proxyOrLocal(mux, mux, func() deviceRoute { return deviceRoute{address: "127.0.0.1:1"} }, http.DefaultTransport))
	defer srv.Close()
	req, err := http.NewRequest(http.MethodOptions, srv.URL+"/dns/update", nil)
	if err != nil {
		t.Fatal(err)
	}
	resp, err := srv.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode == http.StatusOK || resp.StatusCode == http.StatusNoContent {
		t.Fatalf("unregistered options status %d", resp.StatusCode)
	}
	preflight := []string{
		"/account/get_temporary_auth_key",
		"/account/temporary_auth_keys",
		"/account/update_auth_key",
		"/account/auth_keys",
		"/account/update_usb_auto_eject",
		"/account/update_wireguard",
		"/debug/requests",
		"/debug/requests/capture",
		"/debug/unlock",
		"/debug/pprof",
		"/debug/guard/status",
		"/debug/guard/standdown",
		"/devices_list",
		"/devices_list/ws",
		"/select_device",
		"/status",
		"/status/stream",
		"/version",
		"/log",
		"/dns/update_record",
		"/dns/records",
		"/dns/resolve",
	}
	for _, path := range preflight {
		req, err = http.NewRequest(http.MethodOptions, srv.URL+path, nil)
		if err != nil {
			t.Fatal(err)
		}
		req.Header.Set("Origin", srv.URL)
		resp, err = srv.Client().Do(req)
		if err != nil {
			t.Fatal(err)
		}
		raw, _ := io.ReadAll(resp.Body)
		resp.Body.Close()
		code := http.StatusOK
		want := map[string]string{
			"Access-Control-Allow-Origin":      srv.URL,
			"Access-Control-Allow-Methods":     "GET, POST, PUT, DELETE, OPTIONS",
			"Access-Control-Allow-Headers":     "Content-Type, Authorization, X-Requested-With, X-Debug-Token, X-Device-Id, Last-Event-ID",
			"Access-Control-Allow-Credentials": "true",
			"Access-Control-Expose-Headers":    "Content-Length, Content-Range, X-PC-Service-Error, X-PC-Service-Response-Source",
			"Access-Control-Max-Age":           "86400",
		}
		if strings.HasPrefix(path, "/dns/") || path == "/debug/pprof" || path == "/account/update_wireguard" {
			code = http.StatusNoContent
			want["Access-Control-Allow-Headers"] = "Content-Type, Authorization, X-Requested-With"
			want["Access-Control-Expose-Headers"] = "Content-Length"
		}
		if resp.StatusCode != code || len(raw) != 0 {
			t.Fatalf("preflight %s %d %q", path, resp.StatusCode, raw)
		}
		for name, value := range want {
			if resp.Header.Get(name) != value {
				t.Fatalf("preflight %s %s %q", path, name, resp.Header.Get(name))
			}
		}
	}
}

func TestUSBAutoEjectNilMonitor(t *testing.T) {
	s := newState(config{DeviceTTL: defaultDeviceTTL, Domain: defaultDomain, DNS: true})
	mux := http.NewServeMux()
	register(mux, s)
	srv := httptest.NewServer(mux)
	defer srv.Close()
	for _, payload := range []string{`{"action":"on"}`, `{"action":"off"}`, `{"action":"sideways"}`, `{}`, `{"enabled":true}`} {
		_, body := call(t, srv, http.MethodPost, "/account/update_usb_auto_eject", payload)
		if body["status"] != "error" || body["error_code"] != float64(50010) || body["enabled"] != false || body["supported"] != false || body["msg"] != "usb auto eject monitor is unavailable" || body["action"] != nil || body["record_count"] != nil {
			t.Fatalf("usb %s %+v", payload, body)
		}
	}
	_, body := call(t, srv, http.MethodGet, "/pcsvr/log?category=usb&event=auto_eject_unavailable&limit=5", "")
	events, _ := body["events"].([]any)
	if len(events) == 0 {
		t.Fatalf("eject log %+v", body)
	}
	ev, _ := events[0].(map[string]any)
	if ev["message"] != "USB auto eject monitor is unavailable" || ev["level"] != "info" || ev["category"] != "usb" || ev["event"] != "auto_eject_unavailable" || ev["timestamp"] == "" {
		t.Fatalf("eject data %+v", ev)
	}
}

func TestSelectAndResolveThroughMux(t *testing.T) {
	host := localIPv4(t)
	s := newState(config{DeviceTTL: defaultDeviceTTL, Domain: defaultDomain, DNS: true, SSHTargetPort: deviceSSHPort})
	s.observe(&device{
		DeviceID: "box", DeviceName: "pocket",
		IPv4Addresses: []ipOnIface{{Interface: "wlan0", Address: "192.0.2.9"}},
		USB:           &usbLink{Interface: "usb0", Active: 1, DeviceIP: "172.29.41.121", HostIP: host},
	})
	mux := http.NewServeMux()
	register(mux, s)
	srv := httptest.NewServer(mux)
	defer srv.Close()

	code, body := call(t, srv, http.MethodPost, "/select_device", `{"device_id":"box","local":true}`)
	if code != 200 || body["status"] != "ok" || body["msg"] != "" || body["local"] != true || body["selected_device_id"] != "box" || body["device_ip"] != "172.29.41.121" || body["device_name"] != "pocket" || body["auto_selected"] != false {
		t.Fatalf("select %+v", body)
	}
	_, statusBody := call(t, srv, http.MethodGet, "/status", "")
	sshBody, _ := statusBody["ssh_proxy"].(map[string]any)
	if sshBody["command"] != "ssh -p 3588 tiiny@172.29.41.121" || sshBody["target_port"] != float64(3588) {
		t.Fatalf("ssh command %+v", sshBody)
	}
	_, body = call(t, srv, http.MethodPost, "/dns/resolve", `{"hosts":["api.tiiny.local"]}`)
	recs, _ := body["records"].([]any)
	if len(recs) != 1 || recs[0].(map[string]any)["ipv4"] != "172.29.41.121" {
		t.Fatalf("selected resolve %+v", body)
	}

	off := newState(config{DeviceTTL: defaultDeviceTTL, Domain: defaultDomain, DNS: false})
	mux = http.NewServeMux()
	register(mux, off)
	srv2 := httptest.NewServer(mux)
	defer srv2.Close()
	_, body = call(t, srv2, http.MethodPost, "/dns/resolve", `{"hosts":["api.tiiny.local"]}`)
	if body["error_code"] != float64(50030) || body["msg"] != "dns manager is unavailable" {
		t.Fatalf("dns off %+v", body)
	}
	_, body = call(t, srv2, http.MethodPost, "/dns/update", `{"action":"set","fqdn":"extra.tiiny.local","ipv4":"10.1.1.1"}`)
	if body["error_code"] != float64(50031) || body["msg"] != "dns server is disabled" {
		t.Fatalf("dns update off %+v", body)
	}

	idle := newState(config{DeviceTTL: defaultDeviceTTL, Domain: defaultDomain, DNS: true})
	mux = http.NewServeMux()
	register(mux, idle)
	srv3 := httptest.NewServer(mux)
	defer srv3.Close()
	_, body = call(t, srv3, http.MethodPost, "/dns/resolve", `{"hosts":["api.tiiny.local"]}`)
	recs, _ = body["records"].([]any)
	if len(recs) != 1 || recs[0].(map[string]any)["ipv4"] != "127.0.0.1" {
		t.Fatalf("unselected resolve %+v", body)
	}
}

func localIPv4(t *testing.T) string {
	t.Helper()
	conn, err := net.Dial("udp", "192.0.2.1:1")
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	return conn.LocalAddr().(*net.UDPAddr).IP.String()
}

func TestDeviceListWebsocketDiff(t *testing.T) {
	s := newState(config{DeviceTTL: defaultDeviceTTL, Domain: defaultDomain, DNS: true})
	mux := http.NewServeMux()
	register(mux, s)
	srv := httptest.NewServer(mux)
	defer srv.Close()
	ws := dialWS(t, srv, "/devices_list/ws")
	defer ws.Close()
	first := readWSJSON(t, ws)
	if first["event"] != "connection" {
		t.Fatalf("first %+v", first)
	}
	s.observe(&device{
		DeviceID: "box", DeviceName: "pocket", lanPeer: "192.0.2.9",
		IPv4Addresses: []ipOnIface{{Interface: "wlan0", Address: "192.0.2.9"}},
	})
	time.Sleep(50 * time.Millisecond)
	batch, err := readWSFrames(ws)
	if err != nil || len(batch) < 2 {
		t.Fatalf("batch %v %v", err, batch)
	}
	added := batch[0]
	addedData, _ := added["data"].(map[string]any)
	ipv4, _ := addedData["ipv4"].([]any)
	if added["event"] != "device_added" || addedData["device_id"] != "box" || addedData["connection_type"] != "network" || addedData["local"] != false || addedData["metadata_url"] != "http://192.0.2.9:39218/device.json" || len(ipv4) != 1 || ipv4[0] != "192.0.2.9" {
		t.Fatalf("added %+v", added)
	}
	selected := batch[1]
	selectedData, _ := selected["data"].(map[string]any)
	if selected["event"] != "device_selected" || selectedData["device_id"] != "box" || selectedData["local"] != false || selectedData["reachable"] != true {
		t.Fatalf("selected %+v", selected)
	}

	host := localIPv4(t)
	s.observe(&device{
		DeviceID: "box", DeviceName: "pocket",
		IPv4Addresses: []ipOnIface{{Interface: "wlan0", Address: "192.0.2.9"}},
		USB:           &usbLink{Interface: "usb0", Active: 1, DeviceIP: "172.29.41.121", HostIP: host},
	})
	time.Sleep(50 * time.Millisecond)
	batch, err = readWSFrames(ws)
	if err != nil || len(batch) < 3 {
		t.Fatalf("update batch %v %v", err, batch)
	}
	updated := batch[0]
	updatedData, _ := updated["data"].(map[string]any)
	updatedIPv4, _ := updatedData["ipv4"].([]any)
	if updated["event"] != "device_added" || updatedData["device_id"] != "box" || updatedData["connection_type"] != "usb" || updatedData["device_ip"] != "172.29.41.121" || updatedData["local"] != true || updatedData["metadata_url"] != "http://172.29.41.121:39218/device.json" || len(updatedIPv4) != 2 || updatedIPv4[0] != "172.29.41.121" || updatedIPv4[1] != "192.0.2.9" {
		t.Fatalf("updated %+v", updated)
	}
	networkUpdate := batch[1]["data"].(map[string]any)
	changedFields := networkUpdate["changed_fields"].([]any)
	if batch[1]["event"] != "device_updated" || len(changedFields) != 1 || changedFields[0] != "endpoints" ||
		!reflect.DeepEqual(networkUpdate["endpoints"], updatedData["endpoints"]) {
		t.Fatalf("network view missed the new USB endpoint: %+v", batch[1])
	}
	selected = batch[2]
	selectedData, _ = selected["data"].(map[string]any)
	if selected["event"] != "device_selected" || selectedData["local"] != true || selectedData["device_ip"] != "172.29.41.121" {
		t.Fatalf("reselected %+v", selected)
	}

	s.observe(&device{
		DeviceID: "box", DeviceName: "pocket-2",
		IPv4Addresses: []ipOnIface{{Interface: "wlan0", Address: "192.0.2.10"}},
		USB:           &usbLink{Interface: "usb0", Active: 1, DeviceIP: "172.29.41.121", HostIP: host},
	})
	time.Sleep(50 * time.Millisecond)
	batch, err = readWSFrames(ws)
	if err != nil || len(batch) < 1 {
		t.Fatalf("rename batch %v %v", err, batch)
	}
	renamed := batch[0]
	renamedData, _ := renamed["data"].(map[string]any)
	fields, _ := renamedData["changed_fields"].([]any)
	if renamed["event"] != "device_updated" || renamedData["device_name"] != "pocket-2" || renamedData["device_ip"] != "172.29.41.121" || !reflect.DeepEqual(fields, []any{"ipv4", "device_name", "endpoints"}) {
		t.Fatalf("renamed %+v", renamed)
	}

	s.mu.Lock()
	delete(s.found, "box")
	s.selected = ""
	s.mu.Unlock()
	s.publishChange()
	time.Sleep(50 * time.Millisecond)
	batch, err = readWSFrames(ws)
	if err != nil || len(batch) < 1 {
		t.Fatalf("gone batch %v %v", err, batch)
	}
	gone := batch[0]
	goneData, _ := gone["data"].(map[string]any)
	if gone["event"] != "device_unreachable" || goneData["device_id"] != "box" {
		t.Fatalf("unreachable %+v", gone)
	}
}

func readWSFrames(conn net.Conn) ([]map[string]any, error) {
	_ = conn.SetReadDeadline(time.Now().Add(2 * time.Second))
	buf := make([]byte, 8192)
	n, err := conn.Read(buf)
	if n == 0 {
		return nil, err
	}
	raw := buf[:n]
	var events []map[string]any
	for len(raw) >= 2 {
		size := int(raw[1] & 0x7f)
		header := 2
		if size == 126 {
			if len(raw) < 4 {
				break
			}
			size = int(raw[2])<<8 | int(raw[3])
			header = 4
		}
		if len(raw) < header+size {
			break
		}
		var event map[string]any
		if err = json.Unmarshal(raw[header:header+size], &event); err != nil {
			return events, err
		}
		events = append(events, event)
		raw = raw[header+size:]
	}
	return events, nil
}

func TestDeviceExpiry(t *testing.T) {
	s := newState(config{DeviceTTL: time.Millisecond})
	s.observe(&device{DeviceID: "abc", DeviceName: "pocket", IPv4Addresses: []ipOnIface{{Interface: "wlan0", Address: "192.168.1.9"}}})
	time.Sleep(5 * time.Millisecond)
	snap := s.current()
	if len(snap.Data.Devices) != 0 || len(snap.Data.LocalDevices) != 0 {
		t.Fatalf("stale device kept: %+v", snap.Data)
	}
}

func TestWebsocketAccept(t *testing.T) {
	// RFC 6455 section 1.3 example.
	got := websocketAccept("dGhlIHNhbXBsZSBub25jZQ==")
	want := "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
	if got != want {
		t.Fatalf("accept %s", got)
	}
}

func TestLoadConfig(t *testing.T) {
	path := t.TempDir() + "/pcsvr-api.yaml"
	body := []byte("DeviceDiscovery:\n  UDPPort: 39217\n  RequestToken: GADGET_DISCOVER_V1\nDNS:\n  Domain: tiiny.local\n  ListenHost: 127.0.0.2\n  ListenPort: 60053\nSSHProxy:\n  Host: 127.0.0.3\n  Port: 60222\n  TargetPort: 2022\nHost: 127.0.0.1\nPort: 60100\n")
	if err := writeFile(path, body); err != nil {
		t.Fatal(err)
	}
	cfg := loadConfig(path)
	if cfg.Port != 60100 || cfg.Token != "GADGET_DISCOVER_V1" || cfg.Domain != "tiiny.local" ||
		cfg.dnsAddress() != "127.0.0.2:60053" || cfg.sshAddress() != "127.0.0.3:60222" || cfg.SSHTargetPort != 2022 {
		t.Fatalf("%+v", cfg)
	}
}

func writeFile(path string, body []byte) error {
	return os.WriteFile(path, body, 0o644)
}

func dnsQuery(name string, qtype uint16) []byte {
	var b bytes.Buffer
	hdr := make([]byte, 12)
	binary.BigEndian.PutUint16(hdr[0:2], 0x1234)
	binary.BigEndian.PutUint16(hdr[4:6], 1)
	_, _ = b.Write(hdr)
	for _, label := range splitDot(name) {
		_ = b.WriteByte(byte(len(label)))
		_, _ = b.WriteString(label)
	}
	_ = b.WriteByte(0)
	tail := make([]byte, 4)
	binary.BigEndian.PutUint16(tail[0:2], qtype)
	binary.BigEndian.PutUint16(tail[2:4], 1)
	_, _ = b.Write(tail)
	return b.Bytes()
}

func splitDot(name string) []string {
	var out []string
	start := 0
	for i := 0; i <= len(name); i++ {
		if i == len(name) || name[i] == '.' {
			if i > start {
				out = append(out, name[start:i])
			}
			start = i + 1
		}
	}
	return out
}
