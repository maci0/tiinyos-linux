"""The shots of the basin, in metres."""

from math import atan2, cos, degrees, pi, radians, sin

import bpy
import numpy as np
from mathutils import Vector

from kit import AMBER, ASSETS, FPS, aim, blend, ease, settle
from land import (
    Ice,
    Land,
    Monument,
    broken_ice,
    corridor,
    floes,
    fog,
    ground_ice,
    haze,
    sky,
    spindrift,
)
from props import Colony
from snow import falling, grain_shapes, powder
from take import MARK, SHOTS, Take, pulse

SPIN = (radians(120), radians(30), radians(150))
"""Turns the star map so the Milky Way stands over the wall."""


def moon(toward: tuple[float, float, float], strength: float, size: float = 1.0, glint: float = 0.06) -> None:
    """Two lamps, so the glitter on the ice can be kept below white. `glint` is its share of the light."""
    for power, glossy in ((strength, False), (strength * glint, True)):
        lamp = bpy.data.lights.new("moon", "SUN")
        lamp.energy, lamp.angle, lamp.color = power, radians(size), (0.70, 0.86, 1.0)
        made = bpy.data.objects.new("moon", lamp)
        bpy.context.scene.collection.objects.link(made)
        aim(made, toward, (0, 0, 0))
        made.visible_glossy = glossy
        made.visible_diffuse = not glossy
        made.visible_transmission = made.visible_volume_scatter = not glossy


def basin(
    take: Take,
    eye: tuple[float, float],
    heading: float,
    spread: float = 112,
    lit: bool = True,
    drift: float = 1.0,
    reach: float = 1600,
    size: tuple[int, int] = (1900, 2200),
    behind: float = 5.0,
    misty: float = 1.0,
) -> tuple[Land, Monument, Ice]:
    """Ground, wall, mark, haze and blowing snow for a camera near `eye`. The fine ground starts `behind` metres behind it, so the camera can move."""
    land = Land()
    land.mountains()
    land.beyond()
    mark = Monument(land)
    ground = ground_ice(lit)
    way = radians(heading)
    foot = (eye[0] - behind * sin(way), eye[1] - behind * cos(way))
    land.patch(foot, heading, spread, near=max(0.5, behind * 0.6), reach=reach, size=size, material=ground.material)
    air(misty)
    if drift:
        take.lamp(spindrift(land, eye, 240, amount=drift), lambda f: f / FPS)
    return land, mark, ground


def air(misty: float = 1.0) -> None:
    """Thin haze through the whole basin and a layer of ice fog lying in it, which sets the ridges apart. `misty` is how much of it lies behind the mark."""
    haze(0.000025)
    haze(0.00016, top=98, forward=0.45, low=-130, sides=(-8900, -8900, 8900, 8900))
    # More of it lies behind the mark, so the stems stand clear of the wall. It thins out upward in steps too small to see.
    # The slabs lie on one another instead of inside one another, because every volume a ray is in costs time.
    # No two share a face: rays miss some of the faces that lie in one plane, which shows as a step in the fog.
    tops, thick = (45, 80, 115, 150, 185, 225), (17, 16.5, 16, 15, 11, 5)
    for i, top in enumerate(tops):
        low = tops[i - 1] + 0.4 if i else -140
        fog(low, top, 0.0001 * thick[i] * misty, (-8000 - 40 * i, 140 + 9 * i, 8000 + 40 * i, 950 + 9 * i))


def flakes(land: Land, eye: tuple[float, float], count: int = 2600) -> None:
    low = land.height(*eye)
    falling(grain_shapes(powder()), (eye[0] - 24, eye[1] - 6, low - 1), (eye[0] + 24, eye[1] + 42, low + 14), count, (5.5, -1.4, -0.7), (0.006, 0.016), 0.5)


def wide(take: Take) -> None:
    start, end = Vector((515.0, -1433)), Vector((512, -1426))
    heading = -5.0
    land, mark, _ = basin(take, tuple(start), heading, spread=94, lit=False, drift=0.7, size=(2700, 2000), misty=1.9)
    mark.shine(0, 0, 0)
    # Heading, distance and largest slab of each heap along the shore.
    heaps: list[tuple[float, float, float]] = [(-12.5, 69, 1.5), (-5, 78, 2.3), (-2.5, 71, 1.4), (8.5, 60, 2.9), (11, 66, 1.8), (19.5, 88, 2.4), (28, 52, 1.6)]
    floes(land, tuple(end), heaps, broken_ice())
    flakes(land, tuple(end), 1800)
    # Snow streams past the feet of the stems.
    take.lamp(spindrift(land, (40, -70), 520, wind=16, amount=1.5, hole=0, size=7), lambda f: f / FPS)
    # A cold glow in the fog behind the stems, so they stand dark against it. It lights nothing but the fog.
    for x, y, power in ((-370, 380, 0.7), (-160, 430, 1.0), (60, 470, 0.9)):
        lamp = bpy.data.lights.new("fog glow", "POINT")
        lamp.color, lamp.energy, lamp.shadow_soft_size = (0.62, 0.82, 1.0), 6e5 * power, 90
        made = bpy.data.objects.new("fog glow", lamp)
        bpy.context.scene.collection.objects.link(made)
        made.location = (x, y, 70)
        made.visible_camera = made.visible_diffuse = made.visible_glossy = made.visible_transmission = False
    # Its wide disc softens the long shadows on the wall.
    moon((-0.96, 0.08, 0.23), 3.6, size=3.5)
    sky(stars=1.1, milky=2.4, glow=1.2, air=0.8, toward=radians(-50), spin=SPIN)
    low = land.height(*end)

    def path(frame: int) -> tuple:
        # Still moving at the cut.
        t = ease(0.12 + 0.60 * take.part(frame)) / ease(0.72)
        at = start.lerp(end, t)
        way = radians(heading - 1.5 * t)
        return (at.x, at.y, low + 1.15 + 0.35 * t), (at.x + 1000 * sin(way), at.y + 1000 * cos(way), low + 100), 23, None

    take.camera(1, None, path, 0.0004)


def flight(take: Take) -> None:
    land = Land()
    land.mountains()
    land.beyond()
    mark = Monument(land)
    mark.shine(0, 0, 0)
    air()
    _, ice = corridor(land)
    moon((-0.80, 0.45, 0.20), 1.0, glint=0)
    sky(stars=0.8, milky=2.5, glow=1.4, toward=radians(-50), spin=SPIN)
    lane = land.lane.astype(np.float64)
    soft = np.hanning(161) / np.hanning(161).sum()
    lane = np.stack([np.convolve(np.pad(lane[:, k], 80, mode="reflect", reflect_type="odd"), soft, "valid") for k in (0, 1)], -1)
    ground = np.convolve(
        np.pad(land.plain(lane[:, 0].astype(np.float32), lane[:, 1].astype(np.float32)), 60, mode="edge"), np.hanning(121) / np.hanning(121).sum(), "valid"
    )
    count = len(lane) - 1
    # The light set out one shot earlier.
    begun = SHOTS["launch"][0]

    def spot(at: float, rise: float) -> Vector:
        i = min(max(at, 0), 1) * count
        k = [np.interp(i, range(count + 1), line) for line in (lane[:, 0], lane[:, 1], ground)]
        return Vector((k[0], k[1], k[2] + rise))

    def part(frame: int) -> float:
        return (frame - begun) / (take.last - begun)

    def head(frame: int) -> float:
        t = part(frame)
        return 0.085 + 0.93 * (0.30 * t + 1.40 * ease(0.5 * t + 0.02))

    take.lamp(ice.lit, head)
    # The ice around the feet lights up when the front gets there.
    take.lamp(ice.wave, lambda f: -200 + 200 * ease((head(f) - 0.93) / 0.08))
    take.each.append(lambda f: mark.rise(*[-120 + 86 * ease((head(f) - 0.95) / 0.09)] * 2))

    def crack(at: float, rise: float) -> Vector:
        i = min(max(at, 0), 1) * count
        x, y = (float(np.interp(i, range(count + 1), land.lane[:, k])) for k in (0, 1))
        return Vector((x, y, spot(at, rise).z))

    # A lamp rides at the front and dimmer ones follow it along the crack, so the drifts beside it catch the light.
    for name, behind, power, size in (("front", 0.0, 6_000, 1.2), *(("wake", 0.005 * i, 1_500 / i, 1.8) for i in range(1, 8))):
        lamp = bpy.data.lights.new(name, "POINT")
        lamp.color, lamp.energy, lamp.shadow_soft_size = AMBER, power, size
        glow = bpy.data.objects.new(name, lamp)
        bpy.context.scene.collection.objects.link(glow)
        glow.visible_camera = glow.visible_glossy = glow.visible_transmission = glow.visible_volume_scatter = False
        take.key(glow, "location", lambda f, behind=behind: crack(head(f) - behind, 1.3))

    def path(frame: int) -> tuple:
        t = part(frame)
        at = head(frame) - 0.045 - 0.055 * ease(t * 1.3 - 0.3)
        eye = spot(at, 3.6 + 7.5 * ease(t * 1.2 - 0.2))
        ahead = spot(head(frame) + 0.015, 1.5)
        # The front stays in the picture until it reaches the stems.
        return eye, ahead.lerp(Vector((0, 0, 118)), 0.08 + 0.50 * ease(t * 1.5 - 0.5)), 20 - 2 * ease(t), None

    turn = [spot(head(f) + 0.02, 0) - spot(head(f) - 0.05, 0) for f in range(begun - 1, take.last + 1)]
    lean = np.gradient(np.unwrap([atan2(v.x, v.y) for v in turn]))
    lean = np.convolve(np.pad(lean, 10, mode="edge"), np.hanning(21) / np.hanning(21).sum(), "valid")
    bpy.context.scene.render.motion_blur_shutter = 0.3
    take.camera(1, None, path, 0.0012, lambda f: float(np.clip(-3.4 * lean[f - begun + 1], -0.16, 0.16)))


def crowd(land: Land, center: tuple[float, float], heading: float, spots: list[tuple[float, float]], seed: int) -> Colony:
    """Penguins at offsets (right, ahead) from `center`. Most face the mark, some stand aside to it."""
    rng = np.random.default_rng(seed)
    right, ahead = Vector((cos(heading), -sin(heading))), Vector((sin(heading), cos(heading)))
    places = []
    for across, deep in spots:
        x, y = center[0] + right.x * across + ahead.x * deep, center[1] + right.y * across + ahead.y * deep
        aside = rng.normal() * 0.35 if rng.random() < 0.5 else rng.choice((-1, 1)) * rng.uniform(0.7, 1.5)
        places.append(((x, y, land.height(x, y) - 0.01), float(-atan2(-x, -y) + aside)))
    return Colony(places, seed)


def climb(take: Take) -> None:
    eye = Vector((128, -420))
    heading = atan2(-eye.x - 14, -eye.y)
    land, mark, ground = basin(take, tuple(eye), degrees(heading), drift=0.6)
    moon((-0.85, 0.30, 0.22), 1.0)
    sky(stars=0.8, milky=3, glow=1.4, toward=radians(-50), spin=SPIN)
    first = take.first
    take.lamp(ground.lit, lambda f: 1.0 + 0.09 * settle((f - first) / 22, 2))
    take.lamp(ground.wave, lambda f: 0)
    spots = [(7.6, 13.9), (-6.3, 15.0), (8.1, 16.3), (-5.2, 16.4), (-8.8, 17.3), (-3.4, 19.4), (-12.0, 20.9), (11.6, 27.5), (1.8, 29.4), (3.2, 31.0)]
    birds = crowd(land, tuple(eye), heading, spots, 4)
    mark.chill(2.5e6, 7.0e4)

    def show(frame: int) -> None:
        up = [190 * ease((frame - first - 2) / (at - first)) ** 1.15 - 34 for at in (MARK["left"], MARK["right"])]
        mark.rise(*up)
        mark.flow(frame / FPS)
        # First light on the beat, full three frames later.
        left, right = (
            ((frame - at + 1) / 4) ** 1.4 * 1.65 if at <= frame < at + 3 else 0.75 + 0.9 * pulse(frame, at + 3, 5) for at in (MARK["left"], MARK["right"])
        )
        left, right = (value if frame >= at else 0.0 for value, at in ((left, MARK["left"]), (right, MARK["right"])))
        # They fall toward each other and meet on the cut.
        pull = min(max((frame - 1164) / 36, 0), 1) ** 3
        mark.shine(left * (1 + 0.5 * pull), right * (1 + 0.5 * pull), 0, 0.5)
        mark.draw(0.985 * pull)

    take.each.append(show)
    for frame in take.frames:
        birds.pose(frame / FPS, frame, ease((frame - MARK["left"]) / 58))
    base = land.height(*eye)
    side = Vector((cos(heading), -sin(heading)))

    def path(frame: int) -> tuple:
        t = take.part(frame)
        at = eye + side * (1.4 - 2.4 * ease(0.2 + 0.7 * t)) + Vector((-0.25, 1)) * 2.2 * t
        return (at.x, at.y, base + 1.5 + 0.7 * t), (-6, 0, 86 + 6 * ease(t)), 17.5, None

    take.camera(1, None, path, 0.0004)


def join(take: Take) -> None:
    eye = Vector((22, -520))
    heading = atan2(-eye.x + 26, -eye.y)
    land, mark, ground = basin(take, tuple(eye), degrees(heading), drift=1.0, spread=118, behind=16)
    moon((-0.85, 0.30, 0.22), 0.9)
    sky(stars=0.8, milky=3, glow=1.2, toward=radians(-50), spin=SPIN)
    at = MARK["join"]
    # The light leaves the feet of the mark on the beat and passes the camera two beats later.
    take.lamp(ground.lit, lambda f: 1.2 if f <= at else 2.02 + 0.70 * (f - at) / 40 if f < at + 40 else 2.72 + 0.35 * settle((f - at - 40) / 70, 2))

    def spread(frame: int) -> float:
        return 0.0 if frame <= at else 30 + 520 * ((frame - at) / 40) ** 1.15

    take.lamp(ground.wave, spread)
    # Lamps ride on the front, so it lights the drifts and the penguins it passes.
    out = atan2(eye.x, eye.y)
    for i in range(-5, 6):
        way = out + i * radians(7)
        lamp = bpy.data.lights.new("front", "POINT")
        lamp.color, lamp.shadow_soft_size = AMBER, 2.0
        made = bpy.data.objects.new("front", lamp)
        bpy.context.scene.collection.objects.link(made)
        made.visible_camera = made.visible_glossy = made.visible_transmission = made.visible_volume_scatter = False
        take.key(made, "location", lambda f, way=way: (spread(f) * sin(way), spread(f) * cos(way), 2.2))
        take.key(lamp, "energy", lambda f: 20_000 * ease((spread(f) - 40) / 80) * ease((760 - spread(f)) / 220))
    # Set so that no two cover each other while the camera moves.
    spots = [
        (5.3, 12.4),
        (4.3, 13.1),
        (8.5, 13.6),
        (9.4, 14.3),
        (-10.0, 16.3),
        (12.8, 17.0),
        (15.2, 17.8),
        (14.3, 18.0),
        (-8.6, 18.0),
        (4.0, 19.8),
        (-11.6, 21.2),
        (3.4, 23.0),
        (-6.5, 24.0),
        (25.2, 24.1),
        (-8.0, 26.1),
        (-2.2, 29.0),
        (-3.2, 31.0),
        (-1.3, 32.9),
        (-13.3, 34.5),
        (-6.6, 39.9),
        (2.5, 44.0),
        (0.8, 51.7),
        *((31.0, 58.0), (9.0, 62.0), (-21.0, 63.0), (15.5, 66.0), (-18.0, 69.0), (34.0, 70.0), (-6.0, 76.0), (12.0, 80.0), (-26.0, 82.0)),
        *((25.0, 88.0), (-9.5, 91.0), (5.0, 96.0), (22.0, 104.0), (-15.0, 108.0), (-2.0, 118.0), (14.0, 126.0), (-24.0, 131.0)),
    ]
    birds = crowd(land, (eye.x + 3.5, eye.y - 3), heading, spots, 3)
    mark.chill(2.5e6, 7.0e4)
    for frame in take.frames:
        birds.pose(frame / FPS, frame, ease((frame - at - 22) / 40))

    def show(frame: int) -> None:
        mark.rise(260, 260)
        mark.flow(frame / FPS)
        flash = pulse(frame, at, 9)
        # The dots meet in the middle, and from there the light runs to both ends.
        mark.crest.default_value = 5.5 * (frame - at) if frame >= at else -200
        mark.shine(0, 0, 0.8 + 0.7 * flash, 0.24 + 0.36 * flash + 0.26 * ease((frame - at) / 44))
        # The wall is a kilometre away and needs more than the ground.
        mark.far.energy *= 1 + 3 * flash + 1.2 * ease((frame - at) / 44)

    take.each.append(show)
    flakes(land, tuple(eye), 3000)
    take.lamp(spindrift(land, (0, -40), 300, wind=12, amount=1.1, hole=0, size=6), lambda f: f / FPS)
    base = land.height(*eye)

    def path(frame: int) -> tuple:
        t = take.part(frame)
        kick = 2.6 * pulse(frame, at, 8) * sin((frame - at) * 0.55)
        # When the wave has passed, the camera climbs over the birds and shows how far the light has run.
        lift = max((frame - at - 38) / (take.last - at - 38), 0) ** 1.7
        return (eye.x + 4 * t, eye.y - 3 * t - 10 * lift, base + 1.35 + 0.4 * t + 7.5 * lift), (14 + 0.3 * kick, 0, 100 - 36 * lift + kick), 21, None

    take.camera(1, None, path, 0.0004)


def night(take: Take) -> None:
    start, end = Vector((60, -560)), Vector((250, -1090))
    heading = atan2(-start.x, -start.y)
    land = Land()
    land.mountains()
    land.beyond()
    mark = Monument(land)
    ground = ground_ice(True)
    land.patch(tuple(end), degrees(heading), 116, near=14, reach=2400, size=(2100, 2300), material=ground.material)
    air()
    moon((-0.85, 0.30, 0.22), 0.45)
    world = sky(stars=0.9, milky=3, glow=0.7, toward=radians(-50), spin=SPIN, aurora=str(ASSETS / "aurora" / f"{take.first:04d}.exr"), bright=0.25, cast=4.5)
    curtain = next(n for n in world.tree.nodes if n.label == "aurora")
    take.lamp(ground.lit, lambda f: 3.2)
    mark.chill(2.0e6, 8.5e4)
    take.lamp(ground.wave, lambda f: 2600)
    take.lamp(spindrift(land, (0, -60), 620, wind=12, amount=1.2, hole=0, size=7), lambda f: f / FPS)

    def show(frame: int) -> None:
        near = min(max(frame, take.first), take.last - 1)
        old = curtain.image
        curtain.image = bpy.data.images.load(str(ASSETS / "aurora" / f"{near:04d}.exr"))
        bpy.data.images.remove(old)
        mark.rise(260, 260)
        mark.flow(frame / FPS)
        mark.shine(0, 0, 0.95 + 0.08 * sin((frame - take.first) / 20 * pi / 2) ** 2, 0.20)

    take.each.append(show)
    base = land.height(*start)
    logo = (MARK["logo"] - take.first) / (take.last - take.first)

    def path(frame: int) -> tuple:
        t = ease(0.08 + 0.86 * take.part(frame))
        x, y, _ = blend((*start, 0), (*end, 0), t)
        # The camera has settled on the sky when the words come.
        look = ease(take.part(frame) / logo)
        return (x, y, base + 12 + 125 * t), (10 * t, 0, 96 + 150 * look), 20, None

    take.camera(1, None, path, 0.0003)
