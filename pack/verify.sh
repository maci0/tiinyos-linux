#!/bin/sh
# Run from a clean checkout or a working tree without another build in progress.
set -eu
cd "$(dirname "$0")/.."
mkdir -p .scratch/checks
pack/build.sh
cp dist/SHA256SUMS .scratch/checks/first-build
TZ=Pacific/Honolulu pack/build.sh
cmp .scratch/checks/first-build dist/SHA256SUMS
(cd dist && sha256sum --check SHA256SUMS)
for module in fetch pcsvr repackage; do
  (cd "$module" && go test ./... && go vet ./...)
done
python3 -B -m unittest discover -s tests
schema=.scratch/checks/schema.json
curl --retry 2 --max-time 30 -fsSL https://clispec.dev/schema/v0.3.json -o "$schema"
echo "ca0a051fbd6e5b464eefde009bf1ed2a2d53b896552e7a40a4fe02d307f4eff2  $schema" | sha256sum --check
python3 -B tests/release_checks.py
