"""The wide world, in metres: a cirque at 71.87 S 6.9 E in Antarctica from REMA elevation data, and the mark built 234 m tall on its ice.

The origin is the foot of the monument and +Y points into the cirque. land.npy and far.npy come from dem.py, wall.npz from terrain.py.
"""

from functools import partial
from math import cos, pi, sin
from typing import NamedTuple

import bmesh
import bpy
import numpy as np
from mathutils import Euler
from numpy.typing import NDArray

from kit import (
    AMBER,
    ASSETS,
    CORE,
    Graph,
    Point,
    add_mesh,
    area,
    grid,
    loft,
    place,
    rounded,
)
from snow import fbm, sastrugi, step, threaded

Field = NDArray[np.float32]

NEAR_BACK, NEAR_SIDE, NEAR_CELL = 1400, 4400, 2.0
FAR_BACK, FAR_SIDE, FAR_CELL = 12000, 16000, 10.0
LIFT = 1.15
VEIN = (-640.0, -1500.0, 0.5)
"""Left, front and cell size of the crack map from vein.py."""
WALL = (-800.0, 2600.0, 950.0, 3500.0)
"""Left, right, front and rear of the detailed wall."""

UNIT = 1.5
"""Metres per unit of docs/icon.svg."""
STEM = (44 * UNIT, 100 * UNIT, 30 * UNIT)
STEM_X = 45 * UNIT
BAR_HALF, BAR_RADIUS, BAR_Z = 67 * UNIT, 17 * UNIT, 139 * UNIT


def sample(data: Field, back: float, side: float, cell: float, x: Field, y: Field) -> Field:
    """Bilinear height at local coordinates."""
    c = np.clip((x + side) / cell - 0.5, 0, data.shape[1] - 1.001)
    r = np.clip((y + back) / cell - 0.5, 0, data.shape[0] - 1.001)
    ci, ri = c.astype(np.int64), r.astype(np.int64)
    fc, fr = c - ci, r - ri
    low = data[ri, ci] * (1 - fc) + data[ri, ci + 1] * fc
    high = data[ri + 1, ci] * (1 - fc) + data[ri + 1, ci + 1] * fc
    return low * (1 - fr) + high * fr


def attach(made: bpy.types.Object, name: str, value: Field) -> None:
    made.data.attributes.new(name, "FLOAT", "POINT").data.foreach_set("value", value.astype(np.float32).reshape(-1))


class Land:
    def __init__(self) -> None:
        self.near = np.load(ASSETS / "land.npy")
        self.far = np.load(ASSETS / "far.npy")
        self.vein = dict(np.load(ASSETS / "vein.npz"))
        self.lane = self.vein["lane"]
        zero = np.zeros(1, np.float32)
        self.walls: list[bpy.types.Object] = []
        """The ground too far away for the mark's soft lamps."""
        self.base = float(sample(self.near, NEAR_BACK, NEAR_SIDE, NEAR_CELL, zero, zero)[0])

    def ice(self, x: Field, y: Field) -> Field:
        """The surveyed surface, which near the camera is bare ice with a slight swell."""
        return (sample(self.near, NEAR_BACK, NEAR_SIDE, NEAR_CELL, x, y) - self.base) * LIFT + 0.5 * fbm(x / 85, y / 85, 71, 2)

    def near_vein(self, key: str, outside: float, x: Field, y: Field) -> Field:
        """A value from the crack map, or `outside` beyond its edges."""
        left, front, cell = VEIN
        data = self.vein[key]
        u, v = (x - left) / cell, (y - front) / cell
        value = sample(data, 0.5 * cell, 0.5 * cell, cell, x - left, y - front)
        return np.where((u > 0) & (v > 0) & (u < data.shape[1] - 1) & (v < data.shape[0] - 1), value, outside)

    def drift(self, x: Field, y: Field) -> Field:
        """Depth of the snow lying on the ice; below zero the ice is bare. The wind blows along +X."""
        broad = fbm(x / 95, y / 38, 83, 4)
        ridges = sastrugi(x / 8.5, y / 8.5)
        fine = sastrugi(x / 1.9 + 9, y / 1.9)
        cover = 0.62 * broad + 0.46 * fbm(x / 410, y / 170, 29, 3) + 0.24 * (ridges - 0.30) + 0.12 * fbm(x / 15, y / 6, 91, 4) + 0.10
        # The wind has swept the ice along the cracks.
        cover -= 0.42 * self.near_vein("swept", 0.0, x, y)
        # A lake of bare ice with a ragged shore, and calm and broken stretches beyond it.
        shore = 330 * (1 + 0.95 * fbm(x / 210, y / 160, 171, 5))
        cover -= 0.26 * np.exp(-((np.hypot(x + 30, y + 330) / np.maximum(shore, 60)) ** 4))
        broken = 0.30 + 0.70 * step(fbm(x / 150, y / 95, 175, 3), -0.16, 0.24)
        depth = np.where(cover > 0, 0.75 * np.maximum(cover, 0) ** 0.75, cover)
        # Wind planes the crust off in layers and leaves their edges standing.
        bend = 1.5 * fbm(x / 11, y / 11, 57, 4)
        layers = 4.6 * fbm(x / 6.8 + bend, y / 1.9 + bend, 43, 4)
        plates = np.floor(layers) + step(layers - np.floor(layers), 0.66, 0.97)
        small = 5.0 * fbm(x / 1.7 + bend, y / 0.55 + bend, 47, 3)
        chips = np.floor(small) + step(small - np.floor(small), 0.6, 0.96)
        depth += (
            np.clip(cover * 6, 0, 1)
            * broken
            * (
                0.24 * (ridges - 0.2)
                + 0.10 * (fine - 0.3)
                + 0.055 * fbm(x / 1.1 + bend, y / 0.45 + bend, 67, 4)
                + 0.075 * plates
                + 0.020 * chips
                + 0.012 * fbm(x / 0.4, y / 0.4, 77, 3)
            )
        )
        for side in (-1, 1):
            d = np.hypot(np.maximum(np.abs(x - side * STEM_X) - STEM[0] / 2, 0), np.maximum(np.abs(y) - STEM[2] / 2, 0))
            # Snow settles behind the stem and is scooped out on the side the wind hits.
            lee = step(x - side * STEM_X, -10, STEM[0] / 2 + 6)
            rough = fbm(x / 13, y / 13, 90, 5)
            bank = (2.6 + 4.0 * lee + 5.5 * rough) * np.exp(-d / (9 + 16 * lee)) - 2.2 * np.exp(-d / 2.2) * (1 - lee) - 0.35
            skirt = (0.9 + 2.4 * fbm(x / 21, y / 17, 95, 5)) * np.exp(-d / 42) - 0.22
            depth = np.maximum(depth, np.maximum(bank, skirt))
        return depth

    def plain(self, x: Field, y: Field) -> Field:
        ripple = 0.001 * fbm(x / 1.6, y / 0.9, 61, 3)
        return self.ice(x, y) + np.maximum(self.drift(x, y), 0) + ripple

    def height(self, x: float, y: float) -> float:
        return float(self.plain(np.array([x], np.float32), np.array([y], np.float32))[0])

    def mountains(self, hollow: float = 900) -> None:
        """The surveyed ground around, sunk where finer meshes lie on top, and the detailed wall."""
        wall, skip = np.load(ASSETS / "wall.npz"), 3
        data = self.near[::skip, ::skip]
        x, y = self.places(data, NEAR_BACK, NEAR_SIDE, NEAR_CELL * skip)
        inside = np.minimum(np.minimum(x - WALL[0], WALL[1] - x), np.minimum(y - WALL[2], WALL[3] - y))
        z = (data - self.base) * LIFT - 14 * (1 - step(np.hypot(x, y), hollow * 0.8, hollow)) - 70 * step(inside, 4, 40)
        made = grid("mountains", np.stack([x, y, z], -1), [rock_and_snow()])
        attach(made, "snow", np.maximum(wall["around"], self.apron(x, y, z)))
        self.walls.append(made)
        made = grid("wall", wall["points"], [rock_and_snow("wall")])
        attach(made, "snow", np.maximum(wall["snow"].reshape(wall["points"].shape[:-1]), self.apron(*np.moveaxis(wall["points"], -1, 0))))
        self.walls.append(made)

    @staticmethod
    def apron(x: Field, y: Field, z: Field) -> Field:
        """Snow blown up against the foot of the walls, deepest just above the ice."""
        x, y = x.astype(np.float32), y.astype(np.float32)
        return 1.15 * (1 - step(z + 55 * fbm(x / 130, y / 130, 151, 4), 15, 95))

    def beyond(self) -> None:
        data = self.far[::2, ::2]
        x, y = self.places(data, FAR_BACK, FAR_SIDE, FAR_CELL * 2)
        inside = step(np.minimum(NEAR_SIDE - np.abs(x), np.minimum(y + NEAR_BACK, 8000 - y)), -50, 250)
        z = (data - self.base) * LIFT - 160 * inside
        gx, gy = np.gradient(z, FAR_CELL * 2, axis=1), np.gradient(z, FAR_CELL * 2, axis=0)
        steep = 1 - step(1 / np.sqrt(1 + gx**2 + gy**2), 0.74, 0.93)
        # The survey is coarse out here. Steep ground gets the gullies and ribs it would have.
        z = z - steep * (55 * np.abs(threaded(lambda a, b: fbm(a / 210, b / 210, 131, 5), x, y)) - 12)
        made = grid("beyond", np.stack([x, y, z], -1), [rock_and_snow("beyond")])
        gx, gy = np.gradient(z, FAR_CELL * 2, axis=1), np.gradient(z, FAR_CELL * 2, axis=0)
        attach(made, "snow", step(1 / np.sqrt(1 + gx**2 + gy**2) + 0.10 * threaded(lambda a, b: fbm(a / 70, b / 70, 137, 4), x, y), 0.68, 0.84))
        self.walls.append(made)

    @staticmethod
    def places(data: Field, back: float, side: float, cell: float) -> tuple[Field, Field]:
        columns = (np.arange(data.shape[1], dtype=np.float32) + 0.5) * cell - side
        rows = (np.arange(data.shape[0], dtype=np.float32) + 0.5) * cell - back
        return tuple(np.meshgrid(columns, rows))

    def surface(self, name: str, x: Field, y: Field, material: bpy.types.Material) -> bpy.types.Object:
        depth = threaded(self.drift, x, y)
        z = threaded(self.ice, x, y) + np.maximum(depth, 0) + 0.001 * threaded(lambda a, b: fbm(a / 1.6, b / 0.9, 61, 3), x, y)
        made = grid(name, np.stack([x, y, z], -1), [material])
        attach(made, "drift", depth)
        for key, outside in (("off", 200.0), ("side", 200.0), ("along", 9.0), ("level", 0.0)):
            attach(made, key, self.near_vein(key, outside, x, y))
        return made

    def patch(
        self,
        eye: tuple[float, float],
        heading: float,
        spread: float,
        reach: float = 1500,
        near: float = 0.6,
        size: tuple[int, int] = (1700, 2200),
        material: bpy.types.Material | None = None,
    ) -> bpy.types.Object:
        """Fine ground fanned out from under the camera. Angles in degrees, heading 0 along +Y."""
        r = near * (reach / near) ** np.linspace(0, 1, size[0], dtype=np.float32)
        a = np.radians(heading + np.linspace(-spread / 2, spread / 2, size[1], dtype=np.float32))
        r, a = np.meshgrid(r, a, indexing="ij")
        return self.surface("patch", eye[0] + r * np.sin(a), eye[1] + r * np.cos(a), material or ground_ice(False).material)


def rock_and_snow(name: str = "land") -> bpy.types.Material:
    """Dark granite with snow where the mesh says it lies. The stone is a scanned cliff at two sizes."""
    g = Graph(name)
    at = g.coords()
    rock = ASSETS / "rock"

    def scan(kind: str, metres: float, shift: float, linear: bool) -> bpy.types.Node:
        placed = g.node("ShaderNodeMapping", {"Vector": at, "Scale": (1 / metres,) * 3, "Location": (shift, shift * 0.7, shift * 1.3)})
        made = g.image(rock / f"marble_cliff_05_{kind}_8k.jpg", placed, linear, "BOX")
        made.projection_blend = 0.25
        return made

    broad = g.noise(at, 0.006, 6, 0.6)
    large, small = scan("diff", 130, 0.0, False), scan("diff", 31, 0.37, False)
    grey = g.node("ShaderNodeRGBToBW", {0: g.mix(0.45, large, small)}).outputs[0]
    stone = g.mix(g.ramp(grey, 0.16, 0.54), (0.016, 0.015, 0.015), (0.245, 0.214, 0.194))
    stone = g.mix(g.ramp(broad, 0.38, 0.66), stone, g.mix(0.55, stone, (0.11, 0.105, 0.105)))
    relief = g.math("ADD", g.math("MULTIPLY", scan("disp", 130, 0.0, True), 5.0), g.math("MULTIPLY", scan("disp", 31, 0.37, True), 1.6))

    def joints(metres: float, wide: float, turn: Point) -> bpy.types.NodeSocket:
        """1 in the clefts between blocks that stand on end."""
        bend = g.node("ShaderNodeTexNoise", {"Vector": at, "Scale": 2.2 / metres, "Detail": 5.0}).outputs["Color"]
        bend = g.node(
            "ShaderNodeVectorMath", {0: at, 1: g.node("ShaderNodeVectorMath", {0: bend, 3: metres * 0.35}, operation="SCALE").outputs[0]}, operation="ADD"
        )
        block = g.node("ShaderNodeMapping", {"Vector": bend.outputs[0], "Rotation": turn, "Scale": (1, 1, 0.38)})
        edge = g.node("ShaderNodeTexVoronoi", {"Vector": block, "Scale": 1 / metres}, feature="DISTANCE_TO_EDGE").outputs[0]
        return g.ramp(edge, wide, wide * 0.15)

    clefts = g.math(
        "MAXIMUM", joints(46, 0.050, (0.22, 0.12, 0.5)), g.math("MULTIPLY", joints(13, 0.075, (-0.18, 0.1, 1.2)), g.ramp(broad, 0.42, 0.58, (0.25, 0.9)))
    )
    stone = g.mix(g.math("MULTIPLY", clefts, 0.75), stone, (0.012, 0.011, 0.012))
    relief = g.math("SUBTRACT", relief, g.math("MULTIPLY", clefts, 3.4))
    lies = g.node("ShaderNodeAttribute", attribute_name="snow").outputs["Fac"]
    lies = g.math("ADD", lies, g.math("MULTIPLY", g.math("SUBTRACT", g.noise(at, 0.16, 6, 0.7), 0.5), 0.34))
    # Snow fills the low parts of the stone first.
    lies = g.math("SUBTRACT", lies, g.math("MULTIPLY", g.math("SUBTRACT", scan("disp", 31, 0.37, True), 0.5), 0.45))
    # A dusting holds in the small cracks around it.
    dust = g.math("MULTIPLY", g.ramp(lies, -0.12, 0.44, (0.10, 0.75)), g.ramp(g.noise(at, 0.55, 7, 0.72), 0.49, 0.62))
    stone = g.mix(dust, stone, (0.62, 0.67, 0.72))
    face = g.principled(Base_Color=stone, Roughness=0.72, Normal=g.bump(relief, 1.0, 1.0), Specular_IOR_Level=0.35)
    soft = g.math("ADD", g.math("MULTIPLY", g.noise(at, 0.05, 5, 0.55), 5.0), g.math("MULTIPLY", g.noise(at, 0.5, 4, 0.6, (0.4, 1, 1)), 0.5))
    snow = g.principled(Base_Color=(0.84, 0.885, 0.93), Roughness=0.6, Normal=g.bump(soft, 0.8, 0.7), Specular_IOR_Level=0.3)
    lying = g.node("ShaderNodeAttribute", attribute_name="snow").outputs["Fac"]
    plain = g.node("ShaderNodeBsdfDiffuse", {"Color": g.mix(lying, (0.10, 0.09, 0.085), (0.84, 0.885, 0.93))})
    return g.surface(g.near(g.node("ShaderNodeMixShader", {0: g.ramp(lies, 0.42, 0.58), 1: face, 2: snow}), plain))


def facets(g: Graph, at: object, size: float, tilt: float, flat: bool = False) -> bpy.types.NodeSocket:
    """Height in metres over blocks about `size` across, each face leaning its own way by up to `tilt`. As a bump it breaks what the ice reflects and bends."""
    cell = g.node("ShaderNodeTexVoronoi", {"Vector": at, "Scale": 1 / size}, voronoi_dimensions="2D" if flat else "3D")
    lean = g.node("ShaderNodeVectorMath", {0: cell.outputs["Color"], 1: (0.5, 0.5, 0.5)}, operation="SUBTRACT").outputs[0]
    lean = g.node("ShaderNodeVectorMath", {0: lean, 3: 2 * tilt}, operation="SCALE").outputs[0]
    local = g.node("ShaderNodeVectorMath", {0: at, 1: cell.outputs["Position"]}, operation="SUBTRACT").outputs[0]
    return g.node("ShaderNodeVectorMath", {0: local, 1: lean}, operation="DOT_PRODUCT").outputs["Value"]


class Ice(NamedTuple):
    """The ground's material and, where it can glow, how far the light has come in the cracks and how many metres it has spread in the ice."""

    material: bpy.types.Material
    lit: bpy.types.NodeSocket | None = None
    wave: bpy.types.NodeSocket | None = None


def ground_ice(glow: bool = True) -> Ice:
    """Blue ice with snow lying on it. The eye sees into the ice: each layer of cracks is looked up where the refracted ray crosses it.

    With `glow` light runs in the cracks that vein.py drew and spreads through the ice around the mark.
    """
    g = Graph("ice field")
    at = g.coords()
    drift = g.node("ShaderNodeAttribute", attribute_name="drift").outputs["Fac"]
    toward = g.node("ShaderNodeNewGeometry").outputs["Incoming"]
    ix, iy, _ = g.split(toward)
    sx, sy = (g.math("DIVIDE", v, -1.31) for v in (ix, iy))
    down = g.math("SQRT", g.math("SUBTRACT", 1.0, g.math("ADD", g.math("MULTIPLY", sx, sx), g.math("MULTIPLY", sy, sy))))
    sx, sy = g.math("DIVIDE", sx, down), g.math("DIVIDE", sy, down)

    def below(depth: float) -> bpy.types.NodeSocket:
        shift = g.node("ShaderNodeCombineXYZ", {0: g.math("MULTIPLY", sx, depth), 1: g.math("MULTIPLY", sy, depth), 2: 0.0})
        return g.node("ShaderNodeVectorMath", {0: at, 1: shift}, operation="ADD").outputs[0]

    def flat(vector: object, stretch: Point = (1, 1, 0)) -> bpy.types.NodeSocket:
        return g.node("ShaderNodeMapping", {"Vector": vector, "Scale": stretch}).outputs[0]

    # Far away the layers lie too close together to tell apart, so their cracks widen into one veil.
    far_off = g.ramp(g.node("ShaderNodeCameraData").outputs["View Distance"], 7, 45)
    merge = g.math("SUBTRACT", 1.0, g.math("MULTIPLY", far_off, 0.86))

    def apart(vector: object, size: float, wander: float = 0.36) -> bpy.types.NodeSocket:
        """Metres to the nearest crack between cells of about `size` metres. With little `wander` the cracks run straight from fork to fork."""
        bend = g.node("ShaderNodeTexNoise", {"Vector": flat(vector), "Scale": 1.7 / size, "Detail": 6.0, "Roughness": 0.74}).outputs["Color"]
        bend = g.node("ShaderNodeVectorMath", {0: bend, 1: (0.5, 0.5, 0.5)}, operation="SUBTRACT").outputs[0]
        moved = g.node(
            "ShaderNodeVectorMath",
            {0: flat(vector), 1: g.node("ShaderNodeVectorMath", {0: bend, 3: size * wander}, operation="SCALE").outputs[0]},
            operation="ADD",
        ).outputs[0]
        edge = g.node("ShaderNodeTexVoronoi", {"Vector": flat(moved), "Scale": 1 / size}, feature="DISTANCE_TO_EDGE", voronoi_dimensions="2D").outputs[0]
        return g.math("MULTIPLY", edge, size)

    def cracks(vector: object, size: float, wide: float, soft: object = 1.0, wander: float = 0.36) -> bpy.types.NodeSocket:
        """1 on those cracks, `wide` metres to each side."""
        return g.ramp(g.math("MULTIPLY", apart(vector, size, wander), soft), wide, wide * 0.15)

    cloud = g.noise(flat(below(1.6)), 0.10, 6, 0.62)
    color = g.mix(g.ramp(cloud, 0.36, 0.72), (0.034, 0.066, 0.100), (0.130, 0.240, 0.300))
    lit, spread, wave, wash = None, None, None, None
    open_wide = apart(at, 31.0, 0.13)
    if glow:
        along, off, side = (g.node("ShaderNodeAttribute", attribute_name=name).outputs["Fac"] for name in ("along", "off", "side"))
        head = g.node("ShaderNodeValue")
        head.outputs[0].default_value = 0
        lit = head.outputs[0]
        behind = g.math("SUBTRACT", lit, along)
        # The front is brightest and settles to a low glow behind it.
        level = g.node("ShaderNodeAttribute", attribute_name="level").outputs["Fac"]
        power = g.math("MULTIPLY", g.math("MULTIPLY", g.ramp(behind, -0.002, 0.006), g.ramp(behind, 0.0, 0.032, (8.5, 0.85))), level)
        power = g.math("MULTIPLY", power, g.math("MULTIPLY", g.ramp(behind, 0.08, 0.6, (1.0, 0.40)), g.ramp(level, 0.5, 0.8, (0.55, 1.0))))
        near = power
        # A crack is wide here and nearly shut there, and cloudy ice hides parts of it.
        opening = g.ramp(g.noise(at, 0.55, 5, 0.65), 0.34, 0.66, (0.08, 1.6))
        opening = g.math("MULTIPLY", opening, g.ramp(g.noise(at, 0.085, 5, 0.66), 0.38, 0.54, (0.05, 1.1)))
        power = g.math("MULTIPLY", power, opening)
        jag = g.math(
            "ADD",
            g.math("MULTIPLY", g.math("SUBTRACT", g.noise(at, 0.42, 4, 0.65), 0.5), 1.9),
            g.math("MULTIPLY", g.math("SUBTRACT", g.noise(at, 1.9, 5, 0.6), 0.5), 0.26),
        )
        # Between two points of the mesh only the signed distance passes through zero, so close to a crack it counts.
        close = g.math("ABSOLUTE", g.math("ADD", side, jag))
        off = g.math("MULTIPLY_ADD", g.ramp(off, 2.6, 1.1), g.math("SUBTRACT", close, off), off)
        # The front burns in the crack itself, not in the ice around it.
        spread = g.math("MULTIPLY", g.math("MINIMUM", power, 1.7), g.math("EXPONENT", g.math("MULTIPLY", off, -0.36)))
        ring = g.node("ShaderNodeValue")
        # Its edge is torn by 75 m, so at 0 it would already show at the feet of the mark.
        ring.outputs[0].default_value = -200
        wave = ring.outputs[0]
        px, py, _ = g.split(at)
        away = g.math("SQRT", g.math("ADD", g.math("MULTIPLY", px, px), g.math("MULTIPLY", py, py)))
        torn = g.math("MULTIPLY", g.math("SUBTRACT", g.noise(at, 0.016, 6, 0.62), 0.5), 150.0)
        passed = g.math("SUBTRACT", g.math("ADD", wave, torn), away)
        wash = g.math("MULTIPLY", g.ramp(passed, -4, 26), g.ramp(passed, 6, 80, (1.0, 0.05)))
        # Behind the front the wide cracks keep some of its light, most near the mark, and long stretches of them stay dark.
        kept = g.math("MULTIPLY", g.ramp(passed, 0, 50), g.ramp(passed, 120, 1500, (1.8, 0.62)))
        kept = g.math("MULTIPLY", kept, g.ramp(away, 80, 900, (1.0, 0.45)))
        kept = g.math("MULTIPLY", g.math("MULTIPLY", kept, g.ramp(g.noise(at, 0.018, 4, 0.65), 0.44, 0.60)), opening)
        spread = g.math("ADD", spread, g.math("MULTIPLY", kept, g.math("EXPONENT", g.math("MULTIPLY", open_wide, -0.42))))
    shine: object = None
    # From the deepest layer up. Each has its own cracks: one pattern repeated down through the ice looks like ripples from low down.
    for depth, size, offset, tint in (
        (2.1, 12.0, 310.0, (0.24, 0.40, 0.47)),
        (1.1, 9.0, 170.0, (0.38, 0.57, 0.64)),
        (0.5, 7.0, 70.0, (0.52, 0.75, 0.81)),
        (0.12, 9.5, 0.0, (0.76, 0.89, 0.92)),
    ):
        here = g.node("ShaderNodeVectorMath", {0: below(depth), 1: (offset, offset * 0.6, 0)}, operation="ADD").outputs[0]
        large = cracks(here, size, 0.05 + 0.035 * depth, merge)
        small = g.math("MULTIPLY", cracks(here, 2.1, 0.022, merge), g.ramp(g.noise(flat(here), 0.16, 3), 0.46, 0.62))
        veil = g.math("MULTIPLY", g.math("MAXIMUM", large, small), g.ramp(g.noise(here, 1.1, 5, 0.65), 0.30, 0.62, (0.15, 0.85)))
        veil = g.math("MULTIPLY", veil, g.math("SUBTRACT", 1.0, g.math("MULTIPLY", far_off, 0.72)))
        color = g.mix(veil, color, tint)
        if glow:
            reach = g.math("ADD", spread, g.math("MULTIPLY", wash, 1.0))
            amber = g.math("MULTIPLY", veil, g.math("MULTIPLY", reach, 1.0 / (1 + depth)))
            shine = amber if shine is None else g.math("ADD", shine, amber)
    if glow:
        # Amber light in blue ice comes out green; this keeps it warm.
        around = g.math("MULTIPLY", near, g.math("EXPONENT", g.math("MULTIPLY", off, -0.045)))
        color = g.mix(g.math("MULTIPLY", g.math("ADD", around, wash), 1.6, clamp=True), color, (0.16, 0.13, 0.10))
    # Frost and blown snow stick in patches and along the cracks that reach the surface.
    tense = g.node("ShaderNodeMapping", {"Vector": at, "Rotation": (0, 0, 0.5), "Scale": (0.24, 1, 0)}).outputs[0]
    long = g.math("MULTIPLY", cracks(tense, 38.0, 0.12, wander=0.09), g.ramp(g.noise(at, 0.035, 5, 0.65), 0.40, 0.58))
    broad = g.math("MULTIPLY", g.ramp(open_wide, 0.11, 0.0165), g.ramp(g.noise(at, 0.07, 6, 0.68), 0.36, 0.60, (0.10, 1.0)))
    open_ = g.math("MAXIMUM", g.math("MAXIMUM", broad, long), g.math("MULTIPLY", cracks(at, 7.0, 0.035, wander=0.20), g.ramp(g.noise(at, 0.06, 3), 0.48, 0.66)))
    frost = g.math("ADD", g.math("MULTIPLY", g.noise(at, 0.045, 5, 0.6, (0.4, 1, 1)), 0.55), g.math("MULTIPLY", g.noise(at, 0.32, 7, 0.70, (0.4, 1, 1)), 0.50))
    frosted = g.ramp(g.math("ADD", frost, g.math("MULTIPLY", drift, 0.15)), 0.42, 0.57)
    # Between the patches the wind has combed thin frost into streaks a hand wide.
    combed = g.math(
        "MULTIPLY", g.ramp(g.noise(at, 4.6, 8, 0.74, (0.16, 1, 1)), 0.49, 0.66), g.ramp(g.noise(at, 0.21, 5, 0.65, (0.5, 1, 1)), 0.38, 0.62, (0.10, 0.95))
    )
    # The sheet broke and froze again, so each plate lies and shines a little differently.
    shift = g.node("ShaderNodeTexNoise", {"Vector": flat(at), "Scale": 0.09, "Detail": 5.0, "Roughness": 0.6}).outputs["Color"]
    moved = g.node(
        "ShaderNodeVectorMath", {0: flat(at), 1: g.node("ShaderNodeVectorMath", {0: shift, 3: 13.0}, operation="SCALE").outputs[0]}, operation="ADD"
    ).outputs[0]
    plate = g.split(g.node("ShaderNodeTexVoronoi", {"Vector": flat(moved), "Scale": 1 / 19}, voronoi_dimensions="2D").outputs["Color"])
    color = g.mix(g.ramp(plate[0], 0.45, 1.0, (0.0, 0.30)), color, (0.30, 0.44, 0.50))
    color = g.mix(g.math("MULTIPLY", frosted, 0.50), color, (0.55, 0.68, 0.74))
    color = g.mix(g.math("MULTIPLY", combed, 0.42), color, (0.66, 0.77, 0.82))
    color = g.mix(g.math("MULTIPLY", open_, 0.75), color, (0.74, 0.84, 0.88))
    frosted = g.math("MAXIMUM", g.math("MAXIMUM", frosted, g.math("MULTIPLY", combed, 0.7)), open_)
    swell = g.math("ADD", g.math("MULTIPLY", g.noise(at, 0.25, 2, 0.5), 0.0028), g.math("MULTIPLY", g.noise(at, 9, 5, 0.7), 0.0011))
    # Wind scours fine lines into it.
    swell = g.math("ADD", swell, g.math("MULTIPLY", g.noise(at, 3.2, 6, 0.72, (0.10, 1, 1)), 0.0046))
    swell = g.math("ADD", swell, g.math("MULTIPLY", combed, 0.0030))
    swell = g.math("ADD", swell, facets(g, flat(moved), 19, 0.0045, True))
    swell = g.math("SUBTRACT", swell, g.math("MULTIPLY", open_, 0.012))
    inputs: dict[str, object] = {
        "Base_Color": color,
        "Roughness": g.math("ADD", g.ramp(plate[1], 0.2, 1.0, (0.065, 0.24)), g.math("MULTIPLY", frosted, 0.36)),
        "IOR": 1.31,
        "Specular_IOR_Level": 0.5,
        "Normal": g.bump(swell, 1.0, 1.0),
    }
    if glow:
        # Frost and cloudy patches on top hide parts of the light.
        bared = g.ramp(frosted, 0.0, 1.0, (1.0, 0.30))
        core = g.math("MULTIPLY", power, g.math("EXPONENT", g.math("MULTIPLY", off, -9.0)))
        core = g.math("ADD", core, g.math("MULTIPLY", kept, g.math("EXPONENT", g.math("MULTIPLY", open_wide, -13.0))))
        core = g.math("MULTIPLY", core, bared)
        within = g.math("MULTIPLY", wash, g.ramp(cloud, 0.47, 0.76, (0.015, 0.80)))
        shine = g.math("ADD", g.math("MULTIPLY", shine, 1.9), g.math("MULTIPLY", spread, 0.045))
        shine = g.math("ADD", g.math("MULTIPLY", g.math("ADD", shine, within), bared), g.math("MULTIPLY", core, 9.5))
        inputs["Emission_Color"] = g.mix(g.ramp(core, 0.4, 2.2), AMBER, CORE)
        inputs["Emission_Strength"] = shine
    bare = g.principled(**inputs)
    fine, grain = g.noise(at, 5.5, 6, 0.65, (0.5, 1, 1)), g.noise(at, 60, 3, 0.7)
    # The wind runs along X and leaves shallow grooves.
    groove = g.noise(at, 11, 5, 0.7, (0.22, 1, 1))
    bump = g.math("ADD", g.math("MULTIPLY", fine, 0.034), g.math("ADD", g.math("MULTIPLY", groove, 0.058), g.math("MULTIPLY", grain, 0.005)))
    bump = g.bump(bump, 1.0, 0.95)
    powder: dict[str, object] = {
        "Base_Color": g.mix(fine, (0.78, 0.84, 0.90), (0.90, 0.935, 0.96)),
        "Roughness": 0.55,
        "Normal": bump,
        "Specular_IOR_Level": 0.35,
    }
    if glow:
        g.dim()
        # Thin snow lets more of the light below through.
        through = g.ramp(drift, 0.5, 0.0, (0.02, 0.35))
        powder["Emission_Color"] = AMBER
        powder["Emission_Strength"] = g.math("ADD", g.math("MULTIPLY", spread, through), g.math("MULTIPLY", wash, through))
    lying = g.ramp(g.math("ADD", drift, g.math("MULTIPLY", g.math("SUBTRACT", g.noise(at, 3.0, 5, 0.7, (0.45, 1, 1)), 0.5), 0.10)), -0.004, 0.012)
    seen = g.node("ShaderNodeMixShader", {0: lying, 1: bare, 2: g.principled(**powder)})
    far = g.node("ShaderNodeBsdfDiffuse", {"Color": g.mix(g.ramp(drift, -0.01, 0.02), (0.10, 0.17, 0.21), (0.84, 0.89, 0.93))})
    return Ice(g.surface(g.near(seen, far)), lit, wave)


def bodies(g: Graph, at: object, split: float) -> tuple:
    """What glacier ice holds, from tens of metres down to hand size: broad density, clouded layers, seams and trapped air. `split` scales the seams."""
    broad = g.noise(at, 0.022, 5, 0.55)
    warp = g.node("ShaderNodeTexNoise", {"Vector": at, "Scale": 0.045, "Detail": 7.0, "Roughness": 0.62}).outputs["Color"]
    bent = g.node(
        "ShaderNodeVectorMath", {0: at, 1: g.node("ShaderNodeVectorMath", {0: warp, 3: 17.0}, operation="SCALE").outputs[0]}, operation="ADD"
    ).outputs[0]

    def seam(scale: float, wide: float, tall: float, lean: float) -> bpy.types.NodeSocket:
        """1 on the walls between cells, which stand taller than wide and lean over."""
        turned = g.node("ShaderNodeMapping", {"Vector": bent, "Rotation": (lean, lean * 0.6, 0), "Scale": (1, 1, tall)})
        edge = g.node("ShaderNodeTexVoronoi", {"Vector": turned, "Scale": scale * split}, feature="DISTANCE_TO_EDGE").outputs[0]
        return g.ramp(edge, wide, wide * 0.1)

    some, few = g.noise(at, 0.05, 4, 0.6), g.noise(at, 0.11, 4, 0.6)
    long = g.math("MULTIPLY", seam(0.030, 0.012, 0.40, 0.35), g.ramp(some, 0.40, 0.52))
    middle = g.math("MULTIPLY", seam(0.095, 0.016, 0.55, -0.25), g.ramp(some, 0.46, 0.60))
    hair = g.math("MULTIPLY", seam(0.33, 0.022, 0.70, 0.2), g.ramp(few, 0.46, 0.62))
    seams = g.math("MAXIMUM", long, g.math("MAXIMUM", g.math("MULTIPLY", middle, 0.75), g.math("MULTIPLY", hair, 0.6)))
    thick = g.ramp(g.noise(bent, 0.030, 6, 0.62, (0.22, 0.22, 1.5)), 0.50, 0.72)
    thin = g.math("MULTIPLY", g.ramp(g.noise(bent, 0.16, 5, 0.65, (0.10, 0.10, 2.2)), 0.52, 0.66), g.ramp(broad, 0.42, 0.60))
    air = g.math("MULTIPLY", g.ramp(g.noise(at, 1.5, 4, 0.75), 0.60, 0.72), g.ramp(few, 0.44, 0.60))
    cloudy = g.math("MAXIMUM", g.math("MULTIPLY", thick, 0.85), g.math("MAXIMUM", g.math("MULTIPLY", thin, 0.7), g.math("MULTIPLY", air, 0.8)))
    return broad, cloudy, seams


def leaning(g: Graph, at: object) -> bpy.types.NodeSocket:
    """Coordinates that make blocks taller than wide and bend their edges."""
    bend = g.node("ShaderNodeTexNoise", {"Vector": at, "Scale": 0.10, "Detail": 4.0}).outputs["Color"]
    moved = g.node(
        "ShaderNodeVectorMath", {0: at, 1: g.node("ShaderNodeVectorMath", {0: bend, 3: 5.0}, operation="SCALE").outputs[0]}, operation="ADD"
    ).outputs[0]
    return g.node("ShaderNodeMapping", {"Vector": moved, "Rotation": (0.25, -0.18, 0), "Scale": (1, 1, 0.5)}).outputs[0]


def stem_ice(shift: float = 0.0) -> tuple[bpy.types.Material, bpy.types.NodeSocket]:
    """Glacier ice standing on end: clear blue with clouded layers, long fractures and rime. The socket is how high the light has climbed, in metres."""
    g = Graph("stem")
    # World position, so the two stems differ.
    at = g.node("ShaderNodeNewGeometry").outputs["Position"]
    _, _, z = g.split(at)
    nx, _, nz = g.split(g.node("ShaderNodeNewGeometry").outputs["Normal"])
    placed = g.node("ShaderNodeVectorMath", {0: at, 1: (1 if shift > 0 else -1, 1, 1)}, operation="MULTIPLY").outputs[0]
    placed = g.node("ShaderNodeVectorMath", {0: placed, 1: (shift, shift * 0.6, shift * 1.7)}, operation="ADD").outputs[0]
    broad, cloudy, seams = bodies(g, placed, 1.0)
    color = g.mix(cloudy, (0.100, 0.215, 0.275), (0.470, 0.590, 0.640))
    color = g.mix(g.math("MULTIPLY", seams, 0.8), color, (0.86, 0.92, 0.94))
    crust = g.math("ADD", g.math("MULTIPLY", g.noise(at, 0.13, 6, 0.62), 0.5), g.math("MULTIPLY", g.noise(at, 1.15, 8, 0.72), 0.5))
    rime = g.math("ADD", g.math("MULTIPLY", nz, 1.5), g.math("ADD", g.math("MULTIPLY", nx, -0.12), g.math("MULTIPLY", g.math("SUBTRACT", crust, 0.5), 1.1)))
    rime = g.ramp(
        g.math(
            "ADD",
            rime,
            g.math("ADD", g.math("MULTIPLY", g.ramp(z, 24, 0), g.ramp(crust, 0.44, 0.60, (0.0, 0.55))), g.ramp(z, STEM[1] - 9, STEM[1] - 1, (0.0, 0.26))),
        ),
        0.20,
        0.44,
    )
    relief = g.math(
        "ADD",
        g.math("ADD", g.math("MULTIPLY", g.noise(at, 0.14, 4, 0.5), 0.75), g.math("MULTIPLY", g.noise(at, 0.55, 6, 0.62), 0.40)),
        g.math("ADD", g.math("MULTIPLY", g.noise(at, 2.6, 5, 0.65), 0.07), g.math("MULTIPLY", seams, -0.35)),
    )
    # The ice broke along planes at two sizes.
    relief = g.math("ADD", relief, g.math("ADD", facets(g, leaning(g, placed), 13, 0.20), facets(g, leaning(g, placed), 3.6, 0.12)))
    relief = g.math("ADD", relief, facets(g, leaning(g, placed), 1.1, 0.08))
    edge = g.node("ShaderNodeBevel", {"Radius": 0.5}, samples=4)
    climb = g.node("ShaderNodeValue")
    # The fractures run up to 110 m ahead of it.
    climb.outputs[0].default_value = -120
    uneven = g.math("MULTIPLY", g.math("SUBTRACT", g.noise(placed, 0.028, 6, 0.62, (1, 1, 0.35)), 0.5), 110.0)
    reached = g.math("SUBTRACT", climb.outputs[0], g.math("ADD", z, uneven))
    # Fractures lead the light ahead of the ice between them.
    ahead = g.ramp(g.math("ADD", reached, 34.0), -4, 14)
    level = g.math("MULTIPLY", g.ramp(reached, -10, 34), g.ramp(reached, 4, 90, (1.0, 0.10)))
    lines = g.math("MULTIPLY", ahead, g.ramp(reached, 4, 90, (2.4, 0.62)))
    # Dense ice holds the light back in places.
    dense = g.ramp(g.noise(placed, 0.021, 5, 0.6, (1, 1, 0.55)), 0.41, 0.60, (0.20, 1.12))
    level, lines = g.math("MULTIPLY", level, dense), g.math("MULTIPLY", lines, g.math("ADD", 0.25, g.math("MULTIPLY", dense, 0.75)))
    # Bubbles froze in thin layers.
    strata = g.ramp(g.noise(placed, 0.42, 6, 0.70, (0.35, 0.35, 1.6)), 0.38, 0.62, (0.42, 1.35))
    level = g.math("MULTIPLY", level, strata)
    # Fractures and clouded layers scatter the light inside, so they are where it shows.
    depth = g.noise(placed, 0.034, 6, 0.62)
    inner = g.math(
        "ADD", g.math("MULTIPLY", level, g.math("MULTIPLY", g.ramp(depth, 0.52, 0.76), 0.022)), g.math("MULTIPLY", lines, g.math("MULTIPLY", seams, 4.4))
    )
    normal = g.bump(relief, 1.0, 0.8, edge)
    # Amber light turns green in blue ice, so where it has come the ice is a little greyer.
    warm = g.ramp(reached, -8, 10, (0.0, 0.07))
    solid = g.principled(
        Base_Color=g.mix(g.math("MULTIPLY", warm, 0.8), color, g.mix(g.math("MULTIPLY", cloudy, dense), (0.12, 0.125, 0.13), (0.60, 0.58, 0.54))),
        Roughness=0.2,
        IOR=1.31,
        Normal=normal,
        Subsurface_Weight=0.8,
        Subsurface_Radius=(0.6, 1.3, 1.8),
        Subsurface_Scale=2.0,
        Emission_Color=AMBER,
        Emission_Strength=inner,
    )
    see = g.principled(
        Base_Color=g.mix(warm, g.mix(broad, (0.50, 0.76, 0.86), (0.72, 0.90, 0.95)), g.mix(broad, (0.52, 0.63, 0.68), (0.90, 0.90, 0.87))),
        Roughness=g.math("ADD", 0.05, g.math("MULTIPLY", g.ramp(crust, 0.42, 0.68), 0.26)),
        IOR=1.31,
        Normal=normal,
        Transmission_Weight=1.0,
    )
    clear = g.node("ShaderNodeMixShader", {0: g.math("MAXIMUM", g.math("MULTIPLY_ADD", cloudy, 0.40, 0.10), g.math("MULTIPLY", seams, 0.85)), 1: see, 2: solid})
    rough = g.math("ADD", g.math("MULTIPLY", g.noise(at, 0.8, 7, 0.68), 0.55), g.math("MULTIPLY", crust, 1.0))
    white = g.principled(
        Base_Color=(0.85, 0.895, 0.935),
        Roughness=0.6,
        Normal=g.bump(rough, 1.0, 0.8, edge),
        Emission_Color=AMBER,
        Emission_Strength=g.math("MULTIPLY", level, g.ramp(rough, 0.5, 1.0, (0.0, 0.05))),
    )
    g.dim()
    return (
        g.surface(g.near(g.node("ShaderNodeMixShader", {0: rime, 1: clear, 2: white}), g.node("ShaderNodeBsdfDiffuse", {"Color": (0.45, 0.58, 0.64)}))),
        climb.outputs[0],
    )


def broken_ice() -> bpy.types.Material:
    """Blocks that fell from the stems: clear blue inside, dusted with snow on top."""
    g = Graph("broken ice")
    at = g.node("ShaderNodeNewGeometry").outputs["Position"]
    _, _, up = g.split(g.node("ShaderNodeNewGeometry").outputs["Normal"])
    cloud = g.noise(at, 0.55, 6, 0.65)
    relief = g.math("ADD", g.math("MULTIPLY", g.noise(at, 1.4, 5, 0.6), 0.22), g.math("MULTIPLY", facets(g, at, 0.9, 0.22), 1.0))
    normal = g.bump(relief, 1.0, 0.8, g.node("ShaderNodeBevel", {"Radius": 0.10}, samples=4))
    ice = g.principled(
        Base_Color=g.mix(g.ramp(cloud, 0.38, 0.68), (0.50, 0.60, 0.64), (0.82, 0.87, 0.90)),
        Roughness=g.ramp(cloud, 0.40, 0.70, (0.08, 0.38)),
        IOR=1.31,
        Normal=normal,
        Transmission_Weight=0.35,
    )
    snow = g.principled(Base_Color=(0.85, 0.895, 0.935), Roughness=0.6, Normal=g.bump(g.noise(at, 2.2, 6, 0.68), 0.25, 0.8))
    lies = g.ramp(g.math("ADD", up, g.math("MULTIPLY", g.math("SUBTRACT", g.noise(at, 0.8, 6, 0.65), 0.5), 1.6)), 0.16, 0.58)
    g.dim()
    return g.surface(g.near(g.node("ShaderNodeMixShader", {0: lies, 1: ice, 2: snow}), g.node("ShaderNodeBsdfDiffuse", {"Color": (0.60, 0.72, 0.78)})))


def lamp_ice() -> tuple[bpy.types.Material, bpy.types.NodeSocket]:
    """The ice of the dots and the bar, lit from inside. It shows only while its light, the socket, is on."""
    g = Graph("lamp ice")
    at = g.node("ShaderNodeNewGeometry").outputs["Position"]
    power = g.node("ShaderNodeValue")
    power.outputs[0].default_value = 0
    _, cloudy, seams = bodies(g, at, 1.25)
    crust = g.noise(at, 0.16, 6, 0.6)
    relief = g.math(
        "ADD",
        g.math("ADD", g.math("MULTIPLY", g.noise(at, 0.16, 4, 0.5), 0.60), g.math("MULTIPLY", g.noise(at, 0.7, 6, 0.62), 0.30)),
        g.math("MULTIPLY", seams, -0.35),
    )
    planes = leaning(g, at)
    relief = g.math("ADD", relief, g.math("ADD", facets(g, planes, 9, 0.34), facets(g, planes, 3.0, 0.16)))
    normal = g.bump(relief, 1.0, 0.8)
    facing = g.node("ShaderNodeLayerWeight", {"Blend": 0.5}).outputs["Facing"]
    # The light is in the middle, so the ice dims toward the outline, more where it is thick.
    thick = g.math("MULTIPLY", g.math("SUBTRACT", g.noise(at, 0.032, 4, 0.6), 0.5), 1.5)
    inside = g.ramp(g.math("ADD", facing, thick), 1.0, 0.25, (0.30, 1.0))
    glow = g.math("ADD", g.math("ADD", 0.20, g.math("MULTIPLY", cloudy, 0.85)), g.math("MULTIPLY", seams, 2.4))
    solid = g.principled(
        Base_Color=g.mix(cloudy, (0.30, 0.34, 0.36), (0.62, 0.66, 0.68)),
        Roughness=0.2,
        IOR=1.31,
        Normal=normal,
        Emission_Color=g.mix(g.math("MULTIPLY", seams, 0.35), AMBER, CORE),
        Emission_Strength=g.math("MULTIPLY", power.outputs[0], g.math("MULTIPLY", inside, glow)),
    )
    # Old breaks hold less light and darken toward one side.
    edge = g.node("ShaderNodeTexVoronoi", {"Vector": planes, "Scale": 1 / 15}, feature="DISTANCE_TO_EDGE").outputs[0]
    sheet = g.math("MULTIPLY", g.ramp(edge, 0.16, 0.0), g.ramp(g.noise(at, 0.05, 4, 0.6), 0.40, 0.58, (0.15, 0.95)))
    see = g.principled(
        Base_Color=g.mix(sheet, (0.93, 0.90, 0.85), (0.56, 0.38, 0.19)),
        Roughness=g.math("ADD", 0.04, g.math("MULTIPLY", g.ramp(crust, 0.42, 0.68), 0.20)),
        # Less than ice has, or the round ends bend the light away behind a hard line.
        IOR=1.10,
        Normal=normal,
        Transmission_Weight=1.0,
    )
    share = g.math("ADD", 0.42, g.math("MAXIMUM", g.math("MULTIPLY", cloudy, 0.45), g.math("MULTIPLY", seams, 0.6)))
    ice = g.node("ShaderNodeMixShader", {0: share, 1: see, 2: solid})
    there = g.ramp(power.outputs[0], 0.0, 0.12)
    g.dim()
    return g.surface(g.node("ShaderNodeMixShader", {0: there, 1: g.node("ShaderNodeBsdfTransparent"), 2: ice})), power.outputs[0]


def ember() -> tuple[bpy.types.Material, bpy.types.NodeSocket, bpy.types.NodeSocket, bpy.types.NodeSocket]:
    """The light inside the dots and the bar, with slow currents. Returns its power, the time in seconds and how many metres from the middle a crest of light stands."""
    g = Graph("ember")
    at = g.node("ShaderNodeNewGeometry").outputs["Position"]
    power, clock = g.node("ShaderNodeValue"), g.node("ShaderNodeValue")
    power.outputs[0].default_value = clock.outputs[0].default_value = 0
    moved = g.node(
        "ShaderNodeVectorMath",
        {0: at, 1: g.node("ShaderNodeCombineXYZ", {0: g.math("MULTIPLY", clock.outputs[0], 3.0), 2: g.math("MULTIPLY", clock.outputs[0], 1.2)})},
        operation="ADD",
    ).outputs[0]
    facing = g.node("ShaderNodeLayerWeight", {"Blend": 0.5}).outputs["Facing"]
    flow = g.math("MULTIPLY", g.ramp(g.noise(moved, 0.045, 4, 0.55, (0.5, 1, 1)), 0.30, 0.70, (0.72, 1.15)), g.ramp(facing, 1.0, 0.2, (0.25, 1.0)))
    strength = g.math("MULTIPLY", power.outputs[0], g.ramp(flow, 0, 1.2, (0.4, 6.0)))
    crest = g.node("ShaderNodeValue")
    crest.outputs[0].default_value = -200
    off = g.math("DIVIDE", g.math("SUBTRACT", g.math("ABSOLUTE", g.split(at)[0]), crest.outputs[0]), 11.0)
    strength = g.math("MULTIPLY", strength, g.math("MULTIPLY_ADD", g.math("EXPONENT", g.math("MULTIPLY", g.math("MULTIPLY", off, off), -1.0)), 3.5, 1.0))
    light = g.node("ShaderNodeEmission", {"Color": g.mix(g.ramp(flow, 0.4, 1.1), AMBER, CORE), "Strength": strength})
    # It has no edge: it thins out toward its outline.
    ragged = g.math("ADD", facing, g.math("MULTIPLY", g.math("SUBTRACT", g.noise(moved, 0.050, 6, 0.66), 0.5), 1.75))
    there = g.math("MULTIPLY", g.ramp(power.outputs[0], 0.0, 0.12), g.ramp(ragged, 1.0, 0.12))
    # Clear ice runs through it.
    there = g.math("MULTIPLY", there, g.ramp(g.noise(at, 0.075, 5, 0.66, (0.8, 1, 1.3)), 0.37, 0.50, (0.10, 1.0)))
    g.dim()
    return (
        g.surface(g.node("ShaderNodeMixShader", {0: there, 1: g.node("ShaderNodeBsdfTransparent"), 2: light})),
        power.outputs[0],
        clock.outputs[0],
        crest.outputs[0],
    )


def filaments(side: int, seed: int) -> tuple[bpy.types.Object, bpy.types.NodeSocket]:
    """Light forking upward inside a stem like a slow discharge. The socket is how high it has climbed, in metres."""
    rng = np.random.default_rng(seed)
    width, height, depth = STEM
    curve = bpy.data.curves.new("filament", "CURVE")
    curve.dimensions, curve.bevel_depth, curve.bevel_resolution = "3D", 1.0, 1

    def grow(at: np.ndarray, lean: np.ndarray, thick: float, reach: float) -> None:
        points, sizes = [at.copy()], [thick]
        while at[2] < reach:
            lean = 0.80 * lean + rng.normal(size=2) * 0.30
            length = rng.uniform(1.6, 5.0)
            at = at + np.array([lean[0] * length, lean[1] * length * 0.7, length])
            for k, limit in ((0, width / 2 - 4), (1, depth / 2 - 3)):
                if abs(at[k]) > limit:
                    at[k], lean[k] = np.sign(at[k]) * limit, -lean[k] * 0.6
            points.append(at.copy())
            sizes.append(max(thick * (1 - 0.75 * at[2] / height), 0.05))
            if thick > 0.08 and rng.random() < 0.30:
                grow(at.copy(), lean + rng.normal(size=2) * 0.9, thick * 0.55, min(at[2] + rng.uniform(12, 60), height - 4))
        line = curve.splines.new("POLY")
        line.points.add(len(points) - 1)
        for point, spot, size in zip(line.points, points, sizes, strict=True):
            point.co, point.radius = (*spot, 1), size

    for _ in range(3):
        grow(np.array([rng.uniform(-0.25, 0.25) * width, rng.uniform(-0.2, 0.2) * depth, -2.0]), np.zeros(2), 0.42, height - rng.uniform(4, 20))
    made = bpy.data.objects.new("filament", curve)
    bpy.context.scene.collection.objects.link(made)
    made.location = (side * STEM_X, 0, 0)
    g = Graph("filament")
    _, _, z = g.split(g.coords())
    climb = g.node("ShaderNodeValue")
    climb.outputs[0].default_value = -40
    reached = g.math("SUBTRACT", climb.outputs[0], z)
    level = g.math("MULTIPLY", g.ramp(reached, 0, 6), g.ramp(reached, 2, 42, (5.0, 0.05)))
    g.dim()
    curve.materials.append(g.surface(g.node("ShaderNodeEmission", {"Color": g.mix(0.24, AMBER, CORE), "Strength": level})))
    return made, climb.outputs[0]


def ball(side: int, material: bpy.types.Material, size: float = 1.012) -> tuple[bpy.types.Object, bpy.types.ShapeKey]:
    """One dot of the mark. Its shape key draws the inner end to the middle and leaves it round.

    By default it is slightly larger than the bar, which would otherwise lie on the same surface.
    """
    outer, radius = BAR_HALF - BAR_RADIUS, BAR_RADIUS * size
    rings = [(radius * cos(a), radius * sin(a)) for a in np.linspace(-pi / 2, pi / 2, 49)]
    # Two rings meet at the middle, one for each end.
    rings = [*rings[:24], (radius, -0.03), (radius, 0.03), *rings[25:]]
    around = 96
    turn = np.linspace(0, 2 * pi, around, endpoint=False)
    points = [(side * (outer + x), r * cos(b), r * sin(b)) for r, x in rings for b in turn]
    drawn = [(side * (outer + x - (outer - radius if i < 25 else 0)), r * cos(b), r * sin(b)) for i, (r, x) in enumerate(rings) for b in turn]
    faces = [
        (i * around + k, i * around + (k + 1) % around, (i + 1) * around + (k + 1) % around, (i + 1) * around + k)
        for i in range(len(rings) - 1)
        for k in range(around)
    ]
    made = add_mesh("dot", points, faces if side > 0 else [tuple(reversed(f)) for f in faces], [material])
    made.location = (0, 0, BAR_Z)
    made.shape_key_add(name="apart")
    key = made.shape_key_add(name="drawn")
    key.data.foreach_set("co", np.array(drawn, np.float32).reshape(-1))
    return made, key


def bar(size: float, material: bpy.types.Material) -> bpy.types.Object:
    outer, radius = BAR_HALF - BAR_RADIUS, BAR_RADIUS * size
    rings = [
        ([(radius * cos(a) * cos(b), radius * cos(a) * sin(b)) for b in np.linspace(0, 2 * pi, 96, endpoint=False)], side * outer + radius * sin(a))
        for side, turns in ((-1, np.linspace(-pi / 2, 0, 25)), (1, np.linspace(0, pi / 2, 25)))
        for a in turns
    ]
    made = loft("bar", rings, [material], lambda a, b, c: (c, a, b), (False, False))
    made.location = (0, 0, BAR_Z)
    return made


def pieces(count: int = 96) -> list[tuple[np.ndarray, np.ndarray]]:
    """Shapes of broken ice about 1 across: corners and triangles of each."""
    rng = np.random.default_rng(58)
    out = []
    for _ in range(count):
        edit = bmesh.new()
        # Some broke clean, others are worn at every corner.
        hull = bmesh.ops.convex_hull(edit, input=[edit.verts.new(p) for p in rng.uniform(-1, 1, (rng.integers(14, 90), 3))])
        inner = {v for key in ("geom_interior", "geom_unused") for v in hull[key] if isinstance(v, bmesh.types.BMVert)}
        bmesh.ops.delete(edit, geom=list(inner), context="VERTS")
        edit.verts.index_update()
        out.append((np.array([v.co for v in edit.verts]), np.array([[v.index for v in f.verts] for f in edit.faces])))
        edit.free()
    return out


def plates(count: int = 60) -> list[tuple[np.ndarray, np.ndarray]]:
    """Flat slabs about 2 across and 2 thick, with broken edges: corners and triangles of each."""
    rng = np.random.default_rng(59)
    out = []
    for _ in range(count):
        # A few straight breaks, each chipped.
        angle = np.sort((np.arange(6) + rng.uniform(-0.38, 0.38, 6)) * pi / 3)
        corners = np.stack([np.cos(angle), np.sin(angle)], -1) * rng.uniform(0.70, 1.05, 6)[:, None]
        t = np.arange(0, 1, 0.2)[:, None]
        rim = np.concatenate([a + (b - a) * t for a, b in zip(corners, np.roll(corners, -1, 0), strict=True)])
        ring = len(rim)
        # Top edge, a ledge below it, bottom edge.
        levels = ((1.0, 0.018, 0.96), (0.72, 0.030, 1.0), (-0.1, 0.045, 1.0), (-1.0, 0.040, 0.93))
        rows = [np.column_stack([rim * size + rng.normal(size=(ring, 2)) * rough, z + rng.normal(size=ring) * 0.05]) for z, rough, size in levels]
        points = np.concatenate([*rows, [[0, 0, 1.0], [0, 0, -1.0]]])
        i = np.arange(ring)
        j = (i + 1) % ring
        faces = [np.stack([i, j, np.full(ring, ring * len(levels))], -1)]
        for k in range(len(levels) - 1):
            a, b = k * ring, (k + 1) * ring
            faces += [np.stack([a + i, b + i, b + j], -1), np.stack([a + i, b + j, a + j], -1)]
        last = ring * (len(levels) - 1)
        faces.append(np.stack([last + j, last + i, np.full(ring, len(points) - 1)], -1))
        out.append((points, np.concatenate(faces)))
    return out


def strew(
    name: str,
    land: Land,
    rng: np.random.Generator,
    spots: np.ndarray,
    sizes: np.ndarray,
    sunk: tuple[float, float],
    lean: float,
    material: bpy.types.Material,
    flat: bool = False,
) -> bpy.types.Object:
    """Broken ice at `spots`, `sizes` metres across. `sunk` is the range of heights of a piece's middle over the ground, in sizes."""
    shapes, count = plates() if flat else pieces(), len(spots)
    thick = (0.07, 0.17) if flat else (0.22, 0.5)
    z = land.plain(spots[:, 0].astype(np.float32), spots[:, 1].astype(np.float32)) + sizes * rng.uniform(*sunk, count)
    stretch = np.stack([np.ones(count), rng.uniform(0.5, 0.9, count), rng.uniform(*thick, count)], -1) * sizes[:, None]
    turns = np.stack([rng.normal(size=count) * lean, rng.normal(size=count) * lean, rng.uniform(0, 2 * pi, count)], -1)
    points, faces, first = [], [], 0
    for x, y, high, wide, turn, shape in zip(*spots.T, z, stretch, turns, rng.integers(len(shapes), size=count), strict=True):
        corners, triangles = shapes[shape]
        points.append(corners * wide @ np.array(Euler(turn).to_matrix()).T + (x, y, high))
        faces.append(triangles + first)
        first += len(corners)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(np.concatenate(points), [], np.concatenate(faces))
    return place(mesh, [material], False)


def ridges(land: Land, material: bpy.types.Material) -> None:
    """Pressure ridges: the sheet has cracked in arcs around the weight of the stems and pushed slabs up along them."""
    rng = np.random.default_rng(77)
    spots, sizes = [], []
    for radius, start, length in ((92, -2.75, 0.75), (118, -1.35, 0.95), (150, -2.30, 0.50), (176, -0.75, 0.60), (205, -2.95, 0.65), (230, -1.55, 0.40)):
        turns = np.arange(0, length, 0.55 / radius)
        along, row = (turns * radius).astype(np.float32), np.full(len(turns), radius, np.float32)
        shift = 26 * fbm(along / 45, row, 160, 5)
        heap = np.clip(1.3 * fbm(along / 16, row, 163, 4) + 0.45, 0, 1) * np.sin(pi * turns / length) ** 0.5
        each = np.repeat(np.arange(len(turns)), rng.poisson(1.5 * heap))
        high = heap[each]
        away = radius + shift[each] + rng.normal(size=len(each)) * (1.0 + 2.2 * high)
        spots.append(np.stack([away * np.cos(start + turns[each]), away * np.sin(start + turns[each])], -1))
        sizes.append(np.clip(rng.lognormal(0.25, 0.70, len(each)), 0.3, 6.5) * (0.5 + 0.7 * high))
    spots, sizes = np.concatenate(spots), np.concatenate(sizes)
    clear = land.near_vein("swept", 0.0, spots[:, 0].astype(np.float32), spots[:, 1].astype(np.float32)) <= 0.35
    strew("ridges", land, rng, spots[clear], sizes[clear], (-0.10, 0.20), 0.50, material, True)


def floes(land: Land, eye: tuple[float, float], heaps: list[tuple[float, float, float]], material: bpy.types.Material) -> None:
    """Slabs that the shore ice has pushed up. `heaps` gives the heading in degrees, distance and largest slab of each heap seen from `eye`.

    Smaller pieces lie farther out, most of them on the side of the camera.
    """
    rng = np.random.default_rng(83)
    spots, sizes = [], []
    for heading, away, largest in heaps:
        count = int(260 * largest)
        size = np.maximum(largest * rng.random(count) ** 7, 0.06)
        size[:3] = largest * np.array((1.0, 0.7, 0.5))
        loose = rng.normal(size=(count, 2)) * (0.5 + 2.4 * largest * (1 - size / largest) ** 3)[:, None]
        way = np.radians(heading)
        ahead, right = np.array((np.sin(way), np.cos(way))), np.array((np.cos(way), -np.sin(way)))
        across, deep = loose[:, :1] * 1.5, away + np.where(loose[:, 1:] > 0, 0.6, 1.3) * loose[:, 1:]
        spots.append(np.array(eye) + right * across + ahead * deep)
        sizes.append(size)
    strew("floes", land, rng, np.concatenate(spots), np.concatenate(sizes), (-0.08, 0.10), 0.30, material, True)


def rubble(land: Land, side: int, material: bpy.types.Material, count: int = 16_000) -> bpy.types.Object:
    """Broken ice pushed up around a stem, largest against it and half drifted over."""
    rng = np.random.default_rng(60 + side)
    width, _, depth = STEM
    outline = np.array(rounded(width / 2 + 1, depth / 2 + 1, 5, 14))
    run = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(np.vstack([outline, outline[:1]]), axis=0).T))])
    # Pieces gather in heaps.
    along = (rng.integers(9, size=count) / 9 + rng.normal(size=count) * 0.05) % 1 * run[-1]
    spot = outline[(np.searchsorted(run, along, side="right") - 1) % len(outline)]
    far = np.minimum(rng.gamma(1.0, 14.0, count), 110)
    # Crushed ice and a few great blocks say how tall the stems are.
    sizes = np.clip(rng.lognormal(-1.45, 1.20, count) * (1.5 - far / 85), 0.14, 9.0)
    spots = spot + spot / np.linalg.norm(spot, axis=1)[:, None] * far[:, None] + (side * STEM_X, 0)
    return strew("rubble", land, rng, spots, sizes, (-0.32, 0.16), 0.55, material)


class Monument:
    """The mark: two letter i's of ice whose dots draw together into one bar."""

    def __init__(self, land: Land) -> None:
        self.climbs = []
        width, height, depth = STEM
        blocks = broken_ice()
        solid, broken = [], []
        for side in (-1, 1):
            ice, climb = stem_ice(300.0 * side)
            self.climbs.append(climb)
            broken.append(rubble(land, side, blocks))
            outline = np.array(rounded(width / 2, depth / 2, 4.2, 14))
            # Even spacing around the outline, starting in the middle of the back.
            closed = np.vstack([outline, outline[:1]])
            run = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(closed, axis=0).T))])
            around, up = 520, 420
            u = np.linspace(0, run[-1], around, endpoint=False)
            ring = np.stack([np.interp(u, run, closed[:, k]) for k in (0, 1)], -1)
            out = np.stack([np.gradient(ring[:, 1]), -np.gradient(ring[:, 0])], -1)
            out /= np.linalg.norm(out, axis=1, keepdims=True)
            v = np.linspace(-20, height, up)
            uu, vv = np.meshgrid(u.astype(np.float32), v.astype(np.float32))
            px, py = np.broadcast_to(ring[:, 0], uu.shape), np.broadcast_to(ring[:, 1], uu.shape)
            # Sampling on the ring itself keeps the seam closed.
            a, b = (px + 0.7 * py + 300 * side).astype(np.float32), (vv + 0.31 * py).astype(np.float32)
            wear = 0.9 * fbm(a / 17, b / 24, 7, 4) + 0.32 * fbm(a / 3.4, b / 4.6, 15, 4)
            slabs = np.maximum(fbm(a / 9 + 40, b / 30, 23, 3) - 0.22, 0) * 4.5
            corner = np.exp(-((np.minimum(width / 2 - np.abs(px), 4) ** 2 + np.minimum(depth / 2 - np.abs(py), 4) ** 2) / 5))
            wear = wear - slabs - 2.6 * corner * np.maximum(fbm(a / 6, b / 7, 33, 4) + 0.10, 0)
            top = step((vv - height + 2.5) / 2.5, 0, 1)
            inset = 1.2 * top**2 + 0.05
            x, y = px + out[:, 0] * (wear - inset), py + out[:, 1] * (wear - inset)
            z = vv - 0.5 * top * np.maximum(fbm(px / 5, py / 5, 41, 3), -0.4)
            wall = np.stack([x, y, z], -1)
            made = grid("stem", np.concatenate([wall, wall[:, :1]], 1), [ice])
            made.location = (side * STEM_X, 0, 0)
            solid.append(made)
            # The top closes toward its middle, uneven like a break.
            t = np.linspace(1, 0, 40, dtype=np.float32)[:, None]
            tx, ty = x[-1][None] * t, y[-1][None] * t
            tz = z[-1][None] * t + height * (1 - t) + 1.1 * fbm(tx.astype(np.float32) / 7, ty.astype(np.float32) / 7, 51, 4) * step(1 - t, 0, 0.12)
            cap = np.stack([tx, ty, tz], -1)
            made = grid("cap", np.concatenate([cap, cap[:, :1]], 1), [ice])
            made.location = (side * STEM_X, 0, 0)
            solid.append(made)
        ridges(land, blocks)
        self.threads = [filaments(side, 5 + side)[1] for side in (-1, 1)]
        # Each dot and the bar: ice around a smaller light.
        self.lamps: tuple[list, list, list] = ([], [], [])
        self.keys, self.clocks = [], []
        self.parts: list[tuple[bpy.types.Object, bpy.types.Object]] = []
        for n, make in enumerate((partial(ball, -1), partial(ball, 1), None)):
            shell, power = lamp_ice()
            light, heat, clock, self.crest = ember()
            self.lamps[n].extend((power, heat))
            self.clocks.append(clock)
            if make:
                outer, inner = make(shell), make(light, 0.78)
                self.keys.extend((outer[1], inner[1]))
                self.parts.append((outer[0], inner[0]))
            else:
                self.parts.append((bar(1.0, shell), bar(0.78, light)))
        # Soft lamps carry the light to the snow, since small bright meshes far away make noise. They leave out the stems, where they would hide the light inside.
        others = bpy.data.collections.new("not lit by the soft lamps")
        for part in solid:
            others.objects.link(part)
        for entry in others.collection_objects:
            entry.light_linking.link_state = "EXCLUDE"
        self.wash: tuple[list, list, list] = ([], [], [])
        for n, x, back in ((n, x, back) for back in (False, True) for n, x in enumerate((-0.7, 0.7, 0.0))):
            data = bpy.data.lights.new("wash", "AREA")
            data.shape, data.size, data.size_y, data.color, data.energy = "RECTANGLE", BAR_HALF * 0.66, BAR_RADIUS * 2, AMBER, 0
            made = bpy.data.objects.new("wash", data)
            bpy.context.scene.collection.objects.link(made)
            away = 1 if back else -1
            made.location = (x * BAR_HALF, away * (BAR_RADIUS + 20), BAR_Z)
            made.rotation_euler = (away * (pi / 2 - (0.35 if back else 0.55)), 0, 0)
            made.visible_camera = made.visible_glossy = made.visible_transmission = made.visible_volume_scatter = False
            made.light_linking.receiver_collection = others
            self.wash[n].append(data)
        # The front of each stem as a lamp: it lights the ice, the birds and the fog before it.
        self.faces = []
        for side in (-1, 1):
            data = bpy.data.lights.new("face", "AREA")
            data.shape, data.size, data.size_y, data.color, data.energy = "RECTANGLE", width * 0.8, height * 0.8, AMBER, 0
            made = bpy.data.objects.new("face", data)
            bpy.context.scene.collection.objects.link(made)
            made.location = (side * STEM_X, -depth / 2 - 5, height * 0.45)
            made.rotation_euler = (0.10 - pi / 2, 0, 0)
            made.visible_camera = made.visible_glossy = made.visible_transmission = False
            made.light_linking.receiver_collection = others
            self.faces.append(data)
        stems = bpy.data.collections.new("stems")
        for part in solid:
            stems.objects.link(part)
        frozen = bpy.data.collections.new("ice")
        for part in solid + broken:
            frozen.objects.link(part)
        # The sky alone is too dark to show the ice, so a broad cold lamp helps it. Without it the broken pieces would be as orange as the snow.
        cold = area("cold", (-330, -380, 260), (0, 0, 80), (260, 180), 0, (0.60, 0.82, 1.0))
        cold.light_linking.receiver_collection = frozen
        self.cold = cold.data
        # Light from behind that is seen only through the ice makes it look clear.
        self.behind, self.clear = [], 0.0
        for side in (-1, 1):
            made = area("behind", (side * STEM_X, 60, 70), (side * STEM_X, 0, 70), (230, 200), 0, (0.15, 0.46, 0.66))
            made.visible_glossy = made.visible_diffuse = made.visible_volume_scatter = False
            made.light_linking.receiver_collection = bpy.data.collections.new("stem")
            for part in solid[side + 1 : side + 3]:
                made.light_linking.receiver_collection.objects.link(part)
            made.data.use_nodes = True
            g = Graph("behind", made.data.node_tree)
            here = g.node("ShaderNodeNewGeometry").outputs["Position"]
            cloud = g.ramp(g.noise(here, 0.016, 8, 0.66), 0.38, 0.66, (0.02, 2.3))
            _, _, high = g.split(here)
            cloud = g.math("MULTIPLY", cloud, g.ramp(high, 0, 150, (1.25, 0.55)))
            g.feed(g.node("ShaderNodeOutputLight").inputs["Surface"], g.node("ShaderNodeEmission", {"Strength": cloud}))
            self.behind.append(made.data)
        # What each stem gets from the dot or the bar over it: its top and the ice just below.
        self.crowns = []
        for side in (-1, 1):
            crown = area("crown", (side * STEM_X, -depth / 2 - 12, BAR_Z - 8), (side * STEM_X, -depth / 2 + 2, 0), (width, 14), 0, AMBER)
            crown.visible_glossy = crown.visible_transmission = crown.visible_volume_scatter = False
            crown.light_linking.receiver_collection = stems
            self.crowns.append(crown.data)
        self.far = bpy.data.lights.new("far", "POINT")
        self.far.color, self.far.shadow_soft_size, self.far.energy = AMBER, 30, 0
        made = bpy.data.objects.new("far", self.far)
        bpy.context.scene.collection.objects.link(made)
        made.location = (0, -BAR_RADIUS - 40, BAR_Z)
        made.visible_camera = made.visible_glossy = made.visible_transmission = made.visible_volume_scatter = False
        walls = bpy.data.collections.new("walls")
        for part in land.walls:
            walls.objects.link(part)
        made.light_linking.receiver_collection = walls

    def flow(self, seconds: float) -> None:
        for clock in self.clocks:
            clock.default_value = seconds

    def shine(self, left: float, right: float, whole: float, cast: float = 1.0) -> None:
        """Set the two dots and the bar, and how much of their light reaches the ground. Give the dots 0 once the bar burns."""
        for sockets, parts, value in zip(self.lamps, self.parts, (left, right, whole), strict=True):
            for socket in sockets:
                socket.default_value = value
            # The dots and the bar overlap, and one that is off would still dim the other.
            for part in parts:
                part.hide_render = value <= 0
        for lamps, value in zip(self.wash, (left * 0.5 + whole, right * 0.5 + whole, whole), strict=True):
            for lamp in lamps:
                lamp.energy = 1.0e6 * value * cast
        for lamp, value in zip(self.crowns, (left + whole, right + whole), strict=True):
            lamp.energy = 6.0e4 * value
        self.far.energy = 4.6e7 * (whole + 0.3 * (left + right)) * cast

    def rise(self, left: float, right: float) -> None:
        """How high the light stands in each stem, in metres."""
        for lamp, back, metres in zip(self.faces, self.behind, (left, right), strict=True):
            full = min(max(metres / STEM[1], 0), 1)
            lamp.energy = 1.6e5 * full
            back.energy = self.clear * (0.2 + 0.8 * full)
        for sockets in (self.climbs, self.threads):
            for socket, metres in zip(sockets, (left, right), strict=True):
                socket.default_value = metres

    def chill(self, front: float, behind: float) -> None:
        """Power of the cold light on the stems and of the light that comes through them."""
        self.cold.energy, self.clear = front, behind

    def draw(self, value: float) -> None:
        for key in self.keys:
            key.value = value


def haze(
    density: float,
    top: float = 700,
    color: Point = (0.72, 0.86, 1.0),
    forward: float = 0.6,
    low: float = -120,
    sides: tuple[float, float, float, float] = (-9000, -9000, 9000, 9000),
) -> bpy.types.Object:
    """Ice fog in a block of air, by default the whole basin. `sides` are its left, front, right and back."""
    g = Graph("haze")
    scatter = g.node("ShaderNodeVolumeScatter", {"Color": color, "Density": density, "Anisotropy": forward})
    # Scattering alone would take more blue than red out of what lies behind and turn far snow brown. This evens it out.
    even = g.node("ShaderNodeVolumeAbsorption", {"Color": color, "Density": density})
    material = g.surface(None, g.node("ShaderNodeAddShader", {0: scatter, 1: even}))
    left, front, right, back = sides
    points = [(x, y, z) for z in (low, top) for x, y in ((left, front), (right, front), (right, back), (left, back))]
    faces = [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    return add_mesh("haze", points, faces, [material], False)


def fog(low: float, top: float, density: float, sides: tuple[float, float, float, float]) -> bpy.types.Object:
    """A layer of ice fog from `low` to `top` whose faces rise and sink with the ground wind. Layers with matching heights fit on each other."""
    made = haze(density, forward=0.45)
    skin = made.data.materials[0]
    bpy.data.objects.remove(made)
    left, front, right, back = sides
    x, y = np.meshgrid(np.linspace(left, right, 120, dtype=np.float32), np.linspace(front, back, 24, dtype=np.float32))
    swell = 1 + 0.42 * np.minimum(fbm(x / 900, y / 520, 240, 4), 0.25)
    points = np.concatenate([np.stack([x, y, (z + 140) * swell - 140], -1).reshape(-1, 3) for z in (low, top)])
    rows, columns = x.shape
    at = np.arange(rows * columns).reshape(rows, columns)
    floor = np.stack([at[:-1, :-1], at[1:, :-1], at[1:, 1:], at[:-1, 1:]], -1).reshape(-1, 4)
    rim = np.concatenate([at[0], at[1:, -1], at[-1, -2::-1], at[-2:0:-1, 0]])
    after, over = np.roll(rim, -1), rows * columns
    faces = np.concatenate([floor, floor[:, ::-1] + over, np.stack([rim, after, after + over, rim + over], -1)])
    return add_mesh("fog", points.tolist(), faces.tolist(), [skin], False)


def spindrift(
    land: Land, center: tuple[float, float], reach: float, wind: float = 9.0, amount: float = 1.0, layers: int = 3, hole: float = 6, size: float = 1.0
) -> bpy.types.NodeSocket:
    """Snow blowing low over the ground as stacked thin sheets, `size` times as high and as coarse as near the camera. The socket takes the time in seconds."""
    u = np.linspace(-1, 1, 500, dtype=np.float32)
    axis = np.sign(u) * (np.abs(u) ** 1.8) * reach
    x, y = np.meshgrid(axis + center[0], axis + center[1])
    base = threaded(land.ice, x, y) + np.maximum(threaded(land.drift, x, y), 0) * 0.8
    g = Graph("spindrift")
    at = g.coords()
    clock = g.node("ShaderNodeValue")
    clock.outputs[0].default_value = 0
    order = g.node("ShaderNodeAttribute", attribute_name="layer").outputs["Fac"]
    away = g.node("ShaderNodeAttribute", attribute_name="away").outputs["Fac"]
    travel = g.node(
        "ShaderNodeCombineXYZ",
        {0: g.math("MULTIPLY", clock.outputs[0], -wind), 1: g.math("MULTIPLY", clock.outputs[0], 0.12 * wind), 2: g.math("MULTIPLY", order, 1.7)},
    )
    moved = g.node("ShaderNodeVectorMath", {0: at, 1: travel}, operation="ADD").outputs[0]
    streaks = g.noise(moved, 0.16 / size, 7, 0.68, (0.22, 1.0, 1.0))
    gusts = g.noise(moved, 0.022 / size**0.5, 3, 0.5, (0.5, 1.0, 1.0))
    veil = g.math("MULTIPLY", g.ramp(streaks, 0.42, 0.90), g.ramp(gusts, 0.40, 0.70))
    veil = g.math("MULTIPLY", g.math("MULTIPLY", veil, g.ramp(order, 0, layers, (0.26, 0.12))), g.math("MULTIPLY", away, amount))
    dust = g.node(
        "ShaderNodeMixShader",
        {0: 0.5, 1: g.node("ShaderNodeBsdfDiffuse", {"Color": (0.86, 0.91, 0.95)}), 2: g.node("ShaderNodeBsdfTranslucent", {"Color": (0.86, 0.91, 0.95)})},
    )
    material = g.surface(g.node("ShaderNodeMixShader", {0: veil, 1: g.node("ShaderNodeBsdfTransparent"), 2: dust}))
    r = np.hypot(x - center[0], y - center[1])
    for i in range(layers):
        lift = 0.25 * size * (2.2**i)
        made = grid("spindrift", np.stack([x, y, base + lift * (1 + 0.35 * fbm(x / 9, y / 9, 200 + i, 2))], -1), [material])
        attach(made, "layer", np.full_like(x, i))
        attach(made, "away", step(r, hole, hole * 3) * (1 - step(r, reach * 0.75, reach)))
        made.visible_shadow = False
    return clock.outputs[0]


def corridor(land: Land, half: float = 420, spacing: float = 0.45, columns: int = 1000) -> tuple[bpy.types.Object, Ice]:
    """Fine ground along the lane, finest under it. The socket is how far the light has come, 1 at the fork."""
    line = land.lane.astype(np.float64)
    run = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(line, axis=0).T))])
    soft = np.hanning(121) / np.hanning(121).sum()
    at = np.arange(0, run[-1], spacing)
    line = np.stack([np.interp(at, run, np.convolve(np.pad(line[:, k], 60, mode="edge"), soft, "valid")) for k in (0, 1)], -1)
    ahead = np.gradient(line, axis=0)
    ahead /= np.linalg.norm(ahead, axis=1, keepdims=True)
    aside = np.sinh(np.linspace(-1, 1, columns) * 5.6) / np.sinh(5.6) * half
    x = (line[:, :1] - ahead[:, 1:] * aside).astype(np.float32)
    y = (line[:, 1:] + ahead[:, :1] * aside).astype(np.float32)
    ground = ground_ice(True)
    return land.surface("corridor", x, y, ground.material), ground


def sky(
    stars: float = 1.0,
    milky: float = 5.0,
    glow: float = 1.0,
    toward: float = 0.0,
    spin: Point = (0, 0, 0),
    air: float = 1.0,
    aurora: str = "",
    bright: float = 1.0,
    cast: float = 2.2,
) -> Graph:
    """Polar night: the measured star field over a dark blue gradient, with cold light left on the horizon at heading `toward` in radians.

    The camera's exposure holds the aurora down; the ground gets `cast` times as much of its light as the lens shows directly, in reflections and through ice.
    """
    made = bpy.data.worlds.new("sky")
    made.cycles.sampling_method, made.cycles.sample_map_resolution = "MANUAL", 1024
    bpy.context.scene.world = made
    made.use_nodes = True
    g = Graph("sky", made.node_tree)
    at = g.coords("Generated")
    x, y, z = g.split(at)
    turned = g.node("ShaderNodeMapping", {"Vector": at, "Rotation": spin}, vector_type="POINT")
    field = g.node("ShaderNodeTexEnvironment", {"Vector": turned}, interpolation="Cubic")
    field.image = bpy.data.images.load(str(ASSETS / "sky/stars.exr"), check_existing=True)
    river = g.node("ShaderNodeTexEnvironment", {"Vector": turned})
    river.image = bpy.data.images.load(str(ASSETS / "sky/river.exr"), check_existing=True)
    clear = g.ramp(z, 0.015, 0.30)
    both = g.node(
        "ShaderNodeVectorMath",
        {0: field.outputs[0], 1: g.node("ShaderNodeVectorMath", {0: river.outputs[0], 3: milky}, operation="SCALE").outputs[0]},
        operation="ADD",
    ).outputs[0]
    points = g.node("ShaderNodeVectorMath", {0: both, 3: g.math("MULTIPLY", clear, stars)}, operation="SCALE").outputs[0]
    points = g.node("ShaderNodeVectorMath", {0: points, 1: (0.86, 0.97, 1.12)}, operation="MULTIPLY").outputs[0]
    height = g.math("MAXIMUM", z, 0.0)
    fall = g.math("EXPONENT", g.math("MULTIPLY", height, -4.2))
    dark = g.mix(fall, (0.0032, 0.0085, 0.0190), (0.0130, 0.0330, 0.0560))
    dark = g.node("ShaderNodeVectorMath", {0: dark, 3: air}, operation="SCALE").outputs[0]
    side = g.math("ADD", g.math("MULTIPLY", x, sin(toward)), g.math("MULTIPLY", y, cos(toward)))
    band = g.math("MULTIPLY", g.math("EXPONENT", g.math("MULTIPLY", height, -9.0)), g.math("POWER", g.math("MULTIPLY_ADD", side, 0.5, 0.5, clamp=True), 3.0))
    left = g.node("ShaderNodeVectorMath", {0: (0.055, 0.150, 0.190), 3: g.math("MULTIPLY", band, glow)}, operation="SCALE").outputs[0]
    total = g.node(
        "ShaderNodeVectorMath", {0: g.node("ShaderNodeVectorMath", {0: points, 1: dark}, operation="ADD").outputs[0], 1: left}, operation="ADD"
    ).outputs[0]
    if aurora:
        # aurora.py covers 150 degrees of heading around +Y and 50 degrees of height.
        u = g.math("MULTIPLY_ADD", g.math("ARCTAN2", x, y), 180 / pi / 150, 0.5)
        v = g.math("MULTIPLY", g.math("ARCSINE", height), 180 / pi / 50)
        curtain = g.node(
            "ShaderNodeTexImage", {"Vector": g.node("ShaderNodeCombineXYZ", {0: u, 1: v})}, interpolation="Cubic", extension="CLIP", label="aurora"
        )
        curtain.image = bpy.data.images.load(aurora)
        path = g.node("ShaderNodeLightPath").outputs
        seen = g.math("MAXIMUM", path["Is Camera Ray"], g.math("MAXIMUM", path["Is Transmission Ray"], g.math("MULTIPLY", path["Is Glossy Ray"], 0.85)))
        power = g.math("SUBTRACT", bright * cast, g.math("MULTIPLY", seen, bright * (cast - 1)))
        total = g.node(
            "ShaderNodeVectorMath",
            {0: total, 1: g.node("ShaderNodeVectorMath", {0: curtain.outputs[0], 3: power}, operation="SCALE").outputs[0]},
            operation="ADD",
        ).outputs[0]
    g.feed(g.node("ShaderNodeOutputWorld").inputs["Surface"], g.node("ShaderNodeBackground", {"Color": total, "Strength": 1.0}))
    return g
