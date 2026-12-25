package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"crypto/tls"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"syscall"
	"testing"
	"time"
	"unicode/utf8"

	"fetch/terminal"
	"fetch/terminal/terminaltest"
)

// TestFetchChild is the fetch command with test endpoints. Other tests start it.
func TestFetchChild(t *testing.T) {
	operation := os.Getenv("TIINY_TEST_FETCH")
	if operation == "" {
		t.Skip("started by other tests")
	}
	server := os.Getenv("TIINY_TEST_SERVER")
	client = &http.Client{Transport: &http.Transport{TLSClientConfig: &tls.Config{InsecureSkipVerify: true}}}
	checkURL, electronBase = server+"/check", server+"/electron"
	publishedRelease = release{version: "1.1.5", url: server + "/desktop.exe", size: int64(len(fakeInstaller))}
	extractPackage = fakeExtract(t, true)
	os.Args = append([]string{"fetch"}, strings.Split(operation, "\n")...)
	main()
	os.Exit(0)
}

func fetchChild(server, operation string, extra ...string) *exec.Cmd {
	cmd := exec.Command(os.Args[0], "-test.run=^TestFetchChild$")
	cmd.Env = terminaltest.Env(append([]string{"TIINY_TEST_FETCH=" + operation, "TIINY_TEST_SERVER=" + server}, extra...)...)
	return cmd
}

// slowly sends data in steps, long enough apart for the meter to draw a rate.
func slowly(w http.ResponseWriter, data []byte) {
	const steps = 12
	for i := range steps {
		w.Write(data[len(data)*i/steps : len(data)*(i+1)/steps])
		w.(http.Flusher).Flush()
		time.Sleep(80 * time.Millisecond)
	}
}

var styles = regexp.MustCompile("\x1b\\[[0-9;]*m")

// screenText applies the redraw sequence and returns the lines left on screen. It fails
// when a line would wrap or an unknown escape is left.
func screenText(t *testing.T, raw string, columns int) (lines, frames []string) {
	t.Helper()
	for _, text := range strings.Split(styles.ReplaceAllString(raw, ""), "\n") {
		parts := strings.Split(text, "\r\x1b[K")
		frames = append(frames, parts...)
		lines = append(lines, parts[len(parts)-1])
	}
	for _, frame := range frames {
		if strings.ContainsAny(frame, "\r\x1b") {
			t.Errorf("stray control character in %q", frame)
		}
		if strings.HasPrefix(frame, "  ") && utf8.RuneCountInString(frame) >= columns {
			t.Errorf("%d columns do not hold %q", columns, frame)
		}
	}
	return lines, frames
}

func hasMatch(frames []string, pattern string) bool {
	re := regexp.MustCompile(pattern)
	for _, frame := range frames {
		if re.MatchString(frame) {
			return true
		}
	}
	return false
}

func TestElectronProgressOnTerminal(t *testing.T) {
	// Zip readers skip leading bytes, which make the download long enough to watch.
	data := append(make([]byte, 3e6), electronZipBytes(t, "")...)
	for name, tc := range map[string]struct {
		columns int
		known   bool
		env     string
		want    string
	}{
		"wide":     {120, true, "", `^  Electron 45\.2\.2   ━+╸?─* +[12]\.\d of 3\.0 MB +[\d.]+ [kM]B/s  \d+ s left`},
		"standard": {80, true, "", `^  Electron 45\.2\.2   ━+╸?─* +[12]\.\d of 3\.0 MB +[\d.]+ [kM]B/s  \d+ s left`},
		"narrow":   {60, true, "", `^  Electron 45\.2\.2   ━+╸?─* +[12]\.\d of 3\.0 MB  \d+ s left`},
		"tiny":     {24, true, "", `^Electron 45\.2\.2 \d+%$`},
		"unknown":  {80, false, "", `^  Electron 45\.2\.2   [12]\.\d MB +[\d.]+ [kM]B/s$`},
		"ascii":    {80, true, "LC_ALL=C", `^  Electron 45\.2\.2   \[=+ *\] +[12]\.\d of 3\.0 MB`},
		"no color": {80, true, "NO_COLOR=1", `^  Electron 45\.2\.2   ━+`},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			srv := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if strings.HasSuffix(r.URL.Path, "SHASUMS256.txt") {
					fmt.Fprintf(w, "%x *%s\n", sha256.Sum256(data), electronZip)
					return
				}
				if tc.known {
					w.Header().Set("Content-Length", strconv.Itoa(len(data)))
				}
				slowly(w, data)
			}))
			defer srv.Close()
			root := t.TempDir()
			cmd := fetchChild(srv.URL, "electron\n"+root, tc.env)
			var stdout bytes.Buffer
			cmd.Stdout = &stdout
			raw, code := terminaltest.Run(t, tc.columns, cmd)
			lines, frames := screenText(t, raw, tc.columns)
			if code != 0 || stdout.String() != filepath.Join(root, "electron-"+electronVersion, "electron")+"\n" {
				t.Fatalf("exit %d, stdout %q\n%s", code, stdout.String(), raw)
			}
			if !hasMatch(frames, tc.want) {
				t.Errorf("no frame matches %s in\n%s", tc.want, strings.Join(frames, "\n"))
			}
			closing := `^  Electron 45\.2\.2   installed 3\.0 MB from 127\.0\.0\.1 in \d+ s$`
			if tc.columns < 60 {
				closing = `^  Electron 45\.2\.2 inst`
			}
			if len(lines) != 2 || !hasMatch(lines[:1], closing) || lines[1] != "" {
				t.Errorf("left %q", lines)
			}
			if tc.env != "" && styles.MatchString(raw) {
				t.Errorf("styles in %q", raw)
			}
		})
	}
}

func TestInterruptedDownloadKeepsLogReadable(t *testing.T) {
	srv := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Length", "3000000")
		slowly(w, make([]byte, 1500000))
	}))
	defer srv.Close()
	raw, code := terminaltest.Run(t, 80, fetchChild(srv.URL, "electron\n"+t.TempDir()))
	lines, _ := screenText(t, raw, 80)
	if code != 1 || len(lines) != 3 || lines[0] != "  Electron 45.2.2   stopped at 1.5 of 3.0 MB" || lines[1] != "fetch: unexpected EOF" {
		t.Fatalf("exit %d, screen %q", code, lines)
	}
}

func TestInterruptLeavesFreshLine(t *testing.T) {
	stop := make(chan struct{})
	srv := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Length", "3000000")
		w.Write(make([]byte, 1000000))
		w.(http.Flusher).Flush()
		close(stop)
		<-r.Context().Done()
	}))
	defer srv.Close()
	ctx, interrupt := context.WithTimeout(t.Context(), terminaltest.Limit)
	defer interrupt()
	child := fetchChild(srv.URL, "electron\n"+t.TempDir())
	cmd := exec.CommandContext(ctx, child.Path, child.Args[1:]...)
	cmd.Env = child.Env
	cmd.Cancel = func() error { return cmd.Process.Signal(syscall.SIGINT) }
	go func() {
		<-stop
		time.Sleep(300 * time.Millisecond)
		interrupt()
	}()
	raw, _ := terminaltest.Run(t, 80, cmd)
	lines, _ := screenText(t, raw, 80)
	status := cmd.ProcessState.Sys().(syscall.WaitStatus)
	if !status.Signaled() || status.Signal() != syscall.SIGINT || len(lines) != 2 || lines[0] != "  Electron 45.2.2   stopped at 1.0 of 3.0 MB" {
		t.Fatalf("%v, screen %q", cmd.ProcessState, lines)
	}
}

func TestLogLinesStayAboveTheMeter(t *testing.T) {
	control, screen := terminaltest.Open(t, 80)
	saved := os.Stderr
	os.Stderr = screen
	t.Setenv("TERM", "xterm")
	t.Setenv("LC_ALL", "C.UTF-8")
	m := watch("TiinyOS 1.1.6")
	m.begin("https://example.com/a", 9e6)
	logf("cached installer rejected")
	m.began = m.began.Add(-20 * time.Second)
	m.work("unpacking")
	m.done("installed")
	os.Stderr = saved
	screen.Close()
	data := make([]byte, 4096)
	n, _ := control.Read(data)
	lines, _ := screenText(t, strings.ReplaceAll(string(data[:n]), "\r\n", "\n"), 80)
	if len(lines) != 3 || lines[0] != "fetch: cached installer rejected" || !strings.HasPrefix(lines[1], "  TiinyOS 1.1.6     installed 0 kB from example.com in 20 s") {
		t.Fatalf("screen %q", lines)
	}
}

// Files and pipes get the lines they always got.
func TestPipedFetchLinesAreUnchanged(t *testing.T) {
	data := electronZipBytes(t, "")
	srv := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/check":
			http.Error(w, "unavailable", http.StatusServiceUnavailable)
		case "/desktop.exe":
			fmt.Fprint(w, fakeInstaller)
		case "/electron/SHASUMS256.txt":
			fmt.Fprintf(w, "%x *%s\n", sha256.Sum256(data), electronZip)
		default:
			w.Write(data)
		}
	}))
	defer srv.Close()
	for _, term := range []string{"TERM=xterm", "TERM=dumb"} {
		root := t.TempDir()
		for _, tc := range []struct{ operation, want string }{
			{"electron", "fetch: downloading " + srv.URL + "/electron/" + electronZip + "\nfetch: installed Electron " + electronVersion + "\n"},
			{"app", "fetch: downloading " + srv.URL + "/desktop.exe\nfetch: installed TiinyOS 1.1.5\n"},
		} {
			cmd := fetchChild(srv.URL, tc.operation+"\n"+root, term)
			var stdout, stderr bytes.Buffer
			cmd.Stdout = &stdout
			got := ""
			if term == "TERM=dumb" { // A terminal that cannot redraw gets the same lines.
				got, _ = terminaltest.Run(t, 80, cmd)
			} else {
				cmd.Stderr = &stderr
				if err := cmd.Run(); err != nil {
					t.Fatal(err, stderr.String())
				}
				got = stderr.String()
			}
			got, _, _ = strings.Cut(got, "fetch: no icon")
			if got != tc.want || strings.Count(stdout.String(), "\n") != 1 {
				t.Errorf("%s %s: stderr %q, stdout %q", term, tc.operation, got, stdout.String())
			}
		}
	}
}

func TestCurlProgress(t *testing.T) {
	if _, err := exec.LookPath("curl"); err != nil {
		t.Skip(err)
	}
	data := bytes.Repeat([]byte("x"), 3e6)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/redirect":
			http.Redirect(w, r, "/file", http.StatusFound)
			return
		case "/missing":
			http.NotFound(w, r)
			return
		}
		rest := data
		if from, ok := strings.CutPrefix(r.Header.Get("Range"), "bytes="); ok {
			start, _ := strconv.Atoi(strings.TrimSuffix(from, "-"))
			rest = data[start:]
			w.Header().Set("Content-Range", fmt.Sprintf("bytes %d-%d/%d", start, len(data)-1, len(data)))
			w.Header().Set("Content-Length", strconv.Itoa(len(rest)))
			w.WriteHeader(http.StatusPartialContent)
		} else {
			w.Header().Set("Content-Length", strconv.Itoa(len(rest)))
		}
		slowly(w, rest)
	}))
	t.Cleanup(srv.Close) // The parallel cases outlive this function.
	for name, tc := range map[string]struct {
		path          string
		saved, status int
		frame, last   string
	}{
		"redirect": {"/redirect", 0, 0, `━+╸?─* +[12]\.\d of 3\.0 MB`, `^  gauntlet 1\.67\.0   downloaded 3\.0 MB from 127\.0\.0\.1 in \d+ s$`},
		"resume":   {"/file", 2e6, 0, ` 2\.\d of 3\.0 MB .* 1 s left`, `^  gauntlet 1\.67\.0   downloaded 1\.0 MB from 127\.0\.0\.1 in \d+ s$`},
		"failure":  {"/missing", 0, 22, "", `^curl: \(22\) .*404`},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			part := filepath.Join(t.TempDir(), "part")
			if err := os.WriteFile(part, data[:tc.saved], 0o600); err != nil {
				t.Fatal(err)
			}
			args := []string{"curl", "gauntlet 1.67.0", part, "--fail", "--location", "--continue-at", "-", "--write-out", "%{response_code}", "--output", part, srv.URL + tc.path}
			if tc.saved == 0 {
				args = append(args[:5], args[7:]...)
			}
			cmd := fetchChild("", strings.Join(args, "\n"))
			var stdout bytes.Buffer
			cmd.Stdout = &stdout
			raw, code := terminaltest.Run(t, 80, cmd)
			lines, frames := screenText(t, raw, 80)
			if code != tc.status || stdout.Len() != 3 {
				t.Fatalf("exit %d, stdout %q, screen %q", code, stdout.String(), lines)
			}
			if !hasMatch(frames, tc.frame) || !hasMatch(lines, tc.last) {
				t.Errorf("screen %q", frames)
			}
			if tc.status == 0 {
				if got, _ := os.ReadFile(part); !bytes.Equal(got, data) {
					t.Errorf("saved %d bytes", len(got))
				}
			}
		})
	}
}

func TestRenderedAmounts(t *testing.T) {
	now := time.Now()
	m := &meter{name: "TiinyOS 1.1.5", screen: &terminal.Screen{Unicode: true}, total: 147772792, received: 62e6, points: []point{{now, 62e6}}}
	for width := 1; width < 200; width++ {
		for _, rate := range []float64{0, 20, 8e5, 11.4e6} {
			m.rate, m.rated = rate, now
			if got := utf8.RuneCountInString(m.render(width, now)); got >= width && got > 0 {
				t.Fatalf("%d columns hold %d", width, got)
			}
		}
	}
	if got := strings.Join(strings.Fields(m.render(80, now)), " "); got != "TiinyOS 1.1.5 ━━━━━━━━──────────── 62 of 148 MB 11 MB/s 8 s left" {
		t.Error(got)
	}
	m.rate = 0
	if got := m.render(80, now); !strings.Contains(got, "0 kB/s  waiting") {
		t.Error(got)
	}
	for n, want := range map[int64]string{124e6: "124 MB", 147772792: "148 MB", 9.96e6: "10 MB", 4.24e6: "4.2 MB", 840e3: "840 kB"} {
		if got := size(n); got != want {
			t.Errorf("size(%d) = %q, want %q", n, got, want)
		}
	}
	for d, want := range map[time.Duration]string{0: "1 s", 59 * time.Second: "59 s", 100 * time.Second: "2 min", 65 * time.Minute: "1 h 5 min"} {
		if got := span(d); got != want {
			t.Errorf("span(%v) = %q, want %q", d, got, want)
		}
	}
}
