package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net"
	"net/http"
	"net/netip"
	"slices"
	"strconv"
	"strings"
	"sync/atomic"
	"syscall"
	"time"
)

type bridgeStop struct {
	done    chan struct{}
	failure bridgeFailure
}

type bridgeAttempt struct {
	control    chan struct{}
	stop       *bridgeStop
	ended      chan struct{}
	mount      *bridgeMount
	connected  bool
	timeout    *time.Timer
	disconnect func(context.Context) (bridgeFailure, int)
	owner      [sha256.Size]byte
	done       chan struct{}
	failure    bridgeFailure
	target     published
	cancel     context.CancelCauseFunc
}

var errBridgeDisconnected = errors.New("file bridge disconnected")

var bridgeOwnerMismatch = bridgeFailure{46007, "file bridge request credential does not match the active connection"}
var bridgeTransportFailure = bridgeFailure{56003, "box management transport failed or timed out"}
var bridgeListenerUnavailable = bridgeFailure{56004, "SSH listener or module configuration is unavailable"}
var bridgeReadFailure = bridgeFailure{56003, "box management response transport failed"}
var bridgeManagementCanceled = bridgeFailure{56003, "management request cancelled"}
var bridgeRouteChanged = bridgeFailure{56004, "device or host network route changed; connect again explicitly"}

var bridgeCredentialChanged = bridgeFailure{46007, "device management credential changed or expired; connect again explicitly"}

func (b *fileBridgeState) accountChanged(device, key string) {
	if a := b.attempt.Load(); a != nil && a.target.DeviceID == device && (key == "" || a.owner != sha256.Sum256([]byte(key))) {
		a.cancel(bridgeCredentialChanged)
	}
}
func (b *fileBridgeState) disconnectBridge(ctx context.Context, a *bridgeAttempt, key string) error {
	waitError := bridgeFailure{56003, "disconnect result wait was canceled; inspect file bridge status"}
	select {
	case <-ctx.Done():
		return waitError
	case <-a.ended:
		return bridgeFailure{56003, "connection ended before box disconnect completed"}
	case <-a.control:
	}
	if sha256.Sum256([]byte(key)) != a.owner {
		return bridgeOwnerMismatch
	}
	b.mu.Lock()
	stop := a.stop
	if stop == nil {
		stop = &bridgeStop{done: make(chan struct{})}
		a.stop = stop
		go func() {
			task, cancel := context.WithTimeout(context.Background(), 10*time.Second)
			defer cancel()
			failure, _ := a.disconnect(task)
			if failure.code == 0 {
				a.cancel(errBridgeDisconnected)
				<-a.ended
			}
			b.mu.Lock()
			stop.failure = failure
			a.stop = nil
			close(stop.done)
			b.mu.Unlock()
		}()
	}
	b.mu.Unlock()
	select {
	case <-ctx.Done():
		return waitError
	case <-stop.done:
		if stop.failure.code != 0 {
			return stop.failure
		}
		return nil
	}
}

func (b *fileBridgeState) bindDevice(ctx context.Context, peer bridgeBinding) error {
	profile, err := workspaceProfile()
	if err != nil {
		return err
	}
	return b.workspaceTransaction(profile, true, func(reg *workspaceRegistry) (bool, error) {
		if err := context.Cause(ctx); err != nil {
			return false, err
		}
		for _, known := range reg.Devices {
			if known.DiscoveryID == peer.DiscoveryID {
				if known == peer {
					return false, nil
				}
				return false, bridgeFailure{46003, "box identity changed; device mapping requires confirmation"}
			}
			if known.DeviceID == peer.DeviceID || known.DiscoveryID == peer.DeviceID || known.DeviceID == peer.DiscoveryID {
				return false, bridgeFailure{46003, "ambiguous device mapping requires confirmation"}
			}
		}
		for _, ws := range reg.Entries {
			if ws.Device == peer.DeviceID && ws.Device != peer.DiscoveryID {
				return false, bridgeFailure{46003, "box identity conflicts with an unresolved workspace binding"}
			}
		}
		reg.Devices = append(reg.Devices, peer)
		return true, nil
	})
}

// Keep the same PC address throughout a device's management requests, even after a
// USB/LAN route change. A new connect gets a new route.
type bridgeRoute struct {
	source  atomic.Pointer[net.TCPAddr]
	initial bridgeFields
}

const bridgeOutbound = "pc_outbound"

// Firmware that supports it asks the PC to open the data connection, so a PC
// firewall that blocks incoming connections does not matter.
func (r *bridgeRoute) outbound() bool {
	return r.initial.object("transport").oneOf("mode", bridgeOutbound)
}

// The device may still be opening its data port when it answers connect.
func (r *bridgeRoute) dialData(ctx context.Context, address string) (net.Conn, error) {
	ctx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	for {
		conn, err := r.dial(ctx, "tcp", address)
		if !errors.Is(err, syscall.ECONNREFUSED) {
			return conn, err
		}
		select {
		case <-ctx.Done():
			return nil, ctx.Err()
		case <-time.After(100 * time.Millisecond):
		}
	}
}

func (r *bridgeRoute) dial(ctx context.Context, network, address string) (net.Conn, error) {
	var dialer net.Dialer
	if pinned := r.source.Load(); pinned != nil {
		dialer.LocalAddr = pinned
	}
	conn, err := dialer.DialContext(ctx, network, address)
	if err != nil {
		return nil, err
	}
	local := conn.LocalAddr().(*net.TCPAddr)
	source := &net.TCPAddr{IP: local.IP, Zone: local.Zone}
	r.source.CompareAndSwap(nil, source)
	if pinned := r.source.Load(); !pinned.IP.Equal(source.IP) || pinned.Zone != source.Zone {
		conn.Close()
		return nil, errors.New("file bridge management route changed")
	}
	return conn, nil
}

// The listener must use the interface that reached the selected device.
func bridgeListenerIP(ip netip.Addr) bool {
	ip = ip.Unmap()
	return ip.IsLoopback() || ip.IsPrivate() || (ip.Is4() && ip.IsLinkLocalUnicast())
}

func bridgeNetworkRevision() ([sha256.Size]byte, error) {
	ifaces, err := net.Interfaces()
	if err != nil {
		return [sha256.Size]byte{}, err
	}
	var entries []string
	for _, iface := range ifaces {
		if iface.Flags&net.FlagUp == 0 {
			continue
		}
		addrs, err := iface.Addrs()
		if err != nil {
			return [sha256.Size]byte{}, err
		}
		for _, addr := range addrs {
			entries = append(entries, fmt.Sprintf("%d/%s/%s", iface.Index, iface.Name, addr))
		}
	}
	slices.Sort(entries)
	return sha256.Sum256([]byte(strings.Join(entries, "\n"))), nil
}

// Validate the route captured at Connect, even when the UI selects another device.
func (s *state) bridgeTargetCurrentLocked(target published) bool {
	dev := s.found[target.DeviceID]
	if dev == nil || time.Since(dev.seen) > s.cfg.DeviceTTL {
		return false
	}
	route := publishPath(dev, &target.Local)
	return route.Reachable && route.DeviceIP == target.DeviceIP && route.Interface == target.Interface
}

func (s *state) checkBridgeTargetLocked() {
	if attempt := s.bridge.attempt.Load(); attempt != nil && !s.bridgeTargetCurrentLocked(attempt.target) {
		attempt.cancel(bridgeRouteChanged)
	}
}

func (s *state) connectBridge(wait context.Context, device published, port int, key string) error {
	if net.ParseIP(device.DeviceIP) == nil {
		return missingDevice
	}
	b := &s.bridge
	owner := sha256.Sum256([]byte(key))
	b.mu.Lock()
	if active := b.attempt.Load(); active != nil {
		b.mu.Unlock()
		if active.owner != owner {
			return bridgeOwnerMismatch
		}
		return bridgeBusy
	}
	ctx, cancel := context.WithCancelCause(context.Background())
	attempt := &bridgeAttempt{ended: make(chan struct{}), control: make(chan struct{}), owner: owner, done: make(chan struct{}), target: device, cancel: cancel}
	attempt.timeout = time.AfterFunc(30*time.Second, func() { cancel(bridgeTransportFailure) })
	b.lastConnectionError = nil
	b.attempt.Store(attempt)
	b.mu.Unlock()

	// Closing the HTTP request ends only its wait. The device task has its own deadline.
	go func() {
		defer attempt.timeout.Stop()
		defer cancel(nil)
		network, networkErr := bridgeNetworkRevision()
		_, trackAccount := loadAuthFile(device.DeviceID)
		checkRoute := func() {
			b.mu.Lock()
			if m := attempt.mount; m != nil && m.recoveryExpired(time.Now()) {
				cancel(bridgeRecoveryExpired)
			}
			b.mu.Unlock()
			if info, ok := loadAuthFile(device.DeviceID); (trackAccount || ok) && (!ok || !time.Now().Before(info.ExpireTime) || sha256.Sum256([]byte(info.AuthKey)) != owner) {
				cancel(bridgeCredentialChanged)
				return
			}
			current, err := bridgeNetworkRevision()
			s.mu.Lock()
			matches := s.bridgeTargetCurrentLocked(device)
			s.mu.Unlock()
			if networkErr != nil || err != nil || current != network || !matches {
				cancel(bridgeRouteChanged)
			}
		}
		checkRoute()
		go func() {
			tick := time.NewTicker(time.Second)
			defer tick.Stop()
			for {
				select {
				case <-ctx.Done():
					return
				case <-tick.C:
					checkRoute()
				}
			}
		}()
		peer := bridgeBinding{DiscoveryID: device.DeviceID}
		var route bridgeRoute
		failure, remote := route.readStatus(ctx, &peer, device.DeviceIP, port, key)
		checkRoute()
		if failure.code == 0 {
			if ctx.Err() != nil {
				failure = bridgeManagementCanceled
			} else if b.prepareIdentity() != nil {
				failure = bridgeIdentityUnavailable
			} else if !bridgeListenerIP(route.source.Load().AddrPort().Addr()) {
				failure = bridgeListenerUnavailable
			} else if err := b.bindDevice(ctx, peer); err != nil {
				failure = bridgeConfigUnavailable
				errors.As(err, &failure)
			} else {
				failure, remote = b.runTransport(ctx, attempt, &route, peer, port, key)
			}
		}
		var cause bridgeFailure
		if errors.As(context.Cause(ctx), &cause) {
			failure, remote = cause, 0
		}
		last := map[string]any{"source": "pc", "stage": "connection", "error_code": failure.code,
			"msg": failure.message, "occurred_at": time.Now().UTC().Format(time.RFC3339Nano)}
		if remote != 0 {
			last["source"], last["remote_error_code"] = "box", remote
		}
		b.mu.Lock()
		b.lastConnectionError = last
		b.attempt.Store(nil)
		if !attempt.connected {
			attempt.failure = failure
			close(attempt.done)
		}
		if errors.Is(context.Cause(ctx), errBridgeDisconnected) {
			b.lastConnectionError = nil
		}
		close(attempt.ended)
		b.mu.Unlock()
	}()
	select {
	case <-wait.Done():
		return wait.Err()
	case <-attempt.done:
		if attempt.failure.code == 0 {
			return nil
		}
		return attempt.failure
	}
}

func (r *bridgeRoute) readStatus(ctx context.Context, peer *bridgeBinding, ip string, port int, key string) (bridgeFailure, int) {
	client := r.client()
	address := net.JoinHostPort(ip, strconv.Itoa(port))
	for attempt := 1; ; attempt++ {
		if ctx.Err() != nil {
			return bridgeManagementCanceled, 0
		}
		readCtx, cancel := context.WithTimeout(ctx, 10*time.Second)
		result, failure, remote := bridgeManagement(readCtx, client, address, key, "status", nil)
		if failure.code == 0 {
			failure = peer.validateStatus(result)
		}
		if failure.code == 0 {
			r.initial = result
		}
		cancel()
		if attempt == 3 || (failure != bridgeTransportFailure && failure != bridgeReadFailure) {
			return failure, remote
		}
		select {
		case <-ctx.Done():
			return bridgeManagementCanceled, 0
		case <-time.After(time.Second):
		}
	}
}

func bridgeManagement(ctx context.Context, client *http.Client, address, key, op string, body []byte) (bridgeFields, bridgeFailure, int) {
	method := http.MethodGet
	if body != nil {
		method = http.MethodPost
	}
	req, err := http.NewRequestWithContext(ctx, method, "http://"+address+"/file_bridge/"+op, bytes.NewReader(body))
	if err != nil {
		return nil, bridgeFailure{56003, "invalid management endpoint"}, 0
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	req.Host = deviceServiceHosts["managed-compose"]
	req.Header.Set("Authorization", "Bearer "+key)
	req.Header.Set("Accept", "application/json")
	resp, err := client.Do(req)
	if err != nil {
		return nil, bridgeTransportFailure, 0
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, bridgeFailure{56003, "box management HTTP request was rejected"}, 0
	}
	const limit = 1 << 20
	raw, err := io.ReadAll(io.LimitReader(resp.Body, limit+1))
	if err != nil {
		return nil, bridgeReadFailure, 0
	}
	if len(raw) > limit {
		return nil, bridgeFailure{56003, "box management response exceeds protocol limit"}, 0
	}
	result := decodeBridgeObject(raw)
	if result == nil {
		return nil, bridgeFailure{56003, "invalid box management response"}, 0
	}
	if !result.schema3() {
		return nil, bridgeFailure{56003, "unsupported box management schema; upgrade both services together"}, 0
	}
	if !result.text("msg", 0, 1024) || !result.integer("error_code", 0, math.MaxInt64) {
		return nil, bridgeFailure{56003, "invalid management result"}, 0
	}
	code, _ := result["error_code"].(json.Number).Int64()
	if result["status"] == "error" && code > 0 {
		localCode := 56003
		if code == 60003 {
			localCode = 46003
		}
		return nil, bridgeFailure{localCode, "box management operation was rejected"}, int(code)
	}
	if result["status"] != "ok" || code != 0 {
		return nil, bridgeFailure{56003, "invalid management result"}, 0
	}
	return result, bridgeFailure{}, 0
}

func (peer *bridgeBinding) validateStatus(result bridgeFields) bridgeFailure {
	runtimeID, _ := result["box_runtime_id"].(string)
	if !validBridgeID(runtimeID) {
		return bridgeFailure{56003, "box runtime is missing or invalid"}
	}
	if !result.integer("status_seq", 0, math.MaxInt64) {
		return bridgeFailure{56003, "box status sequence is missing or invalid"}
	}
	if !validBridgeReport(result.object("report")) {
		return bridgeFailure{56003, "invalid box status report"}
	}
	box := result.object("box")
	if box == nil {
		return bridgeFailure{56003, "box metadata is missing"}
	}
	id, _ := box["device_id"].(string)
	serial, _ := box["serial_number"].(string)
	name, _ := box["device_name"].(string)
	if !validBridgeID(id) || !validBridgeID(serial) || !validBridgeID(name) ||
		!box.integer("target_uid", 0, math.MaxUint32) || !box.integer("target_gid", 0, math.MaxUint32) {
		return bridgeFailure{56003, "invalid box metadata"}
	}
	if peer.DiscoveryID != id && peer.DiscoveryID != serial {
		return bridgeFailure{46003, "box identity differs from the selected device"}
	}
	peer.DeviceID, peer.Serial = id, serial
	return bridgeFailure{}
}

func (r *bridgeRoute) client() *http.Client {
	return &http.Client{
		Transport:     &http.Transport{DialContext: r.dial, DisableKeepAlives: true},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
}

// start returns the device's data port when it offered an outbound transport.
func (r *bridgeRoute) start(ctx context.Context, address, key string, listener *net.TCPAddr) (int, bridgeFailure, int) {
	ssh := map[string]any{"ipv4": "", "ipv6": "", "port": listener.Port}
	if listener.IP.To4() != nil {
		ssh["ipv4"] = listener.IP.String()
	} else {
		ssh["ipv6"] = listener.IP.String()
	}
	request := map[string]any{"schema_version": 3, "pc": map[string]any{"ssh": ssh}}
	if r.outbound() {
		request["transport"] = bridgeOutbound
	}
	body, err := json.Marshal(request)
	if err != nil {
		return 0, bridgeListenerUnavailable, 0
	}
	res, failure, remote := bridgeManagement(ctx, r.client(), address, key, "connect", body)
	if failure.code != 0 {
		return 0, failure, remote
	}
	if !sameBridgeBox(r.initial, res) {
		return 0, bridgeFailure{56003, "connect response box metadata changed"}, 0
	}
	if runtime, exists := res["box_runtime_id"]; exists && runtime != r.initial["box_runtime_id"] || !res.oneOf("connection_state", "connecting", "connected") {
		return 0, bridgeFailure{56003, "box did not accept the connection"}, 0
	}
	if !r.outbound() {
		return 0, bridgeFailure{}, 0
	}
	transport := res.object("transport")
	if transport == nil {
		return 0, bridgeFailure{56003, "box did not provide an outbound data transport"}, 0
	}
	if !transport.oneOf("mode", bridgeOutbound) || !transport.integer("port", 1, math.MaxUint16) {
		return 0, bridgeFailure{56003, "box returned an invalid outbound data port"}, 0
	}
	port, _ := transport["port"].(json.Number).Int64()
	return int(port), bridgeFailure{}, 0
}

func sameBridgeBox(a, b bridgeFields) bool {
	x, y := a.object("box"), b.object("box")
	for _, k := range []string{"device_id", "serial_number", "device_name", "target_uid", "target_gid"} {
		// The initial metadata has validated scalar types.
		if x[k] != y[k] {
			return false
		}
	}
	return true
}
