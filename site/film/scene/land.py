"""The wide world, in metres: a cirque at 71.87 S 6.9 E in Antarctica from REMA elevation data, and the mark built 140 m tall on its ice.

The origin is the foot of the monument and +Y points into the cirque. land.npy and far.npy come from dem.py, wall.npz from terrain.py.
"""

from collections.abc import Sequence
from itertools import pairwise
from math import cos, pi, sin

import bpy
import numpy as np
from kit import AMBER, ASSETS, CORE, Graph, Point, add_mesh, crease, grid, loft, rounded
from numpy.typing import NDArray
from snow import fbm, sastrugi, step, threaded

Field = NDArray[np.float32]

NEAR_BACK, NEAR_SIDE, NEAR_CELL = 1400, 4400, 2.0
FAR_BACK, FAR_SIDE, FAR_CELL = 12000, 16000, 10.0
LIFT = 1.15
WALL = (-800.0, 2900.0, 950.0, 4300.0)
"""Left, right, front and rear of the detailed wall."""

UNIT = 0.9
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
        zero = np.zeros(1, np.float32)
        self.base = float(sample(self.near, NEAR_BACK, NEAR_SIDE, NEAR_CELL, zero, zero)[0])

    def ice(self, x: Field, y: Field) -> Field:
        """The surveyed surface, which near the camera is bare ice with a slight swell."""
        return (sample(self.near, NEAR_BACK, NEAR_SIDE, NEAR_CELL, x, y) - self.base) * LIFT + 0.5 * fbm(x / 85, y / 85, 71, 2)

    @staticmethod
    def drift(x: Field, y: Field) -> Field:
        """Depth of the snow lying on the ice; below zero the ice is bare. The wind blows along +X."""
        broad = fbm(x / 95, y / 38, 83, 4)
        ridges = sastrugi(x / 8.5, y / 8.5)
        fine = sastrugi(x / 1.9 + 9, y / 1.9)
        cover = 0.62 * broad + 0.24 * (ridges - 0.30) + 0.12 * fbm(x / 15, y / 6, 91, 4) + 0.10
        depth = np.where(cover > 0, 0.75 * np.maximum(cover, 0) ** 0.75, cover)
        depth += np.clip(cover * 6, 0, 1) * (0.16 * (ridges - 0.2) + 0.045 * (fine - 0.3) + 0.012 * fbm(x / 0.5, y / 0.5, 77, 3))
        for side in (-1, 1):
            d = np.hypot(np.maximum(np.abs(x - side * STEM_X) - STEM[0] / 2, 0), np.maximum(np.abs(y) - STEM[2] / 2, 0))
            bank = (6.0 + 3.0 * fbm(x / 14, y / 14, 90, 4)) * np.exp(-d / 11) - 0.35
            depth = np.maximum(depth, bank)
        return depth

    def plain(self, x: Field, y: Field) -> Field:
        ripple = 0.010 * fbm(x / 1.6, y / 0.9, 61, 3)
        return self.ice(x, y) + np.maximum(self.drift(x, y), 0) + ripple

    def height(self, x: float, y: float) -> float:
        return float(self.plain(np.array([x], np.float32), np.array([y], np.float32))[0])

    def mountains(self, skip: int = 2, hollow: float = 900) -> None:
        """The surveyed ground around, sunk where finer meshes lie on top, and the detailed wall."""
        data = self.near[::skip, ::skip]
        x, y = self.places(data, NEAR_BACK, NEAR_SIDE, NEAR_CELL * skip)
        inside = np.minimum(np.minimum(x - WALL[0], WALL[1] - x), np.minimum(y - WALL[2], WALL[3] - y))
        z = (data - self.base) * LIFT - 14 * (1 - step(np.hypot(x, y), hollow * 0.8, hollow)) - 70 * step(inside, 4, 40)
        made = grid("mountains", np.stack([x, y, z], -1), [rock_and_snow()])
        gx, gy = np.gradient(z, NEAR_CELL * skip, axis=1), np.gradient(z, NEAR_CELL * skip, axis=0)
        attach(made, "snow", step(1 / np.sqrt(1 + gx**2 + gy**2) + 0.12 * fbm(x / 40, y / 40, 5, 4), 0.60, 0.74))
        wall = np.load(ASSETS / "wall.npz")
        made = grid("wall", wall["points"], [rock_and_snow("wall")])
        attach(made, "snow", wall["snow"])

    def beyond(self) -> None:
        data = self.far[::2, ::2]
        x, y = self.places(data, FAR_BACK, FAR_SIDE, FAR_CELL * 2)
        inside = step(np.minimum(NEAR_SIDE - np.abs(x), np.minimum(y + NEAR_BACK, 8000 - y)), -50, 250)
        z = (data - self.base) * LIFT - 160 * inside
        made = grid("beyond", np.stack([x, y, z], -1), [rock_and_snow("beyond")])
        gx, gy = np.gradient(z, FAR_CELL * 2, axis=1), np.gradient(z, FAR_CELL * 2, axis=0)
        attach(made, "snow", step(1 / np.sqrt(1 + gx**2 + gy**2), 0.70, 0.82))

    @staticmethod
    def places(data: Field, back: float, side: float, cell: float) -> tuple[Field, Field]:
        columns = (np.arange(data.shape[1], dtype=np.float32) + 0.5) * cell - side
        rows = (np.arange(data.shape[0], dtype=np.float32) + 0.5) * cell - back
        return tuple(np.meshgrid(columns, rows))

    def surface(self, name: str, x: Field, y: Field, material: bpy.types.Material) -> bpy.types.Object:
        depth = threaded(self.drift, x, y)
        z = threaded(self.ice, x, y) + np.maximum(depth, 0) + 0.010 * threaded(lambda a, b: fbm(a / 1.6, b / 0.9, 61, 3), x, y)
        made = grid(name, np.stack([x, y, z], -1), [material])
        attach(made, "drift", depth)
        return made

    def patch(self, eye: tuple[float, float], heading: float, spread: float, reach: float = 1500, near: float = 0.6, size: tuple[int, int] = (1700, 2200),
              material: bpy.types.Material | None = None) -> bpy.types.Object:
        """Fine ground fanned out from under the camera. Angles in degrees, heading 0 along +Y."""
        r = near * (reach / near) ** np.linspace(0, 1, size[0], dtype=np.float32)
        a = np.radians(heading + np.linspace(-spread / 2, spread / 2, size[1], dtype=np.float32))
        r, a = np.meshgrid(r, a, indexing="ij")
        return self.surface("patch", eye[0] + r * np.sin(a), eye[1] + r * np.cos(a), material or ground_ice()[0])


def spline(path: Sequence[tuple[float, float]], count: int) -> NDArray[np.float64]:
    """`count` points on a Catmull-Rom curve through `path`."""
    line = np.array(path, np.float64)
    t = np.linspace(0, len(line) - 1, count)
    i = np.clip(t.astype(int), 0, len(line) - 2)
    f = (t - i)[:, None]
    before, after = line[np.maximum(i - 1, 0)], line[np.minimum(i + 2, len(line) - 1)]
    a, b = line[i], line[i + 1]
    return 0.5 * (2 * a + (b - before) * f + (2 * before - 5 * a + 4 * b - after) * f**2 + (3 * a - before - 3 * b + after) * f**3)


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
    stone = g.mix(g.ramp(grey, 0.12, 0.62), (0.020, 0.018, 0.018), (0.235, 0.190, 0.160))
    stone = g.mix(g.ramp(broad, 0.38, 0.66), stone, g.mix(0.55, stone, (0.11, 0.105, 0.105)))
    relief = g.math("ADD", g.math("MULTIPLY", scan("disp", 130, 0.0, True), 5.0), g.math("MULTIPLY", scan("disp", 31, 0.37, True), 1.6))
    face = g.principled(Base_Color=stone, Roughness=0.72, Normal=g.bump(relief, 1.0, 1.0), Specular_IOR_Level=0.35)
    lies = g.node("ShaderNodeAttribute", attribute_name="snow").outputs["Fac"]
    lies = g.math("ADD", lies, g.math("MULTIPLY", g.math("SUBTRACT", g.noise(at, 0.16, 6, 0.7), 0.5), 0.75))
    # Snow fills the low parts of the stone first.
    lies = g.math("SUBTRACT", lies, g.math("MULTIPLY", g.math("SUBTRACT", scan("disp", 31, 0.37, True), 0.5), 0.9))
    soft = g.math("ADD", g.math("MULTIPLY", g.noise(at, 0.05, 5, 0.55), 5.0), g.math("MULTIPLY", g.noise(at, 0.5, 4, 0.6, (0.4, 1, 1)), 0.5))
    snow = g.principled(Base_Color=(0.84, 0.885, 0.93), Roughness=0.6, Normal=g.bump(soft, 0.8, 0.7), Specular_IOR_Level=0.3)
    return g.surface(g.node("ShaderNodeMixShader", {0: g.ramp(lies, 0.42, 0.58), 1: face, 2: snow}))


def ground_ice(glow: bool = False) -> tuple[bpy.types.Material, bpy.types.NodeSocket | None]:
    """Blue ice with snow lying on it. The eye sees into the ice: each layer of cracks is looked up where the refracted ray crosses it.

    With `glow` the mesh needs `along` (0 to 1) and `off` (metres aside) of the buried line; the socket says how much of it is lit.
    """
    g = Graph("ice field")
    at = g.coords()
    _, _, high = g.split(at)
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

    def cracks(vector: object, size: float, wide: float) -> bpy.types.NodeSocket:
        """1 on the cracks between cells of about `size` metres."""
        bend = g.node("ShaderNodeTexNoise", {"Vector": flat(vector), "Scale": 1.7 / size, "Detail": 5.0, "Roughness": 0.6}).outputs["Color"]
        bend = g.node("ShaderNodeVectorMath", {0: bend, 1: (0.5, 0.5, 0.5)}, operation="SUBTRACT").outputs[0]
        moved = g.node("ShaderNodeVectorMath", {0: flat(vector), 1: g.node("ShaderNodeVectorMath", {0: bend, 3: size * 0.55}, operation="SCALE").outputs[0]}, operation="ADD").outputs[0]
        edge = g.node("ShaderNodeTexVoronoi", {"Vector": flat(moved), "Scale": 1 / size}, feature="DISTANCE_TO_EDGE", voronoi_dimensions="2D").outputs[0]
        return g.ramp(g.math("MULTIPLY", edge, size), wide, wide * 0.15)

    cloud = g.noise(flat(below(1.6)), 0.10, 6, 0.62)
    color = g.mix(g.ramp(cloud, 0.36, 0.72), (0.012, 0.070, 0.115), (0.075, 0.255, 0.330))
    lit, spread = None, None
    if glow:
        along, off = (g.node("ShaderNodeAttribute", attribute_name=name).outputs["Fac"] for name in ("along", "off"))
        head = g.node("ShaderNodeValue")
        head.outputs[0].default_value = 0
        lit = head.outputs[0]
        behind = g.math("SUBTRACT", lit, along)
        # The front is brightest and settles to an even glow behind it.
        power = g.math("MULTIPLY", g.ramp(behind, -0.002, 0.006), g.ramp(behind, 0.0, 0.14, (3.2, 1.0)))
        spread = g.math("MULTIPLY", power, g.math("EXPONENT", g.math("MULTIPLY", g.math("ABSOLUTE", off), -0.30)))
    shine: object = None
    # From the deepest layer up. Cracks run down through the ice, so the same pattern sampled at close depths reads as a sheet.
    for depth, tint in ((2.2, (0.16, 0.40, 0.50)), (1.5, (0.24, 0.50, 0.60)), (0.95, (0.36, 0.62, 0.70)), (0.55, (0.50, 0.74, 0.80)), (0.28, (0.66, 0.84, 0.88)), (0.10, (0.78, 0.90, 0.93))):
        here = below(depth)
        large = cracks(here, 9.0, 0.05 + 0.035 * depth)
        small = g.math("MULTIPLY", cracks(here, 2.1, 0.022), g.ramp(g.noise(flat(here), 0.16, 3), 0.46, 0.62))
        veil = g.math("MULTIPLY", g.math("MAXIMUM", large, small), g.ramp(g.noise(here, 1.1, 5, 0.65), 0.30, 0.62, (0.15, 0.85)))
        color = g.mix(veil, color, tint)
        if glow:
            amber = g.math("MULTIPLY", veil, g.math("MULTIPLY", spread, 1.0 / (1 + depth)))
            shine = amber if shine is None else g.math("ADD", shine, amber)
    frost = g.noise(at, 0.32, 7, 0.68, (0.5, 1, 1))
    frosted = g.ramp(g.math("ADD", frost, g.math("MULTIPLY", drift, 0.35)), 0.40, 0.66)
    color = g.mix(g.math("MULTIPLY", frosted, 0.42), color, (0.55, 0.68, 0.74))
    swell = g.math("ADD", g.math("MULTIPLY", g.noise(at, 0.9, 3, 0.5, (0.6, 1, 1)), 0.030), g.math("MULTIPLY", g.noise(at, 9, 5, 0.65), 0.0035))
    swell = g.math("SUBTRACT", swell, g.math("MULTIPLY", cracks(at, 9.0, 0.035), 0.010))
    inputs: dict[str, object] = {
        "Base_Color": color, "Roughness": g.math("ADD", 0.045, g.math("MULTIPLY", frosted, 0.34)), "IOR": 1.31, "Specular_IOR_Level": 0.5, "Normal": g.bump(swell, 1.0, 1.0),
    }
    if glow:
        core = g.math("MULTIPLY", power, g.math("EXPONENT", g.math("MULTIPLY", g.math("ABSOLUTE", g.math("ADD", off, g.math("MULTIPLY", g.math("SUBTRACT", g.noise(at, 0.35, 5, 0.6), 0.5), 1.6))), -7.0)))
        shine = g.math("ADD", g.math("MULTIPLY", shine, 1.5), g.math("ADD", g.math("MULTIPLY", spread, 0.12), g.math("MULTIPLY", core, 7.0)))
        inputs["Emission_Color"] = g.mix(g.ramp(core, 0.4, 2.2), AMBER, CORE)
        inputs["Emission_Strength"] = shine
    bare = g.principled(**inputs)
    fine, grain = g.noise(at, 5.5, 6, 0.65, (0.5, 1, 1)), g.noise(at, 60, 3, 0.7)
    bump = g.bump(g.math("ADD", g.math("MULTIPLY", fine, 0.05), g.math("MULTIPLY", grain, 0.006)), 1.0, 0.8)
    powder: dict[str, object] = {
        "Base_Color": g.mix(fine, (0.78, 0.84, 0.90), (0.90, 0.935, 0.96)), "Roughness": 0.55, "Normal": bump, "Specular_IOR_Level": 0.35,
        "Subsurface_Weight": 0.6, "Subsurface_Radius": (0.8, 0.92, 1.0), "Subsurface_Scale": 0.05,
    }
    if glow:
        powder["Emission_Color"], powder["Emission_Strength"] = AMBER, g.math("MULTIPLY", spread, g.ramp(drift, 0.5, 0.0, (0.02, 0.35)))
    lying = g.ramp(g.math("ADD", drift, g.math("MULTIPLY", g.math("SUBTRACT", g.noise(at, 3.0, 5, 0.7, (0.45, 1, 1)), 0.5), 0.10)), -0.004, 0.012)
    return g.surface(g.node("ShaderNodeMixShader", {0: lying, 1: bare, 2: g.principled(**powder)})), lit


def stem_ice() -> tuple[bpy.types.Material, bpy.types.NodeSocket]:
    """Glacier ice standing on end: scalloped, fractured and white with rime. The socket is how high the light has climbed, in metres."""
    g = Graph("stem")
    at = g.coords()
    _, _, z = g.split(at)
    normal = g.node("ShaderNodeNewGeometry").outputs["Normal"]
    nx, _, nz = g.split(normal)
    broad = g.noise(at, 0.045, 6, 0.6)
    bands = g.noise(at, 0.10, 5, 0.6, (0.35, 0.35, 1.8))
    bent = g.node("ShaderNodeVectorMath", {0: at, 1: g.node("ShaderNodeVectorMath", {0: g.node("ShaderNodeTexNoise", {"Vector": at, "Scale": 0.09, "Detail": 5.0}).outputs["Color"], 3: 9.0}, operation="SCALE").outputs[0]}, operation="ADD").outputs[0]
    cells = g.node("ShaderNodeTexVoronoi", {"Vector": g.node("ShaderNodeMapping", {"Vector": bent, "Scale": (1, 1, 0.45)}), "Scale": 0.075}, feature="DISTANCE_TO_EDGE").outputs[0]
    fine = g.node("ShaderNodeTexVoronoi", {"Vector": bent, "Scale": 0.33}, feature="DISTANCE_TO_EDGE").outputs[0]
    seams = g.math("MAXIMUM", g.ramp(cells, 0.022, 0.002), g.math("MULTIPLY", g.ramp(fine, 0.03, 0.0), g.ramp(broad, 0.48, 0.62)))
    blue = g.mix(g.ramp(bands, 0.36, 0.64), (0.150, 0.330, 0.410), (0.480, 0.660, 0.730))
    color = g.mix(g.math("MULTIPLY", seams, 0.75), blue, (0.84, 0.91, 0.93))
    rime = g.math("ADD", g.math("MULTIPLY", nz, 1.4), g.math("ADD", g.math("MULTIPLY", nx, -0.22), g.math("MULTIPLY", g.math("SUBTRACT", g.noise(at, 0.22, 7, 0.68), 0.5), 1.5)))
    rime = g.ramp(g.math("ADD", rime, g.ramp(z, 34, 0, (0.0, 0.7))), 0.08, 0.34)
    scallop = g.node("ShaderNodeTexVoronoi", {"Vector": g.node("ShaderNodeMapping", {"Vector": bent, "Scale": (1, 1, 0.6)}), "Scale": 0.42}, feature="SMOOTH_F1").outputs[0]
    relief = g.math("ADD", g.math("MULTIPLY", scallop, 0.55), g.math("ADD", g.math("MULTIPLY", g.noise(at, 0.8, 6, 0.6), 0.45), g.math("MULTIPLY", seams, -0.25)))
    edge = g.node("ShaderNodeBevel", {"Radius": 0.35}, samples=4)
    climb = g.node("ShaderNodeValue")
    climb.outputs[0].default_value = -20
    reached = g.math("SUBTRACT", climb.outputs[0], g.math("ADD", z, g.math("MULTIPLY", g.math("SUBTRACT", broad, 0.5), 22.0)))
    level = g.math("MULTIPLY", g.ramp(reached, -3, 10), g.ramp(reached, 4, 60, (1.0, 0.42)))
    # Fractures scatter the light inside, so they are where it shows.
    inner = g.math("ADD", 0.16, g.math("ADD", g.math("MULTIPLY", seams, 1.3), g.math("MULTIPLY", g.ramp(bands, 0.40, 0.70), 0.42)))
    clear = g.principled(Base_Color=color, Roughness=g.math("ADD", 0.10, g.math("MULTIPLY", broad, 0.22)), IOR=1.31, Normal=g.bump(relief, 1.0, 0.85, edge),
                         Subsurface_Weight=1.0, Subsurface_Radius=(0.5, 1.6, 2.4), Subsurface_Scale=1.6, Emission_Color=g.mix(g.ramp(seams, 0.3, 1.0), AMBER, CORE),
                         Emission_Strength=g.math("MULTIPLY", g.math("MULTIPLY", level, inner), 1.1))
    crust = g.math("ADD", g.math("MULTIPLY", g.noise(at, 1.4, 6, 0.7), 0.30), g.math("MULTIPLY", scallop, 0.25))
    white = g.principled(Base_Color=(0.86, 0.90, 0.94), Roughness=0.6, Normal=g.bump(crust, 1.0, 0.8, edge), Subsurface_Weight=0.8, Subsurface_Radius=(0.7, 0.9, 1.0), Subsurface_Scale=0.3,
                         Emission_Color=AMBER, Emission_Strength=g.math("MULTIPLY", level, 0.10))
    return g.surface(g.node("ShaderNodeMixShader", {0: rime, 1: clear, 2: white})), climb.outputs[0]


def vessel() -> tuple[bpy.types.Material, bpy.types.NodeSocket]:
    """The light: a core in clouded ice, dark until lit. Returns its power."""
    g = Graph("vessel")
    at = g.coords()
    cloud = g.noise(at, 0.09, 6, 0.6)
    frost = g.noise(at, 0.5, 6, 0.7)
    veins = g.node("ShaderNodeTexVoronoi", {"Vector": at, "Scale": 0.12}, feature="DISTANCE_TO_EDGE").outputs[0]
    veins = g.ramp(veins, 0.05, 0.0)
    power = g.node("ShaderNodeValue")
    power.outputs[0].default_value = 0
    facing = g.node("ShaderNodeLayerWeight", {"Blend": 0.35}).outputs["Facing"]
    body = g.ramp(facing, 0.95, 0.10)
    heat = g.math("MULTIPLY", body, g.math("ADD", 0.55, g.math("ADD", g.math("MULTIPLY", cloud, 0.75), g.math("MULTIPLY", veins, -0.35))))
    color = g.mix(g.ramp(g.math("MULTIPLY", heat, power.outputs[0]), 0.30, 1.05), AMBER, CORE)
    strength = g.math("MULTIPLY", power.outputs[0], g.ramp(heat, 0, 1.2, (0.55, 3.4)))
    shade = g.principled(Base_Color=g.mix(frost, (0.05, 0.13, 0.17), (0.25, 0.42, 0.50)), Roughness=g.math("ADD", 0.10, g.math("MULTIPLY", frost, 0.3)), IOR=1.31,
                         Normal=g.bump(frost, 0.4, 0.5), Emission_Color=color, Emission_Strength=g.cast(strength, 9))
    return g.surface(shade), power.outputs[0]


def half_bar(side: int, material: bpy.types.Material) -> tuple[bpy.types.Object, bpy.types.ShapeKey]:
    """One dot of the mark. Its shape key stretches it to the middle, where the other one meets it."""
    outer, radius = BAR_HALF - BAR_RADIUS, BAR_RADIUS
    rings, around = 48, 96
    turn = np.linspace(0, 2 * pi, around, endpoint=False)
    points, joined = [], []
    for i in range(rings + 1):
        a = -pi / 2 + pi * i / rings
        x, r = radius * sin(a), radius * cos(a)
        for b in turn:
            points.append((side * (outer + x), r * cos(b), r * sin(b)))
            # The inner half of the ball flattens into a disc just past the middle.
            joined.append((side * (outer + x) if x >= 0 else -side * 0.4, r * cos(b), r * sin(b)))
    faces = [(i * around + k, i * around + (k + 1) % around, (i + 1) * around + (k + 1) % around, (i + 1) * around + k) for i in range(rings) for k in range(around)]
    # A ring of the ball's middle rides along to the centre, so the tube between them stays straight.
    made = add_mesh("bar", points, faces if side > 0 else [tuple(reversed(f)) for f in faces], [material])
    made.location = (0, 0, BAR_Z)
    made.shape_key_add(name="apart")
    key = made.shape_key_add(name="joined")
    key.data.foreach_set("co", np.array(joined, np.float32).reshape(-1))
    return made, key


class Monument:
    """The mark: two letter i's of ice whose dots draw together into one bar."""

    def __init__(self) -> None:
        ice, self.climb = stem_ice()
        width, height, depth = STEM
        for side in (-1, 1):
            outline = np.array(rounded(width / 2, depth / 2, 3.2, 14))
            # Even spacing around the outline, starting in the middle of the back.
            closed = np.vstack([outline, outline[:1]])
            run = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(closed, axis=0).T))])
            around, up = 420, 300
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
            # The top closes toward its middle, uneven like a break.
            t = np.linspace(1, 0, 40, dtype=np.float32)[:, None]
            tx, ty = x[-1][None] * t, y[-1][None] * t
            tz = z[-1][None] * t + height * (1 - t) + 1.1 * fbm(tx.astype(np.float32) / 7, ty.astype(np.float32) / 7, 51, 4) * step(1 - t, 0, 0.12)
            cap = np.stack([tx, ty, tz], -1)
            grid("cap", np.concatenate([cap, cap[:, :1]], 1), [ice]).location = (side * STEM_X, 0, 0)
        glass, self.power = vessel()
        self.dots = [half_bar(side, glass) for side in (-1, 1)]

    def merge(self, value: float, frame: int | None = None) -> None:
        for _, key in self.dots:
            key.value = value
            if frame is not None:
                key.keyframe_insert("value", frame=frame)


def haze(density: float, top: float = 700, color: Point = (0.72, 0.86, 1.0), reach: float = 9000, forward: float = 0.6, low: float = -120) -> bpy.types.Object:
    """Ice fog in the basin."""
    g = Graph("haze")
    material = g.surface(None, g.node("ShaderNodeVolumeScatter", {"Color": color, "Density": density, "Anisotropy": forward}))
    points = [(sx * reach, sy * reach, z) for z in (low, top) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    faces = [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    return add_mesh("haze", points, faces, [material], False)


def spindrift(land: Land, center: tuple[float, float], reach: float, wind: float = 9.0, amount: float = 1.0, layers: int = 7, hole: float = 6) -> bpy.types.NodeSocket:
    """Snow blowing low over the ground as stacked thin sheets. The socket takes the time in seconds."""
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
    travel = g.node("ShaderNodeCombineXYZ", {0: g.math("MULTIPLY", clock.outputs[0], -wind), 1: g.math("MULTIPLY", clock.outputs[0], 0.12 * wind), 2: g.math("MULTIPLY", order, 1.7)})
    moved = g.node("ShaderNodeVectorMath", {0: at, 1: travel}, operation="ADD").outputs[0]
    streaks = g.noise(moved, 0.16, 7, 0.68, (0.22, 1.0, 1.0))
    gusts = g.noise(moved, 0.022, 3, 0.5, (0.5, 1.0, 1.0))
    veil = g.math("MULTIPLY", g.ramp(streaks, 0.42, 0.90), g.ramp(gusts, 0.40, 0.70))
    veil = g.math("MULTIPLY", g.math("MULTIPLY", veil, g.ramp(order, 0, layers, (0.16, 0.05))), g.math("MULTIPLY", away, amount))
    dust = g.node("ShaderNodeMixShader", {0: 0.5, 1: g.node("ShaderNodeBsdfDiffuse", {"Color": (0.86, 0.91, 0.95)}), 2: g.node("ShaderNodeBsdfTranslucent", {"Color": (0.86, 0.91, 0.95)})})
    material = g.surface(g.node("ShaderNodeMixShader", {0: veil, 1: g.node("ShaderNodeBsdfTransparent"), 2: dust}))
    r = np.hypot(x - center[0], y - center[1])
    for i in range(layers):
        lift = 0.22 * (1.5**i)
        made = grid("spindrift", np.stack([x, y, base + lift * (1 + 0.35 * fbm(x / 9, y / 9, 200 + i, 2))], -1), [material])
        attach(made, "layer", np.full_like(x, i))
        attach(made, "away", step(r, hole, hole * 3) * (1 - step(r, reach * 0.75, reach)))
        made.visible_shadow = False
    return clock.outputs[0]


def strip(land: Land, path: Sequence[tuple[float, float]], half: float = 420, spacing: float = 0.40, columns: int = 1000) -> tuple[bpy.types.Object, bpy.types.NodeSocket]:
    """Fine ground along a path with a line of light buried under it. The socket is how much of the line is lit, 0 to 1."""
    line = spline(path, int(sum(np.hypot(*(np.array(b) - np.array(a))) for a, b in pairwise(path)) / spacing))
    ahead = np.gradient(line, axis=0)
    ahead /= np.linalg.norm(ahead, axis=1, keepdims=True)
    aside = np.sinh(np.linspace(-1, 1, columns) * 6.2) / np.sinh(6.2) * half
    x = (line[:, :1] - ahead[:, 1:] * aside).astype(np.float32)
    y = (line[:, 1:] + ahead[:, :1] * aside).astype(np.float32)
    material, lit = ground_ice(True)
    made = land.surface("strip", x, y, material)
    attach(made, "along", np.broadcast_to(np.linspace(0, 1, len(line))[:, None], x.shape))
    attach(made, "off", np.broadcast_to(aside[None], x.shape))
    return made, lit


def sky(stars: float = 1.0, glow: float = 1.0, toward: float = 0.0, spin: Point = (0, 0, 0), air: float = 1.0) -> Graph:
    """Polar night: the measured star field over a dark blue gradient, with cold light left on the horizon at heading `toward` in radians."""
    made = bpy.data.worlds.new("sky")
    bpy.context.scene.world = made
    made.use_nodes = True
    g = Graph("sky", made.node_tree)
    at = g.coords("Generated")
    x, y, z = g.split(at)
    turned = g.node("ShaderNodeMapping", {"Vector": at, "Rotation": spin}, vector_type="POINT")
    field = g.node("ShaderNodeTexEnvironment", {"Vector": turned}, interpolation="Cubic")
    field.image = bpy.data.images.load(str(ASSETS / "sky/starmap_2020_8k.exr"), check_existing=True)
    clear = g.ramp(z, 0.015, 0.30)
    points = g.node("ShaderNodeVectorMath", {0: field.outputs[0], 3: g.math("MULTIPLY", clear, stars)}, operation="SCALE").outputs[0]
    points = g.node("ShaderNodeVectorMath", {0: points, 1: (0.86, 0.97, 1.12)}, operation="MULTIPLY").outputs[0]
    height = g.math("MAXIMUM", z, 0.0)
    fall = g.math("EXPONENT", g.math("MULTIPLY", height, -4.2))
    dark = g.mix(fall, (0.0032, 0.0085, 0.0190), (0.0130, 0.0330, 0.0560))
    dark = g.node("ShaderNodeVectorMath", {0: dark, 3: air}, operation="SCALE").outputs[0]
    side = g.math("ADD", g.math("MULTIPLY", x, sin(toward)), g.math("MULTIPLY", y, cos(toward)))
    band = g.math("MULTIPLY", g.math("EXPONENT", g.math("MULTIPLY", height, -9.0)), g.math("POWER", g.math("MULTIPLY_ADD", side, 0.5, 0.5, clamp=True), 3.0))
    left = g.node("ShaderNodeVectorMath", {0: (0.055, 0.150, 0.190), 3: g.math("MULTIPLY", band, glow)}, operation="SCALE").outputs[0]
    total = g.node("ShaderNodeVectorMath", {0: g.node("ShaderNodeVectorMath", {0: points, 1: dark}, operation="ADD").outputs[0], 1: left}, operation="ADD").outputs[0]
    g.feed(g.node("ShaderNodeOutputWorld").inputs["Surface"], g.node("ShaderNodeBackground", {"Color": total, "Strength": 1.0}))
    return g
