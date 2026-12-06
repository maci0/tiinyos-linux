package main

import (
	"crypto/sha1"
	"encoding/base64"
	"encoding/binary"
	"errors"
	"io"
)

// RFC 6455 magic. The Electron client speaks a normal WebSocket; the
// handshake is small enough to do by hand and keeps the binary free of
// a websocket dependency.
const wsGUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

// wsOpClose is the close frame opcode; wsCloseNormal is its payload for
// status 1000 (normal closure).
const wsOpClose = 0x8

var wsCloseNormal = []byte{0x03, 0xe8}

func websocketAccept(key string) string {
	key = trim(key)
	if key == "" {
		return ""
	}
	sum := sha1.Sum([]byte(key + wsGUID))
	return base64.StdEncoding.EncodeToString(sum[:])
}

func trim(s string) string {
	for len(s) > 0 && (s[0] == ' ' || s[0] == '\t') {
		s = s[1:]
	}
	for len(s) > 0 && (s[len(s)-1] == ' ' || s[len(s)-1] == '\t' || s[len(s)-1] == '\r') {
		s = s[:len(s)-1]
	}
	return s
}

func writeWSText(w io.Writer, payload []byte) error {
	return writeWS(w, 0x1, payload)
}

const maxDiscoveryMessage = 1024

func readDeviceFrame(r io.Reader) (byte, bool, []byte, error) {
	var header [2]byte
	if _, err := io.ReadFull(r, header[:]); err != nil {
		return 0, false, nil, err
	}
	op, final := header[0]&15, header[0]&128 != 0
	size := uint64(header[1] & 127)
	if header[0]&0x70 != 0 || header[1]&128 == 0 || (op > 2 && op < 8) || op > 10 ||
		(op >= 8 && (!final || size > 125)) {
		return 0, false, nil, errors.New("invalid discovery frame")
	}
	if size == 126 {
		var extended [2]byte
		if _, err := io.ReadFull(r, extended[:]); err != nil {
			return 0, false, nil, err
		}
		size = uint64(binary.BigEndian.Uint16(extended[:]))
	} else if size == 127 {
		// Even the smallest canonical 64-bit length exceeds the discovery message limit.
		return 0, false, nil, errors.New("discovery frame too large")
	}
	if size > maxDiscoveryMessage {
		return 0, false, nil, errors.New("discovery frame too large")
	}
	var mask [4]byte
	if _, err := io.ReadFull(r, mask[:]); err != nil {
		return 0, false, nil, err
	}
	payload := make([]byte, size)
	if _, err := io.ReadFull(r, payload); err != nil {
		return 0, false, nil, err
	}
	for i := range payload {
		payload[i] ^= mask[i%4]
	}
	return op, final, payload, nil
}

func writeWS(w io.Writer, opcode byte, payload []byte) error {
	header := []byte{0x80 | opcode}
	n := len(payload)
	switch {
	case n < 126:
		header = append(header, byte(n))
	case n <= 65535:
		header = append(header, 126, byte(n>>8), byte(n))
	default:
		ext := make([]byte, 8)
		binary.BigEndian.PutUint64(ext, uint64(n))
		header = append(header, 127)
		header = append(header, ext...)
	}
	if _, err := w.Write(header); err != nil {
		return err
	}
	_, err := w.Write(payload)
	return err
}
