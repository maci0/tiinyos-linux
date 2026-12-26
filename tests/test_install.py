import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = b"#!/bin/sh\necho launcher\n"


class Install(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.bin = self.home / ".local/bin"
        self.stubs = self.home / "stubs"
        self.stubs.mkdir()
        (self.home / "tiinyos").write_bytes(LAUNCHER)
        self.sums(hashlib.sha256(LAUNCHER).hexdigest() + "  tiinyos\n")
        self.stub("uname", '[ "$1" = -m ] && echo x86_64 || echo Linux')
        # Serves $HOME/NAME for a release file and the tag address for the release page.
        self.stub("curl", """out= url=
while [ $# -gt 0 ]; do
  case $1 in -o) out=$2; shift ;; https://*) url=$1 ;; esac
  shift
done
case $url in
  */releases/latest) printf https://github.com/maci0/tiinyos-linux/releases/tag/v9.8.7 ;;
  */releases/download/v9.8.7/*) cp "$HOME/${url##*/}" "$out" ;;
  *) exit 22 ;;
esac""")

    def stub(self, name, body):
        path = self.stubs / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def sums(self, text):
        (self.home / "SHA256SUMS").write_text(text)

    def install(self, path=""):
        env = dict(os.environ, HOME=str(self.home), PATH=f"{self.stubs}:{path}{os.environ['PATH']}")
        # From stdin, as in curl | sh.
        return subprocess.run(["sh"], input=(ROOT / "install.sh").read_text(), env=env, capture_output=True, text=True, timeout=30)

    def fails(self, message):
        result = self.install()
        self.assertEqual(result.returncode, 1)
        self.assertIn(message, result.stderr)
        if self.bin.exists():
            self.assertEqual([p.name for p in self.bin.iterdir()], [])

    def test_installs_and_replaces(self):
        self.bin.mkdir(parents=True)
        (self.bin / "tiinyos").write_text("old")
        result = self.install(f"{self.bin}:")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Run tiinyos", result.stdout)
        self.assertEqual((self.bin / "tiinyos").read_bytes(), LAUNCHER)
        self.assertEqual((self.bin / "tiinyos").stat().st_mode & 0o777, 0o755)
        self.assertEqual([p.name for p in self.bin.iterdir()], ["tiinyos"])

    def test_names_a_missing_path_entry(self):
        self.assertIn("not in your PATH", self.install().stdout)

    def test_rejects_a_wrong_checksum(self):
        self.sums("0" * 64 + "  tiinyos\n")
        self.fails("does not match its checksum")

    def test_rejects_an_unlisted_file(self):
        self.sums("0" * 64 + "  other\n")
        self.fails("does not list tiinyos")

    def test_rejects_other_machines(self):
        self.stub("uname", '[ "$1" = -m ] && echo aarch64 || echo Linux')
        self.fails("needs x86-64 Linux")


if __name__ == "__main__":
    unittest.main()
