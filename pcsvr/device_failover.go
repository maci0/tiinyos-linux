package main

import (
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/httptrace"
	"slices"
	"strconv"
	"sync"
	"sync/atomic"
	"time"
)

type deviceRoute struct {
	id, address, alternate, usb, tailnet string
}

type deviceRouteKey struct{}

// Discovery lists both interfaces. Prefer an independently observed second view. Confirm
// any listed candidate against device.json.
func (list deviceList) route(port int) deviceRoute {
	target := list.EffectiveDevice
	if target == nil || net.ParseIP(target.DeviceIP) == nil {
		return deviceRoute{}
	}
	route := deviceRoute{id: target.DeviceID, address: net.JoinHostPort(target.DeviceIP, strconv.Itoa(port)), tailnet: target.tailnetIP}
	if target.Local {
		route.usb = target.DeviceIP
	}
	for _, view := range list.Devices {
		if view.DeviceID == target.DeviceID && view.Local != target.Local && view.Reachable {
			route.alternate = view.DeviceIP
			if view.Local {
				route.usb = view.DeviceIP
			}
			return route
		}
	}
	for _, view := range list.LocalDevices {
		if view.DeviceID != target.DeviceID {
			continue
		}
		if !target.Local && view.Reachable {
			route.alternate = view.DeviceIP
			if view.Local {
				route.usb = view.DeviceIP
			}
			return route
		}
		if view.DeviceIP == target.DeviceIP {
			for _, ip := range view.IPv4 {
				if ip != target.DeviceIP && ip != target.tailnetIP {
					route.alternate = ip
					return route
				}
			}
		}
	}
	return route
}

// Go closes a request body even on a dial error. Once a connection has
// been assigned, Close must reach the real body to interrupt streaming I/O.
type dialBody struct {
	io.ReadCloser
	started *atomic.Bool
}

func (body dialBody) Read(p []byte) (int, error) {
	body.started.Store(true)
	return body.ReadCloser.Read(p)
}

func (body dialBody) Close() error {
	if body.started.Load() {
		return body.ReadCloser.Close()
	}
	return nil
}

type deviceTransport struct {
	state    *state
	port     int
	metadata *http.Client
	mu       sync.Mutex
	deviceID string
	pool     *http.Transport
	now      func() time.Time
	failures map[string]routeFailure
	usbIP    string
	usbUntil time.Time
}

type routeFailure struct {
	delay time.Duration
	until time.Time
}

func newDeviceTransport(s *state, port int) *deviceTransport {
	return &deviceTransport{state: s, port: port, now: time.Now, metadata: &http.Client{
		Timeout:       httpDiscoverTimeout,
		Transport:     &http.Transport{DisableKeepAlives: true, DialContext: s.dialDevice},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}}
}

func (t *deviceTransport) poolFor(id string) *http.Transport {
	t.mu.Lock()
	defer t.mu.Unlock()
	if t.pool == nil || t.deviceID != id {
		if t.pool != nil {
			t.pool.CloseIdleConnections()
		}
		t.pool = &http.Transport{DialContext: t.state.dialDevice, IdleConnTimeout: 90 * time.Second}
		t.deviceID = id
		t.failures = make(map[string]routeFailure)
		t.usbIP = ""
	}
	return t.pool
}

func (t *deviceTransport) preferAlternate(pool *http.Transport, route deviceRoute, primary string) bool {
	t.mu.Lock()
	defer t.mu.Unlock()
	now := t.now()
	return t.pool == pool && !now.Before(t.failures[route.alternate].until) &&
		(now.Before(t.failures[primary].until) || route.alternate == route.usb && route.usb == t.usbIP && now.Before(t.usbUntil))
}

func (t *deviceTransport) observeRoute(pool *http.Transport, ip, usb string, resp *http.Response, dialFailed bool) {
	t.mu.Lock()
	defer t.mu.Unlock()
	if t.pool != pool {
		return
	}
	now := t.now()
	if resp != nil {
		delete(t.failures, ip)
		if ip == usb && (resp.StatusCode == 101 || resp.StatusCode/100 == 2) {
			t.usbIP, t.usbUntil = ip, now.Add(5*time.Second)
		}
	} else if dialFailed {
		delay := min(time.Minute, max(5*time.Second, 2*t.failures[ip].delay))
		t.failures[ip] = routeFailure{delay, now.Add(delay)}
	}
}

func (t *deviceTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	route := req.Context().Value(deviceRouteKey{}).(deviceRoute)
	pool := t.poolFor(route.id)
	primary := req.URL.Hostname()
	addresses := []string{primary}
	if route.alternate != "" && route.alternate != primary {
		addresses = append(addresses, route.alternate)
		if t.preferAlternate(pool, route, primary) {
			addresses[0], addresses[1] = addresses[1], addresses[0]
		}
	}
	// Direct routes come first. Tailscale can relay through a distant server.
	if route.tailnet != "" && !slices.Contains(addresses, route.tailnet) {
		addresses = append(addresses, route.tailnet)
	}
	var lastError error
	for _, ip := range addresses {
		if req.Context().Err() != nil {
			lastError = req.Context().Err()
			break
		}
		if ip != primary {
			// Validate identity on each use, including during the primary's backoff.
			peer, ok := t.state.fetchDevice(req.Context(), t.metadata, ip)
			if !ok || peer.DeviceID != route.id {
				continue
			}
		}
		var started atomic.Bool
		trace := &httptrace.ClientTrace{GotConn: func(httptrace.GotConnInfo) { started.Store(true) }}
		attempt := req.Clone(httptrace.WithClientTrace(req.Context(), trace))
		if ip != primary {
			attempt.URL.Host = net.JoinHostPort(ip, strconv.Itoa(t.port))
			if attempt.Host == req.URL.Host {
				attempt.Host = attempt.URL.Host
			}
		}
		if req.Body != nil {
			attempt.Body = dialBody{req.Body, &started}
		}
		resp, err := pool.RoundTrip(attempt)
		var networkError *net.OpError
		dialFailed := err != nil && !started.Load() && req.Context().Err() == nil && errors.As(err, &networkError) && networkError.Op == "dial"
		t.observeRoute(pool, ip, route.usb, resp, dialFailed)
		if err == nil || started.Load() {
			return resp, err
		}
		lastError = err
		if !dialFailed {
			break
		}
	}
	if req.Body != nil {
		req.Body.Close()
	}
	return nil, lastError
}
