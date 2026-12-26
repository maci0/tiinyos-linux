"""Everything that keeps the box company: a laptop, the agents' tiles and emperor penguins."""

from math import cos, pi, radians, sin
from pathlib import Path

import bpy
import numpy as np
from box import across, circle, flat, lettering, simple
from kit import AMBER, Graph, Point, adopt, crease, cut, empty, join, loft, pill, rounded
from mathutils import Vector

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
        dark, legend = simple("well", (0.006, 0.006, 0.007), 0.6), simple("legend", (0.55, 0.57, 0.6), 0.6)
        w, d, t = self.WIDTH / 2, self.DEPTH / 2, self.THICK
        base = loft("base", [(rounded(w - 0.45, d - 0.45, 0.9), 0), (rounded(w, d, 1.2), 0.42), (rounded(w, d, 1.2), t - 0.03), (rounded(w - 0.03, d - 0.03, 1.17), t)], [shell])
        keys_y, pitch = 3.25, 1.875
        cut(base, loft("bed", [([(x, y + keys_y) for x, y in rounded(14.15, 5.55, 0.35)], t - 0.16), ([(x, y + keys_y) for x, y in rounded(14.15, 5.55, 0.35)], t + 1)], [dark]))
        hole = [(y + 4, z + 0.72) for y, z in pill(0.50, 0.205)]
        cut(base, loft("socket", [(hole, w - 0.8), (hole, w + 1)], [dark], across))
        crease(base)
        pad = loft("pad", [([(x, y - 7.0) for x, y in rounded(5.6, 3.6, 0.5)], t - 0.01), ([(x, y - 7.0) for x, y in rounded(5.58, 3.58, 0.5)], t + 0.006)], [simple("trackpad", (0.075, 0.078, 0.083), 0.28, 0.9)])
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
                caps.append(loft("key", [(outer, t - 0.15), (outer, t + 0.025), (inner, t + 0.055)], [plastic]))
                if name:
                    word = lettering(name, 0.44 if len(name) == 1 else 0.26, legend)
                    word.location = (cx, cy, t + 0.057)
                    words.append(word)
                x += wide
        keys = join(caps, "keys")
        crease(keys, 40)

        lid = empty("lid", (0, d - 0.35, t - 0.10))
        h = 21.0
        back = loft("back", [([(a, b + h / 2) for a, b in rounded(w - 0.03, h / 2 - 0.03, 1.17)], -0.52), ([(a, b + h / 2) for a, b in rounded(w, h / 2, 1.2)], -0.48), ([(a, b + h / 2) for a, b in rounded(w, h / 2, 1.2)], -0.02), ([(a, b + h / 2) for a, b in rounded(w - 0.03, h / 2 - 0.03, 1.17)], 0)], [shell])
        crease(back)
        glass = loft("glass", [([(a, b + h / 2) for a, b in rounded(w - 0.12, h / 2 - 0.12, 1.08)], -0.01), ([(a, b + h / 2) for a, b in rounded(w - 0.12, h / 2 - 0.12, 1.08)], 0.012)], [self.panel()])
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
        return shown, g.surface(g.principled(Base_Color=(0.002, 0.002, 0.002), Roughness=0.10, Emission_Color=color, Emission_Strength=glow))


class Tile:
    """One agent: its icon behind glass in a metal frame, standing in the snow. Six centimetres square."""

    HALF = 3.0

    def __init__(self, icon: Path, frame: bpy.types.Material) -> None:
        h, corner = self.HALF, 1.05
        shape = [(rounded(h - 0.05, h - 0.05, corner - 0.05), -0.45), (rounded(h, h, corner), -0.40), (rounded(h, h, corner), 0.40), (rounded(h - 0.05, h - 0.05, corner - 0.05), 0.45)]
        body = loft("tile", shape, [frame])
        g = Graph("rim")
        level = g.node("ShaderNodeValue")
        self.rim = level.outputs[0]
        rim = g.surface(g.principled(Base_Color=(0.004, 0.004, 0.005), Roughness=0.3, Emission_Color=AMBER, Emission_Strength=g.cast(self.rim, 5)))
        cut(body, loft("trench", [(rounded(h - 0.16, h - 0.16, corner - 0.16), 0.30), (rounded(h - 0.16, h - 0.16, corner - 0.16), 1)], [rim]))
        crease(body)
        front, self.glow = self.face(icon)
        plate = loft("plate", [(rounded(h - 0.32, h - 0.32, corner - 0.30), 0.28), (rounded(h - 0.32, h - 0.32, corner - 0.30), 0.42), (rounded(h - 0.36, h - 0.36, corner - 0.34), 0.45)], [front])
        crease(plate)
        self.root = empty("tile")
        adopt(self.root, [body, plate])
        for part in (body, plate):
            part.rotation_euler = (pi / 2, 0, 0)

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
        # The pictures sit under clear glass.
        shade = g.principled(Base_Color=g.mix(0.6, color, (0, 0, 0)), Roughness=0.45, Coat_Weight=1.0, Coat_IOR=1.5, Coat_Roughness=0.015,
                             Emission_Color=color, Emission_Strength=light.outputs[0])
        return g.surface(shade), light.outputs[0]


def feathers() -> bpy.types.Material:
    """Emperor markings by position: black back, white front, a pale gold patch at the neck."""
    g = Graph("feathers")
    x, y, z = g.split(g.coords("Generated"))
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
    color = g.mix(front, g.mix(nap, (0.008, 0.009, 0.012), (0.035, 0.040, 0.050)), chest)
    color = g.mix(patch, color, (0.75, 0.42, 0.10))
    return g.surface(g.principled(Base_Color=color, Roughness=0.62, Sheen_Weight=0.25, Sheen_Roughness=0.35, Normal=g.bump(nap, 0.006, 0.7)))


def penguin(height: float = 1.15) -> list[bpy.types.Object]:
    """An emperor penguin in metres, facing +Y with its feet at the origin. Returns meshes to instance together."""
    skin = feathers()
    horn = simple("beak", (0.018, 0.016, 0.018), 0.35)
    rings = (
        (0.030, 0.06, 0.06, 0.00), (0.045, 0.125, 0.125, 0.00), (0.10, 0.168, 0.160, 0.00), (0.20, 0.196, 0.188, 0.005), (0.33, 0.212, 0.204, 0.015),
        (0.48, 0.210, 0.200, 0.020), (0.62, 0.192, 0.180, 0.015), (0.74, 0.163, 0.150, 0.005), (0.83, 0.126, 0.118, 0.000), (0.90, 0.092, 0.092, 0.005),
        (0.955, 0.076, 0.081, 0.015), (1.005, 0.074, 0.086, 0.025), (1.050, 0.071, 0.085, 0.030), (1.090, 0.058, 0.070, 0.028), (1.118, 0.034, 0.042, 0.022), (1.128, 0.006, 0.008, 0.02),
    )
    count = 40
    profile = [([(w * cos(2 * pi * i / count), d * sin(2 * pi * i / count) + shift) for i in range(count)], z) for z, w, d, shift in rings]
    body = loft("body", profile, [skin])
    beak = []
    for t in np.linspace(0, 1, 8):
        r = 0.021 * (1 - t) ** 0.7 + 0.002
        beak.append(([(r * 0.75 * cos(2 * pi * i / 16), r * sin(2 * pi * i / 16) + 1.022 - 0.022 * t**2) for i in range(16)], 0.100 + 0.085 * t))
    parts = [body, loft("beak", beak, [horn], lambda a, b, c: (a, c, b))]
    for side in (-1, 1):
        flipper = []
        for t in np.linspace(0, 1, 12):
            wide = 0.058 * (sin(pi * min(t * 0.86 + 0.14, 1)) ** 0.6) + 0.004
            thick = 0.014 * (1 - t) + 0.004
            out, drop = 0.158 + 0.085 * sin(t * 1.9), 0.735 - 0.40 * t
            flipper.append(([(side * (out + thick * cos(2 * pi * i / 16)), wide * sin(2 * pi * i / 16) - 0.015 - 0.045 * t) for i in range(16)], drop))
        parts.append(loft("flipper", flipper, [skin if side else horn]))
        foot = [([(side * 0.075 + 0.055 * s * cos(2 * pi * i / 20), 0.055 + 0.095 * s * sin(2 * pi * i / 20)) for i in range(20)], z) for z, s in ((0.0, 1.0), (0.018, 1.0), (0.034, 0.7), (0.040, 0.2))]
        parts.append(loft("foot", foot, [horn]))
    tail = [([(0.055 * (1 - t * 0.6) * cos(2 * pi * i / 16), -0.13 - 0.12 * t + 0.02 * sin(2 * pi * i / 16)) for i in range(16)], 0.13 - 0.10 * t) for t in np.linspace(0, 1, 6)]
    parts.append(loft("tail", tail, [horn]))
    for part in parts:
        smooth = part.modifiers.new("smooth", "SUBSURF")
        smooth.levels = smooth.render_levels = 2
    root = empty("penguin")
    root.scale = (height / 1.128,) * 3
    adopt(root, parts)
    return [root, *parts]


class Colony:
    """Penguins at given places, each leaning and swaying a little on its own beat."""

    def __init__(self, places: list[tuple[Point, float]], seed: int = 3) -> None:
        rng = np.random.default_rng(seed)
        first = penguin()
        self.birds = []
        for n, (at, heading) in enumerate(places):
            root = first[0] if n == 0 else first[0].copy()
            if n:
                bpy.context.scene.collection.objects.link(root)
                for part in first[1:]:
                    twin = part.copy()
                    bpy.context.scene.collection.objects.link(twin)
                    twin.parent = root
            root.location = at
            root.scale = (float(rng.uniform(0.92, 1.06)),) * 3
            self.birds.append((root, heading, rng.uniform(0, 2 * pi), rng.uniform(0.5, 1.0), Vector(at)))

    def pose(self, seconds: float, frame: int, lift: float = 0) -> None:
        for root, heading, phase, pace, at in self.birds:
            sway = sin(seconds * pace * 1.7 + phase)
            root.rotation_euler = (0.03 * sin(seconds * pace + phase * 2) - 0.10 * lift, 0.045 * sway, heading + 0.16 * sin(seconds * 0.6 * pace + phase * 3))
            root.location = at
            root.keyframe_insert("rotation_euler", frame=frame)
