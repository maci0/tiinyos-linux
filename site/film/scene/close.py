"""The shots of the box, in centimetres."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from math import atan2, cos, degrees, exp, pi, radians, sin
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

from box import (
    BUTTON,
    HALF,
    PLUG_BODY,
    PLUG_BOOT,
    PLUG_SHELL,
    PORT,
    RECESS,
    Box,
    Cable,
    plug,
    simple,
)
from kit import (
    AMBER,
    ASSETS,
    CORE,
    FPS,
    Graph,
    Point,
    aim,
    area,
    blend,
    ease,
    grid,
    settle,
    world,
)
from props import Laptop, Tile
from snow import (
    Surface,
    dusting,
    falling,
    fan,
    fbm,
    field,
    grain_shapes,
    grains,
    ground,
    powder,
    snow,
    step,
    strip,
    threaded,
)
from snow import crystal as grown
from take import KEYS, MARK, Take, pulse

REPO = Path(__file__).resolve().parents[3]
SEAT = PORT[0] + RECESS + PLUG_SHELL - 0.02
TAIL = PLUG_SHELL + PLUG_BODY + PLUG_BOOT
CLICK, LIT = MARK["click"], MARK["lit"]
FACING = 109.7
"""Where the mark stands seen from the place in pano.py, in degrees from +X."""
MOON = (-0.80, 0.45, 0.20)


def around(toward: float, strength: float = 1.0, moon: float = 1.0, size: float = 1.4) -> Vector:
    """Surround the scene with the basin, turned so the mark stands at `toward` degrees from +X. Returns the way to the moon."""
    turn = radians(toward - FACING)
    world(ASSETS / "hdri/basin.exr", strength, -turn - pi / 2)
    way = Vector((MOON[0] * cos(turn) - MOON[1] * sin(turn), MOON[0] * sin(turn) + MOON[1] * cos(turn), MOON[2])).normalized()
    lamp = bpy.data.lights.new("moon", "SUN")
    lamp.energy, lamp.angle, lamp.color = 4.5 * moon, radians(size), (0.68, 0.85, 1.0)
    made = bpy.data.objects.new("moon", lamp)
    bpy.context.scene.collection.objects.link(made)
    aim(made, way, (0, 0, 0))
    return way


def dulled(root: bpy.types.Object, share: float) -> None:
    """Leave only `share` of the moon's shine on the parts of `root`. On bare metal seen at a flat angle it burns out."""
    moon, parts = bpy.data.objects["moon"], bpy.data.collections.new("dulled")
    for part in root.children_recursive:
        parts.objects.link(part)
    for power, glossy in ((1.0, False), (share, True)):
        twin = moon.copy()
        twin.data = moon.data.copy()
        twin.data.energy *= power
        bpy.context.scene.collection.objects.link(twin)
        twin.visible_glossy = glossy
        twin.visible_diffuse = twin.visible_transmission = twin.visible_volume_scatter = not glossy
        twin.light_linking.receiver_collection = parts
    others = bpy.data.collections.new("not dulled")
    for part in root.children_recursive:
        others.objects.link(part)
    for entry in others.collection_objects:
        entry.light_linking.link_state = "EXCLUDE"
    moon.light_linking.receiver_collection = others


def heading(eye: Point | Vector, at: Point | Vector) -> float:
    return degrees(atan2(at[1] - eye[1], at[0] - eye[0]))


def height_at(surface: Surface, x: float, y: float) -> float:
    return float(surface(np.array([x], np.float32), np.array([y], np.float32))[0])


class Seam:
    """The crack through which the light leaves the box: from under its far end along +X, bent toward `end`, with shorter ones leaving it.

    How far along it a place lies is in centimetres from the box.
    """

    REACH = 430.0
    lit: bpy.types.NodeSocket

    def __init__(self, end: float, seed: int = 3) -> None:
        """`end` is where on Y the crack is at REACH."""
        rng = np.random.default_rng(seed)
        run = [0.0]
        while run[-1] < self.REACH:
            run.append(run[-1] + 0.05 + 0.005 * run[-1])
        self.run = np.array(run)
        aside = end * (self.run / self.REACH) ** 1.3 + self.jagged(self.run, rng)
        self.line = np.stack([HALF[0] - 0.9 + self.run, 0.4 + aside], -1)
        parts, at = [(self.line, self.run, np.ones(len(self.run)))], 2.0
        while at < 0.7 * self.REACH:
            i, reach = int(np.searchsorted(self.run, at)), rng.uniform(0.15, 1.2) * at + 2
            away = np.linspace(0, reach, max(int(reach / (0.05 + 0.005 * at)), 12))
            lean = rng.choice((-1, 1)) * rng.uniform(0.25, 1.15)
            shift = self.jagged(away, rng, 0.17)
            twig = self.line[i] + np.stack([away * cos(lean) - shift * sin(lean), away * sin(lean) + shift * cos(lean)], -1)
            parts.append((twig, self.run[i] + away * 1.2, 0.60 * (1 - away / reach) ** 0.8))
            at *= rng.uniform(1.12, 2.3)
        self.points, self.runs, self.levels = (np.concatenate([p[k] for p in parts]).astype(np.float32) for k in range(3))
        self.ahead = np.concatenate([np.gradient(p[0], axis=0) for p in parts]).astype(np.float32)

    @staticmethod
    def jagged(run: np.ndarray, rng: np.random.Generator, size: float = 0.15) -> np.ndarray:
        """Straight between breaks at every scale, the wider ones only farther out."""
        shift, length = np.zeros(len(run)), 90.0
        while length > 0.4:
            knots = np.cumsum(rng.uniform(0.4, 1.6, int(run[-1] / length * 1.4) + 4) * length) - length
            shift += np.interp(run, knots, rng.normal(size=len(knots)) * size * length**0.94) * np.minimum(run / (1.6 * length), 1)
            length /= 2.3
        return shift

    def nearest(self, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Distance to the nearest crack, and which of its points that is."""
        flat = np.stack([x.ravel(), y.ravel()], -1).astype(np.float32)
        off, which = np.full(len(flat), 1e3, np.float32), np.zeros(len(flat), np.int32)
        ahead = flat[:, 0] - HALF[0]
        inside = np.flatnonzero((ahead > -4) & (np.abs(flat[:, 1] - np.interp(ahead, self.run, self.line[:, 1])) < 6 + 0.8 * np.maximum(ahead, 0)))
        for part in np.array_split(inside, len(inside) // 3000 + 1):
            if len(part):
                gap = (flat[part, None, 0] - self.points[None, :, 0]) ** 2 + (flat[part, None, 1] - self.points[None, :, 1]) ** 2
                near = gap.argmin(1)
                which[part] = near
                # Beside the line between two points, not from the nearer one, or the crack would look like a string of beads.
                way = self.ahead[near]
                length = np.hypot(way[:, 0], way[:, 1])
                along = np.abs(((flat[part] - self.points[near]) * way).sum(1)) / length
                off[part] = np.sqrt(np.maximum(gap.min(1) - np.minimum(along, 0.6 * length) ** 2, 0))
        return off.reshape(x.shape), which.reshape(x.shape)

    def cut(self, height: Surface) -> Surface:
        """Open the crack in the snow."""

        def cut(x: np.ndarray, y: np.ndarray) -> np.ndarray:
            off, which = self.nearest(x, y)
            run, level = self.runs[which], self.levels[which]
            torn = 1 + 1.1 * fbm(x / (0.5 + 0.01 * run), y / (0.5 + 0.01 * run), 61, 3)
            wide = (0.11 + 0.0032 * run) * np.maximum(torn, 0.2)
            return height(x, y) - (0.34 + 0.006 * run) * np.sqrt(level) * np.exp(-((off / wide) ** 2))

        return cut

    def mark(self, made: bpy.types.Object) -> None:
        """Tell the snow's shader where the crack is."""
        places = np.empty(len(made.data.vertices) * 3, np.float32)
        made.data.vertices.foreach_get("co", places)
        places = places.reshape(-1, 3)
        strips = np.array_split(places, 48)
        with ThreadPoolExecutor(12) as pool:
            found = list(pool.map(lambda part: self.nearest(part[:, 0], part[:, 1]), strips))
        off, which = (np.concatenate([f[k] for f in found]) for k in range(2))
        for name, value in (("off", off), ("run", self.runs[which]), ("level", self.levels[which])):
            made.data.attributes.new(name, "FLOAT", "POINT").data.foreach_set("value", value.astype(np.float32))

    def glow(self, g: Graph) -> dict[str, object]:
        """Shader inputs of snow lit from the crack up to where `lit` says, in centimetres from the box."""
        off, run, level = (g.node("ShaderNodeAttribute", attribute_name=name).outputs["Fac"] for name in ("off", "run", "level"))
        lit = g.node("ShaderNodeValue")
        lit.outputs[0].default_value = -1
        self.lit = lit.outputs[0]
        # Everything is wider farther out, where the lens could not see it otherwise.
        wide = g.math("MULTIPLY_ADD", run, 0.0045, 0.12)
        behind = g.math("DIVIDE", g.math("SUBTRACT", lit.outputs[0], run), g.math("MULTIPLY_ADD", run, 0.10, 1.0))
        power = g.math("MULTIPLY", g.math("MULTIPLY", g.ramp(behind, -0.2, 0.3), g.ramp(behind, 0.2, 4.5, (2.6, 1.0))), level)
        near = g.math("DIVIDE", off, wide)
        core = g.math("MULTIPLY", power, g.math("EXPONENT", g.math("MULTIPLY", g.math("MULTIPLY", near, near), -1.0)))
        # Light spreads in the snow beside it, unevenly.
        uneven = g.ramp(g.noise(g.coords(), 0.9, 5, 0.65), 0.30, 0.70, (0.35, 1.5))
        beside = g.math("MULTIPLY", g.math("MULTIPLY", power, uneven), g.math("EXPONENT", g.math("MULTIPLY", near, -0.42)))
        g.dim()
        return {
            "Emission_Color": g.mix(g.ramp(core, 0.5, 2.0), AMBER, CORE),
            "Emission_Strength": g.math("ADD", g.math("MULTIPLY", core, 7.0), g.math("MULTIPLY", beside, 0.55)),
        }

    def at(self, run: float, rise: float) -> Vector:
        """A place `rise` over the plane, `run` along the crack."""
        return Vector((*(float(np.interp(run, self.run, self.line[:, k])) for k in (0, 1)), rise))


class Bench:
    """The box in the snow. `eye` and `at` say where the camera is, so the snow can be finest there."""

    def __init__(
        self,
        take: Take,
        eye: Point,
        at: Point,
        toward: float,
        loose: tuple[tuple[float, float], float, int] = ((-8, -5), 22, 150_000),
        powdered: float = 0.30,
        flakes: tuple[Point, Point, int] | None = ((-26, -26, -1), (20, 20, 16), 1500),
        light: float = 1.0,
        soft: float = 1.4,
        along: tuple[float, float] | None = None,
        planed: float = 0.20,
        seam: Seam | None = None,
        fine: tuple[int, int] = (1500, 2200),
    ) -> None:
        """With `along` the camera travels between two places on X, and the fine snow lies beside that path. `soft` is the moon's size in degrees."""
        self.take = take
        self.box = Box()
        self.height: Surface = seam.cut(ground(planed=planed)) if seam else ground(planed=planed)
        self.powder = powder()
        self.shapes = grain_shapes(self.powder)
        white = snow(glow=seam.glow) if seam else snow()
        if along:
            strip(self.height, along, eye[1], 1.5, 420, (1300, 2700), white)
        else:
            made = fan(self.height, (eye[0], eye[1]), heading(eye, at), 88, 2.5, 420, fine, white)
            if seam:
                seam.mark(made)
        # Coarser and lower, for what lies outside the fine snow. It must not show in the crack.
        field(lambda x, y: self.height(x, y) - (0.6 if seam else 0.12), count=900, material=snow() if seam else white)
        grains(self.height, self.powder, *loose, size=(0.014, 0.065), keep=lambda x, y: (np.abs(x) > HALF[0] - 0.05) | (np.abs(y) > HALF[1] - 0.05))
        dusting((HALF[0] - 0.12, HALF[1] - 0.12), HALF[2], powdered, self.powder, clear=(-5.0, 2.5, 2.3))
        if flakes is not None:
            falling(self.shapes, *flakes, (5, 2.5, -7), (0.04, 0.13))
        way = around(toward, light, light, soft)
        # A broad cold panel from the moon's side draws the edges and lies in the glass.
        flat_way = Vector((way.x, way.y, 0)).normalized()
        self.rim = area("rim", flat_way * 80 + Vector((0, 0, 36)), (0, 0, 0), (74, 16), 5400 * light, (0.62, 0.82, 1))
        self.fill = area("fill", -flat_way * 40 + Vector((0, 0, 26)), (0, 0, 0), (30, 12), 420 * light, (0.55, 0.76, 1))
        self.fill.visible_glossy = False

    def overhead(self, at: Point, size: tuple[float, float], power: float) -> None:
        """A soft lamp above: what hangs over the snow darkens it, and flat tops show."""
        area("overhead", at, (at[0], at[1] + 0.01, 0), size, power, (0.62, 0.81, 1.0))

    def card(self, eye: Point, at: Point, size: tuple[float, float], power: float) -> None:
        """A cold card that only shows in smooth surfaces."""
        made = area("card", eye, at, size, power, (0.66, 0.84, 1.0))
        made.visible_glossy, made.visible_diffuse = True, False
        made.visible_transmission = made.visible_volume_scatter = False

    def front(self, eye: Point, at: Point, size: tuple[float, float], power: float) -> None:
        """A cold card for a wall of the box that faces the lens. From above, such a wall mirrors the dark snow, so the card lies where that
        reflection comes from, under the snow, which does not hide it."""
        toward = Vector(eye) - Vector(at)
        made = area("front", (at[0] - toward.x, eye[1], at[2] - toward.z), at, size, power, (0.62, 0.81, 1.0))
        only = bpy.data.collections.new("box")
        for part in self.box.root.children_recursive:
            only.objects.link(part)
        made.light_linking.receiver_collection = made.light_linking.blocker_collection = only

    @staticmethod
    def shoulder(made: bpy.types.Object, at: Vector, eye: Point, edge: Point, power: float) -> None:
        """A cold lamp for the plug alone. It stands where the plug's rounded edge, which faces along `edge`, throws it into the lens."""
        toward, face = (Vector(eye) - at).normalized(), Vector(edge).normalized()
        only = bpy.data.collections.new("plug")
        for part in made.children_recursive:
            only.objects.link(part)
        area("shoulder", at + (2 * face.dot(toward) * face - toward) * 15, at, (9, 4), power, (0.70, 0.86, 1.0)).light_linking.receiver_collection = only

    def kick(self, flake: bpy.types.Object) -> None:
        """Small hard lamps behind the crystal that light nothing else. Clear ice shows only what it bends toward the lens."""
        only = bpy.data.collections.new("crystal")
        only.objects.link(flake)
        for eye, power in (((14, 9, 12), 6800), ((-4, -18, 9), 3400)):
            area("kick", eye, REST, (3, 3), power, (0.80, 0.91, 1.0)).light_linking.receiver_collection = only
        # Small ones around the lens, which single facets throw back.
        lens = Vector((-0.80, 0.58, 0.16)).normalized()
        side = lens.cross(Vector((0, 0, 1))).normalized()
        for a, off in ((0.3, 0.95), (1.1, 1.25), (1.9, 0.80), (2.7, 1.15), (5.9, 1.35)):
            way = lens * cos(off) + (side * cos(a) + side.cross(lens) * sin(a)) * sin(off)
            area("glint", REST + way * 15, REST, (0.8, 0.8), 2700, (0.86, 0.94, 1.0)).light_linking.receiver_collection = only

    def specks(self) -> None:
        """Splinters and grains that came down on the button with the crystal."""

        def cap(x: np.ndarray, y: np.ndarray) -> np.ndarray:
            r = np.hypot(x - BUTTON[0], y - BUTTON[1])
            return (BUTTON[2] + np.interp(r, (0.2, 0.46, 0.578, 0.592), (0.029, 0.040, 0.047, 0.042))).astype(np.float32)

        on = lambda x, y: np.hypot(x - BUTTON[0], y - BUTTON[1]) < 0.575
        grains(cap, frozen((0.35, 0.75)), (REST.x, REST.y), 0.58, 44, (0.014, 0.055), 31, on)

    def z(self, x: float, y: float) -> float:
        return height_at(self.height, x, y)

    def light(self, level: Callable[[int], float], reach: Callable[[int], float]) -> None:
        """`level` drives the button, `reach` is how far along the panel's lines the light has come in cm."""
        self.take.lamp(self.box.power, level)
        self.take.lamp(self.box.lines, reach)
        self.take.key(self.box.light, "energy", lambda f: 3.0 * level(f))
        # The lines face up, so a soft lamp over the lid stands in for their light on the snow around.
        lamp = bpy.data.lights.new("spill", "POINT")
        lamp.color, lamp.shadow_soft_size = AMBER, 2.5
        made = bpy.data.objects.new("spill", lamp)
        bpy.context.scene.collection.objects.link(made)
        made.location = (-1.0, 0.4, HALF[2] + 4.2)
        made.visible_camera = made.visible_glossy = False
        self.take.key(lamp, "energy", lambda f: 160 * min(reach(f) / 17, 1) ** 1.5 * level(f))

    def lead(self, tip: Callable[[int], tuple[float, float, float]], lane: Callable[[float], float], count: int = 30, gap: float = 1.5) -> bpy.types.Object:
        """The plug with its tip at `tip`, its cable following the path y = lane(x) back along the snow."""
        made = plug()
        cable = Cable(count, count * gap)
        for frame in self.take.frames:
            x, y, z = tip(frame)
            slope = lane(x) - lane(x - 1)
            along = Vector((1, slope, 0)).normalized()
            made.location = (x, y, z)
            made.rotation_euler = (0.05 * sin(frame / 9), 0, atan2(along.y, along.x))
            made.keyframe_insert("location", frame=frame)
            made.keyframe_insert("rotation_euler", frame=frame)
            points = []
            for i in range(count):
                back = TAIL - 0.25 + i * gap
                if i < 3:
                    points.append(Vector((x, y, z)) - along * back)
                    continue
                px = x - back * along.x
                py = lane(px) + (y - lane(x)) * exp(-i / 4)
                rest = self.z(px, py) + 0.16
                points.append(Vector((px, py, z + (max(rest, -5) - z) * ease((i - 2) / 9))))
            cable.shape(points, frame)
        return made


def burst(
    shapes: bpy.types.Collection, take: Take, at: int, places: np.ndarray, push: np.ndarray, size: tuple[float, float], fall: float, seed: int = 4
) -> None:
    """Grains thrown from `places` at frame `at`, with gravity in units per second squared."""
    rng = np.random.default_rng(seed)
    pool = list(shapes.objects)
    for place, speed in zip(places, push, strict=True):
        made = bpy.data.objects.new("thrown", pool[rng.integers(len(pool))].data)
        bpy.context.scene.collection.objects.link(made)
        full = size[0] + (size[1] - size[0]) * rng.random() ** 2
        spin, start = rng.normal(size=3) * 7, rng.random(3) * 6
        floor = place[2] - 1.2
        for frame in take.frames:
            t = max(frame - at, 0) / FPS
            made.location = (place[0] + speed[0] * t, place[1] + speed[1] * t, max(place[2] + speed[2] * t - fall * t * t / 2, floor))
            made.scale = (0.0 if frame < at else full,) * 3
            made.rotation_euler = tuple(start + spin * t)
            for path in ("location", "scale", "rotation_euler"):
                made.keyframe_insert(path, frame=frame)


def frozen(frost: tuple[float, float] = (0.015, 0.30)) -> bpy.types.Material:
    """Clear ice with rime, which catches light from any side: `frost` is its share in the hollows and on the ridges."""
    g = Graph("crystal")
    ridge = g.node("ShaderNodeNewGeometry").outputs["Pointiness"]
    clear = g.principled(Base_Color=(0.97, 0.985, 1.0), Roughness=0.02, IOR=1.31, Transmission_Weight=1.0)
    rime = g.node(
        "ShaderNodeMixShader",
        {0: 0.5, 1: g.node("ShaderNodeBsdfTranslucent", {"Color": (0.93, 0.97, 1)}), 2: g.node("ShaderNodeBsdfDiffuse", {"Color": (0.93, 0.97, 1)})},
    )
    return g.surface(g.node("ShaderNodeMixShader", {0: g.ramp(ridge, 0.51, 0.60, frost), 1: clear, 2: rime}))


CORD = 90
SHELF = 4.5
"""How much higher the rear row of tiles stands, in centimetres."""
REST = Vector((BUTTON[0] + 0.10, BUTTON[1] - 0.07, BUTTON[2] + 0.041))
FLAKE = 0.43


def crystal(take: Take) -> None:
    start, end = Vector((-13.4, 7.6, 2.55)), Vector((-9.9, 5.7, 3.75))
    bench = Bench(take, end, REST, -29, loose=((-9, 5), 16, 90_000), light=0.72)
    # Less of the broad panel in the lid, so the ice is the brightest thing on it.
    bench.rim.data.energy *= 0.34
    bench.light(lambda f: 0, lambda f: 0)
    bench.specks()
    flake = grown(FLAKE, frozen())
    touch, lean = MARK["touch"], 0.62
    near = Vector((-0.81, 0.58, 0))
    """The way to the camera. The crystal shows its face to it while falling, so its near branch touches first."""

    def tilt(frame: int) -> float:
        if frame < touch:
            return lean + 0.62 * ease((touch - frame) / 60) + 0.10 * sin((touch - frame) / 7) * min((touch - frame) / 20, 1)
        # Then it tips over onto the button.
        return lean * (1 - min((frame - touch) / 9, 1) ** 2)

    def center(frame: int) -> Vector:
        left = max(touch - frame, 0) / (touch - take.first)
        drift = Vector((-1.2 * left + 0.30 * sin(left * 7) * left, 0.75 * left + 0.25 * sin(left * 5 + 1) * left, 3.4 * left**0.92))
        return REST + drift + Vector((0, 0, FLAKE * sin(tilt(frame)) * 0.97)) - near * 0.10 * (1 - settle((frame - touch) / 12))

    for frame in take.frames:
        flake.location = center(frame)
        roll = 0.30 * sin((touch - frame) / 11) * min(max(touch - frame, 0) / 30, 1)
        turned = (
            Matrix.Rotation(tilt(frame), 3, Vector((-near.y, near.x, 0)))
            @ Matrix.Rotation(roll, 3, near)
            @ Matrix.Rotation(0.35 + 0.022 * max(touch - frame, 0), 3, "Z")
        )
        flake.rotation_euler = turned.to_euler("XYZ", flake.rotation_euler)
        flake.keyframe_insert("location", frame=frame)
        flake.keyframe_insert("rotation_euler", frame=frame)
    bench.kick(flake)

    def path(frame: int) -> tuple:
        t = ease(0.05 + 0.90 * take.part(frame))
        sharp = center(frame)
        at = sharp.lerp(REST, ease((frame - 158) / 40)) + Vector((0.55, 0.15, 0.14)) * (1 - 0.6 * t)
        return start.lerp(end, t), at, 70 + 14 * t, sharp

    take.camera(0.01, 22, path, 0.0006)


def straight(x: float) -> float:
    """The cable's lane over the snow: level with the port near the box, swinging wide farther out."""
    far = max(-12 - x, 0)
    return PORT[1] - 0.011 * far**2 * exp(-far / 60) + 1.3 * sin(far / 11) * min(far / 14, 1)


def glide(take: Take) -> None:
    bench = Bench(take, (-27, -11, 2.4), (-22, 0, 0), 84, loose=((-26, -1), 34, 260_000), flakes=((-60, -30, -1), (14, 24, 16), 2800), along=(-45, -17))
    bench.light(lambda f: 0, lambda f: 0)
    # Broken crust and loose grains beside the plug's lane, where the lens is sharp.
    grains(bench.height, bench.powder, (-27, 0), 26, 520_000, (0.012, 0.068), 12, lambda x, y: (np.abs(y + 1.5) < 7.5) & (x < -HALF[0]))
    bench.overhead((-26, 0.5, 20), (44, 5), 1100)

    def tip(frame: int) -> tuple[float, float, float]:
        t = take.part(frame)
        x = -43 + 30.4 * (0.35 * t + 0.65 * ease(t) ** 0.9 if t > 0 else 0.35 * t)
        return x, straight(x), PORT[2] + 0.55 * (1 - ease(t)) + 0.08 * sin(frame / 7)

    bench.lead(tip, straight, 34)

    def path(frame: int) -> tuple:
        t = take.part(frame)
        x, y, z = tip(frame)
        eye = Vector((x - 0.4 - 5.2 * ease(t), y - 10.8 + 1.2 * t, 2.25 + 0.6 * t))
        # The focus leaves the plug for its port as that comes into the picture.
        sharp = Vector((x - 0.8, y - 0.3, z)).lerp(Vector((PORT[0], PORT[1], PORT[2])), ease((frame - 256) / 34))
        return eye, (x - 0.6 + 3.2 * ease(t), y + 0.8, z + 0.55), 36, sharp

    bpy.context.scene.render.motion_blur_shutter = 0.25
    take.camera(0.01, 14, path, 0.0012, lambda f: 0.03 * sin(f / 20))


def seated(frame: int) -> float:
    """How far the plug's tip is from its seat: it comes in slowly, meets the port, then snaps home at CLICK."""
    if frame >= CLICK:
        return 0.0
    if frame >= CLICK - 4:
        return 0.52 * (1 - ((frame - CLICK + 4) / 4) ** 2)
    return 0.52 + 4.4 * (1 - ease(0.10 + 0.90 * (frame - 300) / (CLICK - 4 - 300)))


def shut(frame: int) -> tuple[float, float, float]:
    return SEAT - seated(frame), PORT[1], PORT[2] + 0.02 * sin(frame / 6) * min(seated(frame), 1)


def seat(take: Take) -> None:
    start, end = (-13.4, -10.0, 4.3), (-11.7, -8.4, 3.75)
    bench = Bench(take, (-13.5, -11, 4), (-8, -1, 0), 88, loose=((-11, -3), 15, 190_000), soft=5)
    bench.light(lambda f: 0, lambda f: 0)
    bench.lead(shut, straight)
    rng = np.random.default_rng(6)
    count = 120
    a = rng.random(count) * 2 * pi
    spots = np.stack([np.full(count, PORT[0] - 0.06), PORT[1] + 1.25 * np.cos(a), PORT[2] + 0.75 * np.sin(a)], -1)
    push = np.stack([-rng.uniform(1.5, 9, count), 6 * np.cos(a) * rng.random(count), 5 * np.sin(a) * rng.random(count) + rng.uniform(1, 6, count)], -1)
    burst(bench.shapes, take, CLICK, spots, push, (0.012, 0.05), 45)
    # The shoulder of the plug catches a narrow card where it meets the port.
    bench.card((-5.6, 0.6, 11), (-9.2, -0.7, 0.2), (6, 2.6), 60)
    # A low one draws the round of the collar against its own shadow.
    bench.card((-7.9, -3.0, -0.65), (-8.9, -0.9, -0.1), (1.4, 0.35), 1.6)
    # Light off the snow under it draws its lower edge.
    area("bounce", (-10.4, -5.2, -0.6), (-8.9, -0.9, -0.2), (3.0, 0.5), 7, (0.62, 0.82, 1.0))

    def path(frame: int) -> tuple:
        t = take.part(frame)
        kick = 0.05 * pulse(frame, CLICK, 3)
        eye = blend(start, end, ease(t))
        return (
            eye + Vector((-kick, 0, kick * 0.5)),
            blend((-8.9, -0.7, 0.0), (-7.8, -0.55, 0.12), ease(min(t * 1.25, 1))),
            66,
            (PORT[0] - 0.4, PORT[1] - 0.3, 0),
        )

    take.camera(0.01, 16, path, 0.0006)


def still(flake: bpy.types.Object) -> None:
    flake.location = REST
    flake.rotation_euler = (0, 0, 0.35)


def wake(take: Take) -> None:
    start, end = Vector((-9.7, 5.6, 3.7)), Vector((-13.0, 8.6, 7.4))
    bench = Bench(take, start, REST, -29, loose=((-9, 5), 20, 130_000), light=0.75)

    def level(frame: int) -> float:
        return 0.95 * settle((frame - LIT + 1) / 6) + 0.6 * pulse(frame, LIT + 1, 5)

    def front(frame: int) -> float:
        """How far the light has run along the lid, in centimetres."""
        return 18.5 * min(max((frame - LIT - 6) / 88, 0), 1) ** 1.7

    bench.light(level, front)
    bench.lead(lambda f: (SEAT, PORT[1], PORT[2]), straight)
    flake = grown(FLAKE, frozen((0.03, 0.40)))
    still(flake)
    bench.kick(flake)
    bench.specks()
    # The nearest channel shines on the edge of the pad.
    lamp = bpy.data.lights.new("leak", "POINT")
    lamp.color, lamp.shadow_soft_size = AMBER, 0.08
    for x in np.linspace(-6.1, -4.7, 8):
        made = bpy.data.objects.new("leak", lamp)
        bpy.context.scene.collection.objects.link(made)
        made.location = (x, 1.66, HALF[2] + 0.13)
        made.visible_camera = made.visible_glossy = False
    take.key(lamp, "energy", lambda f: 0.04 * settle((front(f) - 1.0) / 1.2) if front(f) > 1 else 0.0)

    def path(frame: int) -> tuple:
        t = ease(1.08 * take.part(frame) - 0.06)
        return (
            start.lerp(end, t),
            blend((-5.35, 2.65, 1.0), (-2.7, 1.3, 0.25), t),
            80 - 34 * t,
            REST.lerp(Vector((-4.2, 1.7, 1.1)), ease((frame - LIT - 46) / 36)),
        )

    # The focus goes with the light, and the lens closes so the button stays legible.
    take.camera(0.01, lambda f: 26 + 12 * ease((f - LIT - 8) / 24), path, 0.0006)


def hero(take: Take) -> None:
    bench = Bench(take, (-26, 26, 5), (0, 0, 0), -38, loose=((-3, 3), 24, 200_000), light=0.72, flakes=((-26, -26, -1), (20, 26, 18), 2200))
    bench.light(lambda f: 1 + 0.10 * sin((f - take.first) / 20 * 2 * pi), lambda f: 30)
    made = bench.lead(lambda f: (SEAT, PORT[1], PORT[2]), straight)
    bench.shoulder(made, Vector((-9.6, PORT[1], PORT[2])), (-20.5, 19, 5.1), (-0.1, 0.5, 0.86), 900)
    # Grazing light from the side draws the bumps in the shadow of the box.
    area("low", (-62, -58, 11), (-14, -6, 0), (44, 9), 2300, (0.62, 0.81, 1.0)).visible_glossy = False
    still(grown(FLAKE, frozen((0.10, 0.85))))

    def path(frame: int) -> tuple:
        t = ease(0.12 + 0.76 * take.part(frame))
        turn = radians(126 + 22 * t)
        away = 27 - 5.0 * t
        # The aim sinks as the camera rises, or the near corner would drift to the lower edge.
        sunk = 1.5 * ease((frame - 516) / 88)
        return (away * cos(turn), away * sin(turn), 5.6 + 2.6 * t), (-1.4, 0.0, 1.55 - 0.45 * t - sunk), 30, (-5.4, 1.6, 0.8)

    bench.card((-34, -16, 9), (-7, 0, 0), (26, 9), 1500)
    # One more for the shoulder of the plug, which would sink into its port.
    bench.card((-13, -2, 14), (-9.6, -1, 0.2), (7, 5), 1300)
    bench.card((-24, 16, 7), (-8.6, -0.8, 0.2), (3, 9), 1100)
    # Low on the other side, for the edge of the recess and the flank of the plug.
    bench.card((-40, 6, 5), (-8.6, -0.9, 0), (4, 16), 2600)
    take.camera(0.01, 20, path, 0.0008)


def bent(way: list[Vector], count: int) -> list[Vector]:
    """Evenly timed points on a cubic B-spline that starts and ends at the ends of `way`."""
    row = [2 * way[0] - way[1], *way, 2 * way[-1] - way[-2]]
    points = []
    for t in np.linspace(0, len(way) - 1 - 1e-6, count):
        i, u = int(t), float(t % 1)
        weights = ((1 - u) ** 3, 3 * u**3 - 6 * u**2 + 4, -3 * u**3 + 3 * u**2 + 3 * u + 1, u**3)
        points.append(sum((w * p for w, p in zip(weights, row[i : i + 4], strict=True)), Vector((0, 0, 0))) / 6)
    return points


def desk(take: Take) -> None:
    turn = radians(9)
    bench = Bench(
        take,
        (-4, -62, 12),
        (-16, 0, 6),
        85.5,
        loose=((-14, -9), 34, 200_000),
        flakes=((-60, -45, -1), (24, 24, 22), 2600),
        light=0.75,
        powdered=0.10,
        planed=0.42,
    )
    bench.light(lambda f: 1.0, lambda f: 30)
    # The laptop keeps the moon off the snow in front of it. Light from low on the left draws the bumps there.
    bench.overhead((-16, -22, 52), (70, 26), 1900)
    area("low", (-230, -125, 41), (-8, -20, 0), (80, 14), 44_000, (0.62, 0.81, 1.0)).visible_glossy = False
    # The front of the box catches a cold card.
    bench.card((28, -72, 4), (0, -4, 0), (64, 9), 15_000)
    bench.front((-13, -56, 15), (0, -4, 0), (26, 7), 1500)
    laptop = Laptop(ASSETS / "screen/store.png", 108, glow=1.25)
    spot = Vector((-34.5, 6.0))
    laptop.root.location = (spot.x, spot.y, -0.62)
    laptop.root.rotation_euler = (0, 0, turn)
    dulled(laptop.root, 0.05)
    made = plug()
    made.location = (SEAT, PORT[1], PORT[2])
    bench.shoulder(made, Vector((-9.6, PORT[1], PORT[2])), (-10, -56, 15), (0, -0.5, 0.86), 1100)
    out = Vector((cos(turn), sin(turn), 0))
    port = Vector((spot.x, spot.y, 0.10)) + out * Laptop.WIDTH / 2 + Vector((-sin(turn), cos(turn), 0)) * 4
    other = plug()
    other.rotation_euler = (0, 0, turn + pi)
    other.location = port - out * (PLUG_SHELL - 0.03)
    cable = Cable(CORD, 30)
    near, far = Vector((SEAT - TAIL + 0.25, PORT[1], PORT[2])), port + out * (TAIL - PLUG_SHELL - 0.25)
    # It leaves the laptop to the right, turns back and enters the box from the left.
    way = [
        near,
        near + Vector((-2.4, 0, 0)),
        near + Vector((-4.6, 0.2, 0)),
        *(Vector((x, y, 0)) for x, y in ((-17.2, 2.2), (-15.4, 5.4), (-11.0, 6.4), (-7.2, 9.2), (-9.6, 13.2))),
    ]
    points = bent([*way, far + out * 3, far + out * 1.2, far], CORD)
    # Its own stiffness evens out the bends.
    soft = np.hanning(19) / np.hanning(19).sum()
    even = np.stack([np.convolve(np.pad([p[k] for p in points], 9, mode="reflect", reflect_type="odd"), soft, "valid") for k in range(3)], -1)
    points = [Vector(p) for p in even]
    # Coarse crumbs lie between and in front of the machines.
    clear = lambda x, y: ((np.abs(x) > HALF[0]) | (np.abs(y) > HALF[1])) & ((np.abs(x - spot.x) > Laptop.WIDTH / 2 + 1) | (np.abs(y - spot.y) > 12))
    grains(bench.height, bench.powder, (-14, -14), 44, 130_000, (0.05, 0.21), 21, clear)
    # A cable is too stiff to follow every bump: it rests on the higher ones.
    rest = np.array([bench.z(p.x, p.y) for p in points])
    rest = np.array([rest[max(i - 4, 0) : i + 5].max() for i in range(CORD)])
    rest = np.convolve(np.pad(rest, 6, mode="edge"), np.hanning(13) / np.hanning(13).sum(), "valid") + 0.15
    for i, p in enumerate(points):
        t = i / (CORD - 1)
        p.z += (rest[i] - p.z) * min(ease(t * 5), ease((1 - t) * 5))
    cable.shape(points)
    bench.card((-60, 60, 70), (-38, 5, 2), (60, 30), 9000)

    def path(frame: int) -> tuple:
        # Both machines first, then the screen.
        t = ease(0.05 + 0.93 * take.part(frame))
        return (
            blend((2.0, -57, 12.8), (-30.2, -26.5, 14.2), t),
            blend((-14.0, 0, 6.4), (-34.4, 10, 11.4), t),
            30.6,
            blend((-4, -3, 1), (-33, 15, 11), ease(take.part(frame) * 1.6)),
        )

    take.camera(0.01, 17, path, 0.0006)


def crowned(tile: Tile, material: bpy.types.Material, seed: int) -> None:
    """Snow left on the upper edge of a tile."""
    pitch, roll, yaw = tile.root.rotation_euler
    px, py, pz = tile.root.location
    half, corner = Tile.HALF, 1.05
    push = -half * sin(pitch)
    rng = np.random.default_rng(seed)

    def place(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        return (x - px) * cos(yaw) + (y - py) * sin(yaw), (y - py) * cos(yaw) - (x - px) * sin(yaw) - push

    def cover(x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """How much lies there: none below 0."""
        u, v = place(x, y)
        return fbm((u / 1.5).astype(np.float32), (v / 1.0).astype(np.float32), 210 + seed, 4) + 0.12 * np.tanh(u) + 0.08 - 1.2 * np.maximum(np.abs(v) - 0.2, 0)

    def top(x: np.ndarray, y: np.ndarray) -> np.ndarray:
        u, _ = place(x, y)
        round_ = corner - np.sqrt(np.maximum(corner**2 - np.maximum(np.abs(u) - half + corner, 0) ** 2, 0))
        heap = 0.30 * np.maximum(cover(x, y), 0) * rng.random(len(x)) ** 0.7
        return (pz + half * cos(pitch) * cos(roll) - u * sin(roll) - round_ + heap).astype(np.float32)

    def lies(x: np.ndarray, y: np.ndarray) -> np.ndarray:
        u, v = place(x, y)
        return (np.abs(u) < half - 0.35) & (np.abs(v) < 0.42) & (cover(x, y) > 0)

    grains(top, material, (px - push * sin(yaw), py + push * cos(yaw)), half, 40_000, (0.03, 0.11), 40 + seed, lies)


def agents(take: Take) -> None:
    icons = sorted((REPO / "linux/agent-icons").glob("*.png"))
    base = ground(None, seed=11, base=-0.5, ridges=0.30)
    rng = np.random.default_rng(5)
    radius, spread = 92.0, 8.4
    middle = (len(icons) - 1) / 2
    spots = []
    for i in range(len(icons)):
        a = (i - middle) * spread / 2 * 1.02 / radius
        spots.append(((radius + 8.0 * (i % 2)) * sin(a), 8.0 * (i % 2) + radius * (1 - cos(a)), a, i % 2))
    back = np.array([s[:2] for s in spots if s[3]], np.float32)

    def height(x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """The rear row stands on a low drift."""
        line = np.interp(x, back[:, 0], back[:, 1]).astype(np.float32)
        line = line + 2.2 * fbm(x / 4.5, y / 4.5, 33, 4)
        # The wind has cut troughs into its slope and drawn drifts out of it.
        foot = line - 8.4 + 4.6 * np.maximum(fbm(x / 7.5, y / 30, 41, 3), 0)
        ridge = SHELF * step(y, foot, foot + 6.2 + 1.8 * fbm(x / 5.5, y / 40, 42, 2)) * step(-y, -line - 14, -line - 3) * step(60 - np.abs(x), 6, 24)
        ridge = ridge + 1.7 * np.maximum(fbm((x + 0.5 * y) / 6.5, y / 17, 43, 3), 0) * step(y, line - 32, line - 17) * step(-y, -line + 9.5, -line + 14)
        z = base(x, y) + ridge * (0.92 + 0.35 * fbm(x / 5, y / 5, 31, 4))
        # Snow has blown up against each tile, more on one side.
        for px, py, a, row in spots:
            close = np.nonzero(np.maximum(np.abs(x - px), np.abs(y - py)) < 9)
            i, j = x[close], y[close]
            if not len(i):
                continue
            u, v = (i - px) * cos(a) + (j - py) * sin(a), (j - py) * cos(a) - (i - px) * sin(a)
            d = np.hypot(np.maximum(np.abs(u) - 3.0, 0), np.maximum(np.maximum(v - 0.45, -v - Tile.FRONT), 0))
            z[close] += (0.42 + 0.30 * np.tanh(u / 2) + 0.30 * fbm(i / 1.8, j / 1.8, 37, 3) + 0.12 * fbm(i / 0.5, j / 0.5, 38, 5, 0.72)) * np.exp(-d / 0.8)
            # Its surface is broken: loose lumps a few millimetres across.
            z[close] += 0.11 * np.maximum(fbm(i / 0.20, j / 0.20, 39, 3, 0.7), -0.15) * np.exp(-((d / 2.4) ** 2))
            # In front of the glass it stays below the picture.
            most = height_at(base, px, py) + SHELF * row * 0.92 + 0.75 + 0.45 * fbm(i / 1.3, j / 1.3, 44, 4) + 0.16 * np.maximum(-v - Tile.FRONT, 0)
            z[close] -= np.maximum(z[close] - most, 0) * step(-v, -0.3, 0.6) * step(4.4 - np.abs(u), 0, 1.4) * step(v, -8.5, -4.5)
        return z

    white, dust = snow(sparkle=1.8, depth=0.07), powder()
    x, y = np.meshgrid(np.linspace(-75, 75, 3200, dtype=np.float32), np.linspace(-40, 34, 1500, dtype=np.float32))
    grid("near", np.stack([x, y, threaded(height, x, y)], -1), [white])
    # The camera draws back over this part.
    x, y = np.meshgrid(np.linspace(-36, 42, 2100, dtype=np.float32), np.linspace(-79, -39.95, 1100, dtype=np.float32))
    grid("front", np.stack([x, y, threaded(height, x, y)], -1), [white])
    field(lambda a, b: height(a, b) - 0.15, center=(0, 0), count=900, material=white)
    grains(height, dust, (0, -8), 52, 200_000, size=(0.02, 0.08))
    grains(height, dust, (3, -56), 24, 160_000, (0.02, 0.09), 16)
    feet = np.array([s[:2] for s in spots], np.float32)

    def beside(x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """Loose snow lies thickest around the tiles."""
        near = np.min(np.hypot(x[:, None] - feet[None, :, 0], y[:, None] - feet[None, :, 1]), 1)
        return rng.random(len(x)) < np.exp(-((near / 6.5) ** 2))

    grains(height, dust, (0, 4), 48, 800_000, (0.02, 0.12), 14, beside)

    def against(x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """Crumbs have rolled up to the glass."""
        near = np.min(np.hypot(np.maximum(np.abs(x[:, None] - feet[None, :, 0]) - 2.4, 0), y[:, None] - feet[None, :, 1] + 1.1), 1)
        return rng.random(len(x)) < np.exp(-((near / 1.5) ** 2))

    grains(height, dust, (0, 4), 48, 900_000, (0.045, 0.17), 15, against)
    falling(grain_shapes(dust), (-60, -34, -1), (60, 26, 22), 3000, (5, 2.5, -7), (0.05, 0.15))
    way = around(82, 0.75, 0.75)
    flat_way = Vector((way.x, way.y, 0)).normalized()
    area("rim", flat_way * 70 + Vector((0, 0, 34)), (0, 0, 2), (70, 14), 9000, (0.60, 0.80, 1))
    # The snow between the rows faces away from the moon.
    area("fill", (10, -70, 40), (0, 2, 2), (60, 30), 2600, (0.55, 0.76, 1.0)).visible_glossy = False
    metal = simple("frame", (0.10, 0.105, 0.112), 0.32, 1, 0.002, 130)
    for i, (icon, (px, py, a, row)) in enumerate(zip(icons, spots, strict=True)):
        tile = Tile(icon, metal, i)
        foot = height_at(base, px, py) + SHELF * row * 0.92
        rise = foot + 2.5
        tile.root.location = (px, py, rise)
        tile.root.rotation_euler = (radians(-6) + rng.normal() * 0.038, rng.normal() * 0.035, a + rng.normal() * 0.05)
        at = MARK["tile"] + MARK["tile_step"] * i
        take.lamp(tile.glow, lambda f, at=at: 0.015 + 1.0 * settle((f - at) / 5) + 1.1 * pulse(f, at, 5))
        take.lamp(tile.rim, lambda f, at=at: 1.5 * settle((f - at) / 4) + 3 * pulse(f, at, 5))
        # Lamps in front of the glass carry the light of the frame and of the picture to the snow.
        ahead = Vector((sin(a), -cos(a), 0))
        here = Vector((px, py, 0))
        light = sum(tile.tint) / 3
        # Paler than the picture, or a green one stains the snow.
        hue = tuple(0.36 + 0.64 * c / max(*tile.tint, 1e-3) for c in tile.tint)
        for color, power, lift, deep in ((AMBER, 1.7, 0.7, 0.5), (hue, 15.0 * light, 2.1, 2.8)):
            lamp = bpy.data.lights.new("spill", "AREA")
            lamp.shape, lamp.size, lamp.size_y, lamp.color = "RECTANGLE", 4.4, deep, color
            glow = bpy.data.objects.new("spill", lamp)
            bpy.context.scene.collection.objects.link(glow)
            aim(glow, here + ahead * 1.45 + Vector((0, 0, foot + lift)), here + ahead * 3.6 + Vector((0, 0, foot - 0.8)))
            glow.visible_camera = glow.visible_glossy = glow.visible_transmission = False
            take.key(lamp, "energy", lambda f, at=at, power=power: power * (11 * settle((f - at) / 5) + 34 * pulse(f, at, 5)))
        crowned(tile, dust, i)

    def path(frame: int) -> tuple:
        # The tiles come on faster than the camera moves, so the last of them light up in the wide view.
        t = (frame - take.first) / 90
        eye, at = Vector((-37 + 44 * t, -36, 7.0)), Vector((-27 + 46 * t, 3, 4.2))
        lit = Vector((-38 + 76 * min(t, 1), 3.5, 4.0))
        out = ease((frame - take.first - 48) / 58)
        return eye.lerp(Vector((3, -80, 8.4)), out), at.lerp(Vector((0, 3, 6.0)), out), 37 - 2 * out, lit.lerp(Vector((0, 3, 4)), out)

    area("sky card", (0, -120, 90), (0, 0, 4), (160, 40), 40_000, (0.55, 0.76, 1.0)).visible_diffuse = False
    bpy.context.scene.render.motion_blur_shutter = 0.2
    take.camera(0.01, 9, path, 0.0008)


def status(take: Take) -> None:
    shown = ASSETS / "screen"
    laptop = Laptop(shown / "typed00.png", 104, pixels=True, glow=0.62)
    around(120, 0.6, 0.5)
    words = [bpy.data.images.load(str(shown / f"typed{i:02d}.png"), check_existing=True) for i in range(15)]
    answer = bpy.data.images.load(str(shown / "answer.png"))
    start, enter = MARK["type"], MARK["enter"]

    def show(frame: int) -> None:
        laptop.image.image = answer if frame >= enter else words[sum(frame >= key for key in KEYS)]

    take.each.append(show)
    bpy.context.view_layer.update()
    plane = laptop.screen.matrix_world
    wide, tall = Laptop.SCREEN

    def on(u: float, v: float, out: float) -> Vector:
        return plane @ Vector(((u - 0.5) * wide, (0.5 - v) * tall, out))

    def path(frame: int) -> tuple:
        typed = min(max((frame - start) / (enter - 6 - start), 0), 1)
        near = on(0.10 + 0.08 * typed, 0.34, 10.4 + 0.6 * typed), on(0.165 + 0.02 * typed, 0.165, 0)
        # Then it closes in on the answer, with the new prompt still in the picture.
        close = ease((frame - enter - 4) / 60)
        far = on(0.40 - 0.03 * close, 0.82 - 0.05 * close, 46.0 - 3.5 * close), on(0.475 - 0.03 * close, 0.520 - 0.005 * close, 0)
        # The camera draws back with the last letters.
        t = ease((frame - enter + 23) / 27)
        return near[0].lerp(far[0], t) + Vector((0, 0.4 * take.part(frame), 0)), near[1].lerp(far[1], t), 40, near[1].lerp(on(0.34, 0.24, 0), t)

    # The pale sky over the lake lies faintly in the screen, more to the right.
    pale = area("pale", on(1.45, -0.55, 58), on(0.85, 0.35, 0), (26, 34), 700, (0.60, 0.80, 1.0))
    pale.visible_diffuse = False
    # Short, so the letters stay legible while the camera draws back.
    bpy.context.scene.render.motion_blur_shutter = 0.25
    take.camera(0.01, 4, path, 0.0005)


def launch(take: Take) -> None:
    """The light leaves the box and runs away through the snow toward the mark."""
    beat = take.first
    seam = Seam(18.0)
    eye = Vector((-25.0, 5.6, 7.6))
    bench = Bench(
        take,
        eye,
        (20, 1, 0),
        2.5,
        loose=((4, 1), 30, 200_000),
        powdered=0.16,
        flakes=((-20, -26, -1), (60, 26, 18), 2200),
        light=0.52,
        planed=0.34,
        seam=seam,
        fine=(2300, 2300),
    )

    def front(frame: float) -> float:
        """How far the light has come. It bursts out, then gains so much speed that it seems to run evenly to the horizon."""
        t = frame - beat + 1
        return -1.0 if t < 0 else 9 * settle(t / 7, 2) + 3 * (exp(0.128 * t) - 1)

    bench.light(lambda f: 1 + 0.7 * pulse(f, beat, 9), lambda f: 30)
    take.lamp(bench.box.crest, lambda f: 9 + 4.4 * (f - beat))
    take.lamp(seam.lit, front)
    made = bench.lead(lambda f: (SEAT, PORT[1], PORT[2]), straight)
    bench.shoulder(made, Vector((-9.6, PORT[1], PORT[2])), eye, (-0.1, 0.5, 0.86), 500)
    high = lambda run: 0.7 + 0.035 * run
    place = lambda run: seam.at(run, bench.z(*seam.at(run, 0).xy) + 0.4 + high(run))
    lamps = [("front", None, 0.9), *(("wake", run, 0.55) for run in (0.5, 2, 4.5, 8, 13, 20, 30, 44, 64, 92, 132, 190, 270))]
    for name, run, share in lamps:
        lamp = bpy.data.lights.new(name, "POINT")
        lamp.color = AMBER
        glow = bpy.data.objects.new(name, lamp)
        bpy.context.scene.collection.objects.link(glow)
        glow.visible_camera = glow.visible_glossy = glow.visible_transmission = glow.visible_volume_scatter = False
        if run is None:
            lamp.shadow_soft_size = 0.4
            take.key(glow, "location", lambda f: place(max(front(f), 0)))
            take.key(lamp, "energy", lambda f, share=share: share * 230 * high(max(front(f), 0)) ** 2 if front(f) >= 0 else 0.0)
        else:
            lamp.shadow_soft_size = 0.35 * high(run)
            glow.location = place(run)
            take.key(lamp, "energy", lambda f, run=run, share=share: share * 230 * high(run) ** 2 * settle((front(f) - run) / (1 + 0.3 * run)))
    # It comes out from under the box.
    below = bpy.data.lights.new("below", "AREA")
    below.shape, below.size, below.size_y, below.color = "RECTANGLE", 0.7, 6.0, AMBER
    made = bpy.data.objects.new("below", below)
    bpy.context.scene.collection.objects.link(made)
    aim(made, (HALF[0] - 0.5, 0.2, -HALF[2] - 0.02), (HALF[0] + 3, 0.2, -2.0))
    take.key(below, "energy", lambda f: 60 * settle((f - beat + 2) / 2) * (1 + 1.6 * pulse(f, beat, 7)))
    # Grains jump as it passes.
    rng = np.random.default_rng(3)
    for run in (0.8, 1.6, 2.6, 3.8, 5.2, 7, 9, 12, 16, 21, 28, 37):
        at = next(f for f in range(beat, take.last) if front(f) >= run)
        count, size = 44, 1 + 0.03 * run
        spots = np.array([seam.at(run * rng.uniform(0.85, 1.15), 0) for _ in range(count)])
        spots[:, 1] += rng.normal(size=count) * 0.25 * size
        spots[:, 2] = [bench.z(x, y) for x, y in spots[:, :2]]
        push = np.stack([rng.uniform(0, 14, count), rng.normal(size=count) * 6, rng.uniform(5, 34, count)], -1) * size
        burst(bench.shapes, take, at, spots, push, (0.03 * size, 0.17 * size), 95 * size, int(run * 10))

    def path(frame: int) -> tuple:
        t = take.part(frame)
        way = 0.10 * t + 0.90 * max(t, 0) ** 2.6
        kick = 0.10 * pulse(frame, beat, 4) * sin((frame - beat) * 2.1)
        at = eye.lerp(Vector((12.0, 3.0, 9.4)), way) + Vector((0, 0, kick))
        return at, at + Vector((40, -2.2 - 1.2 * t, -5.0 + 0.6 * t)), 26, seam.at(8 + 60 * ease(t), 0)

    bpy.context.scene.render.motion_blur_shutter = 0.35
    take.camera(0.01, 22, path, 0.0010)
