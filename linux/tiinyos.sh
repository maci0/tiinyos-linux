#!/bin/sh
# Launch TiinyOS on Linux.
#
# Run Tiiny's official Electron UI. At startup, the local fetch downloads any newer
# official Windows x64 build from Tiiny and extracts app.asar under TIINY_APP_DIR with
# the adjacent 7zz. Use TIINY_ELECTRON if set, otherwise fetch downloads pinned official
# Electron. This directory's Linux pcsvr supplies the expected PC service.

set -eu

ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
if [ "${1:-}" = agents ]; then
  shift
  exec sh "$ROOT/agents.sh" "$@"
fi
# File Bridge needs a profile path that other users cannot write to.
(umask 077; mkdir -p -m 700 -- "${TIINY_DATA_DIR:-$ROOT/data}" "${TIINY_APP_DIR:-$ROOT/app}")
TIINY_DATA_DIR=$(CDPATH='' cd -- "${TIINY_DATA_DIR:-$ROOT/data}" && pwd)
# Node resolves symlinks before the Linux module loader compares bundle paths.
TIINY_APP_DIR=$(CDPATH='' cd -- "${TIINY_APP_DIR:-$ROOT/app}" && pwd -P)
export TIINY_DATA_DIR

for tool in fetch 7zz pcsvr; do
  if [ ! -x "$ROOT/$tool" ]; then
    echo "tiinyos: $ROOT/$tool is missing; build with pack/build.sh" >&2
    exit 1
  fi
done
PCSVR=$ROOT/pcsvr

ELECTRON=${TIINY_ELECTRON:-$("$ROOT/fetch" electron "$TIINY_APP_DIR")}
if [ ! -x "$ELECTRON" ]; then
  echo "tiinyos: electron not found at $ELECTRON" >&2
  exit 1
fi
export TIINY_ELECTRON="$ELECTRON"
if [ "${1:-}" = stores ] && [ "${2:-}" = refresh ]; then
  exec env ELECTRON_RUN_AS_NODE=1 "$ELECTRON" "$ROOT/store-refresh.js"
fi
APP=$("$ROOT/fetch" app "$TIINY_APP_DIR")

# Before switching to private XDG directories, register the app menu, icon, Wayland ID
# (CHROME_DESKTOP) and tiinyai:// links (web model providers and tray panel) in the real
# desktop entry. TIINY_LAUNCH starts this launcher (dist/tiinyos sets it to itself).
LAUNCH=${TIINY_LAUNCH:-$ROOT/tiinyos.sh}
export TIINY_LAUNCH="$LAUNCH"
APPLICATIONS=${XDG_DATA_HOME:-$HOME/.local/share}/applications
DESKTOP_ID=tiinyos.desktop
export TIINY_PROTOCOL_REGISTERED=0
export TIINY_USER_CHROME_DESKTOP="${CHROME_DESKTOP-}"
export TIINY_USER_TMPDIR="${TMPDIR-}"
export TIINY_USER_ELECTRON_OZONE_PLATFORM_HINT="${ELECTRON_OZONE_PLATFORM_HINT-}"
case "$LAUNCH$TIINY_APP_DIR" in
  *[\"\`\$\\]*)
    echo "tiinyos: path has a character a desktop entry cannot quote; no desktop entry" >&2
    ;;
  *)
    ENTRY="[Desktop Entry]
Type=Application
Name=TiinyOS
Comment=Tiiny AI desktop app
Exec=\"$LAUNCH\" %u
Icon=$TIINY_APP_DIR/current/icon.png
Terminal=false
Categories=Utility;
MimeType=x-scheme-handler/tiinyai;
StartupWMClass=tiinyos"
    if [ "$(cat "$APPLICATIONS/$DESKTOP_ID" 2>/dev/null)" != "$ENTRY" ]; then
      mkdir -p "$APPLICATIONS"
      printf '%s\n' "$ENTRY" >"$APPLICATIONS/$DESKTOP_ID"
    fi
    if command -v xdg-mime >/dev/null 2>&1; then
      if [ "$(xdg-mime query default x-scheme-handler/tiinyai 2>/dev/null)" != "$DESKTOP_ID" ]; then
        xdg-mime default "$DESKTOP_ID" x-scheme-handler/tiinyai 2>/dev/null || true
      fi
      if [ "$(xdg-mime query default x-scheme-handler/tiinyai 2>/dev/null)" = "$DESKTOP_ID" ]; then
        TIINY_PROTOCOL_REGISTERED=1
      fi
    fi
    export CHROME_DESKTOP=$DESKTOP_ID
    ;;
esac

export ELECTRON_RUN_AS_NODE=
export TIINY_ASAR="$APP/app.asar"
# The bundle loads .env from its working directory first. Run in the profile with its
# empty .env to exclude the caller's .env.
cd "$TIINY_DATA_DIR"
[ -e .env ] || : >.env
export DOTENV_CONFIG_QUIET=true
mkdir -p "$TIINY_DATA_DIR/config" "$TIINY_DATA_DIR/share" "$TIINY_DATA_DIR/state" "$TIINY_DATA_DIR/cache"
# electron-store and Chromium use XDG despite app.setPath for at least tiiny-ai under
# XDG_CONFIG_HOME. main.js restores TIINY_USER_XDG_* for Agent Store scripts and their
# tools.
export TIINY_USER_XDG_CONFIG_HOME="${XDG_CONFIG_HOME-}"
export TIINY_USER_XDG_DATA_HOME="${XDG_DATA_HOME-}"
export TIINY_USER_XDG_STATE_HOME="${XDG_STATE_HOME-}"
export TIINY_USER_XDG_CACHE_HOME="${XDG_CACHE_HOME-}"
export XDG_CONFIG_HOME="$TIINY_DATA_DIR/config"
export XDG_DATA_HOME="$TIINY_DATA_DIR/share"
export XDG_STATE_HOME="$TIINY_DATA_DIR/state"
export XDG_CACHE_HOME="$TIINY_DATA_DIR/cache"
# Select Electron's platform on the command line. Wayland sessions set XDG_SESSION_TYPE
# or WAYLAND_DISPLAY. Fall back to X11 for X sessions or if neither is set.
OZONE=x11
if [ "${XDG_SESSION_TYPE:-}" = "wayland" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; then
  OZONE=wayland
fi
export ELECTRON_OZONE_PLATFORM_HINT="$OZONE"
# --disable-dev-shm-usage puts Chromium shared-memory files in TMPDIR for sessions with
# unwritable /dev/shm. Chromium checks its sticky bit.
SHM=${TIINY_SHM_DIR:-$TIINY_DATA_DIR/shm}
case "$SHM" in /*) ;; *) SHM=$PWD/$SHM ;; esac
# Linux allows 107 pathname bytes for Electron's single-instance socket.
if [ "$(printf '%s' "$SHM/scoped_dirXXXXXX/SingletonSocket" | wc -c)" -gt 107 ]; then
  SHM=/tmp
fi
if [ "$SHM" = /tmp ]; then
  if [ ! -w /tmp ] || [ ! -x /tmp ] || [ ! -k /tmp ]; then
    echo "tiinyos: set TIINY_SHM_DIR to a short, writable directory for Electron" >&2
    exit 1
  fi
else
  mkdir -p "$SHM"
  chmod 1777 "$SHM" 2>/dev/null || true
fi
export TMPDIR="$SHM"

export TIINY_DESKTOP_PATH="$PATH"
ELECTRON_FLAGS="--ozone-platform=$OZONE --no-sandbox --disable-dev-shm-usage --disable-gpu-sandbox"
PIDFILE=$TIINY_DATA_DIR/pcsvr.pids
PORTFILE=$TIINY_DATA_DIR/catalog.port
API_PORTFILE=$TIINY_DATA_DIR/pcsvr.port

# One launcher per profile owns the services. Later starts only run Electron, which
# signals the existing window via its single-instance lock and exits. Close the lock fd
# for every child so only this shell holds it.
exec 9>"$TIINY_DATA_DIR/launcher.lock"
if ! flock -n 9; then
  TIINY_CATALOG_PORT=$(cat "$PORTFILE" 2>/dev/null) || TIINY_CATALOG_PORT=60000
  export TIINY_CATALOG_PORT
  # shellcheck disable=SC2086 # ELECTRON_FLAGS is a fixed word list.
  PATH="$ROOT/desktop-bin:$PATH" exec "$ELECTRON" "$ROOT/main.js" $ELECTRON_FLAGS "$@" 9>&-
fi


# SIGKILL leaves the previous owner's pidfile services running. The UI rejects a stale
# service on 60000. Signal only PIDs whose /proc cmdline shows this directory's pcsvr.
# Use cmdline because
# exe is unreadable for non-dumpable processes.
stop_pids() {
  for pid in "$@"; do
    case "$(tr '\0' '\n' <"/proc/$pid/cmdline" 2>/dev/null | head -n 1)" in
      "$ROOT"/pcsvr*) kill "$pid" 2>/dev/null || true ;;
    esac
  done
}
if [ -f "$PIDFILE" ]; then
  # shellcheck disable=SC2046 # one PID per line.
  stop_pids $(cat "$PIDFILE")
  sleep 0.3
fi

# setsid isolates pcsvr from terminal Ctrl+C and hang-ups sent to the process group.
# Electron may remain in the tray. Stop services when Electron exits.
rm -f "$API_PORTFILE" "$PORTFILE"
setsid "$PCSVR" -f "$ROOT/pcsvr-api.yaml" -port-file "$API_PORTFILE" >"$TIINY_DATA_DIR/pcsvr.log" 2>&1 9>&- &
API_PID=$!
# The legacy Tiiny hostnames and the desktop API share the selected device.
printf '%s\n' "$API_PID" >"$PIDFILE"
stop_services() {
  stop_pids "$API_PID"
  rm -f "$PIDFILE"
}
# Wait for 60000 to answer before Electron's first PC service check. TIME_WAIT can
# reserve the local port for a minute. pcsvr retries for 65 s, then exits if binding
# still fails.
wait_port() { # portfile pid log name
  waited=0
  until [ -s "$1" ]; do
    if ! kill -0 "$2" 2>/dev/null; then
      echo "tiinyos: $4 did not start: $(tail -n 1 "$3")" >&2
      stop_services
      exit 1
    fi
    waited=$((waited + 1))
    if [ "$waited" -eq 20 ]; then
      echo "tiinyos: waiting for $4: $(tail -n 1 "$3")" >&2
    fi
    sleep 0.1
  done
}
wait_port "$API_PORTFILE" "$API_PID" "$TIINY_DATA_DIR/pcsvr.log" "the PC service on 60000"
TIINY_CATALOG_PORT=$(cat "$API_PORTFILE")
printf '%s\n' "$TIINY_CATALOG_PORT" >"$PORTFILE"
export TIINY_CATALOG_PORT

# A user download lacks a setuid-root Electron sandbox helper. Set --ozone-platform on
# the command line (main.js is too late). Pass the script path first because Electron
# treats argv[1] as the app.
# shellcheck disable=SC2086 # ELECTRON_FLAGS is a fixed word list.
PATH="$ROOT/desktop-bin:$PATH" "$ELECTRON" "$ROOT/main.js" $ELECTRON_FLAGS "$@" 9>&- &
ELECTRON_PID=$!
# Ctrl+C, hang-up or TERM to this shell asks Electron to quit. Stop services after it
# exits.
trap 'kill -TERM "$ELECTRON_PID" 2>/dev/null || true' INT TERM HUP
status=0
while kill -0 "$ELECTRON_PID" 2>/dev/null; do
  wait "$ELECTRON_PID" && status=0 || status=$?
done

# A successor may take Electron's single-instance lock while the window quits (profile
# SingletonLock -> host-PID). Poll every second and keep services alive while any
# Electron holds it, allowing a short startup grace.
singleton_alive() {
  for profile in "$TIINY_DATA_DIR/config/TiinyOS Next" "$TIINY_DATA_DIR"; do
    pid=$(readlink "$profile/SingletonLock" 2>/dev/null) || continue
    pid=${pid##*-}
    if [ "$(readlink "/proc/$pid/exe" 2>/dev/null)" = "$(readlink -f "$ELECTRON")" ]; then
      return 0
    fi
  done
  return 1
}
grace=3
while singleton_alive || [ "$grace" -gt 0 ]; do
  singleton_alive || grace=$((grace - 1))
  sleep 1
done
stop_services
exit "$status"
