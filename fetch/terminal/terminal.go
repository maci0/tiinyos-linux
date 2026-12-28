// Package terminal formats text for people at terminals. Callers keep plain output for
// files and pipes.
package terminal

import (
	"os"
	"regexp"
	"strings"
	"syscall"
	"unicode"
	"unicode/utf8"
	"unsafe"
)

// Screen is what one open terminal can show.
type Screen struct {
	Width   int
	Height  int
	Moves   bool // Lines can be redrawn in place.
	Unicode bool
	styles  bool
	light   string
}

// On returns the terminal behind f, or nil for anything else.
func On(f *os.File) *Screen {
	width, height := size(f)
	if width == 0 {
		return nil
	}
	term := os.Getenv("TERM")
	s := &Screen{Width: width, Height: height, Moves: term != "" && term != "dumb", Unicode: utf8Locale()}
	s.styles = s.Moves && os.Getenv("NO_COLOR") == ""
	// #ffb03a, or the nearest entry of the 256 and 16 color palettes.
	switch {
	case os.Getenv("COLORTERM") == "truecolor" || os.Getenv("COLORTERM") == "24bit":
		s.light = "38;2;255;176;58"
	case strings.Contains(term, "256color"):
		s.light = "38;5;215"
	default:
		s.light = "33"
	}
	return s
}

// Width returns the columns of the terminal behind f, or 0 for anything else.
func Width(f *os.File) int {
	width, _ := size(f)
	return width
}

func size(f *os.File) (columns, rows int) {
	var size struct{ rows, columns, x, y uint16 }
	if _, _, err := syscall.Syscall(syscall.SYS_IOCTL, f.Fd(), syscall.TIOCGWINSZ, uintptr(unsafe.Pointer(&size))); err != 0 {
		return 0, 0
	}
	// Serial lines and some CI terminals report no size.
	if size.columns == 0 {
		size.columns = 80
	}
	if size.rows == 0 {
		size.rows = 24
	}
	return int(size.columns), int(size.rows)
}

func utf8Locale() bool {
	for _, name := range []string{"LC_ALL", "LC_CTYPE", "LANG"} {
		if value := strings.ToLower(os.Getenv(name)); value != "" {
			return strings.Contains(value, "utf-8") || strings.Contains(value, "utf8")
		}
	}
	return false
}

func (s *Screen) style(code, text string) string {
	if !s.styles || text == "" {
		return text
	}
	return "\x1b[" + code + "m" + text + "\x1b[0m"
}

func (s *Screen) Bold(text string) string { return s.style("1", text) }

// Quiet is for text a person can skip.
func (s *Screen) Quiet(text string) string { return s.style("2", text) }
func (s *Screen) Fault(text string) string { return s.style("1;31", text) }

// Light is amber. It means the box is connected and marks nothing else.
func (s *Screen) Light(text string) string { return s.style(s.light, text) }

var ascii = strings.NewReplacer("’", "'", "‘", "'", "“", `"`, "”", `"`, "–", "-", "…", "...")

// Clean removes control characters, and characters the locale cannot show.
func (s *Screen) Clean(text string) string {
	if !s.Unicode {
		text = ascii.Replace(text)
	}
	return strings.Map(func(r rune) rune {
		switch {
		case !unicode.IsPrint(r):
			return -1
		case r > unicode.MaxASCII && !s.Unicode:
			return '?'
		}
		return r
	}, text)
}

var command = regexp.MustCompile("`[^`]*`")

// Wrap breaks text into lines of at most width columns. A command in backticks turns
// bold and stays on one line when it fits.
func (s *Screen) Wrap(text string, width int) []string {
	const joint = "\x00"
	text = command.ReplaceAllStringFunc(s.Clean(text), func(c string) string {
		if len(c)-2 > width {
			return strings.Trim(c, "`")
		}
		return strings.ReplaceAll(c, " ", joint)
	})
	columns := func(word string) int { return utf8.RuneCountInString(word) - strings.Count(word, "`") }
	var lines []string
	used := 0
	for _, word := range strings.Fields(text) {
		if n := columns(word); used > 0 && used+1+n <= width {
			lines[len(lines)-1] += " " + word
			used += 1 + n
		} else {
			lines = append(lines, word)
			used = n
		}
	}
	for i, line := range lines {
		lines[i] = command.ReplaceAllStringFunc(line, func(c string) string {
			return s.Bold(strings.ReplaceAll(strings.Trim(c, "`"), joint, " "))
		})
	}
	return lines
}
