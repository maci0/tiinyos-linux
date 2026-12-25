import hashlib
import os
from pathlib import Path
import pty
import re
import select
import shutil
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 30


def on_terminal(argv, env):
    """Run argv with both output streams on a terminal."""
    control, screen = pty.openpty()
    with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=screen, stderr=screen, env=env) as child:
        os.close(screen)
        out, end = b"", time.monotonic() + LIMIT
        try:
            while select.select([control], [], [], max(end - time.monotonic(), 0))[0]:
                try:
                    data = os.read(control, 65536)
                except OSError:  # Linux reports EIO once the last writer closes.
                    break
                out += data
            child.wait(timeout=max(end - time.monotonic(), 1))
        finally:
            os.close(control)
            child.kill()
    return out.decode().replace("\r\n", "\n"), child.returncode


class AgentScript(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = home = Path(tmp.name)
        self.payload = b"#!/bin/sh\necho agent\n"
        digest = hashlib.sha256(self.payload).hexdigest()
        source = (ROOT / "linux/agents.sh").read_text()
        source, count = re.subn(r"(?m)^(gauntlet\|[^|]+\|binary\|[^|]+\|)[a-f0-9]{64}$", r"\g<1>" + digest, source, count=1)
        self.assertEqual(count, 1)
        self.version, self.url = re.search(r"(?m)^gauntlet\|([^|]+)\|binary\|([^|]+)\|", source).groups()
        self.script = home / "agents.sh"
        self.script.write_text(source)
        (home / "release").write_bytes(self.payload)
        self.stub("uname", "echo x86_64")
        self.stub("curl", 'echo "curl $*" >> "$LOG"\nwhile [ "$1" != --output ]; do shift; done\ncat "$HOME/release" > "$2"\nprintf 200')
        self.env = dict(os.environ, HOME=str(home), XDG_DATA_HOME=str(home), PATH=f"{home}:{os.environ['PATH']}",
                        LOG=str(home / "log"), TERM="xterm")
        for name in ("TIINY_STORE_PROGRESS", "TIINY_STORE_CONTROL", "TIINY_RESUME_ID"):
            self.env.pop(name, None)

    def stub(self, name, body):
        path = self.home / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def piped(self, *args, **env):
        p = subprocess.run(["sh", self.script, *args], env=self.env | env, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=LIMIT, check=True)
        return p.stdout, p.stderr

    def terminal(self, *args, **env):
        text, code = on_terminal(["sh", str(self.script), *args], self.env | env)
        self.assertEqual(code, 0, text)
        return text

    def log(self):
        path = self.home / "log"
        text = path.read_text() if path.exists() else ""
        path.unlink(missing_ok=True)
        return text

    def test_pipes_keep_stdout_and_get_plain_transfer_lines(self):
        out, err = self.piped("install", "gauntlet")
        self.assertEqual(out, f"Installed gauntlet {self.version}. Run: tiinyos agents run gauntlet\n")
        self.assertEqual(err, f"Downloading gauntlet {self.version} from {self.url}\n")
        self.assertIn("curl --silent --show-error ", self.log())
        self.assertEqual(self.piped("update", "gauntlet"), (f"gauntlet {self.version} is already installed.\n", ""))
        self.assertEqual(self.piped("uninstall", "gauntlet"), ("", ""))
        self.assertEqual(self.piped("uninstall", "gauntlet"), ("", ""))

    def test_terminal_reports_each_change_and_the_next_command(self):
        self.stub("fetch", 'echo "fetch $*" >> "$LOG"\nshift 3\nexec curl "$@"')
        installed = f"Installed gauntlet {self.version}. Run: tiinyos agents run gauntlet\n"
        self.assertEqual(self.terminal("install", "gauntlet"), installed)
        part = self.home / f"tiinyos/linux-agents/gauntlet/{self.version}/.resume-{hashlib.sha256(self.payload).hexdigest()}"
        self.assertTrue(self.log().startswith(f"fetch curl gauntlet {self.version} {part} --fail --location "))
        self.assertEqual(self.terminal("install", "gauntlet"),
                         f"gauntlet {self.version} is already installed. Run: tiinyos agents run gauntlet\n")
        self.assertEqual(self.terminal("uninstall", "gauntlet"),
                         "Removed gauntlet. To bring it back, run: tiinyos agents install gauntlet\n")
        for name in ("gauntlet", "goose"):
            self.assertEqual(self.terminal("uninstall", name), f"{name} is not installed.\n")
        self.assertEqual(self.terminal("update", "gauntlet"), installed.replace("Installed", "Updated"))

    def test_terminal_without_redraw_gets_plain_transfer_lines(self):
        self.stub("fetch", "exit 1")
        self.assertIn(f"Downloading gauntlet {self.version} from {self.url}\n", self.terminal("install", "gauntlet", TERM="dumb"))

    def test_store_protocol_is_unchanged(self):
        self.stub("fetch", "exit 1")
        _, err = self.piped("install", "gauntlet", TIINY_STORE_PROGRESS="1")
        self.assertEqual(err, "tiiny-download-start\n\ntiiny-download-verify\ntiiny-download-install\n")
        self.assertIn("curl --progress-bar --fail ", self.log())
        self.piped("uninstall", "gauntlet")
        self.assertIn("tiiny-download-start\n", self.terminal("install", "gauntlet", TIINY_STORE_PROGRESS="1"))
        self.assertIn("curl --progress-bar --fail ", self.log())

    def test_device_removal_is_confirmed_only_on_a_terminal(self):
        self.stub("ssh", 'echo "$*" >> "$LOG"')
        self.assertEqual(self.piped("device", "uninstall", "gauntlet"), ("", ""))
        self.assertEqual(self.terminal("device", "uninstall", "gauntlet"),
                         "Removed gauntlet from the box. To bring it back, run: tiinyos agents device install gauntlet\n")
        calls = self.log().splitlines()
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])
        self.stub("ssh", "exit 255")
        text, code = on_terminal(["sh", str(self.script), "device", "uninstall", "gauntlet"], self.env)
        self.assertEqual((text, code), ("", 255))


def desktop_entry(text):
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


class DesktopEntry(unittest.TestCase):
    def test_launcher_and_packages_describe_the_same_app(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            shutil.copy(ROOT / "linux/tiinyos.sh", home / "tiinyos.sh")
            stubs = {
                # Announce a port, then stay alive until the directory is gone.
                "pcsvr": 'echo 60000 > "$4"; while [ -e "$0" ]; do sleep 0.2; done',
                "7zz": "exit 0",
                "fetch": 'echo "$1 ${TIINY_NOTICE##*/}" >> "$HOME/calls"\ncase "$1" in electron) echo "$HOME/electron" ;; *) echo "$HOME/app/1.1.5" ;; esac',
                "electron": 'echo "electron ${TIINY_NOTICE-unset}" >> "$HOME/calls"',
            }
            for name, body in stubs.items():
                (home / name).write_text(f"#!/bin/sh\n{body}\n")
                (home / name).chmod(0o755)
            env = dict(os.environ, HOME=tmp, XDG_DATA_HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_RUNTIME_DIR=tmp, TIINY_LAUNCH="/opt/tiinyos",
                       TIINY_DATA_DIR=f"{tmp}/data", TIINY_APP_DIR=f"{tmp}/app")
            for name in ("TIINY_ELECTRON", "TIINY_NOTICE", "TIINY_SHM_DIR"):
                env.pop(name, None)
            subprocess.run(["sh", home / "tiinyos.sh"], env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=LIMIT, check=True)
            calls = (home / "calls").read_text().splitlines()
            self.assertRegex(calls[0], r"^electron tiinyos-notice\.\d+$")
            self.assertEqual(calls[1], calls[0].replace("electron", "app"))
            self.assertEqual(calls[2], "electron unset")
            # Refreshing the stores is not a start, so it announces nothing.
            subprocess.run(["sh", home / "tiinyos.sh", "stores", "refresh"], env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=LIMIT, check=True)
            self.assertEqual((home / "calls").read_text().splitlines()[3], "electron ")

            launcher = home / "applications/tiinyos.desktop"
            package = home / "package.desktop"
            package.write_text(re.search(r"<<'DESKTOP'\n(.*?)DESKTOP\n", (ROOT / "pack/packages.sh").read_text(), re.S)[1])
            entries = [desktop_entry(path.read_text()) for path in (launcher, package)]
            for key in ("Name", "GenericName", "Comment", "Keywords", "Categories", "MimeType", "StartupWMClass"):
                self.assertEqual(entries[0][key], entries[1][key], key)
            if shutil.which("desktop-file-validate"):
                for path in (launcher, package):
                    p = subprocess.run(["desktop-file-validate", path], capture_output=True, text=True, timeout=LIMIT)
                    self.assertEqual((p.returncode, p.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
