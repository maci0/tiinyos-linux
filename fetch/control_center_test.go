package main

import (
	"bytes"
	"encoding/binary"
	"testing"
)

func TestEmbeddedFileUsesRecordBounds(t *testing.T) {
	const base = 0x140001000
	const name = "static/favicon.png"
	section := make([]byte, 192)
	copy(section[8:], name)
	data := []byte{137, 80, 78, 71, 0, 255}
	copy(section[140:], data)
	record := section[48:80]
	for i, value := range []uint64{base + 8, uint64(len(name)), base + 140, uint64(len(data))} {
		binary.LittleEndian.PutUint64(record[i*8:], value)
	}
	got, err := embeddedFile(section, base, name)
	if err != nil || !bytes.Equal(got, data) {
		t.Fatal("asset changed", err)
	}
	for _, bad := range []uint64{0, base + 190, ^uint64(0)} {
		binary.LittleEndian.PutUint64(record[16:], bad)
		if _, err := embeddedFile(section, base, name); err == nil {
			t.Fatal("invalid asset reference")
		}
	}
}
