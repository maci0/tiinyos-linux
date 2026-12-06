package main

import (
	"strings"
	"testing"
)

func TestActiveVPN(t *testing.T) {
	for _, tc := range []struct{ nm, links, want string }{
		{"vpn:activated:fixture", "[]", "detected"},
		{"wireguard:activated:fixture", "[]", "detected"},
		{"tun:activated:fixture\nvpn:activating:another", "[]", "not_detected"},
		{"", `[{"ifindex":2,"flags":["UP"],"linkinfo":{"info_kind":"wireguard"}}]`, "detected"},
		{"", `[{"ifindex":2,"flags":["UP"],"linkinfo":{"info_kind":"tun"}}]`, "unknown"},
		{"", `[{"ifindex":2,"flags":[],"linkinfo":{"info_kind":"wireguard"}}]`, "unknown"},
	} {
		f := vpn(func(tool string, _ ...string) (string, bool) {
			if tool == "nmcli" {
				return tc.nm, tc.nm != ""
			}
			return tc.links, true
		})
		if f.State != tc.want || f.Source != "system-vpn" || (len(f.Identity) == 64) != (tc.want == "detected") {
			t.Errorf("%+v: %+v", tc, f)
		}
	}
}

func TestExplicitSystemProxy(t *testing.T) {
	for _, tc := range []struct{ desktop, mode, host, port, want string }{
		{"kde", "1", "http://person:password@proxy.example 8080", "", "detected"},
		{"kde", "1", "", "", "not_detected"}, {"kde", "2", "proxy.example", "", "not_detected"},
		{"kde", "invalid", "proxy.example", "", "unknown"},
		{"gnome", "'auto'", "'proxy.example'", "80", "not_detected"},
		{"gnome", "'manual'", "'proxy.example'", "8080", "detected"},
		{"gnome", "'manual'", "''", "8080", "not_detected"},
		{"gnome", "'manual'", "'proxy.example'", "0", "not_detected"},
		{"other", "", "", "", "unknown"},
	} {
		f := proxy(func(tool string, args ...string) (string, bool) {
			switch args[len(args)-1] {
			case "ProxyType", "mode":
				return tc.mode, true
			case "httpProxy", "host":
				return tc.host, true
			case "port":
				return tc.port, true
			default:
				return "", true
			}
		}, tc.desktop)
		if f.State != tc.want || f.Source != "manual-system-proxy" || strings.Contains(f.Identity, "proxy") || (len(f.Identity) == 64) != (tc.want == "detected") {
			t.Errorf("%s %s: %+v", tc.desktop, tc.mode, f)
		}
	}
}
