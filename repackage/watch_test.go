package main

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"testing"
	"time"

	"fetch/terminal/terminaltest"
)

// A box that is plugged in while the readout is open lights the bar column by column.
func TestWatchFollowsTheConnection(t *testing.T) {
	for _, tc := range []struct {
		name, env string
		moves     bool
	}{{"redraws", "TERM=xterm-256color", true}, {"dumb terminal", "TERM=dumb", false}} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			var device atomic.Value
			device.Store("null")
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				fmt.Fprintf(w, `{"service_status":"running","effective_device":%s}`, device.Load())
			}))
			defer srv.Close()

			control, screen := terminaltest.Open(t, 80)
			cmd := readout(installedHome(t), srv.URL, "status --watch", tc.env)
			cmd.Stdout, cmd.Stderr = screen, screen
			if err := cmd.Start(); err != nil {
				t.Fatal(err)
			}
			screen.Close()
			timer := time.AfterFunc(terminaltest.Limit, func() { cmd.Process.Kill() })
			defer timer.Stop()

			var mu sync.Mutex
			var received strings.Builder
			closed := make(chan struct{})
			go func() {
				defer close(closed)
				buffer := make([]byte, 4096)
				for {
					n, err := control.Read(buffer)
					mu.Lock()
					received.Write(buffer[:n])
					mu.Unlock()
					if err != nil { // Linux reports EIO once the last writer closes.
						return
					}
				}
			}()
			text := func() string {
				mu.Lock()
				defer mu.Unlock()
				return received.String()
			}
			await := func(want string) {
				t.Helper()
				for deadline := time.Now().Add(terminaltest.Limit); !strings.Contains(text(), want); time.Sleep(10 * time.Millisecond) {
					if time.Now().After(deadline) {
						t.Fatalf("no %q in %q", want, text())
					}
				}
			}

			await("No box found")
			if strings.Contains(text(), amber) {
				t.Error("the light is on without a box")
			}
			device.Store(overUSB)
			await("Connected over USB")
			if tc.moves {
				for lit := 1; lit <= markWidth; lit++ {
					await(amber + strings.Repeat("▀", lit) + "\x1b[0m")
				}
				await("Changes")
			}
			cmd.Process.Signal(syscall.SIGINT)
			cmd.Wait()
			<-closed
			if code := cmd.ProcessState.ExitCode(); code != 0 {
				t.Errorf("exit %d", code)
			}
			_, after, left := strings.Cut(text(), "\x1b[?25h\x1b[?1049l")
			if left != tc.moves {
				t.Fatalf("left the alternate screen = %t", left)
			}
			if !tc.moves && strings.Contains(text(), "\x1b") {
				t.Errorf("escapes in %q", text())
			}
			if tc.moves && (!strings.Contains(after, "Connected over USB") || strings.Contains(after, "Ctrl+C")) {
				t.Errorf("last readout %q", after)
			}
		})
	}
}

func TestWatchNeedsATerminal(t *testing.T) {
	for _, args := range []string{"status --watch", "status --watch --json"} {
		cmd := readout(t.TempDir(), noService, args)
		stdout, stderr, code := piped(t, cmd)
		if code != 2 || stdout != "" || !strings.Contains(stderr, "status --watch needs a terminal") {
			t.Errorf("%s: exit %d, stdout %q, stderr %q", args, code, stdout, stderr)
		}
	}
}
