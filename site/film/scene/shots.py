"""Render the film's pictures: blender -b --factory-startup -P shots.py -- SHOT [options]

Frame numbers are film frames, so `--frames 360-372` is the moment the plug seats. The frames are linear EXR files,
which grade.py turns into the film. A frame that already exists is skipped, so a stopped render picks up where it was.
"""

import argparse
import sys
import time
from collections.abc import Callable, Iterable, Sequence
from itertools import pairwise
from math import cos, exp, pi, radians, sin
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bpy
import numpy as np
from box import BUTTON, HALF, PLUG_BODY, PLUG_BOOT, PLUG_SHELL, PORT, RECESS, Box, Cable, plug
from kit import AMBER, ASSETS, CACHE, FPS, Color, Graph, Point, add_mesh, aim, area, blend, camera, ease, reset, settle, world
from land import BAR_Z, STEM_X, Land, Monument, aurora, haze, spline, vein
from mathutils import Vector
from props import Colony, Laptop, Tile
from snow import Surface, crystal, dusting, falling, field, grain_shapes, grains, ground, ice, powder, step

REPO = Path(__file__).resolve().parents[3]
SKY = ASSETS / "hdri"
SEAT = PORT[0] + RECESS + PLUG_SHELL - 0.02
TAIL = PLUG_SHELL + PLUG_BODY + PLUG_BOOT
CLICK, LIT, MERGE = 368, 384, 640
SHOTS = {
    "wide": (0, 128), "crystal": (128, 224), "glide": (224, 320), "seat": (320, 384), "wake": (384, 448), "hero": (448, 512),
    "flight": (512, 608), "mark": (608, 768), "desk": (768, 896), "agents": (896, 1024), "status": (1024, 1088), "night": (1088, 1312),
}

# The desk scene makes HIP fault on an RX 7900 XTX (Blender 5.3.1), with and without HIP RT, and the driver then resets
# the GPU under every running program. The agents scene was rendering when that first happened and has not been tried alone.
ON_CPU = {"desk", "agents"}


class Take:
    """Bakes per-frame values into linear keyframes, one frame past each end so motion blur has both sides."""

    def __init__(self, shot: str) -> None:
        self.first, self.last = SHOTS[shot]
        self.frames = range(self.first - 1, self.last + 1)
        self.each: list[Callable[[int], None]] = []
        self.samples = 56

    def part(self, frame: float) -> float:
        return (frame - self.first) / (self.last - self.first)

    def key(self, owner: object, path: str, value: Callable[[int], object]) -> None:
        for frame in self.frames:
            setattr(owner, path, value(frame))
            owner.keyframe_insert(path, frame=frame)

    def lamp(self, socket: bpy.types.NodeSocket, value: Callable[[int], float]) -> None:
        self.key(socket, "default_value", value)

    def camera(self, unit: float, stop: float | None, path: Callable[[int], tuple[Point | Vector, Point | Vector, float, Point | Vector | None]],
               shake: float = 0, roll: Callable[[int], float] = lambda f: 0) -> bpy.types.Object:
        """`path` gives eye, target, lens and the point in focus."""
        made = camera(35, stop, unit)
        for frame in self.frames:
            eye, at, lens, sharp = path(frame)
            eye, at = Vector(eye), Vector(at)
            away = (at - eye).length
            t = frame / FPS
            at = at + Vector([away * shake * (sin(t * a + b) + 0.5 * sin(t * a * 2.3 + b * 3)) for a, b in ((1.1, 0.4), (0.9, 2.2), (1.3, 4.1))])
            aim(made, eye, at, roll(frame))
            made.data.lens = lens
            made.keyframe_insert("location", frame=frame)
            made.keyframe_insert("rotation_euler", frame=frame)
            made.data.keyframe_insert("lens", frame=frame)
            if stop is not None and sharp is not None:
                made.data.dof.focus_distance = (Vector(sharp) - eye).length
                made.data.dof.keyframe_insert("focus_distance", frame=frame)
        return made


def pulse(frame: float, at: float, fall: float) -> float:
    """0 before `at`, 1 on it, then dying away."""
    return 0.0 if frame < at else exp(-(frame - at) / fall)


def burst(shapes: bpy.types.Collection, take: Take, at: int, places: np.ndarray, push: np.ndarray, size: tuple[float, float], fall: float, seed: int = 4) -> None:
    """Grains thrown from `places` at frame `at`, with gravity in units per second squared."""
    rng = np.random.default_rng(seed)
    pool = list(shapes.objects)
    for place, speed in zip(places, push, strict=True):
        made = bpy.data.objects.new("thrown", pool[rng.integers(len(pool))].data)
        bpy.context.scene.collection.objects.link(made)
        full = size[0] + (size[1] - size[0]) * rng.random() ** 2
        spin, start = rng.normal(size=3) * 7, rng.random(3) * 6
        floor = place[2] - 0.02
        for frame in take.frames:
            t = max(frame - at, 0) / FPS
            z = place[2] + speed[2] * t - fall * t * t / 2
            landed = z < floor
            made.location = (place[0] + speed[0] * t, place[1] + speed[1] * t, max(z, floor))
            made.scale = (0.0 if frame < at or (landed and t > 0) else full,) * 3
            made.rotation_euler = tuple(start + spin * t)
            for path in ("location", "scale", "rotation_euler"):
                made.keyframe_insert(path, frame=frame)


def moonlight(toward: Point, strength: float, size: float = 1.6) -> None:
    """A low, hard light from the direction `toward`, so the snow shows its relief."""
    lamp = bpy.data.lights.new("moon", "SUN")
    lamp.energy, lamp.angle, lamp.color = strength, radians(size), (0.66, 0.84, 1.0)
    made = bpy.data.objects.new("moon", lamp)
    bpy.context.scene.collection.objects.link(made)
    aim(made, toward, (0, 0, 0))


class Bench:
    """The box in the snow with moonlight on it. Everything in centimetres."""

    def __init__(self, take: Take, moon: float = 1.0, sky: float = 0.20, seed: int = 3, loose: tuple[tuple[float, float], float, int] = ((-8, -5), 24, 80_000),
                 powder_amount: float = 0.30, flakes: tuple[Point, Point, int] | None = ((-26, -26, -1), (20, 20, 16), 1600), gloss: bool = True) -> None:
        self.take = take
        self.box = Box()
        self.height: Surface = ground(seed=seed)
        field(self.height)
        self.powder = powder()
        self.shapes = grain_shapes(self.powder)
        grains(self.height, self.powder, *loose, keep=lambda x, y: (np.abs(x) > HALF[0] - 0.1) | (np.abs(y) > HALF[1] - 0.1))
        dusting((HALF[0] - 0.12, HALF[1] - 0.12), HALF[2], powder_amount, clear=(-5.0, 2.5, 2.3))
        if flakes is not None:
            falling(self.shapes, *flakes, (5, 2.5, -7), (0.05, 0.16))
        self.sky = world(SKY / "winter_lake_01_4k.exr", sky, 2.0, (0.45, 0.72, 1.0))
        strip = area("strip", (4, -24, 14), (0, 0, 0), (30, 6), 2600 * moon, (0.62, 0.82, 1))
        strip.visible_glossy = gloss
        back = area("back", (26, 16, 9), (0, 0, 0), (10, 10), 1500 * moon, (0.5, 0.75, 1))
        back.visible_glossy = False
        end = area("end", (-32, 24, 9), (-9, -1, 0), (26, 7), 5200 * moon, (0.60, 0.80, 1))
        end.visible_glossy = gloss
        moonlight((0.86, 0.42, 0.24), 2.6 * moon)

    def z(self, x: float, y: float) -> float:
        return float(self.height(np.array([x], np.float32), np.array([y], np.float32))[0])

    def light(self, level: Callable[[int], float], reach: Callable[[int], float]) -> None:
        """`level` drives the button, `reach` is how far along the panel's lines the light has come in cm."""
        self.take.lamp(self.box.power, level)
        self.take.lamp(self.box.lines, reach)
        self.take.key(self.box.light, "energy", lambda f: 7.0 * level(f))
        # The lines face up, so a soft lamp over the lid stands in for their light on the snow around.
        lamp = bpy.data.lights.new("spill", "POINT")
        lamp.color, lamp.shadow_soft_size = AMBER, 2.5
        made = bpy.data.objects.new("spill", lamp)
        bpy.context.scene.collection.objects.link(made)
        made.location = (-1.0, 0.4, HALF[2] + 4.2)
        made.visible_camera = made.visible_glossy = False
        self.take.key(lamp, "energy", lambda f: 520 * min(reach(f) / 20, 1) ** 1.5 * level(f))

    def lead(self, tip: Callable[[int], tuple[float, float, float]], heading: Callable[[float], float], count: int = 30, gap: float = 1.5) -> None:
        """The plug with its tip at `tip`, its cable following the path y = heading(x) back along the snow."""
        made = plug()
        cable = Cable(count, count * gap)
        for frame in self.take.frames:
            x, y, z = tip(frame)
            slope = heading(x) - heading(x - 1)
            along = Vector((1, slope, 0)).normalized()
            made.location = (x, y, z)
            made.rotation_euler = (0.05 * sin(frame / 9), 0, np.arctan2(along.y, along.x))
            made.keyframe_insert("location", frame=frame)
            made.keyframe_insert("rotation_euler", frame=frame)
            points = []
            for i in range(count):
                back = TAIL - 0.25 + i * gap
                if i < 3:
                    points.append(Vector((x, y, z)) - along * back)
                    continue
                px = x - back * along.x
                py = heading(px) + (y - heading(x)) * exp(-i / 4)
                rest = self.z(px, py) + 0.16
                points.append(Vector((px, py, z + (max(rest, -5) - z) * ease((i - 2) / 9))))
            cable.shape(points, frame)


def seated(frame: int) -> float:
    """How far the plug's tip is from its seat: it comes in slowly, meets the port, then snaps home at CLICK."""
    if frame >= CLICK:
        return 0.0
    if frame >= CLICK - 4:
        return 0.52 * (1 - ((frame - CLICK + 4) / 4) ** 2)
    t = (frame - 320) / (CLICK - 4 - 320)
    return 0.52 + 4.6 * (1 - ease(0.10 + 0.90 * t)) ** 1.0


def straight(x: float) -> float:
    """The cable's lane over the snow: level with the port near the box, swinging wide farther out."""
    far = max(-12 - x, 0)
    return PORT[1] - 0.011 * far**2 * exp(-far / 60) + 1.3 * sin(far / 11) * min(far / 14, 1)


def wide(take: Take) -> None:
    land = Land()
    land.mountains(2)
    land.beyond()
    monument = Monument(land)
    monument.merge(0)
    haze(0.00005)
    eye0, eye1 = (-330, -1010), (-215, -740)
    land.patch(eye0, 16, 112, reach=1500, near=0.5)
    land.patch(eye1, 14, 92, reach=130, near=0.4, size=(1100, 2200))
    stars(world(SKY / "qwantani_moonrise_puresky_4k.exr", 0.085, 2.4, (0.72, 0.92, 1.16)), 0.55)
    flakes = grain_shapes(powder())
    low = land.height(*eye1)
    falling(flakes, (eye0[0] - 20, eye0[1] - 5, low - 3), (eye1[0] + 25, eye1[1] + 40, low + 14), 5000, (3.4, -1.0, -0.5), (0.010, 0.035), 0.5)

    def path(frame: int) -> tuple:
        t = ease(0.12 + 0.76 * take.part(frame))
        x, y = blend((*eye0, 0), (*eye1, 0), t).xy
        rise = 2.2 + 7.5 * t
        return (x, y, blend((land.height(*eye0), 0, 0), (land.height(*eye1), 0, 0), t).x + rise), (60, 200, 118), 26, None

    take.camera(1, None, path, 0.0005)


def crystal_shot(take: Take) -> None:
    bench = Bench(take, moon=0.6, sky=0.14)
    bench.light(lambda f: 0, lambda f: 0)
    flake = crystal(0.5, ice())
    rest = Vector((BUTTON[0] + 0.02, BUTTON[1] - 0.05, BUTTON[2] + 0.05))
    land_at = 192

    def fall(frame: int) -> Vector:
        t = min((frame - 128) / (land_at - 128), 1)
        left = (1 - t) ** 1.15
        return rest + Vector((-1.5 * left + 0.35 * sin(t * 7) * left, 0.9 * left + 0.3 * cos(t * 6) * left, 4.6 * left))

    take.key(flake, "location", fall)
    take.key(flake, "rotation_euler", lambda f: (0.05 + 1.0 * sin(f / 9) * min(max(land_at - f, 0) / 40, 1), -0.04 + 0.8 * cos(f / 11) * min(max(land_at - f, 0) / 40, 1),
                                               0.3 + 0.03 * max(land_at - f, 0)))

    def path(frame: int) -> tuple:
        t = ease(0.08 + 0.92 * take.part(frame))
        eye = blend((-14.0, 8.6, 3.0), (-9.3, 6.0, 4.3), t)
        sharp = fall(frame)
        return eye, sharp.lerp(rest, ease((frame - 150) / 50)) + Vector((0.5, -0.2, 0)) * (1 - t), 66 + 12 * t, sharp

    take.camera(0.01, 20, path, 0.0006)


def glide(take: Take) -> None:
    bench = Bench(take, moon=0.62, sky=0.14, loose=((-22, -4), 32, 110_000), flakes=((-60, -30, -1), (14, 24, 16), 3200))
    bench.light(lambda f: 0, lambda f: 0)

    def tip(frame: int) -> tuple[float, float, float]:
        t = take.part(frame)
        x = -47 + 35.2 * (0.35 * t + 0.65 * ease(t) ** 0.9 if t > 0 else 0.35 * t)
        return x, straight(x), PORT[2] + 1.0 * (1 - ease(t)) + 0.10 * sin(frame / 7)

    bench.lead(tip, straight, 34)

    def path(frame: int) -> tuple:
        t = take.part(frame)
        x, y, z = tip(frame)
        eye = Vector((x + 3.0 - 7.5 * ease(t), y - 11.5 + 1.5 * t, 2.1 + 1.2 * t))
        return eye, (x - 0.4 + 2.0 * ease(t), y + 0.8, z + 0.25), 38, (x - 0.8, y - 0.3, z)

    take.camera(0.01, 11, path, 0.0012, lambda f: 0.03 * sin(f / 20))


def shut(frame: int) -> tuple[float, float, float]:
    return SEAT - seated(frame), PORT[1], PORT[2] + 0.02 * sin(frame / 6) * min(seated(frame), 1)


def seat(take: Take) -> None:
    bench = Bench(take, moon=0.62, sky=0.14, loose=((-11, -3), 18, 80_000))
    bench.light(lambda f: 0, lambda f: 0)
    bench.lead(shut, straight)
    rng = np.random.default_rng(6)
    count = 90
    a = rng.random(count) * 2 * pi
    spots = np.stack([np.full(count, PORT[0] - 0.06), PORT[1] + 1.25 * np.cos(a), PORT[2] + 0.75 * np.sin(a)], -1)
    push = np.stack([-rng.uniform(1.5, 9, count), 6 * np.cos(a) * rng.random(count), 5 * np.sin(a) * rng.random(count) + rng.uniform(1, 6, count)], -1)
    burst(bench.shapes, take, CLICK, spots, push, (0.02, 0.07), 45)

    def path(frame: int) -> tuple:
        t = take.part(frame)
        kick = 0.05 * pulse(frame, CLICK, 3)
        eye = blend((-13.2, -10.4, 3.2), (-11.2, -8.6, 2.5), ease(t))
        return eye + Vector((-kick, 0, kick * 0.5)), blend((-9.0, -1.1, -0.05), (-7.9, -0.8, 0.0), ease(min(t * 1.25, 1))), 66, (PORT[0] - 0.5, PORT[1] - 0.3, 0)

    take.camera(0.01, 16, path, 0.0006)


def wake(take: Take) -> None:
    bench = Bench(take, moon=0.42, sky=0.11, gloss=False)

    def level(frame: int) -> float:
        return 1.0 * settle((frame - LIT) / 7) + 0.9 * pulse(frame, LIT + 1, 5)

    bench.light(level, lambda f: 26 * ease((f - LIT - 8) / 62) ** 1.25)
    bench.lead(lambda f: (SEAT, PORT[1], PORT[2]), straight)
    flake = crystal(0.5, ice())
    flake.location = (BUTTON[0] + 0.02, BUTTON[1] - 0.05, BUTTON[2] + 0.05)
    flake.rotation_euler = (0.05, -0.04, 0.3)

    def melt(frame: int) -> tuple[float, float, float]:
        t = ease((frame - LIT - 6) / 26)
        return (1 - t) ** 0.7 + 1e-4, (1 - t) ** 0.7 + 1e-4, (1 - t * 0.6) + 1e-4

    take.key(flake, "scale", melt)

    def path(frame: int) -> tuple:
        t = ease(take.part(frame))
        eye = blend((-8.9, 5.3, 3.5), (-12.5, 9.0, 7.6), t)
        return eye, blend((-5.5, 2.5, 1.1), (-1.6, 0.5, 0.9), t), 92 - 34 * t, blend(BUTTON, (-3.2, 1.5, 1.1), t)

    take.camera(0.01, 16, path, 0.0006)


def hero(take: Take) -> None:
    bench = Bench(take, moon=0.42, sky=0.11, gloss=False)
    first = take.first
    bench.light(lambda f: 1 + 0.8 * pulse(f, first, 8), lambda f: 26)
    bench.lead(lambda f: (SEAT, PORT[1], PORT[2]), straight)
    rng = np.random.default_rng(12)
    count = 700
    a, r = rng.random(count) * 2 * pi, rng.random(count)
    x, y = (HALF[0] + 0.3 + 3.0 * r**2) * np.cos(a) * 1.15, (HALF[1] + 0.3 + 3.0 * r**2) * np.sin(a) * 1.25
    outside = (np.abs(x) > HALF[0] + 0.05) | (np.abs(y) > HALF[1] + 0.05)
    x, y, a = x[outside].astype(np.float32), y[outside].astype(np.float32), a[outside]
    count = len(x)
    push = np.stack([7 * np.cos(a) * rng.random(count), 7 * np.sin(a) * rng.random(count), rng.uniform(8, 32, count)], -1)
    burst(bench.shapes, take, first, np.stack([x, y, bench.height(x, y) + 0.05], -1), push, (0.03, 0.12), 60)

    def path(frame: int) -> tuple:
        t = settle(take.part(frame), 1.7)
        turn = radians(128 + 17 * t)
        away = 25.5 - 3.0 * t
        return (away * cos(turn), away * sin(turn), 6.2 + 3.4 * t), (-0.6, 0.0, 0.1), 50, (-5.0, 2.6, 1.0)

    take.camera(0.01, 9, path, 0.0008)


LANE = ((-520, -1330), (-430, -1120), (-250, -900), (-190, -690), (-60, -480), (-22, -260), (0, -90), (0, -16))


def flight(take: Take) -> None:
    land = Land()
    land.mountains(2)
    land.beyond()
    Monument(land).merge(0)
    haze(0.00006)
    land.strip(LANE)
    stars(world(SKY / "qwantani_moonrise_puresky_4k.exr", 0.085, 2.4, (0.72, 0.92, 1.16)), 0.55)
    _, lit = vein(land, LANE, 0.9, 7)
    line = spline(LANE, 1400)

    def head(frame: int) -> float:
        t = take.part(frame)
        return 0.13 + 0.80 * (0.45 * t + 0.55 * t * t)

    take.lamp(lit, head)

    def spot(at: float, rise: float) -> Vector:
        i = min(max(at, 0), 1) * 1399
        low = int(i)
        x, y = line[low] + (line[min(low + 1, 1399)] - line[low]) * (i - low)
        return Vector((x, y, land.height(float(x), float(y)) + rise))

    for name, behind, power in (("head", 0.0, 52_000), ("tail", 0.035, 11_000)):
        lamp = bpy.data.lights.new(name, "POINT")
        lamp.color, lamp.energy, lamp.shadow_soft_size = AMBER, power, 1.2
        glow = bpy.data.objects.new(name, lamp)
        bpy.context.scene.collection.objects.link(glow)
        glow.visible_camera = False
        take.key(glow, "location", lambda f, behind=behind: spot(head(f) - behind, 2.2))

    # The camera follows a smoothed copy of the ground, or it would shake with every ridge.
    ground_line = np.array([spot(i / 200, 0).z for i in range(201)])
    ground_line = np.convolve(np.pad(ground_line, 12, mode="edge"), np.hanning(25) / np.hanning(25).sum(), "valid")

    def path(frame: int) -> tuple:
        t = take.part(frame)
        at = head(frame) - 0.052 - 0.15 * ease(t * 1.25 - 0.25)
        eye = spot(at, 0)
        eye.z = float(np.interp(at * 200, range(201), ground_line)) + 5.0 + 9.0 * ease(t)
        ahead = spot(head(frame) + 0.02, 3)
        return eye, ahead.lerp(Vector((0, 0, 95)), 0.12 + 0.66 * ease(t * 1.25 - 0.25)), 24, None

    take.camera(1, None, path, 0.0015, lambda f: 0.05 * sin((f - take.first) / 17))


def crowd(land: Land, center: tuple[float, float], look: float, spots: Iterable[tuple[float, float]], seed: int) -> Colony:
    """Birds at offsets (right, ahead) from `center`, turned toward the monument."""
    rng = np.random.default_rng(seed)
    right, ahead = Vector((cos(-look), sin(-look))), Vector((sin(look), cos(look)))
    places = []
    for across, deep in spots:
        x, y = center[0] + right.x * across + ahead.x * deep, center[1] + right.y * across + ahead.y * deep
        turn = np.arctan2(-x, -y)
        places.append(((x, y, land.height(x, y) - 0.03), float(-turn + rng.normal() * 0.35)))
    return Colony(places, seed)


def mark(take: Take) -> None:
    land = Land()
    land.mountains(2)
    land.beyond()
    monument = Monument(land)
    haze(0.00006)
    eye = Vector((-96, -560))
    look = float(np.arctan2(-eye.x, -eye.y))
    land.patch(tuple(eye), np.degrees(look), 84, near=0.5)
    _, lit = vein(land, LANE, 0.7, 5)
    take.lamp(lit, lambda f: 0.93 + 0.08 * settle((f - take.first) / 16))
    stars(world(SKY / "qwantani_moonrise_puresky_4k.exr", 0.085, 2.4, (0.72, 0.92, 1.16)), 0.55)
    take.lamp(monument.power, lambda f: 0.22 * ease((f - 616) / 18) + 1.0 * settle((f - MERGE) / 5) * (f >= MERGE) + 1.5 * pulse(f, MERGE, 9))
    for frame in take.frames:
        monument.merge(ease((frame - 624) / (MERGE - 624)) ** 2.2, frame)
    spots = [(2.6, 8.4), (3.5, 9.3), (4.4, 13.0), (5.3, 13.6), (6.6, 12.4), (7.9, 14.5), (9.4, 13.2), (3.2, 17.5), (10.6, 17.0), (12.4, 15.6), (6.0, 19.5), (8.6, 21.0), (14.2, 19.0), (11.8, 23.5),
             (-9.8, 26.0), (-8.9, 26.8), (-12.2, 29.0), (16.5, 27.0), (4.6, 28.0), (19.0, 24.5)]
    colony = crowd(land, tuple(eye), look, [(a - 1.6, d) for a, d in spots], 3)
    for frame in take.frames:
        colony.pose(frame / FPS, frame, ease((frame - MERGE) / 14))
    flakes = grain_shapes(powder())
    base = land.height(*eye)
    falling(flakes, (eye.x - 22, eye.y - 2, base - 3), (eye.x + 24, eye.y + 40, base + 14), 5200, (3.0, 1.0, -0.6), (0.010, 0.032), 0.5)

    def path(frame: int) -> tuple:
        t = ease(0.05 + 0.90 * take.part(frame))
        kick = 0.6 * pulse(frame, MERGE, 7) * sin(frame * 2.1)
        side = Vector((cos(-look), sin(-look))) * (2.2 * t - 0.6)
        return (eye.x + side.x, eye.y + side.y, base + 1.35 + 0.75 * t), (-62, 0, 84 + kick), 26, None

    take.camera(1, None, path, 0.0004)


def desk(take: Take) -> None:
    bench = Bench(take, moon=0.36, sky=0.10, loose=((-14, -9), 30, 110_000), flakes=((-60, -45, -1), (24, 24, 22), 2600))
    bench.light(lambda f: 1.0, lambda f: 26)
    laptop = Laptop(REPO / "docs/img/agent-store-dark.png", 108, glow=1.5)
    spot = Vector((-38.5, 5.5))
    laptop.root.location = (spot.x, spot.y, -0.62)
    laptop.root.rotation_euler = (0, 0, radians(9))
    # The laptop stands on trodden snow.
    made = plug()
    made.location = (SEAT, PORT[1], PORT[2])
    turn = radians(9)
    out = Vector((cos(turn), sin(turn), 0))
    port = Vector((spot.x, spot.y, 0.10)) + out * Laptop.WIDTH / 2 + Vector((-sin(turn), cos(turn), 0)) * 4
    other = plug()
    other.rotation_euler = (0, 0, turn + pi)
    other.location = port - out * (PLUG_SHELL - 0.03)
    cable = Cable(30, 34)
    near, far = Vector((SEAT - TAIL + 0.25, PORT[1], PORT[2])), port + out * (TAIL - PLUG_SHELL - 0.25)
    bend = (near, near + Vector((-7, 0, 0)), near + Vector((-9, -13, 0)), far + out * 9 + Vector((0, -9, 0)), far + out * 6, far)
    points = []
    for i in range(30):
        t = i / 29
        row = [Vector(p) for p in bend]
        while len(row) > 1:
            row = [p.lerp(q, t) for p, q in pairwise(row)]
        p = row[0]
        rest = bench.z(p.x, p.y) + 0.17
        points.append(Vector((p.x, p.y, p.z + (rest - p.z) * min(ease(t * 4), ease((1 - t) * 4)))))
    cable.shape(points)

    def path(frame: int) -> tuple:
        t = ease(0.06 + 0.88 * take.part(frame))
        eye = blend((9.0, -54, 11.5), (-7.0, -61, 14.5), t)
        return eye, blend((-14.5, 0, 6.0), (-18.5, 1.5, 7.0), t), 36, blend((-4, -3, 1), (-36, 13, 12), ease(take.part(frame) * 1.6))

    take.camera(0.01, 5.6, path, 0.0006)


def agents(take: Take) -> None:
    icons = sorted((REPO / "linux/agent-icons").glob("*.png"))
    height = ground(None, seed=11, base=-0.5)
    field(height, near=26, center=(0, 0))
    dust = powder()
    from box import simple

    frame_metal = simple("frame", (0.10, 0.105, 0.112), 0.32, 1, 0.002, 130)
    world(SKY / "winter_lake_01_4k.exr", 0.24, 2.0, (0.45, 0.72, 1.0))
    area("back", (30, 60, 30), (0, 0, 2), (60, 16), 9000, (0.55, 0.78, 1))
    area("side", (-70, -10, 24), (0, 0, 2), (20, 20), 5200, (0.55, 0.78, 1))
    rng = np.random.default_rng(5)
    feet = []
    spread, radius = 8.4, 92.0
    half = (len(icons) - 1) / 2
    for i, icon in enumerate(icons):
        tile = Tile(icon, frame_metal)
        # Two staggered rows on a shallow arc, lit from left to right.
        row = i % 2
        a = (i - half) * spread / 2 * 1.02 / radius
        r = radius + 7.5 * row
        x, y = r * sin(a), radius - r * cos(a) - 0.0
        x, y = r * sin(a), 7.5 * row - radius * (1 - cos(a)) * -1.0
        ground_z = float(height(np.array([x], np.float32), np.array([y], np.float32))[0])
        lift = 2.3 + 3.2 * row
        tile.root.location = (x, y, ground_z + lift - 0.2)
        tile.root.rotation_euler = (radians(-6) + rng.normal() * 0.02, rng.normal() * 0.035, a + rng.normal() * 0.05)
        feet.append((x, y, row))
        at = take.first + 4 * i
        take.lamp(tile.glow, lambda f, at=at: 0.02 + 1.15 * settle((f - at) / 5) + 1.6 * pulse(f, at, 5))
        take.lamp(tile.rim, lambda f, at=at: 1.9 * settle((f - at) / 4) + 4 * pulse(f, at, 5))
        lamp = bpy.data.lights.new("spill", "AREA")
        lamp.color, lamp.size = AMBER, 5
        glow = bpy.data.objects.new("spill", lamp)
        bpy.context.scene.collection.objects.link(glow)
        aim(glow, (x - 0.0, y - 0.8, ground_z + lift + 0.4), (x, y - 5, ground_z - 1))
        glow.visible_camera = glow.visible_glossy = False
        take.key(lamp, "energy", lambda f, at=at: 26 * settle((f - at) / 5) + 60 * pulse(f, at, 5))
    bank(height, feet)
    grains(height, dust, (0, -6), 50, 130_000, keep=lambda x, y: y < 4)
    falling(grain_shapes(dust), (-60, -34, -1), (60, 26, 22), 3400, (5, 2.5, -7), (0.05, 0.16))

    def path(frame: int) -> tuple:
        t = (frame - take.first) / 72
        x = -41 + 78 * min(t, 1.0)
        near = Vector((x - 11, -27, 6.4)), Vector((x + 1.0, 2, 4.2))
        out = ease((frame - take.first - 58) / 62)
        eye = near[0].lerp(Vector((3, -92, 20)), out)
        return eye, near[1].lerp(Vector((0, 3, 3.0)), out), 46 - 4 * out, near[1].lerp(Vector((0, 2, 3.5)), out)

    take.camera(0.01, 4, path, 0.0008)


def bank(height: Surface, feet: Sequence[tuple[float, float, int]]) -> None:
    """The rear row stands on a low drift."""
    from kit import grid
    from snow import fbm, snow

    x, y = np.meshgrid(np.linspace(-60, 60, 1500, dtype=np.float32), np.linspace(-4, 26, 700, dtype=np.float32))
    line = np.interp(x, [f[0] for f in feet if f[2]], [f[1] for f in feet if f[2]]).astype(np.float32)
    ridge = 3.0 * step(y, line - 4.4, line - 1.4) * step(-y, -line - 14, -line - 3) * step(60 - np.abs(x), 6, 24)
    z = height(x, y) - 0.05 + ridge * (0.92 + 0.35 * fbm(x / 5, y / 5, 31, 4)) - 0.3 * (ridge < 0.02)
    grid("bank", np.stack([x, y, z], -1), [snow("bank")])


def status(take: Take) -> None:
    shown = ASSETS / "screen"
    laptop = Laptop(shown / "typed00.png", 104, pixels=True, glow=0.62)
    world(SKY / "winter_lake_01_4k.exr", 0.05, 2.0, (0.45, 0.72, 1.0))
    words = [bpy.data.images.load(str(shown / f"typed{i:02d}.png"), check_existing=True) for i in range(15)]
    answer = bpy.data.images.load(str(shown / "answer.png"))
    start, enter = 1026, 1056

    def show(frame: int) -> None:
        laptop.image.image = answer if frame >= enter else words[min(max((frame - start) // 2 + 1, 0), 14)]

    take.each.append(show)
    bpy.context.view_layer.update()
    plane = laptop.screen.matrix_world
    wide_, tall = Laptop.SCREEN

    def on(u: float, v: float, out: float) -> Vector:
        return plane @ Vector(((u - 0.5) * wide_, (0.5 - v) * tall, out))

    def path(frame: int) -> tuple:
        t = ease(take.part(frame))
        typed = min(max((frame - start) / 28, 0), 1)
        near = on(0.05 + 0.20 * typed, 0.30, 5.2), on(0.10 + 0.13 * typed, 0.150, 0)
        far = on(0.17, 0.56, 20.5), on(0.30, 0.355, 0)
        t = ease((frame - 1047) / 16)
        drift = 0.4 * take.part(frame)
        return near[0].lerp(far[0], t) + Vector((0, drift, 0)), near[1].lerp(far[1], t), 40, near[1].lerp(on(0.34, 0.24, 0), t)

    take.camera(0.01, 4, path, 0.0005)


def stars(sky: Graph, strength: float) -> None:
    """Add stars to a world: a few bright ones over a dense field, thicker along one band."""
    g = sky
    at = g.coords("Generated")
    total: object = None
    band = g.noise(at, 2.2, 5, 0.6, (0.6, 2.2, 1.4))
    for scale, size, gain in ((150, 0.055, 1.0), (330, 0.075, 0.42), (60, 0.030, 3.4)):
        cell = g.node("ShaderNodeTexVoronoi", {"Vector": at, "Scale": float(scale)}, feature="F1")
        pick = g.split(cell.outputs["Color"])
        dot = g.ramp(cell.outputs["Distance"], size, size * 0.25)
        level = g.math("POWER", pick[0], 9.0)
        warm = g.mix(pick[1], (0.72, 0.84, 1.0), (1.0, 0.90, 0.78))
        light = g.node("ShaderNodeVectorMath", {0: warm, 3: g.math("MULTIPLY", g.math("MULTIPLY", dot, level), g.math("MULTIPLY", gain * strength, g.ramp(band, 0.25, 0.7, (0.35, 1.6))))},
                       operation="SCALE").outputs[0]
        total = light if total is None else g.node("ShaderNodeVectorMath", {0: total, 1: light}, operation="ADD").outputs[0]
    cloud = g.math("MULTIPLY", g.math("POWER", g.ramp(band, 0.45, 0.8), 2.0), 0.010 * strength)
    haze_ = g.node("ShaderNodeVectorMath", {0: (0.62, 0.78, 1.0), 3: cloud}, operation="SCALE").outputs[0]
    total = g.node("ShaderNodeVectorMath", {0: total, 1: haze_}, operation="ADD").outputs[0]
    back = next(n for n in g.tree.nodes if n.type == "BACKGROUND")
    out = next(n for n in g.tree.nodes if n.type == "OUTPUT_WORLD")
    g.feed(out.inputs["Surface"], g.node("ShaderNodeAddShader", {0: back, 1: g.node("ShaderNodeBackground", {"Color": total, "Strength": 1.0})}))


def night(take: Take) -> None:
    land = Land()
    land.mountains(2)
    land.beyond()
    monument = Monument(land)
    monument.merge(1)
    take.lamp(monument.power, lambda f: 0.85 + 0.10 * sin((f - take.first) / 16 * pi / 2) ** 2)
    haze(0.00004)
    eye0, eye1 = Vector((40, -430)), Vector((70, -760))
    look = float(np.arctan2(-eye0.x, -eye0.y))
    land.patch(tuple(eye0), np.degrees(look), 100, reach=300, near=0.5, size=(900, 1900))
    land.patch(tuple(eye1), np.degrees(look), 110, reach=1700, near=12)
    _, lit = vein(land, LANE, 0.8, 5)
    lit.default_value = 1.3
    sky = world(SKY / "qwantani_moonrise_puresky_4k.exr", 0.030, 2.4, (0.72, 0.92, 1.16))
    stars(sky, 1.0)
    curtains = aurora((0, 0, 200), 6500, 3, 0.55)
    for sheet in curtains:
        drift = next(n for n in sheet.data.materials[0].node_tree.nodes if n.label == "drift")
        take.lamp(drift.outputs[0], lambda f: f / FPS * 0.012)
    spots = [(-3.6, 11), (-2.4, 12.2), (-1.3, 10.6), (0.2, 13.5), (2.0, 11.6), (3.1, 12.6), (4.8, 15.0), (-5.6, 14.5), (-7.6, 17), (6.9, 18.0), (9.5, 21), (-0.6, 18.5), (-3.3, 21), (1.9, 23.5)]
    colony = crowd(land, tuple(eye0), look, spots, 8)
    for frame in take.frames:
        colony.pose(frame / FPS, frame, 0.4)
    base0, base1 = land.height(*eye0), land.height(*eye1)

    def path(frame: int) -> tuple:
        t = ease(0.02 + 0.98 * take.part(frame)) if frame < take.last else 1
        x, y = eye0.lerp(eye1, t)
        z = base0 + 1.5 + (base1 - base0 + 62) * t**1.35
        return (x, y, z), (0, 0, 64 + 154 * t), 24 - 1.5 * t, None

    take.camera(1, None, path, 0.0003)


BUILD = {"wide": wide, "crystal": crystal_shot, "glide": glide, "seat": seat, "wake": wake, "hero": hero, "flight": flight, "mark": mark, "desk": desk,
         "agents": agents, "status": status, "night": night}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("shot", choices=SHOTS)
    parser.add_argument("--frames", help="FIRST-LAST or a comma list; the whole shot when left out")
    parser.add_argument("--every", type=int, default=1)
    parser.add_argument("--percent", type=int, default=100)
    parser.add_argument("--samples", type=int)
    parser.add_argument("--threads", type=int, default=12, help="for the shots that render on the CPU")
    parser.add_argument("--out", type=Path, default=CACHE / "frames")
    options = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    first, last = SHOTS[options.shot]
    if options.frames and "-" in options.frames:
        first, last = (int(n) for n in options.frames.split("-"))
        last += 1
    frames = [int(n) for n in options.frames.split(",")] if options.frames and "-" not in options.frames else list(range(first, last, options.every))
    begun = time.time()
    scene = reset()
    bpy.context.preferences.edit.keyframe_new_interpolation_type = "LINEAR"
    take = Take(options.shot)
    BUILD[options.shot](take)
    scene.render.resolution_percentage = options.percent
    scene.cycles.samples = options.samples or take.samples
    if options.shot in ON_CPU:
        scene.cycles.device = "CPU"
        scene.render.threads_mode, scene.render.threads = "FIXED", options.threads
    scene.cycles.adaptive_threshold = 0.05
    folder = options.out.resolve()
    settings = scene.render.image_settings
    settings.file_format, settings.color_depth, settings.exr_codec, settings.color_mode = "OPEN_EXR", "16", "ZIP", "RGB"
    folder.mkdir(parents=True, exist_ok=True)
    print(f"BUILT {options.shot} in {time.time() - begun:.1f} s", flush=True)
    for frame in frames:
        target = folder / f"{frame:04d}.exr"
        if target.exists():
            continue
        started = time.time()
        scene.frame_set(frame)
        for hook in take.each:
            hook(frame)
        # Written under another name first, so a stopped render never leaves half a frame behind.
        part = folder / f"part-{options.shot}.exr"
        scene.render.filepath = str(part)
        bpy.ops.render.render(write_still=True)
        part.rename(target)
        print(f"FRAME {frame} {time.time() - started:.1f} s", flush=True)


main()
