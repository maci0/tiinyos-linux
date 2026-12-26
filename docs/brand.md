# Brand

"Tiiny" has two i's: the computer and the box. Their dots merge into one bar of
light, on only while the two are connected.

| Asset | Use |
|---|---|
| [`icon.svg`](icon.svg), `.png`, `.ico`, `.icns` | Packages, app menu, favicon. Edit the SVG and re-export the others. |
| [`logo-light.svg`](logo-light.svg), [`logo-dark.svg`](logo-dark.svg) | Wordmark on light and dark backgrounds |

## Light

Amber means connected, on, active or selected. It MUST NOT be used for headings,
plain links, warnings or decoration.

| Token | Value | Use |
|---|---|---|
| `--snow` | `#eef4f7` | Page background; text on dark |
| `--ice` | `#cfdde6` | Quiet surfaces. Small text here uses ink |
| `--haze` | `#9dbccb` | Secondary text on dark |
| `--slate` | `#41687a` | Secondary text on snow (5.4:1) |
| `--ink` | `#0b2a38` | Text; dark surfaces |
| `--deep` | `#061a24` | Night, terminal |
| `--light` | `#ffb03a` | The light |
| `--light-core` | `#fff3dc` | Its center |
| `--ember` | `#a34c00` | The light as text on snow (5.3:1) |
| `--fault` | `#b3261e` | Failure |

Source: [`site/src/tokens.css`](../site/src/tokens.css).

## Type

[SUSE](https://github.com/SUSE/suse-font) and SUSE Mono (OFL, licenses in
`site/fonts/`). Mono is for commands, code, paths and endpoints; its 1 is redrawn
so `/v1` does not read as `/vl`. Screens inside the desktop use the system font
to match the app.

## Rules

- State "Unofficial port. Not affiliated with or endorsed by Tiiny AI." on the
  website and README.
- Do not use Tiiny's pixel wordmark, device photos or renders outside the app.
- The website's box is modeled in code after the real one, without the wordmark.
- Keep the mark's proportions and its single bar. The icon is always lit; inside
  an interface, light the bar only while connected.

## Regenerate pictures

```sh
rsvg-convert -w 512 docs/icon.svg -o docs/icon.png
TIINY_TEST_ASAR=/path/to/app.asar node pack/screenshots.js   # Agent Store
site/fonts/build.py 'SUSE[wght].ttf' 'SUSEMono[wght].ttf'    # web fonts
```

The hero scene draws the website posters, README banner and link preview. Run
these in `site/` with Chromium on a GPU, ffmpeg and ImageMagick:

```sh
bun film/render.ts posters
bun film/render.ts banner
bun film/render.ts preview
```

## Film

[`tiinyos-linux.mp4`](tiinyos-linux.mp4) is 1312 frames at 24 fps, 1920x804,
rendered with Blender Cycles. The amber rule applies: nothing in it is amber
before the plug seats. `site/film/film.sh` builds it, in this order:

```sh
site/film/film.sh assets   # 15 GB of sources, checked against pinned hashes and commits
site/film/film.sh score
site/film/film.sh frames   # hours; name a shot to render only that one
site/film/film.sh cut
```

- `scene/shots.py` holds the shots, `scene/grade.py` the exposure and on-screen
  text, `sound/score.py` the music. Cuts fall on beats at 90 BPM, 16 frames each,
  so a changed shot length moves the score too.
- The box is 142 x 80 x 22 mm with 10 mm corners, measured from the maker's
  product pictures.
- `shots.py` renders `desk` and `agents` on the CPU. Do not move `desk` to the
  GPU: on an RX 7900 XTX (Blender 5.3.1) it faulted three times, and each driver
  reset crashed other running programs. The cause is unknown.

| Source | License |
|---|---|
| [REMA v2](https://www.pgc.umn.edu/data/rema/) terrain, Polar Geospatial Center | CC BY 4.0: keep the credit on the website |
| [Poly Haven](https://polyhaven.com/) skies: Winter Lake 01, Qwantani Moonrise | CC0 |
| [VSCO 2 CE](https://github.com/sgossner/VSCO-2-CE), [VCSL](https://github.com/sgossner/VCSL) instruments | CC0 |
| [MuseScore General](https://ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General/) soundfont | MIT |
