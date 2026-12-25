package main

import (
	"context"
	"html"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"

	"fetch/terminal"
)

// A start from the app menu shows nothing while fetch downloads, so fetch says so in a
// desktop notification. The launcher sets TIINY_NOTICE to a file that hands the
// notification's ID from one fetch run to the next. The file exists between the
// announcement and its outcome.
const noticeTimeout = 3 * time.Second

func noticeFile() string {
	if terminal.On(os.Stderr) != nil {
		return ""
	}
	return os.Getenv("TIINY_NOTICE")
}

// announceDownload sends one notification per start. total is negative when unknown.
func announceDownload(root, name string, total int64) {
	file := noticeFile()
	if file == "" || announced() {
		return
	}
	title, body := "Updating TiinyOS", "Downloading "+name
	if installedVersion(root) == "" {
		title = "Setting up TiinyOS"
		if name == "Electron "+electronVersion {
			// The desktop follows the runtime on a first start.
			body = "Downloading TiinyOS and Electron"
			if total > 0 {
				total += publishedRelease.size
			}
		}
	}
	if total > 0 {
		body += ", " + size(total)
	}
	if id, ok := notify("", title, body+". The window opens when this is done."); ok {
		os.WriteFile(file, []byte(id), 0o600)
	}
}

// settleNotice replaces the announcement with its outcome.
func settleNotice(title, body string) {
	file := noticeFile()
	if file == "" {
		return
	}
	id, _ := os.ReadFile(file)
	os.Remove(file)
	notify(string(id), title, body)
}

func announced() bool {
	file := noticeFile()
	if file == "" {
		return false
	}
	_, err := os.Lstat(file)
	return err == nil
}

func notify(replace, title, body string) (id string, ok bool) {
	bus := os.Getenv("DBUS_SESSION_BUS_ADDRESS")
	if bus == "" {
		if _, err := os.Stat(filepath.Join(os.Getenv("XDG_RUNTIME_DIR"), "bus")); err != nil {
			return "", false
		}
	}
	// Servers may read markup in the body.
	args := []string{"--app-name=TiinyOS", "--icon=tiinyos", "--", title, html.EscapeString(body)}
	numbered := []string{"--print-id"}
	if replace != "" {
		numbered = append(numbered, "--replace-id="+replace)
	}
	// Releases before 0.8 reject both ID options. Then the outcome is a second message.
	for _, options := range [][]string{numbered, nil} {
		ctx, cancel := context.WithTimeout(context.Background(), noticeTimeout)
		cmd := exec.CommandContext(ctx, "notify-send", append(options, args...)...)
		cmd.WaitDelay = time.Second
		out, err := cmd.Output()
		timedOut := ctx.Err() != nil
		cancel()
		if err == nil {
			return strings.TrimSpace(string(out)), true
		}
		if timedOut {
			break
		}
	}
	return "", false
}
