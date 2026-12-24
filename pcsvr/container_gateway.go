package main

import (
	"context"
	"log"
	"net"
	"net/http"
	"net/netip"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"time"
)

// Decepticon calls its model from a container, which cannot reach this service on
// loopback. While Decepticon holds a model grant, the gateway listens on Docker's
// default bridge, the address containers know as host.docker.internal.
const containerAgent = "decepticon"

var dockerBridge = regexp.MustCompile(`^(docker0|br-[0-9a-f]{12})$`)

type containerNetwork struct {
	name   string
	prefix netip.Prefix
}

func containerNetworks() []containerNetwork {
	ifaces, err := net.Interfaces()
	if err != nil {
		return nil
	}
	var out []containerNetwork
	for _, iface := range ifaces {
		if !dockerBridge.MatchString(iface.Name) || iface.Flags&net.FlagUp == 0 {
			continue
		}
		if _, err := os.Stat("/sys/class/net/" + iface.Name + "/bridge"); err != nil {
			continue
		}
		addrs, _ := iface.Addrs()
		for _, addr := range addrs {
			if prefix, err := netip.ParsePrefix(addr.String()); err == nil && prefix.Addr().Is4() {
				out = append(out, containerNetwork{iface.Name, prefix})
			}
		}
	}
	return out
}

type containerGateway struct {
	state    *state
	service  http.Handler
	networks func() []containerNetwork
}

func (g *containerGateway) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	peer, err := netip.ParseAddrPort(r.RemoteAddr)
	allowed := false
	if err == nil {
		for _, network := range g.networks() {
			allowed = allowed || network.prefix.Contains(peer.Addr().Unmap())
		}
	}
	if !allowed {
		http.Error(w, "Container access required", http.StatusForbidden)
		return
	}
	// Reject other paths by their raw form, before any routing normalizes them.
	if !strings.HasPrefix(r.URL.EscapedPath(), "/agent-model/v1/") {
		http.NotFound(w, r)
		return
	}
	grant, _, err := resolveModelGrant(g.state.current().Data.EffectiveDevice, modelBearer(r))
	if err != nil || grant.Agent != containerAgent {
		http.Error(w, "Model authorization required", http.StatusUnauthorized)
		return
	}
	g.service.ServeHTTP(w, r)
}

func hasContainerGrant(now time.Time) bool {
	if _, err := os.Lstat(filepath.Join(authDir(), "agent_model", grantFile)); err != nil {
		return false
	}
	found := false
	err := grantTransaction(false, func(rows *[]modelGrant) (bool, error) {
		for _, grant := range *rows {
			found = found || grant.Agent == containerAgent && grant.Expires.After(now)
		}
		return false, nil
	})
	return err == nil && found
}

// address is empty unless a container can hold a valid grant.
func (g *containerGateway) address(port int) string {
	if !hasContainerGrant(time.Now()) {
		return ""
	}
	for _, network := range g.networks() {
		if network.name == "docker0" {
			return net.JoinHostPort(network.prefix.Addr().String(), strconv.Itoa(port))
		}
	}
	return ""
}

func (g *containerGateway) run(ctx context.Context, port int) {
	tick := time.NewTicker(2 * time.Second)
	defer tick.Stop()
	var server *http.Server
	var bound, problem string
	stop := func() {
		if server != nil {
			server.Close()
			log.Printf("container model gateway closed on %s", bound)
			server, bound = nil, ""
		}
	}
	defer stop()
	for {
		if want := g.address(port); want != bound {
			stop()
			if want != "" {
				listener, err := net.Listen("tcp4", want)
				if err != nil {
					if problem != err.Error() {
						problem = err.Error()
						log.Printf("container model gateway: %v", err)
					}
				} else {
					server, bound, problem = &http.Server{Handler: g, ReadHeaderTimeout: 5 * time.Second}, want, ""
					go server.Serve(listener)
					log.Printf("container model gateway on %s", bound)
				}
			}
		}
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
		}
	}
}
