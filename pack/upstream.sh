#!/bin/sh
# Check a candidate without activating it. Only the pinned bundle may run browser tests.
set -eu
cd "$(dirname "$0")/.."
tools="$PWD/.scratch/pack-stage/linux"
mkdir -p .scratch/checks
work=$(mktemp -d "$PWD/.scratch/checks/upstream.XXXXXXXX")
trap 'rm -r "$work"' EXIT
mode=${1:-candidate}
case "$mode" in pinned|candidate) ;; *) echo "Usage: pack/upstream.sh [candidate|pinned]" >&2; exit 2 ;; esac
candidate=$(env -u TIINY_ELECTRON "$tools/fetch" "$mode" "$work/app")
electron=${TIINY_TEST_ELECTRON:-$("$tools/fetch" electron "$work/runtime")}
ELECTRON_RUN_AS_NODE=1 "$electron" --experimental-vm-modules "$tools/check-update.js" "$candidate/app.asar"
python3 pack/paths.py "$candidate/app.asar" > "$work/paths"
cp docs/api-tracker.json "$work/tracker.json"
python3 pack/tracker.py "$work/tracker.json" "$work/paths" "$candidate/manifest.json"
python3 - "$work/tracker.json" <<'PY'
import json, sys
def active(name):
    with open(name) as f:
        return {p for p, row in json.load(f)["paths"].items() if not row["removed"]}
old, new = active("docs/api-tracker.json"), active(sys.argv[1])
if old != new:
    print("Added", sorted(new-old))
    print("Removed", sorted(old-new))
    sys.exit("Review upstream path changes before updating docs/api-tracker.json")
PY
if [ "$mode" = pinned ]; then
  TIINY_TEST_ASAR="$candidate/app.asar" node --test --test-concurrency=1 tests/*.test.js
fi
