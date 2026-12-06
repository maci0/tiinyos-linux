package main

import (
	"context"
	"io"
	"log"
	"net"
	"strconv"
	"time"
)

// serveSSH accepts local connections on 127.0.0.1:60022 and copies
// them to port 22 on the selected device. The official service does
// the same so host tools can reach the box without knowing which
// address discovery just found.
func serveSSH(ctx context.Context, cfg config, s *state) {
	ln, err := listenRetry(func() (net.Listener, error) {
		return net.Listen("tcp", cfg.sshAddress())
	})
	if err != nil {
		log.Printf("ssh proxy: %v", err)
		return
	}
	s.mu.Lock()
	s.sshListenAddr = ln.Addr().String()
	s.mu.Unlock()
	stop := context.AfterFunc(ctx, func() { ln.Close() })
	defer func() {
		stop()
		ln.Close()
		s.mu.Lock()
		s.sshListenAddr = ""
		s.mu.Unlock()
	}()
	log.Printf("ssh proxy on %s", ln.Addr())
	for {
		conn, err := ln.Accept()
		if err != nil {
			if ctx.Err() != nil {
				return
			}
			continue
		}
		go proxySSH(ctx, conn.(*net.TCPConn), s)
	}
}

func proxySSH(ctx context.Context, client *net.TCPConn, s *state) {
	defer client.Close()
	ip := s.targetIP()
	if ip == "" {
		return
	}
	dialer := net.Dialer{Timeout: 5 * time.Second}
	remote, err := dialer.DialContext(ctx, "tcp", net.JoinHostPort(ip, strconv.Itoa(s.cfg.SSHTargetPort)))
	if err != nil {
		return
	}
	defer remote.Close()
	device := remote.(*net.TCPConn)
	closeBoth := func() {
		client.Close()
		device.Close()
	}
	stop := context.AfterFunc(ctx, closeBoth)
	defer stop()
	relay := func(dst, src *net.TCPConn) {
		if _, err := io.Copy(dst, src); err != nil {
			closeBoth()
			return
		}
		// An EOF in one direction still permits the peer to send its last reply.
		dst.CloseWrite()
	}
	done := make(chan struct{})
	go func() {
		defer close(done)
		relay(device, client)
	}()
	relay(client, device)
	<-done
}
