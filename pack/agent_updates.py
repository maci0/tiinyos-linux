"""Emit a review patch for stable GitHub release assets. Never execute downloads."""

import collections
import datetime
import difflib
import json
from pathlib import Path
import re
import subprocess
import sys

PIN = re.compile(r"([\w-]+)\|(v?\d+\.\d+\.\d+)\|(\w+)\|https://github.com/([\w.-]+/[\w.-]+)/releases/download/([\w.-]+)/([\w.-]+)\|[a-f0-9]{64}")

# Archives that a pinned installer script downloads. The Store shows their size.
ARCHIVES = {"memmy": "memmy-agent-linux-cli.tar.gz"}


def replacements(pins, release):
    name, old, _, repo, tag, _ = pins[0].groups()
    number = old.removeprefix("v")
    new_tag = release["tag_name"]
    pattern = re.escape(tag).replace(re.escape(number), r"(\d+\.\d+\.\d+)")
    match = re.fullmatch(pattern, new_tag)
    if not match or not match.groups() or release["prerelease"] or release["draft"]:
        raise ValueError("different release channel")
    new = match[1]
    if tuple(map(int, new.split("."))) <= tuple(map(int, number.split("."))):
        return {}, None
    changes = {}
    size = None
    for pin in pins:
        if pin.groups()[1:5] != pins[0].groups()[1:5]:
            raise ValueError("architecture pins disagree")
        asset_name = pin[6].replace(number, new)
        url = f"https://github.com/{repo}/releases/download/{new_tag}/{asset_name}"
        asset = next((a for a in release["assets"] if a["browser_download_url"] == url), None)
        if not asset or not re.fullmatch(r"sha256:[a-f0-9]{64}", asset.get("digest") or ""):
            raise ValueError(f"missing asset or digest for {asset_name}")
        size = size or int(asset["size"])
        changes[pin[0]] = "|".join([name, old.replace(number, new), pin[3], url, asset["digest"][7:]])
    if name in ARCHIVES:
        size = next((int(a["size"]) for a in release["assets"] if a["name"] == ARCHIVES[name]), None)
        if not size:
            raise ValueError(f"missing {ARCHIVES[name]}")
    return changes, (new, size)


def main():
    script, details = Path("linux/agents.sh"), Path("linux/agent-details.json")
    source, catalog = script.read_text(), details.read_text()
    pins = collections.defaultdict(list)
    for pin in PIN.finditer(source):
        pins[pin[1]].append(pin)
    for name, rows in pins.items():
        repo = rows[0][4]
        try:
            release = json.loads(subprocess.check_output(["gh", "api", f"repos/{repo}/releases/latest"], timeout=30))
            changes, update = replacements(rows, release)
            if not update:
                continue
            new, size = update
            if name in json.loads(catalog):
                old = json.loads(catalog)[name]
                block = re.search(rf'^  "{re.escape(name)}": .*?^  }}', catalog, re.M | re.S)
                if not block or old["version"] != rows[0][2] or not size:
                    raise ValueError("check store metadata")
                fields = {"version": new, "source": f"https://github.com/{repo}/releases/tag/{release['tag_name']}",
                          "updatedAtSeconds": int(datetime.datetime.fromisoformat(release["published_at"]).timestamp()),
                          "downloadBytes": size, "releaseNotes": f"Updated to {new}."}
                text = block[0]
                for field, value in fields.items():
                    text, count = re.subn(rf'^( +"{field}": ).*?(?=,?$)',
                                          lambda m: m[1] + json.dumps(value), text, flags=re.M)
                    if count != 1:
                        raise ValueError(f"check {field}")
                candidate = catalog.replace(block[0], text)
                json.loads(candidate)
                catalog = candidate
            for before, after in changes.items():
                source = source.replace(before, after)
            print(f"{name} -> {new}", file=sys.stderr)
        except (ValueError, subprocess.SubprocessError) as error:
            print(f"Review {name} manually: {error}", file=sys.stderr)
    for path, new_text in [(script, source), (details, catalog)]:
        sys.stdout.writelines(difflib.unified_diff(path.read_text().splitlines(True),
                              new_text.splitlines(True), f"a/{path}", f"b/{path}"))


if __name__ == "__main__":
    main()
