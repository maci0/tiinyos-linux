"""The Tiiny Pocket, a USB-C plug and its cable, in centimetres.

The box is 142 x 80 x 22 mm on 2.4 mm feet with 10 mm corners, measured off the manufacturer's product
pictures. -X is the end with two ports, +Y the side with the third port, the vents and the button.
"""

from collections.abc import Sequence
from math import cos, pi, sin

import bpy
from kit import AMBER, ASSETS, CORE, Axes, Graph, add_mesh, adopt, crease, cut, empty, loft, pill, rounded
from mathutils import Vector

HALF = (7.1, 4.0, 1.085)
CORNER = 1.0
FEET = 0.24
PAD = (-4.79, 2.53)
BUTTON = (-5.585, 2.53, HALF[2])
PORT = (-HALF[0], -1.037, -0.05)
"""The port marked "To PC"."""
RECESS = 0.15
SIDE_PORT = (-4.53, 0.0)
FONT = ASSETS / "font"
PANEL = ASSETS / "panel"

PLUG_SHELL = 0.665
PLUG_BODY = 2.3
PLUG_BOOT = 1.5
CABLE_RADIUS = 0.19


def across(a: float, b: float, c: float) -> tuple[float, float, float]:
    """Outline in the YZ plane, depth along +X."""
    return (c, a, b)


def aluminium() -> bpy.types.Material:
    """Bead-blasted black metal with a plastic band set into the vented end for the antennas."""
    g = Graph("aluminium")
    at = g.coords()
    x, _, z = g.split(at)
    blast = g.noise(at, 130, 3, 0.7)
    patina = g.noise(at, 1.1, 5)
    smear = g.noise(at, 6, 5, 0.6, (1, 1, 0.3))
    edge = g.node("ShaderNodeBevel", {"Radius": 0.012}, samples=6)
    normal = g.bump(blast, 0.0028, 0.65, edge)
    qx = g.math("SUBTRACT", 4.79 + 0.52, x)
    qz = g.math("SUBTRACT", g.math("ABSOLUTE", z), 0.85 - 0.52)
    outside = g.math("SQRT", g.math("ADD", g.math("POWER", g.math("MAXIMUM", qx, 0.0), 2.0), g.math("POWER", g.math("MAXIMUM", qz, 0.0), 2.0)))
    band = g.math("SUBTRACT", g.math("ADD", outside, g.math("MINIMUM", g.math("MAXIMUM", qx, qz), 0.0)), 0.52)
    metal = g.principled(
        Base_Color=g.mix(patina, (0.095, 0.098, 0.103), (0.135, 0.139, 0.146)), Metallic=1.0,
        Roughness=g.math("ADD", 0.30, g.math("MULTIPLY", smear, 0.14)), Normal=normal,
    )
    plastic = g.principled(Base_Color=(0.012, 0.013, 0.014), Roughness=0.42, Normal=g.bump(blast, 0.0018, 0.6, edge))
    shade = g.node("ShaderNodeMixShader", {0: g.ramp(band, 0.004, -0.004), 1: metal, 2: plastic})
    groove = g.ramp(g.math("ABSOLUTE", band), 0.016, 0.009)
    return g.surface(g.node("ShaderNodeMixShader", {0: groove, 1: shade, 2: g.principled(Base_Color=(0.002, 0.002, 0.002), Roughness=0.9)}))


def glass() -> tuple[bpy.types.Material, bpy.types.NodeSocket]:
    """Clear glass over a black relief. Returns how far the light has spread from the button, in centimetres."""
    g = Graph("panel")
    at = g.coords()
    x, y, _ = g.split(at)
    uv = g.node("ShaderNodeCombineXYZ", {
        0: g.math("MULTIPLY_ADD", x, 1 / (2 * HALF[0]), 0.5), 1: g.math("MULTIPLY_ADD", y, 1 / (2 * HALF[1]), 0.5),
    })
    printed = g.image(PANEL / "panel_print.png", uv).outputs[0]
    line = g.image(PANEL / "panel_line.png", uv).outputs[0]
    height = g.image(PANEL / "panel_height.png", uv).outputs[0]
    smudge = g.noise(at, 0.55, 6, 0.62, (1, 1.8, 1))
    fine = g.noise(at, 9, 6, 0.7, (1, 4, 1))
    dust = g.ramp(g.noise(at, 42, 2, 0.5), 0.69, 0.75)
    haze = g.math("MULTIPLY", g.ramp(smudge, 0.45, 0.75), g.ramp(fine, 0.3, 0.7))
    color = g.mix(line, (0.0075, 0.008, 0.009), (0.003, 0.0033, 0.004))
    color = g.mix(printed, color, (0.36, 0.37, 0.385))
    color = g.mix(g.math("MULTIPLY", dust, 0.16), color, (0.5, 0.55, 0.6))
    lit = g.node("ShaderNodeValue")
    lit.outputs[0].default_value = 0
    away = g.node("ShaderNodeVectorMath", {0: at, 1: BUTTON}, operation="DISTANCE").outputs["Value"]
    behind = g.math("SUBTRACT", lit.outputs[0], away)
    wave = g.math("MULTIPLY", g.ramp(behind, 0, 5, (1, 0.22)), g.ramp(behind, -0.5, 0.7))
    glow = g.math("MULTIPLY", g.math("MULTIPLY", line, wave), g.ramp(lit.outputs[0], 0, 0.05))
    flow = g.math("ADD", 0.7, g.math("MULTIPLY", g.noise(at, 1.6, 3), 0.6))
    shade = g.principled(
        Base_Color=color, Roughness=0.36, IOR=1.5, Normal=g.bump(height, 0.075, 1.0), Specular_IOR_Level=0.35,
        Coat_Weight=1.0, Coat_IOR=1.52, Coat_Roughness=g.math("ADD", 0.012, g.math("MULTIPLY", haze, 0.085)),
        Emission_Color=AMBER, Emission_Strength=g.cast(g.math("MULTIPLY", g.math("MULTIPLY", glow, flow), 2.6), 9),
    )
    return g.surface(shade), lit.outputs[0]


def simple(name: str, color: tuple[float, float, float], rough: float, metal: float = 0, grain: float = 0, scale: float = 60) -> bpy.types.Material:
    g = Graph(name)
    normal = g.bump(g.noise(g.coords(), scale, 4, 0.7), grain, 0.8, g.node("ShaderNodeBevel", {"Radius": 0.012}, samples=4)) if grain else None
    inputs: dict[str, object] = {"Base_Color": color, "Roughness": rough, "Metallic": metal}
    if normal is not None:
        inputs["Normal"] = normal
    return g.surface(g.principled(**inputs))


def grille() -> bpy.types.Material:
    """Perforated sheet behind the vents."""
    g = Graph("grille")
    x, y, z = g.split(g.coords())
    a = g.math("SINE", g.math("MULTIPLY", g.math("ADD", g.math("ADD", x, y), z), 62.0))
    b = g.math("SINE", g.math("MULTIPLY", g.math("SUBTRACT", g.math("ADD", x, y), z), 62.0))
    hole = g.ramp(g.math("MULTIPLY", a, b), -0.05, 0.35)
    return g.surface(g.principled(Base_Color=g.mix(hole, (0.028, 0.029, 0.031), (0.001, 0.001, 0.001)), Metallic=0.6, Roughness=0.4, Normal=g.bump(hole, -0.03, 0.8)))


def lamp() -> tuple[bpy.types.Material, bpy.types.NodeSocket]:
    """The power button: dark satin plastic that turns into a lamp."""
    g = Graph("lamp")
    x, y, _ = g.split(g.coords())
    r = g.math("SQRT", g.math("ADD", g.math("POWER", x, 2.0), g.math("POWER", y, 2.0)))
    core = g.ramp(r, 0.60, 0.0)
    power = g.node("ShaderNodeValue")
    power.outputs[0].default_value = 0
    grain = g.noise(g.coords(), 160, 3, 0.7)
    shade = g.principled(
        Base_Color=(0.022, 0.024, 0.027), Roughness=0.38, Normal=g.bump(grain, 0.002, 0.5),
        Emission_Color=g.mix(core, AMBER, CORE),
        Emission_Strength=g.cast(g.math("MULTIPLY", power.outputs[0], g.ramp(r, 0.60, 0.0, (1.7, 3.6))), 6),
    )
    return g.surface(shade), power.outputs[0]


def circle(radius: float, x: float = 0, y: float = 0, count: int = 96) -> list[tuple[float, float]]:
    return [(x + radius * cos(2 * pi * i / count), y + radius * sin(2 * pi * i / count)) for i in range(count)]


def lettering(text: str, size: float, material: bpy.types.Material, font: str = "suse-medium") -> bpy.types.Object:
    curve = bpy.data.curves.new(text, "FONT")
    curve.body, curve.size = text, size
    curve.font = bpy.data.fonts.load(str(FONT / f"{font}.ttf"), check_existing=True)
    curve.align_x, curve.align_y = "CENTER", "CENTER"
    curve.materials.append(material)
    made = bpy.data.objects.new(text, curve)
    bpy.context.scene.collection.objects.link(made)
    return made


class Box:
    """The box under one parent, with the sockets that light it."""

    def __init__(self) -> None:
        body, dark, steel, gold = (
            aluminium(), simple("void", (0.004, 0.004, 0.005), 0.7),
            simple("steel", (0.56, 0.57, 0.58), 0.24, 1, 0.0006, 30), simple("gold", (0.83, 0.58, 0.22), 0.2, 1),
        )
        floor = simple("recess", (0.020, 0.021, 0.023), 0.40, 0.3, 0.0022, 130)
        hx, hy, hz = HALF
        outline = lambda inset: rounded(hx - inset, hy - inset, CORNER - inset)  # noqa: E731
        shell = loft("body", [(outline(0.035), -hz), (outline(0), -hz + 0.035), (outline(0), hz - 0.03), (outline(0.03), hz)], [body])
        cut(shell, loft("well", [(outline(0.075), hz - 0.06), (outline(0.075), hz + 1)], [dark]))

        # The recesses slope inward to a flat floor.
        cut(shell, loft("recess", [(rounded(2.03, 0.77, 0.65), -hx - 0.05), (rounded(1.87, 0.61, 0.50), -hx + RECESS)], [floor], across))
        side = [[(a + SIDE_PORT[0], b + SIDE_PORT[1]) for a, b in ring] for ring in (rounded(1.005, 0.795, 0.43), rounded(0.87, 0.66, 0.31))]
        along: Axes = lambda a, b, c: (a, c, b)  # noqa: E731
        cut(shell, loft("recess", [(side[0], hy + 0.05), (side[1], hy - RECESS)], [floor], along))
        for y in (-PORT[1], PORT[1]):
            hole = [(a + y, b + PORT[2]) for a, b in pill(0.505, 0.21)]
            cut(shell, loft("hole", [(hole, -hx - 1), (hole, -hx + RECESS + 0.72)], [dark], across))
        hole = [(a + SIDE_PORT[0], b + SIDE_PORT[1]) for a, b in pill(0.505, 0.21)]
        cut(shell, loft("hole", [(hole, hy + 1), (hole, hy - RECESS - 0.72)], [dark], along))
        small = [(a, b + PORT[2] - 0.02) for a, b in pill(0.117, 0.064, 8)]
        cut(shell, loft("reset", [(small, -hx - 1), (small, -hx + RECESS + 0.3)], [dark], across))
        self.vents(shell, along)
        crease(shell)

        glass_, self.lines = glass()
        lid = loft("lid", [(outline(0.085), hz - 0.06), (outline(0.085), hz - 0.012), (outline(0.097), hz + 0.002)], [glass_])
        cut(lid, loft("seat", [([(a + PAD[0], b + PAD[1]) for a, b in pill(1.42, 0.783)], hz - 1), ([(a + PAD[0], b + PAD[1]) for a, b in pill(1.42, 0.783)], hz + 1)], [dark]))
        crease(lid)
        label = lettering("To PC", 0.165, simple("print", (0.50, 0.51, 0.52), 0.5))
        label.location = (-hx + RECESS - 0.003, PORT[1], 0.252)
        label.rotation_euler = (pi / 2, 0, -pi / 2)
        parts = [shell, lid, label, *self.button(dark), *self.feet()]
        for y in (-PORT[1], PORT[1]):
            made = self.receptacle(steel, dark, gold)
            made.location = (-hx + RECESS, y, PORT[2])
            parts.append(made)
        third = self.receptacle(steel, dark, gold)
        third.location = (SIDE_PORT[0], hy - RECESS, SIDE_PORT[1])
        third.rotation_euler = (0, 0, -pi / 2)
        parts.append(third)
        self.root = empty("box")
        adopt(self.root, parts)
        self.light = bpy.data.lights.new("button light", "AREA")
        self.light.shape = "DISK"
        self.light.size = 1.1
        self.light.color = AMBER
        self.light.energy = 0
        glow = bpy.data.objects.new("button light", self.light)
        bpy.context.scene.collection.objects.link(glow)
        glow.location = (BUTTON[0], BUTTON[1], BUTTON[2] + 0.10)
        glow.rotation_euler = (pi, 0, 0)
        glow.visible_camera = glow.visible_glossy = False
        glow.parent = self.root

    @staticmethod
    def vents(shell: bpy.types.Object, along: Axes) -> None:
        mesh = grille()
        slant = lambda ring, x, z, lean: [(x + lean * (a - b) * 0.7071, z + (a + b) * 0.7071) for a, b in ring]  # noqa: E731
        long, short = pill(0.55, 0.122, 10), pill(0.25, 0.122, 10)
        slots = [(long, -2.69 + 0.46 * i, 0.0) for i in range(14)] + [(short, -2.93, -0.20), (short, 3.57, 0.23)]
        for ring, x, z in slots:
            cut(shell, loft("slot", [(slant(ring, x, z, -1), HALF[1] + 0.5), (slant(ring, x, z, -1), HALF[1] - 0.16)], [mesh], along))
        for i in range(14):
            ring = slant(pill(0.40, 0.105, 10), -2.80 + 0.43 * i, 0, 1)
            cut(shell, loft("slot", [(ring, HALF[0] + 0.5), (ring, HALF[0] - 0.16)], [mesh], across))

    def button(self, dark: bpy.types.Material) -> list[bpy.types.Object]:
        """A pill flush with the glass, holding the power button and the microphone."""
        z = HALF[2]
        satin = simple("satin", (0.012, 0.0125, 0.0135), 0.24, 0, 0.0008, 140)
        shift = lambda ring: [(a + PAD[0], b + PAD[1]) for a, b in ring]  # noqa: E731
        pad = loft("pad", [(shift(pill(1.39, 0.753)), z - 0.08), (shift(pill(1.39, 0.753)), z + 0.012), (shift(pill(1.37, 0.733)), z + 0.026)], [satin])
        cut(pad, loft("socket", [(circle(0.622, BUTTON[0], BUTTON[1]), z - 0.03), (circle(0.622, BUTTON[0], BUTTON[1]), z + 1)], [dark]))
        for x, ring in ((-4.59, pill(0.18, 0.060, 10)), (-4.22, pill(0.20, 0.016, 6)), (-3.995, circle(0.05, count=24))):
            slit = [(x + a, PAD[1] + b) for a, b in ring]
            cut(pad, loft("mic", [(slit, z - 0.01), (slit, z + 1)], [dark]))
        crease(pad)
        lamp_, self.power = lamp()
        rings = [(circle(0.598), -0.07), (circle(0.598), 0.012), (circle(0.580), 0.028), (circle(0.46), 0.020), (circle(0.2), 0.008), (circle(0.01), 0.005)]
        cap = loft("cap", rings, [lamp_])
        cap.location = BUTTON
        crease(cap, 40)
        return [pad, cap]

    @staticmethod
    def feet() -> list[bpy.types.Object]:
        rubber = simple("foot", (0.013, 0.014, 0.015), 0.48, 0, 0.002, 100)
        made = []
        for x in (-6.18, 6.18):
            for y in (-3.12, 3.12):
                foot = loft("foot", [(pill(0.59, 0.295), 0.05), (pill(0.59, 0.295), -0.03), (pill(0.40, 0.105), -FEET)], [rubber])
                foot.location = (x, y, -HALF[2])
                crease(foot)
                made.append(foot)
        return made

    @staticmethod
    def receptacle(steel: bpy.types.Material, dark: bpy.types.Material, gold: bpy.types.Material) -> bpy.types.Object:
        """A USB-C socket whose mouth lies in the YZ plane and opens toward -X."""
        wall = [(pill(0.500, 0.205), 0.70), (pill(0.500, 0.205), -0.004), (pill(0.488, 0.193), -0.016), (pill(0.450, 0.165), 0.012), (pill(0.447, 0.163), 0.70)]
        parts = [
            loft("wall", wall, [steel], across, (False, False)),
            loft("floor", [(pill(0.45, 0.165), 0.66), (pill(0.45, 0.165), 0.68)], [dark], across),
            loft("tongue", [(rounded(0.330, 0.034, 0.02, 4), 0.07), (rounded(0.335, 0.036, 0.02, 4), 0.10), (rounded(0.335, 0.036, 0.02, 4), 0.68)],
                 [simple("tongue", (0.018, 0.018, 0.019), 0.35)], across),
        ]
        for i in range(12):
            for side in (-1, 1):
                a = -0.275 + i * 0.05
                pin = [(a + u, side * 0.037 + v) for u, v in ((-0.013, -0.003), (0.013, -0.003), (0.013, 0.003), (-0.013, 0.003))]
                parts.append(loft("contact", [(pin, 0.12), (pin, 0.6)], [gold], across, smooth=False))
        root = empty("receptacle")
        adopt(root, parts)
        return root


def braid() -> bpy.types.Material:
    """Woven nylon. The curve's UVs run along the cable and around it."""
    g = Graph("braid")
    u, v, _ = g.split(g.coords("UV"))
    along = g.math("MULTIPLY", u, 1.0)
    pitch = g.node("ShaderNodeValue", label="length")
    pitch.outputs[0].default_value = 60
    s = g.math("MULTIPLY", along, pitch.outputs[0])
    a = g.math("ADD", g.math("MULTIPLY", s, 8.0), g.math("MULTIPLY", v, 16.0))
    b = g.math("SUBTRACT", g.math("MULTIPLY", s, 8.0), g.math("MULTIPLY", v, 16.0))
    wave_a = g.math("ABSOLUTE", g.math("SINE", g.math("MULTIPLY", a, pi)))
    wave_b = g.math("ABSOLUTE", g.math("SINE", g.math("MULTIPLY", b, pi)))
    over = g.math("GREATER_THAN", g.math("SINE", g.math("MULTIPLY", a, 2 * pi)), g.math("SINE", g.math("MULTIPLY", b, 2 * pi)))
    height = g.math("ADD", g.math("MULTIPLY", wave_a, over), g.math("MULTIPLY", wave_b, g.math("SUBTRACT", 1.0, over)))
    thread = g.noise(g.coords("UV"), 900, 2, 0.6, (60, 1, 1))
    color = g.mix(height, (0.006, 0.007, 0.008), (0.045, 0.048, 0.053))
    height = g.math("ADD", height, g.math("MULTIPLY", thread, 0.25))
    shade = g.principled(Base_Color=color, Roughness=0.55, Sheen_Weight=0.35, Sheen_Roughness=0.4, Normal=g.bump(height, 0.022, 0.9))
    return g.surface(shade)


def plug() -> bpy.types.Object:
    """The plug points along +X with its tip at the origin."""
    steel = simple("plug steel", (0.60, 0.61, 0.62), 0.20, 1, 0.0005, 24)
    rubber = simple("rubber", (0.014, 0.015, 0.017), 0.50, 0, 0.003, 90)
    collar = simple("collar", (0.10, 0.105, 0.112), 0.30, 1, 0.002, 130)
    dark, gold = simple("plug void", (0.004, 0.004, 0.005), 0.6), simple("plug gold", (0.83, 0.58, 0.22), 0.2, 1)
    s, body = -PLUG_SHELL, -PLUG_SHELL - PLUG_BODY
    parts = [
        loft("shell", [(pill(0.413, 0.120), s - 0.05), (pill(0.413, 0.120), -0.03), (pill(0.398, 0.105), 0), (pill(0.383, 0.092), -0.01), (pill(0.383, 0.092), s)],
             [steel], across, (False, False)),
        loft("back", [(pill(0.385, 0.094), s), (pill(0.385, 0.094), s + 0.02)], [dark], across),
        loft("collar", [(pill(0.60, 0.33), s - 0.24), (pill(0.60, 0.33), s - 0.02), (pill(0.575, 0.305), s)], [collar], across),
        loft("grip", [(pill(0.50, 0.26), body - 0.03), (pill(0.585, 0.325), body + 0.06), (pill(0.622, 0.352), body + 0.4), (pill(0.622, 0.352), s - 0.30),
                      (pill(0.605, 0.335), s - 0.24)], [rubber], across),
    ]
    for side in (-1, 1):
        bar = [(u * 0.33, side * 0.068 + v * 0.018) for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        parts.append(loft("lip", [(bar, s), (bar, -0.05)], [dark], across, smooth=False))
        for i in range(12):
            a = -0.275 + i * 0.05
            pin = [(a + u, side * 0.046 + v) for u, v in ((-0.012, -0.004), (0.012, -0.004), (0.012, 0.004), (-0.012, 0.004))]
            parts.append(loft("pin", [(pin, s), (pin, -0.08)], [gold], across, smooth=False))
    rings = []
    ribs = 7
    for i in range(ribs):
        t = i / ribs
        x, pitch = body - PLUG_BOOT * t, PLUG_BOOT / ribs
        w, h = 0.43 + (0.235 - 0.43) * t, 0.27 + (0.235 - 0.27) * t
        for shift, scale in ((0.02, 1), (0.56, 0.98), (0.62, 0.80), (0.96, 0.79)):
            rings.append((pill(w * scale + 0.0011, h * scale), x - pitch * shift))
    parts.append(loft("boot", rings, [rubber], across))
    for part in parts:
        crease(part, 40)
    root = empty("plug")
    adopt(root, parts)
    return root


class Cable:
    """A braided tube that follows a list of points; call shape() per frame."""

    def __init__(self, count: int, length: float, radius: float = CABLE_RADIUS) -> None:
        curve = bpy.data.curves.new("cable", "CURVE")
        curve.dimensions = "3D"
        curve.bevel_depth = radius
        curve.bevel_resolution = 10
        curve.resolution_u = 6
        curve.use_fill_caps = True
        self.spline = curve.splines.new("NURBS")
        self.spline.points.add(count - 1)
        self.spline.order_u = 4
        self.spline.use_endpoint_u = True
        self.object = bpy.data.objects.new("cable", curve)
        bpy.context.scene.collection.objects.link(self.object)
        material = braid()
        next(n for n in material.node_tree.nodes if n.label == "length").outputs[0].default_value = length
        curve.materials.append(material)

    def shape(self, points: Sequence[Vector], frame: int | None = None) -> None:
        for target, point in zip(self.spline.points, points, strict=True):
            target.co = (*point, 1)
            if frame is not None:
                target.keyframe_insert("co", frame=frame)


def flat(name: str, width: float, height: float, material: bpy.types.Material) -> bpy.types.Object:
    x, y = width / 2, height / 2
    made = add_mesh(name, [(-x, -y, 0), (x, -y, 0), (x, y, 0), (-x, y, 0)], [(0, 1, 2, 3)], [material], False)
    layer = made.data.uv_layers.new()
    for loop, uv in zip(layer.data, ((0, 0), (1, 0), (1, 1), (0, 1)), strict=True):
        loop.uv = uv
    return made
