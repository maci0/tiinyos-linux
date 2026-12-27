# /// script
# requires-python = ">=3.12"
# dependencies = ["numba", "numpy", "openexr", "scipy"]
# ///
"""Compute the aurora over the basin: aurora.py OUT_DIR FIRST-LAST [STEP]

Curtains of light stand on the magnetic field lines, so each is a line on the ground drawn up along them. For every
frame this folds the lines with moving noise and adds up their light from 95 to 330 km along each line of sight. Writes one EXR
per frame that covers 150 degrees of heading, centred on north of the scene, and 0 to 50 degrees of height.
"""

import sys
from math import cos, exp, pi, sin
from pathlib import Path

import numpy as np
import OpenEXR
from numba import njit, prange, set_num_threads
from numpy.typing import NDArray
from scipy.ndimage import gaussian_filter

Field = NDArray[np.float32]
WIDE, TALL, SPREAD, TOP = 2560, 860, 150.0, 50.0
CELLS, HALF = 2048, 760.0
START = 1360
# distance in km, slant, width, strength, folding and a phase
CURTAINS = ((330.0, -0.62, 1.5, 1.5, 1.0, 2.1), (520.0, 0.30, 2.4, 0.8, 0.8, 4.4), (250.0, 0.85, 1.3, 0.7, 1.2, 0.6))
POINTS = 900_000
LEAN = (0.09, 0.40)
"""How far a field line moves right and away per unit of height. It points up at about 68 degrees here, so rays draw together overhead."""


@njit(fastmath=True)
def noise(x: float, y: float, z: float) -> float:
    """Gradient noise, about -1 to 1."""
    ix, iy, iz = int(np.floor(x)), int(np.floor(y)), int(np.floor(z))
    fx, fy, fz = x - ix, y - iy, z - iz
    u, v, w = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy), fz * fz * (3 - 2 * fz)
    out = 0.0
    for dx in (0, 1):
        for dy in (0, 1):
            for dz in (0, 1):
                h = ((ix + dx) * 374761393 + (iy + dy) * 668265263 + (iz + dz) * 1440662683) & 0xFFFFFFFF
                h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
                h = (h ^ (h >> 16)) & 15
                a, b, c = fx - dx, fy - dy, fz - dz
                p = a if h < 8 else b
                q = b if h < 4 else (a if h in (12, 14) else c)
                share = (u if dx else 1 - u) * (v if dy else 1 - v) * (w if dz else 1 - w)
                out += share * ((p if h & 1 == 0 else -p) + (q if h & 2 == 0 else -q))
    return out


@njit(parallel=True, fastmath=True)
def trace(t: float, away: float, slant: float, fold: float, phase: float) -> Field:
    """Points along one curtain seen from above, each with its light. It drifts sideways as well as back and forth, so it folds over itself."""
    out = np.zeros((POINTS, 4), np.float32)
    for i in prange(POINTS):
        s = ((i + 0.5) / POINTS * 2 - 1) * HALF * 1.2
        x, y = s, away + slant * s
        for size, reach, speed in ((230.0, 130.0, 0.030), (88.0, 105.0, 0.055), (34.0, 36.0, 0.10), (11.0, 7.0, 0.20)):
            x += fold * reach * noise(s / size + phase, phase * 3.1 + size, t * speed)
            y += fold * reach * noise(s / size + phase + 40, phase * 1.7 + size, t * speed + 9)
        broad = 0.5 + 0.9 * noise(s / 170 - t * 0.05, phase * 5, t * 0.05)
        patch = broad * (0.75 + 0.8 * noise(s / 42 - t * 0.30, phase * 2, t * 0.12))
        # Rays stand in groups, and between the groups the curtain is nearly even.
        bundle = min(max(0.5 + 1.3 * noise(s / 19 + t * 0.12, phase * 4, t * 0.10), 0.12), 1)
        ray = bundle * (
            1.5 * noise(s / 4.6 + t * 0.4, phase, t * 0.30) + 1.2 * noise(s / 1.7 - t * 0.3, phase * 2, t * 0.45) + 0.8 * noise(s / 0.6, phase * 3, t * 0.6)
        )
        # Bright stretches fade out softly instead of ending.
        light = np.log1p(np.exp(patch * 6)) / 6
        out[i, 0], out[i, 1], out[i, 2] = x, y, light * exp(1.25 * ray - 0.35 * bundle)
        # A few rays reach much higher than the rest.
        out[i, 3] = light * exp(3.4 * ray - 1.7 * bundle)
    return out


@njit(fastmath=True)
def splat(points: Field, column: int, gain: float, out: Field) -> None:
    for i in range(len(points)):
        u, v = (points[i, 0] / HALF * 0.5 + 0.5) * CELLS - 0.5, points[i, 1] / HALF * CELLS - 0.5
        iu, iv = int(np.floor(u)), int(np.floor(v))
        if iu < 0 or iv < 0 or iu >= CELLS - 1 or iv >= CELLS - 1:
            continue
        fu, fv, light = u - iu, v - iv, points[i, column] * gain
        out[iv, iu] += light * (1 - fu) * (1 - fv)
        out[iv, iu + 1] += light * fu * (1 - fv)
        out[iv + 1, iu] += light * (1 - fu) * fv
        out[iv + 1, iu + 1] += light * fu * fv


def pattern(t: float, wake: float) -> tuple[Field, Field]:
    """Where the curtains stand, seen from above, and where their light reaches high."""
    total, tall = np.zeros((CELLS, CELLS), np.float32), np.zeros((CELLS, CELLS), np.float32)
    across, deep = CELLS / HALF / 2, CELLS / HALF
    for away, slant, width, gain, fold, phase in CURTAINS:
        points = trace(t, away, slant, fold, phase)
        sheet, high = np.zeros_like(total), np.zeros_like(total)
        splat(points, 2, gain * wake * 0.0042 * 400_000 / POINTS, sheet)
        splat(points, 3, gain * wake * 0.0042 * 400_000 / POINTS, high)
        narrow = (width * 0.30 * deep, width * 0.30 * across)
        soft = gaussian_filter(sheet[::4, ::4], (width * 5 * deep / 4, width * 4 * across / 4), truncate=3)
        total += gaussian_filter(sheet, narrow, truncate=3) * 7 + np.repeat(np.repeat(soft, 4, 0), 4, 1) * 6
        tall += gaussian_filter(high, narrow, truncate=3) * 7
    return total, tall


@njit(parallel=True, fastmath=True)
def look(ground: Field, tall: Field, t: float) -> Field:
    """Add up the light along every line of sight."""
    out = np.zeros((TALL, WIDE, 3), np.float32)
    for r in prange(TALL):
        height = (r + 0.5) / TALL * TOP * pi / 180
        slope = cos(height) / sin(height)
        clear = 1 - exp(-((height / 0.12) ** 2))
        layers = int(min(max(235 * slope / 1.2, 90), 900))
        for c in range(WIDE):
            heading = ((c + 0.5) / WIDE - 0.5) * SPREAD * pi / 180
            sx, sy = sin(heading) * slope, cos(heading) * slope
            red, green, blue = 0.0, 0.0, 0.0
            for i in range(layers):
                h = 95.0 + 235.0 * (i + 0.5) / layers
                x, y = sx * h - LEAN[0] * (h - 95), sy * h - LEAN[1] * (h - 95)
                u, v = (x / HALF * 0.5 + 0.5) * CELLS - 0.5, y / HALF * CELLS - 0.5
                iu, iv = int(u), int(v)
                if u < 0 or v < 0 or iu >= CELLS - 1 or iv >= CELLS - 1:
                    break
                fu, fv = u - iu, v - iv
                f = (ground[iv, iu] * (1 - fu) + ground[iv, iu + 1] * fu) * (1 - fv) + (ground[iv + 1, iu] * (1 - fu) + ground[iv + 1, iu + 1] * fu) * fv
                if f <= 1e-5:
                    continue
                e = (tall[iv, iu] * (1 - fu) + tall[iv, iu + 1] * fu) * (1 - fv) + (tall[iv + 1, iu] * (1 - fu) + tall[iv + 1, iu + 1] * fu) * fv
                thick = min(1 / sin(height), 7.0) * 235.0 / layers
                # The lower edge is not level.
                k = h - 9 - 13 * noise(x / 26, y / 26, t * 0.08) - 6 * noise(x / 8, y / 8, t * 0.15)
                rise = 1 - exp(-((max(k - 95, 0) / 5) ** 2))
                oxygen = rise * exp(-max(k - 95, 0) / 20)
                e *= min(max((325 - h) / 110, 0), 1) ** 2
                upper = rise * exp(-max(k - 95, 0) / 62) * 0.30
                high = exp(-(((h - 235) / 60) ** 2)) * 0.034
                hem = exp(-(((k - 97) / 3.5) ** 2)) * 0.20
                violet = exp(-(((h - 170) / 45) ** 2)) * 0.040
                green += thick * (f * (oxygen + 0.05 * hem) + e * upper)
                red += thick * (f * (0.09 * oxygen + 0.62 * hem) + e * (0.10 * upper + high + 0.40 * violet))
                blue += thick * (f * (0.32 * oxygen + 0.55 * hem) + e * (0.34 * upper + 0.22 * high + violet))
            out[r, c, 0], out[r, c, 1], out[r, c, 2] = red * clear, green * clear, blue * clear
    return out


def main() -> None:
    set_num_threads(8)
    out, span, step = Path(sys.argv[1]), sys.argv[2].split("-"), int(sys.argv[3]) if len(sys.argv) > 3 else 1
    out.mkdir(parents=True, exist_ok=True)
    for frame in range(int(span[0]), int(span[-1]) + 1, step):
        target = out / f"{frame:04d}.exr"
        if target.exists():
            continue
        t = (frame - START) / 24
        rise = min(max((frame - START + 60) / 170, 0), 1)
        light = look(*pattern(t * 1.6 + 40, rise * rise * (3 - 2 * rise)), t * 1.6)
        OpenEXR.File({"compression": OpenEXR.ZIP_COMPRESSION, "type": OpenEXR.scanlineimage}, {"RGB": light[::-1].astype(np.float16)}).write(str(target))
        print(frame, f"{light.max():.2f} {light.mean():.3f}", flush=True)


main()
