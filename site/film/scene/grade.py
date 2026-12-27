# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy", "openexr", "pillow", "scipy"]
# ///
"""Turn the linear EXR frames into the finished picture: glow, tone curve, words and grain.

grade.py OUT_DIR FRAME... writes one PNG per frame; `0-1679` names a range. Frames rendered at 200 percent come out in 4K.
"""

import argparse
import json
import os
import subprocess
from concurrent.futures import ProcessPoolExecutor
from functools import cache
from io import BytesIO
from pathlib import Path

import numpy as np
import OpenEXR
from numpy.typing import NDArray
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import gaussian_filter, median_filter, zoom

CACHE = Path(os.environ.get("TIINY_FILM", "~/.cache/tiiny-film")).expanduser()
REPO = Path(__file__).resolve().parents[3]
FONTS = CACHE / "assets/font"
TIMELINE = json.loads((Path(__file__).resolve().parents[1] / "timeline.json").read_text())
SHOTS, MARK = TIMELINE["shots"], TIMELINE["marks"]
SIZE, LAST = (1920, 804), TIMELINE["frames"] - 1
Picture = NDArray[np.floating]
WEIGHTS = np.array([0.2126, 0.7152, 0.0722], np.float32)

# Exposure in stops.
STOPS = {
    "wide": 0.4,
    "crystal": 0.9,
    "glide": 0.9,
    "seat": 0.9,
    "wake": 0.6,
    "hero": 0.6,
    "desk": 0.6,
    "agents": 0.6,
    "status": 0.4,
    "launch": 0.3,
    "flight": 0.1,
    "climb": 0.0,
    "join": 0.0,
    "night": 0.0,
}
MIXED = ("wake", "hero", "desk", "agents", "launch", "climb", "join", "night")
"""Shots where amber light falls on blue snow and ice."""

SNOW, HAZE = (0.933, 0.957, 0.969), (0.76, 0.85, 0.90)
# first frame, the cut it leaves with, left edge or None for centred, baseline, font, size, color, text
WORDS = (
    (28, SHOTS["wide"][1], 110, 150, "suse-medium", 46, SNOW, "TiinyOS on Linux"),
    (MARK["logo"] + 14, LAST, None, 240, "mono", 38, SNOW, "github.com/maci0/tiinyos-linux"),
    (MARK["logo"] + 26, LAST, None, 298, "suse", 32, HAZE, "Unofficial port. Not affiliated with or endorsed by Tiiny AI."),
)
LOGO = (MARK["logo"], LAST, 74, 600)
"""First frame, last frame, top edge and width of the wordmark."""


GRAIN = 0.742
"""How strong the grain is at 1920 wide, as a standard deviation."""


def read(frame: int, folder: Path) -> Picture:
    with OpenEXR.File(str(folder / f"{frame:04d}.exr")) as file:
        picture = np.nan_to_num(file.channels()["RGB"].pixels.astype(np.float32), posinf=60, neginf=0).clip(0, 60)
    return picture


def full(picture: Picture) -> Picture:
    """Shots that render smaller are enlarged after the tone curve, where bright edges cannot ring."""
    w, h = SIZE
    if picture.shape[1] >= w:
        return picture
    bands = [Image.fromarray(picture[..., c]).resize((w, h), Image.Resampling.LANCZOS) for c in range(3)]
    return np.stack([np.asarray(b) for b in bands], -1).clip(0, 1)


@cache
def written(font: str, size: int, text: str) -> Picture:
    """Coverage of one line on a full frame, starting at x = 0 with its baseline at size * 2."""
    face = ImageFont.truetype(str(FONTS / f"{font}.ttf"), size)
    image = Image.new("L", (round(face.getlength(text)) + 8, size * 3), 0)
    ImageDraw.Draw(image).text((4, size * 2), text, font=face, fill=255, anchor="ls")
    return np.asarray(image, np.float32) / 255


@cache
def wordmark(width: int) -> Picture:
    done = subprocess.run(["rsvg-convert", "-w", str(width), str(REPO / "docs/logo-dark.svg")], check=True, capture_output=True, timeout=20)
    return np.asarray(Image.open(BytesIO(done.stdout)).convert("RGBA"), np.float32) / 255


def shown(frame: int, first: int, last: int) -> float:
    """Fades in over 14 frames, stays, and leaves with the cut at `last`."""
    t = float(np.clip((frame - first) / 14, 0, 1)) if frame < last or last == LAST else 0.0
    return t * t * (3 - 2 * t)


def words(picture: Picture, frame: int) -> None:
    h, w = picture.shape[:2]
    # The sizes above are for a picture 1920 wide.
    unit = w // SIZE[0]
    first, last, top, width = LOGO[0], LOGO[1], LOGO[2] * unit, LOGO[3] * unit
    level = shown(frame, first, last)
    if level > 0:
        # The sky dims behind the last card, so the aurora does not run through the letters.
        y, x = np.mgrid[0:h, 0:w].astype(np.float32)
        away = ((x - w / 2) / (560 * unit)) ** 2 + ((y - top - 105 * unit) / (185 * unit)) ** 2
        behind = level * np.exp(-(away**1.4))
        picture *= (1 - 0.46 * behind)[..., None]
        # The brightest rays give way most, or the thin letters on the right would lie on a lighter ground than those on the left.
        light = (picture * WEIGHTS).sum(-1)
        picture *= (1 - 0.75 * behind * np.maximum(light - 0.13, 0) / np.maximum(light, 1e-6))[..., None]
        mark = wordmark(width)
        stamp(picture, mark[..., 3], (w - width) // 2, top, mark[..., :3], level)
    for first, last, left, base, font, size, color, text in WORDS:
        level = shown(frame, first, last)
        if level == 0:
            continue
        cover = written(font, size * unit, text)
        x = (w - cover.shape[1]) // 2 if left is None else left * unit - 4
        stamp(picture, cover, x, (base - size * 2) * unit, color, level)


def stamp(picture: Picture, cover: Picture, x: int, y: int, color: object, level: float) -> None:
    """Lay ink over a soft shade of itself, so it reads on bright snow and aurora."""
    h, w = cover.shape
    unit = picture.shape[1] // SIZE[0]
    pad = 60 * unit
    shade = gaussian_filter(np.pad(cover, pad), 16 * unit) * 0.75
    top, left = max(y - pad, 0), max(x - pad, 0)
    part = shade[top - (y - pad) :, left - (x - pad) :]
    area = picture[top : top + part.shape[0], left : left + part.shape[1]]
    part = part[: area.shape[0], : area.shape[1], None]
    # A star between two letters would read as a full stop.
    area += (np.minimum(area, median_filter(area, (12 * unit + 1, 12 * unit + 1, 1))) - area) * np.minimum(part * 4, 1) * level
    area *= 1 - np.minimum(part, 0.5) * level
    spot = picture[y : y + h, x : x + w]
    alpha = cover[..., None] * level
    spot[:] = spot * (1 - alpha) + np.asarray(color, np.float32) * alpha


def small(picture: Picture, factor: int) -> Picture:
    h, w = (n // factor * factor for n in picture.shape[:2])
    return picture[:h, :w].reshape(h // factor, factor, w // factor, factor, 3).mean((1, 3))


def spread(picture: Picture, down: float, across: float) -> Picture:
    return gaussian_filter(picture, (down, across, 0), truncate=3)


def bloom(picture: Picture) -> Picture:
    """Light that scatters in the lens: four widths and a faint horizontal streak."""
    h, w, _ = picture.shape
    excess = np.maximum(picture - 0.9, 0)
    excess = excess / (1 + excess.max(-1, keepdims=True) * 0.10)
    out = np.zeros_like(picture)
    unit = w / 1920
    for factor, width, gain in ((1, 1.3, 0.20), (2, 5.0, 0.16), (4, 20.0, 0.12), (8, 75.0, 0.10)):
        soft = spread(small(excess, factor), width * unit / factor, width * unit / factor)
        out += gain * grow(soft, h, w)
    streak = spread(small(excess, 4), 3.5 * unit, 95.0 * unit)
    return out + 0.045 * grow(streak, h, w) * np.array([1.0, 0.86, 0.72], np.float32)


def grow(picture: Picture, h: int, w: int) -> Picture:
    out = zoom(picture, (h / picture.shape[0], w / picture.shape[1], 1), order=1, grid_mode=True, mode="nearest")
    return out[:h, :w]


def curve(x: Picture) -> Picture:
    """Hable's filmic curve with white at 7."""
    a, b, c, d, e, f = 0.22, 0.30, 0.10, 0.20, 0.01, 0.30

    def bend(v: Picture) -> Picture:
        return (v * (a * v + c * b) + d * e) / (v * (a * v + b) + d * f) - e / f

    return bend(x * 1.9) / bend(np.array(7.0 * 1.9, np.float32))


def tone(picture: Picture) -> Picture:
    """Per-channel bending bleaches the amber, so most of the hue is kept from the unbent colour."""
    peak = picture.max(-1, keepdims=True)
    split = curve(picture)
    held = picture / np.maximum(peak, 1e-6) * curve(peak)
    white = np.clip((peak - 1.4) / 9, 0, 1) ** 1.2
    out = held * (1 - white) + white * curve(peak)
    out = 0.68 * out + 0.32 * split
    light = (out * WEIGHTS).sum(-1, keepdims=True)
    # Shadows lean to the brand's deep teal, and colour is lifted a little.
    out = light + (out - light) * 1.14
    shade = np.exp(-light * 9)
    return (out * (1 - 0.10 * shade) + shade * np.array([0.0006, 0.0024, 0.0036], np.float32)).clip(0, 1)


def encode(linear: Picture) -> Picture:
    return np.where(linear <= 0.0031308, linear * 12.92, 1.055 * np.maximum(linear, 1e-8) ** (1 / 2.4) - 0.055)


def finish(frame: int, folder: Path) -> Picture:
    picture = read(frame, folder)
    h, w, _ = picture.shape
    shot = next(name for name, (first, last) in SHOTS.items() if first <= frame < last)
    picture *= 2.0 ** STOPS[shot]
    picture += bloom(picture)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    away = ((x / w - 0.5) / 0.5) ** 2 + 0.55 * ((y / h - 0.5) / 0.5) ** 2
    picture *= (1 - 0.30 * np.clip(away / 1.55, 0, 1) ** 1.4)[..., None]
    if shot == "crystal":
        # The lid's edge shines out of focus in the lower left corner, brighter than the crystal.
        corner = np.clip(1.25 - np.hypot(x / w, (h - y) / w) / 0.20, 0, 1)
        picture *= (1 - 0.48 * corner * corner * (3 - 2 * corner))[..., None]
    if shot in ("desk", "agents"):
        # A flag at the left edge, where bare snow would be the brightest thing in the picture.
        side = np.clip(1 - x / w / 0.24, 0, 1)
        picture *= (1 - 0.42 * side * side * (3 - 2 * side))[..., None]
    toned = tone(picture)
    if shot in MIXED:
        # Amber light on blue snow averages to green. Hold green near the mean of the other two. Dim amber leans to red, or it looks like mustard.
        red, green, blue = np.moveaxis(toned, -1, 0)
        cool = np.clip((blue / np.maximum(red, 1e-6) - 0.45) / 0.3, 0, 1)
        light = (toned * WEIGHTS).sum(-1)
        share = 0.47 - 0.12 * (1 - cool) * np.clip((0.44 - light) / 0.30, 0, 1)
        cool = np.maximum(cool, np.clip((0.60 - light) / 0.2, 0, 1))
        # Aurora is green in its own right and holds almost no red.
        cool *= np.clip((red / np.maximum(green, 1e-6) - 0.45) / 0.25, 0, 1)
        toned[..., 1] = green - cool * np.maximum(green - share * red - 0.55 * blue, 0)
    out = full(encode(toned))
    words(out, frame)
    # Fade in from black, and out to it at the end.
    out *= min(1.0, (frame + 1) / 14, max(LAST - frame, 0) / 28)
    h, w, _ = out.shape
    rng = np.random.default_rng(frame)
    # In 4K the grain is as large in the picture and as strong.
    unit = w // SIZE[0]
    grain = gaussian_filter(rng.normal(size=(h, w)).astype(np.float32), 0.45 * unit)
    if unit > 1:
        grain *= GRAIN / grain.std()
    light = (out * WEIGHTS).sum(-1)
    out += (grain * 0.009 * (0.35 + 2.2 * light * (1 - light)))[..., None]
    return out.clip(0, 1)


def make(task: tuple[int, Path, Path]) -> int:
    frame, folder, out = task
    picture = finish(frame, folder)
    Image.fromarray((picture * 255 + 0.5).astype(np.uint8)).save(out / f"{frame:04d}.png", compress_level=1)
    return frame


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("frames", nargs="+", help="numbers and ranges such as 0-1679")
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--folder", type=Path, default=CACHE / "frames")
    options = parser.parse_args()
    options.out.mkdir(parents=True, exist_ok=True)
    frames = [f for part in options.frames for f in range(int(part.split("-")[0]), int(part.split("-")[-1]) + 1)]
    missing = [f for f in frames if not (options.folder / f"{f:04d}.exr").exists()]
    if missing:
        raise SystemExit(f"{len(missing)} frames are not rendered yet, the first is {missing[0]}")
    with ProcessPoolExecutor(options.jobs) as pool:
        for done in pool.map(make, [(f, options.folder, options.out) for f in frames]):
            print(done, flush=True)
