// Package terminaltest runs commands in a pseudoterminal for tests.
package terminaltest

import (
	"fmt"
	"io"
	"os"
	"os/exec"
	"strings"
	"syscall"
	"testing"
	"time"
	"unsafe"
)

// Limit bounds every command.
const Limit = 20 * time.Second

func ioctl(t testing.TB, f *os.File, request uintptr, value unsafe.Pointer) {
	t.Helper()
	if _, _, err := syscall.Syscall(syscall.SYS_IOCTL, f.Fd(), request, uintptr(value)); err != 0 {
		t.Fatalf("ioctl %#x: %v", request, err)
	}
}

// Open returns the two ends of a terminal with the given width.
func Open(t testing.TB, columns int) (control, screen *os.File) {
	t.Helper()
	control, err := os.OpenFile("/dev/ptmx", os.O_RDWR|syscall.O_NOCTTY, 0)
	if err != nil {
		t.Fatal(err)
	}
	var unlock, number int32
	ioctl(t, control, syscall.TIOCSPTLCK, unsafe.Pointer(&unlock))
	ioctl(t, control, syscall.TIOCGPTN, unsafe.Pointer(&number))
	Resize(t, control, columns)
	screen, err = os.OpenFile(fmt.Sprintf("/dev/pts/%d", number), os.O_RDWR|syscall.O_NOCTTY, 0)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { control.Close(); screen.Close() })
	return control, screen
}

func Resize(t testing.TB, control *os.File, columns int) {
	t.Helper()
	size := struct{ rows, columns, x, y uint16 }{24, uint16(columns), 0, 0}
	ioctl(t, control, syscall.TIOCSWINSZ, unsafe.Pointer(&size))
}

// Run attaches the command's unset output streams to a terminal and returns what the
// terminal received, with plain line endings, and the exit status.
func Run(t testing.TB, columns int, cmd *exec.Cmd) (string, int) {
	t.Helper()
	control, screen := Open(t, columns)
	if cmd.Stdout == nil {
		cmd.Stdout = screen
	}
	if cmd.Stderr == nil {
		cmd.Stderr = screen
	}
	received := make(chan string, 1)
	go func() {
		data, _ := io.ReadAll(control) // Linux reports EIO once the last writer closes.
		received <- string(data)
	}()
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	screen.Close()
	timer := time.AfterFunc(Limit, func() { cmd.Process.Kill() })
	cmd.Wait()
	if !timer.Stop() {
		t.Errorf("%v did not finish within %s", cmd.Args, Limit)
	}
	select {
	case text := <-received:
		return strings.ReplaceAll(text, "\r\n", "\n"), cmd.ProcessState.ExitCode()
	case <-time.After(Limit):
		t.Fatalf("%v left a process on the terminal", cmd.Args)
	}
	return "", 0
}

// Env is the environment without the variables that change terminal output, plus extra.
func Env(extra ...string) []string {
	var env []string
	for _, entry := range os.Environ() {
		name, _, _ := strings.Cut(entry, "=")
		switch name {
		case "LC_ALL", "LC_CTYPE", "LANG", "TERM", "COLORTERM", "NO_COLOR", "TIINY_NOTICE":
			continue
		}
		env = append(env, entry)
	}
	return append(append(env, "TERM=xterm-256color", "COLORTERM=truecolor", "LC_ALL=C.UTF-8"), extra...)
}
