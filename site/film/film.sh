#!/bin/sh
# Make the film, docs/tiinyos-linux.mp4, and its poster, site/img/film.webp.
#
#   film.sh assets            download the sources, about 15 GB, and compute terrain, cracks, crystal, aurora and textures
#   film.sh score             write the MIDI file and play it; effects missing from audio/effects are synthesized
#   film.sh frames [SHOT...]  render with Blender, by default every shot
#   film.sh cut               grade, title and encode
#   film.sh frames4k [SHOT...], film.sh cut4k   the same in 3840x1608, docs/tiinyos-linux-4k.mp4
#
# Needs Blender 5.3, uv, ffmpeg, git, curl, unzip, rsvg-convert and FluidSynth. Work goes to $TIINY_FILM,
# ~/.cache/tiiny-film by default. A frame that exists is not rendered again. One render at a time may use the GPU:
# each takes the lock on ~/.cache/gpu-render.lock.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
work=${TIINY_FILM:-$HOME/.cache/tiiny-film}
export TIINY_FILM="$work"
mkdir -p "$work/assets/hdri" "$work/assets/sky" "$work/assets/rock" "$work/assets/aurora" "$work/audio"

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

instruments() {
  audio=$work/audio
  mkdir -p "$audio/iowa/zip" "$audio/rooms" "$audio/sf" "$audio/sfzi"
  fetch https://ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General/MuseScore_General.sf2 \
    "$audio/sf/MuseScore_General.sf2" ee51d2c4b1525e70f19a45909c4fd7a2e26d91d115fa89dbf5a6bc413d8b9bf3
  library https://github.com/sgossner/VSCO-2-CE "$audio/vsco2" 52ceb8232052f43e60090dbdccc6eff7d0252ac2
  library https://github.com/sgossner/VCSL "$audio/vcsl" 7f9e4b50cf48d03092cbcb8091c77bc67cd81409
  library https://github.com/sfzinstruments/karoryfer.big-rusty-drums "$audio/sfzi/karoryfer.big-rusty-drums" \
    f07ce00df34a46b6b08375be56fe116cf15782bc
  library https://github.com/tplai/kbsim "$audio/keys" ba103f3b0afa9dab80447aa2e7e2ed80b6bd80e4
  halls=https://webfiles.york.ac.uk/OPENAIR/IRs
  fetch "$halls/jack-lyons-concert-hall-university-york/b-format/rir_jack_lyons_lp1_96k.wav" "$audio/rooms/jack-lyons-1.wav" \
    dd4b4b45a7466787fca4076e361b206334f1731c029254494b5254c2847750aa
  fetch "$halls/jack-lyons-concert-hall-university-york/b-format/rir_jack_lyons_lp3_96k.wav" "$audio/rooms/jack-lyons-3.wav" \
    4c07da968bf21f18f23fea040d127353111f85dd50add1210ea7b62e48783e89
  fetch "$halls/york-minster/stereo/minster1_000_ortf_48k.wav" "$audio/rooms/york-minster.wav" \
    2fbf0285a8d4bb083b32d052d2e0359e1bc59cc426ec93098ad4e322862afb63
  while read -r name sum path; do
    fetch "https://theremin.music.uiowa.edu/sound%20files/MIS%20Pitches%20-%202014/$path" "$audio/iowa/zip/$name.zip" "$sum"
    [ -d "$audio/iowa/$name" ] || unzip -qjn "$audio/iowa/zip/$name.zip" '*.aif' -x '__MACOSX/*' -d "$audio/iowa/$name"
  done <<LIST
horn b15b7a2457ab93440bca2f74fbb7c0def4399b9f95ac14471e29809c1decac7d Brass/Horn/Horn.ff.stereo.zip
tenortrombone ff4d3e6b36c549b456d1ddcb104fd1c6556b95b130a6515460c50a2c9d261291 Brass/Tenor%20Trombone/TenorTrombone.ff.stereo.zip
basstrombone 0c4dec77938cb84e52a07b11da245a8714f4f7ac4592bb843acd194370f86305 Brass/Bass%20Trombone/BassTrombone.ff.stereo.zip
tuba 7d468ac2d8375a429df23555c448bf7251972fe67ae38e04436a0aa72e6c774e Brass/Tuba/Tuba.ff.stereo.zip
trumpet 2a28c2db1130663997b4cfe174d16ddb0a748400164085b861c9b89af14662fe Brass/BbTrumpet/Trumpet.novib.ff.stereo.zip
trumpet-vib cdd26642ca12bff36ccb974c2bec7169c9e862f0025f96faabe80d415f66ffb1 Brass/BbTrumpet/Trumpet.vib.ff.stereo.zip
tamtam da5a4698155ba2dfa331424f13d3d51c13ecda090d8134c7c6d1333e7f493308 Percussion/Tamtams/Tamtams.ff.stereo.zip
crotale 196d83e730939b29cd3e7c2d8e4aab116d71310b981cf046874664da5f01fa2e Percussion/Crotales/Crotale.ff.stereo.zip
cymbal-rolls df12e41e263362c73d45f45fcbfa1ee26aa05dc0d3593df6a442b6edc4017134 Percussion/Cymbals/Suspended%20Cymbals/rolls/SusCym.rolls.ff.stereo.zip
violin-e 64db1c42c060380f13267300e5b1815aa80a6bf5f5903fcee9f39c3f4196e59c Strings/Violin/Violin.arco.ff.sulE.stereo.zip
violin-a 7c50248991d9c06bd16f1534dfdf447f6bb847ce3d97458148382990b05b367a Strings/Violin/Violin.arco.ff.sulA.stereo.zip
violin-d c55f91d558cba4a45f9e0b42f3ea357bae1f44e0314b0791b744f816e115010f Strings/Violin/Violin.arco.ff.sulD.stereo.zip
violin-g 33ac34c47f3f0e0fe91e4c1c29e62cd6a3ef4594595e4ee7ed257a5f9b96a729 Strings/Violin/Violin.arco.ff.sulG.stereo.zip
viola-c 5bc1565edd601b35e61acb2b16c8069a904dd56277e3219a2e72f337f548685a Strings/Viola/Viola.arco.ff.sulC.stereo.zip
viola-g 1c6324c87a0a514726bea871864f49eab54e9d395ad9e1dd6caf6e015e6ebe12 Strings/Viola/Viola.arco.ff.sulG.stereo.zip
cello-c ff73952e3dcc5a43246ecfebcdca6545c0390abb81f9f8d07eeb663a35c46bc6 Strings/Cello/Cello.arco.ff.sulC.stereo.zip
cello-g b5057cf7395398017fb76fc3757cdf8caf4b4a0e8a7a81c084b49e8afe01291d Strings/Cello/Cello.arco.ff.sulG.stereo.zip
cello-d a5f9125948ad8e915d8cb1ffee53b4aed8f905b3cb94db841a562e5f3c6df3f0 Strings/Cello/Cello.arco.ff.sulD.stereo.zip
cello-a f4380ebb0b869dd1531df783da8ced9182c4944ad2cd1eb006692fd6003ac21c Strings/Cello/Cello.arco.ff.sulA.stereo.zip
bass-e 424dbd7c09992b29bd6941f0d387d241c592b1ca0ddc99e097c91e2b07f37041 Strings/Double%20Bass/Bass.arco.ff.sulE.stereo.zip
bass-a 9cd7b5647f96cdbacc1087b3b6e7dfbd1302a951987db6cea56c3c704a86871b Strings/Double%20Bass/Bass.arco.ff.sulA.stereo.zip
LIST
}

assets() {
  rock=https://dl.polyhaven.org/file/ph-assets/Textures/jpg/8k/marble_cliff_05
  fetch "$rock/marble_cliff_05_diff_8k.jpg" "$work/assets/rock/marble_cliff_05_diff_8k.jpg" \
    58430f61ef5202e6039649ab28c5531ae6ced25b3bd33cce3e2601d7ab52baf2
  fetch "$rock/marble_cliff_05_disp_8k.jpg" "$work/assets/rock/marble_cliff_05_disp_8k.jpg" \
    c3488ea9a7f79018ec83d210ca8cfebbdf27ecf96fea2c872cd16cba17ec266d
  sky=https://svs.gsfc.nasa.gov/vis/a000000/a004800/a004851
  fetch "$sky/starmap_2020_16k.exr" "$work/assets/sky/starmap_2020_16k.exr" \
    19a1351f00c386a6e5eec4d67af96d5fc71edf6a1189941579b9498b52e7589a
  fetch "$sky/milkyway_2020_8k.exr" "$work/assets/sky/milkyway_2020_8k.exr" \
    361d1961647af073b3b3e4aea4fca85f15b3c9d915e0c8c4befb02520dadd10a
  instruments
  uv run -q "$here/scene/stars.py" "$work/assets/sky"
  uv run -q "$here/scene/dem.py" "$work/assets"
  uv run -q "$here/scene/terrain.py" "$work/assets"
  uv run -q "$here/scene/vein.py" "$work/assets"
  uv run -q "$here/scene/flake.py" "$work/assets/flake.npz"
  uv run -q "$here/scene/aurora.py" "$work/assets/aurora" 1359-1680
  uv run -q "$here/scene/fonts.py" "$work/assets/font"
  uv run -q "$here/scene/maps.py" "$work/assets/panel" "$work/assets/font/suse-medium.ttf"
  uv run -q "$here/scene/screens.py" "$work/assets/screen" "$work/assets/font"
  cp "$repo/docs/img/agent-store-dark.png" "$work/assets/screen/store.png"
}

score() {
  uv run -q "$here/sound/library.py" "$work/audio"
  uv run -q "$here/sound/score.py" "$here/timeline.json" "$work/audio/score.mid"
  uv run -q "$here/sound/play.py" "$work/audio" "$work/audio/score.mid" "$work/audio/score.wav"
}

blend() { # script arguments...
  script=$1
  shift
  # Blender looks for its Python along PATH, so the one installed beside it comes first.
  env -u PYTHONPATH -u PYTHONHOME PATH="$(dirname "$(command -v blender)"):$PATH" \
    blender -b --factory-startup --python-exit-code 1 -P "$here/scene/$script" -- "$@"
}

frames() {
  # The close shots take their surroundings from a picture of the basin.
  [ -e "$work/assets/hdri/basin.exr" ] || blend pano.py "$work/assets/hdri/basin.exr"
  [ $# -gt 0 ] || set -- wide crystal glide seat wake hero desk agents status launch flight climb join night
  for shot in "$@"; do
    blend shots.py "$shot" --percent "${percent:-100}" --out "${folder:-$work/frames}"
  done
}

frames4k() {
  percent=200 folder=$work/frames-4k
  frames "$@"
}

encode() { # pictures quality film
  ffmpeg -v error -y -framerate 24 -i "$1/%04d.png" -i "$work/audio/score.wav" -t 70 \
    -vf scale=out_color_matrix=bt709:out_range=tv,setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709 \
    -pix_fmt yuv420p -c:v libx264 -preset slow -tune film -crf "$2" \
    -c:a aac -b:a 192k -movflags +faststart "$3"
}

cut4k() {
  uv run -q "$here/scene/grade.py" "$work/cut-4k" 0-1679 --folder "$work/frames-4k" --jobs 3
  encode "$work/cut-4k" 25 "$repo/docs/tiinyos-linux-4k.mp4"
}

cut() {
  uv run -q "$here/scene/grade.py" "$work/cut" 0-1679
  encode "$work/cut" 25 "$repo/docs/tiinyos-linux.mp4"
  ffmpeg -v error -y -i "$work/cut/1250.png" -c:v libwebp -quality 82 "$repo/site/img/film.webp"
}

job=${1:-}
[ $# -eq 0 ] || shift
case "$job" in
  assets | score | frames | cut | frames4k | cut4k) "$job" "$@" ;;
  *) sed -n '2,12s/^# \{0,1\}//p' "$0" >&2; exit 2 ;;
esac
