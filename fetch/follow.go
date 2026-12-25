package main

import (
	"bufio"
	"errors"
	"io"
	"os"
	"os/exec"
	"strconv"
	"strings"
	"sync/atomic"
	"syscall"

	"fetch/terminal"
)

// followCurl runs curl for agents.sh, which keeps curl's own resume and error rules, and
// draws the meter in place of curl's. The last argument is the URL. It returns curl's
// exit status.
func followCurl(name, part string, args []string) int {
	headers, sink, err := os.Pipe()
	if err != nil {
		logf("%v", err)
		return 1
	}
	defer headers.Close()
	stderr := &notes{}
	cmd := exec.Command("curl", append([]string{"--silent", "--show-error", "--dump-header", "/dev/fd/3"}, args...)...)
	cmd.Stdin, cmd.Stdout, cmd.Stderr = os.Stdin, os.Stdout, stderr
	cmd.ExtraFiles = []*os.File{sink}
	var total atomic.Int64
	total.Store(-1)
	m := watch(name)
	m.measure = func() (int64, int64) {
		info, err := os.Stat(part)
		if err != nil {
			return 0, total.Load()
		}
		return info.Size(), total.Load()
	}
	err = cmd.Start()
	sink.Close()
	if err != nil {
		logf("%v", err)
		return 1
	}
	go readTotal(headers, &total)
	m.begin(args[len(args)-1], -1)
	err = cmd.Wait()
	stderr.flush()
	if err == nil {
		m.done("downloaded")
		return 0
	}
	m.stop()
	if exit := new(exec.ExitError); errors.As(err, &exit) {
		if status := exit.Sys().(syscall.WaitStatus); status.Signaled() {
			return 128 + int(status.Signal())
		}
		return exit.ExitCode()
	}
	return 1
}

// notes buffers partial writes from curl and prints complete lines above the meter.
type notes struct {
	buf strings.Builder
}

func (n *notes) Write(p []byte) (int, error) {
	n.buf.Write(p)
	s := n.buf.String()
	if i := strings.LastIndexByte(s, '\n'); i >= 0 {
		above(terminalText(s[:i+1]))
		n.buf.Reset()
		n.buf.WriteString(s[i+1:])
	}
	return len(p), nil
}

func (n *notes) flush() {
	if n.buf.Len() == 0 {
		return
	}
	above(terminalText(n.buf.String()) + "\n")
	n.buf.Reset()
}

// terminalText drops control characters except line breaks: servers choose parts of
// curl's messages.
func terminalText(text string) string {
	lines := strings.Split(text, "\n")
	for i := range lines {
		lines[i] = (&terminal.Screen{Unicode: true}).Clean(lines[i])
	}
	return strings.Join(lines, "\n")
}

// readTotal finds the full file size. Redirects and errors send headers too, so only a
// response that carries the file counts.
func readTotal(headers io.Reader, total *atomic.Int64) {
	lines := bufio.NewScanner(headers)
	status, length := "", int64(-1)
	for lines.Scan() {
		text := strings.TrimSpace(lines.Text())
		if strings.HasPrefix(text, "HTTP/") {
			_, rest, _ := strings.Cut(text, " ")
			status, _, _ = strings.Cut(rest, " ")
			length = -1
			continue
		}
		key, value, _ := strings.Cut(text, ":")
		value = strings.TrimSpace(value)
		switch key = strings.ToLower(key); {
		case key == "content-length" && status == "200":
			length = parseSize(value)
		case key == "content-range" && status == "206":
			_, whole, _ := strings.Cut(value, "/")
			length = parseSize(whole)
		case text == "" && (status == "200" || status == "206"):
			total.Store(length)
		}
	}
}

func parseSize(text string) int64 {
	n, err := strconv.ParseInt(text, 10, 64)
	if err != nil || n <= 0 {
		return -1
	}
	return n
}
