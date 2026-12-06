package main

import (
	"bufio"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"time"

	"github.com/google/uuid"
	"github.com/pkg/sftp"
	"golang.org/x/sys/unix"
)

const auditFilename = "file_bridge.jsonl"

var auditArchive = regexp.MustCompile("^file_bridge\\.jsonl\\.archive-([0-9]{20})-[a-f0-9]{16}\\.jsonl$")
var auditIdentifier = regexp.MustCompile("^[A-Za-z0-9_.:-]{1,128}$")

type bridgeAudit struct {
	mu         sync.Mutex
	dropped    uint64
	degradedAt atomic.Pointer[string]
}

type auditEntry struct {
	Timestamp time.Time      `json:"timestamp"`
	Operation string         `json:"operation"`
	Fields    map[string]any `json:"fields"`
	Dropped   uint64         `json:"dropped_records,omitempty"`
}

func (a *bridgeAudit) maintain(ctx context.Context) {
	a.update(nil)
	ticker := time.NewTicker(time.Hour)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			a.update(nil)
		}
	}
}

func (a *bridgeAudit) record(operation, id, key string, err error) {
	var workspaceID any
	if id != "" {
		workspaceID = "[redacted]"
		if id != key && auditIdentifier.MatchString(id) {
			workspaceID = id
		}
	}
	code := 0
	if err != nil {
		problem := bridgeFailure{code: 56001}
		errors.As(err, &problem)
		code = problem.code
	}
	now := time.Now().UTC()
	a.update(&auditEntry{Timestamp: now, Operation: operation, Fields: map[string]any{
		"occurred_at": now, "request_id": uuid.NewString(), "source": "pc", "workspace_id": workspaceID, "error_code": code,
	}})
}

func (v *bridgeFiles) logFile(op, virtual string, start time.Time, count int, err error) {
	id, _, _ := strings.Cut(strings.TrimPrefix(virtual, "/"), "/")
	if !strings.HasPrefix(id, "ws_") || uuid.Validate(strings.TrimPrefix(id, "ws_")) != nil {
		id = ""
	}
	device := v.device
	if !auditIdentifier.MatchString(device) {
		device = "[redacted]"
	}
	code, result := 0, "success"
	switch {
	case err == nil || count > 0 && errors.Is(err, io.EOF):
	case errors.Is(err, io.EOF):
		code, result = 1, "[redacted]"
	case errors.Is(err, os.ErrNotExist):
		code, result = 2, "failure"
	case errors.Is(err, os.ErrPermission):
		code, result = 3, "denied"
	case errors.Is(err, sftp.ErrSSHFxOpUnsupported):
		code, result = 8, "failure"
	default:
		code, result = 4, "failure"
	}
	fields := map[string]any{"device_id": device, "session_id": v.sessionID, "workspace_id": id,
		"virtual_path_sha256": fmt.Sprintf("%x", sha256.Sum256([]byte(virtual))),
		"error_code":          code, "result": result, "duration_ms": time.Since(start).Milliseconds()}
	if count >= 0 {
		fields["bytes"] = count
	}
	v.bridge.audit.update(&auditEntry{Timestamp: time.Now().UTC(), Operation: op, Fields: fields})
}

func (a *bridgeAudit) warning() string {
	if at := a.degradedAt.Load(); at != nil {
		return *at
	}
	return ""
}

func (a *bridgeAudit) update(entry *auditEntry) {
	a.mu.Lock()
	defer a.mu.Unlock()
	var line []byte
	if entry != nil {
		entry.Dropped = a.dropped
		line, _ = json.Marshal(entry) // Fields are exclusively service-generated JSON scalars.
		line = append(line, '\n')
	}
	profile, err := workspaceProfile()
	if err == nil {
		err = writeBridgeAudit(filepath.Join(profile, "audit"), line, time.Now().UTC())
	}
	if err != nil {
		if a.degradedAt.Load() == nil {
			at := time.Now().UTC().Format(time.RFC3339Nano)
			a.degradedAt.Store(&at)
		}
		if entry != nil {
			a.dropped++
		}
		return
	}
	if entry != nil {
		a.dropped = 0
	}
	a.degradedAt.Store(nil)
}

func openAuditFile(dir int) (*os.File, os.FileInfo, error) {
	fd, err := unix.Openat(dir, auditFilename, unix.O_RDWR|unix.O_APPEND|unix.O_CREAT|unix.O_NOFOLLOW|unix.O_CLOEXEC|unix.O_NONBLOCK, 0600)
	if err != nil {
		return nil, nil, err
	}
	f := os.NewFile(uintptr(fd), auditFilename)
	st, err := f.Stat()
	if err == nil && !privateAuditFile(st) {
		err = os.ErrPermission
	}
	if err != nil {
		f.Close()
		return nil, nil, err
	}
	return f, st, nil
}

func privateAuditFile(st os.FileInfo) bool {
	sys := st.Sys().(*syscall.Stat_t)
	return st.Mode() == 0600 && sys.Nlink == 1 && sys.Uid == uint32(os.Geteuid())
}

func writeBridgeAudit(path string, line []byte, now time.Time) error {
	dir, err := openBridgeKeyDirectory(path)
	if err != nil {
		return err
	}
	defer dir.Close()
	info, err := dir.Stat()
	if err != nil {
		return err
	}
	if info.Mode() != os.ModeDir|0700 || info.Sys().(*syscall.Stat_t).Uid != uint32(os.Geteuid()) {
		return os.ErrPermission
	}
	dfd := int(dir.Fd())
	if err := unix.Flock(dfd, unix.LOCK_EX); err != nil {
		return err
	}
	f, st, err := openAuditFile(dfd)
	if err != nil {
		return err
	}
	defer func() {
		if f != nil {
			f.Close()
		}
	}()
	size := st.Size()
	if size > 0 {
		first, err := bufio.NewReaderSize(io.NewSectionReader(f, 0, 16<<10), 512).ReadBytes('\n')
		if err != nil && !errors.Is(err, io.EOF) {
			return err
		}
		var header struct{ Timestamp time.Time }
		start := st.ModTime()
		valid := err == nil && json.Unmarshal(first, &header) == nil && !header.Timestamp.IsZero() && !header.Timestamp.After(now)
		if valid {
			start = header.Timestamp
		}
		var last [1]byte
		if _, err = f.ReadAt(last[:], size-1); err != nil {
			return err
		}
		if !valid || last[0] != '\n' || size+int64(len(line)) > 8<<20 || now.Sub(start) >= time.Hour {
			var suffix [8]byte
			rand.Read(suffix[:])
			name := fmt.Sprintf("%s.archive-%020d-%x.jsonl", auditFilename, start.UnixNano(), suffix)
			if err := unix.Renameat2(dfd, auditFilename, dfd, name, unix.RENAME_NOREPLACE); err != nil {
				return err
			}
			f.Close()
			f, _, err = openAuditFile(dfd)
			if err != nil {
				return err
			}
			size = 0
		}
	}
	if err := pruneBridgeAudit(dir, size+int64(len(line)), now); err != nil {
		return err
	}
	if len(line) == 0 {
		return nil
	}
	if _, err := f.Write(line); err != nil {
		return err
	}
	return f.Sync()
}

func pruneBridgeAudit(dir *os.File, total int64, now time.Time) error {
	names, err := dir.Readdirnames(-1)
	if err != nil {
		return err
	}
	slices.Sort(names)
	for _, name := range slices.Backward(names) {
		m := auditArchive.FindStringSubmatch(name)
		if m == nil {
			continue
		}
		epoch, err := strconv.ParseInt(m[1], 10, 64)
		if err != nil {
			continue
		}
		var st unix.Stat_t
		dfd := int(dir.Fd())
		if err := unix.Fstatat(dfd, name, &st, unix.AT_SYMLINK_NOFOLLOW); err != nil {
			return err
		}
		if st.Mode != unix.S_IFREG|0600 || st.Uid != uint32(os.Geteuid()) || st.Nlink != 1 {
			continue
		}
		if now.Sub(time.Unix(0, epoch)) >= 7*24*time.Hour || total+st.Size > 64<<20 {
			if err := unix.Unlinkat(dfd, name, 0); err != nil {
				return err
			}
		} else {
			total += st.Size
		}
	}
	return nil
}
