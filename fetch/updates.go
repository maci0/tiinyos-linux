package main

import (
	"crypto/sha256"
	"fmt"
	"os"
	"path/filepath"
	"time"
)

// Keep only the last rejection. A rebuilt launcher or replaced installer gets a fresh check.
func rejectionKey(rel *release, pkg, electron string) string {
	self, _ := os.Executable()
	stamp, _ := os.ReadFile(filepath.Join(filepath.Dir(self), "..", ".payload"))
	h := sha256.New()
	fmt.Fprintf(h, "%s %s %d %s", rel.version, rel.url, rel.size, stamp)
	for _, p := range []string{self, electron, pkg} {
		stat, err := os.Stat(p)
		if err != nil {
			return ""
		}
		fmt.Fprintf(h, " %s %d %d", p, stat.Size(), stat.ModTime().UnixNano())
	}
	return fmt.Sprintf("%x", h.Sum(nil))
}

func saveRejection(marker, key string) error {
	tmp, err := os.CreateTemp(filepath.Dir(marker), ".rejection-*")
	if err != nil {
		return err
	}
	defer os.Remove(tmp.Name())
	_, err = tmp.WriteString(key)
	closeErr := tmp.Close()
	if err != nil {
		return err
	}
	if closeErr != nil {
		return closeErr
	}
	return os.Rename(tmp.Name(), marker)
}

func rejected(marker, key string) bool {
	info, err := os.Lstat(marker)
	if err != nil || !info.Mode().IsRegular() || info.Size() != int64(len(key)) || key == "" || time.Since(info.ModTime()) >= 24*time.Hour {
		return false
	}
	data, err := os.ReadFile(marker)
	return err == nil && string(data) == key
}

var launcherURL = "https://api.github.com/repos/maci0/tiinyos-linux/releases/latest"

type update struct {
	Component string `json:"component"`
	Installed string `json:"installed"`
	Latest    string `json:"latest"`
	Available bool   `json:"available"`
	Error     string `json:"error,omitempty"`
}

func checkUpdates(root, version string) []update {
	desktop := update{Component: "desktop", Installed: installedVersion(root)}
	launcher := update{Component: "launcher", Installed: version}
	var doc struct {
		Tag string `json:"tag_name"`
	}
	err := getJSON(launcherURL, nil, &doc)
	if err == nil {
		_, err = versionKey(doc.Tag)
	}
	if err != nil {
		launcher.Error = "Launcher release lookup failed"
	} else {
		launcher.Latest = doc.Tag
		launcher.Available = newer(doc.Tag, version)
	}
	from := desktop.Installed
	if from == "" {
		from = noVersion
	}
	candidate, err := latest(from)
	desktop.Latest = desktop.Installed
	if newer(publishedRelease.version, from) {
		desktop.Latest = publishedRelease.version
	}
	if err != nil {
		desktop.Error = "Desktop update lookup failed"
	} else if candidate != nil && newer(candidate.version, desktop.Latest) {
		desktop.Latest = candidate.version
	}
	desktop.Available = newer(desktop.Latest, from)
	return []update{launcher, desktop}
}

// Probe a new candidate in an isolated CI directory. Never fall back on failure.
func probe(root string, pinned bool) (string, error) {
	rel := &publishedRelease
	if !pinned {
		candidate, err := latest(rel.version)
		if err != nil {
			return "", err
		}
		if candidate != nil && newer(candidate.version, rel.version) {
			rel = candidate
		}
	}
	if err := os.Mkdir(root, 0700); err != nil {
		return "", err
	}
	if err := install(root, rel); err != nil {
		return "", err
	}
	return filepath.Join(root, rel.version), nil
}
