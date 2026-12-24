package main

import (
	"bytes"
	"cmp"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"encoding/json"
	"encoding/json/jsontext"
	jsonv2 "encoding/json/v2"
	"errors"
	"fmt"
	"io"
	"math"
	"net/http"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
	"unicode"
	"unicode/utf8"

	"github.com/google/uuid"
)

type workspace struct {
	ID      string `json:"workspace_id"`
	Name    string `json:"name"`
	Path    string `json:"local_path"`
	Virtual string `json:"virtual_path"`
	Mode    string `json:"mode"`
	Enabled bool   `json:"enabled"`
}

type registration struct {
	workspace
	Device            string `json:"device_id"`
	NeedsConfirmation bool   `json:"needs_confirmation,omitempty"`
}

type bridgeBinding struct {
	DiscoveryID string `json:"discovery_id"`
	DeviceID    string `json:"device_id"`
	Serial      string `json:"serial_number"`
}

type workspaceRegistry struct {
	Schema         int `json:"schema_version"`
	bridgeRevision `json:"revision"`
	Entries        []registration  `json:"workspaces"`
	Devices        []bridgeBinding `json:"devices"`
}

type fileBridgeState struct {
	audit               bridgeAudit
	runtimeID           string
	hostKey             ed25519.PrivateKey
	mu                  sync.Mutex
	file                os.FileInfo
	registry            workspaceRegistry
	readErr             error
	errorAt             string
	confirmationAt      string
	attempt             atomic.Pointer[bridgeAttempt]
	lastConnectionError map[string]any
}

func workspaceProfile() (string, error) {
	profile := os.Getenv("TIINY_DATA_DIR")
	if profile == "" {
		dir, err := os.UserConfigDir()
		if err != nil {
			return "", err
		}
		profile = filepath.Join(dir, "tiinyos")
	}
	if physical, err := filepath.EvalSymlinks(profile); err == nil {
		profile = physical
	}
	return profile, nil
}

// The zero values for enabled, box_service_version and sequence are valid only
// when explicitly present. needs_confirmation may be omitted.
func decodeWorkspaceRegistry(raw []byte, legacy bool) (workspaceRegistry, error) {
	type storedLists struct {
		Devices []bridgeBinding `json:"devices"`
		Entries []struct {
			registration
			Enabled      *bool          `json:"enabled"`
			Confirmation jsontext.Value `json:"needs_confirmation"`
		} `json:"workspaces"`
	}
	var reg workspaceRegistry
	var lists storedLists
	if legacy {
		var stored struct {
			storedLists
			Version  int   `json:"version"`
			Sequence int64 `json:"sequence"`
		}
		if err := jsonv2.Unmarshal(raw, &stored, jsonv2.RejectUnknownMembers(true)); err != nil {
			return reg, err
		}
		if stored.Version != 1 {
			return reg, invalidBridgeConfig
		}
		lists = stored.storedLists
		if lists.Devices == nil {
			lists.Devices = []bridgeBinding{}
		}
		reg.Schema = 2
		reg.bridgeRevision = bridgeRevision{PCVersion: versionString(), Sequence: stored.Sequence}
	} else {
		var stored struct {
			storedLists
			Schema   int `json:"schema_version"`
			Revision struct {
				PCVersion  string  `json:"pc_service_version"`
				BoxVersion *string `json:"box_service_version"`
				Sequence   *int64  `json:"sequence"`
			} `json:"revision"`
		}
		if err := jsonv2.Unmarshal(raw, &stored, jsonv2.RejectUnknownMembers(true)); err != nil {
			return reg, err
		}
		rev := stored.Revision
		if rev.BoxVersion == nil || rev.Sequence == nil {
			return reg, invalidBridgeConfig
		}
		lists = stored.storedLists
		reg.Schema = stored.Schema
		reg.bridgeRevision = bridgeRevision{rev.PCVersion, *rev.BoxVersion, *rev.Sequence}
	}
	if lists.Entries == nil {
		return workspaceRegistry{}, invalidBridgeConfig
	}
	reg.Devices = lists.Devices
	reg.Entries = make([]registration, 0, len(lists.Entries))
	for _, row := range lists.Entries {
		kind := row.Confirmation.Kind()
		if row.Enabled == nil || (kind != jsontext.KindInvalid && kind != jsontext.KindTrue && kind != jsontext.KindFalse) {
			return workspaceRegistry{}, invalidBridgeConfig
		}
		entry := row.registration
		entry.Enabled = *row.Enabled
		entry.NeedsConfirmation = kind == jsontext.KindTrue
		reg.Entries = append(reg.Entries, entry)
	}
	return reg, nil
}

// Status streams share validated registry reads. Atomic replacement changes inode.
// In-place edits change ctime even when mtime is preserved.
func (b *fileBridgeState) readRegistry(f *os.File) (workspaceRegistry, error) {
	info, err := f.Stat()
	if err != nil || !info.Mode().IsRegular() || info.Mode().Perm()&0077 != 0 ||
		info.Sys().(*syscall.Stat_t).Uid != uint32(os.Geteuid()) || info.Size() > 16<<20 {
		return workspaceRegistry{}, errors.New("invalid workspace registry")
	}
	b.mu.Lock()
	defer b.mu.Unlock()
	if b.file != nil && info.Name() == b.file.Name() && os.SameFile(info, b.file) && info.Sys().(*syscall.Stat_t).Ctim == b.file.Sys().(*syscall.Stat_t).Ctim {
		return b.registry, b.readErr
	}
	raw, err := io.ReadAll(io.LimitReader(f, 16<<20+1))
	if err != nil {
		return workspaceRegistry{}, err
	}
	reg, err := decodeWorkspaceRegistry(raw, info.Name() == "workspaces.json")
	if len(raw) > 16<<20 || err != nil || !reg.valid() {
		reg, err = workspaceRegistry{}, errors.New("invalid workspace registry")
	}
	b.file, b.registry, b.readErr = info, reg, err
	return reg, err
}

func (reg *workspaceRegistry) checkDiscoveryID(id string) error {
	for _, known := range reg.Devices {
		if known.DeviceID == id && known.DiscoveryID != id {
			return bridgeFailure{46003, "discovery ID conflicts with another device identity"}
		}
	}
	return nil
}

func (reg *workspaceRegistry) valid() bool {
	if reg.Schema != 2 || reg.Sequence < 0 || !validBridgeID(reg.PCVersion) ||
		(reg.BoxVersion != "" && !validBridgeID(reg.BoxVersion)) || reg.Entries == nil || reg.Devices == nil {
		return false
	}
	seen := map[string]bool{}
	for _, device := range reg.Devices {
		if !validBridgeID(device.DeviceID) || !validBridgeID(device.Serial) ||
			(device.DiscoveryID != device.DeviceID && device.DiscoveryID != device.Serial) ||
			seen[device.DiscoveryID] || seen[device.DeviceID] {
			return false
		}
		seen[device.DiscoveryID], seen[device.DeviceID] = true, true
	}
	clear(seen)
	for _, entry := range reg.Entries {
		_, err := uuid.Parse(strings.TrimPrefix(entry.ID, "ws_"))
		if err != nil || seen[entry.ID] || !validBridgeID(entry.ID) || strings.ContainsAny(entry.ID, `/\:`) || entry.Virtual != "/"+entry.ID ||
			!validWorkspaceName(entry.Name) || !validBridgeID(entry.Device) ||
			!filepath.IsAbs(entry.Path) || strings.IndexByte(entry.Path, 0) >= 0 ||
			(entry.Mode != "ro" && entry.Mode != "rw") {
			return false
		}
		seen[entry.ID] = true
	}
	return reg.validViews()
}

// Only the device-facing fields go into a workspace manifest or change event.
type bridgeWorkspace struct {
	ID      string `json:"workspace_id"`
	Name    string `json:"name"`
	Virtual string `json:"virtual_path"`
	Mode    string `json:"mode"`
	Enabled bool   `json:"enabled"`
}

type bridgeRevision struct {
	PCVersion  string `json:"pc_service_version"`
	BoxVersion string `json:"box_service_version"`
	Sequence   int64  `json:"sequence"`
}

type workspaceDocument struct {
	Type       string            `json:"type,omitempty"`
	Schema     int               `json:"schema_version"`
	Revision   bridgeRevision    `json:"revision"`
	Workspaces []bridgeWorkspace `json:"workspaces"`
}

func (reg *workspaceRegistry) deviceAliases() map[string]string {
	ids := make(map[string]string, len(reg.Devices))
	for _, peer := range reg.Devices {
		ids[peer.DiscoveryID] = peer.DeviceID
	}
	return ids
}

func (reg *workspaceRegistry) deviceWorkspaces() (map[string][]bridgeWorkspace, bool) {
	ids := reg.deviceAliases()
	views := make(map[string][]bridgeWorkspace)
	directories := make(map[[2]string]bool, len(reg.Entries))
	for _, entry := range reg.Entries {
		id := cmp.Or(ids[entry.Device], entry.Device)
		key := [2]string{id, filepath.Clean(entry.Path)}
		if directories[key] {
			return nil, false
		}
		directories[key] = true
		if entry.NeedsConfirmation {
			continue
		}
		views[id] = append(views[id], bridgeWorkspace{entry.ID, entry.Name, entry.Virtual, entry.Mode, entry.Enabled})
	}
	return views, true
}

// A full update must fit even with the longest revision and all flags encoded as false.
func (reg *workspaceRegistry) validViews() bool {
	version := strings.Repeat("<", 128)
	revision := bridgeRevision{version, version, math.MaxInt64}
	views, ok := reg.deviceWorkspaces()
	if !ok {
		return false
	}
	for _, items := range views {
		for i := range items {
			items[i].Enabled = false
		}
		raw, err := json.Marshal(workspaceDocument{"workspaces_updated", 3, revision, items})
		if err != nil || len(raw) > 1<<20 {
			return false
		}
	}
	return true
}

type bridgeFailure struct {
	code    int
	message string
}

func (e bridgeFailure) Error() string { return e.message }

var invalidBridgeConfig = bridgeFailure{46001, "configuration exceeds protocol limits or is invalid"}
var invalidWorkspace = bridgeFailure{46001, "invalid workspace request"}
var missingDevice = bridgeFailure{46007, "selected device context is missing or unavailable"}
var invalidBridgeJSON = bridgeFailure{46001, "invalid JSON request"}
var invalidDisconnect = bridgeFailure{46001, "disconnect requires an empty object"}
var invalidConnect = bridgeFailure{46001, "unknown connect field"}
var bridgeBusy = bridgeFailure{46003, "file bridge connection is busy"}
var bridgeConfigUnavailable = bridgeFailure{56004, "file bridge configuration is unavailable"}

func validWorkspaceName(name string) bool {
	return name != "" && name == strings.TrimSpace(name) && utf8.ValidString(name) && utf8.RuneCountInString(name) <= 128 && strings.IndexFunc(name, unicode.IsControl) < 0
}

func validBridgeID(id string) bool {
	return id != "" && len(id) <= 128 && utf8.ValidString(id) && strings.IndexFunc(id, unicode.IsControl) < 0
}

func sameOrBelow(path, dir string) bool {
	return path == dir || strings.HasPrefix(path, dir+string(filepath.Separator))
}

func allowedWorkspacePath(path, profile string) bool {
	home, err := os.UserHomeDir()
	if err != nil {
		return false
	}
	home, err = filepath.EvalSymlinks(home)
	if err != nil || path == "/" || path == home {
		return false
	}
	for _, protected := range []string{"/boot", "/dev", "/etc", "/proc", "/sys", "/bin", "/sbin", "/usr/bin", "/usr/sbin", profile} {
		if sameOrBelow(path, protected) {
			return false
		}
	}
	for part := range strings.SplitSeq(path, "/") {
		part = strings.ToLower(strings.TrimRight(part, " ."))
		switch part {
		case ".aws", ".pki", ".ssh", ".kube", ".azure", ".gnupg", ".netrc", ".npmrc", "gcloud", "id_dsa", "id_rsa", ".docker", "cookies", "key4.db", ".mozilla", "chromium", "id_ecdsa", "id_ed25519", "login data", "credentials", "logins.json", "brave-browser", "google-chrome", "cookies.sqlite", ".git-credentials":
			return false
		}
		if strings.HasSuffix(part, ".pem") || strings.HasSuffix(part, ".key") {
			return false
		}
	}
	return true
}

var workspaceNotPermitted = bridgeFailure{46001, "workspace directory is not permitted"}

func workspaceDirectory(path, profile string) (string, os.FileInfo, error) {
	root, err := os.OpenRoot(path)
	if err != nil {
		return "", nil, bridgeFailure{46001, "workspace directory cannot be opened"}
	}
	defer root.Close()
	opened, err := root.Stat(".")
	if err != nil || !opened.IsDir() {
		return "", nil, bridgeFailure{46001, "workspace path is not a directory"}
	}
	physical, err := filepath.EvalSymlinks(path)
	if err != nil {
		return "", nil, bridgeFailure{46001, "workspace directory cannot be resolved"}
	}
	if !allowedWorkspacePath(physical, profile) {
		return "", nil, workspaceNotPermitted
	}
	current, err := os.Stat(physical)
	if err != nil || !os.SameFile(opened, current) {
		return "", nil, bridgeFailure{46001, "workspace directory changed during validation"}
	}
	return physical, current, nil
}

// Each mutation reloads under a directory lock shared across service processes. Atomic
// replacement preserves a complete revision for readers after a crash.
func (b *fileBridgeState) workspaceTransaction(profile string, mutate bool, apply func(*workspaceRegistry) (bool, error)) error {
	return editProfileFile(profile, "file_bridge.json", mutate, func(f *os.File, err error) ([]byte, error) {
		var reg workspaceRegistry
		var priorEntries []registration
		if err == nil {
			reg, err = b.readRegistry(f)
			if err != nil {
				return nil, bridgeConfigUnavailable
			}
			if mutate {
				priorEntries = reg.Entries
				reg.Entries = slices.Clone(reg.Entries)
				reg.Devices = slices.Clone(reg.Devices)
			}
		} else if os.IsNotExist(err) {
			reg.Schema = 2
			reg.PCVersion = versionString()
			reg.Entries = []registration{}
			reg.Devices = []bridgeBinding{}
		} else {
			return nil, bridgeConfigUnavailable
		}
		changed, err := apply(&reg)
		if err != nil || !changed {
			return nil, err
		}
		// Recording the verified device identity alone doesn't change the workspace revision.
		if !slices.Equal(priorEntries, reg.Entries) {
			if reg.Sequence == math.MaxInt64 {
				return nil, errors.New("workspace revision exhausted")
			}
			reg.Sequence++
		}
		if !reg.valid() {
			return nil, invalidBridgeConfig
		}
		raw, err := json.Marshal(reg)
		if err != nil || len(raw) > 16<<20 {
			return nil, invalidBridgeConfig
		}
		return raw, nil
	}, openPreviousRegistry)
}

// Keep both older Linux layouts readable without following a redirected directory.
func openPreviousRegistry(profile *os.File) (*os.File, error) {
	const flags = syscall.O_RDONLY | syscall.O_CLOEXEC | syscall.O_NOFOLLOW
	dir, err := syscall.Openat(int(profile.Fd()), "file-bridge", flags|syscall.O_DIRECTORY, 0)
	if err != nil {
		return nil, err
	}
	defer syscall.Close(dir)
	for _, name := range []string{"config.json", "workspaces.json"} {
		fd, err := syscall.Openat(dir, name, flags|syscall.O_NONBLOCK, 0)
		if err == nil {
			return os.NewFile(uintptr(fd), name), nil
		}
		if !os.IsNotExist(err) {
			return nil, err
		}
	}
	return nil, os.ErrNotExist
}

// Pin the directory for the entire read/modify/replace, including across a service restart.
func editProfileFile(dir, file string, mutate bool, edit func(*os.File, error) ([]byte, error), previous ...func(*os.File) (*os.File, error)) error {
	var how int
	if mutate {
		how = syscall.LOCK_EX
	}
	return editProfileFileWithLock(dir, file, how, edit, previous...)
}

func editProfileFileWithLock(dir, file string, how int, edit func(*os.File, error) ([]byte, error), previous ...func(*os.File) (*os.File, error)) error {
	if how != 0 {
		if err := os.MkdirAll(dir, 0700); err != nil {
			return err
		}
	}
	lock, err := os.OpenFile(dir, syscall.O_DIRECTORY|syscall.O_NOFOLLOW, 0)
	if how == 0 && os.IsNotExist(err) {
		_, err = edit(nil, os.ErrNotExist)
		return err
	}
	if err != nil {
		return err
	}
	defer lock.Close()
	if how != 0 {
		if err = syscall.Flock(int(lock.Fd()), how); err != nil {
			return err
		}
	}
	// Keep all config operations anchored to the directory we actually locked.
	root, err := os.OpenRoot(fmt.Sprintf("/proc/self/fd/%d", lock.Fd()))
	if err != nil {
		return err
	}
	defer root.Close()
	f, err := root.OpenFile(file, syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
	// Publish edits at the current filename and keep the old registry as a backup.
	if os.IsNotExist(err) && len(previous) != 0 {
		f, err = previous[0](lock)
	}
	if f != nil {
		defer f.Close()
	}
	raw, err := edit(f, err)
	if err != nil || raw == nil {
		return err
	}
	tmp := "." + file + "-" + rand.Text()
	out, err := root.OpenFile(tmp, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		return err
	}
	defer root.Remove(tmp)
	_, err = out.Write(raw)
	if err == nil {
		err = out.Sync()
	}
	if err = errors.Join(err, out.Close()); err != nil {
		return err
	}
	if err = root.Rename(tmp, file); err != nil {
		return err
	}
	return lock.Sync()
}

func (b *fileBridgeState) configSnapshot() (workspaceRegistry, error) {
	profile, err := workspaceProfile()
	if err != nil {
		return workspaceRegistry{}, err
	}
	var snapshot workspaceRegistry
	err = b.workspaceTransaction(profile, false, func(reg *workspaceRegistry) (bool, error) {
		snapshot = *reg
		return false, nil
	})
	return snapshot, err
}

func (b *fileBridgeState) status() map[string]any {
	snapshot, err := b.configSnapshot()
	configState := "valid"
	var lastError any
	b.mu.Lock()
	connection := "idle"
	peerStatus := "unknown"
	active := b.attempt.Load()
	if active != nil || b.lastConnectionError != nil {
		peerStatus = "pending"
	}
	if active != nil {
		connection = "connecting"
	}
	if b.lastConnectionError != nil {
		lastError = b.lastConnectionError
	}
	if err != nil {
		configState = "error"
		if b.errorAt == "" {
			b.errorAt = time.Now().UTC().Format(time.RFC3339Nano)
		}
		lastError = map[string]any{"source": "pc", "stage": "config", "error_code": 56001,
			"msg": "file bridge configuration could not be loaded; repair the existing private configuration", "occurred_at": b.errorAt}
	} else {
		b.errorAt = ""
	}
	warnings := []any{}
	if at := b.audit.warning(); at != "" {
		warnings = append(warnings, map[string]any{"source": "pc", "stage": "audit", "error_code": 56004,
			"msg": "file bridge audit storage is degraded", "occurred_at": at})
	}
	if slices.ContainsFunc(snapshot.Entries, func(e registration) bool { return e.NeedsConfirmation }) {
		if b.confirmationAt == "" {
			b.confirmationAt = time.Now().UTC().Format(time.RFC3339Nano)
		}
		warnings = append(warnings, map[string]any{"source": "pc", "stage": "config", "error_code": 46003,
			"msg": "unmapped legacy workspace is retained but not authorized; explicitly re-enable it for a confirmed target or remove and add it", "occurred_at": b.confirmationAt})
	} else {
		b.confirmationAt = ""
	}
	defer b.mu.Unlock()
	result := map[string]any{
		"schema_version": 3, "runtime_id": b.runtimeID, "ready": false, "listen_address": nil,
		"local": map[string]any{
			"connection": map[string]string{"state": connection, "admission": "closed", "ssh_state": "disconnected"},
			"config": map[string]any{
				"state":     configState,
				"revision":  map[string]any{"pc_service_version": cmp.Or(snapshot.PCVersion, versionString()), "box_service_version": snapshot.BoxVersion, "sequence": snapshot.Sequence},
				"ack_state": "pending", "acked_sequence": nil,
				"ack_retry": map[string]any{"used": 0, "max": 5, "next_retry_at": nil},
			},
		},
		"peer":        map[string]any{"observation": "unknown", "observed_at": nil, "runtime_id": nil, "status_seq": nil, "report": nil},
		"peer_status": peerStatus, "last_error": lastError, "warnings": warnings,
	}
	if active != nil && active.mount != nil {
		m := active.mount
		if m.listen != "" {
			result["listen_address"] = m.listen
		}
		observed := "fresh"
		if time.Since(m.observed) > 15*time.Second {
			observed = "stale"
		}
		result["peer"] = map[string]any{"observation": observed, "observed_at": m.observed.Format(time.RFC3339Nano), "runtime_id": m.runtime, "status_seq": m.statusSeq, "report": m.report}
		local := result["local"].(map[string]any)
		conn := local["connection"].(map[string]string)
		conn["admission"] = "open"
		if m.ssh {
			conn["ssh_state"] = "connected"
		}
		if active.connected && m.recoverUntil.IsZero() {
			conn["state"] = "connected"
			result["peer_status"] = "confirmed"
		}
		if m.revision.PCVersion != "" {
			conf := local["config"].(map[string]any)
			conf["revision"] = m.revision
			retry := conf["ack_retry"].(map[string]any)
			retry["used"] = m.retries
			if !m.nextRetry.IsZero() {
				retry["next_retry_at"] = m.nextRetry.UTC().Format(time.RFC3339Nano)
			}
			if m.acked && m.revision.Sequence == snapshot.Sequence {
				conf["ack_state"] = "confirmed"
				conf["acked_sequence"] = m.revision.Sequence
				result["ready"] = m.ready && err == nil && observed == "fresh"
			}
		}
	}
	return result
}

func bridgeRequestBody(r *http.Request) ([]byte, error) {
	raw, err := io.ReadAll(io.LimitReader(r.Body, maxBody+1))
	if err != nil || len(raw) > maxBody || !utf8.Valid(raw) {
		return nil, invalidBridgeJSON
	}
	if r.Method != http.MethodPost {
		if len(raw) != 0 {
			return nil, invalidWorkspace
		}
		return nil, nil
	}
	raw = bytes.Trim(raw, " \t\r\n")
	if len(raw) == 0 || raw[0] != '{' || !json.Valid(raw) {
		return nil, invalidBridgeJSON
	}
	return raw, nil
}

func (s *state) registerWorkspaces(mux *http.ServeMux, port int) {
	handle := func(w http.ResponseWriter, r *http.Request) { s.manageWorkspace(w, r, port) }
	for _, op := range []string{"GET /file_bridge/workspaces", "DELETE /file_bridge/workspaces", "POST /file_bridge/add_workspace", "POST /file_bridge/update_workspace", "POST /file_bridge/connect", "POST /file_bridge/disconnect"} {
		mux.HandleFunc(op, handle)
	}
	for _, path := range []string{"/file_bridge/workspaces", "/file_bridge/add_workspace", "/file_bridge/update_workspace", "/file_bridge/connect", "/file_bridge/disconnect"} {
		mux.HandleFunc("OPTIONS "+path, func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(http.StatusNoContent) })
	}
}

func (s *state) manageWorkspace(w http.ResponseWriter, r *http.Request, port int) {
	w.Header().Set("Cache-Control", "no-store")
	reply := map[string]any{"status": "ok", "error_code": 0, "msg": ""}
	err := s.workspaceOperation(r, reply, port)
	if err != nil {
		problem := bridgeFailure{56001, "workspace configuration unavailable"}
		errors.As(err, &problem)
		reply = map[string]any{"status": "error", "error_code": problem.code, "msg": problem.message}
		if problem == bridgeBusy {
			reply["reason"], reply["connection_state"] = "connection_busy", "connecting"
		}
		if problem == invalidBridgeJSON || problem == invalidDisconnect || problem == invalidConnect {
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusBadRequest)
		}
	}
	writeJSON(w, reply)
}

func (s *state) workspaceOperation(r *http.Request, reply map[string]any, port int) (result error) {
	scheme, key, ok := strings.Cut(r.Header.Get("Authorization"), " ")
	if !ok || len(r.Header.Values("Authorization")) != 1 || !strings.EqualFold(scheme, "Bearer") || key == "" || !utf8.ValidString(key) || strings.Contains(key, ",") || strings.IndexFunc(key, func(c rune) bool { return unicode.IsSpace(c) || unicode.IsControl(c) }) >= 0 {
		return bridgeFailure{46007, "Authorization must contain exactly one Bearer API key"}
	}
	raw, err := bridgeRequestBody(r)
	if err != nil {
		return err
	}
	disconnect := r.URL.Path == "/file_bridge/disconnect"
	active := s.bridge.attempt.Load()
	if !disconnect && active != nil && active.owner != sha256.Sum256([]byte(key)) {
		return bridgeOwnerMismatch
	}
	if disconnect || r.URL.Path == "/file_bridge/connect" {
		snapshot, err := s.bridge.configSnapshot()
		if err != nil {
			return bridgeConfigUnavailable
		}
		if len(bytes.TrimSpace(raw[1:len(raw)-1])) != 0 {
			if disconnect {
				return invalidDisconnect
			}
			return invalidConnect
		}
		if !disconnect {
			selected := s.current().Data.EffectiveDevice
			if selected == nil || !selected.Reachable || selected.DeviceID == "" {
				return missingDevice
			}
			if err := snapshot.checkDiscoveryID(selected.DeviceID); err != nil {
				return err
			}
			err := s.connectBridge(r.Context(), *selected, port, key)
			if errors.Is(err, context.Canceled) || errors.Is(err, context.DeadlineExceeded) {
				return bridgeFailure{56003, "connection result wait was canceled; inspect file bridge status"}
			}
			if err == nil {
				reply["connection_state"] = "connected"
				reply["peer_status"] = "confirmed"
			}
			return err
		}
		if active != nil {
			if err := s.bridge.disconnectBridge(r.Context(), active, key); err != nil {
				return err
			}
			reply["connection_state"], reply["peer_status"] = "disconnecting", "confirmed"
			return nil
		}
		reply["connection_state"], reply["peer_status"] = "idle", "unknown"
		return nil
	}
	add := r.URL.Path == "/file_bridge/add_workspace"
	update := r.URL.Path == "/file_bridge/update_workspace"
	var fields bridgeFields
	if add || update {
		fields = decodeBridgeObject(raw)
	}
	id, _ := fields["workspace_id"].(string)
	if r.Method == http.MethodDelete {
		id = r.URL.Query().Get("workspace_id")
	}
	if r.Method != http.MethodGet {
		defer func() {
			if errors.Is(result, bridgeConfigUnavailable) {
				return
			}
			if add && result != nil {
				id = ""
			}
			s.bridge.audit.record(strings.TrimPrefix(r.URL.Path, "/file_bridge/"), id, key, result)
		}()
	}
	if add || update {
		if fields == nil {
			return invalidWorkspace
		}
		invalidUpdate := bridgeFailure{46001, "update fields are missing or unknown"}
		if update && len(fields) < 2 {
			return invalidUpdate
		}
		for field := range fields {
			if field == "name" || field == "mode" || add && field == "local_path" ||
				update && (field == "workspace_id" || field == "enabled") {
				continue
			}
			if update {
				return invalidUpdate
			}
			return bridgeFailure{46001, "unknown workspace field"}
		}
	}
	if update && !validBridgeID(id) {
		return bridgeFailure{46001, "required field is missing or invalid"}
	}
	if r.Method == "DELETE" {
		params := r.URL.Query()
		if len(params) != 1 || len(params["workspace_id"]) != 1 || !validBridgeID(params.Get("workspace_id")) {
			return invalidWorkspace
		}
	} else if r.URL.RawQuery != "" {
		return invalidWorkspace
	}
	name, named := fields["name"]
	label, isString := name.(string)
	if add && !isString {
		return bridgeFailure{46001, "workspace name is required"}
	}
	label = strings.TrimSpace(label)
	if named && !validWorkspaceName(label) {
		return bridgeFailure{46001, "invalid workspace name"}
	}
	mode, _ := fields["mode"].(string)
	if _, supplied := fields["mode"]; (add || supplied) && mode != "ro" && mode != "rw" {
		return bridgeFailure{46001, "invalid workspace mode"}
	}
	enabled, isBool := fields["enabled"].(bool)
	if _, supplied := fields["enabled"]; supplied && !isBool {
		return bridgeFailure{46001, "enabled must be a boolean"}
	}
	path, _ := fields["local_path"].(string)
	if add && (!filepath.IsAbs(path) || strings.ContainsRune(path, 0)) {
		return bridgeFailure{46001, "native absolute directory path is required"}
	}
	profile, err := workspaceProfile()
	if err != nil {
		return err
	}
	var device string
	if add || update && enabled {
		selected := s.current().Data.EffectiveDevice
		if selected != nil && selected.Reachable {
			device = selected.DeviceID
		}
		if add && device == "" {
			return missingDevice
		}
	}
	return s.bridge.workspaceTransaction(profile, r.Method != "GET", func(reg *workspaceRegistry) (bool, error) {
		if r.Method == "GET" {
			items := make([]workspace, len(reg.Entries))
			for i, entry := range reg.Entries {
				items[i] = entry.workspace
			}
			reply["items"], reply["count"] = items, len(items)
			return false, nil
		}
		if add {
			if err := reg.checkDiscoveryID(device); err != nil {
				return false, err
			}
			physical, info, err := workspaceDirectory(path, profile)
			if err != nil {
				return false, err
			}
			ids := reg.deviceAliases()
			device = cmp.Or(ids[device], device)
			for _, entry := range reg.Entries {
				if cmp.Or(ids[entry.Device], entry.Device) == device {
					other, _ := os.Stat(entry.Path)
					if entry.Path == physical || os.SameFile(other, info) {
						return false, bridgeFailure{46005, "workspace directory is already registered"}
					}
				}
			}
			id = "ws_" + uuid.NewString()
			entry := workspace{ID: id, Name: label, Path: physical, Virtual: "/" + id, Mode: mode, Enabled: true}
			reg.Entries = append(reg.Entries, registration{workspace: entry, Device: device})
			reply["workspace"] = entry
			return true, nil
		}
		i := slices.IndexFunc(reg.Entries, func(entry registration) bool { return entry.ID == id })
		if r.Method == "DELETE" {
			reply["workspace_id"] = id
			if i < 0 {
				return false, nil
			}
			reg.Entries = slices.Delete(reg.Entries, i, i+1)
			return true, nil
		}
		if i < 0 {
			return false, bridgeFailure{46006, "workspace does not exist"}
		}
		entry := &reg.Entries[i]
		old := *entry
		if enabled {
			if device == "" {
				return false, missingDevice
			}
			if err := reg.checkDiscoveryID(device); err != nil {
				return false, err
			}
			ids := reg.deviceAliases()
			if cmp.Or(ids[entry.Device], entry.Device) != cmp.Or(ids[device], device) {
				return false, bridgeFailure{46003, "workspace belongs to a different device"}
			}
			if !entry.Enabled || entry.NeedsConfirmation {
				physical, _, err := workspaceDirectory(entry.Path, profile)
				if err != nil || physical != entry.Path {
					return false, workspaceNotPermitted
				}
			}
			entry.NeedsConfirmation = false
		}
		if fields["name"] != nil {
			entry.Name = label
		}
		if fields["mode"] != nil {
			entry.Mode = mode
		}
		if fields["enabled"] != nil {
			entry.Enabled = enabled
		}
		reply["workspace"] = entry.workspace
		return old != *entry, nil
	})
}
