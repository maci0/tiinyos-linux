#!/usr/bin/env python3
"""Merge paths from a new package into docs/api-tracker.json.

A path that was already tracked keeps its implementation status and
provenance. A path the new package no longer names is marked removed
and keeps its history. Literal references alone establish neither method nor implementation.
"""

import json
import os
import sys


def load(path):
    if not os.path.isfile(path):
        return {"package": "", "paths": {}}
    with open(path, encoding="utf-8") as src:
        return json.load(src)


def main():
    if len(sys.argv) != 4:
        raise SystemExit(
            "usage: tracker.py <tracker.json> <paths.txt> <package-manifest.json>"
        )
    tracker_path, paths_path, manifest_path = sys.argv[1:]
    tracker = load(tracker_path)
    with open(manifest_path, encoding="utf-8") as src:
        manifest = json.load(src)
    with open(paths_path, encoding="utf-8") as src:
        seen = {line.strip() for line in src if line.strip()}
    paths = tracker.setdefault("paths", {})
    package = manifest["package"]
    digest = manifest["package_sha256"]
    local = {key.split(" ", 1)[1] for key, row in paths.items()
             if " " in key and row.get("status") == "implemented" and not row.get("removed")}
    added = removed = 0
    for path in sorted(seen):
        row = paths.get(path)
        if row is None:
            added += 1
            paths[path] = {
                "status": "local-path" if path in local else "referenced",
                "provenance": f"named by {package}",
                "source": "package",
                "first_package": package,
                "first_sha256": digest,
                "last_package": package,
                "removed": False,
            }
            continue
        row["last_package"] = package
        if row.get("removed") and row.get("source") == "package":
            row["removed"] = False
            row.pop("removed_by", None)
    for path, row in paths.items():
        # Keep Linux handlers absent from the app bundle. Remove paths from earlier
        # packages missing in the current package.
        if (
            path not in seen
            and row.get("source") == "package"
            and not row.get("removed")
        ):
            removed += 1
            row["removed"] = True
            row["removed_by"] = package
    tracker["package"] = package
    tracker["package_sha256"] = digest
    with open(tracker_path, "w", encoding="utf-8") as out:
        json.dump(tracker, out, indent=2, sort_keys=True)
        out.write("\n")
    print(f"tracker: {len(paths)} paths, {added} added, {removed} removed")


if __name__ == "__main__":
    main()
