package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"testing"
	"time"
	"unicode/utf8"

	"fetch/runtimecheck"
	"fetch/terminal/terminaltest"
)

// TestReadoutChild is the launcher with a chosen PC service, USB state and update report.
// Other tests start it.
func TestReadoutChild(t *testing.T) {
	if os.Getenv("TIINY_TEST_READOUT") == "" {
		t.Skip("started by other tests")
	}
	serviceURL = os.Getenv("TIINY_TEST_SERVICE")
	if url := os.Getenv("TIINY_TEST_RELEASES"); url != "" {
		releases = url
	}
	usbState = func() string { return os.Getenv("TIINY_TEST_USB") }
	if rows := os.Getenv("TIINY_TEST_ROWS"); rows != "" {
		payload = zipOf(t, map[string]string{"linux/fetch": "#!/bin/sh\ncat <<'ROWS'\n" + rows + "\nROWS\n"})
	}
	os.Args = append([]string{"tiinyos"}, strings.Fields(os.Getenv("TIINY_TEST_READOUT"))...)
	main()
	os.Exit(0)
}

const updateRows = `[{"component":"launcher","installed":"` + version + `","latest":"v0.12.0","available":true},` +
	`{"component":"desktop","installed":"1.1.2","latest":"1.1.5","available":true,"error":"Desktop update lookup failed"},` +
	`{"component":"desktop","installed":"1.1.5","latest":"1.1.5","available":false},` +
	`{"component":"desktop","installed":"","latest":"1.1.5","available":true}]`

func readout(home, service, args string, extra ...string) *exec.Cmd {
	cmd := exec.Command(os.Args[0], "-test.run=^TestReadoutChild$")
	cmd.Env = terminaltest.Env(append([]string{"HOME=" + home, "XDG_DATA_HOME=" + home, "TIINY_TEST_READOUT=" + args,
		"TIINY_TEST_SERVICE=" + service, "TIINY_TEST_USB=not detected", "TIINY_TEST_ROWS="}, extra...)...)
	return cmd
}

// piped runs a command without a terminal.
func piped(t *testing.T, cmd *exec.Cmd) (stdout, stderr string, code int) {
	t.Helper()
	var out, errs bytes.Buffer
	cmd.Stdout, cmd.Stderr = &out, &errs
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	timer := time.AfterFunc(terminaltest.Limit, func() { cmd.Process.Kill() })
	defer timer.Stop()
	cmd.Wait()
	return out.String(), errs.String(), cmd.ProcessState.ExitCode()
}

// installedHome has two desktops and a complete runtime.
func installedHome(t *testing.T) string {
	t.Helper()
	home := t.TempDir()
	app := filepath.Join(home, ".local/share/tiinyos/app")
	write := func(name string, mode os.FileMode) {
		if err := os.MkdirAll(filepath.Dir(name), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(name, []byte("x"), mode); err != nil {
			t.Fatal(err)
		}
	}
	for _, v := range []string{"1.1.2", "1.1.5"} {
		write(filepath.Join(app, v, "app.asar"), 0o644)
	}
	for _, name := range []string{"electron", "chrome_crashpad_handler", "libffmpeg.so", "icudtl.dat", "resources.pak", "v8_context_snapshot.bin", "snapshot_blob.bin"} {
		write(filepath.Join(app, "electron-"+runtimecheck.Version, name), 0o755)
	}
	if err := os.Symlink("1.1.5", filepath.Join(app, "current")); err != nil {
		t.Fatal(err)
	}
	return home
}

func serviceWith(t *testing.T, device string) string {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/status" {
			fmt.Fprint(w, `{"service_status":"running","version":{"version":"0.1.62"},"dns":{"running":true},"ssh_proxy":{"running":true}}`)
			return
		}
		fmt.Fprintf(w, `{"effective_device":%s}`, device)
	}))
	t.Cleanup(srv.Close)
	return srv.URL
}

const (
	noService = "http://127.0.0.1:1"
	overWiFi  = `{"device_ip":"192.0.2.9","device_name":"kitchen","endpoints":[{"kind":"vpn","address":"100.64.0.2"},{"kind":"wifi","address":"192.0.2.9"}]}`
	overUSB   = `{"device_ip":"192.0.2.1","usb":true}`
)

// Scripts depend on these bytes. testdata holds what version 0.11.0 printed.
func TestPipedOutputIsUnchanged(t *testing.T) {
	empty, installed := t.TempDir(), installedHome(t)
	service := serviceWith(t, overWiFi)
	for _, tc := range []struct {
		golden, args, home, service string
		code                        int
	}{
		{"help", "--help", empty, noService, 0},
		{"help-agents", "agents --help", empty, noService, 0},
		{"help-agents-install", "agents install --help", empty, noService, 0},
		{"status-stopped", "status", empty, noService, 0},
		{"status-connected", "status", installed, service, 0},
		{"doctor-stopped", "doctor", empty, noService, 3},
		{"doctor-connected", "doctor", installed, service, 0},
		{"update", "update --check", empty, noService, 4},
	} {
		t.Run(tc.golden, func(t *testing.T) {
			t.Parallel()
			var rows string
			if tc.golden == "update" {
				rows = updateRows
			}
			stdout, stderr, code := piped(t, readout(tc.home, tc.service, tc.args, "TIINY_TEST_ROWS="+rows))
			want, err := os.ReadFile("testdata/" + tc.golden + ".txt")
			if err != nil {
				t.Fatal(err)
			}
			text := strings.NewReplacer("{launcher}", version, "{electron}", runtimecheck.Version).Replace(string(want))
			if stdout != text || code != tc.code {
				t.Errorf("exit %d, got\n%s\nwant exit %d and\n%s", code, stdout, tc.code, text)
			}
			wantErr := ""
			if rows != "" {
				wantErr = "Desktop update lookup failed\n"
			}
			if stderr != wantErr {
				t.Errorf("stderr %q, want %q", stderr, wantErr)
			}
		})
	}
	installed = installedHome(t) // The parallel cases still read the first one.
	for _, tc := range []struct{ args, want string }{
		{"agents install gauntlet --dry-run", "Would install gauntlet (target linux)\n"},
		{"agents device uninstall gauntlet --dry-run", "Would uninstall gauntlet (target device)\n"},
		{"pin 1.1.2", "1.1.2\n"},
		{"pin 1.1.5", "1.1.5\n"},
		{"rollback", "1.1.2\n"},
		{"unpin", "automatic\n"},
	} {
		if stdout, stderr, code := piped(t, readout(installed, noService, tc.args)); stdout != tc.want || stderr != "" || code != 0 {
			t.Errorf("%s: exit %d, stdout %q, stderr %q", tc.args, code, stdout, stderr)
		}
	}
}

var (
	escapes = regexp.MustCompile("\x1b\\[[0-9;]*m")
	amber   = "\x1b[38;2;255;176;58m"
)

type view struct {
	name, args, home, service string
	extra                     []string
	code                      int
	want                      []string // Lines at 80 columns, without styles.
}

func views(t *testing.T) []view {
	empty, installed := t.TempDir(), installedHome(t)
	missing := serviceWith(t, "null")
	return []view{
		{"connected", "status", installed, serviceWith(t, overWiFi), nil, 0, []string{
			"  ▀▀▀▀▀        Connected over Wi-Fi", "  ██ ██", "  Desktop      1.1.5", "  PC service   0.1.62, running", "  SSH proxy    running"}},
		{"connected by USB", "status", installed, serviceWith(t, overUSB), []string{"TIINY_TEST_USB=configured"}, 0, []string{
			"  ▀▀▀▀▀        Connected over USB", "  USB          configured"}},
		{"no box", "status", installed, missing, nil, 0, []string{
			"  ▀▀ ▀▀        No box found", "  ██ ██        Power it on, then connect it over USB or Wi-Fi. tiinyos doctor"}},
		{"USB setup", "status", installed, missing, []string{"TIINY_TEST_USB=needs IPv4 setup"}, 0, []string{
			"  ▀▀ ▀▀        The USB link needs setup", "  ██ ██        Open the desktop and follow its USB prompt."}},
		{"stopped", "status", installed, noService, nil, 0, []string{
			"  ▀▀ ▀▀        TiinyOS is not running", "  PC service   stopped"}},
		{"not installed", "status", empty, noService, nil, 0, []string{
			"  ▀▀ ▀▀        TiinyOS is not installed yet", "  Desktop      not installed", "  Electron     " + runtimecheck.Version + ", not ready"}},
		{"healthy", "doctor", installed, serviceWith(t, overWiFi), nil, 0, []string{
			"  Desktop            ok", "  USB                not in use", "  All 6 checks passed."}},
		{"unplugged", "doctor", installed, missing, nil, 3, []string{
			"  PC service         ok", "  USB                not detected", "                     Connect via USB or Wi-Fi. Use the desktop USB setup if", "                     prompted.",
			"  2 of 6 checks need attention. Connect the box and run tiinyos doctor again."}},
		{"unusable", "doctor", empty, noService, nil, 3, []string{
			"  Desktop            not installed", "                     Launch tiinyos to install the desktop.", "  5 of 6 checks need attention. Run tiinyos, then tiinyos doctor again."}},
		{"updates", "update --check", empty, noService, []string{"TIINY_TEST_ROWS=" + updateRows}, 4, []string{
			"  Launcher   " + version + " to 0.12.0", "             Run tiinyos update to install it.", "  Desktop    1.1.2 to 1.1.5", "             Desktop update lookup failed",
			"  Desktop    1.1.5, current", "  Desktop    not installed, 1.1.5 available", "  Check the network, then run tiinyos update --check again."}},
		{"agents", "agents list", empty, noService, nil, 0, []string{
			"  Install one with tiinyos agents install NAME."}},
		{"overview", "--help", empty, noService, nil, 0, []string{
			"  Agents", "    agents install NAME            Install an agent", "  Diagnostics", "    tiinyos status                              See if the box is connected"}},
		{"agents help", "agents --help", empty, noService, nil, 0, []string{
			"  tiinyos agents COMMAND", "    agents run NAME [ARGS...]      Start an agent"}},
		{"command help", "agents install --help", empty, noService, nil, 0, []string{
			"  tiinyos agents install NAME [--dry-run]", "  Install the pinned agent release.", "    NAME        Agent from tiinyos agents list."}},
		{"doctor help", "help doctor", empty, noService, nil, 0, []string{
			"  Exits with status 3 when a check needs attention."}},
		{"preview", "agents uninstall gauntlet --dry-run", empty, noService, nil, 0, []string{
			"Would uninstall gauntlet from this computer. Nothing has changed."}},
	}
}

func TestTerminalReadouts(t *testing.T) {
	for _, v := range views(t) {
		t.Run(v.name, func(t *testing.T) {
			t.Parallel()
			for _, columns := range []int{60, 80, 120} {
				raw, code := terminaltest.Run(t, columns, readout(v.home, v.service, v.args, v.extra...))
				lines := strings.Split(escapes.ReplaceAllString(raw, ""), "\n")
				if code != v.code || strings.Contains(strings.Join(lines, ""), "\x1b") {
					t.Fatalf("%d columns: exit %d, %q", columns, code, raw)
				}
				for _, line := range lines {
					// The release address stays whole so that it can be copied.
					if utf8.RuneCountInString(line) > columns && !strings.Contains(line, releasePage) {
						t.Errorf("%d columns do not hold %q", columns, line)
					}
					if line != strings.TrimRight(line, " ") {
						t.Errorf("trailing space in %q", line)
					}
				}
				if lit := strings.Contains(raw, amber); lit != strings.HasPrefix(v.name, "connected") {
					t.Errorf("amber = %t", lit)
				}
				if columns != 80 {
					continue
				}
				for _, want := range v.want {
					if !slices.Contains(lines, want) {
						t.Errorf("no line %q in\n%s", want, strings.Join(lines, "\n"))
					}
				}
			}
			for _, env := range []string{"NO_COLOR=1", "TERM=dumb", "LC_ALL=C", "LC_ALL=POSIX"} {
				raw, _ := terminaltest.Run(t, 80, readout(v.home, v.service, v.args, append(v.extra, env)...))
				if !strings.HasPrefix(env, "LC_ALL") && strings.Contains(raw, "\x1b") {
					t.Errorf("%s: escapes in %q", env, raw)
				}
				if strings.HasPrefix(env, "LC_ALL") && strings.ContainsFunc(raw, func(r rune) bool { return r > 126 }) {
					t.Errorf("%s: not ASCII: %q", env, raw)
				}
			}
			// JSON does not depend on the stream. Help and lists are the slow cases, so skip them.
			if v.args == "status" || v.args == "doctor" {
				raw, _ := terminaltest.Run(t, 80, readout(v.home, v.service, v.args+" --json", v.extra...))
				out, _, _ := piped(t, readout(v.home, v.service, v.args+" --json", v.extra...))
				if raw != out || !json.Valid([]byte(raw)) {
					t.Errorf("JSON on a terminal %q, in a pipe %q", raw, out)
				}
			}
		})
	}
}

func TestReadoutsRevealNoDeviceRecords(t *testing.T) {
	raw, _ := terminaltest.Run(t, 80, readout(installedHome(t), serviceWith(t, overWiFi), "status"))
	if strings.Contains(raw, "192.0.2.9") || strings.Contains(raw, "kitchen") {
		t.Fatalf("device record in %q", raw)
	}
}

func TestReadoutsDropControlCharacters(t *testing.T) {
	rows := `[{"component":"launcher","installed":"` + version + `","latest":"v9.0.0-\u001b]0;x\u0007","available":true}]`
	raw, _ := terminaltest.Run(t, 80, readout(t.TempDir(), noService, "update --check", "TIINY_TEST_ROWS="+rows))
	if strings.Contains(raw, "\x1b]") || strings.Contains(raw, "\a") || !strings.Contains(raw, "to 9.0.0-]0;x") {
		t.Fatalf("%q", raw)
	}
}

func TestSelectionMessages(t *testing.T) {
	home := installedHome(t)
	for _, tc := range []struct{ args, want string }{
		{"rollback", "TiinyOS 1.1.2 opens at the next start. Updates are off until tiinyos unpin.\n"},
		{"unpin", "Automatic updates are on. The next start of tiinyos installs the newest version.\n"},
	} {
		raw, code := terminaltest.Run(t, 100, readout(home, noService, tc.args, "NO_COLOR=1"))
		if raw != tc.want || code != 0 {
			t.Errorf("%s: exit %d, %q", tc.args, code, raw)
		}
	}
}

func TestInstalledAgentsComeFirst(t *testing.T) {
	home := t.TempDir()
	var gauntlet string
	for _, row := range agentList() {
		if row["name"] == "gauntlet" {
			gauntlet = row["version"].(string)
		}
	}
	entry := filepath.Join(home, "tiinyos/linux-agents/gauntlet", gauntlet, "gauntlet")
	if err := os.MkdirAll(filepath.Dir(entry), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(entry, []byte("#!/bin/sh\n"), 0o755); err != nil {
		t.Fatal(err)
	}
	raw, _ := terminaltest.Run(t, 80, readout(home, noService, "agents list", "NO_COLOR=1"))
	if !strings.HasPrefix(raw, "\n  Installed\n    gauntlet         "+gauntlet+"     Review runs for a Git repository\n\n  Available\n") {
		t.Fatalf("%q", raw)
	}
}

// Terminal help and summaries must cover every command and agent.
func TestTerminalTextIsComplete(t *testing.T) {
	listed := map[string]int{}
	for _, group := range helpGroups {
		for _, row := range group.commands {
			listed[row[0]]++
			if len(row[1]) > 43 {
				t.Errorf("summary of %s does not fit 80 columns", row[0])
			}
		}
	}
	for _, c := range commands {
		if listed[c.Name] != 1 {
			t.Errorf("%s is listed %d times", c.Name, listed[c.Name])
		}
		delete(listed, c.Name)
		for _, arg := range c.Args {
			if arg["description"] == nil && arg["enum"] == nil && argHelp[c.Name+" "+arg["name"].(string)] == "" {
				t.Errorf("%s does not explain %s", c.Name, arg["name"])
			}
		}
	}
	if len(listed) != 0 {
		t.Errorf("unknown commands %v", listed)
	}
	for _, row := range agentList() {
		if text := agentSummaries[row["name"].(string)]; text == "" || len(text) > 46 {
			t.Errorf("summary of %s: %q", row["name"], text)
		}
	}
}
