"""Run the publisher's pinned provider configuration with Linux profile and CLI paths."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

DIGEST = "5817c3d23e4d8fcbf3f68ec9bd6f278812a4d1ee989387164f631a87715077c0"
URL = f"https://tiiny-agent-store-public.tiiny.cloud/aibox-app/integrations/desktop-releases/{DIGEST}/learnharness-darwin-arm64-integration-v0.5.0.zip"


def prepare(target, name, executable, env):
    # All three published drivers use the same configure.cjs and TOML implementation.
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        stage = Path(work) / "driver"
        stage.mkdir(mode=0o700)
        archive = Path(__file__).with_name("provider.zip")
        if not archive.exists():  # Standalone agents.sh in a source checkout.
            archive = Path(work) / "driver.zip"
            subprocess.run(["curl", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
                            "--max-time", "60", "-o", archive, URL], env=env, check=True)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != DIGEST:
            raise ValueError("Provider integration checksum mismatch.")
        with zipfile.ZipFile(archive) as package:
            for member in package.namelist():
                if member.startswith("toml/") or member == "configure.cjs":
                    package.extract(member, stage)
        driver = stage / "configure.cjs"
        script = driver.read_text()
        mac = "path.join(os.homedir(),'Library/Application Support')"
        if script.count(mac) != 1:
            raise ValueError("Unrecognized provider profile location.")
        driver.write_text(script.replace(mac, "(process.env.XDG_CONFIG_HOME || path.join(os.homedir(),'.config'))"))
        (stage / "product.json").write_text(json.dumps({"id": name}))
        if name == "craft-anything":
            member = "usr/bin/craft-anything-cli"
            subprocess.run([executable, "--appimage-extract", member], cwd=work, env=env,
                           stdout=subprocess.DEVNULL, check=True)
            shutil.copy2(Path(work) / "squashfs-root" / member, stage / "credential-tool")
        stage.rename(target)


def main():
    action, name, directory, entry = sys.argv[1:]
    root = Path(directory)
    target = root / "provider-linux"
    env = dict(os.environ)
    key = env.pop("TIINY_CLI_MODEL_KEY", "")
    base = env.pop("TIINY_CLI_MODEL_ENDPOINT", "")
    node = env.pop("TIINY_PROVIDER_NODE", "node")
    if action == "uninstall" and not target.exists():
        return
    if not target.exists():
        prepare(target, name, entry, env)
    if action == "prepare":
        return
    env.pop("TIINY_NATIVE_APP", None)
    env.update(TIINY_INSTALL_DIR=str(target), TIINY_AUTH_KEY=key, ELECTRON_RUN_AS_NODE="1",
               TIINY_INTEGRATION_CONFIG=json.dumps({"provider": {"base_url": base, "model": "default"}}))
    args = [node, target / "configure.cjs"]
    attempt = target / "provider-attempt-open.json"
    if attempt.exists():
        subprocess.run([*args, "rollback"], env=env, check=True)
    if action == "uninstall":
        subprocess.run([*args, action], env=env, check=True)
        shutil.rmtree(target)
        return
    try:
        subprocess.run([*args, "configure"], env=env, check=True)
    except subprocess.CalledProcessError:
        subprocess.run([*args, "rollback"], env=env, check=True)
        raise
    attempt.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError, zipfile.BadZipFile):
        if sys.argv[1] == "prepare":
            sys.exit("Could not prepare the Tiiny model integration. Check your connection and retry the installation.")
        sys.exit("Unable to configure the Tiiny provider. Check the agent settings and try again.")
