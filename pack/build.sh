#!/bin/sh
# Build dist/tiinyos, one Linux executable.
#
# Bundle the launcher, Linux pcsvr, fetch (downloads and unpacks the official app), and
# pinned 7-Zip (7zz reads Tiiny's NSIS installer). First run downloads official TiinyOS
# from Tiiny and Electron from its GitHub release. Only a Linux desktop is required.
#
# Usage: pack/build.sh
# Output: dist/tiinyos

set -eu
umask 022
export CGO_ENABLED=0 GOAMD64=v1 GOFLAGS=-mod=readonly GOWORK=off

ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
STAGE=$ROOT/.scratch/pack-stage
CACHE=$ROOT/.scratch/pack-cache
# 7-Zip for Linux, static build (7zzs); source at the same release.
SEVENZIP_VERSION=26.05
SEVENZIP_URL=https://github.com/ip7z/7zip/releases/download/$SEVENZIP_VERSION/7z2605-linux-x64.tar.xz
SEVENZIP_SHA256=22cf82fcc6eb7474f1d5bb4f02c0f8ebd573a718089d6833dc30f8350a3b232e
export GOCACHE="${GOCACHE:-$ROOT/.scratch/gocache}"
export GOTMPDIR="${GOTMPDIR:-$ROOT/.scratch/gotmp}"
mkdir -p "$GOTMPDIR" "$CACHE"

SEVENZIP_TAR=$CACHE/7z-$SEVENZIP_VERSION.tar.xz
if ! echo "$SEVENZIP_SHA256  $SEVENZIP_TAR" | sha256sum -c --status 2>/dev/null; then
  curl --retry 3 -fsSL -o "$SEVENZIP_TAR" "$SEVENZIP_URL"
  echo "$SEVENZIP_SHA256  $SEVENZIP_TAR" | sha256sum -c --quiet
fi

rm -rf "$STAGE"
mkdir -p "$STAGE/linux" "$ROOT/dist"
(cd "$ROOT/pcsvr" && go build -trimpath -buildvcs=false -o "$STAGE/linux/pcsvr" .)
(cd "$ROOT/pcsvr" && go build -trimpath -buildvcs=false -o "$STAGE/linux/tiiny-network-observer" ./cmd/network-observer)
"$STAGE/linux/pcsvr" -print-store-catalog > "$STAGE/linux/store-catalog.json"
(cd "$ROOT/fetch" && go build -trimpath -buildvcs=false -o "$STAGE/linux/fetch" .)
tar -xJf "$SEVENZIP_TAR" -C "$STAGE/linux" 7zzs License.txt
mv "$STAGE/linux/7zzs" "$STAGE/linux/7zz"
mv "$STAGE/linux/License.txt" "$STAGE/linux/7zz-License.txt"
cp "$ROOT/linux/tiinyos.sh" "$ROOT/linux/agents.sh" "$ROOT/linux/agents-preload.js" "$ROOT/linux/browser-handler.js" "$ROOT/linux/main.js" "$ROOT/linux/preload.js" "$ROOT/linux/local-log-files.js" "$ROOT/linux/setup.html" "$ROOT/linux/plugins.html" \
  "$ROOT/linux/pcsvr-api.yaml" "$ROOT/linux/compat.yaml" "$ROOT/linux/tiiny-usb.network" \
  "$STAGE/linux/"
cp "$ROOT/linux/check-update.js" "$ROOT/linux/bundle-asset.js" "$STAGE/linux/"
cp -r "$ROOT/linux/plugins" "$ROOT/linux/qwen4" "$ROOT/linux/desktop-bin" "$ROOT/linux/agent-details.json" "$ROOT/linux/agent-store.js" "$ROOT/linux/workspace-reads.js" "$ROOT/linux/store-refresh.js" "$ROOT/linux/model-store.js" "$ROOT/linux/model-store.json" "$ROOT/linux/memmy.js" "$ROOT/linux/agent-icons" "$ROOT/linux/agent-previews" "$ROOT/linux/integrations" "$STAGE/linux/"
cache_provider_bundle() {
  if ! echo "$1  $CACHE/$1.zip" | sha256sum -c --status 2>/dev/null; then
    curl --retry 3 -fsSL -o "$CACHE/$1.zip" "https://tiiny-agent-store-public.tiiny.cloud/aibox-app/integrations/desktop-releases/$1/$2"
    echo "$1  $CACHE/$1.zip" | sha256sum -c --quiet
  fi
}
APPIMAGE_DRIVER_HASH=5817c3d23e4d8fcbf3f68ec9bd6f278812a4d1ee989387164f631a87715077c0
cache_provider_bundle "$APPIMAGE_DRIVER_HASH" learnharness-darwin-arm64-integration-v0.5.0.zip
cp "$CACHE/$APPIMAGE_DRIVER_HASH.zip" "$STAGE/linux/integrations/appimage/provider.zip"
# Hermes Desktop uses the publisher's YAML ownership and rollback code on Linux too.
HERMES_DRIVER_HASH=4c6c575d0847e84723e9036fd826cfa56b4da7160955db9ffe139b765562aec7
cache_provider_bundle "$HERMES_DRIVER_HASH" hermesagent-darwin-arm64-integration-v0.22.0.zip
"$STAGE/linux/7zz" x -y "-o$STAGE/linux/integrations/hermes" "$CACHE/$HERMES_DRIVER_HASH.zip" hermes-config.cjs vendor/js-yaml.cjs vendor/js-yaml-LICENSE >/dev/null
# The official service docs use Swagger UI 5.10.5. Serve its assets offline.
SWAGGER_TAR=$CACHE/swagger-ui-dist-5.10.5.tgz
SWAGGER_SHA256=b989a6cf86a2e4fe8e756ccce8c8bb90015950eeda2b9b2a54edec80cb126d13
if ! echo "$SWAGGER_SHA256  $SWAGGER_TAR" | sha256sum -c --status 2>/dev/null; then
  curl --retry 3 -fsSL -o "$SWAGGER_TAR" https://registry.npmjs.org/swagger-ui-dist/-/swagger-ui-dist-5.10.5.tgz
  echo "$SWAGGER_SHA256  $SWAGGER_TAR" | sha256sum -c --quiet
fi
mkdir -p "$STAGE/linux/swagger-ui"
tar -xzf "$SWAGGER_TAR" --strip-components=1 -C "$STAGE/linux/swagger-ui" \
  package/LICENSE package/NOTICE package/swagger-ui.css package/swagger-ui-bundle.js
go run "$ROOT/pack/payload.go" "$STAGE" "$ROOT/repackage/payload.zip"
(cd "$ROOT/repackage" && go build -trimpath -buildvcs=false -o "$ROOT/dist/tiinyos" .)
cp "$STAGE/linux/7zz-License.txt" "$ROOT/dist/"
(cd "$ROOT/dist" && sha256sum tiinyos 7zz-License.txt > SHA256SUMS)
ls -lh "$ROOT/dist/tiinyos"
