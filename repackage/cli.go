package main

import (
	"archive/zip"
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"os/exec"
	"strings"
)

const version = "0.13.0"
const description = "Launch TiinyOS on Linux or manage local agents."

type object = map[string]any

type command struct {
	Name        string   `json:"name"`
	Description string   `json:"description"`
	Effects     string   `json:"effects"`
	Args        []object `json:"args,omitempty"`
	Kind        string   `json:"output_kind"`
	Cardinality string   `json:"cardinality,omitempty"`
	Fields      []object `json:"output_fields,omitempty"`
	Media       string   `json:"media_type,omitempty"`
	Outcomes    []string `json:"outcomes,omitempty"`
	Schema      object   `json:"stdout_schema,omitempty"`
}

var nameArg = object{"name": "NAME", "type": "string", "required": true, "description": "Agent from tiinyos agents list."}
var deviceNames = []string{"microagent", "gauntlet"}
var deviceArg = object{"name": "NAME", "type": "string", "enum": deviceNames, "required": true}
var passArgs = object{"name": "ARGS", "type": "string[]", "description": "Arguments forwarded unchanged."}
var targetArg = object{"name": "COMMAND", "type": "string[]", "description": "Optional command path."}
var agentFields = []object{{"name": "name", "type": "string"}, {"name": "version", "type": "string"}}
var changeFields = []object{{"name": "name", "type": "string"}, {"name": "action", "type": "string"}, {"name": "target", "type": "string"}, {"name": "dry_run", "type": "boolean"}}
var previewArg = object{"name": "--dry-run", "type": "boolean", "description": "Preview the operation without installing or removing anything."}
var commands = []command{
	{Name: "status", Description: "Show installed versions, device connectivity and local services. --watch follows them on a terminal.", Args: []object{{"name": "--watch", "type": "boolean"}}, Effects: "read_only", Kind: "data", Cardinality: "single", Fields: []object{{"name": "launcher", "type": "string"}, {"name": "desktop", "type": "string"}, {"name": "service", "type": "string"}, {"name": "running", "type": "boolean"}, {"name": "connected", "type": "boolean"}, {"name": "usb", "type": "string"}, {"name": "dns", "type": "boolean"}, {"name": "ssh_proxy", "type": "boolean"}, {"name": "electron", "type": "string"}, {"name": "runtime_ready", "type": "boolean"}}},
	{Name: "support", Description: "Print a shareable JSON diagnostic report without logs, addresses or account data.", Effects: "read_only", Kind: "data", Cardinality: "single", Fields: []object{{"name": "launcher", "type": "string"}, {"name": "desktop", "type": "string"}, {"name": "service", "type": "string"}, {"name": "running", "type": "boolean"}, {"name": "connected", "type": "boolean"}, {"name": "usb", "type": "string"}, {"name": "dns", "type": "boolean"}, {"name": "ssh_proxy", "type": "boolean"}, {"name": "electron", "type": "string"}, {"name": "runtime_ready", "type": "boolean"}}},
	{Name: "doctor", Description: "Check runtime and connectivity. --fix repairs local directories and launcher files.", Args: []object{{"name": "--fix", "type": "boolean"}}, Effects: "non_idempotent", Kind: "data", Cardinality: "bounded", Fields: []object{{"name": "name", "type": "string"}, {"name": "ok", "type": "boolean"}, {"name": "hint", "type": "string"}}, Outcomes: []string{"attention_needed"}},
	{Name: "models export", Description: "Compile a local checkpoint with tiiny-export. Use qwen4_35b_a3b for hybrid NPU and CPU text generation.", Effects: "non_idempotent", Args: []object{{"name": "TYPE", "type": "string", "required": true}, {"name": "CHECKPOINT", "type": "string", "required": true}, {"name": "OUTPUT", "type": "string", "required": true}, passArgs}, Kind: "data", Cardinality: "single", Fields: []object{{"name": "output", "type": "string"}, {"name": "model_type", "type": "string"}}},
	{Name: "models convert", Description: "Convert Hugging Face weights with the selected Tiiny. --check compares metadata without importing.", Effects: "non_idempotent", Args: []object{{"name": "OWNER/REPO", "type": "string", "required": true}, {"name": "--check", "type": "boolean"}}, Kind: "data", Cardinality: "single", Fields: []object{{"name": "repository", "type": "string"}, {"name": "base", "type": "string"}, {"name": "architectures", "type": "array", "items": object{"type": "string"}}, {"name": "imported", "type": "boolean"}}},
	{Name: "stores refresh", Description: "Refresh Agent and Model Store overlays for the next launch.", Effects: "idempotent", Kind: "data", Cardinality: "single", Fields: []object{{"name": "refreshed", "type": "boolean"}, {"name": "restart_required", "type": "boolean"}}},
	{Name: "update", Description: "Install the newest launcher. --check compares launcher and desktop releases without installing.", Args: []object{{"name": "--check", "type": "boolean"}}, Effects: "idempotent", Kind: "data", Cardinality: "bounded", Fields: []object{{"name": "component", "type": "string"}, {"name": "installed", "type": "string"}, {"name": "latest", "type": "string"}, {"name": "available", "type": "boolean"}, {"name": "updated", "type": "boolean", "nullable": true}, {"name": "error", "type": "string", "nullable": true}}, Outcomes: []string{"incomplete_check"}},
	{Name: "pin", Description: "Select an installed desktop and suspend automatic updates.", Args: []object{{"name": "VERSION", "type": "string", "required": true}}, Effects: "non_idempotent", Kind: "data", Cardinality: "single", Fields: []object{{"name": "desktop", "type": "string"}}},
	{Name: "rollback", Description: "Pin the nearest older installed desktop.", Effects: "non_idempotent", Kind: "data", Cardinality: "single", Fields: []object{{"name": "desktop", "type": "string"}}},
	{Name: "unpin", Description: "Resume automatic desktop updates.", Effects: "non_idempotent", Kind: "data", Cardinality: "single", Fields: []object{{"name": "desktop", "type": "string"}}},
	{Name: "completion", Description: "Print a completion script for bash, zsh or fish.", Effects: "read_only", Kind: "opaque", Media: "text/plain", Args: []object{{"name": "SHELL", "type": "string", "enum": shells, "required": true}}},
	{Name: "desktop", Description: "Open the desktop. Repeating may open another window.", Effects: "non_idempotent", Args: []object{passArgs}, Kind: "opaque", Media: "application/octet-stream"},
	{Name: "agents list", Description: "List available agent names and pinned versions.", Effects: "read_only", Kind: "data", Cardinality: "bounded", Fields: agentFields},
	{Name: "agents install", Description: "Install the pinned agent release.", Effects: "idempotent", Args: []object{nameArg, previewArg}, Kind: "data", Cardinality: "single", Fields: changeFields},
	{Name: "agents update", Description: "Update to the bundled release.", Effects: "idempotent", Args: []object{nameArg, previewArg}, Kind: "data", Cardinality: "single", Fields: changeFields},
	{Name: "agents rollback", Description: "Select a previously verified Gauntlet or Microagent binary.", Effects: "idempotent", Args: []object{deviceArg, previewArg}, Kind: "data", Cardinality: "single", Fields: changeFields},
	{Name: "agents uninstall", Description: "Remove the local installation without confirmation.", Effects: "idempotent", Args: []object{nameArg, previewArg}, Kind: "data", Cardinality: "single", Fields: changeFields},
	{Name: "agents device install", Description: "Install microagent or gauntlet on the connected Tiiny.", Effects: "idempotent", Args: []object{deviceArg, previewArg}, Kind: "data", Cardinality: "single", Fields: changeFields},
	{Name: "agents device uninstall", Description: "Remove microagent or gauntlet from the Tiiny without confirmation.", Effects: "idempotent", Args: []object{deviceArg, previewArg}, Kind: "data", Cardinality: "single", Fields: changeFields},
	{Name: "agents run", Description: "Start an installed agent. Retrying repeats its work.", Effects: "non_idempotent", Args: []object{nameArg, passArgs}, Kind: "opaque", Media: "application/octet-stream"},
	{Name: "version", Description: "Print the launcher version.", Effects: "read_only", Kind: "data", Cardinality: "single", Fields: agentFields},
	{Name: "help", Description: "Show usage and examples.", Effects: "read_only", Args: []object{targetArg}, Kind: "data", Cardinality: "single", Fields: []object{{"name": "help", "type": "string"}}},
	{Name: "schema", Description: "Print the CLI Spec document as JSON.", Effects: "read_only", Args: []object{targetArg}, Kind: "data", Cardinality: "single", Schema: object{"type": "object", "required": []string{"clispec", "name", "version", "commands", "errors"}}},
}

var structured, dryRun bool

func emit(value any) {
	if err := json.NewEncoder(os.Stdout).Encode(value); err != nil {
		fatal(err)
	}
}

func fail(code int, kind, message, hint string) {
	if structured {
		json.NewEncoder(os.Stderr).Encode(object{"error": object{"kind": kind, "message": message, "hint": hint}})
	} else {
		fmt.Fprintf(os.Stderr, "tiinyos: %s\n%s\n", message, hint)
	}
	os.Exit(code)
}

func usageError(message string) {
	fail(2, "usage", message, "Try 'tiinyos --help' or 'tiinyos agents list'.")
}

func describe(target string, schema bool) {
	var selected []command
	var help strings.Builder
	fmt.Fprintf(&help, "%s\n\nUsage: tiinyos [OPTIONS] [COMMAND]\n\n", description)
	for _, c := range commands {
		if target != "" && target != c.Name && !strings.HasPrefix(c.Name, target+" ") {
			continue
		}
		selected = append(selected, c)
		syntax := c.Name
		for _, arg := range c.Args {
			if arg["type"] == "boolean" && arg["required"] != true {
				syntax += " [" + arg["name"].(string) + "]"
			} else if arg["required"] == true {
				syntax += " " + arg["name"].(string)
			} else {
				syntax += " [" + arg["name"].(string) + "...]"
			}
		}
		fmt.Fprintf(&help, "  %-43s %s\n", syntax, c.Description)
	}
	if len(selected) == 0 {
		usageError(fmt.Sprintf("unknown command %q", target))
	}
	if schema {
		emit(object{"clispec": "0.3", "name": "tiinyos", "description": description, "version": version,
			"output": object{"tty": "text", "piped": "text"}, "commands": selected,
			"global_args": []object{
				{"name": "--output", "short": "-o", "type": "string", "enum": []string{"text", "json"}, "default": "text", "description": "Select the result format."},
				{"name": "--json", "type": "boolean", "description": "Alias for --output json."},
				{"name": "--help", "short": "-h", "type": "boolean", "description": "Show help."},
				{"name": "--version", "short": "-V", "type": "boolean", "description": "Show the launcher version."}},
			"outcomes": []object{{"code": 3, "name": "attention_needed"}, {"code": 4, "name": "incomplete_check"}},
			"errors": []object{
				{"kind": "usage", "exit_code": 2, "retryable": false, "description": "Invalid command or arguments."},
				{"kind": "failed", "exit_code": 1, "retryable": false, "description": "Launcher or child process failed."}}})
		return
	}
	if p := openPage(); p != nil {
		p.showHelp(target, selected)
		return
	}
	help.WriteString(`
Options:
  -h, --help              Show help for a command
  -V, --version           Print the launcher version
  -o, --output text|json  Default: text, including pipes
      --json              Same as --output json

Examples:
  tiinyos                       Open the desktop
  tiinyos status --json         Check the running desktop
  tiinyos update --check        Compare both release channels
  tiinyos update                Install the newest launcher
  tiinyos agents list --json    List releases for a script
  tiinyos agents install gauntlet --dry-run
  tiinyos agents install gauntlet
  tiinyos agents run gauntlet --help
  tiinyos schema agents list

Place launcher options before the agent name for run. Desktop and run
forward child output unchanged. Use -- before desktop arguments.
Exit codes: 0 success, 1 failure, 2 usage, 3 doctor findings,
4 incomplete update check. Text launches pass through child status.
Docs: https://github.com/maci0/tiinyos-linux
`)
	if structured {
		emit(object{"help": help.String()})
	} else {
		fmt.Print(help.String())
	}
}

// Stop parsing at the child boundary, including when the child wants --help.
func parse(args []string) []string {
	var words []string
	help := false
	for len(args) > 0 {
		a := args[0]
		args = args[1:]
		switch {
		case a == "--":
			if len(words) == 0 {
				words = []string{"desktop"}
			}
			words = append(words, args...)
			args = nil
		case a == "--dry-run":
			dryRun = true
		case a == "--json":
			structured = true
		case a == "-o" || a == "--output" || strings.HasPrefix(a, "--output=") || strings.HasPrefix(a, "-o="):
			_, format, ok := strings.Cut(a, "=")
			if !ok {
				if len(args) == 0 {
					usageError(a + " needs text or json")
				}
				format, args = args[0], args[1:]
			}
			if format != "text" && format != "json" {
				usageError(fmt.Sprintf("unknown output format %q", format))
			}
			structured = format == "json"
		case a == "--help" || a == "-h":
			help = true
		case (a == "--version" || a == "-V") && len(words) == 0:
			words = append(words, "version")
		default:
			if len(words) == 0 && (strings.HasPrefix(a, "tiinyai:") || strings.HasPrefix(a, "--remote-debugging-port=")) {
				words = []string{"desktop"}
			}
			if len(words) == 0 && a == "upgrade" {
				a = "update"
			}
			words = append(words, a)
			desktop := words[0] == "desktop" && len(words) > 1
			run := len(words) == 3 && words[0] == "agents" && words[1] == "run"
			exp := len(words) == 5 && words[0] == "models" && words[1] == "export"
			if desktop || run || exp {
				words = append(words, args...)
				args = nil
			}
		}
	}
	if help {
		return append([]string{"help"}, words...)
	}
	if len(words) == 0 {
		return []string{"desktop"}
	}
	return words
}

// Read the bundled catalog without unpacking or updating the desktop.
func bundledFile(name string) []byte {
	archive, err := zip.NewReader(bytes.NewReader(payload), int64(len(payload)))
	if err != nil {
		fatal(err)
	}
	script, err := archive.Open("linux/" + name)
	if err != nil {
		fatal(err)
	}
	defer script.Close()
	data, err := io.ReadAll(script)
	if err != nil {
		fatal(err)
	}
	return data
}

// The script arrives on stdin, so it runs without unpacking the launcher.
func agentScript(action string) *exec.Cmd {
	cmd := exec.Command("/bin/sh", "-s", "--", action)
	cmd.Stdin = bytes.NewReader(bundledFile("agents.sh"))
	return cmd
}

func installedAgents() map[string]bool {
	installed := map[string]bool{}
	// Only decorates the list, so a failure leaves it out.
	out, _ := agentScript("inventory").Output()
	for name := range strings.FieldsSeq(string(out)) {
		installed[name] = true
	}
	return installed
}

func agentList() []object {
	cmd := agentScript("list")
	cmd.Stderr = os.Stderr
	out, err := cmd.Output()
	if err != nil {
		fatal(err)
	}
	items := []object{}
	for line := range strings.Lines(string(out)) {
		name, v, ok := strings.Cut(strings.TrimSuffix(line, "\n"), "\t")
		if !ok || name == "" || v == "" {
			fatal(fmt.Errorf("invalid agent catalog"))
		}
		items = append(items, object{"name": name, "version": v})
	}
	return items
}
