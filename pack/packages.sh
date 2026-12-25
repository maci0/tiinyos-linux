#!/bin/sh
# Package the checked launcher without redistributing the vendor desktop.
set -eu
cd "$(dirname "$0")/.."
umask 022
export LC_ALL=C
version=$(dist/tiinyos version | awk '{print $2}')
case "$version" in ''|*[!0-9.]*) exit 1 ;; esac
epoch=$(git log -1 --format=%ct)
mkdir -p .scratch
work=$(mktemp -d "$PWD/.scratch/packages.XXXXXXXX")
trap 'rm -r "$work"' EXIT
out="$PWD/dist"
root="$work/root"
install -Dm755 dist/tiinyos "$root/usr/bin/tiinyos"
install -Dm644 docs/icon.png "$root/usr/share/icons/hicolor/512x512/apps/tiinyos.png"
for file in LICENSE dist/7zz-License.txt; do
  install -Dm644 "$file" "$root/usr/share/licenses/tiinyos/${file##*/}"
done
desktop="$root/usr/share/applications/tiinyos.desktop"
mkdir -p "$(dirname "$desktop")"
cat > "$desktop" <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=TiinyOS
GenericName=AI Chat and Model Manager
Comment=Chat, models and agents on your Tiiny box, over USB or Wi-Fi
Keywords=Tiiny Pocket;LLM;local AI;assistant;agents;models;NPU;
Exec=tiinyos %u
Icon=tiinyos
Categories=Utility;
MimeType=x-scheme-handler/tiinyai;
StartupWMClass=tiinyos
DESKTOP
desktop-file-validate "$desktop"
for shell in bash zsh fish; do
  case $shell in
    bash) dest=bash-completion/completions/tiinyos ;;
    zsh) dest=zsh/site-functions/_tiinyos ;;
    fish) dest=fish/vendor_completions.d/tiinyos.fish ;;
  esac
  mkdir -p "$root/usr/share/${dest%/*}"
  dist/tiinyos completion "$shell" > "$root/usr/share/$dest"
done
archive() {
  tar --sort=name --owner=0 --group=0 --numeric-owner --mtime="@$epoch" "$@"
}
deb=tiinyos_${version}_amd64.deb
arch=tiinyos-$version-1-x86_64.pkg.tar.zst
image=TiinyOS-$version-x86_64.AppImage
cat > "$work/control" <<CONTROL
Package: tiinyos
Version: $version
Architecture: amd64
Maintainer: TiinyOS Linux <maci0@users.noreply.github.com>
Depends: ca-certificates, coreutils, curl, util-linux
Section: utils
Priority: optional
Homepage: https://github.com/maci0/tiinyos-linux
Description: unofficial launcher for the TiinyOS desktop app
 Runs Tiiny's official desktop app on x86-64 Linux and connects it to a Tiiny
 box over USB or Wi-Fi. The app covers chat, models and agents.
 .
 The first start downloads TiinyOS from Tiiny and Electron from GitHub into
 ~/.local/share/tiinyos. This package contains neither.
 .
 Not affiliated with or endorsed by Tiiny AI.
CONTROL
printf '2.0\n' > "$work/debian-binary"
archive -C "$work" -czf "$work/control.tar.gz" ./control
archive -C "$root" -czf "$work/data.tar.gz" ./usr
(cd "$work" && ar rcD "$out/$deb.tmp" debian-binary control.tar.gz data.tar.gz)
mv "$out/$deb.tmp" "$out/$deb"
cat > "$work/.PKGINFO" <<PKG
pkgname = tiinyos
pkgbase = tiinyos
pkgver = $version-1
pkgdesc = Unofficial launcher for TiinyOS, the desktop app for a Tiiny box over USB or Wi-Fi
url = https://github.com/maci0/tiinyos-linux
arch = x86_64
license = MIT
builddate = $epoch
size = $(du -sb "$root" | cut -f1)
depend = ca-certificates
depend = coreutils
depend = curl
depend = util-linux
PKG
archive --zstd -cf "$out/$arch" -C "$work" .PKGINFO -C "$root" usr
runtime="$work/runtime"
curl -fsSL --retry 3 -H 'Accept: application/octet-stream' \
  https://api.github.com/repos/AppImage/type2-runtime/releases/assets/657374641 -o "$runtime" ||
  curl -fsSL --retry 3 https://github.com/AppImage/type2-runtime/releases/download/continuous/runtime-x86_64 -o "$runtime"
echo "617aa77314d57c8b8e4fae9c3f0b35af7b30d5529cb69e98f64f92510ed98a46  $runtime" | sha256sum -c -
cp "$desktop" "$root/"
cp docs/icon.png "$root/tiinyos.png"
ln -s tiinyos.png "$root/.DirIcon"
cat > "$root/AppRun" <<'RUN'
#!/bin/sh
export TIINY_APPIMAGE_PATH="$APPIMAGE"
exec "$APPDIR/usr/bin/tiinyos" "$@"
RUN
chmod 755 "$root/AppRun"
mksquashfs "$root" "$work/fs" -noappend -all-root -no-progress -quiet -all-time "$epoch" -mkfs-time "$epoch"
cat "$runtime" "$work/fs" > "$work/image"
install -m755 "$work/image" "$out/$image"
mkdir "$work/deb" "$work/arch" "$work/home"
export HOME="$work/home"
ar p "$out/$deb" data.tar.gz | tar xz -C "$work/deb"
tar --zstd -xf "$out/$arch" -C "$work/arch"
for format in arch deb; do
  cmp "$out/tiinyos" "$work/$format/usr/bin/tiinyos"
  test "$("$work/$format/usr/bin/tiinyos" version)" = "tiinyos $version"
done
test "$("$out/$image" --appimage-extract-and-run version)" = "tiinyos $version"
(cd dist && sha256sum tiinyos 7zz-License.txt "$deb" "$arch" "$image" > SHA256SUMS)
curl -fsSL --retry 3 https://github.com/anchore/syft/releases/download/v1.57.2/syft_1.57.2_linux_amd64.tar.gz -o "$work/syft.tar.gz"
echo "ad92bd3ec1b94a3df01d4d0aec199afa9c42b72e86da436ff5f837914d32706b  $work/syft.tar.gz" | sha256sum -c -
tar -C "$work" -xzf "$work/syft.tar.gz" syft
SYFT_CHECK_FOR_APP_UPDATE=false "$work/syft" scan dir:.scratch/pack-stage --source-name tiinyos --source-version "$version" -o spdx-json=dist/payload.spdx.json
(cd dist && sha256sum payload.spdx.json >> SHA256SUMS && sha256sum -c SHA256SUMS)
