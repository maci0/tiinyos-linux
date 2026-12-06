// The desktop owns notice timing and presentation. This helper only observes OS settings.
package main

import (
	"bufio"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
)

type finding struct {
	Source   string `json:"source"`
	State    string `json:"state"`
	Identity string `json:"identity"`
}

func result(source string, known bool, values []string) finding {
	if len(values) > 0 {
		slices.Sort(values)
		sum := sha256.Sum256([]byte(strings.Join(values, "\x00")))
		return finding{source, "detected", hex.EncodeToString(sum[:])}
	}
	if known {
		return finding{source, "not_detected", ""}
	}
	return finding{source, "unknown", ""}
}

type query func(string, ...string) (string, bool)

func vpn(read query) finding {
	var active []string
	nm, known := read("nmcli", "-t", "-f", "TYPE,STATE,UUID", "connection", "show", "--active")
	for line := range strings.SplitSeq(nm, "\n") {
		fields := strings.Split(line, ":")
		if len(fields) == 3 && fields[1] == "activated" && fields[2] != "" && (fields[0] == "vpn" || fields[0] == "wireguard") {
			active = append(active, fields[2])
		}
	}
	var links []struct {
		Index int      `json:"ifindex"`
		Flags []string `json:"flags"`
		Info  struct {
			Kind string `json:"info_kind"`
		} `json:"linkinfo"`
	}
	raw, ok := read("ip", "-j", "-d", "link", "show", "up", "type", "wireguard")
	if ok && json.Unmarshal([]byte(raw), &links) == nil {
		for _, link := range links {
			if link.Info.Kind == "wireguard" && link.Index > 0 && slices.Contains(link.Flags, "UP") {
				active = append(active, "wg:"+strconv.Itoa(link.Index))
			}
		}
	}
	return result("system-vpn", known, active)
}

func desktop() string {
	for name := range strings.SplitSeq(strings.ToLower(os.Getenv("XDG_CURRENT_DESKTOP")), ":") {
		if name == "kde" || name == "gnome" {
			return name
		}
	}
	return ""
}

func proxy(read query, session string) finding {
	const source = "manual-system-proxy"
	var endpoints []string
	known := true
	switch session {
	case "kde":
		tool := "kreadconfig6"
		get := func(key string) (string, bool) {
			return read(tool, "--file", "kioslaverc", "--group", "Proxy Settings", "--key", key)
		}
		mode, ok := get("ProxyType")
		if !ok {
			tool = "kreadconfig5"
			mode, ok = get("ProxyType")
		}
		if !ok || mode != "1" {
			return result(source, ok && slices.Contains([]string{"", "0", "2", "3", "4"}, mode), nil)
		}
		for _, key := range []string{"httpProxy", "httpsProxy", "socksProxy"} {
			value, ok := get(key)
			known = known && ok
			parts := strings.Fields(value)
			if len(parts) == 0 {
				continue
			}
			address := parts[0]
			if !strings.Contains(address, "://") {
				address = "http://" + address
			}
			u, err := url.Parse(address)
			if err == nil && u.Hostname() != "" {
				endpoints = append(endpoints, key+"="+u.Host+" "+strings.Join(parts[1:], " "))
			}
		}
	case "gnome":
		mode, ok := read("gsettings", "get", "org.gnome.system.proxy", "mode")
		if !ok || mode != "'manual'" {
			return result(source, ok && (mode == "'none'" || mode == "'auto'"), nil)
		}
		for _, kind := range []string{"http", "https", "socks"} {
			schema := "org.gnome.system.proxy." + kind
			value, ok := read("gsettings", "get", schema, "host")
			known = known && ok
			host := strings.TrimSpace(strings.Trim(value, "'\""))
			if host == "" {
				continue
			}
			rawPort, ok := read("gsettings", "get", schema, "port")
			known = known && ok
			port, err := strconv.Atoi(rawPort)
			if err == nil && port > 0 && port <= 65535 {
				endpoints = append(endpoints, kind+"="+host+":"+rawPort)
			}
		}
	default:
		known = false
	}
	return result(source, known, endpoints)
}

func command(ctx context.Context, name string, args ...string) *exec.Cmd {
	cmd := exec.CommandContext(ctx, name, args...)
	cmd.SysProcAttr = &syscall.SysProcAttr{Pdeathsig: syscall.SIGTERM}
	return cmd
}

func monitor(ctx context.Context, changed func(), name string, args ...string) {
	cmd := command(ctx, name, args...)
	out, err := cmd.StdoutPipe()
	if err != nil || cmd.Start() != nil {
		return
	}
	lines := bufio.NewScanner(out)
	for lines.Scan() {
		changed()
	}
	_ = cmd.Wait()
}

func monitorSettings(ctx context.Context, file string, changed func()) {
	previous, _ := os.Stat(file)
	tick := time.NewTicker(time.Second)
	defer tick.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
			next, _ := os.Stat(file)
			if next != nil && (previous == nil || !os.SameFile(previous, next) || previous.ModTime() != next.ModTime()) || next == nil && previous != nil {
				changed()
			}
			previous = next
		}
	}
}

func main() {
	// The launcher isolates TiinyOS preferences. Query the desktop user's own settings.
	if os.Getenv("TIINY_ASAR") != "" {
		for _, key := range []string{"XDG_CONFIG_HOME", "XDG_DATA_HOME"} {
			if value := os.Getenv("TIINY_USER_" + key); value != "" {
				_ = os.Setenv(key, value)
			} else {
				_ = os.Unsetenv(key)
			}
		}
	}
	_ = os.Setenv("LC_ALL", "C")
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	var mu sync.Mutex
	encoder := json.NewEncoder(os.Stdout)
	write := func(message any) {
		mu.Lock()
		defer mu.Unlock()
		_ = encoder.Encode(message)
	}
	write(map[string]any{"type": "ready", "protocol": 1})
	changed := func() { write(map[string]string{"type": "changed"}) }
	go monitor(ctx, changed, "nmcli", "monitor")
	go monitor(ctx, changed, "ip", "monitor", "link")
	session := desktop()
	if config, err := os.UserConfigDir(); err == nil {
		switch session {
		case "kde":
			go monitorSettings(ctx, filepath.Join(config, "kioslaverc"), changed)
		case "gnome":
			go monitorSettings(ctx, filepath.Join(config, "dconf", "user"), changed)
		}
	}
	in := bufio.NewScanner(os.Stdin)
	for in.Scan() {
		line := in.Text()
		if line == "QUIT" {
			return
		}
		raw, ok := strings.CutPrefix(line, "SNAPSHOT ")
		id, err := strconv.ParseInt(raw, 10, 64)
		if !ok || err != nil || id < 1 || id > 1<<53-1 {
			continue
		}
		deadline, stop := context.WithTimeout(ctx, 3500*time.Millisecond)
		read := func(name string, args ...string) (string, bool) {
			cmd := command(deadline, name, args...)
			output, err := cmd.StdoutPipe()
			if err != nil || cmd.Start() != nil {
				return "", false
			}
			b, err := io.ReadAll(io.LimitReader(output, 65537))
			_ = output.Close()
			if cmd.Wait() != nil || err != nil || len(b) > 65536 {
				return "", false
			}
			return strings.TrimSpace(string(b)), true
		}
		v := make(chan finding, 1)
		go func() { v <- vpn(read) }()
		p := proxy(read, session)
		write(map[string]any{"type": "snapshot", "id": id, "proxy": p, "vpn": <-v})
		stop()
	}
}
