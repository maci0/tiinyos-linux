package main

import (
	"fmt"
	"slices"
	"strings"
)

// Help for a person. Names, arguments and descriptions come from commands, which also
// feeds the schema and the help that scripts read. Summaries fit one line at 80 columns.
var helpGroups = []struct {
	title    string
	commands [][2]string
}{
	{"Desktop", [][2]string{
		{"desktop", "Open the desktop"},
	}},
	{"Agents", [][2]string{
		{"agents list", "List agents and their versions"},
		{"agents install", "Install an agent"},
		{"agents update", "Update an agent"},
		{"agents rollback", "Return to an older Gauntlet or Microagent"},
		{"agents uninstall", "Remove an agent without asking"},
		{"agents run", "Start an agent"},
		{"agents device install", "Install Gauntlet or Microagent on the box"},
		{"agents device uninstall", "Remove either one from the box"},
	}},
	{"Models and stores", [][2]string{
		{"models export", "Compile a checkpoint with tiiny-export"},
		{"models convert", "Convert Hugging Face weights on the box"},
		{"stores refresh", "Fetch new Agent and Model Store listings"},
	}},
	{"Diagnostics", [][2]string{
		{"status", "Show the connection, versions and services"},
		{"doctor", "Find problems and how to fix them"},
		{"support", "Print a JSON report to share"},
	}},
	{"Versions", [][2]string{
		{"update", "Install the newest launcher"},
		{"pin", "Stay on an installed desktop version"},
		{"rollback", "Pin the nearest older desktop"},
		{"unpin", "Allow automatic desktop updates again"},
		{"version", "Print the launcher version"},
	}},
	{"Shell and scripts", [][2]string{
		{"completion", "Print completions for bash, zsh or fish"},
		{"schema", "Describe the commands as JSON"},
		{"help", "Show help for one command"},
	}},
}

// The overview shows the first of these.
const overviewExamples = 10

var helpExamples = []struct{ topic, command, note string }{
	{"desktop", "tiinyos", "Open the desktop"},
	{"status", "tiinyos status", "See if the box is connected"},
	{"doctor", "tiinyos doctor --fix", "Repair files, then check"},
	{"update", "tiinyos update", "Install the newest launcher"},
	{"update", "tiinyos update --check", "Compare both release channels"},
	{"agents install", "tiinyos agents install gauntlet --dry-run", "Preview an installation"},
	{"agents install", "tiinyos agents install gauntlet", "Install an agent"},
	{"agents run", "tiinyos agents run gauntlet --help", "Pass arguments to an agent"},
	{"agents list", "tiinyos agents list --json", "List releases for a script"},
	{"schema", "tiinyos schema agents list", "Describe one command as JSON"},
	{"desktop", "tiinyos -- --disable-gpu", "Pass a switch to the desktop"},
	{"status", "tiinyos status --watch", "Follow the connection"},
	{"status", "tiinyos status --json", "The same for a script"},
	{"support", "tiinyos support > report.json", "Save a report to share"},
	{"pin", "tiinyos pin 1.1.5", "Stay on version 1.1.5"},
	{"models convert", "tiinyos models convert OWNER/REPO --check", "Compare without importing"},
	{"models export", "tiinyos models export qwen4_35b_a3b checkpoint package", "Hybrid text generation"},
	{"models export", "tiinyos models export muse_glimmer_1_5_30b checkpoint package --context-length 128K", "Pass extra flags to tiiny-export"},
	{"completion", "source <(tiinyos completion bash)", "Load completions in this shell"},
}

// Arguments the schema lists without a description.
var argHelp = map[string]string{
	"doctor --fix":              "Restore the data and app directories and the launcher files, then check.",
	"models convert --check":    "Compare metadata without importing.",
	"models export TYPE":        "Model type, such as qwen4_35b_a3b.",
	"models export CHECKPOINT":  "Directory with config.json and the weights.",
	"models export OUTPUT":      "New directory for the compiled package.",
	"models convert OWNER/REPO": "Repository on Hugging Face.",
	"pin VERSION":               "An installed desktop version, such as 1.1.5.",
	"status --watch":            "Redraw on a terminal and list changes until Ctrl+C.",
	"update --check":            "Compare both release channels. Nothing is installed.",
}

func (c command) syntax(optional bool) string {
	text := c.Name
	for _, arg := range c.Args {
		name := arg["name"].(string)
		switch {
		case arg["required"] == true:
			text += " " + name
		case arg["type"] == "string[]":
			text += " [" + name + "...]"
		case optional:
			text += " [" + name + "]"
		}
	}
	return text
}

func (p *page) showHelp(target string, selected []command) {
	switch {
	case target == "":
		p.showOverview()
	case len(selected) == 1:
		p.showCommand(selected[0])
	default:
		p.text("`tiinyos " + target + " COMMAND`")
		p.gap()
		p.commandRows(target)
		p.examples(target, 4)
		p.gap()
		p.text("`tiinyos " + target + " COMMAND --help` shows the arguments of one command.")
	}
	p.print()
}

func (p *page) showOverview() {
	p.text(description)
	p.gap()
	p.text("Usage: `tiinyos [OPTIONS] [COMMAND]`")
	for _, group := range helpGroups {
		p.heading(group.title)
		for _, row := range group.commands {
			p.commandRows(row[0])
		}
	}
	p.heading("Options")
	p.indented(func() {
		for _, option := range [][2]string{
			{"-h, --help", "Show help for a command"},
			{"-V, --version", "Print the launcher version"},
			{"-o, --output text|json", "Choose the format, text by default"},
			{"--json", "Same as --output json"},
		} {
			p.row(plain(option[0]), 31, plain(option[1]))
		}
	})
	p.examples("", overviewExamples)
	p.gap()
	p.text("Put launcher options before the agent name in `agents run`. Everything after the name goes to the agent, and everything after `--` goes to the desktop.")
	p.gap()
	p.text("Exit codes: 0 success, 1 failure, 2 usage, 3 doctor findings, 4 incomplete update check. The desktop and agents pass their own through.")
	p.gap()
	p.text("https://github.com/maci0/tiinyos-linux")
}

func (p *page) showCommand(c command) {
	p.text("`tiinyos " + c.syntax(true) + "`")
	p.gap()
	about, _, _ := strings.Cut(c.Description, " --") // The list below covers options.
	p.text(about)
	type entry struct{ name, text string }
	var rows []entry
	for _, arg := range c.Args {
		name := arg["name"].(string)
		text, _ := arg["description"].(string)
		if text == "" {
			text = argHelp[c.Name+" "+name]
		}
		if choices, ok := arg["enum"].([]string); ok && text == "" {
			last := len(choices) - 1
			text = strings.Join(choices[:last], ", ") + " or " + choices[last] + "."
		}
		rows = append(rows, entry{name, text})
	}
	if c.Kind == "data" && c.Schema == nil {
		rows = append(rows, entry{"--json", "Print the result as JSON."})
	}
	if len(rows) > 0 {
		p.gap()
		column := 0
		for _, row := range rows {
			column = max(column, len(row.name)+3)
		}
		p.indented(func() {
			for _, row := range rows {
				p.row(plain(row.name), column, plain(row.text))
			}
		})
	}
	for _, outcome := range c.Outcomes {
		p.gap()
		p.text(map[string]string{
			"attention_needed": "Exits with status 3 when a check needs attention.",
			"incomplete_check": "Exits with status 4 when a lookup fails.",
		}[outcome])
	}
	p.examples(c.Name, 3)
}

func (p *page) heading(title string) {
	p.gap()
	p.line(p.Bold(title))
}

func (p *page) indented(body func()) {
	p.indent += 2
	body()
	p.indent -= 2
}

func within(name, topic string) bool {
	return topic == "" || name == topic || strings.HasPrefix(name, topic+" ")
}

// commandRows lists the commands under a topic. Arguments that do not fit the column are
// left to the help of that command.
func (p *page) commandRows(topic string) {
	const column = 31
	p.indented(func() {
		for _, group := range helpGroups {
			for _, row := range group.commands {
				if !within(row[0], topic) {
					continue
				}
				c := commands[slices.IndexFunc(commands, func(c command) bool { return c.Name == row[0] })]
				name := c.syntax(false)
				if len(name) > column-2 {
					name = c.Name
				}
				p.row(plain(name), column, plain(row[1]))
			}
		}
	})
}

func (p *page) examples(topic string, limit int) {
	var rows [][2]string
	column := 0
	for _, example := range helpExamples {
		if len(rows) < limit && within(example.topic, topic) {
			rows = append(rows, [2]string{example.command, example.note})
			column = max(column, len(example.command)+3)
		}
	}
	if len(rows) == 0 {
		return
	}
	p.heading(map[bool]string{true: "Example", false: "Examples"}[len(rows) == 1])
	p.indented(func() {
		for _, row := range rows {
			p.row(plain(row[0]), column, plain(row[1]))
		}
	})
}

func (p *page) sayPreview(action, name, target string) {
	place := map[string]string{"linux": "this computer", "device": "the connected Tiiny"}[target]
	verb, link := action, "on"
	switch action {
	case "rollback":
		verb = "roll back"
	case "uninstall":
		link = "from"
	}
	p.say(fmt.Sprintf("Would %s %s %s %s. Nothing has changed.", verb, name, link, place))
}
