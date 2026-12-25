package main

import (
	"fmt"
	"math"
	"net/url"
	"os"
	"os/signal"
	"strings"
	"sync"
	"syscall"
	"time"
	"unicode/utf8"

	"fetch/terminal"
)

const (
	redrawEvery = 100 * time.Millisecond
	// The rate covers this much of the past, so a stall shows within seconds.
	rateWindow = 5 * time.Second
	barColumns = 40
)

// A meter reports one artifact. On a terminal it owns a single line that is redrawn
// from the first byte until done or stop. Elsewhere it draws nothing.
type meter struct {
	name    string
	started func(total int64) // Called once the server accepts a download. May be nil.
	screen  *terminal.Screen
	measure func() (done, total int64) // Replaces count for transfers made by another process.

	// lineLock guards the rest.
	host        string
	phase       string
	began       time.Time // When the transfer began.
	since       time.Time // When the phase began.
	total       int64     // Negative while the server has not said.
	received    int64
	kept        int64 // Bytes saved by an earlier attempt.
	points      []point
	rate        float64
	rated       time.Time
	quit        chan struct{}
	interrupted chan os.Signal
}

type point struct {
	at   time.Time
	done int64
}

var (
	lineLock sync.Mutex
	line     *meter // The meter on screen.
)

func logf(format string, args ...any) {
	above(fmt.Sprintf("fetch: "+format+"\n", args...))
}

// above prints text without breaking the line in progress.
func above(text string) {
	lineLock.Lock()
	defer lineLock.Unlock()
	if line == nil {
		fmt.Fprint(os.Stderr, text)
		return
	}
	fmt.Fprint(os.Stderr, "\r\x1b[K", text)
	line.draw(time.Now())
}

func watch(name string) *meter {
	m := &meter{name: name, total: -1}
	if screen := terminal.On(os.Stderr); screen != nil && screen.Moves {
		m.name, m.screen = screen.Clean(name), screen
	}
	return m
}

// begin starts a transfer. total is negative when unknown.
func (m *meter) begin(source string, total int64) {
	if m.started != nil {
		m.started(total)
	}
	if m.screen == nil {
		return
	}
	lineLock.Lock()
	defer lineLock.Unlock()
	if u, err := url.Parse(source); err == nil {
		m.host = m.screen.Clean(u.Hostname())
	}
	m.total, m.received, m.points, m.rate, m.rated = total, 0, nil, 0, time.Time{}
	m.began = time.Now()
	m.show("")
}

// work names what follows the transfer, such as unpacking.
func (m *meter) work(phase string) {
	if m.screen != nil {
		lineLock.Lock()
		defer lineLock.Unlock()
		m.show(phase)
	}
}

func (m *meter) show(phase string) {
	m.phase, m.since = phase, time.Now()
	if m.quit == nil {
		line, m.quit, m.interrupted = m, make(chan struct{}), make(chan os.Signal, 1)
		signal.Notify(m.interrupted, syscall.SIGINT, syscall.SIGTERM)
		go m.run(m.quit, m.interrupted)
	}
	m.draw(m.since)
}

func (m *meter) run(quit chan struct{}, interrupted chan os.Signal) {
	tick := time.NewTicker(redrawEvery)
	defer tick.Stop()
	for {
		select {
		case <-quit:
			return
		case s := <-interrupted:
			// Leave the shell a fresh line, then die of the signal as before.
			m.stop()
			signal.Reset(s)
			syscall.Kill(os.Getpid(), s.(syscall.Signal))
			return
		case now := <-tick.C:
			lineLock.Lock()
			if line == m {
				m.draw(now)
			}
			lineLock.Unlock()
		}
	}
}

// Write counts bytes that reached the disk.
func (m *meter) Write(p []byte) (int, error) {
	if m.screen != nil {
		lineLock.Lock()
		m.received += int64(len(p))
		lineLock.Unlock()
	}
	return len(p), nil
}

// done leaves a closing word such as "installed" on the line, or logs it without one.
func (m *meter) done(word string) {
	lineLock.Lock()
	shown := m.quit != nil
	lineLock.Unlock()
	if !shown {
		logf("%s %s", word, m.name)
		return
	}
	m.finish(func() (string, string) {
		if m.host == "" {
			return word, ""
		}
		return word, size(m.received-m.kept) + " from " + m.host + " in " + span(time.Since(m.began))
	})
}

// stop closes an unfinished line. It does nothing after done.
func (m *meter) stop() {
	m.finish(func() (string, string) {
		switch {
		case m.phase != "":
			return "stopped", "while " + m.phase
		case m.received == m.kept && m.total < 0: // The server never sent the file.
			return "", ""
		}
		return "stopped", "at " + amount(m.received, m.total)
	})
}

func (m *meter) finish(outcome func() (word, detail string)) {
	lineLock.Lock()
	defer lineLock.Unlock()
	if m.quit == nil {
		return
	}
	if m.measure != nil {
		m.received, m.total = m.measure()
	}
	signal.Stop(m.interrupted)
	close(m.quit)
	m.quit, line = nil, nil
	word, detail := outcome()
	if word == "" {
		fmt.Fprint(os.Stderr, "\r\x1b[K")
		return
	}
	text := strings.TrimSpace(m.label() + "   " + word + " " + detail)
	if width := terminal.Width(os.Stderr); utf8.RuneCountInString(text)+2 >= width {
		text = clip(m.name+" "+word, width-3)
	}
	fmt.Fprint(os.Stderr, "\r\x1b[K  ", text, "\n")
}

func (m *meter) draw(now time.Time) {
	if m.measure != nil {
		m.received, m.total = m.measure()
	}
	m.sample(now)
	fmt.Fprint(os.Stderr, "\r\x1b[K", m.render(terminal.Width(os.Stderr), now))
}

func (m *meter) sample(now time.Time) {
	if len(m.points) == 0 {
		m.kept = m.received
	}
	m.points = append(m.points, point{now, m.received})
	for len(m.points) > 2 && now.Sub(m.points[0].at) > rateWindow {
		m.points = m.points[1:]
	}
	first := m.points[0]
	// Twice a second is often enough to read.
	if past := now.Sub(first.at); past >= 500*time.Millisecond && now.Sub(m.rated) >= 500*time.Millisecond {
		m.rate, m.rated = float64(m.received-first.done)/past.Seconds(), now
	}
}

// label pads names so that consecutive lines align.
func (m *meter) label() string { return fmt.Sprintf("  %-15s", m.name) }

// render fits the line in width columns. The rate goes first, then the bar, the time
// left, and last the amounts, which become a percentage.
func (m *meter) render(width int, now time.Time) string {
	width-- // A character in the last column wraps on some terminals.
	label := m.label()
	if m.phase != "" {
		text := label + "   " + m.phase
		if past := now.Sub(m.since); past >= 2*time.Second {
			text += " for " + span(past)
		}
		return clip(text, width)
	}
	have := amount(m.received, m.total)
	rate := fmt.Sprintf("  %9s", "")
	left := fmt.Sprintf("  %-11s", "")
	if !m.rated.IsZero() {
		rate = fmt.Sprintf("  %9s", size(int64(m.rate))+"/s")
		if m.rate < 1 {
			left = "  waiting    "
		} else if m.total >= m.received {
			left = fmt.Sprintf("  %-11s", span(time.Duration(math.Ceil(float64(m.total-m.received)/m.rate))*time.Second)+" left")
		}
	}
	if m.total <= 0 {
		return firstFit(width, fmt.Sprintf("%s   %6s%s", label, have, rate), "  "+m.name+"  "+have, have)
	}
	have = fmt.Sprintf("%*s", len(amount(m.total, m.total)), have)
	part := min(float64(m.received)/float64(m.total), 1)
	for _, tail := range []string{have + rate + left, have + left} {
		if room := width - len(label) - 3 - 2 - len(tail); room >= 10 {
			return label + "   " + m.bar(min(room, barColumns), part) + "  " + tail
		}
	}
	percent := fmt.Sprintf("%d%%", int(part*100))
	return firstFit(width, "  "+m.name+"  "+have+strings.TrimRight(left, " "), "  "+m.name+"  "+have, m.name+" "+percent, percent)
}

func firstFit(width int, texts ...string) string {
	for _, text := range texts {
		if utf8.RuneCountInString(text) <= width {
			return text
		}
	}
	return clip(texts[len(texts)-1], width)
}

func (m *meter) bar(columns int, part float64) string {
	if !m.screen.Unicode {
		full := int(part * float64(columns-2))
		return "[" + strings.Repeat("=", full) + strings.Repeat(" ", columns-2-full) + "]"
	}
	half := int(part * float64(2*columns))
	full := strings.Repeat("━", half/2)
	if half%2 == 1 {
		full += "╸"
	}
	return full + m.screen.Quiet(strings.Repeat("─", columns-(half+1)/2))
}

func clip(text string, width int) string {
	runes := []rune(text)
	return string(runes[:max(min(len(runes), width), 0)])
}

// Sizes are decimal, like the ones publishers print.
func size(n int64) string {
	switch {
	case n < 1e6:
		return fmt.Sprintf("%d kB", n/1e3)
	case n < 9.95e6:
		return fmt.Sprintf("%.1f MB", float64(n)/1e6)
	}
	return fmt.Sprintf("%.0f MB", float64(n)/1e6)
}

func amount(done, total int64) string {
	switch {
	case total <= 0:
		return size(done)
	case total < 1e6:
		return fmt.Sprintf("%d of %d kB", done/1e3, total/1e3)
	case total < 9.95e6:
		return fmt.Sprintf("%.1f of %.1f MB", float64(done)/1e6, float64(total)/1e6)
	case done >= total:
		return fmt.Sprintf("%.0f of %.0f MB", float64(done)/1e6, float64(total)/1e6)
	}
	return fmt.Sprintf("%d of %.0f MB", done/1e6, float64(total)/1e6)
}

func span(d time.Duration) string {
	seconds := max(int(d.Round(time.Second).Seconds()), 1)
	switch {
	case seconds < 60:
		return fmt.Sprintf("%d s", seconds)
	case seconds < 3600:
		return fmt.Sprintf("%d min", (seconds+30)/60)
	}
	return fmt.Sprintf("%d h %d min", seconds/3600, seconds%3600/60)
}
