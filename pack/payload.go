// Build a reproducible launcher payload with the same toolchain as its reader.
package main

import (
	"archive/zip"
	"io"
	"io/fs"
	"log"
	"os"
	"path/filepath"
)

func main() {
	if len(os.Args) != 3 {
		log.Fatal("usage: payload STAGE OUTPUT.zip")
	}
	dst, err := os.Create(os.Args[2])
	if err != nil {
		log.Fatal(err)
	}
	archive := zip.NewWriter(dst)
	err = filepath.WalkDir(os.Args[1], func(path string, entry fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if entry.IsDir() {
			if entry.Name() == "__pycache__" {
				return filepath.SkipDir
			}
			return nil
		}
		name, err := filepath.Rel(os.Args[1], path)
		if err != nil {
			return err
		}
		info, err := entry.Info()
		if err != nil {
			return err
		}
		if !info.Mode().IsRegular() {
			return &os.PathError{Op: "package", Path: path, Err: fs.ErrInvalid}
		}
		header := &zip.FileHeader{Name: name, Method: zip.Deflate, ModifiedDate: 33} // 1980-01-01
		header.SetMode(0644)
		if info.Mode().Perm()&0111 != 0 {
			header.SetMode(0755)
		}
		out, err := archive.CreateHeader(header)
		if err != nil {
			return err
		}
		in, err := os.Open(path)
		if err != nil {
			return err
		}
		defer in.Close()
		_, err = io.Copy(out, in)
		return err
	})
	if err != nil {
		log.Fatal(err)
	}
	if err := archive.Close(); err != nil {
		log.Fatal(err)
	}
	if err := dst.Close(); err != nil {
		log.Fatal(err)
	}
}
