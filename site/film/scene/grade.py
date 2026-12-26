# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy", "openexr", "pillow", "scipy"]
# ///
"""Turn the linear EXR frames into the finished picture: glow, tone curve, words and grain.

grade.py OUT_DIR FRAME... writes one PNG per frame; `0-1311` names a range.
"""

import argparse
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
from scipy.ndimage import gaussian_filter, zoom

CACHE = Path(os.environ.get("TIINY_FILM", "~/.cache/tiiny-film")).expanduser()
REPO = Path(__file__).resolve().parents[3]
FONTS = CACHE / "assets/font"
SIZE, LAST = (1920, 804), 1311
Picture = NDArray[np.floating]
WEIGHTS = np.array([0.2126, 0.7152, 0.0722], np.float32)

# Exposure in stops for each shot, by its first frame.
STOPS = {0: 0.35, 128: 0.75, 224: 0.6, 320: 0.85, 384: 0.6, 448: 0.8, 512: 0.4, 608: 0.35, 768: 0.9, 896: 0.15, 1024: 0.6, 1088: 1.0}

MIXED = ((384, 512), (1024, 1088))
"""Shots of the lit box close up."""

SNOW, HAZE = (0.933, 0.957, 0.969), (0.70, 0.80, 0.86)
# first frame, last frame, left edge or None for centred, baseline, font, size, color, text
WORDS = (
    (30, 116, 110, 150, "suse-medium", 46, SNOW, "TiinyOS on Linux"),
    (650, 760, 110, 190, "suse-bold", 92, SNOW, "Plug your Tiiny"),
    (650, 760, 110, 288, "suse-bold", 92, SNOW, "into Linux."),
    (784, 888, 1080, 132, "suse-medium", 46, SNOW, "The TiinyOS desktop app"),
    (956, 1020, 110, 132, "suse-medium", 46, SNOW, "18 agents for Linux"),
    (1226, LAST, None, 284, "mono", 32, SNOW, "github.com/maci0/tiinyos-linux"),
    (1238, LAST, None, 334, "suse", 25, HAZE, "Unofficial port. Not affiliated with or endorsed by Tiiny AI."),
)
LOGO = (1214, LAST, 122, 600)
"""First frame, last frame, top edge and width of the wordmark."""


def read(frame: int, folder: Path) -> Picture:
    with OpenEXR.File(str(folder / f"{frame:04d}.exr")) as file:
        picture = np.nan_to_num(file.channels()["RGB"].pixels.astype(np.float32), posinf=60, neginf=0).clip(0, 60)
    return picture


def full(picture: Picture) -> Picture:
    """Shots that render smaller are enlarged after the tone curve, where bright edges cannot ring."""
    w, h = SIZE
    if picture.shape[:2] == (h, w):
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
    """Fades in over 14 frames and out over 10. Lines that run to the end stay."""
    into = np.clip((frame - first) / 14, 0, 1)
    out = 1.0 if last == LAST else np.clip((last - frame) / 10, 0, 1)
    t = float(min(into, out))
    return t * t * (3 - 2 * t)


def words(picture: Picture, frame: int) -> None:
    w = picture.shape[1]
    for first, last, left, base, font, size, color, text in WORDS:
        level = shown(frame, first, last)
        if level == 0:
            continue
        cover = written(font, size, text)
        x = (w - cover.shape[1]) // 2 if left is None else left - 4
        stamp(picture, cover, x, base - size * 2, color, level)
    first, last, top, width = LOGO
    level = shown(frame, first, last)
    if level > 0:
        mark = wordmark(width)
        stamp(picture, mark[..., 3], (w - width) // 2, top, mark[..., :3], level)


def stamp(picture: Picture, cover: Picture, x: int, y: int, color: object, level: float) -> None:
    """Lay ink over a soft shade of itself, so it reads on bright snow and aurora."""
    h, w = cover.shape
    pad = 60
    shade = gaussian_filter(np.pad(cover, pad), 16) * 0.75
    top, left = max(y - pad, 0), max(x - pad, 0)
    part = shade[top - (y - pad) :, left - (x - pad) :]
    area = picture[top : top + part.shape[0], left : left + part.shape[1]]
    area *= 1 - np.minimum(part[: area.shape[0], : area.shape[1]], 0.5)[..., None] * level
    spot = picture[y : y + h, x : x + w]
    alpha = cover[..., None] * level
    spot[:] = spot * (1 - alpha) + np.asarray(color, np.float32) * alpha


def small(picture: Picture, factor: int) -> Picture:
    h, w = (n // factor * factor for n in picture.shape[:2])
    return picture[:h, :w].reshape(h // factor, factor, w // factor, factor, 3).mean((1, 3))


def spread(picture: Picture, down: float, across: float) -> Picture:
    return gaussian_filter(picture, (down, across, 0), truncate=3)


def bloom(picture: Picture) -> Picture:
    """Light that scatters in the lens: three widths and a faint horizontal streak."""
    h, w, _ = picture.shape
    excess = np.maximum(picture - 0.9, 0)
    excess = excess / (1 + excess.max(-1, keepdims=True) * 0.10)
    out = np.zeros_like(picture)
    unit = w / 1920
    for factor, width, gain in ((2, 5.0, 0.16), (4, 20.0, 0.12), (8, 75.0, 0.10)):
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
    first = max(k for k in STOPS if k <= frame)
    picture *= 2.0 ** STOPS[first]
    picture += bloom(picture)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    away = ((x / w - 0.5) / 0.5) ** 2 + 0.55 * ((y / h - 0.5) / 0.5) ** 2
    picture *= (1 - 0.30 * np.clip(away / 1.55, 0, 1) ** 1.4)[..., None]
    toned = tone(picture)
    if any(start <= frame < end for start, end in MIXED):
        # Amber light on blue snow averages to green. Hold green near the mean of the other two, except in the amber itself.
        red, green, blue = np.moveaxis(toned, -1, 0)
        cool = np.clip((blue / np.maximum(red, 1e-6) - 0.45) / 0.3, 0, 1)
        toned[..., 1] = green - cool * np.maximum(green - 0.51 * (red + blue), 0)
    out = full(encode(toned))
    words(out, frame)
    # Fade in from black, and out to it at the end.
    out *= min(1.0, (frame + 1) / 14, max(LAST - frame, 0) / 16)
    h, w, _ = out.shape
    rng = np.random.default_rng(frame)
    grain = gaussian_filter(rng.normal(size=(h, w)).astype(np.float32), 0.6)
    light = (out * WEIGHTS).sum(-1)
    out += (grain * 0.017 * (0.35 + 2.2 * light * (1 - light)))[..., None]
    return out.clip(0, 1)


def make(task: tuple[int, Path, Path]) -> int:
    frame, folder, out = task
    picture = finish(frame, folder)
    Image.fromarray((picture * 255 + 0.5).astype(np.uint8)).save(out / f"{frame:04d}.png", compress_level=1)
    return frame


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("frames", nargs="+", help="numbers and ranges such as 0-1311")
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
