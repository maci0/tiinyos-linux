package main

import (
	"encoding/binary"
	"net"
	"syscall"
)

// Interface.Addrs reads the entire address table on Linux. Read it once per probe.
func ipv4ByIndex() (map[int][]*net.IPNet, error) {
	raw, err := syscall.NetlinkRIB(syscall.RTM_GETADDR, syscall.AF_INET)
	if err != nil {
		return nil, err
	}
	messages, err := syscall.ParseNetlinkMessage(raw)
	if err != nil {
		return nil, err
	}
	out := make(map[int][]*net.IPNet)
	for _, msg := range messages {
		if msg.Header.Type != syscall.RTM_NEWADDR || len(msg.Data) < syscall.SizeofIfAddrmsg || msg.Data[0] != syscall.AF_INET || msg.Data[1] > 32 {
			continue
		}
		attrs, err := syscall.ParseNetlinkRouteAttr(&msg)
		if err != nil {
			return nil, err
		}
		index := int(binary.NativeEndian.Uint32(msg.Data[4:8]))
		for _, a := range attrs {
			if a.Attr.Type == syscall.IFA_LOCAL && len(a.Value) == 4 {
				out[index] = append(out[index], &net.IPNet{IP: net.IP(a.Value), Mask: net.CIDRMask(int(msg.Data[1]), 32)})
			}
		}
	}
	return out, nil
}

type discoveryLink struct {
	net.Interface
	v4 []*net.IPNet
}

func discoveryLinks() []discoveryLink {
	ifaces, _ := net.Interfaces()
	addresses, err := ipv4ByIndex()
	var links []discoveryLink
	for _, iface := range ifaces {
		if iface.Flags&net.FlagUp == 0 {
			continue
		}
		v4 := addresses[iface.Index]
		if err != nil {
			addrs, _ := iface.Addrs()
			for _, a := range addrs {
				if n, ok := a.(*net.IPNet); ok && n.IP.To4() != nil {
					v4 = append(v4, n)
				}
			}
		}
		links = append(links, discoveryLink{iface, v4})
	}
	return links
}
