package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestServiceDocsExtraction(t *testing.T) {
	const host = `{"openapi": "3.1.0", "paths":{"/docs/openapi":{}}}`
	const box = `{"openapi":"3.1.0","x-nginx-service-routes":[],"paths":{"/status":{}}}`
	const swagger = `{"swagger":"2.0","paths":{"/docs/swagger":{}}}`
	const page = `<!doctype html><a href="/docs/box-openapi"></a><script src="https://unpkg.com/swagger-ui-dist@5.10.5/swagger-ui-bundle.js"></script></html>`
	src := strings.Join([]string{box, page, host, swagger}, "\x00")
	dir := filepath.Join(t.TempDir(), "docs")
	for _, invalid := range []string{src + host, strings.ReplaceAll(src, box, ""), strings.ReplaceAll(src, "5.10.5", "other")} {
		if err := writeServiceDocs([]byte(invalid), dir); err == nil {
			t.Fatal("invalid contracts accepted")
		}
		if _, err := os.Stat(dir); !os.IsNotExist(err) {
			t.Fatal("partial docs directory")
		}
	}
	for range 2 {
		if err := writeServiceDocs([]byte(src), dir); err != nil {
			t.Fatal(err)
		}
	}
	for name, want := range map[string]string{"openapi.json": host, "box-openapi.json": box, "swagger.json": swagger, "index.html": strings.Replace(page, "https://unpkg.com/swagger-ui-dist@5.10.5/", "/docs/assets/", 1)} {
		got, err := os.ReadFile(filepath.Join(dir, name))
		if err != nil || string(got) != want {
			t.Fatalf("wrong document %s: %v", name, err)
		}
	}
}

func TestNestedServiceNames(t *testing.T) {
	tool, err := sevenZip()
	if err != nil {
		t.Fatal(err)
	}
	// The stand-in writes the path it finds in the "installer", like 7zz x -o<dir>.
	script := "#!/bin/sh\nname=$(cat \"$4\")\n[ -n \"$name\" ] || exit 0\nmkdir -p \"${3#-o}/$(dirname \"$name\")\"\nprintf service > \"${3#-o}/$name\"\n"
	if err := os.WriteFile(tool, []byte(script), 0o755); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { os.Remove(tool) })
	for _, name := range []string{"$PLUGINSDIR/candidate.exe", "pcsvr.exe", ""} {
		installer := filepath.Join(t.TempDir(), "installer")
		if err := os.WriteFile(installer, []byte(name), 0o600); err != nil {
			t.Fatal(err)
		}
		got, err := readNestedService(installer, t.TempDir())
		if (name == "") != (err != nil) || name != "" && string(got) != "service" {
			t.Errorf("%q: %q, %v", name, got, err)
		}
	}
}
