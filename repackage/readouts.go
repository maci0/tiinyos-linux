package main

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"fetch/runtimecheck"
)

const releasePage = "https://github.com/maci0/tiinyos-linux/releases/latest"

const (
	markWidth    = 5
	statusColumn = 13 // The mark takes the label column of the facts below it.
)

func (r reading) headline() (headline, hint string) {
	switch {
	case r.route != "":
		return "Connected over " + r.route, ""
	case r.running && r.usb == "needs IPv4 setup":
		return "The USB link needs setup", "Open the desktop and follow its USB prompt."
	case r.running:
		return "No box found", "Power it on, then connect it over USB or Wi-Fi. `tiinyos doctor` checks both."
	case r.desktop == "":
		return "TiinyOS is not installed yet", "Run `tiinyos` to download and open it."
	}
	return "TiinyOS is not running", "Run `tiinyos` to open it and look for the box."
}

// mark is the two i's. While connected, lit columns of the bar are on, from this
// computer's side to the box's. The bar closes the gap, so the state survives without color.
func (p *page) mark(connected bool, lit int) (top, stems string) {
	if !connected {
		return p.Quiet("▀▀ ▀▀"), p.Quiet("██ ██")
	}
	top = p.Light(strings.Repeat("▀", lit)) + p.Quiet(string([]rune("▀▀ ▀▀")[lit:]))
	if lit < markWidth {
		return top, "██ " + p.Quiet("██")
	}
	return top, "██ ██"
}

// showStatus leads with the connection.
func (p *page) showStatus(r reading, lit int) {
	const column = statusColumn
	headline, hint := r.headline()
	marked := p.Unicode && p.Width >= 50
	room := p.width()
	if marked {
		room -= column
	}
	lines := append([]string{p.Bold(headline)}, p.Wrap(hint, room)...)
	if marked {
		top, stems := p.mark(r.route != "", lit)
		for len(lines) < 3 {
			lines = append(lines, "")
		}
		for i, line := range lines {
			mark := stems
			if i == 0 {
				mark = top
			} else if i > 2 {
				mark = strings.Repeat(" ", markWidth)
			}
			lines[i] = strings.TrimRight(mark+strings.Repeat(" ", column-markWidth)+line, " ")
		}
	}
	for _, line := range lines {
		p.line(line)
	}
	p.gap()

	fact := func(name, value string) {
		p.row(cell{name, p.Quiet}, column, plain(value))
	}
	desktop := r.desktop
	if desktop == "" {
		desktop = "not installed"
	}
	fact("Desktop", desktop)
	fact("Launcher", version)
	if r.runtimeOK {
		fact("Electron", runtimecheck.Version)
	} else {
		fact("Electron", runtimecheck.Version+", not ready")
	}
	state := map[bool]string{true: "running", false: "stopped"}
	service := state[r.running]
	if r.running && r.svc.Version.Version != "" {
		service = r.svc.Version.Version + ", running"
	}
	fact("PC service", service)
	fact("USB", r.usb)
	if r.running {
		fact("DNS", state[r.svc.DNS.Running])
		fact("SSH proxy", state[r.svc.SSH.Running])
	}
}

// showDoctor keeps passing checks quiet and puts each hint under the check it repairs.
func (p *page) showDoctor(checks []object, usb, route string, repaired bool) {
	if repaired {
		p.text("Restored the data and app directories and the launcher files.")
		p.gap()
	}
	faults := map[string]string{
		"Desktop":                          "not installed",
		"Electron " + runtimecheck.Version: "not ready",
		"Data permissions":                 "not writable",
		"PC service":                       "not running",
		"Device discovery":                 "no box found",
	}
	failed := map[string]bool{}
	for _, check := range checks {
		name, hint := check["name"].(string), check["hint"].(string)
		result, fault := "ok", faults[name]
		if strings.HasPrefix(name, "USB") {
			name, fault = "USB", usb
			if usb != "configured" {
				result = "not in use"
			}
		}
		if check["ok"] == true {
			p.row(cell{name, p.Quiet}, 19, cell{result, p.Quiet})
			continue
		}
		failed[name] = true
		p.row(cell{name, p.Bold}, 19, cell{fault, p.Fault}, plain(hint))
	}
	p.gap()
	if len(failed) == 0 {
		p.text(fmt.Sprintf("All %d checks passed.", len(checks)))
		p.print()
		return
	}
	verb, next := "need", "Connect the box and run `tiinyos doctor` again."
	if len(failed) == 1 {
		verb = "needs"
	}
	switch {
	case failed["Data permissions"] && !repaired:
		next = "Run `tiinyos doctor --fix` first."
	case failed["Desktop"] || failed["Electron "+runtimecheck.Version] || failed["PC service"]:
		next = "Run `tiinyos`, then `tiinyos doctor` again."
	}
	p.text(fmt.Sprintf("%d of %d checks %s attention. %s", len(failed), len(checks), verb, next))
	p.print()
}

func (p *page) showUpdates(app string, rows []updateRow) {
	incomplete := false
	for _, r := range rows {
		installed, latest := r.Installed, strings.TrimPrefix(r.Latest, "v")
		var values []cell
		switch {
		case r.Available && installed == "":
			values = append(values, cell{"not installed, " + latest + " available", p.Bold}, plain("Run `tiinyos` to install it."))
		case r.Available:
			values = append(values, cell{installed + " to " + latest, p.Bold})
			if r.Component == "launcher" {
				values = append(values, plain("Run `tiinyos update` to install it."))
			} else if _, err := os.Lstat(filepath.Join(app, ".pinned")); err == nil {
				values = append(values, plain("Updates are off. Run `tiinyos unpin` to allow them."))
			} else {
				values = append(values, plain("The next start of `tiinyos` installs it."))
			}
		case r.Error != "":
			values = append(values, plain(displayVersion(installed)))
		default:
			values = append(values, plain(installed+", current"))
		}
		if r.Error != "" {
			incomplete = true
			values = append(values, cell{r.Error, p.Fault})
		}
		p.row(cell{strings.ToUpper(r.Component[:1]) + r.Component[1:], p.Quiet}, 11, values...)
	}
	if incomplete {
		p.gap()
		p.text("Check the network, then run `tiinyos update --check` again.")
	}
	p.print()
}

// agentSummaries fit next to the names at 80 columns.
var agentSummaries = map[string]string{
	"tiiny-meeting":  "Meeting recorder with live speech to text",
	"tiiny-studio":   "Images, audio, music and text from documents",
	"opencode":       "Coding agent for the terminal",
	"pi":             "Small, extensible terminal coding agent",
	"goose":          "General agent that edits, runs and tests code",
	"cline":          "Coding agent in a desktop app",
	"oh-my-pi":       "Coding agent with a debugger",
	"gauntlet":       "Review runs for a Git repository",
	"microagent":     "Coding agent for the box's default model",
	"tradingagents":  "Agents that debate trading decisions",
	"decepticon":     "Red-team engagements, needs Docker",
	"zcode":          "Coding agents for local and remote projects",
	"craft-anything": "Desktop workbench for creative tools",
	"learnharness":   "Adaptive lessons and practice",
	"genoffice":      "Documents, spreadsheets and slide decks",
	"coopanion":      "A companion on your desktop",
	"hermes":         "Personal agent that works across sessions",
	"memmy":          "Shared memory hub for agents",
}

func (p *page) showAgents(items []object, installed map[string]bool) {
	names, versions, longest := 0, 0, 0
	for _, row := range items {
		names = max(names, len(row["name"].(string)))
		longest = max(longest, len(agentSummaries[row["name"].(string)]))
		versions = max(versions, len(strings.TrimPrefix(row["version"].(string), "v")))
	}
	list := func(have bool) (found bool) {
		for _, row := range items {
			name, v := row["name"].(string), strings.TrimPrefix(row["version"].(string), "v")
			if installed[name] != have {
				continue
			}
			found = true
			text := fmt.Sprintf("%-*s   %s", names, name, p.Quiet(v))
			if names+versions+6+longest <= p.width() {
				text += strings.Repeat(" ", versions-len(v)+3) + agentSummaries[name]
			}
			p.line(text)
		}
		return found
	}
	if len(installed) == 0 {
		list(false)
		p.gap()
		p.text("Install one with `tiinyos agents install NAME`.")
	} else {
		p.line(p.Bold("Installed"))
		p.indent += 2
		list(true)
		p.indent -= 2
		p.gap()
		p.line(p.Bold("Available"))
		p.indent += 2
		if !list(false) {
			p.text("All agents are installed.")
		}
		p.indent -= 2
		p.gap()
		p.text("Start one with `tiinyos agents run NAME`. Install one with `tiinyos agents install NAME`.")
	}
	p.print()
}
