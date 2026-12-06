package main

import (
	"bytes"
	"debug/pe"
	"encoding/binary"
	"errors"
	"fmt"
)

// The Windows Go build stores its embed.FS names, file records and data
// in .rdata. Each record starts with two 64-bit Go strings (name, data).
func controlCenterFiles(image []byte) (map[string][]byte, error) {
	exe, err := pe.NewFile(bytes.NewReader(image))
	if err != nil {
		return nil, err
	}
	defer exe.Close()
	header, ok := exe.OptionalHeader.(*pe.OptionalHeader64)
	section := exe.Section(".rdata")
	if !ok || section == nil {
		return nil, errors.New("missing service read-only data section")
	}
	data, err := section.Data()
	if err != nil {
		return nil, err
	}
	base := header.ImageBase + uint64(section.VirtualAddress)
	files := make(map[string][]byte)
	for _, name := range []string{"index.html", "app.js", "styles.css", "favicon.svg", "favicon.png"} {
		raw, err := embeddedFile(data, base, "static/"+name)
		if err != nil {
			return nil, err
		}
		files[name] = raw
	}
	if bytes.Count(files["index.html"], []byte("{{.RuntimeConfig}}")) != 1 {
		return nil, errors.New("unsupported control center template")
	}
	return files, nil
}

func embeddedFile(section []byte, base uint64, name string) ([]byte, error) {
	var file []byte
	var key [16]byte
	binary.LittleEndian.PutUint64(key[8:], uint64(len(name)))
	for pos := 0; pos < len(section); {
		at := bytes.Index(section[pos:], []byte(name))
		if at < 0 {
			break
		}
		at += pos
		pos = at + len(name)
		binary.LittleEndian.PutUint64(key[:8], base+uint64(at))
		for i := 0; i < len(section); {
			ref := bytes.Index(section[i:], key[:])
			if ref < 0 {
				break
			}
			i += ref + len(key)
			if len(section)-i < 32 {
				continue
			}
			offset := binary.LittleEndian.Uint64(section[i:]) - base
			size := binary.LittleEndian.Uint64(section[i+8:])
			if offset >= uint64(len(section)) || size == 0 || size > uint64(len(section))-offset {
				continue
			}
			raw := section[offset : offset+size]
			if file != nil && !bytes.Equal(file, raw) {
				return nil, fmt.Errorf("ambiguous embedded file %s", name)
			}
			file = raw
		}
	}
	if file == nil {
		return nil, fmt.Errorf("missing embedded file %s", name)
	}
	return file, nil
}
