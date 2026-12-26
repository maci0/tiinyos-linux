package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"io/fs"
	"log"
	"net"
	"net/http"
	"net/netip"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
	"unicode"
)

const (
	tailnetEvery       = 2 * time.Second
	tailnetIdleEvery   = 10 * time.Second
	tailnetStatusLimit = 2 << 20
	tailnetProbes      = 4
)

// Only package manager locations are searched, so PATH cannot supply the program.
var tailscalePaths = []string{
	"/usr/bin/tailscale", "/usr/sbin/tailscale", "/usr/local/bin/tailscale",
	"/run/current-system/sw/bin/tailscale", "/snap/bin/tailscale",
}

// tailnetPeer is a device that answered device.json at its Tailscale address,
// dev.probedIP. source is this computer's own Tailscale address.
type tailnetPeer struct {
	dev    *device
	source string
}

func (p *tailnetPeer) publish() published {
	// The remote network can use the same private range as this one, so none of
	// its other addresses count as reachable.
	endpoints := p.mergeEndpoints(p.dev.directEndpoints(nil))
	ip := p.dev.probedIP
	ipv4 := []string{ip}
	for _, addr := range p.dev.IPv4Addresses {
		if net.ParseIP(addr.Address).To4() != nil && !slices.Contains(ipv4, addr.Address) {
			ipv4 = append(ipv4, addr.Address)
		}
	}
	return published{
		DeviceID:     p.dev.DeviceID,
		DeviceName:   p.dev.DeviceName,
		DeviceIP:     ip,
		Reachable:    true,
		Interface:    endpoints[0].Interface,
		SerialNumber: p.dev.SerialNumber,
		IPv4:         ipv4,
		MetadataURL:  metadataURL(ip),
		LastSeenAt:   p.dev.seen.UTC().Format(time.RFC3339Nano),
		Endpoints:    endpoints,
	}
}

func (p *tailnetPeer) mergeEndpoints(endpoints []deviceEndpoint) []deviceEndpoint {
	merged := slices.Clone(endpoints)
	at := slices.IndexFunc(merged, func(e deviceEndpoint) bool { return e.Address == p.dev.probedIP })
	if at < 0 {
		at = len(merged)
		merged = append(merged, deviceEndpoint{Interface: "responder", Kind: "vpn", Family: "ipv4", Address: p.dev.probedIP})
	}
	merged[at].Reachable = true
	sortEndpoints(merged)
	return merged
}

// dialDevice connects to a Tailscale peer only from this computer's Tailscale
// address. If the tunnel is down, the request must not leave by another interface.
func (s *state) dialDevice(ctx context.Context, network, address string) (net.Conn, error) {
	dialer := net.Dialer{Timeout: deviceDialTimeout}
	host, _, err := net.SplitHostPort(address)
	if err != nil {
		return nil, err
	}
	s.mu.Lock()
	allowed := tailscaleIPv4([]string{host}) == ""
	for _, dev := range s.found {
		allowed = allowed || dev.lanPeer == host // Some local networks use this range.
	}
	for _, peer := range s.tailnet {
		if peer.dev.probedIP == host {
			allowed = true
			dialer.LocalAddr = &net.TCPAddr{IP: net.ParseIP(peer.source)}
		}
	}
	s.mu.Unlock()
	if !allowed {
		return nil, &net.OpError{Op: "dial", Net: network, Err: errors.New("no verified Tailscale route")}
	}
	return dialer.DialContext(ctx, network, address)
}

type tailscaleNode struct {
	ID              string
	UserID          int64
	TailscaleIPs    []string
	Tags            []string
	AltSharerUserID int64
	ShareeNode      bool
	Expired         bool
	Online          bool
}

type tailnetStatus struct {
	account string
	source  string
	peers   []tailnetNode
}

type tailnetNode struct {
	id, ip string
	online bool
}

func tailscaleIPv4(addresses []string) string {
	for _, address := range addresses {
		if addr, err := netip.ParseAddr(address); err == nil && carrierNAT.Contains(addr) {
			return address
		}
	}
	return ""
}

// parseTailscaleStatus returns the other computers of the signed-in user. Tagged,
// shared and expired nodes are left out, as are addresses claimed twice.
func parseTailscaleStatus(raw []byte) (tailnetStatus, error) {
	var status struct {
		BackendState   string
		Self           *tailscaleNode
		Peer           map[string]*tailscaleNode
		CurrentTailnet *struct{ Name string }
	}
	if json.Unmarshal(raw, &status) != nil || status.BackendState == "Running" &&
		(status.Self == nil || status.Self.ID == "" || status.Self.UserID == 0) {
		return tailnetStatus{}, errors.New("invalid Tailscale status")
	}
	if status.BackendState != "Running" {
		return tailnetStatus{}, nil
	}
	self := status.Self
	result := tailnetStatus{source: tailscaleIPv4(self.TailscaleIPs)}
	if result.source == "" {
		return tailnetStatus{}, nil
	}
	result.account = self.ID + "\x00" + strconv.FormatInt(self.UserID, 10)
	if status.CurrentTailnet != nil {
		result.account += "\x00" + status.CurrentTailnet.Name
	}
	claims := map[string]int{result.source: 1}
	for _, node := range status.Peer {
		if node != nil {
			for _, ip := range node.TailscaleIPs {
				claims[ip]++
			}
		}
	}
	for _, node := range status.Peer {
		if node == nil || node.ID == "" || node.ID == self.ID || node.UserID != self.UserID ||
			len(node.Tags) != 0 || node.AltSharerUserID != 0 || node.ShareeNode || node.Expired {
			continue
		}
		if ip := tailscaleIPv4(node.TailscaleIPs); ip != "" && claims[ip] == 1 {
			result.peers = append(result.peers, tailnetNode{node.ID, ip, node.Online})
		}
	}
	return result, nil
}

func findTailscale() string {
	for _, path := range tailscalePaths {
		resolved, err := filepath.EvalSymlinks(path)
		if err != nil {
			continue
		}
		info, err := os.Stat(resolved)
		if err != nil || !info.Mode().IsRegular() || info.Mode()&0o111 == 0 || info.Mode()&(0o022|fs.ModeSetuid) != 0 {
			continue
		}
		if owner, ok := info.Sys().(*syscall.Stat_t); ok && owner.Uid == 0 {
			return path // A snap command depends on the name it was started with.
		}
	}
	return ""
}

func readTailscaleStatus(ctx context.Context) ([]byte, error) {
	path := findTailscale()
	if path == "" {
		return nil, exec.ErrNotFound
	}
	ctx, cancel := context.WithTimeout(ctx, 1500*time.Millisecond)
	defer cancel()
	cmd := exec.CommandContext(ctx, path, "status", "--json")
	cmd.WaitDelay = time.Second
	out, err := cmd.StdoutPipe()
	if err != nil {
		return nil, err
	}
	if err := cmd.Start(); err != nil {
		return nil, err
	}
	raw, readErr := io.ReadAll(io.LimitReader(out, tailnetStatusLimit+1))
	if len(raw) > tailnetStatusLimit {
		readErr = errors.New("Tailscale status exceeds limit")
		cancel()
	}
	return raw, errors.Join(readErr, cmd.Wait())
}

type tailnetProbe struct {
	node     tailnetNode
	peer     *tailnetPeer
	deviceID string
	failures int
	next     time.Time
}

type tailnetDiscovery struct {
	state   *state
	status  func(context.Context) ([]byte, error)
	fetch   func(ctx context.Context, source, ip string) (*device, bool)
	account string
	source  string
	probes  map[string]*tailnetProbe
	problem string
}

func newTailnetDiscovery(s *state) *tailnetDiscovery {
	return &tailnetDiscovery{state: s, status: readTailscaleStatus, fetch: s.fetchTailnetDevice, probes: map[string]*tailnetProbe{}}
}

func (s *state) fetchTailnetDevice(ctx context.Context, source, ip string) (*device, bool) {
	dialer := net.Dialer{LocalAddr: &net.TCPAddr{IP: net.ParseIP(source)}}
	return s.fetchDevice(ctx, &http.Client{
		Timeout:       3 * time.Second,
		Transport:     &http.Transport{DisableKeepAlives: true, DialContext: dialer.DialContext},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}, ip)
}

func (t *tailnetDiscovery) run(ctx context.Context) {
	for {
		start := time.Now()
		t.refresh(ctx, start)
		select {
		case <-ctx.Done():
			return
		case <-time.After(time.Until(start.Add(t.interval()))):
		}
	}
}

// interval is longer while no Tiiny is reachable or advertised on Tailscale, since
// every status read starts a process.
func (t *tailnetDiscovery) interval() time.Duration {
	for _, probe := range t.probes {
		if probe.peer != nil {
			return tailnetEvery
		}
	}
	if len(t.state.advertisedTailnet()) != 0 {
		return tailnetEvery
	}
	return tailnetIdleEvery
}

func (t *tailnetDiscovery) note(problem string) {
	if problem != "" && problem != t.problem {
		log.Printf("tailscale: %s", problem)
	}
	t.problem = problem
}

func (t *tailnetDiscovery) refresh(ctx context.Context, now time.Time) {
	raw, err := t.status(ctx)
	var status tailnetStatus
	if err == nil {
		status, err = parseTailscaleStatus(raw)
	}
	problem := ""
	if err != nil && !errors.Is(err, exec.ErrNotFound) {
		problem = err.Error()
	}
	if status.account != t.account || status.source != t.source {
		t.account, t.source = status.account, status.source
		clear(t.probes)
	}

	known := t.state.advertisedTailnet()
	current := make(map[string]*tailnetProbe, len(status.peers))
	var due []*tailnetProbe
	for _, node := range status.peers {
		probe := t.probes[node.id]
		if probe == nil || probe.node.ip != node.ip {
			probe = &tailnetProbe{}
		}
		probe.node = node
		current[node.id] = probe
		// Tailscale can report a reachable peer as offline.
		if (node.online || probe.peer != nil || known[node.ip] != "") && !now.Before(probe.next) {
			due = append(due, probe)
		}
	}
	t.probes = current
	// Drop removed peers before the probes, which can take seconds.
	t.publish()

	round, cancel := context.WithTimeout(ctx, 6*time.Second)
	defer cancel()
	var wait sync.WaitGroup
	slots := make(chan struct{}, tailnetProbes)
	for _, probe := range due {
		slots <- struct{}{}
		wait.Go(func() {
			defer func() { <-slots }()
			dev, ok := t.fetch(round, status.source, probe.node.ip)
			probe.record(dev, ok, status.source, known[probe.node.ip], now)
		})
	}
	wait.Wait()
	if t.publish() {
		problem = "two peers report the same Tiiny; ignoring both"
	}
	t.note(problem)
}

func (p *tailnetProbe) record(dev *device, ok bool, source, known string, now time.Time) {
	valid := ok && validProxyTarget(dev.DeviceID) && len(dev.DeviceName) <= 256 && !strings.ContainsFunc(dev.DeviceName, unicode.IsControl)
	if valid && (known == "" || dev.DeviceID == known) && (p.deviceID == "" || dev.DeviceID == p.deviceID) {
		dev.seen = now
		p.peer, p.deviceID, p.failures, p.next = &tailnetPeer{dev, source}, dev.DeviceID, 0, now
		return
	}
	p.failures++
	if valid || p.failures >= 2 {
		p.peer = nil
	}
	delay := tailnetEvery << min(p.failures-1, 5)
	if p.deviceID != "" || known != "" {
		delay = min(delay, 5*time.Second)
	}
	p.next = now.Add(delay)
}

// publish replaces the reachable peers and reports whether two claim one device.
func (t *tailnetDiscovery) publish() (conflict bool) {
	peers := map[string]*tailnetPeer{}
	for _, probe := range t.probes {
		if probe.peer == nil {
			continue
		}
		if _, claimed := peers[probe.deviceID]; claimed {
			peers[probe.deviceID] = nil
			conflict = true
			continue
		}
		peers[probe.deviceID] = probe.peer
	}
	for id, peer := range peers {
		if peer == nil {
			delete(peers, id)
		}
	}
	s := t.state
	s.mu.Lock()
	defer s.mu.Unlock()
	if len(peers) != 0 || len(s.tailnet) != 0 {
		s.tailnet = peers
		s.publishLocked(s.currentLocked())
	}
	return conflict
}

// advertisedTailnet maps the Tailscale addresses of devices seen on USB or the
// local network to their device ids.
func (s *state) advertisedTailnet() map[string]string {
	known := map[string]string{}
	s.mu.Lock()
	defer s.mu.Unlock()
	for id, dev := range s.found {
		for _, addr := range dev.IPv4Addresses {
			if tailscaleIPv4([]string{addr.Address}) != "" {
				known[addr.Address] = id
			}
		}
	}
	return known
}
