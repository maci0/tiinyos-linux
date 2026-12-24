package main

import (
	"context"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"math"
	"net"
	"strconv"
	"sync/atomic"
	"time"

	"github.com/pkg/sftp"
	"golang.org/x/crypto/ssh"
)

var bridgeProtocolFailure = bridgeFailure{56003, "invalid file bridge protocol message"}
var bridgeRecoveryExpired = bridgeFailure{56003, "SSH recovery window exhausted; connect again explicitly"}
var bridgeSessionEnded = bridgeFailure{56003, "box connection ended; connect again explicitly"}

type bridgeMount struct {
	listen            string
	runtime           string
	report            bridgeFields
	statusSeq         int64
	observed          time.Time
	recoverUntil      time.Time
	recoverySeq       int64
	retryAtDeadline   bool
	revision          bridgeRevision
	acked             bool
	retries           int
	nextRetry         time.Time
	ssh, event, ready bool
}

// Protected by the owning fileBridgeState mutex.
func (m *bridgeMount) applyReport(msg bridgeFields) bool {
	seq, err := msg["status_seq"].(json.Number).Int64()
	if err != nil || m.report != nil && seq <= m.statusSeq {
		return false
	}
	m.report = msg.object("report")
	m.statusSeq = seq
	m.observed = time.Now().UTC()
	m.trackScheduledRetry()
	return true
}
func (m *bridgeMount) trackScheduledRetry() {
	if m.recoverUntil.IsZero() || m.retryAtDeadline {
		return
	}
	// Firmware 0.1.61 schedules its first SSH retry at the 30-second deadline.
	retry, _ := m.report.object("connection").object("retry")["next_retry_at"].(string)
	at, err := time.Parse(time.RFC3339Nano, retry)
	m.retryAtDeadline = err == nil && !at.Before(m.recoverUntil.Add(-time.Second)) && !at.After(m.recoverUntil.Add(time.Second))
}
func (m *bridgeMount) recoveryExpired(now time.Time) bool {
	deadline := m.recoverUntil
	if deadline.IsZero() {
		return false
	}
	if m.retryAtDeadline {
		deadline = deadline.Add(time.Second)
	}
	return !now.Before(deadline)
}

func (m *bridgeMount) mounted() bool {
	config := m.report.object("config")
	return m.event && m.acked && (m.recoverUntil.IsZero() || m.statusSeq > m.recoverySeq) && m.report.object("connection").oneOf("state", "connected") && m.report.object("fuse").oneOf("state", "mount_ready") && config.oneOf("state", "applied") && matchesRevision(config.object("applied_revision"), m.revision)
}
func matchesRevision(f bridgeFields, r bridgeRevision) bool {
	return f.oneOf("pc_service_version", r.PCVersion) && f.oneOf("box_service_version", r.BoxVersion) && f.integer("sequence", r.Sequence, r.Sequence)
}
func readBridgeFrame(r io.Reader) (bridgeFields, error) {
	var n uint32
	if err := binary.Read(r, binary.BigEndian, &n); err != nil {
		return nil, err
	}
	if n == 0 || n > 1<<20 {
		return nil, bridgeProtocolFailure
	}
	data := make([]byte, n)
	if _, err := io.ReadFull(r, data); err != nil {
		return nil, err
	}
	m := decodeBridgeObject(data)
	if !m.schema3() {
		return nil, bridgeProtocolFailure
	}
	return m, nil
}
func writeBridgeFrame(w io.Writer, msg any) error {
	data, err := json.Marshal(msg)
	if err != nil {
		return err
	}
	if len(data) > 1<<20 {
		return bridgeProtocolFailure
	}
	if err = binary.Write(w, binary.BigEndian, uint32(len(data))); err != nil {
		return err
	}
	_, err = w.Write(data)
	return err
}

type bridgeTransport struct {
	b       *fileBridgeState
	a       *bridgeAttempt
	ctx     context.Context
	runtime string
	session *bridgeSession
}

type bridgeSession struct {
	*bridgeTransport
	view        bridgeFiles
	cancel      context.CancelFunc
	connections int
	eventActive atomic.Bool
}

func (t *bridgeTransport) newSession(view bridgeFiles) *bridgeSession {
	ctx, cancel := context.WithCancel(t.ctx)
	view.ctx, view.boxVersion = ctx, new(atomic.Pointer[string])
	return &bridgeSession{bridgeTransport: t, view: view, cancel: cancel}
}

func (b *fileBridgeState) runTransport(ctx context.Context, a *bridgeAttempt, route *bridgeRoute, peer bridgeBinding, port int, key string) (bridgeFailure, int) {
	defer a.cancel(nil)
	source := route.source.Load()
	if source.IP.Equal(net.ParseIP(a.target.DeviceIP)) {
		return bridgeListenerUnavailable, 0
	}
	signer, err := ssh.NewSignerFromKey(b.hostKey)
	if err != nil {
		return bridgeIdentityUnavailable, 0
	}
	b.audit.update(&auditEntry{Timestamp: time.Now().UTC(), Operation: "ssh.identity", Fields: map[string]any{"result": "ok"}})
	profile, err := workspaceProfile()
	if err != nil {
		return bridgeConfigUnavailable, 0
	}
	// An outbound connection has no listener. The request still names the default port.
	listen := &net.TCPAddr{IP: source.IP, Zone: source.Zone, Port: 60023}
	var l *net.TCPListener
	if !route.outbound() {
		if l, err = net.ListenTCP("tcp", source); err != nil {
			return bridgeListenerUnavailable, 0
		}
		defer l.Close()
		listen = l.Addr().(*net.TCPAddr)
	}
	t := bridgeTransport{b: b, a: a, ctx: ctx, runtime: route.initial["box_runtime_id"].(string)}
	box := route.initial.object("box")
	uid, _ := box["target_uid"].(json.Number).Int64()
	gid, _ := box["target_gid"].(json.Number).Int64()
	t.session = t.newSession(bridgeFiles{bridge: b, device: peer.DeviceID, profile: profile, uid: uint32(uid), gid: uint32(gid)})
	cfg := &ssh.ServerConfig{MaxAuthTries: 3, PasswordCallback: func(c ssh.ConnMetadata, p []byte) (*ssh.Permissions, error) {
		digest := sha256.Sum256(p)
		if c.User() == "pc-bridge" && subtle.ConstantTimeCompare(digest[:], a.owner[:]) == 1 && ctx.Err() == nil {
			return nil, nil
		}
		return nil, errors.New("file bridge authentication failed")
	}}
	cfg.AddHostKey(signer)
	b.mu.Lock()
	a.mount = &bridgeMount{runtime: t.runtime}
	if l != nil {
		a.mount.listen = listen.String()
	}
	a.mount.applyReport(route.initial)
	b.mu.Unlock()
	if l != nil {
		go t.accept(l, cfg, net.ParseIP(a.target.DeviceIP))
	}
	address := net.JoinHostPort(a.target.DeviceIP, strconv.Itoa(port))
	dataPort, failure, remote := route.start(ctx, address, key, listen)
	if failure.code != 0 {
		return failure, remote
	}
	b.mu.Lock()
	a.disconnect = func(ctx context.Context) (bridgeFailure, int) {
		res, failure, remote := bridgeManagement(ctx, route.client(), address, key, "disconnect", []byte(`{"schema_version":3}`))
		if failure.code == 0 && (!res.oneOf("connection_state", "idle", "disconnecting") || res["box_runtime_id"] != nil && res["box_runtime_id"] != t.runtime) {
			return bridgeFailure{56003, "box did not accept the disconnect"}, 0
		}
		return failure, remote
	}
	b.mu.Unlock()
	close(a.control)
	if dataPort != 0 {
		go t.connectData(route, net.JoinHostPort(a.target.DeviceIP, strconv.Itoa(dataPort)), cfg)
	}
	tick := time.NewTicker(5 * time.Second)
	defer tick.Stop()
	for ctx.Err() == nil {
		select {
		case <-ctx.Done():
		case <-tick.C:
			read, cancel := context.WithTimeout(ctx, 5*time.Second)
			msg, problem, remote := bridgeManagement(read, route.client(), address, key, "status", nil)
			cancel()
			if ctx.Err() != nil {
				break
			}
			if problem.code != 0 {
				if problem == bridgeTransportFailure || problem == bridgeReadFailure {
					continue
				}
				return problem, remote
			}
			if msg["box_runtime_id"] != t.runtime {
				return bridgeFailure{56003, "box runtime changed; connect again explicitly"}, 0
			}
			if validation := peer.validateStatus(msg); validation.code != 0 {
				return validation, 0
			}
			if !sameBridgeBox(route.initial, msg) {
				return bridgeFailure{46003, "box identity changed; connect again explicitly"}, 0
			}
			b.mu.Lock()
			if a.mount.applyReport(msg) {
				t.updateReadyLocked()
			}
			b.mu.Unlock()
		}
	}
	var problem bridgeFailure
	if errors.As(context.Cause(ctx), &problem) {
		return problem, 0
	}
	return bridgeManagementCanceled, 0
}

// The device cannot reopen an outbound connection, so losing it ends the attempt.
func (t *bridgeTransport) connectData(route *bridgeRoute, address string, cfg *ssh.ServerConfig) {
	conn, err := route.dialData(t.ctx, address)
	if err != nil {
		t.a.cancel(bridgeFailure{56003, "data transport could not start"})
		return
	}
	t.b.mu.Lock()
	session := t.session
	t.b.mu.Unlock()
	session.serve(conn, cfg)
	t.b.mu.Lock()
	stop := t.a.stop
	t.b.mu.Unlock()
	if stop != nil {
		// A requested disconnect also closes the connection. Let its result decide.
		<-stop.done
	}
	t.a.cancel(bridgeFailure{56003, "SSH connection closed; connect again explicitly"})
}

func (t *bridgeTransport) accept(l *net.TCPListener, cfg *ssh.ServerConfig, peer net.IP) {
	slots := make(chan struct{}, 8)
	for {
		c, err := l.AcceptTCP()
		if err != nil {
			return
		}
		if !peer.Equal(c.RemoteAddr().(*net.TCPAddr).IP) {
			c.Close()
			continue
		}
		select {
		case slots <- struct{}{}:
			t.b.mu.Lock()
			session := t.session
			t.b.mu.Unlock()
			go func() { defer func() { <-slots }(); session.serve(c, cfg) }()
		default:
			c.Close()
		}
	}
}
func (t *bridgeSession) serve(c net.Conn, cfg *ssh.ServerConfig) {
	defer c.Close()
	stop := context.AfterFunc(t.view.ctx, func() { c.Close() })
	defer stop()
	c.SetDeadline(time.Now().Add(10 * time.Second))
	conn, chans, reqs, err := ssh.NewServerConn(c, cfg)
	if err != nil {
		return
	}
	defer conn.Close()
	c.SetDeadline(time.Time{})
	go ssh.DiscardRequests(reqs)
	select {
	case <-t.view.ctx.Done():
		return
	case <-t.a.control:
	}
	t.b.mu.Lock()
	if t.view.ctx.Err() != nil {
		t.b.mu.Unlock()
		return
	}
	t.connections++
	t.a.mount.ssh = true
	t.b.mu.Unlock()
	defer func() {
		t.b.mu.Lock()
		t.connections--
		if t.connections == 0 && !t.eventActive.Load() {
			t.retireLocked(io.EOF)
		}
		t.b.mu.Unlock()
	}()
	slots := make(chan struct{}, 16)
	for next := range chans {
		if next.ChannelType() != "session" {
			next.Reject(ssh.UnknownChannelType, "unsupported channel")
			continue
		}
		select {
		case slots <- struct{}{}:
		default:
			next.Reject(ssh.ResourceShortage, "session limit")
			continue
		}
		ch, reqs, err := next.Accept()
		if err != nil {
			<-slots
			return
		}
		go func() {
			defer func() { <-slots }()
			defer ch.Close()
			for req := range reqs {
				var sub struct{ Name string }
				if req.Type != "subsystem" || ssh.Unmarshal(req.Payload, &sub) != nil {
					req.Reply(false, nil)
					continue
				}
				switch sub.Name {
				case "file-bridge-events":
					if !t.eventActive.CompareAndSwap(false, true) {
						req.Reply(false, nil)
						return
					}
					req.Reply(true, nil)
					go ssh.DiscardRequests(reqs)
					err := t.events(ch)
					t.b.mu.Lock()
					t.retireLocked(err)
					t.b.mu.Unlock()
					return
				case "sftp":
					view := t.view
					view.sessionID = hex.EncodeToString(conn.SessionID())
					req.Reply(true, nil)
					go ssh.DiscardRequests(reqs)
					server := sftp.NewRequestServer(ch, sftp.Handlers{FileGet: &view, FilePut: &view, FileCmd: &view, FileList: &view})
					defer server.Close()
					server.Serve()
					return
				default:
					req.Reply(false, nil)
					return
				}
			}
		}()
	}
}

// Drop all channels from this SSH session before the next greeting can grant access.
func (s *bridgeSession) retireLocked(err error) {
	t := s.bridgeTransport
	if t.session != s || t.ctx.Err() != nil {
		return
	}
	s.cancel()
	m := t.a.mount
	m.ssh, m.event, m.ready, m.acked = false, false, false, false
	m.retries = 0
	m.nextRetry = time.Time{}
	var netErr net.Error
	if !(errors.Is(err, io.EOF) || errors.Is(err, io.ErrUnexpectedEOF) || errors.Is(err, io.ErrClosedPipe) || errors.Is(err, net.ErrClosed) || errors.As(err, &netErr)) {
		var problem bridgeFailure
		if errors.As(err, &problem) {
			t.a.cancel(problem)
		} else {
			t.a.cancel(bridgeConfigUnavailable)
		}
		return
	}
	m.recoverySeq = m.statusSeq
	if m.recoverUntil.IsZero() {
		m.recoverUntil = time.Now().Add(30 * time.Second)
		m.trackScheduledRetry()
	}
	t.session = t.newSession(s.view)
}

func (t *bridgeSession) events(ch ssh.Channel) error {
	hello, err := readBridgeFrame(ch)
	if err != nil {
		return err
	}
	ver, _ := hello["box_service_version"].(string)
	if !hello.oneOf("type", "hello") || !validBridgeID(ver) || !hello.oneOf("box_runtime_id", t.runtime) {
		return bridgeProtocolFailure
	}
	var reg workspaceRegistry
	err = t.b.workspaceTransaction(t.view.profile, true, func(current *workspaceRegistry) (bool, error) {
		if t.view.ctx.Err() != nil {
			return false, t.view.ctx.Err()
		}
		versionChanged := current.PCVersion != versionString() || current.BoxVersion != ver
		if versionChanged {
			current.bridgeRevision = bridgeRevision{PCVersion: versionString(), BoxVersion: ver}
		}
		reg = *current
		return versionChanged, nil
	})
	if err != nil {
		return err
	}
	t.b.mu.Lock()
	t.view.boxVersion.Store(&ver)
	t.a.mount.event = true
	t.b.mu.Unlock()
	doc := t.view.manifest(reg)
	if err = writeBridgeFrame(ch, map[string]any{"type": "subscribed", "schema_version": 3, "pc_service_version": versionString(), "box_runtime_id": t.runtime, "revision": doc.Revision}); err != nil {
		return err
	}
	type incoming struct {
		msg bridgeFields
		err error
	}
	ctx, cancel := context.WithCancel(t.view.ctx)
	defer cancel()
	messages := make(chan incoming)
	go func() {
		for {
			msg, err := readBridgeFrame(ch)
			select {
			case messages <- incoming{msg, err}:
			case <-ctx.Done():
				return
			}
			if err != nil {
				return
			}
		}
	}()
	tick := time.NewTicker(time.Second)
	defer tick.Stop()
	var lastSend time.Time
	retries := 0
	for {
		reg, err := t.view.snapshot()
		if err != nil {
			return err
		}
		next := t.view.manifest(reg)
		t.b.mu.Lock()
		m := t.a.mount
		if next.Revision != m.revision {
			m.revision = next.Revision
			m.acked = false
			m.ready = false
			m.retries = 0
			m.nextRetry = time.Time{}
			lastSend = time.Time{}
			retries = 0
		}
		pending := !m.acked
		t.b.mu.Unlock()
		if pending && time.Since(lastSend) >= 3*time.Second {
			if retries >= 6 {
				return bridgeProtocolFailure
			}
			next.Type = "workspaces_updated"
			next.Schema = 3
			if err := writeBridgeFrame(ch, next); err != nil {
				return err
			}
			lastSend = time.Now()
			t.b.mu.Lock()
			m.retries = retries
			m.nextRetry = lastSend.Add(3 * time.Second)
			t.b.mu.Unlock()
			retries++
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-tick.C:
			continue
		case event := <-messages:
			if event.err != nil {
				return event.err
			}
			msg := event.msg
			t.b.mu.Lock()
			switch {
			case msg.oneOf("type", "workspaces_ack") && msg.oneOf("status", "ok") && matchesRevision(msg.object("revision"), m.revision):
				m.acked = true
				m.nextRetry = time.Time{}
			case msg.oneOf("type", "workspaces_ack") && msg.oneOf("status", "ok") && msg.object("revision").oneOf("pc_service_version", m.revision.PCVersion) && msg.object("revision").oneOf("box_service_version", m.revision.BoxVersion) && msg.object("revision").integer("sequence", 0, m.revision.Sequence-1): // An older revision may already be in flight.
			case msg.oneOf("type", "bridge_status") && msg.oneOf("box_runtime_id", t.runtime) && msg.integer("status_seq", 0, math.MaxInt64) && validBridgeReport(msg.object("report")):
				m.applyReport(msg)
			default:
				t.b.mu.Unlock()
				return bridgeProtocolFailure
			}
			t.updateReadyLocked()
			t.b.mu.Unlock()
		}
	}
}

func (t *bridgeTransport) updateReadyLocked() {
	m := t.a.mount
	m.ready = m.mounted() && time.Since(m.observed) <= 15*time.Second
	if m.ready {
		m.recoverUntil = time.Time{}
		m.retryAtDeadline = false
	}
	if t.a.connected && m.report.object("connection").oneOf("state", "idle") && t.a.stop == nil {
		t.a.cancel(bridgeSessionEnded)
	}
	if m.ready && !t.a.connected && t.ctx.Err() == nil {
		t.a.connected = true
		t.a.timeout.Stop()
		close(t.a.done)
	}
}
