package main

import (
	"cmp"
	"encoding/json"
	"net"
	"net/netip"
	"slices"
	"strings"
)

type advertisedEndpoints []ipOnIface

// Older discovery payloads use an object for preferred_endpoints.
func (e *advertisedEndpoints) UnmarshalJSON(data []byte) error {
	*e = nil
	var rows []json.RawMessage
	if json.Unmarshal(data, &rows) != nil {
		return nil
	}
	for _, raw := range rows {
		var item ipOnIface
		if json.Unmarshal(raw, &item) == nil && item.Address != "" {
			*e = append(*e, item)
		}
	}
	return nil
}

type deviceEndpoint struct {
	Interface string `json:"interface"`
	Kind      string `json:"kind"`
	Family    string `json:"family"`
	Address   string `json:"address"`
	Reachable bool   `json:"reachable"`
}

var endpointOrder = map[string]int{"wifi": 0, "ethernet": 1, "usb": 2, "other": 3, "vpn": 4}
var carrierNAT = netip.MustParsePrefix("100.64.0.0/10")

func hasInterfacePrefix(name string, prefixes ...string) bool {
	return slices.ContainsFunc(prefixes, func(p string) bool { return strings.HasPrefix(name, p) })
}

func endpointKind(name string, addr netip.Addr) string {
	switch {
	case carrierNAT.Contains(addr), hasInterfacePrefix(name, "utun", "tun", "tap", "ppp", "wg", "ipsec"), strings.Contains(name, "vpn"), strings.Contains(name, "tailscale"):
		return "vpn"
	case hasInterfacePrefix(name, "usb", "rndis", "ecm", "ncm"):
		return "usb"
	case hasInterfacePrefix(name, "wlan", "wifi", "wi-fi", "wlp", "wlx"):
		return "wifi"
	case hasInterfacePrefix(name, "eth", "en", "lan"):
		return "ethernet"
	default:
		return "other"
	}
}

type endpointHostLink struct {
	network netip.Prefix
	usb     bool
}

func endpointHostLinks(links []discoveryLink) []endpointHostLink {
	var out []endpointHostLink
	for _, link := range links {
		if link.Flags&net.FlagUp == 0 || link.Flags&net.FlagLoopback != 0 || endpointKind(strings.ToLower(link.Name), netip.Addr{}) == "vpn" {
			continue
		}
		usb := len(link.v4) > 0 && isTiinyLink(link.Name)
		for _, addr := range link.v4 {
			prefix, err := netip.ParsePrefix(addr.String())
			if err == nil && prefix.Addr().Is4() {
				out = append(out, endpointHostLink{prefix, usb})
			}
		}
	}
	return out
}

func (e deviceEndpoint) specificity() int {
	switch {
	case e.Interface == "":
		return 0
	case e.Interface == "responder":
		return 1
	case e.Kind == "wifi" || e.Kind == "ethernet":
		return 5
	case e.Kind == "usb" || hasInterfacePrefix(e.Interface, "bridge", "br", "bond"):
		return 4
	default:
		return 3
	}
}

func (d *device) directEndpoints(links []endpointHostLink) []deviceEndpoint {
	byAddress := make(map[netip.Addr]deviceEndpoint)
	add := func(row ipOnIface) {
		addr, err := netip.ParseAddr(strings.TrimSpace(row.Address))
		if err != nil || addr.Zone() != "" {
			return
		}
		addr = addr.Unmap()
		name := strings.TrimSpace(row.Interface)
		lower := strings.ToLower(name)
		if !addr.IsGlobalUnicast() || lower == "docker0" || strings.HasPrefix(lower, "br-") {
			return
		}
		family := "ipv6"
		kind := endpointKind(lower, addr)
		if addr.String() == d.usbDeviceIP() && (name == "" || name == "responder") {
			kind = "usb"
		}
		reachable := kind != "vpn" && (addr.String() == d.probedIP || addr.String() == d.lanPeer)
		if addr.Is4() {
			ip := addr.As4()
			if ip[0] == 172 && ip[1] >= 17 && ip[1] <= 31 && ip[2] == 0 && ip[3] == 1 {
				return // The service excludes common container bridge gateways.
			}
			family = "ipv4"
			reachable = kind != "vpn" && slices.ContainsFunc(links, func(link endpointHostLink) bool {
				return (kind != "usb" || link.usb) && link.network.Contains(addr) && link.network.Addr() != addr
			})
		}
		if name == "vpn" && addr.String() == d.probedIP && addr.String() == d.lanPeer {
			reachable = true
		}
		ep := deviceEndpoint{name, kind, family, addr.String(), reachable}
		if previous, exists := byAddress[addr]; exists && previous.specificity() >= ep.specificity() {
			return
		}
		byAddress[addr] = ep
	}
	if d.USB != nil && d.USB.Active != 0 {
		add(ipOnIface{Interface: d.USB.Interface, Address: d.USB.DeviceIP})
	}
	for _, rows := range [][]ipOnIface{d.IPv4Addresses, d.IPv6Addresses, d.Preferred} {
		for _, row := range rows {
			add(row)
		}
	}
	for _, addr := range []string{d.probedIP, d.lanPeer} {
		if addr != "" {
			add(ipOnIface{Interface: "responder", Address: addr})
		}
	}
	endpoints := make([]deviceEndpoint, 0, len(byAddress))
	for _, ep := range byAddress {
		endpoints = append(endpoints, ep)
	}
	sortEndpoints(endpoints)
	return endpoints
}

func sortEndpoints(endpoints []deviceEndpoint) {
	slices.SortFunc(endpoints, func(a, b deviceEndpoint) int {
		if a.Reachable != b.Reachable {
			if a.Reachable {
				return -1
			}
			return 1
		}
		return cmp.Or(cmp.Compare(endpointOrder[a.Kind], endpointOrder[b.Kind]), strings.Compare(a.Family, b.Family), strings.Compare(a.Address, b.Address))
	})
}
