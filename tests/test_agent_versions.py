import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class AgentVersions(unittest.TestCase):
    def test_offline_rollback_update_and_removal(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            agent = home / "tiinyos/linux-agents/microagent"
            script = home / "agents.sh"
            source = Path("linux/agents.sh").read_text()
            body = b"#!/bin/sh\necho current\n"
            pin = next(row for row in source.splitlines() if row.startswith("microagent|"))
            version = pin.split("|")[1]
            script.write_text(source.replace(pin, pin.rsplit("|", 1)[0] + "|" + hashlib.sha256(body).hexdigest()))
            current = agent / version / "microagent"
            previous = agent / "0.0.1/microagent"
            for path, data in [(current, body), (previous, b"#!/bin/sh\necho previous\n")]:
                path.parent.mkdir(parents=True)
                path.write_bytes(data)
                path.chmod(0o700)
            previous.with_name(".verified").write_text(hashlib.sha256(previous.read_bytes()).hexdigest() + "\n")

            def run(action, success=True):
                result = subprocess.run(["sh", script, action, "microagent"],
                                        env={"HOME": tmp, "XDG_DATA_HOME": tmp, "PATH": os.environ["PATH"]},
                                        capture_output=True, timeout=5)
                self.assertEqual(result.returncode == 0, success, result.stderr)
                return result.stdout.strip()

            run("install")
            run("rollback")
            self.assertEqual(run("run"), b"previous")
            previous.write_bytes(body)
            run("run", False)
            run("update")
            self.assertEqual(run("run"), b"current")
            previous.write_bytes(b"#!/bin/sh\necho previous\n")
            run("uninstall")
            self.assertFalse(current.exists() or previous.exists())
