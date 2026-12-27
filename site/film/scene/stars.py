# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy", "openexr", "scipy"]
# ///
"""Prepare NASA's star maps: stars.py SKY_DIR

The Milky Way map is drawn from single faint stars, which look like noise at the film's scale, so river.exr smooths them into a
glow. stars.exr leaves out the stars too faint to stand apart, spreads the rest over a wider range of brightness and takes most
of the colour out of them.
"""

import sys
from pathlib import Path

import numpy as np
import OpenEXR
from numpy.typing import NDArray
from scipy.ndimage import gaussian_filter

SKY = Path(sys.argv[1])
FAINTEST = 0.012
MIDDLE = 0.35
"""Stars this bright stay as they are: fainter ones get fainter, brighter ones brighter."""


def read(name: str) -> NDArray[np.float32]:
    with OpenEXR.File(str(SKY / name)) as file:
        return file.channels()["RGB"].pixels[..., :3].astype(np.float32)


def write(name: str, picture: NDArray[np.float32]) -> None:
    OpenEXR.File({"compression": OpenEXR.ZIP_COMPRESSION, "type": OpenEXR.scanlineimage}, {"RGB": picture.astype(np.float16)}).write(str(SKY / name))


river = read("milkyway_2020_8k.exr")
river = 0.45 * river + 0.55 * river.mean(-1, keepdims=True)
river = gaussian_filter(river, (4.5, 4.5, 0), mode=("nearest", "wrap", "nearest"))
write("river.exr", river[::2, ::2])
stars = read("starmap_2020_16k.exr")
light = stars.max(-1, keepdims=True)
stars = 0.35 * stars + 0.65 * stars.mean(-1, keepdims=True)
stars *= np.clip(1 - FAINTEST / np.maximum(light, 1e-6), 0, 1) * np.clip(light / MIDDLE, 0.05, 6) ** 0.45
write("stars.exr", stars)
