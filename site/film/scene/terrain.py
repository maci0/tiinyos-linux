# /// script
# requires-python = ">=3.12"
# dependencies = ["numba", "numpy", "scipy"]
# ///
"""Add rock detail and snow cover to the surveyed wall: terrain.py ASSETS

The survey has 2 m cells, which leaves cliffs smooth. This resamples the wall behind the monument to 1.5 m and moves each
point along its own normal by jointed, ledged relief where the ground is too steep for snow. Writes wall.npz: points
(rows, columns, 3) in the scene's metres, how much snow lies on each, and `around`, the same for every third survey cell.
"""

import sys
from pathlib import Path

import numpy as np
from numba import njit, prange, set_num_threads
from numpy.typing import NDArray
from scipy.ndimage import gaussian_filter, map_coordinates

Field = NDArray[np.float32]
ASSETS = Path(sys.argv[1])
BACK, SIDE, CELL, LIFT = 1400, 4400, 2.0, 1.15
LEFT, RIGHT, FRONT, REAR, STEP = -800.0, 2600.0, 950.0, 3500.0, 1.5


@njit(fastmath=True)
def corner(ix: int, iy: int, iz: int, fx: float, fy: float, fz: float) -> float:
    h = (ix * 374761393 + iy * 668265263 + iz * 1440662683) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    h = (h ^ (h >> 16)) & 15
    u = fx if h < 8 else fy
    v = fy if h < 4 else (fx if h in (12, 14) else fz)
    return (u if h & 1 == 0 else -u) + (v if h & 2 == 0 else -v)


@njit(fastmath=True)
def smooth(t: float) -> float:
    return t * t * t * (t * (t * 6 - 15) + 10)


@njit(fastmath=True)
def noise(x: float, y: float, z: float) -> float:
    """Gradient noise, about -1 to 1."""
    ix, iy, iz = int(np.floor(x)), int(np.floor(y)), int(np.floor(z))
    fx, fy, fz = x - ix, y - iy, z - iz
    u, v, w = smooth(fx), smooth(fy), smooth(fz)
    out = 0.0
    for dx in (0, 1):
        for dy in (0, 1):
            for dz in (0, 1):
                share = (u if dx else 1 - u) * (v if dy else 1 - v) * (w if dz else 1 - w)
                out += share * corner(ix + dx, iy + dy, iz + dz, fx - dx, fy - dy, fz - dz)
    return out


@njit(fastmath=True)
def fbm(x: float, y: float, z: float, octaves: int, gain: float) -> float:
    total, size = 0.0, 1.0
    for i in range(octaves):
        total += size * noise(x + 17.3 * i, y - 9.1 * i, z + 3.7 * i)
        x, y, z, size = x * 2.03, y * 2.03, z * 2.03, size * gain
    return total


@njit(fastmath=True)
def ridged(x: float, y: float, z: float, octaves: int, gain: float) -> float:
    """Sharp creases, 0 to about 1."""
    total, size, reach = 0.0, 1.0, 0.0
    for i in range(octaves):
        total += size * (1 - abs(noise(x + 31.7 * i, y + 5.9 * i, z - 11.1 * i))) ** 2
        reach += size
        x, y, z, size = x * 2.07, y * 2.07, z * 2.07, size * gain
    return total / reach


@njit(parallel=True, fastmath=True)
def relief(points: Field) -> Field:
    """How far the rock stands out at each point, in metres."""
    rows, columns, _ = points.shape
    out = np.zeros((rows, columns), np.float32)
    for r in prange(rows):
        for c in range(columns):
            x, y, z = points[r, c]
            bend = 14 * fbm(x / 90, y / 90, z / 90, 3, 0.5)
            a, b = x + bend, y - bend
            # Upright joints split the wall into buttresses, and level ones cut ledges into those.
            joints = ridged(a / 74, b / 74, z / 300, 4, 0.55)
            ribs = ridged(a / 21, b / 21, z / 75, 4, 0.55)
            level = z / 26 + 1.6 * fbm(x / 120, y / 120, z / 200, 3, 0.5)
            ledge = level - np.floor(level)
            ledge = ledge**3 * (1 if ledge < 0.93 else (1 - ledge) / 0.07)
            blocks = abs(noise(a / 9, b / 9, z / 15))
            grit = fbm(x / 4.5, y / 4.5, z / 6, 3, 0.6)
            out[r, c] = -15 * (joints - 0.55) - 5.5 * (ribs - 0.55) + 2.6 * ledge + 2.0 * (blocks - 0.3) + 0.55 * grit
    return out


def normals(points: Field) -> Field:
    along, up = np.gradient(points, axis=1), np.gradient(points, axis=0)
    out = np.cross(along, up)
    return out / np.linalg.norm(out, axis=-1, keepdims=True)


def step(value: Field, low: float, high: float) -> Field:
    t = np.clip((value - low) / (high - low), 0, 1)
    return t * t * (3 - 2 * t)


@njit(parallel=True, fastmath=True)
def patchy(points: Field, size: float, octaves: int) -> Field:
    rows, columns, _ = points.shape
    out = np.zeros((rows, columns), np.float32)
    for r in prange(rows):
        for c in range(columns):
            x, y, z = points[r, c]
            out[r, c] = fbm(x / size, y / size, z / size, octaves, 0.55)
    return out


def lay(points: Field, cell: float) -> tuple[Field, Field]:
    """The points with their hollows levelled by snow, and how much lies on each. It gathers in hollows of 10 to 30 m and slides off ribs and steep faces."""
    calm, wide = (np.stack([gaussian_filter(points[..., i], size / cell) for i in range(3)], -1) for size in (10, 26))
    broad = normals(calm)
    near, far = (((soft - points) * broad).sum(-1) for soft in (calm, wide))
    rest = 0.76 * broad[..., 2] + 0.24 * normals(points)[..., 2] + 0.050 * np.clip(near, -4, 5) + 0.022 * np.clip(far, -9, 11)
    # Wind packs it on faces turned to the left.
    snow = step(rest + 0.10 * patchy(points, 90, 4) - 0.05 * broad[..., 0], 0.60, 0.70)
    fill = np.clip(near, 0, 4) * gaussian_filter(snow, 1.5)
    return (points + 0.8 * broad * fill[..., None]).astype(np.float32), snow.astype(np.float32)


def main() -> None:
    set_num_threads(10)
    data = np.load(ASSETS / "land.npy")
    base = float(data[BACK // 2 : BACK // 2 + 1, SIDE // 2].mean())
    x, y = np.meshgrid(np.arange(LEFT, RIGHT, STEP, np.float32), np.arange(FRONT, REAR, STEP, np.float32))
    z = map_coordinates(data, [(y + BACK) / CELL - 0.5, (x + SIDE) / CELL - 0.5], order=3, mode="nearest", prefilter=True)
    points = np.stack([x, y, (z - base) * LIFT], -1).astype(np.float32)
    normal = normals(points)
    steep = step(-gaussian_filter(normal[..., 2], 2.5), -0.80, -0.58)
    # The relief fades out toward the edges, where the coarse ground takes over.
    rim = np.minimum(np.minimum(x - LEFT, RIGHT - x), np.minimum(y - FRONT, REAR - y))
    steep *= step(rim, 5, 60)
    moved = points + normal * (relief(points) * steep)[..., None]
    moved, snow = lay(moved, STEP)
    snow = np.maximum(snow, 1 - step(steep, 0.0, 0.25))
    # The rest of the survey, at a third of its cells.
    coarse = data[::3, ::3].astype(np.float32)
    x, y = np.meshgrid((np.arange(coarse.shape[1]) + 0.5) * 3 * CELL - SIDE, (np.arange(coarse.shape[0]) + 0.5) * 3 * CELL - BACK)
    _, around = lay(np.stack([x, y, (coarse - base) * LIFT], -1).astype(np.float32), 3 * CELL)
    np.savez(ASSETS / "wall.npz", points=moved, snow=snow, around=around)
    print(moved.shape, f"moved up to {np.abs(moved - points).max():.1f} m, snow on {snow.mean():.2f}")


main()
