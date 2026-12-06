package main

import (
	"bytes"
	"cmp"
	"context"
	"encoding/json"
	"errors"
	"io"
	"io/fs"
	"math"
	"os"
	"path"
	"strconv"
	"strings"
	"sync/atomic"
	"syscall"
	"time"

	"github.com/pkg/sftp"
	"golang.org/x/sys/unix"
)

// Each channel sees only the selected device's registrations.
type bridgeFiles struct {
	ctx                        context.Context
	boxVersion                 *atomic.Pointer[string]
	bridge                     *fileBridgeState
	device, sessionID, profile string
	uid, gid                   uint32
}

func (v *bridgeFiles) snapshot() (workspaceRegistry, error) {
	if v.ctx.Err() != nil {
		return workspaceRegistry{}, unix.EACCES
	}
	reg, err := v.bridge.configSnapshot()
	if err != nil || v.ctx.Err() != nil {
		return workspaceRegistry{}, unix.EACCES
	}
	// The authenticated box can read its saved manifest while starting the event channel.
	if ver := v.boxVersion.Load(); ver != nil && (reg.BoxVersion != *ver || reg.PCVersion != versionString()) {
		return workspaceRegistry{}, unix.EACCES
	}
	return reg, nil
}

func (v *bridgeFiles) manifest(reg workspaceRegistry) workspaceDocument {
	views, _ := reg.deviceWorkspaces()
	items := views[v.device]
	if items == nil {
		items = []bridgeWorkspace{}
	}
	return workspaceDocument{Schema: 1, Revision: reg.bridgeRevision, Workspaces: items}
}
func (v *bridgeFiles) resolve(name string, write bool) (registration, string, error) {
	reg, err := v.snapshot()
	if err != nil {
		return registration{}, "", unix.EACCES
	}
	id, rel, _ := strings.Cut(strings.TrimPrefix(name, "/"), "/")
	if rel == "" {
		rel = "."
	}
	if !fs.ValidPath(rel) {
		return registration{}, "", unix.EACCES
	}
	aliases := reg.deviceAliases()
	for _, w := range reg.Entries {
		if w.ID != id || cmp.Or(aliases[w.Device], w.Device) != v.device || w.NeedsConfirmation || !w.Enabled {
			continue
		}
		if write && w.Mode != "rw" || !allowedWorkspacePath(path.Clean(w.Path), v.profile) || !allowedWorkspacePath(path.Join(w.Path, rel), v.profile) {
			return registration{}, "", unix.EACCES
		}
		return w, rel, nil
	}
	return registration{}, "", fs.ErrNotExist
}
func openShared(w registration, rel string, flags int, mode uint64) (*os.File, error) {
	root, err := unix.Openat2(unix.AT_FDCWD, w.Path, &unix.OpenHow{Flags: unix.O_PATH | unix.O_DIRECTORY | unix.O_CLOEXEC, Resolve: unix.RESOLVE_NO_SYMLINKS})
	if err != nil {
		return nil, unix.EACCES
	}
	defer unix.Close(root)
	if flags&unix.O_PATH == 0 {
		flags |= unix.O_NONBLOCK
	}
	fd, err := unix.Openat2(root, rel, &unix.OpenHow{Flags: uint64(flags | unix.O_CLOEXEC), Mode: mode, Resolve: unix.RESOLVE_BENEATH | unix.RESOLVE_NO_SYMLINKS | unix.RESOLVE_NO_XDEV})
	if err != nil {
		return nil, err
	}
	return os.NewFile(uintptr(fd), path.Base(path.Join(w.Virtual, rel))), nil
}
func visibleBridgeInfo(info fs.FileInfo) bool {
	if info.IsDir() {
		return true
	}
	stat, ok := info.Sys().(*syscall.Stat_t)
	return info.Mode().IsRegular() && ok && stat.Nlink == 1
}

type bridgeHandle struct {
	file       *os.File
	view       *bridgeFiles
	name       string
	entry      registration
	appendMode bool
}

func (h *bridgeHandle) check(write bool) error {
	current, rel, err := h.view.resolve(h.name, write)
	if err != nil || current.Path != h.entry.Path || current.ID != h.entry.ID {
		return unix.EACCES
	}
	fi, err := h.file.Stat()
	if err != nil || !visibleBridgeInfo(fi) {
		return unix.EACCES
	}
	meta, err := openShared(current, rel, unix.O_PATH, 0)
	if err != nil {
		return unix.EACCES
	}
	defer meta.Close()
	now, err := meta.Stat()
	if err != nil || !os.SameFile(fi, now) {
		return unix.EACCES
	}
	return nil
}
func (h *bridgeHandle) Close() error { return h.file.Close() }
func (h *bridgeHandle) ReadAt(buf []byte, off int64) (n int, err error) {
	start := time.Now()
	defer func() { h.view.logFile("read", h.name, start, n, err) }()
	if err := h.check(false); err != nil {
		return 0, err
	}
	return h.file.ReadAt(buf, off)
}
func (h *bridgeHandle) WriteAt(buf []byte, off int64) (n int, err error) {
	start := time.Now()
	defer func() { h.view.logFile("write", h.name, start, n, err) }()
	if err := h.check(true); err != nil {
		return 0, err
	}
	if h.appendMode {
		return h.file.Write(buf)
	}
	return h.file.WriteAt(buf, off)
}

const bridgeManifestPath = "/.file_bridge/manifest.json"

type manifestReader struct {
	*bytes.Reader
	view *bridgeFiles
}

func (m manifestReader) ReadAt(b []byte, off int64) (int, error) {
	start := time.Now()
	n, err := m.Reader.ReadAt(b, off)
	m.view.logFile("read", bridgeManifestPath, start, n, err)
	return n, err
}
func (v *bridgeFiles) Fileread(r *sftp.Request) (reader io.ReaderAt, err error) {
	start := time.Now()
	defer func() { v.logFile("open", r.Filepath, start, -1, err) }()
	if r.Filepath == bridgeManifestPath {
		reg, err := v.snapshot()
		if err != nil {
			return nil, unix.EACCES
		}
		data, err := json.Marshal(v.manifest(reg))
		return manifestReader{bytes.NewReader(data), v}, err
	}
	return v.open(r, false)
}
func (v *bridgeFiles) Filewrite(r *sftp.Request) (io.WriterAt, error) { return v.OpenFile(r) }
func (v *bridgeFiles) OpenFile(r *sftp.Request) (handle sftp.WriterAtReaderAt, err error) {
	start := time.Now()
	defer func() { v.logFile("open", r.Filepath, start, -1, err) }()
	return v.open(r, true)
}
func (v *bridgeFiles) open(r *sftp.Request, write bool) (*bridgeHandle, error) {
	w, rel, err := v.resolve(r.Filepath, write)
	if err != nil {
		return nil, err
	}
	pflags := r.Pflags()
	flags := unix.O_RDONLY
	var mode uint64
	if write {
		flags = unix.O_WRONLY
		if pflags.Read {
			flags = unix.O_RDWR
		}
		if pflags.Creat {
			flags |= unix.O_CREAT
			mode = 0600
		}
		if pflags.Excl {
			flags |= unix.O_EXCL
		}
		if pflags.Append {
			flags |= unix.O_APPEND
		}
	}
	// Inspect the inode without opening a device or truncating a hard link.
	meta, err := openShared(w, rel, unix.O_PATH, 0)
	if err == nil {
		fi, e := meta.Stat()
		if e != nil || !fi.Mode().IsRegular() || !visibleBridgeInfo(fi) {
			meta.Close()
			return nil, unix.EACCES
		}
		defer meta.Close()
		if flags&unix.O_EXCL != 0 {
			return nil, fs.ErrExist
		}
		// The descriptor pins the checked inode across renames.
		flags &^= unix.O_CREAT
		mode = 0
		fd, e := unix.Open("/proc/self/fd/"+strconv.Itoa(int(meta.Fd())), flags|unix.O_CLOEXEC|unix.O_NONBLOCK, 0)
		if e != nil {
			return nil, e
		}
		meta = os.NewFile(uintptr(fd), path.Base(rel))
	} else {
		if !errors.Is(err, unix.ENOENT) || !write || !pflags.Creat {
			return nil, err
		}
		meta, err = openShared(w, rel, flags|unix.O_EXCL, mode)
		if err != nil {
			return nil, err
		}
	}
	h := &bridgeHandle{meta, v, r.Filepath, w, write && pflags.Append}
	if err = h.check(write); err == nil && write && pflags.Trunc {
		err = meta.Truncate(0)
	}
	if err != nil {
		meta.Close()
		return nil, err
	}
	return h, nil
}

type bridgeInfo struct {
	name string
	size int64
	mode fs.FileMode
}

func (i bridgeInfo) Name() string       { return i.name }
func (i bridgeInfo) Size() int64        { return i.size }
func (i bridgeInfo) Mode() fs.FileMode  { return i.mode }
func (i bridgeInfo) ModTime() time.Time { return time.Unix(0, 0) }
func (i bridgeInfo) IsDir() bool        { return i.mode.IsDir() }
func (i bridgeInfo) Sys() any           { return nil }

type bridgeOwnerInfo struct {
	fs.FileInfo
	uid, gid uint32
	writable bool
}

func (i bridgeOwnerInfo) Mode() fs.FileMode {
	mode := i.FileInfo.Mode().Type() | 0444
	if i.IsDir() || i.FileInfo.Mode()&0111 != 0 {
		mode |= 0111
	}
	if i.writable {
		mode |= 0200
	}
	return mode
}
func (i bridgeOwnerInfo) Uid() uint32 { return i.uid }
func (i bridgeOwnerInfo) Gid() uint32 { return i.gid }
func (i bridgeOwnerInfo) Sys() any    { return nil }

type bridgeListing []fs.FileInfo

func (l bridgeListing) ListAt(dst []fs.FileInfo, off int64) (int, error) {
	if off < 0 {
		return 0, fs.ErrInvalid
	}
	if off >= int64(len(l)) {
		return 0, io.EOF
	}
	n := copy(dst, l[off:])
	if n < len(dst) {
		return n, io.EOF
	}
	return n, nil
}
func (v *bridgeFiles) Filelist(r *sftp.Request) (listing sftp.ListerAt, err error) {
	list := r.Method == "List"
	if list {
		start := time.Now()
		defer func() { v.logFile("unknown", r.Filepath, start, -1, err) }()
	}
	if !list && r.Method != "Stat" {
		return nil, unix.EACCES
	}
	switch r.Filepath {
	case "/", "/.file_bridge", bridgeManifestPath:
		reg, err := v.snapshot()
		if err != nil {
			return nil, unix.EACCES
		}
		doc := v.manifest(reg)
		dir := func(name string, writable bool) fs.FileInfo {
			return bridgeOwnerInfo{bridgeInfo{name: name, mode: fs.ModeDir | 0555}, v.uid, v.gid, writable}
		}
		manifestInfo := func() fs.FileInfo {
			data, _ := json.Marshal(doc)
			return bridgeOwnerInfo{bridgeInfo{"manifest.json", int64(len(data)), 0444}, v.uid, v.gid, false}
		}
		if r.Filepath == bridgeManifestPath {
			if list {
				return nil, unix.ENOTDIR
			}
			return bridgeListing{manifestInfo()}, nil
		}
		if !list {
			return bridgeListing{dir(path.Base(r.Filepath), false)}, nil
		}
		if r.Filepath == "/.file_bridge" {
			return bridgeListing{manifestInfo()}, nil
		}
		items := bridgeListing{dir(".file_bridge", false)}
		for _, item := range doc.Workspaces {
			if item.Enabled {
				items = append(items, dir(item.ID, item.Mode == "rw"))
			}
		}
		return items, nil
	}
	w, rel, err := v.resolve(r.Filepath, false)
	if err != nil {
		return nil, err
	}
	flags := unix.O_PATH
	if list {
		flags = unix.O_DIRECTORY | unix.O_RDONLY
	}
	f, err := openShared(w, rel, flags, 0)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	fi, err := f.Stat()
	if err != nil || !visibleBridgeInfo(fi) {
		return nil, unix.EACCES
	}
	if !list {
		return bridgeListing{bridgeOwnerInfo{fi, v.uid, v.gid, w.Mode == "rw"}}, nil
	}
	var items bridgeListing
	for {
		names, err := f.Readdirnames(128)
		for _, name := range names {
			child := path.Join(rel, name)
			if !allowedWorkspacePath(path.Join(w.Path, child), v.profile) {
				continue
			}
			meta, e := openShared(w, child, unix.O_PATH, 0)
			if e != nil {
				continue
			}
			info, e := meta.Stat()
			meta.Close()
			if e == nil && visibleBridgeInfo(info) {
				items = append(items, bridgeOwnerInfo{info, v.uid, v.gid, w.Mode == "rw"})
			}
		}
		if err == io.EOF {
			return items, nil
		}
		if err != nil {
			return nil, err
		}
	}
}
func (v *bridgeFiles) Filecmd(r *sftp.Request) (err error) {
	start := time.Now()
	defer func() {
		op := strings.ToLower(r.Method)
		switch op {
		case "posixrename":
			op = "rename"
		case "mkdir", "rename", "rmdir", "remove", "setstat", "symlink", "link":
		default:
			op = "unknown"
		}
		v.logFile(op, r.Filepath, start, -1, err)
	}()
	w, rel, err := v.resolve(r.Filepath, true)
	if err != nil {
		return err
	}
	if rel == "." {
		return unix.EACCES
	}
	if r.Method == "Setstat" {
		return v.setAttributes(r)
	}
	if r.Method != "Mkdir" {
		meta, e := openShared(w, rel, unix.O_PATH, 0)
		if e != nil {
			return e
		}
		fi, e := meta.Stat()
		meta.Close()
		if e != nil || !visibleBridgeInfo(fi) || sameOrBelow(v.profile, path.Join(w.Path, rel)) {
			return unix.EACCES
		}
	}
	p, err := openShared(w, path.Dir(rel), unix.O_DIRECTORY|unix.O_PATH, 0)
	if err != nil {
		return err
	}
	defer p.Close()
	fd, name := int(p.Fd()), path.Base(rel)
	switch r.Method {
	case "Mkdir":
		return unix.Mkdirat(fd, name, 0700)
	case "Remove":
		return unix.Unlinkat(fd, name, 0)
	case "Rmdir":
		return unix.Unlinkat(fd, name, unix.AT_REMOVEDIR)
	case "Rename", "PosixRename":
		dest, to, e := v.resolve(r.Target, true)
		if e != nil || dest.ID != w.ID || to == "." || sameOrBelow(v.profile, path.Join(dest.Path, to)) {
			return unix.EACCES
		}
		d, e := openShared(w, path.Dir(to), unix.O_DIRECTORY|unix.O_PATH, 0)
		if e != nil {
			return e
		}
		defer d.Close()
		flags := uint(unix.RENAME_NOREPLACE)
		if r.Method == "PosixRename" {
			meta, err := openShared(dest, to, unix.O_PATH, 0)
			if err == nil {
				fi, e := meta.Stat()
				meta.Close()
				if e != nil || !visibleBridgeInfo(fi) {
					return unix.EACCES
				}
			} else if !errors.Is(err, unix.ENOENT) {
				return err
			}
			flags = 0
		}
		return unix.Renameat2(fd, name, int(d.Fd()), path.Base(to), flags)
	}
	return sftp.ErrSSHFxOpUnsupported
}

func (v *bridgeFiles) PosixRename(r *sftp.Request) error { return v.Filecmd(r) }

func (v *bridgeFiles) StatVFS(r *sftp.Request) (*sftp.StatVFS, error) {
	w, rel, err := v.resolve(r.Filepath, false)
	if err != nil {
		return nil, err
	}
	f, err := openShared(w, rel, unix.O_PATH, 0)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	fi, err := f.Stat()
	if err != nil || !visibleBridgeInfo(fi) {
		return nil, unix.EACCES
	}
	var stat unix.Statfs_t
	if err := unix.Fstatfs(int(f.Fd()), &stat); err != nil {
		return nil, err
	}
	flags := uint64(stat.Flags) & (unix.ST_RDONLY | unix.ST_NOSUID)
	if w.Mode == "ro" {
		flags |= unix.ST_RDONLY
	}
	return &sftp.StatVFS{Bsize: uint64(stat.Bsize), Frsize: uint64(stat.Frsize), Blocks: stat.Blocks, Bfree: stat.Bfree, Bavail: stat.Bavail, Files: stat.Files, Ffree: stat.Ffree, Favail: stat.Ffree, Flag: flags, Namemax: uint64(stat.Namelen)}, nil
}

func (v *bridgeFiles) setAttributes(r *sftp.Request) error {
	flags := r.AttrFlags()
	attr := r.Attributes()
	if attr == nil || r.Flags & ^uint32(15) != 0 || attr.Size > math.MaxInt64 {
		return fs.ErrInvalid
	}
	if flags.UidGid && (attr.UID != v.uid || attr.GID != v.gid) {
		return unix.EACCES
	}
	// SFTP attributes and open flags use different bitmaps.
	op := &sftp.Request{Filepath: r.Filepath}
	h, err := v.open(op, true)
	if err != nil {
		return err
	}
	defer h.Close()
	if flags.Size {
		if err = h.file.Truncate(int64(attr.Size)); err != nil {
			return err
		}
	}
	if flags.Permissions {
		if err = h.file.Chmod(fs.FileMode(attr.Mode & 0777)); err != nil {
			return err
		}
	}
	if flags.Acmodtime {
		return unix.UtimesNanoAt(int(h.file.Fd()), "", []unix.Timespec{{Sec: int64(attr.Atime)}, {Sec: int64(attr.Mtime)}}, unix.AT_EMPTY_PATH)
	}
	return nil
}
