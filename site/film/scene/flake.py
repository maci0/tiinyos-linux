# /// script
# requires-python = ">=3.12"
# dependencies = ["numba", "numpy", "scipy"]
# ///
"""Grow a snow crystal and turn it into a mesh: flake.py OUT.npz

Gravner and Griffeath's model (Physica D 237, 2008): vapour spreads over a hexagonal lattice, freezes onto the edge of the
crystal and melts back a little. The mass each cell holds becomes the thickness, which draws the ridges. The air changes
while it falls, so a plate forms first and arms grow from it.
"""

import sys

import numpy as np
from numba import njit, prange, set_num_threads
from numpy.typing import NDArray
from scipy.ndimage import (
    distance_transform_edt,
    gaussian_filter,
    map_coordinates,
    maximum_filter,
)

REACH = 420
STAGES = (
    # crystal radius to reach, then beta, alpha, theta, kappa, mu, gamma
    (34, 2.20, 0.08, 0.025, 0.0010, 0.060, 0.00005),
    (190, 1.15, 0.30, 0.025, 0.0030, 0.040, 0.00020),
    (222, 1.90, 0.10, 0.025, 0.0010, 0.060, 0.00005),
    (300, 1.25, 0.30, 0.025, 0.0030, 0.040, 0.00020),
)
VAPOUR = 0.66
ACROSS, DOWN = np.array([1, -1, 0, 0, 1, -1]), np.array([0, 0, 1, -1, -1, 1])
"""The six neighbours of a cell."""


@njit(parallel=True, fastmath=True)
def step(
    on: NDArray,
    edge: NDArray,
    ice: NDArray,
    air: NDArray,
    spare: NDArray,
    reach: int,
    beta: float,
    alpha: float,
    theta: float,
    kappa: float,
    mu: float,
    gamma: float,
) -> int:
    """One round of spreading, freezing, attaching and melting. Returns the crystal's radius."""
    size = on.shape[0]
    middle = size // 2
    low, high = max(1, middle - reach), min(size - 1, middle + reach + 1)
    for i in prange(low, high):
        for j in range(low, high):
            if on[i, j]:
                spare[i, j] = 0
                continue
            total = air[i, j]
            for k in range(6):
                p, q = i + ACROSS[k], j + DOWN[k]
                total += air[i, j] if on[p, q] else air[p, q]
            spare[i, j] = total / 7
    far = np.zeros(size, np.int64)
    for i in prange(low, high):
        for j in range(low, high):
            air[i, j] = spare[i, j]
    for i in prange(low, high):
        for j in range(low, high):
            if on[i, j]:
                continue
            near, wet = 0, air[i, j]
            for k in range(6):
                p, q = i + ACROSS[k], j + DOWN[k]
                near += on[p, q] == 1
                wet += spare[p, q]
            if near == 0:
                continue
            edge[i, j] += (1 - kappa) * air[i, j]
            ice[i, j] += kappa * air[i, j]
            air[i, j] = 0
            if near >= 4 or (near <= 2 and edge[i, j] >= beta) or (near == 3 and (edge[i, j] >= 1 or (wet < theta and edge[i, j] >= alpha))):
                # 2 joins the crystal once every cell has been looked at.
                on[i, j] = 2
                continue
            air[i, j] = mu * edge[i, j] + gamma * ice[i, j]
            edge[i, j] *= 1 - mu
            ice[i, j] *= 1 - gamma
    for i in prange(low, high):
        for j in range(low, high):
            if on[i, j] == 2:
                on[i, j] = 1
                ice[i, j] += edge[i, j]
                edge[i, j] = air[i, j] = 0
                a, b = i - middle, j - middle
                far[i] = max(far[i], abs(a), abs(b), abs(a + b))
    return far.max()


def main() -> None:
    set_num_threads(4)
    size = 2 * REACH + 1
    rng = np.random.default_rng(11)
    on = np.zeros((size, size), np.uint8)
    edge, ice = np.zeros((size, size), np.float32), np.zeros((size, size), np.float32)
    # Uneven air, coarse and fine, keeps the six arms from matching exactly.
    air = np.full((size, size), VAPOUR, np.float32) * (1 + rng.normal(size=(size, size)).astype(np.float32) * 0.10)
    coarse = rng.normal(size=(9, 9))
    u = np.linspace(0, 8, size)
    rows = np.array([np.interp(u, range(9), row) for row in coarse])
    air *= 1 + 0.018 * np.array([np.interp(u, range(9), rows[:, j]) for j in range(size)], np.float32).T
    spare = air.copy()
    on[REACH, REACH], ice[REACH, REACH], air[REACH, REACH] = 1, 1, 0
    radius, steps = 0, 0
    for until, *rates in STAGES:
        while radius < until and steps < 30_000:
            radius = max(radius, step(on, edge, ice, air, spare, min(REACH - 1, radius * 2 + 50), *rates))
            steps += 1
    vertices, faces = skin(ice * (on == 1), radius)
    print("steps", steps, "radius", radius, "cells", int(on.sum()), "vertices", len(vertices))
    np.savez_compressed(sys.argv[1], vertices=vertices, faces=faces)


def skin(mass: NDArray, radius: int, pixels: int = 1700) -> tuple[NDArray, NDArray]:
    """Both faces of the crystal as one mesh, with a radius of 1."""
    axis = np.linspace(-1.03, 1.03, pixels)
    x, y = np.meshgrid(axis, axis)
    b = y * radius / (3**0.5 / 2)
    where = np.array([x * radius - b / 2 + REACH, b + REACH])
    there = gaussian_filter(map_coordinates((mass > 0).astype(np.float32), where, order=1), 1.3)
    # The first plate is a hexagon with its corners toward the arms.
    six = np.max([np.abs(x * np.cos(a) + y * np.sin(a)) for a in np.radians([30, 90, 150])], 0)
    there = np.maximum(there, np.clip((0.119 - six) / 0.004 + 0.5, 0, 1))
    thick = gaussian_filter(map_coordinates(mass, where, order=1), 1.1) / np.maximum(there, 0.2)
    # Every halt in its growth left a step.
    steps = sum(size * np.clip((edge - six) / 0.003, 0, 1) for edge, size in ((0.101, 0.55), (0.077, -0.34), (0.052, 0.36), (0.026, -0.42)))
    spokes = 0.22 * np.exp(-((np.min([np.abs(x * np.sin(a) - y * np.cos(a)) for a in np.radians([0, 60, 120])], 0) / 0.003) ** 2)) * (six > 0.026)
    thick += (0.55 + steps + spokes - thick) * np.clip((0.123 - six) / 0.004, 0, 1)
    # Narrow branches are thinner than the broad ones they grow from.
    inside = distance_transform_edt(there > 0.5)
    broad = gaussian_filter(maximum_filter(inside, 25), 6) * 1700 / pixels
    slim = 0.30 + 0.70 * np.clip(broad / 16, 0, 1)
    # The rim is round and the ridges stay.
    rise = np.clip((there - 0.5) * 2, 0, 1) ** 0.65 * (0.45 + 0.75 * np.clip(thick, 0, 2.6)) * slim * 0.0125
    keep = there > 0.5
    whole = keep[:-1, :-1] & keep[1:, :-1] & keep[:-1, 1:] & keep[1:, 1:]
    index = np.arange(pixels * pixels).reshape(pixels, pixels)
    quads = np.stack([index[:-1, :-1], index[:-1, 1:], index[1:, 1:], index[1:, :-1]], -1)[whole]
    used, faces = np.unique(quads, return_inverse=True)
    faces = faces.reshape(-1, 4)
    flat = np.stack([x, y], -1).reshape(-1, 2)[used]
    lift = rise.reshape(-1)[used]
    # The lower face is flatter than the upper one, as in crystals that fell without turning over.
    top, low = np.column_stack([flat, lift]), np.column_stack([flat, -0.55 * lift])
    edges = np.sort(np.concatenate([faces[:, [k, (k + 1) % 4]] for k in range(4)]), 1)
    ahead = np.concatenate([faces[:, [k, (k + 1) % 4]] for k in range(4)])
    _, first, count = np.unique(edges, axis=0, return_index=True, return_counts=True)
    rim = ahead[first[count == 1]]
    n = len(used)
    side = np.column_stack([rim[:, 1], rim[:, 0], rim[:, 0] + n, rim[:, 1] + n])
    return np.concatenate([top, low]).astype(np.float32), np.concatenate([faces, faces[:, ::-1] + n, side]).astype(np.int32)


main()
