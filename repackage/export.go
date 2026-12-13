package main

import (
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
)

// Compile outside the device importer. Only publish complete runtime packages.
func exportModel(kind, source, output string) error {
	source, err := filepath.Abs(source)
	if err != nil {
		return err
	}
	output, err = filepath.Abs(output)
	if err != nil {
		return err
	}
	if _, err = os.Lstat(output); err == nil {
		return fmt.Errorf("output already exists: %s", output)
	} else if !os.IsNotExist(err) {
		return err
	}
	if _, err = os.Stat(filepath.Join(source, "config.json")); err != nil {
		return err
	}
	stage, err := os.MkdirTemp(filepath.Dir(output), ".tiiny-export-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(stage)
	cmd := exec.Command("tiiny-export", "--model-type", kind, "--model-dir", source, "--project-root", stage, "--output-name", "package", "--max-concurrent", "2", "--ui", "plain")
	pkg := filepath.Join(stage, "output", "package")
	if kind == "qwen4_35b_a3b" {
		for _, file := range []string{"prepare.py", "export.py", "run.py"} {
			if err := os.WriteFile(filepath.Join(stage, file), bundledFile("qwen4/"+file), 0600); err != nil {
				return err
			}
		}
		cmd = exec.Command("python3", filepath.Join(stage, "prepare.py"), source, pkg)
	}
	cmd.Stdout, cmd.Stderr = os.Stderr, os.Stderr
	if err = cmd.Run(); err != nil {
		return fmt.Errorf("%s: %w", cmd.Path, err)
	}
	if err = verifyExport(pkg, kind); err != nil {
		return err
	}
	return os.Rename(pkg, output)
}

func verifyExport(dir, kind string) error {
	root, err := os.OpenRoot(dir)
	if err != nil {
		return err
	}
	defer root.Close()
	raw, err := root.ReadFile("artifacts.json")
	if err != nil {
		return err
	}
	var manifest struct {
		Type       string                                  `json:"model_type"`
		Weights    map[string]struct{ Index, Data string } `json:"weight_packages"`
		Components map[string][]struct {
			Graph string `json:"active_hmm"`
		}
	}
	if err = json.Unmarshal(raw, &manifest); err != nil {
		return err
	}
	if manifest.Type != kind || len(manifest.Components) == 0 {
		return fmt.Errorf("invalid export manifest for %s", kind)
	}
	files := []string{"config.json"}
	for _, w := range manifest.Weights {
		files = append(files, w.Index, w.Data)
	}
	for name, graphs := range manifest.Components {
		if len(graphs) == 0 {
			return fmt.Errorf("no compiled graphs for %s", name)
		}
		for _, graph := range graphs {
			if filepath.Ext(graph.Graph) != ".hmm" {
				return fmt.Errorf("missing NPU graph for %s", name)
			}
			files = append(files, graph.Graph)
		}
	}
	for _, file := range files {
		info, err := root.Stat(file)
		if err != nil {
			return err
		}
		if !info.Mode().IsRegular() || info.Size() == 0 {
			return fmt.Errorf("invalid export file %s", file)
		}
	}
	return nil
}
