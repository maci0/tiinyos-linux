package main

import (
	"errors"
	"fmt"
	goversion "go/version"
	"os"
	"path/filepath"
	"regexp"
	"syscall"
)

var desktopVersion = regexp.MustCompile(`^[0-9]+\.[0-9]+\.[0-9]+$`)

func selectDesktop(dir, action, target string) (string, error) {
	lock, err := os.Open(dir)
	if err != nil {
		return "", err
	}
	defer lock.Close()
	if err = syscall.Flock(int(lock.Fd()), syscall.LOCK_EX); err != nil {
		return "", err
	}
	marker := filepath.Join(dir, ".pinned")
	if action == "unpin" {
		err = os.Remove(marker)
		if os.IsNotExist(err) {
			err = nil
		}
		return "automatic", err
	}
	valid := func(v string) bool {
		if !desktopVersion.MatchString(v) {
			return false
		}
		folder := filepath.Join(dir, v)
		d, e := os.Lstat(folder)
		file, f := os.Lstat(filepath.Join(folder, "app.asar"))
		return e == nil && d.IsDir() && f == nil && file.Mode().IsRegular() && file.Size() > 0
	}
	if action == "rollback" {
		current, _ := os.Readlink(filepath.Join(dir, "current"))
		if !desktopVersion.MatchString(current) {
			return "", errors.New("no active desktop version")
		}
		entries, err := lock.ReadDir(-1)
		if err != nil {
			return "", err
		}
		for _, entry := range entries {
			v := entry.Name()
			if valid(v) && goversion.Compare("go"+v, "go"+current) < 0 && (target == "" || goversion.Compare("go"+v, "go"+target) > 0) {
				target = v
			}
		}
	}
	if !valid(target) {
		return "", errors.New("no matching installed desktop version")
	}
	tmp := filepath.Join(dir, ".current.tmp")
	if err = os.Symlink(target, tmp); err != nil {
		return "", err
	}
	defer os.Remove(tmp)
	if err = os.Mkdir(marker, 0700); err != nil && !os.IsExist(err) {
		return "", err
	}
	return target, os.Rename(tmp, filepath.Join(dir, "current"))
}

func repair(root string) error {
	for _, item := range []string{"data", "app"} {
		path := filepath.Join(root, item)
		if err := os.MkdirAll(path, 0700); err != nil {
			return err
		}
		info, err := os.Lstat(path)
		if err != nil || !info.IsDir() {
			return fmt.Errorf("expected a directory at %s", path)
		}
		if err = os.Chmod(path, 0700); err != nil {
			return err
		}
	}
	return syncPayload(filepath.Join(root, "launcher"), true)
}
