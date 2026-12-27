# /// script
# requires-python = ">=3.12"
# dependencies = ["numba", "numpy", "pillow", "scipy"]
# ///
"""Draw the box's front panel: maps.py OUT_DIR FONT.ttf

Writes panel_print.png (hatching and the button's label), panel_height.png (relief under the glass,
16 bit), panel_line.png (the channels between the raised fields), panel_deep.png (how far inside a channel a
point lies), panel_halo.png (light from the channels that spreads in the glass) and panel_path.png (how far light
travels along the channels from the button, 65535 at 40 cm). Coordinates were measured off
the manufacturer's product pictures, in millimetres from the port end and the button's long edge.
The maker's wordmark is left out.
"""

import sys
from pathlib import Path

import numpy as np
from numba import njit
from numpy.typing import NDArray
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import distance_transform_edt, gaussian_filter

Field = NDArray[np.floating]

LENGTH, WIDTH = 142.0, 80.0
PIXELS = 8192
SCALE = PIXELS / LENGTH
SIZE = (PIXELS, round(WIDTH * SCALE))

FIELDS = (
    ((7.6, 23.2), (10.0, 23.2), (13.6, 25.3), (33.4, 25.0), (35.5, 27.0), (35.5, 72.7), (11.6, 72.7), (9.8, 70.2), (7.6, 69.5)),
    ((38.3, 7.6), (68.7, 7.6), (69.4, 10.4), (38.2, 41.2), (36.9, 40.2), (36.9, 24.8), (40.1, 17.5), (40.1, 13.3), (38.3, 9.4)),
    ((90.9, 7.6), (119.5, 7.6), (119.5, 55.9), (103.7, 72.7), (37.1, 72.7), (37.1, 43.7), (69.6, 11.6), (85.7, 11.6)),
    ((121.2, 7.6), (124.2, 7.6), (134.4, 17.5), (134.4, 41.7), (122.1, 54.0), (121.2, 53.5)),
    ((134.4, 45.0), (134.4, 60.6), (123.1, 73.4), (106.5, 73.4), (107.0, 72.1), (133.5, 45.0)),
)
SCREWS = ((135.1, 6.8, 1.5), (135.1, 73.4, 1.5), (6.6, 73.6, 1.5), (33.7, 26.5, 0.85), (117.7, 9.2, 0.85), (38.6, 71.0, 0.85))
TICKS = (((130.9, 11.2), (133.0, 9.1)), ((131.0, 69.0), (133.0, 71.0)))
HATCH_PITCH, HATCH_HALF = 2.15, 0.29


def canvas() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("L", SIZE, 0)
    return image, ImageDraw.Draw(image)


def array(image: Image.Image) -> Field:
    return np.asarray(image, np.float32) / 255


def blur(value: Field, millimetres: float) -> Field:
    """Gaussian blur; wide ones run on a quarter-size copy."""
    sigma = millimetres * SCALE
    if sigma < 12:
        return gaussian_filter(value, sigma)
    small = Image.fromarray(value).resize((SIZE[0] // 4, SIZE[1] // 4), Image.Resampling.BOX)
    small = Image.fromarray(gaussian_filter(np.asarray(small), sigma / 4))
    return np.asarray(small.resize(SIZE, Image.Resampling.BICUBIC))


def disc(draw: ImageDraw.ImageDraw, x: float, y: float, radius: float, fill: int) -> None:
    draw.ellipse([(c + s * radius) * SCALE for s in (-1, 1) for c in (x, y)], fill=fill)


def save(name: str, value: Field, deep: bool = False) -> None:
    top = 65535 if deep else 255
    Image.fromarray((np.clip(value, 0, 1) * top + 0.5).astype(np.uint16 if deep else np.uint8)).save(OUT / name)


@njit
def spread(open_: NDArray[np.bool_], away: Field) -> None:
    """Shortest way through the open cells, by sweeping until nothing gets shorter."""
    rows, columns = away.shape
    changed = True
    while changed:
        changed = False
        for turn in range(4):
            for n in range(1, rows - 1):
                i = n if turn & 1 else rows - 1 - n
                for m in range(1, columns - 1):
                    j = m if turn & 2 else columns - 1 - m
                    if not open_[i, j]:
                        continue
                    best = away[i, j]
                    for a in (-1, 0, 1):
                        for b in (-1, 0, 1):
                            best = min(best, away[i + a, j + b] + (a * a + b * b) ** 0.5)
                    if best < away[i, j] - 1e-4:
                        away[i, j], changed = best, True


OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)

image, draw = canvas()
for outline in FIELDS:
    draw.polygon([(x * SCALE, y * SCALE) for x, y in outline], fill=255)
# Blurring and cutting again at half height rounds the corners.
fields = np.clip((blur(array(image), 0.65) - 0.5) * 60 + 0.5, 0, 1)
frame = np.clip(blur(fields, 1.1) * 14 - 0.6, 0, 1)
channel = frame * (1 - fields)
height = 0.30 + 0.45 * blur(fields, 0.10) + 0.45 * (1 - blur(frame, 0.12))

image, draw = canvas()
for x, y, radius in SCREWS:
    disc(draw, x, y, radius, 255)
    disc(draw, x, y, radius * 0.72, 90)
for a, b in TICKS:
    draw.line([a[0] * SCALE, a[1] * SCALE, b[0] * SCALE, b[1] * SCALE], fill=255, width=round(0.7 * SCALE))
height += 0.22 * blur(array(image), 0.05)

image, draw = canvas()
for i in range(35):
    total = (1062 + 22.7 * i) / 10.563
    # Each stripe runs along x + y = total inside the printed block.
    low, high = max(39.6, total - 69.9), min(116.2, total - 46.4)
    if high - low < 1:
        continue
    ends = [(low, total - low), (high, total - high)]
    draw.line([c * SCALE for point in ends for c in point], fill=255, width=round(2 * HATCH_HALF * SCALE))
    for x, y in ends:
        disc(draw, x, y, HATCH_HALF, 255)
label = Image.new("L", (round(20 * SCALE), round(3 * SCALE)), 0)
pen = ImageDraw.Draw(label)
font = ImageFont.truetype(sys.argv[2], round(1.55 * SCALE))
pen.text((0, label.height / 2), "MIC", fill=150, font=font, anchor="lm")
pen.text((label.width, label.height / 2), "POWER", fill=150, font=font, anchor="rm")
for i in range(7):
    x = (4.4 + i * 1.25) * SCALE
    pen.line([x, 2.05 * SCALE, x + 0.75 * SCALE, 0.95 * SCALE], fill=150, width=round(0.12 * SCALE))
image.paste(label.rotate(180), (round(12.2 * SCALE), round(2.8 * SCALE)))
printed = gaussian_filter(array(image), 1.0)

save("panel_print.png", printed)
save("panel_line.png", blur(channel, 0.10))
# How far inside the channel a point lies, full at 0.9 mm from its edge.
half = np.asarray(Image.fromarray(channel.astype(np.float32)).resize((SIZE[0] // 2, SIZE[1] // 2), Image.Resampling.BOX))
save("panel_deep.png", gaussian_filter(np.minimum(distance_transform_edt(half > 0.5).astype(np.float32) / (0.9 * SCALE / 2), 1), 2.0), deep=True)
halo = 0.6 * blur(channel, 0.45) + 0.4 * blur(channel, 1.5)
save("panel_halo.png", np.asarray(Image.fromarray(halo.astype(np.float32)).resize((SIZE[0] // 4, SIZE[1] // 4), Image.Resampling.BOX)), deep=True)
save("panel_height.png", height, deep=True)

# The light enters where the channels pass closest to the button.
small = np.asarray(Image.fromarray(channel.astype(np.float32)).resize((SIZE[0] // 6, SIZE[1] // 6), Image.Resampling.BOX))
cell = LENGTH / small.shape[1]
open_ = small > 0.35
y, x = np.mgrid[: small.shape[0], : small.shape[1]]
near = np.hypot((x + 0.5) * cell - (71 - 54.27), (y + 0.5) * cell - (40 - 25.3))
away = np.where(open_ & (near < near[open_].min() + 0.8), 0.0, 1e6)
spread(open_, away)
rows, columns = distance_transform_edt(~(open_ & (away < 1e5)), return_distances=False, return_indices=True)
away = gaussian_filter(away[rows, columns] * cell / 400, 1.5)
print("longest way", round(float(away.max()) * 40, 1), "cm")
save("panel_path.png", np.asarray(Image.fromarray(away.astype(np.float32)).resize((2048, 1154), Image.Resampling.BICUBIC)), deep=True)
