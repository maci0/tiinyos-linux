package main

import (
	"fmt"
	"slices"
	"strings"
)

var shells = []string{"bash", "zsh", "fish"}

func complete(shell string) {
	if !slices.Contains(shells, shell) {
		usageError("completion requires bash, zsh or fish")
	}
	choices := map[string][]string{"completion": shells, "update": {"--check"}, "doctor": {"--fix"}, "status": {"--watch"}, "agents rollback": deviceNames}
	for _, cmd := range commands {
		words := strings.Fields(cmd.Name)
		for i, w := range words {
			key := strings.Join(words[:i], " ")
			if !slices.Contains(choices[key], w) {
				choices[key] = append(choices[key], w)
			}
		}
	}
	choices[""] = append(choices[""], "--help", "--version", "--json", "--output")
	choices["schema"] = choices[""]
	choices["help"] = choices[""]
	var agents []string
	for _, row := range agentList() {
		agents = append(agents, row["name"].(string))
	}
	for _, action := range []string{"install", "update", "uninstall", "run"} {
		choices["agents "+action] = agents
	}
	for _, action := range []string{"install", "uninstall"} {
		choices["agents device "+action] = deviceNames
	}
	var keys []string
	for k := range choices {
		keys = append(keys, k)
	}
	slices.Sort(keys)
	switch shell {
	case "bash":
		fmt.Println(`_tiinyos() {
  local cur="${COMP_WORDS[COMP_CWORD]}" choices
  case "${COMP_WORDS[*]:1:COMP_CWORD-1}" in`)
	case "zsh":
		fmt.Println(`#compdef tiinyos
_tiinyos() {
  local choices
  case "${(j: :)words[2,CURRENT-1]}" in`)
	case "fish":
		fmt.Println(`function __tiinyos_complete
  set -l args (commandline -opc)
  set -e args[1]
  switch (string join ' ' -- '' $args | string trim)`)
	}
	for _, key := range keys {
		words := strings.Join(choices[key], " ")
		if shell == "fish" {
			fmt.Printf("    case '%s'\n      printf '%%s\\n' %s\n", key, words)
		} else {
			fmt.Printf("    '%s') choices='%s' ;;\n", key, words)
		}
	}
	switch shell {
	case "bash":
		fmt.Println(`  esac
  COMPREPLY=($(compgen -W "$choices" -- "$cur"))
}
complete -F _tiinyos tiinyos`)
	case "zsh":
		fmt.Println(`  esac
  compadd -- ${=choices}
}
compdef _tiinyos tiinyos`)
	case "fish":
		fmt.Println(`  end
end
complete -c tiinyos -f -a '(__tiinyos_complete)'`)
	}
}
