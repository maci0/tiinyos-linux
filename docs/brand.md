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

[`tiinyos-linux.mp4`](tiinyos-linux.mp4) is 1680 frames at 24 fps, 1920x804,
rendered with Blender Cycles. The amber rule applies: nothing in it is amber
before the plug seats at frame 380. `site/film/film.sh` builds it, in this order:

```sh
site/film/film.sh assets   # 15 GB of sources, checked against pinned hashes and commits
site/film/film.sh score
site/film/film.sh frames   # hours; name a shot to render only that one
site/film/film.sh cut
```

- `timeline.json` holds the cuts and cues for the picture, the text and the
  score. Cuts fall on beats at 72 BPM, 20 frames each. Changing it means
  rendering the shot and playing the score again.
- `scene/far.py` holds the shots of the basin and `scene/close.py` those of the
  box. `scene/grade.py` sets exposure and on-screen text, `sound/score.py` the
  music.
- Nine sound effects are generated clips. They are in the film's mix but not in
  this repository; without them `score` plays synthesized ones.
- The box is 142 x 80 x 22 mm with 10 mm corners, measured from the maker's
  product pictures.
- The ice mark is 234 m tall in the scene and keeps the proportions of
  `icon.svg`.
- `kit.py` renders on a Radeon through HIP, or on a GeForce through OptiX if there
  is no Radeon. For HIP it turns hardware ray tracing (HIP RT) off and caps the
  size of the batches Cycles hands to the GPU. Keep both. Before, the driver
  reset the card nine times (RX 7900 XTX, Blender 5.3.1), which crashed other
  running programs: once with HIP RT off and no cap, twice with HIP RT on and the
  cap.

| Source | License |
|---|---|
| [REMA v2](https://www.pgc.umn.edu/data/rema/) terrain, Polar Geospatial Center | CC BY 4.0: keep the credit on the website |
| [Deep Star Maps 2020](https://svs.gsfc.nasa.gov/4851), NASA/Goddard Space Flight Center Scientific Visualization Studio | free to use with that credit |
| [Marble Cliff 05](https://polyhaven.com/a/marble_cliff_05), Poly Haven | CC0 |
| [VSCO 2 CE](https://github.com/sgossner/VSCO-2-CE), [VCSL](https://github.com/sgossner/VCSL), [Big Rusty Drums](https://github.com/sfzinstruments/karoryfer.big-rusty-drums) instruments | CC0 |
| [University of Iowa Musical Instrument Samples](https://theremin.music.uiowa.edu/MIS.html) | free for any project, without restrictions |
| [MuseScore General](https://ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General/) soundfont | MIT |
| OpenAIR room recordings, University of York: [York Minster](https://www.openair.hosted.york.ac.uk/?p=797) by Damian T. Murphy, [Jack Lyons Concert Hall](https://www.openair.hosted.york.ac.uk/?p=571) | CC BY 4.0: keep the credit on the website |
| [kbsim](https://github.com/tplai/kbsim) key sounds, Thomas Lai; only heard when the generated ones are missing | MIT |
