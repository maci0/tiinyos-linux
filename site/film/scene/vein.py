# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy", "scipy"]
# ///
"""Draw the crack the light runs through: vein.py ASSETS

One jagged fracture follows LANE across the ice and forks to both stems, with shorter cracks leaving it. Writes vein.npz, a
0.5 m grid with the distance to the nearest crack, the same with a sign that tells its two sides apart, how far along the run it lies
(0 at the box, 1 at the fork, more beyond), how bright that crack gets, and where the wind has swept the snow away.
"""

import sys
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from scipy.spatial import cKDTree

Line = NDArray[np.float64]
LANE = ((520, -1420), (400, -1240), (445, -1040), (330, -860), (190, -700), (215, -520), (110, -350), (20, -210), (0, -110))
FORKS = (((0, -110), (-30, -70), (-67, -20)), ((0, -110), (34, -66), (67, -20)))
LEFT, FRONT, CELL, COLUMNS, ROWS = -640.0, -1500.0, 0.5, 2560, 3600


def curve(path: tuple, spacing: float) -> Line:
    """Evenly spaced points on a Catmull-Rom curve through `path`."""
    line = np.array(path, float)
    t = np.linspace(0, len(line) - 1, 4000)
    i = np.clip(t.astype(int), 0, len(line) - 2)
    f = (t - i)[:, None]
    before, after = line[np.maximum(i - 1, 0)], line[np.minimum(i + 2, len(line) - 1)]
    a, b = line[i], line[i + 1]
    dense = 0.5 * (2 * a + (b - before) * f + (2 * before - 5 * a + 4 * b - after) * f**2 + (3 * a - before - 3 * b + after) * f**3)
    run = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(dense, axis=0).T))])
    at = np.arange(0, run[-1], spacing)
    return np.stack([np.interp(at, run, dense[:, k]) for k in (0, 1)], -1)


def crack(line: Line, rng: np.random.Generator, size: float) -> Line:
    """Break a smooth line at every scale, straight between the breaks, with its ends held."""
    ahead = np.gradient(line, axis=0)
    ahead /= np.linalg.norm(ahead, axis=1, keepdims=True)
    aside, at = np.stack([-ahead[:, 1], ahead[:, 0]], -1), np.arange(len(line)) * np.hypot(*(line[1] - line[0]))
    shift, length = np.zeros(len(line)), 70.0
    while length > 1.5:
        knots = np.cumsum(rng.uniform(0.4, 1.6, int(at[-1] / length * 1.4) + 4) * length) - length
        shift += np.interp(at, knots, rng.normal(size=len(knots)) * size * (length / 70) ** 0.85)
        length /= 2.3
    ends = np.minimum(np.minimum(at, at[-1] - at) / 25, 1)
    return line + aside * (shift * ends)[:, None]


def main() -> None:
    rng = np.random.default_rng(12)
    trunk = crack(curve(LANE, 0.25), rng, 9.0)
    along = np.linspace(0, 1, len(trunk))
    parts = [(trunk, along, np.ones(len(trunk)))]
    rate = 1 / (len(trunk) * 0.25)
    for fork in FORKS:
        line = crack(curve(fork, 0.25), rng, 5.0)
        parts.append((line, 1 + np.arange(len(line)) * 0.25 * rate, np.full(len(line), 0.9)))
    at = 60.0
    while at < len(trunk) * 0.25 - 40:
        i = int(at / 0.25)
        heading = np.arctan2(*(trunk[i + 40] - trunk[i])[::-1]) + rng.choice((-1, 1)) * rng.uniform(0.35, 1.0)
        reach = rng.uniform(14, 75)
        end = trunk[i] + reach * np.array([np.cos(heading), np.sin(heading)])
        line = crack(np.linspace(trunk[i], end, int(reach / 0.25)), rng, 6.0)
        line += trunk[i] - line[0]
        run = np.arange(len(line)) * 0.25
        parts.append((line, along[i] + run * rate * 0.8, 0.55 * (1 - run / reach) ** 0.8))
        at += rng.uniform(9, 42)
    # When the bar joins, light runs out from both stems in every direction: 2 at the foot, 1 more every 700 m.
    for foot in (-67, 67):
        for turn in np.arange(0, 2 * np.pi, 0.21) + rng.uniform(0, 0.2):
            heading, reach = turn + rng.normal() * 0.09, rng.uniform(280, 820)
            start = np.array([foot + 38 * np.cos(heading), 28 * np.sin(heading)])
            line = crack(start + np.arange(0, reach, 0.25)[:, None] * np.array([np.cos(heading), np.sin(heading)]), rng, 9.0)
            run = np.arange(len(line)) * 0.25
            parts.append((line, 2 + run / 700, 1.7 * (1 - run / run[-1]) ** 0.5))
            for _ in range(5):
                i = rng.integers(len(line) // 8, len(line) * 3 // 4)
                lean, short = heading + rng.choice((-1, 1)) * rng.uniform(0.4, 0.9), rng.uniform(20, 110)
                twig = crack(line[i] + np.arange(0, short, 0.25)[:, None] * np.array([np.cos(lean), np.sin(lean)]), rng, 6.0)
                twig += line[i] - twig[0]
                parts.append((twig, 2 + (run[i] + np.arange(len(twig)) * 0.25) / 700, 1.0 * (1 - np.arange(len(twig)) / len(twig)) ** 0.7))
    points, runs, levels = (np.concatenate([p[k] for p in parts]) for k in range(3))
    ahead = np.concatenate([np.gradient(p[0], axis=0) for p in parts])
    ahead /= np.linalg.norm(ahead, axis=1, keepdims=True)
    x, y = np.meshgrid(LEFT + np.arange(COLUMNS) * CELL, FRONT + np.arange(ROWS) * CELL)
    grid = np.stack([x, y], -1).reshape(-1, 2)
    away, nearest = cKDTree(points).query(grid, workers=8)
    gap, way = grid - points[nearest], ahead[nearest]
    across, beyond = way[:, 0] * gap[:, 1] - way[:, 1] * gap[:, 0], np.abs((way * gap).sum(1))
    # Square to the crack, except past its ends.
    side = np.where(beyond < 0.3, across, np.copysign(away, across))
    # The wind sweeps a broad lane along the run and a narrow one along the cracks around the mark.
    lane, others = (cKDTree(points[chosen]).query(grid, workers=8)[0] for chosen in (runs < 1.9, runs >= 1.9))
    swept = np.maximum(np.exp(-((lane / 20) ** 2)), np.exp(-((others / 5) ** 2)))
    shape = (ROWS, COLUMNS)
    np.savez(
        Path(sys.argv[1]) / "vein.npz",
        off=away.reshape(shape).astype(np.float32),
        side=side.reshape(shape).astype(np.float32),
        along=runs[nearest].reshape(shape).astype(np.float32),
        level=levels[nearest].reshape(shape).astype(np.float32),
        swept=swept.reshape(shape).astype(np.float32),
        lane=trunk[::8].astype(np.float32),
    )
    print(f"{len(parts) - 3} smaller cracks, trunk {len(trunk) * 0.25:.0f} m")


main()
