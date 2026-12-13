package main

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/exec"
	"regexp"
	"slices"
	"strings"
	"time"
)

var repoID = regexp.MustCompile(`^[A-Za-z0-9_][A-Za-z0-9_.-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*$`)

type checkpoint struct {
	ID       string
	Config   struct{ Architectures []string }
	CardData struct {
		Base json.RawMessage `json:"base_model"`
	}
	Siblings []struct {
		Name string `json:"rfilename"`
	}
}

func (m checkpoint) inspect(toolkits string) (string, error) {
	var base string
	if json.Unmarshal(m.CardData.Base, &base) != nil {
		var bases []string
		if json.Unmarshal(m.CardData.Base, &bases) == nil && len(bases) == 1 {
			base = bases[0]
		}
	}
	supported := strings.Fields(toolkits)
	if slices.Contains(supported, m.ID) {
		base = m.ID
	}
	for _, file := range m.Siblings {
		if strings.HasSuffix(file.Name, ".safetensors") && !strings.Contains(file.Name, "/") {
			if !repoID.MatchString(base) {
				return "", fmt.Errorf("no single declared base model, use tiiny import for device inspection")
			}
			if !slices.Contains(supported, base) {
				return base, fmt.Errorf("no device import toolkit listed for %s (%s)", base, strings.Join(m.Config.Architectures, ", "))
			}
			return base, nil
		}
	}
	return "", fmt.Errorf("no top-level SafeTensors weights found in %s", m.ID)
}

func checkConversion(repo string) (object, error) {
	cmd := exec.Command("tiiny", "import", "--list")
	cmd.Stderr = os.Stderr
	catalog, err := cmd.Output()
	if err != nil {
		return nil, err
	}
	client := http.Client{Timeout: 20 * time.Second}
	resp, err := client.Get("https://huggingface.co/api/models/" + repo)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return nil, fmt.Errorf("Hugging Face metadata: %s", resp.Status)
	}
	var m checkpoint
	if err = json.NewDecoder(io.LimitReader(resp.Body, 4<<20)).Decode(&m); err != nil {
		return nil, err
	}
	if !strings.EqualFold(m.ID, repo) {
		return nil, fmt.Errorf("publisher returned a different model ID")
	}
	base, err := m.inspect(string(catalog))
	if err != nil {
		return nil, err
	}
	return object{"repository": repo, "base": base, "architectures": m.Config.Architectures}, nil
}

func convertModel(args []string) {
	if len(args) < 3 || args[1] != "convert" || !repoID.MatchString(args[2]) || strings.Contains(args[2], "..") || len(args) > 4 || (len(args) == 4 && args[3] != "--check") {
		usageError("use tiinyos models convert OWNER/REPO [--check]")
	}
	repo := args[2]
	if len(args) == 4 {
		report, err := checkConversion(repo)
		if err != nil {
			fail(1, "failed", err.Error(), "Check tiiny import --list and the source repository.")
		}
		if structured {
			emit(report)
		} else {
			fmt.Printf("%s: SafeTensors, toolkit listed for %s. Device inspection still required.\n", repo, report["base"])
		}
		return
	}
	// The device decides admission even when public model metadata is incomplete.
	cmd := exec.Command("tiiny", "import", "https://huggingface.co/"+repo)
	cmd.Stdin, cmd.Stdout, cmd.Stderr = os.Stdin, os.Stderr, os.Stderr
	if err := cmd.Run(); err != nil {
		fail(1, "failed", err.Error(), "Use tiinyos models convert "+repo+" --check to compare the base with device toolkits.")
	}
	if structured {
		emit(object{"repository": repo, "imported": true})
	}
}
