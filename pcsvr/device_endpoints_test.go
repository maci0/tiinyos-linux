package main

import (
	"net"
	"net/netip"
	"slices"
	"testing"
)

func TestOlderDiscoveryEndpointMetadata(t *testing.T) {
	for _, extra := range []string{
		`"preferred_endpoints":{}`,
		`"ipv6_addresses":["fe80::1"],"preferred_endpoints":[null,{"address":42}]`,
	} {
		dev, ok := parseDevice([]byte(`{"device_id":"legacy","ipv4_addresses":[{"interface":"eth0","address":"192.0.2.4"}],` + extra + `}`))
		if !ok || len(dev.directEndpoints(nil)) != 1 {
			t.Fatalf("older metadata lost device: %s", extra)
		}
	}
}

func TestDeviceDirectEndpoints(t *testing.T) {
	dev := device{
		USB: &usbLink{Active: 1, Interface: "usb0", DeviceIP: "172.29.41.121"},
		IPv4Addresses: []ipOnIface{
			{"responder", "192.168.0.165"}, {"wlan0", "192.168.0.165"}, {"eth0", "192.168.0.82"},
			{"wlan0", "192.168.0.77"}, {"wlan0", "203.0.113.40"}, {"wg0", "192.168.0.2"},
			{"eth0", "100.64.1.2"}, {"docker0", "172.17.9.8"}, {"br-docker", "192.168.0.5"},
			{"eth1", "172.29.0.1"}, {"usb0", "169.254.9.8"}, {"lo", "127.0.0.1"}, {"eth0", "239.1.2.3"},
		},
		IPv6Addresses: []ipOnIface{{"wlan0", "2001:db8::9"}, {"wlan0", "fe80::1"}, {"wlan0", "::1"}},
		Preferred:     []ipOnIface{{"usb0", "172.29.41.121"}, {"wlan0", "invalid"}},
	}
	links := []endpointHostLink{{netip.MustParsePrefix("192.168.0.77/24"), false}, {netip.MustParsePrefix("172.29.41.122/30"), true}, {netip.MustParsePrefix("100.64.1.1/24"), false}}
	want := []deviceEndpoint{
		{"wlan0", "wifi", "ipv4", "192.168.0.165", true}, {"eth0", "ethernet", "ipv4", "192.168.0.82", true},
		{"usb0", "usb", "ipv4", "172.29.41.121", true}, {"wlan0", "wifi", "ipv4", "192.168.0.77", false},
		{"wlan0", "wifi", "ipv4", "203.0.113.40", false}, {"wlan0", "wifi", "ipv6", "2001:db8::9", false},
		{"eth0", "vpn", "ipv4", "100.64.1.2", false}, {"wg0", "vpn", "ipv4", "192.168.0.2", false},
	}
	if got := dev.directEndpoints(links); !slices.Equal(got, want) {
		t.Fatalf("direct endpoints: %+v", got)
	}
	links[1].usb = false
	dev.lanPeer = "2001:db8::9"
	changed := dev.directEndpoints(links)
	if changed[1] != (deviceEndpoint{"wlan0", "wifi", "ipv6", dev.lanPeer, true}) ||
		slices.Contains(changed, want[2]) {
		t.Fatalf("after link change: %+v", changed)
	}
}

func TestDiscoveryLinkSnapshot(t *testing.T) {
	addresses, err := ipv4ByIndex()
	if err != nil {
		t.Fatal(err)
	}
	for _, link := range discoveryLinks() {
		if link.Flags&net.FlagLoopback == 0 {
			continue
		}
		for _, addr := range addresses[link.Index] {
			if addr.IP.IsLoopback() && addr.Contains(addr.IP) {
				return
			}
		}
	}
	t.Fatal("no local IPv4 loopback in discovery snapshot")
}
