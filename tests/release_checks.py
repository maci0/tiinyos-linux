"""Run against a fresh pack/build.sh. Requires jsonschema and Pillow."""

import json
import http.client
import os
from pathlib import Path
import subprocess
import tempfile
import time

import jsonschema
from PIL import Image, ImageChops, ImageStat

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / ".scratch/pack-stage/linux"
REPORT = ROOT / ".scratch/checks"


def cli(home: Path, schema: Path):
    def run(*args, code=0):
        p = subprocess.run(
            [ROOT / "dist/tiinyos", *args], timeout=8, capture_output=True,
            env=dict(os.environ, HOME=str(home), XDG_DATA_HOME=str(home)),
            stdin=subprocess.DEVNULL,
        )
        assert p.returncode == code, (args, p.stderr, p.stdout)
        if code == 2:
            assert not p.stdout and json.loads(p.stderr.splitlines()[-1])["error"]["kind"] == "usage"
        return p.stdout

    validator = jsonschema.Draft202012Validator(json.loads(schema.read_text()))
    start = time.monotonic()
    doc = json.loads(run("schema"))
    elapsed = time.monotonic() - start
    print(f"First schema invocation {elapsed*1000:.1f} ms")
    assert elapsed < 2
    assert json.loads(run("support"))["launcher"] == doc["version"]
    validator.validate(doc)
    outcomes = {o["name"]: o["code"] for o in doc["outcomes"]}
    assert len(set(outcomes.values())) == len(outcomes) == len(doc["outcomes"])
    assert not set(outcomes.values()).intersection(e["exit_code"] for e in doc["errors"])
    assert len({c["name"] for c in doc["commands"]}) == len(doc["commands"])
    for command in doc["commands"]:
        args = command["name"].split()
        scoped = json.loads(run("schema", *args))
        validator.validate(scoped)
        assert scoped["commands"] == [command]
        assert set(command.get("outcomes", [])) <= outcomes.keys()
        assert command["name"].encode() in run(*args, "--help")
        if any(arg["name"] == "--dry-run" for arg in command.get("args", [])):
            result = json.loads(run(*args, "gauntlet", "--dry-run", "--json"))
            assert result["dry_run"] and set(result) == {f["name"] for f in command["output_fields"]}
    assert json.loads(run("--json", "version"))["version"] == doc["version"]
    assert json.loads(run("status", "--json"))["launcher"] == doc["version"]
    assert json.loads(run("doctor", "--json", code=3))["items"]
    assert run("agents", "list") == subprocess.check_output(["sh", "linux/agents.sh", "list"])
    run("--json", "agents", "install", code=2)
    run("update", "--json", code=2)
    assert not list(home.iterdir())
    assert json.loads(run("doctor", "--fix", "--json", code=3))["items"]
    profile = home / ".local/share/tiinyos"
    assert (profile / "data").stat().st_mode & 0o777 == 0o700
    script = profile / "launcher/linux/agents.sh"
    original = script.read_bytes()
    script.write_bytes(b"!" * len(original))
    run("doctor", "--fix", "--json", code=3)
    assert script.read_bytes() == original
    for shell, test in {
        "bash": 'source "$1"; COMP_WORDS=(tiinyos agents ""); COMP_CWORD=2; _tiinyos; echo "${COMPREPLY[@]}"',
        "zsh": 'compdef(){ :; }; compadd(){ echo "$@"; }; source "$1"; words=(tiinyos agents ""); CURRENT=3; _tiinyos',
        "fish": "source $argv[2]; complete -C 'tiinyos agents '",
    }.items():
        script = home / shell
        script.write_bytes(run("completion", shell))
        output = subprocess.check_output([shell, "-c", test, "test", script], env=dict(os.environ, HOME=str(home)))
        assert b"install" in output.split(), output
    print(f"Validated {len(doc['commands'])} commands and three shells")


def screenshots(home: Path):
    for mode in ("usb", "api", "usb-dark", "api-dark"):
        dest = REPORT / f"setup-{mode}.png"
        subprocess.run([
            os.environ.get("CHROMIUM", "chromium"), "--headless", "--disable-gpu",
            *(["--force-dark-mode"] if mode.endswith("-dark") else []),
            "--no-first-run", f"--user-data-dir={home}/chrome", "--window-size=480,440",
            "--force-device-scale-factor=2", f"--screenshot={dest}",
            (ROOT / "linux/setup.html").as_uri() + "?mode=" + mode.split("-")[0],
        ], check=True, timeout=30)
        with Image.open(ROOT / "docs/img" / dest.name) as expected, Image.open(dest) as actual:
            assert actual.size == expected.size
            # Average small blocks to tolerate font rasterization differences.
            delta = ImageChops.difference(actual.convert("RGB").resize((96, 88)), expected.convert("RGB").resize((96, 88)))
            error = max(ImageStat.Stat(delta).mean)
            print(f"{mode} screenshot mean difference {error:.2f}/255")
            assert error < 2.5, f"Review {dest} against docs/img/{dest.name}"


def sample(proc: Path):
    ticks = sum(map(int, (proc / "stat").read_text().split()[13:15]))
    rss = int((proc / "statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    switches = 0
    for thread in proc.glob("task/*/status"):
        try:
            switches += sum(int(line.split()[1]) for line in thread.read_text().splitlines()
                            if line.startswith("voluntary_ctxt_switches:"))
        except FileNotFoundError:
            continue
    reads = int(dict(line.split(": ") for line in (proc / "io").read_text().splitlines())["syscr"])
    return ticks, rss, switches, reads


def idle(home: Path, discovery: bool):
    port = home / "port"
    config = home / "idle.yaml"
    settings = (ROOT / "linux/compat.yaml").read_text()
    assert "DeviceDiscovery:\n  Enabled: true" in settings
    config.write_text(settings if discovery else settings.replace("DeviceDiscovery:\n  Enabled: true", "DeviceDiscovery:\n  Enabled: false"))
    print("Discovery", "enabled" if discovery else "disabled")
    started = time.monotonic()
    with subprocess.Popen([STAGE / "pcsvr", "-f", config, "-port-file", port], stderr=subprocess.DEVNULL,
                          cwd=home, env=dict(os.environ, HOME=str(home), TIINY_DATA_DIR=str(home))) as service:
        try:
            for _ in range(100):
                if port.exists() or service.poll() is not None:
                    break
                time.sleep(.05)
            assert port.exists() and service.poll() is None
            startup = time.monotonic() - started
            print(f"PC service ready in {startup*1000:.1f} ms")
            assert startup < 3
            proc = Path(f"/proc/{service.pid}")
            client = http.client.HTTPConnection("127.0.0.1", int(port.read_text()), timeout=2)
            start = time.monotonic()
            client.request("GET", "/status")
            response = client.getresponse()
            body = response.read()
            client.close()
            assert response.status == 200 and json.loads(body)["service_status"] == "running"
            print(f"Loopback status {len(body)} bytes in {(time.monotonic()-start)*1000:.1f} ms")
            time.sleep(1)
            before = sample(proc)
            start = time.monotonic()
            time.sleep(10 if discovery else 5)
            after = sample(proc)
            elapsed = time.monotonic() - start
            cpu = (after[0] - before[0]) / os.sysconf("SC_CLK_TCK") / elapsed
            switches = (after[2] - before[2]) / elapsed
            reads = (after[3] - before[3]) / elapsed
            print(f"Idle CPU {cpu:.2%}, RSS {after[1] / 2**20:.1f} MiB, switches/s {switches:.1f}, reads/s {reads:.1f}")
            assert cpu < .02 and switches < (120 if discovery else 40) and reads < 20
            assert after[1] < 96 * 2**20 and after[1] - before[1] < 8 * 2**20
        finally:
            service.terminate()
            service.wait(timeout=6)


if __name__ == "__main__":
    REPORT.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=REPORT) as tmp:
        cli(Path(tmp), REPORT / "schema.json")
        screenshots(Path(tmp))
    for discovery in (False, True):
        with tempfile.TemporaryDirectory(dir=REPORT) as tmp:
            idle(Path(tmp), discovery)
