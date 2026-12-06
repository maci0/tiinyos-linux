# Shared by the Goose integration's Linux scripts.
GOOSE_BINARY="$TIINY_INSTALL_DIR/app/usr/lib/goose/Goose"
# TiinyOS 1.0.x stages common scripts alongside the integration scripts.
goose_package() {
  helper="$(dirname "$0")/desktop-deb.sh"
  if [ ! -f "$helper" ]; then helper="$(dirname "$0")/../common/desktop-deb.sh"; fi
  sh "$helper" "$1" goose
}
