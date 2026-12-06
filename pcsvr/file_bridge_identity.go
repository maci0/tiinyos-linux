package main

import (
	"bytes"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/x509"
	"encoding/pem"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"

	"golang.org/x/sys/unix"
)

var bridgeIdentityUnavailable = bridgeFailure{56002, "persistent SSH identity is unavailable"}

func (b *fileBridgeState) prepareIdentity() error {
	b.mu.Lock()
	defer b.mu.Unlock()
	if b.hostKey != nil {
		return nil
	}
	profile, err := workspaceProfile()
	if err != nil {
		return err
	}
	key, err := loadBridgeIdentity(filepath.Join(profile, "file-bridge"))
	if err != nil {
		return err
	}
	b.hostKey = key
	return nil
}

// Open each directory relative to its verified parent. Only a root-owned sticky
// ancestor (such as /tmp) may grant another user write access.
func openBridgeKeyDirectory(path string) (*os.File, error) {
	path, err := filepath.Abs(path)
	if err != nil {
		return nil, err
	}
	parent, err := os.Open("/")
	if err != nil {
		return nil, err
	}
	parts := strings.Split(strings.TrimPrefix(path, "/"), "/")
	for i, part := range parts {
		pfd := int(parent.Fd())
		const flags = unix.O_RDONLY | unix.O_DIRECTORY | unix.O_NOFOLLOW | unix.O_CLOEXEC
		fd, openErr := unix.Openat(pfd, part, flags, 0)
		if errors.Is(openErr, unix.ENOENT) {
			if err := unix.Mkdirat(pfd, part, 0700); err == nil || errors.Is(err, unix.EEXIST) {
				fd, openErr = unix.Openat(pfd, part, flags, 0)
			}
		}
		parent.Close()
		if openErr != nil {
			return nil, openErr
		}
		parent = os.NewFile(uintptr(fd), part)
		var stat unix.Stat_t
		if err := unix.Fstat(fd, &stat); err != nil {
			parent.Close()
			return nil, err
		}
		stickyAncestor := i < len(parts)-1 && stat.Uid == 0 && stat.Mode&unix.S_ISVTX != 0
		if stat.Uid != 0 && stat.Uid != uint32(os.Geteuid()) {
			parent.Close()
			return nil, fmt.Errorf("%w: directory %q has untrusted owner UID %d", bridgeIdentityUnavailable, "/"+strings.Join(parts[:i+1], "/"), stat.Uid)
		}
		if stat.Mode&0022 != 0 && !stickyAncestor {
			parent.Close()
			return nil, fmt.Errorf("%w: directory %q allows group or other write access (mode %04o)", bridgeIdentityUnavailable, "/"+strings.Join(parts[:i+1], "/"), stat.Mode&07777)
		}
	}
	return parent, nil
}

func readBridgeIdentity(dir int) (ed25519.PrivateKey, error) {
	fd, err := unix.Openat(dir, "host.pem", unix.O_RDONLY|unix.O_NOFOLLOW|unix.O_CLOEXEC|unix.O_NONBLOCK, 0)
	if err != nil {
		return nil, err
	}
	f := os.NewFile(uintptr(fd), "host.pem")
	defer f.Close()
	var st unix.Stat_t
	if err := unix.Fstat(fd, &st); err != nil {
		return nil, err
	}
	const limit = 16 << 10
	if st.Mode != unix.S_IFREG|0600 || st.Uid != uint32(os.Geteuid()) || st.Nlink != 1 || st.Size > limit {
		return nil, bridgeIdentityUnavailable
	}
	data, err := io.ReadAll(io.LimitReader(f, limit+1))
	if err != nil || len(data) > limit {
		return nil, bridgeIdentityUnavailable
	}
	data = bytes.TrimSpace(data)
	const begin = "-----BEGIN PRIVATE KEY-----"
	block, rest := pem.Decode(data)
	if !bytes.HasPrefix(data, []byte(begin)) || bytes.Count(data, []byte("-----BEGIN ")) != 1 ||
		block == nil || block.Type != "PRIVATE KEY" || len(block.Headers) != 0 || len(bytes.TrimSpace(rest)) != 0 {
		return nil, bridgeIdentityUnavailable
	}
	value, err := x509.ParsePKCS8PrivateKey(block.Bytes)
	key, ok := value.(ed25519.PrivateKey)
	if err != nil || !ok {
		return nil, bridgeIdentityUnavailable
	}
	return key, nil
}

func loadBridgeIdentity(path string) (ed25519.PrivateKey, error) {
	dir, err := openBridgeKeyDirectory(path)
	if err != nil {
		return nil, err
	}
	defer dir.Close()
	dfd := int(dir.Fd())
	if key, err := readBridgeIdentity(dfd); !errors.Is(err, unix.ENOENT) {
		return key, err
	}
	_, key, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		return nil, err
	}
	der, err := x509.MarshalPKCS8PrivateKey(key)
	if err != nil {
		return nil, err
	}
	tmp := ".host-" + rand.Text()
	fd, err := unix.Openat(dfd, tmp, unix.O_CREAT|unix.O_EXCL|unix.O_WRONLY|unix.O_CLOEXEC, 0600)
	if err != nil {
		return nil, err
	}
	defer unix.Unlinkat(dfd, tmp, 0)
	f := os.NewFile(uintptr(fd), tmp)
	if err = f.Chmod(0600); err == nil {
		err = pem.Encode(f, &pem.Block{Type: "PRIVATE KEY", Bytes: der})
	}
	if err == nil {
		err = f.Sync()
	}
	if err = errors.Join(err, f.Close()); err != nil {
		return nil, err
	}
	// Concurrent service starts must agree on the same fully written key.
	err = unix.Renameat2(dfd, tmp, dfd, "host.pem", unix.RENAME_NOREPLACE)
	if errors.Is(err, unix.EEXIST) {
		return readBridgeIdentity(dfd)
	}
	if err != nil {
		return nil, err
	}
	return key, dir.Sync()
}
