package main

import (
	"archive/zip"
	"bytes"
	_ "embed"
	"errors"
	"hash/crc32"
	"io"
	"io/fs"
	"os"
	"path/filepath"
)

// extractPayload writes over the previous tree. A file whose content is
// unchanged is left alone, a changed one is replaced by rename (a
// running pcsvr cannot be written in place), and a file the payload no
// longer has is removed.
//
// payload.zip is produced by pack/build.sh. It holds this project's
// linux/ files and the pinned 7-Zip, never Tiiny's app or Electron.
//
//go:embed payload.zip
var payload []byte

func extractPayload(root *os.Root, current bool) error {
	reader, err := zip.NewReader(bytes.NewReader(payload), int64(len(payload)))
	if err != nil {
		return err
	}
	want := map[string]bool{".payload": true}
	for _, file := range reader.File {
		target := filepath.Clean(file.Name)
		if !filepath.IsLocal(target) {
			return errors.New("payload path escapes the unpack directory")
		}
		want[target] = true
		if file.FileInfo().IsDir() {
			if err := root.MkdirAll(target, 0o755); err != nil {
				return err
			}
			continue
		}
		if matchesPayloadFile(root, target, file, current) {
			continue
		}
		if err := root.MkdirAll(filepath.Dir(target), 0o755); err != nil {
			return err
		}
		if err := replacePayloadFile(root, target, file); err != nil {
			return err
		}
	}
	if current {
		return nil
	}
	return fs.WalkDir(root.FS(), ".", func(path string, entry fs.DirEntry, err error) error {
		if err != nil || entry.IsDir() || want[path] {
			return err
		}
		return root.Remove(path)
	})
}

func replacePayloadFile(root *os.Root, target string, file *zip.File) error {
	in, err := file.Open()
	if err != nil {
		return err
	}
	defer in.Close()
	mode := fs.FileMode(0o644)
	if file.Mode()&0o111 != 0 {
		mode = 0o755
	}
	// Discard an interrupted write so its old mode cannot carry into the new file.
	temp := target + ".part"
	if err := root.Remove(temp); err != nil && !os.IsNotExist(err) {
		return err
	}
	out, err := root.OpenFile(temp, os.O_CREATE|os.O_EXCL|os.O_WRONLY, mode)
	if err != nil {
		return err
	}
	defer root.Remove(temp)
	_, copyErr := io.Copy(out, in)
	if err := errors.Join(copyErr, out.Close()); err != nil {
		return err
	}
	return root.Rename(temp, target)
}

// On a version change, compare bytes before retaining an existing inode and its capabilities.
func matchesPayloadFile(root *os.Root, target string, file *zip.File, current bool) bool {
	info, err := root.Lstat(target)
	if err != nil || !info.Mode().IsRegular() || info.Mode()&0o400 == 0 || uint64(info.Size()) != file.UncompressedSize64 {
		return false
	}
	if file.Mode()&0o111 != 0 {
		if info.Mode()&0o100 == 0 {
			return false
		}
	} else if info.Mode()&0o111 != 0 {
		return false
	}
	if current {
		return true
	}
	data, err := root.ReadFile(target)
	return err == nil && crc32.ChecksumIEEE(data) == file.CRC32
}
