#!/bin/sh
# Extract a checksum-verified publisher package into the managed release directory.
set -eu
action=$1
name=$2
native_cline=${3:-}
app="${TIINY_INSTALL_DIR:?}/app"
case "$name" in
  goose) label=Goose; binary=usr/lib/goose/Goose; icon=usr/share/pixmaps/goose.png; args=' %U' ;;
  cline) label=Cline; binary=usr/bin/cline-app; icon=usr/share/icons/hicolor/128x128/apps/cline-app.png; args='' ;;
  *) exit 2 ;;
esac
data_home=${XDG_DATA_HOME:-$HOME/.local/share}
desktop="$data_home/applications/tiiny-$name.desktop"
release_root="$data_home/tiinyos/linux-agents/$name"
if [ "$action" = install ]; then mkdir -p -- "$TIINY_INSTALL_DIR"; fi
if [ -d "$TIINY_INSTALL_DIR" ]; then
  if [ "${TIINY_INSTALL_DIR%/*}" = "$release_root" ]; then
    # All version directories for this launcher share one applications menu entry.
    exec 7<"$release_root"
    flock -x 7
  fi
  exec 8<"$TIINY_INSTALL_DIR"
  flock -x 8
  # SIGKILL can leave an extracted package and the previous app between renames.
  for interrupted in "$TIINY_INSTALL_DIR"/.install.????????; do
    case "${interrupted##*.}" in *[!A-Za-z0-9]*) continue ;; esac
    [ -d "$interrupted" ] && [ ! -L "$interrupted" ] &&
      [ -d "$interrupted/deb" ] && [ ! -L "$interrupted/deb" ] || continue
    owner=$(id -u)
    case "$(stat -c '%u:%a' -- "$interrupted")" in
      "$owner:700"|"$owner:2700") ;;
      *) continue ;;
    esac
    extra=$(find "$interrupted" -mindepth 1 -maxdepth 1 ! -name deb ! -name app ! -name previous -print -quit) || continue
    [ -z "$extra" ] || continue
    if [ -e "$interrupted/previous" ] || [ -L "$interrupted/previous" ]; then
      [ -d "$interrupted/previous" ] && [ ! -L "$interrupted/previous" ] || continue
      if [ ! -e "$app" ] && [ ! -L "$app" ]; then
        [ -d "$interrupted/app" ] && [ ! -L "$interrupted/app" ] && [ -x "$interrupted/app/$binary" ] || continue
        mv -T -- "$interrupted/previous" "$app"
        if [ "${TIINY_INSTALL_DIR%/*}" = "$release_root" ]; then touch "$release_root/../.inventory-changed"; fi
      elif [ -e "$interrupted/app" ] || [ -L "$app" ] || [ ! -x "$app/$binary" ]; then
        continue
      fi
    fi
    rm -rf --one-file-system -- "$interrupted"
  done
fi

desktop_entry() {
  printf '%s\n' '[Desktop Entry]' "Name=$label"
  if [ "$native_cline" = cline-profile ]; then printf '%s\n' 'Comment=Cline AI coding agent'; fi
  printf 'Exec="%s"%s\nIcon=%s\n' "${1:-$app}/$binary" "$args" "${1:-$app}/$icon"
  if [ "$native_cline" = cline-profile ]; then printf '%s\n' 'StartupWMClass=cline-app'; fi
  printf '%s\n' 'Terminal=false' 'Type=Application' 'Categories=Development;'
}

update_previous_menu() (
  [ "${TIINY_INSTALL_DIR%/*}" = "$release_root" ] && [ -x "$app/$binary" ] &&
    [ -f "$desktop" ] && [ ! -L "$desktop" ] || exit 0
  for previous in "$release_root"/v[0-9]*; do
    [ "$previous" != "$TIINY_INSTALL_DIR" ] && [ -d "$previous" ] && [ ! -L "$previous" ] || continue
    desktop_entry "$previous/app" | cmp -s - "$desktop" || continue
    replacement=$(mktemp "$(dirname "$desktop")/.tiiny-$name.XXXXXXXX")
    trap 'rm -f -- "$replacement"' EXIT
    desktop_entry > "$replacement"
    mv -fT -- "$replacement" "$desktop"
    exit 0
  done
)

stop_app() {
  set -- "$app/$binary"
  if [ "$name" = cline ]; then set -- "$@" "$app/usr/bin/cline-cli"; fi
  for exe in "$@"; do
    [ -e "$exe" ] || continue
    for proc in /proc/[0-9]*; do
      if [ "$proc/exe" -ef "$exe" ] && [ "$(readlink "$proc/exe" 2>/dev/null)" = "$exe" ]; then
        kill "${proc#/proc/}" 2>/dev/null || true
      fi
    done
  done
}

case "$action" in
  repair-menu) update_previous_menu; exit 0 ;;
  remove|stop|uninstall)
    if [ "$action" != remove ]; then
      stop_app
    fi
    if [ "$action" != stop ]; then
      if [ -f "$desktop" ] && [ ! -L "$desktop" ] && desktop_entry | cmp -s - "$desktop"; then
        rm -f -- "$desktop"
      fi
      rm -rf -- "$app"
    fi
    exit 0 ;;
  install) test -f "$TIINY_APP_ARCHIVE" ;;
  *) exit 2 ;;
esac
work=$(mktemp -d "$TIINY_INSTALL_DIR/.install.XXXXXXXX")
stage="$work/app"
deb="$work/deb"
menu=
cleanup() {
  trap '' HUP INT TERM
  if [ -d "$work/previous" ] && [ ! -e "$app" ] && [ ! -L "$app" ]; then
    mv -T -- "$work/previous" "$app"
  fi
  if [ -n "$menu" ]; then
    if [ -d "$stage" ] && [ ! -L "$desktop" ] && [ "$desktop" -ef "$menu" ]; then
      rm -f -- "$desktop"
    fi
    rm -f -- "$menu"
  fi
  if [ ! -e "$work/previous" ]; then rm -rf -- "$work"; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' HUP TERM
mkdir "$deb"
"$TIINY_7ZZ" x -y -o"$deb" "$TIINY_APP_ARCHIVE" >/dev/null
# The menu launches the real binary directly. The system-wide alias is an absolute symlink.
set --
if [ "$name" = goose ]; then set -- '-x!./usr/bin/goose' '-x!usr/bin/goose'; fi
"$TIINY_7ZZ" x -y -o"$stage" "$@" "$deb"/data.tar* >/dev/null
test -f "$stage/$binary" && test -x "$stage/$binary" || exit 1
if [ "$name" = cline ]; then
  test -f "$stage/usr/bin/cline-cli" && test -x "$stage/usr/bin/cline-cli" || exit 1
fi
mkdir -p "$(dirname "$desktop")"
if [ ! -e "$desktop" ] && [ ! -L "$desktop" ]; then
  menu=$(mktemp "$(dirname "$desktop")/.tiiny-$name.XXXXXXXX")
  desktop_entry > "$menu"
  ln -T -- "$menu" "$desktop" || [ -e "$desktop" ] || [ -L "$desktop" ]
fi
if [ "$native_cline" = cline-profile ]; then
  stop_cline 8<&-
  node_action begin 8<&-
else
  stop_app
fi
if [ -e "$app" ]; then mv -T -- "$app" "$work/previous"; fi
mv -T -- "$stage" "$app"
rm -rf -- "$work/previous"
update_previous_menu
