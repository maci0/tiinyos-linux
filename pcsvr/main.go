// Linux stand-in for the Tiiny PC service (pcsvr).
//
// TiinyOS resolves names such as api.tiiny, then waits for one "connection" message on
// ws://127.0.0.1:60000/devices_list/ws. Like the closed Windows/macOS Go service, this
// Linux service answers names on 127.0.0.1:60053 and publishes gadget discovery results
// (UDP 39217, token GADGET_DISCOVER_V1, or HTTP :39218/device.json).
package main

import (
	"cmp"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"maps"
	"net"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/google/uuid"
)

const (
	defaultAPIHost      = "127.0.0.1"
	defaultAPIPort      = 60000
	defaultDNSPort      = 60053
	defaultDiscoverUDP  = 39217
	defaultDiscoverHTTP = 39218
	defaultDevicePath   = "/device.json"
	defaultToken        = "GADGET_DISCOVER_V1"
	defaultDomain       = "tiiny.local"
	defaultDeviceTTL    = 8 * time.Second
	discoverEvery       = time.Second
	responseWindow      = 800 * time.Millisecond
	httpDiscoverTimeout = time.Second
	sshListenPort       = 60022
	deviceSSHPort       = 3588
	deviceHTTPPort      = 80
	maxBody             = 1 << 20
	dnsTTL              = 60
	bindRetryFor        = 65 * time.Second
	bindRetryEvery      = 250 * time.Millisecond
)

func main() {
	configPath := flag.String("f", "pcsvr-api.yaml", "service config (port and discovery settings are read)")
	portFile := flag.String("port-file", "", "write the bound HTTP port here (for Port: 0, a free port)")
	printCatalog := flag.Bool("print-store-catalog", false, "print the packaged Linux Agent Store catalog and exit")
	usbDHCP := flag.String("usb-dhcp", "", "as root (pkexec): bring up this Tiiny USB link and take its DHCP lease, then exit")
	apiNamesSetup := flag.String("api-names", "", "as root (pkexec): point the API names in /etc/hosts at this box address, then exit")
	flag.Parse()
	if *printCatalog {
		catalog, _, err := withLinuxIntegrations(packagedStoreCatalog, false)
		if err != nil {
			log.Fatal(err)
		}
		if _, err := os.Stdout.Write(catalog); err != nil {
			log.Fatal(err)
		}
		return
	}
	if *usbDHCP != "" {
		if err := configureUSBLink(*usbDHCP); err != nil {
			log.Fatal(err)
		}
		return
	}

	if *apiNamesSetup != "" {
		if err := configureAPINames(*apiNamesSetup); err != nil {
			log.Fatal(err)
		}
		return
	}

	cfg := loadConfig(*configPath)
	listener, err := listenRetry(func() (net.Listener, error) {
		return net.Listen("tcp", net.JoinHostPort(cfg.Host, strconv.Itoa(cfg.Port)))
	})
	if err != nil {
		log.Fatal(err)
	}
	port := listener.Addr().(*net.TCPAddr).Port
	log.Printf("pcsvr linux %s listening on %s:%d", versionString(), cfg.Host, port)
	if *portFile != "" {
		if err := os.WriteFile(*portFile, []byte(strconv.Itoa(port)+"\n"), 0o644); err != nil {
			log.Fatal(err)
		}
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	cfg.Port = port
	var ui net.Listener
	if cfg.WebUI {
		ui, err = net.Listen("tcp4", net.JoinHostPort(defaultAPIHost, strconv.Itoa(cfg.WebUIPort)))
		if err != nil {
			log.Printf("control center listener unavailable: %v; serving /webui on the API port", err)
			cfg.WebUI = false
		} else {
			cfg.WebUIPort = ui.Addr().(*net.TCPAddr).Port
		}
	}
	state := newState(cfg)
	go state.bridge.audit.maintain(ctx)
	state.publisher = &publisherCatalog{url: publicCatalogURL}
	if err := state.bridge.prepareIdentity(); err != nil {
		log.Printf("File Bridge: %v", err)
	}
	if cfg.Discover {
		go state.discoverLoop(ctx)
		go newTailnetDiscovery(state).run(ctx)
	}
	if cfg.DNS {
		go serveDNS(ctx, cfg, state)
	}
	if cfg.SSH {
		go serveSSH(ctx, cfg, state)
	}
	if cfg.APINames {
		go state.apiNames.watch(ctx, state.targetIP)
	}
	if cfg.USBLink {
		go state.usb.watch(ctx)
	}

	transport := newDeviceTransport(state, deviceHTTPPort)
	mux := serviceMuxWithTransport(state, transport)
	grants := http.NewServeMux()
	state.registerModelGrants(grants, transport)
	go (&containerGateway{state, grants, containerNetworks}).run(ctx, port)
	if ui != nil {
		uiServer := &http.Server{Handler: controlCenterMux(mux), ReadHeaderTimeout: 5 * time.Second}
		defer uiServer.Close()
		go func() {
			if err := uiServer.Serve(ui); err != nil && !errors.Is(err, http.ErrServerClosed) {
				log.Printf("control center: %v", err)
			}
		}()
	}
	catalog := http.NewServeMux()
	registerCompat(catalog)
	handler := proxyOrLocal(mux, catalog, func() deviceRoute {
		return state.current().Data.route(deviceHTTPPort)
	}, transport)
	server := &http.Server{
		Handler:           handler,
		ReadHeaderTimeout: 5 * time.Second,
	}
	go func() {
		<-ctx.Done()
		shut, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		_ = server.Shutdown(shut)
	}()
	err = server.Serve(listener)
	if err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatal(err)
	}
}

type config struct {
	Host          string
	Port          int
	DNSHost       string
	DNSPort       int
	DNSRecordTTL  uint32
	SSHHost       string
	SSHPort       int
	SSHTargetPort int
	WebUI         bool
	WebUIPort     int
	DiscoverUDP   int
	DiscoverHTTP  int
	DevicePath    string
	Token         string
	Domain        string
	DeviceTTL     time.Duration
	Discover      bool
	DNS           bool
	SSH           bool
	USBLink       bool
	APINames      bool
}

func (cfg config) dnsAddress() string {
	return net.JoinHostPort(cmp.Or(cfg.DNSHost, cfg.Host), strconv.Itoa(cfg.DNSPort))
}

func (cfg config) sshAddress() string {
	return net.JoinHostPort(cmp.Or(cfg.SSHHost, cfg.Host), strconv.Itoa(cfg.SSHPort))
}

func loadConfig(path string) config {
	cfg := config{
		Host:          defaultAPIHost,
		Port:          defaultAPIPort,
		DNSPort:       defaultDNSPort,
		DNSRecordTTL:  dnsTTL,
		SSHPort:       sshListenPort,
		SSHTargetPort: deviceSSHPort,
		WebUIPort:     60001,
		DiscoverUDP:   defaultDiscoverUDP,
		DiscoverHTTP:  defaultDiscoverHTTP,
		DevicePath:    defaultDevicePath,
		Token:         defaultToken,
		Domain:        defaultDomain,
		DeviceTTL:     defaultDeviceTTL,
		Discover:      true,
		DNS:           true,
		SSH:           true,
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		log.Printf("config %s unreadable (%v); using defaults", path, err)
		return cfg
	}
	// Read only the required integer and string fields of the shipped go-zero yaml.
	section := ""
	for line := range strings.SplitSeq(string(raw), "\n") {
		trim := strings.TrimSpace(line)
		if trim == "" || strings.HasPrefix(trim, "#") {
			continue
		}
		if !strings.HasPrefix(line, " ") && !strings.HasPrefix(line, "\t") {
			section = ""
			if strings.HasSuffix(trim, ":") && !strings.Contains(trim, " ") {
				section = strings.TrimSuffix(trim, ":")
				continue
			}
		}
		key, val, ok := strings.Cut(trim, ":")
		if !ok {
			continue
		}
		key = strings.TrimSpace(key)
		val = strings.Trim(strings.TrimSpace(val), `"'`)
		switch section + "." + key {
		case ".Host":
			cfg.Host = val
		case ".Port":
			cfg.Port = atoi(val, cfg.Port)
		case "WebUI.Enabled":
			cfg.WebUI = val == "true"
		case "WebUI.Port":
			cfg.WebUIPort = atoi(val, cfg.WebUIPort)
		case "DNS.ListenPort":
			cfg.DNSPort = atoi(val, cfg.DNSPort)
		case "DNS.ListenHost":
			cfg.DNSHost = val
		case "DNS.TTLSeconds":
			if ttl, err := strconv.ParseUint(val, 10, 31); err == nil {
				cfg.DNSRecordTTL = uint32(ttl)
			}
		case "DNS.Domain":
			cfg.Domain = strings.TrimSuffix(val, ".")
		case "DeviceDiscovery.UDPPort":
			cfg.DiscoverUDP = atoi(val, cfg.DiscoverUDP)
		case "DeviceDiscovery.HTTPPort":
			cfg.DiscoverHTTP = atoi(val, cfg.DiscoverHTTP)
		case "DeviceDiscovery.HTTPPath":
			cfg.DevicePath = val
		case "DeviceDiscovery.RequestToken":
			cfg.Token = val
		case "DeviceDiscovery.DeviceTTLSeconds":
			cfg.DeviceTTL = time.Duration(atoi(val, 8)) * time.Second
		case "DeviceDiscovery.Enabled":
			cfg.Discover = val != "false"
		case "DNS.Enabled":
			cfg.DNS = val != "false"
		case "SSHProxy.Enabled":
			cfg.SSH = val != "false"
		case "SSHProxy.Host":
			cfg.SSHHost = val
		case "SSHProxy.Port":
			cfg.SSHPort = atoi(val, cfg.SSHPort)
		case "SSHProxy.TargetPort":
			cfg.SSHTargetPort = atoi(val, cfg.SSHTargetPort)
		case "APINames.Enabled":
			cfg.APINames = val == "true"
		case "USBLink.Enabled":
			cfg.USBLink = val == "true"
		}
	}
	return cfg
}

func atoi(s string, fallback int) int {
	n, err := strconv.Atoi(s)
	if err != nil {
		return fallback
	}
	return n
}

func versionString() string {
	return "1.0.3-linux"
}

// device is one Tiiny box, possibly reachable on USB and on the LAN.
type device struct {
	SchemaVersion  string              `json:"schema_version,omitempty"`
	DeviceName     string              `json:"device_name"`
	DeviceID       string              `json:"device_id"`
	SerialNumber   string              `json:"serial_number,omitempty"`
	Hostname       string              `json:"hostname,omitempty"`
	DiscoveryToken string              `json:"discovery_token,omitempty"`
	IPv4Addresses  []ipOnIface         `json:"ipv4_addresses,omitempty"`
	IPv6Addresses  advertisedEndpoints `json:"ipv6_addresses,omitempty"`
	Preferred      advertisedEndpoints `json:"preferred_endpoints,omitempty"`
	USB            *usbLink            `json:"usb,omitempty"`
	Service        *gadgetSvc          `json:"service,omitempty"`
	seen           time.Time
	probedIP       string
	lanPeer        string
	lanExpires     time.Time
	endpoints      []deviceEndpoint
}

type ipOnIface struct {
	Interface string `json:"interface"`
	Address   string `json:"address"`
}

type usbLink struct {
	Interface string `json:"interface"`
	Active    int    `json:"active"`
	Network   string `json:"network,omitempty"`
	DeviceIP  string `json:"device_ip"`
	HostIP    string `json:"host_ip,omitempty"`
}

type gadgetSvc struct {
	HTTPPort int    `json:"http_port"`
	HTTPPath string `json:"http_path"`
}

// published is the shape TiinyOS reads off the devices_list socket.
type published struct {
	*discoveryInterface
	DeviceID     string           `json:"device_id"`
	DeviceName   string           `json:"device_name,omitempty"`
	DeviceIP     string           `json:"device_ip"`
	Local        bool             `json:"local"`
	USB          bool             `json:"usb"`
	Reachable    bool             `json:"reachable"`
	Interface    string           `json:"interface,omitempty"`
	SerialNumber string           `json:"serial_number,omitempty"`
	IPv4         []string         `json:"ipv4,omitempty"`
	MetadataURL  string           `json:"metadata_url,omitempty"`
	LastSeenAt   string           `json:"last_seen_at,omitempty"`
	Endpoints    []deviceEndpoint `json:"endpoints,omitempty"`
	tailnetIP    string
}

type deviceList struct {
	Status          string      `json:"status"`
	ErrorCode       int         `json:"error_code"`
	DeviceCount     int         `json:"device_count"`
	Devices         []published `json:"devices"`
	LocalDevices    []published `json:"local_devices"`
	SelectedDevice  *published  `json:"selected_device"`
	EffectiveDevice *published  `json:"effective_device"`
	UserInfo        any         `json:"user_info"`
	Msg             string      `json:"msg"`
}

type snapshot struct {
	Event string     `json:"event"`
	Data  deviceList `json:"data"`
}

// wsEvent is the two-field envelope writeDevicesListWSEvent builds.
// Data is a device item for device_added, device_updated, and
// device_unreachable, and a selected device for device_selected.
type wsEvent struct {
	Event string `json:"event"`
	Data  any    `json:"data"`
}

// deviceEvent is the 184-byte item for those three events. Unavailable Linux fields stay
// empty. omitempty matches the last four recovered tags.
type deviceEvent struct {
	DeviceID               string           `json:"device_id"`
	DeviceIP               string           `json:"device_ip"`
	IPv4                   []string         `json:"ipv4"`
	DeviceName             string           `json:"device_name"`
	MetadataURL            string           `json:"metadata_url"`
	LastSeenAt             string           `json:"last_seen_at"`
	Reachable              bool             `json:"reachable"`
	USB                    bool             `json:"usb"`
	Local                  bool             `json:"local"`
	ConnectionType         string           `json:"connection_type"`
	Endpoints              []deviceEndpoint `json:"endpoints,omitempty"`
	OSUSBEventAt           string           `json:"os_usb_event_at,omitempty"`
	USBAppearanceLatencyMS int64            `json:"usb_appearance_latency_ms,omitempty"`
	ChangedFields          []string         `json:"changed_fields,omitempty"`
	Previous               any              `json:"previous,omitempty"`
}

// selectedEvent is the 64-byte device_selected value. selectedDevicesEqual
// compares device_id and the local byte. user_info stays nil.
type selectedEvent struct {
	DeviceID   string `json:"device_id"`
	DeviceIP   string `json:"device_ip"`
	DeviceName string `json:"device_name"`
	Local      bool   `json:"local"`
	Reachable  bool   `json:"reachable"`
	UserInfo   any    `json:"user_info,omitempty"`
}

type state struct {
	cfg           config
	mu            sync.Mutex
	found         map[string]*device
	tailnet       map[string]*tailnetPeer
	selected      string
	autoSelect    bool
	selectedLocal *bool
	dnsListenAddr string
	sshListenAddr string
	authKeys      map[string]string
	clients       map[chan []wsEvent]struct{}
	wsPrev        snapshot
	svc           *serviceState
	publisher     *publisherCatalog
	bridge        fileBridgeState
	model         modelGrants
	usb           *usbLinkWatch
	apiNames      *apiNamesState
}

func newState(cfg config) *state {
	return &state{
		cfg:        cfg,
		autoSelect: true,
		bridge:     fileBridgeState{runtimeID: uuid.NewString()},
		found:      map[string]*device{},
		authKeys:   map[string]string{},
		clients:    map[chan []wsEvent]struct{}{},
		usb:        &usbLinkWatch{links: map[int]*usbLinkStatus{}},
		apiNames:   &apiNamesState{},
	}
}

func (s *state) current() snapshot {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.currentLocked()
}

func (s *state) currentLocked() snapshot {
	now := time.Now()
	var snap snapshot
	snap.Event = "connection"
	snap.Data.Status = "ok"
	var selected, preferred, alternate *published
	deviceCount := 0
	maps.DeleteFunc(s.found, func(_ string, dev *device) bool { return now.Sub(dev.seen) > s.cfg.DeviceTTL })
	ids := slices.Collect(maps.Keys(s.found))
	for id := range s.tailnet {
		if s.found[id] == nil {
			ids = append(ids, id)
		}
	}
	for _, id := range ids {
		dev, peer := s.found[id], s.tailnet[id]
		var views []published
		if dev != nil {
			if pub := publish(dev); pub.Reachable {
				views = append(views, pub)
				network := false
				lan := publishPath(dev, &network)
				if pub.Local && lan.Reachable && lan.DeviceIP == dev.lanPeer && now.Before(dev.lanExpires) {
					views = append(views, lan)
				}
			}
		}
		if peer != nil {
			if len(views) == 0 {
				views = append(views, peer.publish())
			}
			for i := range views {
				views[i].tailnetIP = peer.dev.probedIP
				views[i].Endpoints = peer.mergeEndpoints(views[i].Endpoints)
			}
		}
		if len(views) == 0 {
			continue
		}
		pub := views[0]
		deviceCount++
		preferred = &pub
		for _, view := range views {
			if view.Local {
				snap.Data.LocalDevices = append(snap.Data.LocalDevices, view)
			} else {
				snap.Data.Devices = append(snap.Data.Devices, view)
			}
			if id == s.selected && (s.selectedLocal != nil && view.Local == *s.selectedLocal ||
				s.selectedLocal == nil && view.Local == pub.Local) {
				selected = &view
			} else if id == s.selected && s.selectedLocal != nil &&
				(view.Local || view.DeviceIP == view.tailnetIP || dev.lanPeer == view.DeviceIP && now.Before(dev.lanExpires)) {
				alternate = &view
			}
		}
	}
	if selected == nil && s.autoSelect && deviceCount == 1 {
		selected = preferred
		s.selected = selected.DeviceID
	}
	effective := selected
	if selected == nil && s.selectedLocal != nil && s.selected != "" {
		effective = alternate
		// Keep the user's chosen interface visible until it returns. Only
		// a recently observed interface of that same device may take over.
		last := s.wsPrev.Data.SelectedDevice
		if alternate != nil && !*s.selectedLocal {
			view := selectionView(s.found[s.selected], false)
			selected = &view
		} else if last != nil && last.DeviceID == s.selected && last.Local == *s.selectedLocal {
			copy := *last
			selected = &copy
			selected.Reachable = false
		} else {
			selected = &published{DeviceID: s.selected, Local: *s.selectedLocal, USB: *s.selectedLocal}
		}
	}
	for _, view := range []*published{selected, effective} {
		if view != nil {
			view.IPv4 = nil
			view.MetadataURL = ""
			view.LastSeenAt = ""
			view.Endpoints = nil
		}
	}
	snap.Data.SelectedDevice = selected
	snap.Data.EffectiveDevice = effective
	if snap.Data.Devices == nil {
		snap.Data.Devices = []published{}
	}
	if snap.Data.LocalDevices == nil {
		snap.Data.LocalDevices = []published{}
	}
	snap.Data.DeviceCount = len(snap.Data.Devices) + len(snap.Data.LocalDevices)
	return snap
}

func publish(dev *device) published {
	return publishPath(dev, nil)
}

func publishPath(dev *device, local *bool) published {
	usbIP := ""
	usbIface := ""
	if dev.USB != nil && dev.USB.Active != 0 && net.ParseIP(dev.USB.DeviceIP).To4() != nil &&
		(dev.USB.DeviceIP == dev.probedIP || hostHasIP(dev.USB.HostIP)) {
		usbIP = dev.USB.DeviceIP
		usbIface = dev.USB.Interface
	}
	lanIP := ""
	lanIface := ""
	// DHCP can change before the device refreshes its advertised interface list.
	if time.Now().Before(dev.lanExpires) && net.ParseIP(dev.lanPeer).To4() != nil && dev.lanPeer != dev.usbDeviceIP() {
		lanIP = dev.lanPeer
	}
	for _, addr := range dev.IPv4Addresses {
		if net.ParseIP(addr.Address).To4() == nil || addr.Address == dev.usbDeviceIP() {
			continue
		}
		if lanIP == "" || addr.Address == lanIP {
			lanIP = addr.Address
			lanIface = addr.Interface
		}
	}
	useUSB := usbIP != ""
	if local != nil {
		useUSB = *local
	}
	ip, iface := lanIP, lanIface
	if useUSB {
		ip, iface = usbIP, usbIface
	}
	var ipv4 []string
	if ip != "" {
		ipv4 = append(ipv4, ip)
	}
	for _, addr := range dev.IPv4Addresses {
		if net.ParseIP(addr.Address).To4() == nil || (addr.Address == dev.usbDeviceIP() && usbIP == "") {
			continue
		}
		seen := slices.Contains(ipv4, addr.Address)
		if !seen {
			ipv4 = append(ipv4, addr.Address)
		}
	}
	return published{
		DeviceID:     dev.DeviceID,
		DeviceName:   dev.DeviceName,
		DeviceIP:     ip,
		Local:        useUSB,
		USB:          useUSB,
		Reachable:    ip != "",
		Interface:    iface,
		SerialNumber: dev.SerialNumber,
		IPv4:         ipv4,
		MetadataURL:  metadataURL(ip),
		LastSeenAt:   dev.seen.UTC().Format(time.RFC3339Nano),
		Endpoints:    dev.endpoints,
	}
}

// metadataURL is the 21-byte format "http://%s/device.json". The host
// is the selected address plus the discovery port.
func metadataURL(ip string) string {
	if ip == "" {
		return ""
	}
	return "http://" + net.JoinHostPort(ip, strconv.Itoa(defaultDiscoverHTTP)) + defaultDevicePath
}

func (dev *device) usbDeviceIP() string {
	if dev.USB == nil {
		return ""
	}
	return dev.USB.DeviceIP
}

func hostHasIP(ip string) bool {
	if ip == "" {
		return false
	}
	addrs, _ := net.InterfaceAddrs()
	for _, addr := range addrs {
		ipnet, ok := addr.(*net.IPNet)
		if ok && ipnet.IP.String() == ip {
			return true
		}
	}
	return false
}

func (s *state) targetIP() string {
	if device := s.current().Data.EffectiveDevice; device != nil {
		return device.DeviceIP
	}
	return ""
}

func (s *state) subscribe() (snapshot, chan []wsEvent, func()) {
	ch := make(chan []wsEvent, 16)
	s.mu.Lock()
	first := s.currentLocked()
	s.publishLocked(first)
	s.clients[ch] = struct{}{}
	s.mu.Unlock()
	return first, ch, func() {
		s.mu.Lock()
		delete(s.clients, ch)
		s.mu.Unlock()
	}
}

func (s *state) publishChange() {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.publishLocked(s.currentLocked())
}

func (s *state) publishLocked(next snapshot) {
	s.checkBridgeTargetLocked()
	events := diffDeviceEvents(s.wsPrev, next)
	s.wsPrev = next
	if len(events) == 0 {
		return
	}
	for ch := range s.clients {
		select {
		case ch <- events:
		default:
			delete(s.clients, ch)
			close(ch)
		}
	}
}

func deviceItems(snap snapshot) []published {
	return append(append([]published{}, snap.Data.LocalDevices...), snap.Data.Devices...)
}

func asDeviceEvent(p published) deviceEvent {
	kind := "network"
	if p.Local || p.USB {
		kind = "usb"
	}
	ipv4 := p.IPv4
	if ipv4 == nil {
		ipv4 = []string{}
	}
	return deviceEvent{
		DeviceID:       p.DeviceID,
		DeviceIP:       p.DeviceIP,
		IPv4:           ipv4,
		DeviceName:     p.DeviceName,
		MetadataURL:    p.MetadataURL,
		LastSeenAt:     p.LastSeenAt,
		Reachable:      p.Reachable,
		USB:            p.USB,
		Local:          p.Local,
		ConnectionType: kind,
		Endpoints:      p.Endpoints,
	}
}

func asSelected(list deviceList) *selectedEvent {
	// The desktop resolves its initial selection to the effective route when available.
	p := cmp.Or(list.EffectiveDevice, list.SelectedDevice)
	if p == nil {
		return nil
	}
	return &selectedEvent{
		DeviceID:   p.DeviceID,
		DeviceIP:   p.DeviceIP,
		DeviceName: p.DeviceName,
		Local:      p.Local,
		Reachable:  p.Reachable,
	}
}

// selectedEqual is selectedDevicesEqual: both nil, or the same
// device_id and the same local byte.
func selectedEqual(a, b *selectedEvent) bool {
	if a == nil || b == nil {
		return a == nil && b == nil
	}
	return a.DeviceID == b.DeviceID && a.Local == b.Local
}

// USB and LAN observations of one box have independent lifetimes.
func diffDeviceEvents(prev, next snapshot) []wsEvent {
	type route struct {
		id    string
		local bool
	}
	before := map[route]published{}
	for _, item := range deviceItems(prev) {
		before[route{item.DeviceID, item.Local}] = item
	}
	after := map[route]published{}
	for _, item := range deviceItems(next) {
		after[route{item.DeviceID, item.Local}] = item
	}
	var added, updated, gone []published
	changed := map[route][]string{}
	for _, item := range deviceItems(next) {
		old, ok := before[route{item.DeviceID, item.Local}]
		if !ok {
			added = append(added, item)
			continue
		}
		var fields []string
		if old.DeviceIP != item.DeviceIP {
			fields = append(fields, "device_ip")
		}
		if !slices.Equal(old.IPv4, item.IPv4) {
			fields = append(fields, "ipv4")
		}
		if old.DeviceName != item.DeviceName {
			fields = append(fields, "device_name")
		}
		if old.MetadataURL != item.MetadataURL {
			fields = append(fields, "metadata_url")
		}
		if old.Reachable != item.Reachable {
			fields = append(fields, "reachable")
		}
		if !slices.Equal(old.Endpoints, item.Endpoints) {
			fields = append(fields, "endpoints")
		}
		if len(fields) > 0 {
			updated = append(updated, item)
			changed[route{item.DeviceID, item.Local}] = fields
		}
	}
	for _, item := range deviceItems(prev) {
		if _, ok := after[route{item.DeviceID, item.Local}]; !ok {
			gone = append(gone, item)
		}
	}
	out := make([]wsEvent, 0, len(added)+len(updated)+len(gone)+1)
	for _, item := range added {
		out = append(out, wsEvent{Event: "device_added", Data: asDeviceEvent(item)})
	}
	for _, item := range updated {
		ev := asDeviceEvent(item)
		ev.ChangedFields = changed[route{item.DeviceID, item.Local}]
		ev.Previous = asDeviceEvent(before[route{item.DeviceID, item.Local}])
		out = append(out, wsEvent{Event: "device_updated", Data: ev})
	}
	beforeRemovals := len(out)
	for _, item := range gone {
		item.Reachable = false
		out = append(out, wsEvent{Event: "device_unreachable", Data: asDeviceEvent(item)})
	}
	sel := asSelected(next.Data)
	if !selectedEqual(asSelected(prev.Data), sel) {
		position := len(out)
		if next.Data.EffectiveDevice != nil {
			// Select the available path before the desktop sees the old one disappear.
			position = beforeRemovals
		}
		out = slices.Insert(out, position, wsEvent{Event: "device_selected", Data: sel})
	}
	return out
}

func (s *state) observe(dev *device) {
	s.observeOn(dev, endpointHostLinks(discoveryLinks()))
}
func (s *state) observeOn(dev *device, links []endpointHostLink) {
	if dev.DeviceID == "" {
		return
	}
	dev.seen = time.Now()
	s.mu.Lock()
	prev := s.found[dev.DeviceID]
	if dev.lanPeer != "" {
		dev.lanExpires = dev.seen.Add(s.cfg.DeviceTTL)
	} else if prev != nil && dev.seen.Before(prev.lanExpires) {
		dev.lanPeer, dev.lanExpires = prev.lanPeer, prev.lanExpires
	}
	dev.endpoints = dev.directEndpoints(links)
	s.found[dev.DeviceID] = dev
	s.mu.Unlock()
	if prev == nil {
		log.Printf("device %s (%s) at usb=%v", dev.DeviceID, dev.DeviceName, dev.USB != nil && dev.USB.DeviceIP != "")
	}
	s.publishChange()
}

func (s *state) discoverLoop(ctx context.Context) {
	timer := time.NewTimer(0)
	defer timer.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case start := <-timer.C:
			s.probe(ctx)
			interval := discoverEvery
			// Leave two chances to refresh a stable device before its lease expires.
			s.mu.Lock()
			if target := s.wsPrev.Data.EffectiveDevice; target != nil {
				if dev := s.found[target.DeviceID]; dev != nil && !dev.seen.Before(start) {
					interval = max(interval, min(3*time.Second, s.cfg.DeviceTTL/3))
				}
			}
			s.mu.Unlock()
			timer.Reset(max(0, interval-time.Since(start)))
		}
	}
}

func (s *state) probe(ctx context.Context) {
	if peer := os.Getenv("TIINY_POCKET_IP"); peer != "" {
		s.probePocket(ctx, peer)
		s.publishChange()
		return
	}
	links := discoveryLinks()
	hosts := endpointHostLinks(links)
	s.probeUDP(ctx, links, hosts)
	s.probeUSBHTTP(ctx, links, hosts)
	s.publishChange() // Expired devices must also notify subscribers when discovery is silent.
}

func (s *state) probeUDP(ctx context.Context, links []discoveryLink, hosts []endpointHostLink) {
	conn, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4zero, Port: 0})
	if err != nil {
		return
	}
	defer conn.Close()
	_ = conn.SetReadDeadline(time.Now().Add(responseWindow))
	targets := []string{net.IPv4bcast.String()}
	for _, iface := range links {
		if iface.Flags&net.FlagBroadcast == 0 {
			continue
		}
		for _, ipnet := range iface.v4 {
			bcast := broadcast(ipnet)
			if bcast != nil {
				targets = append(targets, bcast.String())
			}
		}
	}
	seen := map[string]struct{}{}
	for _, target := range targets {
		if _, ok := seen[target]; ok {
			continue
		}
		seen[target] = struct{}{}
		dst, err := net.ResolveUDPAddr("udp4", net.JoinHostPort(target, strconv.Itoa(s.cfg.DiscoverUDP)))
		if err != nil {
			continue
		}
		_, _ = conn.WriteToUDP([]byte(s.cfg.Token), dst)
	}
	buf := make([]byte, 64*1024)
	deadline := time.Now().Add(responseWindow)
	for time.Now().Before(deadline) {
		_ = conn.SetReadDeadline(deadline)
		n, peer, err := conn.ReadFromUDP(buf)
		if err != nil {
			return
		}
		dev, ok := parseDevice(buf[:n])
		if ok {
			if peer.IP.String() != dev.usbDeviceIP() {
				dev.lanPeer = peer.IP.String()
			}
			s.observeOn(dev, hosts)
		}
	}
	_ = ctx
}

func broadcast(n *net.IPNet) net.IP {
	ip := n.IP.To4()
	mask := net.IP(n.Mask).To4()
	if ip == nil || mask == nil {
		return nil
	}
	out := make(net.IP, 4)
	for i := range 4 {
		out[i] = ip[i] | ^mask[i]
	}
	return out
}

func (s *state) probeUSBHTTP(ctx context.Context, links []discoveryLink, hosts []endpointHostLink) {
	client := &http.Client{Timeout: httpDiscoverTimeout}
	for _, iface := range links {
		v4 := iface.v4
		// A CDC NCM link may be up without an address. Probe device.json on the gadget's
		// link-local range from that interface.
		if len(v4) == 0 && isGadgetLink(iface.Name) {
			s.probeGadgetLink(ctx, client, iface.Name, hosts)
			continue
		}
		for _, ipnet := range v4 {
			peer := pointToPointPeer(ipnet)
			if peer == nil || !isGadgetLink(iface.Name) && !isUSBIface(iface.Name) {
				continue
			}
			dev, ok := s.fetchDevice(ctx, client, peer.String())
			if !ok {
				continue
			}
			if dev.USB == nil {
				dev.USB = &usbLink{Interface: iface.Name, Active: 1, DeviceIP: peer.String(), HostIP: ipnet.IP.String()}
			}
			s.observeOn(dev, hosts)
		}
	}
}

func (s *state) probeGadgetLink(ctx context.Context, client *http.Client, name string, hosts []endpointHostLink) {
	// The link is up and has no address yet. These are the addresses a
	// CDC NCM gadget answers on before the host is configured.
	for _, peer := range []string{"169.254.0.2", "169.254.1.2", "192.168.7.2", "172.17.7.177"} {
		dev, ok := s.fetchDevice(ctx, client, peer)
		if !ok {
			continue
		}
		if dev.USB == nil {
			dev.USB = &usbLink{Interface: name, Active: 1, DeviceIP: peer}
		}
		s.observeOn(dev, hosts)
		return
	}
}

func (s *state) fetchDevice(ctx context.Context, client *http.Client, peer string) (*device, bool) {
	url := fmt.Sprintf("http://%s:%d%s", peer, s.cfg.DiscoverHTTP, s.cfg.DevicePath)
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return nil, false
	}
	resp, err := client.Do(req)
	if err != nil {
		return nil, false
	}
	body, _ := io.ReadAll(io.LimitReader(resp.Body, maxBody))
	resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, false
	}
	dev, ok := parseDevice(body)
	if !ok {
		return nil, false
	}
	dev.probedIP = peer
	return dev, true
}

func isGadgetLink(name string) bool {
	raw, err := os.ReadFile("/sys/class/net/" + name + "/device/uevent")
	if err != nil {
		return false
	}
	text := string(raw)
	return strings.Contains(text, "cdc_ncm") || strings.Contains(text, "cdc_ether") || strings.Contains(text, "rndis")
}

func isUSBIface(name string) bool {
	switch {
	case strings.HasPrefix(name, "enx"),
		strings.HasPrefix(name, "usb"),
		strings.HasPrefix(name, "eth"),
		strings.HasPrefix(name, "enp"):
		// A /30 on one of these is what the gadget uses. The caller
		// still requires a point-to-point peer, so a normal LAN eth
		// with a /24 does not match.
		return true
	default:
		return false
	}
}

func pointToPointPeer(n *net.IPNet) net.IP {
	ones, bits := n.Mask.Size()
	ip := n.IP.To4()
	if ip == nil || bits != 32 || ones != 30 {
		return nil
	}
	network := ip.Mask(n.Mask)
	for host := byte(1); host <= 2; host++ {
		cand := make(net.IP, 4)
		copy(cand, network)
		cand[3] = network[3] | host
		if !cand.Equal(ip) {
			return cand
		}
	}
	return nil
}

func parseDevice(raw []byte) (*device, bool) {
	var dev device
	if err := json.Unmarshal(raw, &dev); err != nil {
		return nil, false
	}
	if dev.DeviceID == "" {
		var loose map[string]any
		if json.Unmarshal(raw, &loose) != nil {
			return nil, false
		}
		dev.DeviceID = firstString(loose, "device_id", "id", "serial_number", "sn", "serial")
		dev.DeviceName = firstString(loose, "device_name", "name", "hostname")
		dev.SerialNumber = firstString(loose, "serial_number", "sn", "serial")
	}
	if dev.DeviceID == "" {
		return nil, false
	}
	// /api/v1/connect returns the serial as device_id. Publish the serial when available:
	// the app rejects a different selected id.
	if dev.SerialNumber != "" {
		dev.DeviceID = dev.SerialNumber
	}
	if dev.DeviceName == "" {
		dev.DeviceName = dev.DeviceID
	}
	return &dev, true
}

func firstString(m map[string]any, keys ...string) string {
	for _, key := range keys {
		v, ok := m[key]
		if !ok {
			continue
		}
		s, ok := v.(string)
		if ok && s != "" {
			return s
		}
	}
	return ""
}

func serviceMux(s *state, port int) *http.ServeMux {
	return serviceMuxWithTransport(s, newDeviceTransport(s, port))
}

func serviceMuxWithTransport(s *state, transport *deviceTransport) *http.ServeMux {
	port := transport.port
	local := http.NewServeMux()
	register(local, s)
	s.registerWorkspaces(local, port)
	s.registerModelGrants(local, transport)
	mux := http.NewServeMux()
	deviceService := s.registerDeviceServices(mux, transport)
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		if strings.HasSuffix(hostOnly(r.Host), ".localhost") {
			deviceService(w, r)
			return
		}
		if localServiceAccess(w, r) {
			localAPIHeaders(w.Header(), r.URL.Path)
			local.ServeHTTP(w, r)
		}
	})
	return mux
}

func register(mux *http.ServeMux, s *state) {
	mux.HandleFunc("GET /pcsvr/usb-link", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, map[string]any{"links": s.usb.list()})
	})
	mux.HandleFunc("POST /pcsvr/usb-link/setup", func(w http.ResponseWriter, r *http.Request) {
		link, err := s.usb.setupWithAdmin(r.URL.Query().Get("name"))
		if err != nil {
			w.WriteHeader(http.StatusBadRequest)
		}
		writeJSON(w, link)
	})
	mux.HandleFunc("GET /pcsvr/api-names", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, s.apiNames.status())
	})
	mux.HandleFunc("POST /pcsvr/api-names/setup", func(w http.ResponseWriter, r *http.Request) {
		if err := s.apiNames.setupWithAdmin(s.targetIP()); err != nil {
			w.WriteHeader(http.StatusBadRequest)
			writeJSON(w, map[string]any{"state": "failed", "error": err.Error()})
			return
		}
		writeJSON(w, map[string]any{"state": "configured"})
	})
	mux.HandleFunc("GET /pcsvr/version", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, versionBody())
	})
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte("ok"))
	})
	mux.HandleFunc("GET /devices_list/ws", s.devicesWS)
	mux.HandleFunc("GET /pcsvr/status", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, s.statusSnapshot())
	})
	mux.HandleFunc("POST /pcsvr/select_device", s.selectDevice)
	mux.HandleFunc("POST /select_device", s.selectDevice)
	mux.HandleFunc("POST /account/update_auth_key", s.updateAuthKey)
	mux.HandleFunc("POST /pcsvr/account/update_auth_key", s.updateAuthKey)
	registerCompat(mux)
	registerService(mux, s)
	mux.HandleFunc("GET /pcsvr/dns/records", s.listDNS)
}

func (s *state) updateAuthKey(w http.ResponseWriter, r *http.Request) {
	var body struct {
		DeviceID string `json:"device_id"`
		AuthKey  string `json:"auth_key"`
	}
	raw, err := io.ReadAll(io.LimitReader(r.Body, maxBody))
	if err != nil {
		s.noteEvent("update_auth_key_rejected", "read")
		writeJSON(w, map[string]any{"status": "error", "error_code": 40001, "msg": "type mismatch for field \"body\""})
		return
	}
	if len(strings.TrimSpace(string(raw))) == 0 {
		s.noteEvent("update_auth_key_rejected", "empty")
		writeJSON(w, map[string]any{"status": "error", "error_code": 40001, "msg": "Rejected auth key update because request is empty"})
		return
	}
	if err := json.Unmarshal(raw, &body); err != nil {
		s.noteEvent("update_auth_key_rejected", "json")
		writeJSON(w, map[string]any{"status": "error", "error_code": 40001, "msg": "type mismatch for field \"body\""})
		return
	}
	if !validAuthDeviceID(body.DeviceID) || strings.TrimSpace(body.AuthKey) == "" {
		s.noteEvent("update_auth_key_rejected", "missing")
		writeJSON(w, map[string]any{"status": "error", "error_code": 40001, "msg": "Rejected auth key update because device_id or auth_key is missing"})
		return
	}
	// UpdateAuthKey compares the key length with 10 and rejects the
	// shorter keys with error 40001.
	if len(body.AuthKey) < 10 {
		s.noteEvent("update_auth_key_rejected", "short")
		writeJSON(w, map[string]any{"status": "error", "error_code": 40001, "msg": "Rejected auth key update because the auth key is too short"})
		return
	}
	// The predicate at 0x6bec30 returns true when the auth key length is
	// not zero. The false path returns 40002 with the 35-byte sentence
	// and logs the 53-byte expired sentence.
	if !authKeyPresent(body.AuthKey) {
		s.noteEvent("update_auth_key_rejected", "Rejected auth key update because the auth key expired")
		writeJSON(w, map[string]any{"status": "error", "error_code": 40002, "msg": "auth key time out, please try again"})
		return
	}
	s.model.mu.Lock()
	defer s.model.mu.Unlock()
	if err := s.model.retireDevice(body.DeviceID, body.AuthKey); err != nil {
		writeJSON(w, map[string]any{"status": "error", "error_code": 50001, "msg": "Failed to retire previous model grants"})
		return
	}
	expire := time.Now().UTC().Add(24 * time.Hour)
	if err := saveAuthFile(body.DeviceID, body.AuthKey, expire); err != nil {
		if st, statErr := os.Lstat(filepath.Join(authDir(), body.DeviceID+".json")); statErr == nil && st.Mode()&os.ModeSymlink != 0 {
			s.noteEvent("update_auth_key_failed", "Failed to verify persisted auth key")
			writeJSON(w, map[string]any{"status": "error", "error_code": 50001, "msg": "Failed to verify auth key persistence"})
			return
		}
		// The file writer's error is logged. The log call at 0x6bcab4
		// stores level "error", category "auth", the 22-byte event
		// "update_auth_key_failed", and the 26-byte message
		// "Failed to persist auth key". The HTTP body is the separate
		// 45-byte sentence with code 50001.
		s.noteEvent("update_auth_key_failed", "Failed to persist auth key")
		writeJSON(w, map[string]any{"status": "error", "error_code": 50001, "msg": "Failed to save auth key to persistent storage"})
		return
	}
	// After the write, UpdateAuthKey reloads the file. A load error
	// falls through to the writer at 0x6bce18: status "error", code
	// 50001, and the 37-byte message. The log just before it is level
	// "error", category "auth", event "update_auth_key_failed", and the
	// 35-byte message "Failed to verify persisted auth key".
	saved, ok := loadAuthFile(body.DeviceID)
	if !ok {
		s.noteEvent("update_auth_key_failed", "Failed to verify persisted auth key")
		writeJSON(w, map[string]any{"status": "error", "error_code": 50001, "msg": "Failed to verify auth key persistence"})
		return
	}
	// compareAuthInfo at 0x6bd3b0 returns false when the saved record
	// differs. That branch logs level "warn", category "auth", event
	// "storage_inconsistency", and "Detected auth key storage
	// inconsistency", then joins the success path.
	if saved.AuthKey != body.AuthKey || !saved.ExpireTime.Equal(expire) {
		s.noteEvent("storage_inconsistency", "Detected auth key storage inconsistency")
	}
	s.mu.Lock()
	s.authKeys[body.DeviceID] = body.AuthKey
	s.mu.Unlock()
	s.bridge.accountChanged(body.DeviceID, body.AuthKey)
	s.rememberAuth(body.DeviceID, body.AuthKey)
	// The success log at 0x6bd18c stores level "info" (0x73b615, 4
	// bytes), category "auth" (0x73b871, 4), event "auth_key_updated"
	// (0x746bb8, 16), and the 27-byte message "Updated auth key for device".
	s.noteEvent("auth_key_updated", "Updated auth key for device")
	writeJSON(w, map[string]any{"status": "ok", "error_code": 0, "msg": "Updated auth key for device"})
}

// saveAuthFile writes auth_data/<device id>.json. The directory name is
// the 9-byte slice "auth_data" and the file name is "%s.json". A missing
// directory is created. The returned error is the writer's own text; the
// HTTP handler replaces it with the 45-byte sentence.
// authKeyPresent is the four-instruction predicate at 0x6bec30:
// compare the length with zero and return true when it is not zero.
func authKeyPresent(authKey string) bool {
	return len(authKey) != 0
}

// authFileInfo is the svc.AuthInfo record. The two fields recovered
// from the type are AuthKey (json "auth_key") and ExpireTime (json
// "expire_time", a time.Time). The file name also carries the device id.
type authFileInfo struct {
	AuthKey    string    `json:"auth_key"`
	ExpireTime time.Time `json:"expire_time"`
}

func saveAuthFile(deviceID, authKey string, expire time.Time) error {
	if !validAuthDeviceID(deviceID) {
		return errors.New("invalid device identifier")
	}
	body, err := json.Marshal(authFileInfo{AuthKey: authKey, ExpireTime: expire.UTC()})
	if err != nil {
		return err
	}
	return editProfileFile(authDir(), deviceID+".json", true, func(f *os.File, err error) ([]byte, error) {
		if err != nil && !os.IsNotExist(err) {
			return nil, err
		}
		if f != nil {
			info, err := f.Stat()
			if err != nil || !info.Mode().IsRegular() {
				return nil, errors.New("invalid device account file")
			}
		}
		return body, nil
	})
}

func validAuthDeviceID(id string) bool {
	return strings.TrimSpace(id) != "" && id != "." && filepath.IsLocal(id) && filepath.Base(id) == id
}

// removeAuthFile deletes auth_data/<device id>.json. It reports
// whether a file was removed. A missing file is not an error.
func removeAuthFile(deviceID string) bool {
	if !validAuthDeviceID(deviceID) {
		return false
	}
	path := filepath.Join(authDir(), fmt.Sprintf("%s.json", deviceID))
	err := os.Remove(path)
	return err == nil
}

func authDir() string {
	dir := os.Getenv("PCSVR_AUTH_DIR")
	if dir == "" {
		return "auth_data"
	}
	return dir
}

// loadAuthFile reads auth_data/<device id>.json. The loader at 0x6b2a80
// returns an error for a missing file ("auth file not found for device")
// and for JSON that does not unmarshal ("failed to unmarshal auth info").
// A missing or unreadable file is the path that continues to the
// missing-key HTTP response.
func loadAuthFile(deviceID string) (authFileInfo, bool) {
	if !validAuthDeviceID(deviceID) {
		return authFileInfo{}, false
	}
	f, err := os.OpenFile(filepath.Join(authDir(), deviceID+".json"), syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
	if err != nil {
		return authFileInfo{}, false
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil || !st.Mode().IsRegular() || st.Size() > maxBody {
		return authFileInfo{}, false
	}
	raw, err := io.ReadAll(io.LimitReader(f, maxBody+1))
	if len(raw) > maxBody {
		return authFileInfo{}, false
	}
	if err != nil {
		return authFileInfo{}, false
	}
	var info authFileInfo
	if err := json.Unmarshal(raw, &info); err != nil {
		return authFileInfo{}, false
	}
	if info.AuthKey == "" {
		return authFileInfo{}, false
	}
	return info, true
}

// The default selection can name an advertised LAN address even when the
// only discovered transport (and therefore the effective route) is USB.
func selectionView(dev *device, local bool) published {
	selected := publishPath(dev, &local)
	if !local && !selected.Reachable {
		selected = publish(dev)
		selected.Local = false
		selected.USB = false
	}
	return selected
}

func (s *state) selectDevice(w http.ResponseWriter, r *http.Request) {
	var body struct {
		DeviceID string `json:"device_id"`
		Local    bool   `json:"local"`
	}
	if err := json.NewDecoder(io.LimitReader(r.Body, maxBody)).Decode(&body); err != nil && !errors.Is(err, io.EOF) {
		s.noteEvent("select_failed", "json")
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusBadRequest)
		writeJSON(w, map[string]any{"status": "error", "error_code": 40001, "msg": "type mismatch for field \"body\""})
		return
	}
	body.DeviceID = strings.TrimSpace(body.DeviceID)
	reply := map[string]any{"status": "ok", "error_code": 0, "local": false, "auto_selected": false, "msg": ""}
	s.mu.Lock()
	if body.DeviceID == "" {
		s.selected = ""
		s.selectedLocal = nil
		reply["msg"] = "cleared selected device"
	} else {
		var selected published
		if dev := s.found[body.DeviceID]; dev != nil && time.Since(dev.seen) <= s.cfg.DeviceTTL {
			selected = selectionView(dev, body.Local)
		}
		if peer := s.tailnet[body.DeviceID]; !selected.Reachable && peer != nil && !body.Local {
			selected = peer.publish()
		}
		if !selected.Reachable {
			s.mu.Unlock()
			msg := "device not found for device_id: " + body.DeviceID
			if body.Local {
				msg = "local " + msg
			}
			s.noteEvent("select_failed", body.DeviceID)
			reply["status"], reply["error_code"], reply["msg"] = "error", 40440, msg
			writeJSON(w, reply)
			return
		}
		s.selected, s.selectedLocal = body.DeviceID, &body.Local
		reply["selected_device_id"], reply["device_ip"], reply["local"] = selected.DeviceID, selected.DeviceIP, body.Local
		if selected.DeviceName != "" {
			reply["device_name"] = selected.DeviceName
		}
	}
	s.autoSelect = false
	s.publishLocked(s.currentLocked())
	s.mu.Unlock()
	writeJSON(w, reply)
}

func (s *state) devicesWS(w http.ResponseWriter, r *http.Request) {
	key := r.Header.Get("Sec-WebSocket-Key")
	decoded, err := base64.StdEncoding.DecodeString(key)
	connectionUpgrade := slices.ContainsFunc(strings.Split(strings.Join(r.Header.Values("Connection"), ","), ","), func(token string) bool {
		return strings.EqualFold(strings.TrimSpace(token), "upgrade")
	})
	if !connectionUpgrade || !strings.EqualFold(r.Header.Get("Upgrade"), "websocket") ||
		r.Header.Get("Sec-WebSocket-Version") != "13" || err != nil || len(decoded) != 16 {
		http.Error(w, "invalid WebSocket upgrade", http.StatusBadRequest)
		return
	}
	hj, ok := w.(http.Hijacker)
	if !ok {
		http.Error(w, "hijack unsupported", http.StatusInternalServerError)
		return
	}
	conn, rw, err := hj.Hijack()
	if err != nil {
		return
	}
	defer conn.Close()

	_, _ = rw.WriteString("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: " + websocketAccept(key) + "\r\n\r\n")
	if err := rw.Flush(); err != nil {
		return
	}

	first, ch, cancel := s.subscribe()
	defer cancel()
	first.Data = first.Data.withHostInterfaces()
	write := func(op byte, data []byte) error {
		if err := conn.SetWriteDeadline(time.Now().Add(5 * time.Second)); err != nil {
			return err
		}
		return writeWS(conn, op, data)
	}
	if write(1, mustJSON(first)) != nil {
		return
	}

	type reply struct {
		op   byte
		body []byte
	}
	replies := make(chan reply)
	done := make(chan struct{})
	defer close(done)
	go func() {
		defer close(replies)
		var message []byte
		var fragmented byte
		for {
			_ = conn.SetReadDeadline(time.Now().Add(2 * time.Minute))
			op, final, payload, err := readDeviceFrame(rw.Reader)
			if err != nil {
				return
			}
			if op < 8 {
				if (op == 0) != (fragmented != 0) || len(message)+len(payload) > maxDiscoveryMessage {
					return
				}
				if op != 0 {
					fragmented = op
				}
				message = append(message, payload...)
				if !final {
					continue
				}
				op, payload = fragmented, message
				fragmented, message = 0, nil
			}
			var response reply
			switch op {
			case 1:
				event := "heartbeat"
				if string(payload) != event {
					var req struct {
						Event string `json:"event"`
					}
					if json.Unmarshal(payload, &req) != nil {
						continue
					}
					switch req.Event {
					case "ping":
						event = "pong"
					case "heartbeat":
					default:
						continue
					}
				}
				response = reply{1, discoveryHeartbeat(event)}
			case 9:
				response = reply{10, payload}
			case wsOpClose:
				response = reply{wsOpClose, wsCloseNormal}
			default:
				continue
			}
			select {
			case replies <- response:
			case <-done:
				return
			}
			if op == wsOpClose {
				return
			}
		}
	}()
	ticker := time.NewTicker(25 * time.Second)
	defer ticker.Stop()
	for {
		select {
		case response, ok := <-replies:
			if !ok || write(response.op, response.body) != nil || response.op == wsOpClose {
				return
			}
		case events, ok := <-ch:
			if !ok {
				return
			}
			for _, event := range events {
				if write(1, mustJSON(event)) != nil {
					return
				}
			}
		case <-ticker.C:
			if write(1, discoveryHeartbeat("heartbeat")) != nil {
				return
			}
		}
	}
}

func discoveryHeartbeat(event string) []byte {
	stamp := time.Now().UTC().Format(time.RFC3339)
	return mustJSON(map[string]any{
		"event": event, "timestamp": stamp,
		"data": map[string]string{"status": "ok", "timestamp": stamp},
	})
}

func (s *state) dnsRecords() []map[string]any {
	ip := s.targetIP()
	if ip == "" {
		ip = "127.0.0.1"
	}
	names := []string{
		s.cfg.Domain,
		"api." + s.cfg.Domain,
		"wifi.api." + s.cfg.Domain,
		"kb.api." + s.cfg.Domain,
		"chat-history.api." + s.cfg.Domain,
		"auth.api." + s.cfg.Domain,
		"p8800.api." + s.cfg.Domain,
		"tts.api." + s.cfg.Domain,
		"connector.api." + s.cfg.Domain,
		"agent-services.api." + s.cfg.Domain,
		"backup.managed." + s.cfg.Domain,
	}
	svc := s.service()
	svc.mu.Lock()
	out := make([]map[string]any, 0, len(names)+len(svc.records))
	for _, name := range names {
		name = strings.ToLower(name)
		if svc.recordIndex(name) < 0 {
			out = append(out, map[string]any{"fqdn": name, "ipv4": ip, "ttl": s.cfg.DNSRecordTTL})
		}
	}
	out = append(out, svc.records...)
	svc.mu.Unlock()
	return out
}

func writeJSON(w http.ResponseWriter, v any) {
	w.Header().Set("Content-Type", "application/json")
	enc := json.NewEncoder(w)
	enc.SetEscapeHTML(false)
	_ = enc.Encode(v)
}

func mustJSON(v any) []byte {
	b, err := json.Marshal(v)
	if err != nil {
		return []byte(`{"event":"connection","data":{}}`)
	}
	return b
}

// listenRetry retries EADDRINUSE for up to bindRetryFor. The app fixes 60000, 60022 and
// 60053 inside Linux's default ephemeral range (32768-60999), so outgoing loopback
// connections may hold them. Reserve them with net.ipv4.ip_local_reserved_ports to avoid
// waiting.
func listenRetry[T any](listen func() (T, error)) (T, error) {
	deadline := time.Now().Add(bindRetryFor)
	logged := false
	for {
		v, err := listen()
		if err == nil || !errors.Is(err, syscall.EADDRINUSE) || time.Now().After(deadline) {
			return v, err
		}
		if !logged {
			log.Printf("%v; retrying for %s", err, bindRetryFor)
			logged = true
		}
		time.Sleep(bindRetryEvery)
	}
}
