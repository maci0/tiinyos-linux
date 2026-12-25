package terminal

import (
	"slices"
	"strings"
	"testing"
)

func TestWrapKeepsCommandsWhole(t *testing.T) {
	s := &Screen{Width: 80, Moves: true, Unicode: true, styles: true}
	for _, test := range []struct {
		text  string
		width int
		want  []string
	}{
		{"Run `tiinyos doctor` to look again.", 16, []string{"Run", "\x1b[1mtiinyos doctor\x1b[0m", "to look again."}},
		{"Run `tiinyos doctor` now.", 80, []string{"Run \x1b[1mtiinyos doctor\x1b[0m now."}},
		{"Run `tiinyos agents list` now.", 10, []string{"Run", "tiinyos", "agents", "list now."}},
		{"größer für", 6, []string{"größer", "für"}},
		{"", 10, nil},
	} {
		if got := s.Wrap(test.text, test.width); !slices.Equal(got, test.want) {
			t.Errorf("Wrap(%q, %d) = %q, want %q", test.text, test.width, got, test.want)
		}
	}
}

func TestCleanDropsControlCharacters(t *testing.T) {
	hostile := "a\x1b[31mb\rc\nd\u202ee\x07"
	if got := (&Screen{Unicode: true}).Clean(hostile); got != "a[31mbcde" {
		t.Errorf("Clean = %q", got)
	}
	if got := (&Screen{}).Clean("Tiiny’s “box” é"); got != `Tiiny's "box" ?` {
		t.Errorf("ASCII Clean = %q", got)
	}
}

func TestLocaleOrder(t *testing.T) {
	for _, test := range []struct {
		all, ctype, lang string
		want             bool
	}{
		{"", "", "en_US.UTF-8", true},
		{"C", "en_US.UTF-8", "en_US.UTF-8", false},
		{"", "de_DE.utf8", "C", true},
		{"", "", "", false},
	} {
		t.Setenv("LC_ALL", test.all)
		t.Setenv("LC_CTYPE", test.ctype)
		t.Setenv("LANG", test.lang)
		if got := utf8Locale(); got != test.want {
			t.Errorf("%+v: %v", test, got)
		}
	}
}

func FuzzWrap(f *testing.F) {
	f.Add("Run `tiinyos doctor` and `", 12)
	f.Add("```\x00`a b`", 1)
	f.Fuzz(func(t *testing.T, text string, width int) {
		s := &Screen{Unicode: true}
		for _, line := range s.Wrap(text, width) {
			if strings.ContainsFunc(line, func(r rune) bool { return r < ' ' }) {
				t.Fatalf("control character in %q", line)
			}
		}
	})
}
