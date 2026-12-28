// TiinyOS Linux, one executable.
//
// The payload contains the launcher, main.js, Linux pcsvr, fetch and pinned 7-Zip (7zz).
// At startup, extract changed files under ~/.local/share/tiinyos/launcher, then exec
// linux/tiinyos.sh. It downloads official TiinyOS and Electron on first run and each
// newer release.
package main

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"syscall"
)

func main() {
	args := parse(os.Args[1:])
	osCommand := args[0]
	var result object
	if dryRun && (args[0] != "agents" || len(args) < 2 || (args[1] != "device" && args[1] != "update" && args[1] != "rollback" && args[1] != "install" && args[1] != "uninstall")) {
		usageError("--dry-run requires an agent change")
	}
	switch args[0] {
	case "schema", "help":
		describe(strings.Join(args[1:], " "), args[0] == "schema")
		return
	case "completion":
		if len(args) != 2 {
			usageError("completion requires bash, zsh or fish")
		}
		complete(args[1])
		return
	case "pin":
		if len(args) != 2 {
			usageError("use tiinyos pin VERSION")
		}
	case "support", "status", "doctor", "rollback", "unpin":
		option := map[string]string{"doctor": "--fix", "status": "--watch"}[osCommand]
		if len(args) != 1 && (option == "" || len(args) != 2 || args[1] != option) {
			if option != "" {
				usageError(osCommand + " takes only " + option)
			}
			usageError(osCommand + " takes no arguments")
		}
	case "models":
		if len(args) > 1 && args[1] == "export" {
			if len(args) < 5 {
				usageError("use tiinyos models export TYPE CHECKPOINT OUTPUT [ARGS...]")
			}
			if err := exportModel(args[2], args[3], args[4], args[5:]...); err != nil {
				fail(1, "failed", err.Error(), "Check the checkpoint, activate the exporter environment and see tiinyos models export --help.")
			}
			if structured {
				emit(object{"output": args[4], "model_type": args[2]})
			} else {
				fmt.Println(args[4])
			}
			return
		}
		convertModel(args)
		return
	case "stores":
		if len(args) != 2 || args[1] != "refresh" {
			usageError("use tiinyos stores refresh")
		}
		result = object{"refreshed": true, "restart_required": true}
	case "update":
		if len(args) > 2 || (len(args) == 2 && args[1] != "--check") {
			usageError("use tiinyos update or tiinyos update --check")
		}
	case "version":
		if len(args) != 1 {
			usageError("version takes no arguments")
		}
		if structured {
			emit(object{"name": "tiinyos", "version": version})
		} else {
			fmt.Println("tiinyos", version)
		}
		return
	case "agents":
		if len(args) == 1 {
			args = append(args, "list")
		}
		action, target := args[1], "linux"
		var name string
		switch action {
		case "list":
			if len(args) != 2 {
				usageError("agents list takes no arguments")
			}
			items := agentList()
			if p := openPage(); p != nil {
				p.showAgents(items, installedAgents())
			} else if structured {
				emit(object{"items": items})
			} else {
				for _, row := range items {
					fmt.Printf("%s\t%s\n", row["name"], row["version"])
				}
			}
			return
		case "device":
			if len(args) != 4 || (args[2] != "install" && args[2] != "uninstall") || !slices.Contains(deviceNames, args[3]) {
				usageError("expected agents device install|uninstall microagent|gauntlet")
			}
			action, name, target = args[2], args[3], "device"
		case "install", "update", "rollback", "uninstall", "run":
			if len(args) < 3 || args[2] == "" || (action != "run" && len(args) != 3) {
				usageError("agents " + action + " requires one agent name")
			}
			name = args[2]
			if action == "rollback" && !slices.Contains(deviceNames, name) {
				usageError("rollback supports gauntlet and microagent")
			}
			if !slices.ContainsFunc(agentList(), func(row object) bool { return row["name"] == name }) {
				usageError(fmt.Sprintf("unknown agent %q", name))
			}
		default:
			usageError(fmt.Sprintf("unknown agents command %q", args[1]))
		}
		if action != "run" {
			result = object{"name": name, "action": action, "target": target, "dry_run": dryRun}
			if dryRun {
				if p := openPage(); p != nil {
					p.sayPreview(action, name, target)
				} else if structured {
					emit(result)
				} else {
					fmt.Printf("Would %s %s (target %s)\n", action, name, target)
				}
				return
			}
		}
	case "desktop":
		args = args[1:]
		if len(args) > 0 && args[0] == "agents" {
			usageError("use tiinyos agents directly")
		}
	default:
		usageError(fmt.Sprintf("unknown command %q", args[0]))
	}
	home, err := os.UserHomeDir()
	if err != nil {
		fatal(err)
	}
	root := filepath.Join(home, ".local", "share", "tiinyos")
	switch osCommand {
	case "pin", "rollback", "unpin":
		target := ""
		if osCommand == "pin" {
			target = args[1]
		}
		selected, err := selectDesktop(filepath.Join(root, "app"), osCommand, target)
		if err != nil {
			fatal(err)
		}
		if p := openPage(); p != nil {
			if osCommand == "unpin" {
				p.say("Automatic updates are on. The next start of `tiinyos` installs the newest version.")
			} else {
				p.say("TiinyOS " + selected + " opens at the next start. Updates are off until `tiinyos unpin`.")
			}
		} else if structured {
			emit(object{"desktop": selected})
		} else {
			fmt.Println(selected)
		}
		return
	case "support", "status", "doctor":
		if osCommand == "status" && len(args) == 2 {
			os.Exit(watchStatus(root))
		}
		if len(args) == 2 {
			if err := repair(root); err != nil {
				fatal(err)
			}
		}
		os.Exit(diagnostics(root, osCommand, len(args) == 2))
	case "update":
		if len(args) == 1 {
			updateLauncher()
			return
		}
		os.Exit(checkUpdates(filepath.Join(root, "app")))
	}
	launcher := filepath.Join(root, "launcher")
	if err := ensurePayload(launcher); err != nil {
		fatal(err)
	}
	script := filepath.Join(launcher, "linux", "tiinyos.sh")
	self, _, err := launcherPath()
	if err != nil {
		fatal(err)
	}
	env := append(os.Environ(),
		"TIINY_LAUNCH="+self,
		"TIINY_DATA_DIR="+filepath.Join(root, "data"),
		"TIINY_APP_DIR="+filepath.Join(root, "app"),
	)
	if !structured {
		fatal(syscall.Exec(script, append([]string{script}, args...), env))
	}
	cmd := exec.Command(script, args...)
	cmd.Env, cmd.Stdin, cmd.Stderr = env, os.Stdin, os.Stderr
	cmd.Stdout = os.Stdout
	if result != nil {
		cmd.Stdout = os.Stderr
	}
	if err := cmd.Run(); err != nil {
		fatal(err)
	}
	if result != nil {
		emit(result)
	}
}

func ensurePayload(dir string) error {
	return syncPayload(dir, false)
}

func syncPayload(dir string, verify bool) error {
	sum := sha256.Sum256(payload)
	stamp := hex.EncodeToString(sum[:])
	const marker = ".payload"
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return err
	}
	root, err := os.OpenRoot(dir)
	if err != nil {
		return err
	}
	defer root.Close()
	lock, err := root.Open(".")
	if err != nil {
		return err
	}
	defer lock.Close()
	if err := syscall.Flock(int(lock.Fd()), syscall.LOCK_EX); err != nil {
		return err
	}
	existing, err := root.ReadFile(marker)
	current := !verify && err == nil && string(existing) == stamp
	if !current {
		// A failed update must also make the previous launcher recheck the tree.
		if err := root.Remove(marker); err != nil && !os.IsNotExist(err) {
			return err
		}
	}
	if err := extractPayload(root, current); err != nil {
		return err
	}
	if current {
		return nil
	}
	return root.WriteFile(marker, []byte(stamp), 0o644)
}

func fatal(err error) {
	fail(1, "failed", err.Error(), "Check the diagnostics above and run tiinyos help.")
}
