package main

import (
	"context"
	"fmt"
	"os"
	"os/signal"
	"slices"
	"strings"
	"syscall"
	"time"
)

const (
	watchEvery = time.Second
	lightStep  = 70 * time.Millisecond
	keptEvents = 5
)

type event struct {
	at       time.Time
	headline string
}

// watchStatus redraws the readout until a signal, then leaves the last one on the
// ordinary screen. A terminal that cannot redraw gets a new readout for each change.
func watchStatus(root string) int {
	if structured || openPage() == nil {
		fail(2, "usage", "status --watch needs a terminal", "Use 'tiinyos status --json' in a script.")
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM, syscall.SIGHUP)
	defer stop()
	signal.Ignore(syscall.SIGTSTP) // Suspending would leave the shell on the alternate screen.

	// Reads run apart from drawing, so a service that hangs does not delay Ctrl+C.
	readings := make(chan reading)
	go func() {
		for {
			readings <- readStatus(root)
			time.Sleep(watchEvery)
		}
	}()

	moves := openPage().Moves
	if moves {
		fmt.Print("\x1b[?1049h\x1b[?25l")
	}
	var last reading
	var events []event
	seen := false
	for {
		select {
		case <-ctx.Done():
			if moves {
				fmt.Print("\x1b[?25h\x1b[?1049l")
				if p := openPage(); p != nil && seen {
					p.showStatus(last, markWidth)
					p.showEvents(events)
					p.print()
				}
			}
			return 0
		case now := <-readings:
			before, _ := last.headline()
			headline, _ := now.headline()
			changed := headline != before
			if seen && changed {
				events = append(events, event{time.Now(), headline})
				events = events[max(0, len(events)-keptEvents):]
			}
			if !moves {
				if p := openPage(); p != nil && (!seen || changed) {
					p.showStatus(now, markWidth)
					p.print()
				}
			} else {
				lit := markWidth
				if now.route != "" && last.route == "" {
					lit = 1
				}
				for ; lit < markWidth; lit++ {
					drawWatch(now, lit, events)
					time.Sleep(lightStep)
				}
				drawWatch(now, markWidth, events)
			}
			last, seen = now, true
		}
	}
}

// drawWatch opens the page again each time, so it follows the size of the window.
func drawWatch(r reading, lit int, events []event) {
	p := openPage()
	if p == nil {
		return
	}
	p.showStatus(r, lit)
	p.showEvents(events)
	p.gap()
	p.line(p.Quiet("Press Ctrl+C to stop."))
	lines := strings.Split("\n"+strings.TrimSuffix(p.out.String(), "\n"), "\n")
	lines = lines[:min(len(lines), p.Height)]
	fmt.Print("\x1b[H" + strings.Join(lines, "\x1b[K\n") + "\x1b[K\x1b[J")
}

// showEvents puts the newest first, since a short window cuts off the end.
func (p *page) showEvents(events []event) {
	if len(events) == 0 {
		return
	}
	p.gap()
	p.line(p.Bold("Changes"))
	for _, e := range slices.Backward(events) {
		p.row(cell{e.at.Format(time.TimeOnly), p.Quiet}, statusColumn, plain(e.headline))
	}
}
