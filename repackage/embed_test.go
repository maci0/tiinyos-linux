package main

import (
	"archive/zip"
	"bytes"
	"maps"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"syscall"
	"testing"
)

func zipOf(t *testing.T, files map[string]string) []byte {
	t.Helper()
	var buf bytes.Buffer
	w := zip.NewWriter(&buf)
	for _, name := range slices.Sorted(maps.Keys(files)) {
		body := files[name]
		f, err := w.Create(name)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := f.Write([]byte(body)); err != nil {
			t.Fatal(err)
		}
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	return buf.Bytes()
}

func inode(t *testing.T, path string) uint64 {
	t.Helper()
	info, err := os.Stat(path)
	if err != nil {
		t.Fatal(err)
	}
	return info.Sys().(*syscall.Stat_t).Ino
}

func TestExtractKeepsUnchangedFiles(t *testing.T) {
	dir := t.TempDir()
	old := payload
	defer func() { payload = old }()

	payload = zipOf(t, map[string]string{"linux/pcsvr": "binary", "linux/main.js": "v1", "linux/gone.sh": "x"})
	if err := ensurePayload(dir); err != nil {
		t.Fatal(err)
	}
	pcsvr := filepath.Join(dir, "linux", "pcsvr")
	before := inode(t, pcsvr)

	payload = zipOf(t, map[string]string{"linux/pcsvr": "binary", "linux/main.js": "v2"})
	if err := ensurePayload(dir); err != nil {
		t.Fatal(err)
	}
	if inode(t, pcsvr) != before {
		t.Fatal("unchanged pcsvr was rewritten")
	}
	if got, _ := os.ReadFile(filepath.Join(dir, "linux", "main.js")); string(got) != "v2" {
		t.Fatalf("main.js = %q", got)
	}
	if _, err := os.Stat(filepath.Join(dir, "linux", "gone.sh")); !os.IsNotExist(err) {
		t.Fatal("file dropped from the payload was kept")
	}
}

func TestConcurrentFirstLaunch(t *testing.T) {
	dir := t.TempDir()
	old := payload
	t.Cleanup(func() { payload = old })
	payload = zipOf(t, map[string]string{"linux/main.js": strings.Repeat("app", 1<<20)})
	start := make(chan struct{})
	var group sync.WaitGroup
	for range 8 {
		group.Go(func() {
			<-start
			if err := ensurePayload(dir); err != nil {
				t.Errorf("first launch: %v", err)
			}
		})
	}
	close(start)
	group.Wait()
}

func TestPreviousLauncherRecoversAfterInterruptedUpgrade(t *testing.T) {
	dir := t.TempDir()
	old := payload
	t.Cleanup(func() { payload = old })
	previous := zipOf(t, map[string]string{"linux/main.js": "before"})
	payload = previous
	if err := ensurePayload(dir); err != nil {
		t.Fatal(err)
	}
	blocked := filepath.Join(dir, "linux", "z")
	if err := os.Mkdir(blocked, 0755); err != nil {
		t.Fatal(err)
	}
	payload = zipOf(t, map[string]string{"linux/main.js": "after!", "linux/z": "new"})
	if err := ensurePayload(dir); err == nil {
		t.Fatal("expected incomplete upgrade")
	}
	payload = previous
	if err := ensurePayload(dir); err != nil {
		t.Fatal(err)
	}
	got, err := os.ReadFile(filepath.Join(dir, "linux", "main.js"))
	if err != nil || string(got) != "before" {
		t.Fatalf("previous launcher read %q, %v", got, err)
	}
}

func TestUpgradeRepairsExecutableMode(t *testing.T) {
	dir := t.TempDir()
	old := payload
	t.Cleanup(func() { payload = old })
	var buf bytes.Buffer
	w := zip.NewWriter(&buf)
	header := zip.FileHeader{Name: "linux/pcsvr"}
	header.SetMode(0755)
	entry, err := w.CreateHeader(&header)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := entry.Write([]byte("binary")); err != nil {
		t.Fatal(err)
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	payload = buf.Bytes()
	target := filepath.Join(dir, "linux", "pcsvr")
	if err := os.Mkdir(filepath.Dir(target), 0755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(target, []byte("binary"), 0644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(target+".part", nil, 0600); err != nil {
		t.Fatal(err)
	}
	if err := ensurePayload(dir); err != nil {
		t.Fatal(err)
	}
	if info, err := os.Stat(target); err != nil || info.Mode()&0100 == 0 {
		t.Fatal("service is not executable after upgrade")
	}
}

func TestMatchingStampRepairsMissingStoreFile(t *testing.T) {
	dir := t.TempDir()
	old := payload
	t.Cleanup(func() { payload = old })
	payload = zipOf(t, map[string]string{"linux/agent-store.js": "store", "linux/agent-icons/card.png": "art", "linux/main.js": "main"})
	if err := ensurePayload(dir); err != nil {
		t.Fatal(err)
	}
	store := filepath.Join(dir, "linux", "agent-store.js")
	icon := filepath.Join(dir, "linux", "agent-icons", "card.png")
	main := filepath.Join(dir, "linux", "main.js")
	before := inode(t, main)
	note := filepath.Join(dir, "local-note")
	if err := os.WriteFile(note, []byte("keep"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Remove(icon); err != nil {
		t.Fatal(err)
	}
	if err := os.Truncate(store, 1); err != nil {
		t.Fatal(err)
	}
	if err := ensurePayload(dir); err != nil {
		t.Fatal(err)
	}
	for path, want := range map[string]string{store: "store", icon: "art", note: "keep"} {
		if got, err := os.ReadFile(path); err != nil || string(got) != want {
			t.Errorf("repair %s: %q, %v", filepath.Base(path), got, err)
		}
	}
	if inode(t, main) != before {
		t.Fatal("healthy file replaced during repair")
	}
}
