"""The laptop, the agents' tiles and the emperor penguins."""

from dataclasses import dataclass
from math import cos, pi, radians, sin
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix

from box import across, circle, flat, lettering, simple
from kit import (
    AMBER,
    Graph,
    Point,
    adopt,
    crease,
    cut,
    empty,
    join,
    loft,
    pill,
    rounded,
)

ROWS = (
    (("esc", 1.0), *((f"F{i}", 1.0) for i in range(1, 13)), ("del", 1.5)),
    (*((c, 1.0) for c in "`1234567890-="), ("backspace", 1.5)),
    (("tab", 1.5), *((c, 1.0) for c in "QWERTYUIOP[]\\")),
    (("caps", 1.75), *((c, 1.0) for c in "ASDFGHJKL;'"), ("enter", 1.75)),
    (("shift", 2.25), *((c, 1.0) for c in "ZXCVBNM,./"), ("shift", 2.25)),
    (("ctrl", 1.25), ("fn", 1.0), ("super", 1.0), ("alt", 1.25), ("", 5.5), ("alt", 1.0), ("ctrl", 1.0), ("<", 0.8333), ("^", 0.8333), (">", 0.8334)),
)


class Laptop:
    """A plain dark laptop in centimetres. The hinge runs along +Y; the socket for the cable is on its +X side."""

    WIDTH, DEPTH, THICK = 29.7, 22.4, 1.35
    SCREEN = (28.5, 28.5 * 1720 / 2560)

    def __init__(self, picture: Path, angle: float = 112, pixels: bool = False, glow: float = 1.6) -> None:
        shell = simple("laptop", (0.085, 0.088, 0.093), 0.34, 1, 0.0022, 120)
        plastic = simple("keys", (0.014, 0.0145, 0.016), 0.52, 0, 0.0016, 110)
        dark, legend = simple("well", (0.006, 0.006, 0.007), 0.6), self.legend()
        w, d, t = self.WIDTH / 2, self.DEPTH / 2, self.THICK
        base = loft(
            "base",
            [(rounded(w - 0.45, d - 0.45, 0.9), 0), (rounded(w, d, 1.2), 0.42), (rounded(w, d, 1.2), t - 0.03), (rounded(w - 0.03, d - 0.03, 1.17), t)],
            [shell],
        )
        keys_y, pitch = 3.25, 1.875
        cut(
            base,
            loft(
                "bed",
                [([(x, y + keys_y) for x, y in rounded(14.15, 5.55, 0.35)], t - 0.16), ([(x, y + keys_y) for x, y in rounded(14.15, 5.55, 0.35)], t + 1)],
                [dark],
            ),
        )
        hole = [(y + 4, z + 0.72) for y, z in pill(0.50, 0.205)]
        cut(base, loft("socket", [(hole, w - 0.8), (hole, w + 1)], [dark], across))
        crease(base)
        pad = loft(
            "pad",
            [([(x, y - 7.0) for x, y in rounded(5.6, 3.6, 0.5)], t - 0.01), ([(x, y - 7.0) for x, y in rounded(5.58, 3.58, 0.5)], t + 0.006)],
            [simple("trackpad", (0.075, 0.078, 0.083), 0.28, 0.9)],
        )
        caps, words = [], []
        y = keys_y + 5.35
        for n, row in enumerate(ROWS):
            tall = 1.05 if n == 0 else pitch
            unit = 28.0 / sum(size for _, size in row)
            x = -14.0
            y -= tall
            for name, size in row:
                wide = size * unit
                cx, cy = x + wide / 2, y + tall / 2
                outer = [(a + cx, b + cy) for a, b in rounded(wide / 2 - 0.11, tall / 2 - 0.11, 0.18, 5)]
                inner = [(a + cx, b + cy) for a, b in rounded(wide / 2 - 0.15, tall / 2 - 0.15, 0.16, 5)]
                dish = [(a * 0.35 + cx, b * 0.35 + cy) for a, b in rounded(wide / 2 - 0.15, tall / 2 - 0.15, 0.16, 5)]
                caps.append(loft("key", [(outer, t - 0.15), (outer, t + 0.025), (inner, t + 0.055), (dish, t + 0.046)], [plastic]))
                if name:
                    word = lettering(name, 0.44 if len(name) == 1 else 0.26, legend)
                    word.location = (cx, cy, t + 0.057)
                    words.append(word)
                x += wide
        keys = join(caps, "keys")
        crease(keys, 40)

        lid = empty("lid", (0, d - 0.35, t - 0.10))
        h = 21.0
        back = loft(
            "back",
            [
                ([(a, b + h / 2) for a, b in rounded(w - 0.03, h / 2 - 0.03, 1.17)], -0.52),
                ([(a, b + h / 2) for a, b in rounded(w, h / 2, 1.2)], -0.48),
                ([(a, b + h / 2) for a, b in rounded(w, h / 2, 1.2)], -0.02),
                ([(a, b + h / 2) for a, b in rounded(w - 0.03, h / 2 - 0.03, 1.17)], 0),
            ],
            [shell],
        )
        crease(back)
        glass = loft(
            "glass",
            [
                ([(a, b + h / 2) for a, b in rounded(w - 0.12, h / 2 - 0.12, 1.08)], -0.01),
                ([(a, b + h / 2) for a, b in rounded(w - 0.12, h / 2 - 0.12, 1.08)], 0.012),
            ],
            [self.panel()],
        )
        self.image, material = self.display(picture, pixels, glow)
        screen = flat("screen", *self.SCREEN, material)
        screen.location = (0, h / 2 + 0.25, 0.016)
        adopt(lid, [back, glass, screen])
        hinge = loft("hinge", [(circle(0.36, count=32), -11.5), (circle(0.36, count=32), 11.5)], [dark], across)
        hinge.location = (0, d - 0.35, t - 0.10)
        lid.rotation_euler = (radians(180 - angle), 0, 0)
        self.root = empty("laptop")
        adopt(self.root, [base, pad, keys, hinge, lid, *words])
        self.lid, self.screen = lid, screen

    @staticmethod
    def legend() -> bpy.types.Material:
        """Letters lit from below."""
        g = Graph("legend")
        return g.surface(g.principled(Base_Color=(0.55, 0.57, 0.6), Roughness=0.6, Emission_Color=(0.70, 0.85, 1.0), Emission_Strength=0.45))

    @staticmethod
    def panel() -> bpy.types.Material:
        g = Graph("bezel")
        return g.surface(g.principled(Base_Color=(0.003, 0.003, 0.0035), Roughness=0.08, IOR=1.5))

    def display(self, picture: Path, pixels: bool, glow: float) -> tuple[bpy.types.Node, bpy.types.Material]:
        g = Graph("display")
        uv = g.coords("UV")
        shown = g.image(picture, uv, linear=False)
        color = shown.outputs[0]
        if pixels:
            u, v, _ = g.split(uv)
            across_, down = g.math("FRACT", g.math("MULTIPLY", u, 2560.0)), g.math("FRACT", g.math("MULTIPLY", v, 1720.0))
            stripes = g.node("ShaderNodeCombineXYZ")
            for i in range(3):
                away = g.math("ABSOLUTE", g.math("SUBTRACT", across_, (i + 0.5) / 3))
                g.feed(stripes.inputs[i], g.ramp(away, 0.17, 0.11))
            rows = g.ramp(g.math("ABSOLUTE", g.math("SUBTRACT", down, 0.5)), 0.47, 0.38)
            lit = g.node("ShaderNodeVectorMath", {0: color, 1: stripes}, operation="MULTIPLY")
            color = g.node("ShaderNodeVectorMath", {0: lit, 3: g.math("MULTIPLY", rows, 4.0)}, operation="SCALE").outputs[0]
        # An etched screen, slightly uneven where it has been wiped.
        rough = g.ramp(g.noise(g.coords(), 0.35, 5, 0.6, (1, 2.2, 1)), 0.30, 0.72, (0.13, 0.27))
        return shown, g.surface(g.principled(Base_Color=(0.002, 0.002, 0.002), Roughness=rough, Emission_Color=color, Emission_Strength=glow))


class Tile:
    """One agent: its icon under a glass cover in a metal frame, standing in the snow. Six centimetres square."""

    HALF = 3.0
    FRONT = 0.92
    """How far the glass stands before the middle of the tile."""

    def __init__(self, icon: Path, frame: bpy.types.Material, seed: int = 0) -> None:
        h, corner = self.HALF, 1.05
        shape = [
            (rounded(h - 0.05, h - 0.05, corner - 0.05), -0.45),
            (rounded(h, h, corner), -0.40),
            (rounded(h, h, corner), 0.40),
            (rounded(h - 0.05, h - 0.05, corner - 0.05), 0.45),
        ]
        body = loft("tile", shape, [frame])
        g = Graph("rim")
        level = g.node("ShaderNodeValue")
        self.rim = level.outputs[0]
        rim = g.surface(g.principled(Base_Color=(0.004, 0.004, 0.005), Roughness=0.3, Emission_Color=AMBER, Emission_Strength=g.cast(self.rim, 5)))
        cut(body, loft("trench", [(rounded(h - 0.16, h - 0.16, corner - 0.16), 0.12), (rounded(h - 0.16, h - 0.16, corner - 0.16), 1)], [rim]))
        crease(body)
        front, self.glow = self.face(icon)
        plate = loft("plate", [(rounded(h - 0.42, h - 0.42, corner - 0.40), 0.10), (rounded(h - 0.42, h - 0.42, corner - 0.40), 0.24)], [front])
        crease(plate)
        bevel = 0.20
        edge = [(0.0, 0.28)] + [(bevel * (1 - cos(t * pi / 16)), self.FRONT - bevel * (1 - sin(t * pi / 16))) for t in range(9)]
        cover = loft("cover", [(rounded(h - 0.17 - inset, h - 0.17 - inset, corner - 0.17 - inset), z) for inset, z in edge], [self.glass(seed)])
        crease(cover)
        self.root = empty("tile")
        adopt(self.root, [body, plate, cover])
        for part in (body, plate, cover):
            part.rotation_euler = (pi / 2, 0, 0)

    @staticmethod
    def glass(seed: int) -> bpy.types.Material:
        """Clear glass, not quite even, with a little frost creeping up from the snow."""
        g = Graph("cover")
        at = g.node("ShaderNodeVectorMath", {0: g.coords(), 1: (0, 0, 7.3 * seed)}, operation="ADD").outputs[0]
        _, y, _ = g.split(at)
        clear = g.principled(
            Base_Color=(1, 1, 1),
            Roughness=g.ramp(g.noise(at, 0.8, 5, 0.6), 0.45, 0.75, (0.02, 0.10)),
            IOR=1.64,
            Transmission_Weight=1.0,
            Normal=g.bump(g.noise(at, 0.42, 2, 0.4), 0.016, 1.0),
        )
        frost = g.principled(
            Base_Color=(0.84, 0.90, 0.94), Roughness=0.6, Transmission_Weight=0.35, IOR=1.31, Normal=g.bump(g.noise(at, 30, 4, 0.7), 0.02, 1.0)
        )
        place = g.node("ShaderNodeObjectInfo").outputs["Random"]
        ragged = g.math("ADD", g.math("MULTIPLY", g.noise(at, 2.2, 6, 0.7), 1.6), g.math("MULTIPLY", place, 0.5))
        reach = g.math("SUBTRACT", g.math("ADD", y, 3.75), ragged)
        return g.surface(g.node("ShaderNodeMixShader", {0: g.ramp(reach, 0.30, -0.10, (0, 0.85)), 1: clear, 2: frost}))

    def face(self, icon: Path) -> tuple[bpy.types.Material, bpy.types.NodeSocket]:
        g = Graph(icon.stem)
        x, y, _ = g.split(g.coords())
        size = 2 * (self.HALF - 0.75)
        uv = g.node("ShaderNodeCombineXYZ", {0: g.math("MULTIPLY_ADD", x, 1 / size, 0.5), 1: g.math("MULTIPLY_ADD", y, 1 / size, 0.5)})
        art = g.image(icon, uv, linear=False)
        art.extension = "CLIP"
        color = g.mix(art.outputs["Alpha"], (0.010, 0.012, 0.015), art.outputs["Color"])
        light = g.node("ShaderNodeValue")
        light.outputs[0].default_value = 0.02
        # Dark pictures shine brighter, so every icon can be read.
        pixels = np.empty(len(art.image.pixels), np.float32)
        art.image.pixels.foreach_get(pixels)
        pixels = pixels.reshape(-1, 4)
        # The eye takes little light from blue and purple.
        seen = 0.4 * pixels[:, :3].max(-1) ** 2.2 + 0.6 * pixels[:, :3] ** 2.2 @ np.array((0.21, 0.72, 0.07), np.float32)
        mean = float((seen * pixels[:, 3]).mean())
        self.tint = tuple(float(v) for v in (pixels[:, :3] ** 2.2 * pixels[:, 3:]).mean(0))
        """The mean colour of the picture, which it casts on the snow."""
        gain = float(np.clip((0.22 / max(mean, 1e-3)) ** 0.6, 0.85, 4.2))
        shade = g.principled(
            Base_Color=g.mix(0.6, color, (0, 0, 0)), Roughness=0.45, Emission_Color=color, Emission_Strength=g.math("MULTIPLY", light.outputs[0], gain)
        )
        return g.surface(shade), light.outputs[0]


def feathers() -> bpy.types.Material:
    """Emperor markings by position: black back, white front, a pale gold patch at the neck."""
    g = Graph("feathers")
    # The place on the bird before it is posed, from 0 to 1.
    x, y, z = g.split(g.node("ShaderNodeAttribute", attribute_name="rest").outputs["Vector"])
    at = g.coords()
    nap = g.noise(at, 70, 4, 0.7, (1, 1, 0.25))
    wobble = g.math("MULTIPLY", g.math("SUBTRACT", g.noise(at, 9, 3), 0.5), 0.06)
    side = g.math("ABSOLUTE", g.math("SUBTRACT", x, 0.5))
    front = g.ramp(g.math("SUBTRACT", g.math("ADD", y, wobble), g.math("ADD", 0.53, g.math("MULTIPLY", side, 0.42))), -0.015, 0.015)
    front = g.math("MULTIPLY", front, g.ramp(z, 0.815, 0.795))
    front = g.math("MULTIPLY", front, g.ramp(z, 0.035, 0.06))
    patch = g.math("MULTIPLY", g.ramp(g.math("ABSOLUTE", g.math("SUBTRACT", z, 0.835)), 0.055, 0.02), g.ramp(side, 0.10, 0.17))
    patch = g.math("MULTIPLY", patch, g.ramp(g.math("ABSOLUTE", g.math("SUBTRACT", y, 0.52)), 0.14, 0.07))
    chest = g.mix(g.ramp(z, 0.62, 0.80), (0.80, 0.80, 0.77), (0.80, 0.66, 0.34))
    head = g.ramp(z, 0.80, 0.84)
    back = g.mix(head, g.mix(nap, (0.030, 0.036, 0.045), (0.098, 0.112, 0.132)), (0.012, 0.012, 0.015))
    color = g.mix(patch, g.mix(front, back, chest), (0.75, 0.42, 0.10))
    return g.surface(g.principled(Base_Color=color, Roughness=0.55, Sheen_Weight=0.95, Sheen_Roughness=0.42, Normal=g.bump(nap, 0.006, 0.7)))


@dataclass(frozen=True)
class Pose:
    """How a penguin stands. Angles in radians: head turned left and raised, body leaning forward, each flipper held out from the side."""

    turn: float = 0.0
    nod: float = 0.0
    lean: float = 0.0
    flippers: tuple[float, float] = (0.0, 0.0)
    stride: float = 0.0
    """How far one foot stands before the other, in metres."""
    hunch: float = 0.0
    """1 for a resting bird with its head drawn down between its shoulders."""


def turned(points: np.ndarray, angle: float, axis: int, pivot: Point) -> np.ndarray:
    return (points - pivot) @ np.array(Matrix.Rotation(angle, 3, "XYZ"[axis])).T + pivot


def posed(points: np.ndarray, kind: str, side: int, pose: Pose, up: float = 0.0) -> np.ndarray:
    """Move one part's points into the pose. With `up` the neck stretches and the bill rises."""
    p = points.copy()
    if kind == "flipper":
        p = turned(p, -side * (pose.flippers[(side + 1) // 2] + 0.10 * up), 1, (side * 0.158, 0, 0.735))
    if kind == "foot":
        p[:, 1] += side * pose.stride
        return p
    if kind in ("body", "beak"):
        share = np.clip((p[:, 2] - 0.78) / 0.20, 0, 1)
        share = (share * share * (3 - 2 * share))[:, None]
        # The bill rises about the back of the skull.
        head = turned(p, pose.nod * (1 - 0.7 * up) + 0.86 * up, 0, (0, -0.01, 0.94))
        head = turned(head, pose.turn * (1 - 0.55 * up), 2, (0, 0.01, 0))
        head[:, 2] += 0.075 * up - 0.11 * pose.hunch * (1 - 0.6 * up)
        head[:, 1] += 0.035 * pose.hunch
        p = p * (1 - share) + head * share
    bend = np.clip(p[:, 2] / 0.5, 0, 1)[:, None]
    return p * (1 - bend) + turned(p, 0.11 * up - pose.lean, 0, (0, 0, 0.05)) * bend


def penguin(pose: Pose, skin: bpy.types.Material, horn: bpy.types.Material) -> tuple[bpy.types.Object, list[bpy.types.ShapeKey]]:
    """An emperor penguin 1.13 m tall, facing +Y with its feet at the origin, and the keys that make it look up."""
    rings = (
        (0.030, 0.06, 0.06, 0.00),
        (0.045, 0.125, 0.125, 0.00),
        (0.10, 0.168, 0.160, 0.00),
        (0.20, 0.196, 0.188, 0.005),
        (0.33, 0.212, 0.204, 0.015),
        (0.48, 0.210, 0.200, 0.020),
        (0.62, 0.192, 0.180, 0.015),
        (0.74, 0.158, 0.146, 0.005),
        (0.83, 0.112, 0.108, 0.000),
        (0.90, 0.078, 0.082, 0.005),
        (0.955, 0.070, 0.078, 0.015),
        (1.005, 0.073, 0.087, 0.027),
        (1.050, 0.071, 0.087, 0.032),
        (1.090, 0.058, 0.070, 0.028),
        (1.118, 0.034, 0.042, 0.022),
        (1.128, 0.006, 0.008, 0.02),
    )
    count = 40
    profile = [([(w * cos(2 * pi * i / count), d * sin(2 * pi * i / count) + shift) for i in range(count)], z) for z, w, d, shift in rings]
    parts = [("body", 0, loft("body", profile, [skin]))]
    bill = []
    for t in np.linspace(0, 1, 8):
        r = 0.021 * (1 - t) ** 0.7 + 0.002
        bill.append(([(r * 0.75 * cos(2 * pi * i / 16), r * sin(2 * pi * i / 16) + 1.022 - 0.022 * t**2) for i in range(16)], 0.100 + 0.105 * t))
    parts.append(("beak", 0, loft("beak", bill, [horn], lambda a, b, c: (a, c, b))))
    for side in (-1, 1):
        flipper = []
        for t in np.linspace(0, 1, 12):
            wide = 0.058 * (sin(pi * min(t * 0.86 + 0.14, 1)) ** 0.6) + 0.004
            thick = 0.014 * (1 - t) + 0.004
            out, drop = 0.158 + 0.085 * sin(t * 1.9), 0.735 - 0.40 * t
            flipper.append(([(side * (out + thick * cos(2 * pi * i / 16)), wide * sin(2 * pi * i / 16) - 0.015 - 0.045 * t) for i in range(16)], drop))
        parts.append(("flipper", side, loft("flipper", flipper, [skin])))
        foot = [
            ([(side * 0.075 + 0.055 * s * cos(2 * pi * i / 20), 0.055 + 0.095 * s * sin(2 * pi * i / 20)) for i in range(20)], z)
            for z, s in ((0.0, 1.0), (0.018, 1.0), (0.034, 0.7), (0.040, 0.2))
        ]
        parts.append(("foot", side, loft("foot", foot, [horn])))
    tail = [
        ([(0.055 * (1 - t * 0.6) * cos(2 * pi * i / 16), -0.13 - 0.12 * t + 0.02 * sin(2 * pi * i / 16)) for i in range(16)], 0.13 - 0.10 * t)
        for t in np.linspace(0, 1, 6)
    ]
    parts.append(("tail", 0, loft("tail", tail, [horn])))
    root, keys = empty("penguin"), []
    for kind, side, part in parts:
        points = np.empty((len(part.data.vertices), 3), np.float32)
        part.data.vertices.foreach_get("co", points.reshape(-1))
        rest = (points - (-0.212, -0.189, 0.03)) / (0.424, 0.413, 1.098)
        part.data.attributes.new("rest", "FLOAT_VECTOR", "POINT").data.foreach_set("vector", rest.astype(np.float32).reshape(-1))
        part.data.vertices.foreach_set("co", posed(points, kind, side, pose).astype(np.float32).reshape(-1))
        if kind != "foot":
            part.shape_key_add(name="rest")
            key = part.shape_key_add(name="up")
            key.data.foreach_set("co", posed(points, kind, side, pose, 1.0).astype(np.float32).reshape(-1))
            keys.append(key)
        smooth = part.modifiers.new("smooth", "SUBSURF")
        smooth.levels = smooth.render_levels = 2
    adopt(root, [part for _, _, part in parts])
    return root, keys


class Colony:
    """Penguins at given places. No two stand, sway or look up alike."""

    def __init__(self, places: list[tuple[Point, float]], seed: int = 3) -> None:
        rng = np.random.default_rng(seed)
        skin, horn = feathers(), simple("beak", (0.018, 0.016, 0.018), 0.35)
        self.birds = []
        for at, heading in places:
            pose = Pose(
                float(np.clip(rng.normal() * 0.75, -1.3, 1.3)),
                float(rng.choice((-0.45, -0.12, 0.0, 0.10)) + rng.normal() * 0.06),
                float(rng.normal() * 0.07 + 0.02),
                tuple(np.maximum(rng.normal(0.05, 0.13, 2) + (rng.random() < 0.3) * 0.40, -0.04)),
                float(rng.normal() * 0.045),
                float(rng.random() < 0.45) * float(rng.uniform(0.5, 1.2)),
            )
            root, keys = penguin(pose, skin, horn)
            root.location = at
            # Some are fat for the winter, others have starved through it.
            tall, stout = float(rng.uniform(0.88, 1.08)), float(rng.uniform(0.90, 1.16))
            root.scale = (tall * stout, tall * stout, tall)
            self.birds.append((root, keys, heading, rng.uniform(0, 2 * pi), rng.uniform(0.5, 1.0), rng.uniform(0, 1)))

    def pose(self, seconds: float, frame: int, lift: float = 0) -> None:
        """`lift` runs from 0 to 1 while they look up. Some start late and a few never do."""
        for root, keys, heading, phase, pace, late in self.birds:
            sway = sin(seconds * pace * 1.7 + phase)
            root.rotation_euler = (0.02 * sin(seconds * pace + phase * 2), 0.035 * sway, heading + 0.10 * sin(seconds * 0.6 * pace + phase * 3))
            root.keyframe_insert("rotation_euler", frame=frame)
            t = min(max((lift - 0.55 * late) / 0.45, 0), 1) if late < 0.85 else 0.0
            for key in keys:
                key.value = t * t * (3 - 2 * t)
                key.keyframe_insert("value", frame=frame)
