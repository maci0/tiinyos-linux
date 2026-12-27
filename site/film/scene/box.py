"""The Tiiny Pocket, a USB-C plug and its cable, in centimetres.

The box is 142 x 80 x 22 mm on 2.4 mm feet with 10 mm corners, measured off the manufacturer's product
pictures. -X is the end with two ports, +Y the side with the third port, the vents and the button.
"""

from collections.abc import Sequence
from math import cos, pi, sin

import bpy
from mathutils import Vector

from kit import (
    AMBER,
    ASSETS,
    CORE,
    Axes,
    Color,
    Graph,
    add_mesh,
    adopt,
    crease,
    cut,
    empty,
    loft,
    pill,
    rounded,
)

HALF = (7.1, 4.0, 1.085)
CORNER = 1.0
FEET = 0.24
GLASS = 0.09
"""Thickness of the glass over the lid's lines."""
PAD = (-4.79, 2.53)
BUTTON = (-5.427, 2.53, HALF[2])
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
        Base_Color=g.mix(patina, (0.052, 0.054, 0.058), (0.078, 0.081, 0.087)),
        Metallic=1.0,
        Roughness=g.math("ADD", 0.30, g.math("MULTIPLY", smear, 0.14)),
        Normal=normal,
    )
    plastic = g.principled(Base_Color=(0.012, 0.013, 0.014), Roughness=0.42, Normal=g.bump(blast, 0.0018, 0.6, edge))
    shade = g.node("ShaderNodeMixShader", {0: g.ramp(band, 0.004, -0.004), 1: metal, 2: plastic})
    groove = g.ramp(g.math("ABSOLUTE", band), 0.016, 0.009)
    return g.surface(g.node("ShaderNodeMixShader", {0: groove, 1: shade, 2: g.principled(Base_Color=(0.002, 0.002, 0.002), Roughness=0.9)}))


def glass() -> tuple[bpy.types.Material, bpy.types.NodeSocket, bpy.types.NodeSocket]:
    """Clear glass over a black relief. Returns how far the light has spread from the button, and where a brighter crest runs, in centimetres."""
    g = Graph("panel")
    at = g.coords()
    x, y, _ = g.split(at)
    uv = g.node(
        "ShaderNodeCombineXYZ",
        {
            0: g.math("MULTIPLY_ADD", x, 1 / (2 * HALF[0]), 0.5),
            1: g.math("MULTIPLY_ADD", y, 1 / (2 * HALF[1]), 0.5),
        },
    )
    printed = g.image(PANEL / "panel_print.png", uv).outputs[0]
    # The lines lie under the glass, so they are looked up where the bent ray meets them.
    toward = g.node("ShaderNodeNewGeometry").outputs["Incoming"]
    ix, iy, _ = g.split(toward)
    under = g.node("ShaderNodeCombineXYZ", {0: g.math("MULTIPLY", ix, -GLASS / 1.5 / (2 * HALF[0])), 1: g.math("MULTIPLY", iy, -GLASS / 1.5 / (2 * HALF[1]))})
    sunk = g.node("ShaderNodeVectorMath", {0: uv, 1: under}, operation="ADD").outputs[0]
    line = g.image(PANEL / "panel_line.png", sunk).outputs[0]
    deep = g.image(PANEL / "panel_deep.png", sunk).outputs[0]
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
    away = g.math("MULTIPLY", g.image(PANEL / "panel_path.png", sunk).outputs[0], 40.0)
    behind = g.math("SUBTRACT", lit.outputs[0], away)
    # A bright front runs ahead and the line settles behind it.
    wave = g.math("MULTIPLY", g.ramp(behind, 0, 2.2, (2.6, 0.55)), g.ramp(behind, -0.25, 0.30))
    crest = g.node("ShaderNodeValue")
    crest.outputs[0].default_value = -100
    past = g.math("DIVIDE", g.math("SUBTRACT", crest.outputs[0], away), 1.6)
    wave = g.math("MULTIPLY_ADD", g.math("EXPONENT", g.math("MULTIPLY", g.math("MULTIPLY", past, past), -1.0)), 3.2, wave)
    # A thin bright strand runs in the middle and the walls of the channel catch the rest.
    # They end in a sharp edge with a dark rim of glass around it.
    core = g.math(
        "ADD",
        g.math("MULTIPLY", g.ramp(deep, 0.09, 0.19), 0.34),
        g.math("ADD", g.math("MULTIPLY", g.ramp(deep, 0.20, 0.75), 0.26), g.math("MULTIPLY", g.ramp(deep, 0.60, 0.97), 0.95)),
    )
    # A little of the light spreads in the glass beside the channels.
    beside = g.math("MULTIPLY", g.image(PANEL / "panel_halo.png", sunk).outputs[0], 0.075)
    glow = g.math("MULTIPLY", g.math("MULTIPLY", g.math("ADD", core, beside), wave), g.ramp(lit.outputs[0], 0, 0.05))
    flow = g.ramp(g.noise(at, 1.3, 4, 0.6), 0.28, 0.72, (0.45, 1.5))
    shade = g.principled(
        Base_Color=color,
        Roughness=0.36,
        IOR=1.5,
        Normal=g.bump(height, 0.075, 1.0),
        Specular_IOR_Level=0.35,
        Coat_Weight=1.0,
        Coat_IOR=1.52,
        Coat_Roughness=g.math("ADD", 0.012, g.math("MULTIPLY", haze, 0.085)),
        Emission_Color=g.mix(g.ramp(glow, 0.45, 2.4), AMBER, CORE),
        Emission_Strength=g.cast(g.math("MULTIPLY", g.math("MULTIPLY", glow, flow), 2.6), 7),
    )
    return g.surface(shade), lit.outputs[0], crest.outputs[0]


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
    return g.surface(
        g.principled(Base_Color=g.mix(hole, (0.028, 0.029, 0.031), (0.001, 0.001, 0.001)), Metallic=0.6, Roughness=0.4, Normal=g.bump(hole, -0.03, 0.8))
    )


def lamp() -> tuple[bpy.types.Material, bpy.types.NodeSocket]:
    """The power button: dark satin plastic that turns into a lamp."""
    g = Graph("lamp")
    x, y, _ = g.split(g.coords())
    r = g.math("SQRT", g.math("ADD", g.math("POWER", x, 2.0), g.math("POWER", y, 2.0)))
    core = g.ramp(r, 0.60, 0.0)
    power = g.node("ShaderNodeValue")
    power.outputs[0].default_value = 0
    grain = g.noise(g.coords(), 160, 3, 0.7)
    # The diffuser under the cap is slightly uneven. The side of the cap stays dark.
    clouded = g.ramp(g.noise(g.coords(), 7, 5, 0.65), 0.25, 0.75, (0.80, 1.12))
    shade = g.principled(
        Base_Color=(0.009, 0.010, 0.0115),
        Roughness=0.42,
        Normal=g.bump(grain, 0.002, 0.5),
        Coat_Weight=0.35,
        Coat_Roughness=0.12,
        Emission_Color=g.mix(g.math("MULTIPLY", core, 0.55), AMBER, CORE),
        Emission_Strength=g.cast(
            g.math("MULTIPLY", g.math("MULTIPLY", power.outputs[0], g.ramp(r, 0.60, 0.0, (0.70, 1.15))), g.math("MULTIPLY", clouded, g.ramp(r, 0.5965, 0.589))),
            8,
        ),
    )
    return g.surface(shade), power.outputs[0]


def circle(radius: float, x: float = 0, y: float = 0, count: int = 192) -> list[tuple[float, float]]:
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
            aluminium(),
            simple("void", (0.004, 0.004, 0.005), 0.7),
            simple("steel", (0.36, 0.37, 0.38), 0.27, 1, 0.0006, 30),
            simple("gold", (0.83, 0.58, 0.22), 0.2, 1),
        )
        floor = simple("recess", (0.020, 0.021, 0.023), 0.40, 0.3, 0.0022, 130)
        hx, hy, hz = HALF
        outline = lambda inset: rounded(hx - inset, hy - inset, CORNER - inset)
        shell = loft("body", [(outline(0.035), -hz), (outline(0), -hz + 0.035), (outline(0), hz - 0.03), (outline(0.03), hz)], [body])
        cut(shell, loft("well", [(outline(0.075), hz - 0.06), (outline(0.075), hz + 1)], [dark]))

        # The recesses slope inward to a flat floor.
        cut(shell, loft("recess", [(rounded(2.03, 0.77, 0.65), -hx - 0.05), (rounded(1.87, 0.61, 0.50), -hx + RECESS)], [floor], across))
        side = [[(a + SIDE_PORT[0], b + SIDE_PORT[1]) for a, b in ring] for ring in (rounded(1.005, 0.795, 0.43), rounded(0.87, 0.66, 0.31))]
        along: Axes = lambda a, b, c: (a, c, b)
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

        glass_, self.lines, self.crest = glass()
        lid = loft("lid", [(outline(0.085), hz - 0.06), (outline(0.085), hz - 0.012), (outline(0.097), hz + 0.002)], [glass_])
        cut(
            lid,
            loft(
                "seat",
                [
                    ([(a + PAD[0], b + PAD[1]) for a, b in pill(1.42, 0.783, 60)], hz - 1),
                    ([(a + PAD[0], b + PAD[1]) for a, b in pill(1.42, 0.783, 60)], hz + 1),
                ],
                [dark],
            ),
        )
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
        slant = lambda ring, x, z, lean: [(x + lean * (a - b) * 0.7071, z + (a + b) * 0.7071) for a, b in ring]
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
        shift = lambda ring: [(a + PAD[0], b + PAD[1]) for a, b in ring]
        pad = loft("pad", [(shift(pill(1.39 - i, 0.753 - i, 60)), z + rise) for i, rise in ((0, -0.08), (0, 0.010), (0.006, 0.019), (0.020, 0.026))], [satin])
        cut(pad, loft("socket", [(circle(0.622, BUTTON[0], BUTTON[1]), z - 0.03), (circle(0.622, BUTTON[0], BUTTON[1]), z + 1)], [dark]))
        for x, ring in ((-4.59, pill(0.18, 0.060, 10)), (-4.22, pill(0.20, 0.016, 6)), (-3.995, circle(0.05, count=24))):
            slit = [(x + a, PAD[1] + b) for a, b in ring]
            cut(pad, loft("mic", [(slit, z - 0.01), (slit, z + 1)], [dark]))
        crease(pad)
        lamp_, self.power = lamp()
        # The whole rim stands above the pad, so the pad never cuts into its outline.
        rings = [(0.598, -0.07), (0.598, 0.032), (0.592, 0.042), (0.578, 0.047), (0.46, 0.040), (0.2, 0.029), (0.01, 0.026)]
        cap = loft("cap", [(circle(r), rise) for r, rise in rings], [lamp_])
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
            loft(
                "tongue",
                [(rounded(0.330, 0.034, 0.02, 4), 0.07), (rounded(0.335, 0.036, 0.02, 4), 0.10), (rounded(0.335, 0.036, 0.02, 4), 0.68)],
                [simple("tongue", (0.018, 0.018, 0.019), 0.35)],
                across,
            ),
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


def moulded(name: str = "rubber", color: Color = (0.026, 0.028, 0.031), rough: float = 0.50, grit: float = 0.006) -> bpy.types.Material:
    """Moulded plastic or rubber: a fine grain, worn a little smoother in places, and the line where the two halves of the mould met."""
    g = Graph(name)
    at = g.coords()
    _, _, z = g.split(at)
    parting = g.ramp(g.math("ABSOLUTE", z), 0.009, 0.004)
    grain, worn = g.noise(at, 170, 4, 0.7), g.noise(at, 2.2, 5, 0.6)
    lint = g.ramp(g.noise(at, 30, 2, 0.5), 0.70, 0.76)
    return g.surface(
        g.principled(
            Base_Color=g.mix(g.math("MULTIPLY", lint, 0.22), color, (0.25, 0.27, 0.30)),
            Roughness=g.math("ADD", rough - 0.12, g.math("MULTIPLY", worn, 0.24)),
            Specular_IOR_Level=0.40,
            Normal=g.bump(
                g.math("ADD", g.math("MULTIPLY", grain, grit * 0.45), g.math("MULTIPLY", parting, 0.007)),
                1.0,
                0.9,
                g.node("ShaderNodeBevel", {"Radius": 0.015}, samples=4),
            ),
        )
    )


def drawn() -> bpy.types.Material:
    """Steel drawn through a die: fine lines along the plug and a few scratches from use."""
    g = Graph("plug steel")
    at = g.coords()
    lines, marks = g.noise(at, 55, 4, 0.7, (0.03, 1, 1)), g.ramp(g.noise(at, 26, 3, 0.6, (1.0, 0.12, 0.12)), 0.64, 0.70)
    rough = g.math("ADD", 0.15, g.math("ADD", g.math("MULTIPLY", lines, 0.16), g.math("MULTIPLY", marks, 0.16)))
    return g.surface(g.principled(Base_Color=(0.58, 0.59, 0.60), Metallic=1.0, Roughness=rough, Normal=g.bump(lines, 0.0009, 0.8)))


def plug() -> bpy.types.Object:
    """The plug points along +X with its tip at the origin."""
    steel = drawn()
    rubber, housing = moulded(rough=0.66, grit=0.010), moulded("housing", (0.040, 0.042, 0.046), 0.42, 0.0075)
    collar = simple("collar", (0.10, 0.105, 0.112), 0.30, 1, 0.002, 130)
    dark, gold = simple("plug void", (0.004, 0.004, 0.005), 0.6), simple("plug gold", (0.83, 0.58, 0.22), 0.2, 1)
    s, body = -PLUG_SHELL, -PLUG_SHELL - PLUG_BODY
    parts = [
        loft(
            "shell",
            [
                (pill(0.413, 0.120), s - 0.05),
                (pill(0.413, 0.120), -0.045),
                (pill(0.4115, 0.1185), -0.026),
                (pill(0.407, 0.114), -0.011),
                (pill(0.400, 0.107), -0.002),
                (pill(0.392, 0.100), 0),
                (pill(0.385, 0.094), -0.004),
                (pill(0.383, 0.092), -0.014),
                (pill(0.383, 0.092), s),
            ],
            [steel],
            across,
            (False, False),
        ),
        loft("back", [(pill(0.385, 0.094), s), (pill(0.385, 0.094), s + 0.02)], [dark], across),
        loft("collar", [(pill(0.60, 0.33), s - 0.24), (pill(0.60, 0.33), s - 0.02), (pill(0.575, 0.305), s)], [collar], across),
        loft(
            "grip",
            [
                (pill(0.50, 0.26), body - 0.03),
                (pill(0.585, 0.325), body + 0.06),
                (pill(0.622, 0.352), body + 0.4),
                (pill(0.622, 0.352), s - 0.30),
                (pill(0.605, 0.335), s - 0.24),
            ],
            [housing],
            across,
        ),
    ]
    for side in (-1, 1):
        bar = [(u * 0.33, side * 0.068 + v * 0.018) for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        parts.append(loft("lip", [(bar, s), (bar, -0.05)], [dark], across, smooth=False))
        for i in range(12):
            a = -0.275 + i * 0.05
            pin = [(a + u, side * 0.046 + v) for u, v in ((-0.012, -0.004), (0.012, -0.004), (0.012, 0.004), (-0.012, 0.004))]
            parts.append(loft("pin", [(pin, s), (pin, -0.08)], [gold], across, smooth=False))
    rings = []
    ribs, steps = 7, 12
    for i in range(ribs * steps + 1):
        t = i / (ribs * steps)
        # Raised three fifths of the way, with round shoulders.
        rib = min(max((abs((i / steps) % 1 - 0.5) - 0.24) / 0.12, 0), 1)
        scale = 1 - 0.19 * rib * rib * (3 - 2 * rib)
        w, h = 0.43 + (0.235 - 0.43) * t, 0.27 + (0.235 - 0.27) * t
        rings.append((pill(w * scale + 0.0011, h * scale), body - PLUG_BOOT * t))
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
