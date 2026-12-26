#!/bin/sh
# Make the film, docs/tiinyos-linux.mp4, and its poster, site/img/film.webp.
#
#   film.sh assets            download the sources, about 15 GB, and draw the textures
#   film.sh score             write the MIDI file and play it
#   film.sh frames [SHOT...]  render with Blender, by default every shot
#   film.sh cut               grade, title and encode
#
# Needs Blender 5.3, uv, ffmpeg, git, curl, rsvg-convert, FluidSynth and libsfizz. Work goes to $TIINY_FILM,
# ~/.cache/tiiny-film by default. A frame that exists is not rendered again.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
work=${TIINY_FILM:-$HOME/.cache/tiiny-film}
export TIINY_FILM="$work"
mkdir -p "$work/assets/hdri" "$work/audio/sf"

fetch() { # url file sha256
  [ -e "$2" ] || { curl -fsSL -A film-assets/1.0 -o "$2.part" "$1" && mv "$2.part" "$2"; }
  echo "$3  $2" | sha256sum --check --quiet
}

library() { # url directory commit
  [ -d "$2" ] || git init -q "$2"
  [ "$(git -C "$2" rev-parse -q --verify HEAD || true)" = "$3" ] || {
    git -C "$2" fetch -q --depth 1 "$1" "$3"
    git -C "$2" checkout -q --detach FETCH_HEAD
  }
}

assets() {
  sky=https://dl.polyhaven.org/file/ph-assets/HDRIs/exr/4k
  fetch "$sky/winter_lake_01_4k.exr" "$work/assets/hdri/winter_lake_01_4k.exr" \
    1053350d0d0bd6b188524a4c3dd165d584cfcdf36a857f97efdbb4f0f7eb2e1c
  fetch "$sky/qwantani_moonrise_puresky_4k.exr" "$work/assets/hdri/qwantani_moonrise_puresky_4k.exr" \
    285c39dd8556bd1b66db8f3a7b170891619de4e870252bd790e4f99b6fd4a3eb
  fetch https://ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General/MuseScore_General.sf2 \
    "$work/audio/sf/MuseScore_General.sf2" ee51d2c4b1525e70f19a45909c4fd7a2e26d91d115fa89dbf5a6bc413d8b9bf3
  library https://github.com/sgossner/VSCO-2-CE "$work/audio/vsco2" 52ceb8232052f43e60090dbdccc6eff7d0252ac2
  library https://github.com/sgossner/VCSL "$work/audio/vcsl" 7f9e4b50cf48d03092cbcb8091c77bc67cd81409
  uv run -q "$here/scene/dem.py" "$work/assets"
  uv run -q "$here/scene/fonts.py" "$work/assets/font"
  uv run -q "$here/scene/maps.py" "$work/assets/panel" "$work/assets/font/suse-medium.ttf"
  uv run -q "$here/scene/screens.py" "$work/assets/screen" "$work/assets/font"
}

score() {
  uv run -q "$here/sound/instruments.py" "$work/audio"
  uv run -q "$here/sound/score.py" "$work/audio/score.mid" "$work/audio/sfz/peaks.json"
  uv run -q "$here/sound/play.py" "$work/audio" "$work/audio/score.mid" "$work/audio/score.wav"
}

frames() {
  [ $# -gt 0 ] || set -- wide crystal glide seat wake hero flight mark desk agents status night
  # Blender looks for its Python along PATH, so the one installed beside it comes first.
  PATH="$(dirname "$(command -v blender)"):$PATH"
  for shot in "$@"; do
    env -u PYTHONPATH -u PYTHONHOME blender -b --factory-startup --python-exit-code 1 -P "$here/scene/shots.py" -- "$shot"
  done
}

cut() {
  uv run -q "$here/scene/grade.py" "$work/cut" 0-1311
  ffmpeg -v error -y -framerate 24 -i "$work/cut/%04d.png" -i "$work/audio/score.wav" -t 54.6667 \
    -vf scale=out_color_matrix=bt709:out_range=tv -pix_fmt yuv420p \
    -colorspace bt709 -color_primaries bt709 -color_trc bt709 -c:v libx264 -preset slow -tune film -crf 21 \
    -c:a aac -b:a 192k -movflags +faststart "$repo/docs/tiinyos-linux.mp4"
  ffmpeg -v error -y -i "$work/cut/0545.png" -c:v libwebp -quality 82 "$repo/site/img/film.webp"
}

job=${1:-}
[ $# -eq 0 ] || shift
case "$job" in
  assets | score | frames | cut) "$job" "$@" ;;
  *) sed -n '2,11s/^# \{0,1\}//p' "$0" >&2; exit 2 ;;
esac
