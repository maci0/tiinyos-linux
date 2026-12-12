import json
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pack.paths import paths_in, read_asar


class ArchiveTest(unittest.TestCase):
    def test_incomplete_parameter(self):
        self.assertEqual(paths_in(b"/api/{encoded name} /api/{id}"), {"/api/{id}"})

    def test_entry_boundaries(self):
        header = json.dumps({"files": {"a.js": {"offset": "1", "size": 5}}}).encode()
        padded = header.ljust((len(header) + 3) & ~3, b"\0")
        prefix = struct.pack("<4I", 4, len(padded) + 8, len(padded) + 4, len(header))
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "app.asar"
            archive.write_bytes(prefix + padded + b"!/api/next")
            self.assertEqual(read_asar(archive), [("a.js", b"/api/")])
            archive.write_bytes(prefix + padded + b"!/api")
            with self.assertRaises(ValueError):
                read_asar(archive)

    def test_tracker_keeps_methods_and_restores_reappearing_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tracker = root / "tracker.json"
            paths = root / "paths.txt"
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({"package": "test", "package_sha256": "abc"}))
            route = {"status": "implemented", "source": "linux"}
            tracker.write_text(json.dumps({"paths": {"GET /status": route}}))
            command = [sys.executable, "pack/tracker.py", tracker, paths, manifest]
            for text in ["/status\n/api/new", "/status", "/status\n/api/new"]:
                paths.write_text(text)
                subprocess.run(command, check=True, capture_output=True)
                rows = json.loads(tracker.read_text())["paths"]
                self.assertEqual(rows["GET /status"], route)
                self.assertEqual(rows["/status"]["status"], "local-path")
                self.assertEqual(rows["/api/new"]["status"], "referenced")
                self.assertEqual(rows["/api/new"]["removed"], "/api/new" not in text)
                self.assertEqual("removed_by" in rows["/api/new"], "/api/new" not in text)
