package main

import (
	"context"
	"net"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

func TestTunnelOnly(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Write([]byte(`{"device_id":"pocket","ipv4_addresses":[{"address":"192.168.1.4"}]}`))
	}))
	defer server.Close()
	s := newState(config{DeviceTTL: 8 * time.Second, DiscoverHTTP: server.Listener.Addr().(*net.TCPAddr).Port, DevicePath: "/device.json"})
	// Loopback is not an allowed overlay address.
	s.probePocket(context.Background(), "127.0.0.1")
	if s.targetIP() != "" {
		t.Fatal("accepted loopback")
	}
	dev := &device{DeviceID: "pocket", USB: &usbLink{Active: 1, DeviceIP: "172.29.41.121"}}
	s.observePocket(dev, "10.12.0.2")
	if s.targetIP() != "10.12.0.2" || len(dev.endpoints) != 1 || !dev.endpoints[0].Reachable {
		t.Fatalf("unexpected route: %+v", dev)
	}
}
