// Package runtimecheck describes the runtime shipped with the desktop.
package runtimecheck

import (
	"fmt"
	"os"
	"path/filepath"
	"syscall"
)

const Version = "45.2.2"

func Check(dir string) error {
	for _, name := range []string{"electron", "chrome_crashpad_handler", "libffmpeg.so", "icudtl.dat", "resources.pak", "v8_context_snapshot.bin", "snapshot_blob.bin"} {
		path := filepath.Join(dir, name)
		info, err := os.Stat(path)
		if err != nil {
			return err
		}
		if !info.Mode().IsRegular() || info.Size() == 0 {
			return fmt.Errorf("invalid Electron runtime file %s", path)
		}
		access := uint32(4) // R_OK
		if name == "electron" || name == "chrome_crashpad_handler" {
			access |= 1 // X_OK
		}
		if err := syscall.Access(path, access); err != nil {
			return &os.PathError{Op: "access", Path: path, Err: err}
		}
	}
	return nil
}
