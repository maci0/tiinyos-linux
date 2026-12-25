package main

import (
	"fmt"
	"os"
	"strings"
	"unicode/utf8"

	"fetch/terminal"
)

// A page is one readout for a person at a terminal. openPage returns nil for pipes, files
// and JSON, whose output is a stable interface that pages never change.
type page struct {
	*terminal.Screen
	out    strings.Builder
	indent int
}

func openPage() *page {
	if structured {
		return nil
	}
	screen := terminal.On(os.Stdout)
	if screen == nil {
		return nil
	}
	return &page{Screen: screen, indent: 2}
}

// width is the room for text. Long lines are hard to read, so wide terminals keep a margin.
func (p *page) width() int { return max(min(p.Width, 100)-p.indent-2, 20) }

func (p *page) gap() { p.out.WriteByte('\n') }

func (p *page) line(styled string) {
	fmt.Fprintf(&p.out, "%*s%s\n", p.indent, "", styled)
}

func (p *page) text(text string) {
	for _, line := range p.Wrap(text, p.width()) {
		p.line(line)
	}
}

type cell struct {
	text  string
	style func(string) string
}

func plain(text string) cell { return cell{text, func(s string) string { return s }} }

// row puts values in a column next to a label, each on its own lines. Without room for a
// column they go below the label.
func (p *page) row(label cell, column int, values ...cell) {
	name := p.Clean(label.text)
	used := utf8.RuneCountInString(name)
	name = label.style(name)
	if room := p.width() - column; room < 22 {
		p.line(name)
		column, used = 2, -1
	} else if used+2 > column {
		p.line(name)
		used = -1
	}
	for _, value := range values {
		for _, line := range p.Wrap(value.text, p.width()-column) {
			if used >= 0 {
				p.line(name + strings.Repeat(" ", column-used) + value.style(line))
				used = -1
			} else {
				p.line(strings.Repeat(" ", column) + value.style(line))
			}
		}
	}
	if used >= 0 {
		p.line(name)
	}
}

func (p *page) print() { fmt.Print("\n" + p.out.String() + "\n") }

// say prints the outcome of a command that changed something.
func (p *page) say(text string) {
	for _, line := range p.Wrap(text, min(p.Width, 100)-1) {
		fmt.Println(line)
	}
}
