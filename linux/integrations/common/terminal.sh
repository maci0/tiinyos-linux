# Sourced by the CLI integrations' open.sh. run_in_terminal starts the
# command given as arguments in a new terminal window: $TERMINAL when
# set, else the first of the common Linux terminals on PATH. Each takes
# the command as separate arguments, so nothing is re-quoted.
run_in_terminal() (
  unset ELECTRON_RUN_AS_NODE
  set -f
  for term in "${TERMINAL:-}" ${TERMINAL:-} x-terminal-emulator konsole gnome-terminal kgx xfce4-terminal kitty alacritty wezterm foot ptyxis tilix xterm; do
    [ -n "$term" ] || continue
    command -v "$term" >/dev/null 2>&1 || continue
    # A D-Bus terminal can exit successfully before its server starts the command.
    ticket=$(mktemp -d -- "${XDG_RUNTIME_DIR:-${TMPDIR:-/tmp}}/tiiny-terminal.XXXXXXXX") || return 1
    trap 'rmdir -- "$ticket" 2>/dev/null || :' EXIT
    trap 'exit 1' HUP INT TERM
    set -- /bin/sh -c 'rmdir -- "$1" || exit 1; shift; exec "$@"' tiiny-terminal "$ticket" "$@"
    case ${term##*/} in
      gnome-terminal|ptyxis) set -- -- "$@" ;;
      xfce4-terminal) set -- -x "$@" ;;
      kitty|foot) ;;
      wezterm) set -- start -- "$@" ;;
      *) set -- -e "$@" ;;
    esac
    setsid "$term" "$@" </dev/null >/dev/null 2>&1 &
    pid=$!
    failure="did not confirm startup within 15 seconds"
    tries=0
    while [ -d "$ticket" ] && [ "$tries" -lt 150 ]; do
      if [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; then
        if wait "$pid"; then pid=; else failure="exited with status $? before starting the agent"; break; fi
      fi
      sleep 0.1
      tries=$((tries + 1))
    done
    # Claiming the ticket also prevents a late delivery from starting a second agent after retry.
    if rmdir -- "$ticket" 2>/dev/null; then
      printf '%s %s. Check the terminal and try Open again.\n' "$term" "$failure" >&2
      return 1
    fi
    return 0
  done
  echo 'No terminal found; set TERMINAL to your terminal program.' >&2
  return 1
)
