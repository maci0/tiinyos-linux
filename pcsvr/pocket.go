package main

import (
	"context"
	"net/http"
	"net/netip"
)

// Only publish the explicitly selected tunnel endpoint, never advertised LAN routes.
func (s *state) probePocket(ctx context.Context, peer string) {
	ip, err := netip.ParseAddr(peer)
	if err != nil || !ip.Is4() || !ip.IsGlobalUnicast() {
		return
	}
	client := &http.Client{Timeout: httpDiscoverTimeout, Transport: &http.Transport{DisableKeepAlives: true}, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	dev, ok := s.fetchDevice(ctx, client, peer)
	if !ok {
		return
	}
	s.observePocket(dev, peer)
}
func (s *state) observePocket(dev *device, peer string) {
	dev.USB = nil
	dev.Preferred = nil
	dev.IPv6Addresses = nil
	dev.IPv4Addresses = []ipOnIface{{Interface: "vpn", Address: peer}}
	dev.probedIP = peer
	dev.lanPeer = peer
	s.observeOn(dev, nil)
}
