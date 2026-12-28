package main

import (
	"encoding/json"
	"fetch/runtimecheck"
	"fetch/terminal"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"time"
)

// Decode only the public status fields. Never forward account or device records.
type serviceStatus struct {
	Service string `json:"service_status"`
	Version struct {
		Version string `json:"version"`
	} `json:"version"`
	DNS struct {
		Running bool `json:"running"`
	} `json:"dns"`
	SSH struct {
		Running bool `json:"running"`
	} `json:"ssh_proxy"`
}

func readLocal(base, path string, target any) bool {
	client := http.Client{
		Timeout:       1500 * time.Millisecond,
		Transport:     &http.Transport{DisableKeepAlives: true},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	resp, err := client.Get(base + path)
	if err != nil {
		return false
	}
	defer resp.Body.Close()
	return resp.StatusCode == 200 && json.NewDecoder(io.LimitReader(resp.Body, 1<<20)).Decode(target) == nil
}

// Tests replace these.
var (
	serviceURL = "http://127.0.0.1:60000"
	usbState   = usbLink
)

func usbLink() string {
	state := "not detected"
	links, _ := net.Interfaces()
	for _, link := range links {
		dev, err := filepath.EvalSymlinks(filepath.Join("/sys/class/net", link.Name, "device"))
		if err != nil {
			continue
		}
		maker, _ := os.ReadFile(filepath.Join(filepath.Dir(dev), "manufacturer"))
		if strings.TrimSpace(string(maker)) != "Tiiny" {
			continue
		}
		addresses, _ := link.Addrs()
		for _, address := range addresses {
			if ip, _, _ := net.ParseCIDR(address.String()); ip.To4() != nil && link.Flags&net.FlagUp != 0 {
				return "configured"
			}
		}
		state = "needs IPv4 setup"
	}
	return state
}

// localStatus returns an empty route while no box is connected.
func localStatus(base string) (svc serviceStatus, running bool, route string) {
	var devices struct {
		Effective *effectiveDevice `json:"effective_device"`
	}
	running = readLocal(base, "/status", &svc) && svc.Service == "running"
	if !running || !readLocal(base, "/devices_list", &devices) || devices.Effective == nil || devices.Effective.IP == "" {
		return svc, running, ""
	}
	return svc, running, devices.Effective.route()
}

type effectiveDevice struct {
	IP        string `json:"device_ip"`
	Local     bool   `json:"local"`
	USB       bool   `json:"usb"`
	Endpoints []struct {
		Kind    string `json:"kind"`
		Address string `json:"address"`
	} `json:"endpoints"`
}

// route names how the box is reached. Only this word leaves the record.
func (d effectiveDevice) route() string {
	if d.Local || d.USB {
		return "USB"
	}
	for _, endpoint := range d.Endpoints {
		if endpoint.Address == d.IP {
			switch endpoint.Kind {
			case "wifi":
				return "Wi-Fi"
			case "usb":
				return "USB"
			case "vpn":
				return "a VPN"
			}
		}
	}
	return "the local network"
}

// reading is one look at the installation and the connection. An empty desktop is not
// installed, and an empty route is not connected.
type reading struct {
	svc                 serviceStatus
	desktop, usb, route string
	running, runtimeOK  bool
}

func readStatus(root string) reading {
	var r reading
	r.svc, r.running, r.route = localStatus(serviceURL)
	app := filepath.Join(root, "app")
	r.desktop, _ = os.Readlink(filepath.Join(app, "current"))
	if _, err := os.Stat(filepath.Join(app, "current", "app.asar")); err != nil {
		r.desktop = ""
	}
	r.runtimeOK = runtimecheck.Check(filepath.Join(app, "electron-"+runtimecheck.Version)) == nil
	r.usb = usbState()
	return r
}

func diagnostics(root, command string, repaired bool) int {
	now := readStatus(root)
	svc, desktop, usb, route, running, runtimeOK := now.svc, now.desktop, now.usb, now.route, now.running, now.runtimeOK
	connected := route != ""
	if command != "doctor" {
		if command == "support" {
			structured = true
			if !desktopVersion.MatchString(desktop) {
				desktop = ""
			}
			if !desktopVersion.MatchString(svc.Version.Version) {
				svc.Version.Version = ""
			}
		}
		report := object{"launcher": version, "desktop": desktop, "service": svc.Version.Version, "running": running, "connected": connected, "dns": running && svc.DNS.Running, "ssh_proxy": running && svc.SSH.Running, "usb": usb, "electron": runtimecheck.Version, "runtime_ready": runtimeOK}
		if p := openPage(); p != nil {
			p.showStatus(now, markWidth)
			p.print()
		} else if structured {
			emit(report)
		} else {
			fmt.Printf("Launcher %s\nDesktop %s\nElectron %s (ready %t)\nPC service %s (running %t)\nDevice connected %t\nUSB %s\nDNS running %t\nSSH proxy running %t\n", version, displayVersion(desktop), runtimecheck.Version, runtimeOK, displayVersion(svc.Version.Version), running, connected, usb, running && svc.DNS.Running, running && svc.SSH.Running)
		}
		return 0
	}
	p := openPage()
	checks := []object{}
	code := 0
	check := func(name string, ok bool, hint string) {
		if ok {
			hint = ""
		} else {
			code = 3
		}
		checks = append(checks, object{"name": name, "ok": ok, "hint": hint})
		if !structured && p == nil {
			label := "ok"
			if !ok {
				label = "check"
			}
			fmt.Printf("%-6s %-24s %s\n", label, name, hint)
		}
	}
	check("Desktop", desktop != "", "Launch tiinyos to install the desktop.")
	check("Electron "+runtimecheck.Version, runtimeOK, "Start tiinyos to repair the runtime.")
	dir := filepath.Join(root, "data")
	for dir != filepath.Dir(dir) {
		if _, err := os.Stat(dir); !os.IsNotExist(err) {
			break
		}
		dir = filepath.Dir(dir)
	}
	check("Data permissions", syscall.Access(dir, 3) == nil, "Check write and search permissions on "+dir)
	check("PC service", running, "Start the desktop and check data/pcsvr.log.")
	check("USB ("+usb+")", usb == "configured" || connected, "Connect via USB or Wi-Fi. Use the desktop USB setup if prompted.")
	check("Device discovery", connected, "Power on the box and check USB or the local network.")
	if p != nil {
		p.showDoctor(checks, usb, route, repaired)
	} else if structured {
		emit(object{"items": checks})
	}
	return code
}
func displayVersion(v string) string {
	if v == "" {
		return "unavailable"
	}
	return v
}

type updateRow struct {
	Component, Installed, Latest, Error string
	Available                           bool
}

func checkUpdates(app string) int {
	tmp, err := os.MkdirTemp("", "tiinyos-update-")
	if err != nil {
		fatal(err)
	}
	helper := filepath.Join(tmp, "fetch")
	if err = os.WriteFile(helper, bundledFile("fetch"), 0700); err != nil {
		os.RemoveAll(tmp)
		fatal(err)
	}
	cmd := exec.Command(helper, "check", app, version)
	cmd.Stderr = os.Stderr
	data, err := cmd.Output()
	os.RemoveAll(tmp)
	if err != nil {
		fatal(err)
	}
	return reportUpdates(app, data)
}

func reportUpdates(app string, data []byte) int {
	var rows []updateRow
	if err := json.Unmarshal(data, &rows); err != nil {
		fatal(err)
	}
	code := 0
	p := openPage()
	for _, r := range rows {
		if r.Error != "" {
			code = 4
		}
		if structured {
			continue
		}
		if p == nil {
			fmt.Printf("%s  installed %s  latest %s  update available %t\n", r.Component, displayVersion(r.Installed), displayVersion(r.Latest), r.Available)
		}
		if r.Error != "" && (p == nil || terminal.On(os.Stderr) == nil) {
			fmt.Fprintln(os.Stderr, r.Error)
		}
	}
	if p != nil {
		p.showUpdates(app, rows)
	} else if structured {
		emit(object{"items": json.RawMessage(data)})
	}
	return code
}
