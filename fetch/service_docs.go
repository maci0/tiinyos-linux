package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"unicode/utf8"
)

const nestedService = "resources/pcsvr/windows/TiinyPCService_Installer.exe"

var contractStart = regexp.MustCompile(`\{\s*"(openapi|swagger)"\s*:`)

// The 1.1.5 installer unpacks its service as candidate.exe before activating it.
var serviceNames = []string{"$PLUGINSDIR/candidate.exe", "pcsvr.exe"}

func readNestedService(installer, work string) ([]byte, error) {
	if err := run7z(append([]string{"x", "-y", "-o" + work, installer}, serviceNames...)...); err != nil {
		return nil, err
	}
	for _, name := range serviceNames {
		binary, err := os.ReadFile(filepath.Join(work, name))
		if !errors.Is(err, fs.ErrNotExist) {
			return binary, err
		}
	}
	return nil, errors.New("installer has no PC service program")
}

// The Go service embeds three JSON files next to unrelated binary data.
func unpackServiceDocs(installer, work, dest string) error {
	binary, err := readNestedService(installer, work)
	if err != nil {
		return err
	}
	if err := writeServiceDocs(binary, dest); err != nil {
		return err
	}
	files, err := controlCenterFiles(binary)
	if err != nil {
		return err
	}
	return writeServiceFiles(filepath.Join(filepath.Dir(dest), "service-webui"), files)
}

func writeServiceDocs(binary []byte, dest string) error {
	files := make(map[string][]byte)
	for _, match := range contractStart.FindAllIndex(binary, -1) {
		var spec struct {
			OpenAPI string
			Swagger string
			Device  json.RawMessage `json:"x-nginx-service-routes"`
			Paths   map[string]json.RawMessage
		}
		start := match[0]
		reader := json.NewDecoder(bytes.NewReader(binary[start:]))
		if reader.Decode(&spec) != nil || len(spec.Paths) == 0 {
			continue
		}
		var name string
		switch {
		case spec.OpenAPI == "3.1.0" && spec.Device != nil:
			name = "box-openapi.json"
		case spec.OpenAPI == "3.1.0" && spec.Paths["/docs/openapi"] != nil:
			name = "openapi.json"
		case spec.Swagger == "2.0" && spec.Paths["/docs/swagger"] != nil:
			name = "swagger.json"
		default:
			continue
		}
		if files[name] != nil {
			return fmt.Errorf("ambiguous service document %s", name)
		}
		files[name] = binary[start : start+int(reader.InputOffset())]
	}
	if len(files) != 3 {
		return fmt.Errorf("expected three service contracts, found %d", len(files))
	}
	anchor := bytes.Index(binary, []byte(`href="/docs/box-openapi"`))
	if anchor < 0 {
		return errors.New("missing service docs page")
	}
	start := bytes.LastIndex(binary[:anchor], []byte("<!doctype html>"))
	end := bytes.Index(binary[anchor:], []byte("</html>"))
	if start < 0 || end < 0 || anchor+end-start > 64<<10 {
		return errors.New("invalid service docs page")
	}
	page := binary[start : anchor+end+len("</html>")]
	const assets = "https://unpkg.com/swagger-ui-dist@5.10.5/"
	if !utf8.Valid(page) || bytes.IndexByte(page, 0) >= 0 || !bytes.Contains(page, []byte(assets+"swagger-ui-bundle.js")) {
		return errors.New("unsupported service docs UI")
	}
	files["index.html"] = bytes.ReplaceAll(page, []byte(assets), []byte("/docs/assets/"))
	return writeServiceFiles(dest, files)
}

func writeServiceFiles(dest string, files map[string][]byte) error {
	tmp, err := os.MkdirTemp(filepath.Dir(dest), ".service-files-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(tmp)
	for name, raw := range files {
		if err := os.WriteFile(filepath.Join(tmp, name), raw, 0644); err != nil {
			return err
		}
	}
	if err := os.Rename(tmp, dest); err != nil {
		// Two launchers can recover the same release concurrently.
		if _, statErr := os.Stat(filepath.Join(dest, "index.html")); statErr == nil {
			return nil
		}
		return err
	}
	return nil
}

// Earlier launcher builds discarded the nested service installer. Recover docs
// on first use from the exact desktop package recorded at installation.
func restoreServiceDocs(versionDir string) error {
	dest := filepath.Join(versionDir, "service-docs")
	_, docsErr := os.Stat(filepath.Join(dest, "index.html"))
	_, uiErr := os.Stat(filepath.Join(versionDir, "service-webui", "index.html"))
	if docsErr == nil && uiErr == nil {
		return nil
	}
	raw, err := os.ReadFile(filepath.Join(versionDir, "manifest.json"))
	if err != nil {
		return err
	}
	var record struct {
		URL  string
		SHA  string `json:"package_sha256"`
		Size int64  `json:"package_bytes"`
	}
	if err := json.Unmarshal(raw, &record); err != nil {
		return err
	}
	if !strings.HasPrefix(record.URL, "https://") || len(record.SHA) != 64 || record.Size <= 0 {
		return errors.New("incomplete installer receipt")
	}
	work, err := os.MkdirTemp(versionDir, ".restore-docs-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(work)
	pkg := filepath.Join(work, "desktop.exe")
	m := watch("Service docs")
	defer m.stop()
	if err := download(m, record.URL, pkg, record.Size); err != nil {
		return err
	}
	m.work("unpacking")
	sum, _, err := sha256File(pkg)
	if err != nil {
		return err
	}
	if sum != record.SHA {
		return errors.New("service docs installer SHA-256 mismatch")
	}
	const archive = "$PLUGINSDIR/app-64.7z"
	if err := run7z("x", "-y", "-o"+work, pkg, archive); err != nil {
		return err
	}
	if err := run7z("x", "-y", "-o"+work, filepath.Join(work, archive), nestedService); err != nil {
		return err
	}
	if _, err := os.Stat(filepath.Join(work, nestedService)); errors.Is(err, fs.ErrNotExist) {
		return errors.New("installer has no bundled PC service")
	}
	if err := unpackServiceDocs(filepath.Join(work, nestedService), work, dest); err != nil {
		return err
	}
	if m.screen != nil {
		m.done("ready")
	}
	return nil
}
