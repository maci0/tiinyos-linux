#!/bin/sh
# Install or update the tiinyos launcher in ~/.local/bin after checking its SHA-256.
#
#   curl -fsSL https://raw.githubusercontent.com/maci0/tiinyos-linux/main/install.sh | sh

set -eu

# In a function, so a download cut short runs nothing.
main() {
  die() {
    echo "install failed: $*" >&2
    exit 1
  }
  if [ "$(uname -s)" != Linux ] || [ "$(uname -m)" != x86_64 ]; then
    die "TiinyOS needs x86-64 Linux, this is $(uname -s) $(uname -m)"
  fi
  for tool in curl sha256sum; do
    command -v "$tool" >/dev/null || die "$tool is missing"
  done

  bin=$HOME/.local/bin
  mkdir -p "$bin"
  # Beside the target, so the last step is one rename.
  work=$(mktemp -d "$bin/.tiinyos-install.XXXXXX")
  trap 'rm -rf "$work"' EXIT
  trap 'exit 1' HUP INT TERM

  # Resolve the release once, so both files come from the same one.
  page=$(curl -fsSLI --retry 3 -o /dev/null -w '%{url_effective}' https://github.com/maci0/tiinyos-linux/releases/latest) ||
    die "could not reach GitHub"
  tag=${page##*/}
  case $tag in v[0-9]*) ;; *) die "could not find the latest release" ;; esac
  release=https://github.com/maci0/tiinyos-linux/releases/download/$tag

  echo "Downloading tiinyos ${tag#v}"
  curl -fsSL --retry 3 -o "$work/SHA256SUMS" "$release/SHA256SUMS" || die "could not download SHA256SUMS"
  curl -fL --retry 3 --progress-bar -o "$work/tiinyos" "$release/tiinyos" || die "could not download tiinyos"
  awk '$2 == "tiinyos" || $2 == "*tiinyos"' "$work/SHA256SUMS" > "$work/sum"
  [ -s "$work/sum" ] || die "SHA256SUMS does not list tiinyos"
  (cd "$work" && sha256sum -c --status sum) || die "tiinyos does not match its checksum"
  chmod 755 "$work/tiinyos"
  mv -f "$work/tiinyos" "$bin/tiinyos"

  echo "Installed $bin/tiinyos"
  case :$PATH: in
    *":$bin:"*) echo "Run tiinyos to open the desktop, and tiinyos update for new versions." ;;
    *) echo "$bin is not in your PATH. Add it, or run $bin/tiinyos." ;;
  esac
}

main
