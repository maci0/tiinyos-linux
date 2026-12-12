#!/bin/sh
# Read-only discovery test using an isolated service and a random local port.
set -eu
cd "$(dirname "$0")/.."
service="$PWD/.scratch/pack-stage/linux/pcsvr"
config="$PWD/linux/compat.yaml"
test -x "$service" || { echo "Run pack/build.sh first" >&2; exit 1; }
work=$(mktemp -d "$PWD/.scratch/hardware.XXXXXXXX")
cd "$work"
HOME="$work" TIINY_DATA_DIR="$work" "$service" -f "$config" -port-file port >service.log 2>&1 &
pid=$!
trap 'kill "$pid" 2>/dev/null || :; wait "$pid" || :; cd ..; rm -r "$work"' EXIT
start=$(date +%s%3N)
for _ in $(seq 1 60); do
  kill -0 "$pid" || exit 1
  if test -s port; then
    url="http://127.0.0.1:$(cat port)"
    if curl -fsS --noproxy '*' --max-time 2 "$url/devices_list" |
       jq -e '.effective_device | .reachable and (.device_ip | length > 0)' >/dev/null; then
      echo "Device discovered in $(( $(date +%s%3N) - start )) ms"
      curl -fsS --noproxy '*' --max-time 2 "$url/status" | jq -e '.service_status == "running"' >/dev/null
      exit 0
    fi
  fi
  sleep .25
done
echo "No reachable Tiiny discovered within 15 seconds" >&2
exit 1
