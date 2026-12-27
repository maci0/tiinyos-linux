"""Snow at arm's length, in centimetres: the field around the box, its grains, powder on the lid and falling flakes."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from math import cos, pi, sin

import bpy
import numpy as np
from numpy.typing import NDArray

from kit import ASSETS, Graph, Point, add_mesh, grid, place

Field = NDArray[np.float32]
Surface = Callable[[Field, Field], Field]


TURN = np.arange(65536) * np.float32(2 * pi / 65536)
COS, SIN = np.cos(TURN).astype(np.float32), np.sin(TURN).astype(np.float32)


def lattice(x: Field, y: Field, seed: int) -> Field:
    """Gradient noise, about -0.7 to 0.7."""
    left, front = np.floor(x), np.floor(y)
    fx, fy = (x - left).astype(np.float32), (y - front).astype(np.float32)
    # The hash runs on 32 bits and wraps around.
    ix = left.astype(np.int64).astype(np.uint32) * np.uint32(374761393)
    iy = front.astype(np.int64).astype(np.uint32) * np.uint32(668265263) + np.uint32(seed * 1442695041 & 0xFFFFFFFF)
    ux, uy = fx * fx * fx * (fx * (fx * 6 - 15) + 10), fy * fy * fy * (fy * (fy * 6 - 15) + 10)

    def corner(dx: int, dy: int) -> Field:
        h = ix + iy + np.uint32((dx * 374761393 + dy * 668265263) & 0xFFFFFFFF)
        h = (h ^ (h >> 13)) * np.uint32(1274126177)
        h = (h ^ (h >> 16)) & 0xFFFF
        return COS[h] * (fx - dx) + SIN[h] * (fy - dy)

    low = corner(0, 0) * (1 - ux) + corner(1, 0) * ux
    high = corner(0, 1) * (1 - ux) + corner(1, 1) * ux
    return (low * (1 - uy) + high * uy).astype(np.float32)


def threaded(height: Surface, x: Field, y: Field) -> Field:
    """Evaluate a surface in strips; numpy lets the threads run side by side."""
    strips = np.array_split(np.arange(len(x)), 48)
    with ThreadPoolExecutor(12) as pool:
        return np.concatenate(list(pool.map(lambda rows: height(x[rows], y[rows]), strips)))


def fbm(x: Field, y: Field, seed: int, octaves: int, rough: float = 0.5) -> Field:
    total, gain = np.zeros_like(x), 1.0
    for i in range(octaves):
        total += gain * lattice(x * 2.03**i, y * 2.03**i, seed + i)
        gain *= rough
    return total


def sastrugi(x: Field, y: Field, seed: int = 40) -> Field:
    """Wind-cut ridges running along x, sharp on one side."""
    bend = 0.9 * fbm(x * 0.16, y * 0.16, seed, 3)
    # Slightly round at the crest, which a mesh cannot follow when it is a knife edge.
    ridge = 1 - (np.sqrt(fbm(x * 0.22 + bend, y * 0.85 + bend * 1.6, seed + 7, 3) ** 2 + 0.0012) - 0.0346) * 2.4
    return np.maximum(ridge, 0) ** 2.2


def step(value: Field, low: float, high: float) -> Field:
    t = np.clip((value - low) / (high - low), 0, 1)
    return t * t * (3 - 2 * t)


def ground(half: tuple[float, float] | None = (7.1, 4.0), base: float = -0.80, seed: int = 3, ridges: float = 0.62, planed: float = 0.20) -> Surface:
    """Snow height over the plane, with wind ridges about `ridges` high and `planed` of that where it is smoothest.

    With `half` the wind has piled it against a box of that size.
    """

    def height(x: Field, y: Field) -> Field:
        # Some stretches are planed smooth and others are broken.
        rough = planed + (1 - planed) * step(fbm(x / 21, y / 12, seed + 90, 3), -0.18, 0.22)
        # Farther out they are long and wide, or the ridges would look the same all the way back.
        far = np.hypot(x, y)
        rough *= 1 - 0.80 * step(far, 22, 60) * step(fbm(x / 74, y / 30, seed + 101, 4), -0.06, 0.20)
        # Between them the wind has packed long stretches hard and nearly smooth.
        packed = step(far, 11, 30) * step(fbm(x / 34 + 0.5 * fbm(x / 9, y / 9, seed + 112, 3), y / 12, seed + 110, 4), -0.17, 0.08)
        rough *= 1 - 0.85 * packed
        # The rows bend and crowd together, or they would lie as evenly as shelves.
        bent = 1.9 * step(far, 11, 30) * fbm(x / 31, y / 24, seed + 120, 3)
        z = base + 1.5 * fbm(x / 26, y / 26, seed, 3) + rough * ridges * (sastrugi(x / 7.5 + bent, y / 7.5 + bent) - 0.35)
        z += 0.13 * (1 - 0.6 * packed) * fbm(x / 2.1, y / 2.1, seed + 20, 4) + 0.20 * packed * fbm(x / 13, y / 3.2, seed + 115, 3)
        # Grains packed into lumps, finer where the wind has scoured the crust.
        lumps = np.maximum(fbm(x / 0.62, y / 0.50, seed + 34, 4, 0.62) + 0.06, 0)
        fine = (
            (0.045 + 0.085 * rough) * lumps + 0.040 * fbm(x / 0.30, y / 0.30, seed + 30, 4, 0.74) + 0.014 * np.abs(fbm(x / 0.085, y / 0.085, seed + 37, 2, 0.7))
        )
        fine *= 1 - 0.62 * packed
        z += fine
        # Broken crust: the wind lifts thin layers and leaves their edges.
        bend = 0.7 * fbm(x / 6, y / 6, seed + 80, 3)
        layers = 3.4 * fbm(x / 5.2 + bend, y / 2.4 + bend, seed + 84, 5)
        z += (0.05 + 0.10 * rough) * (1 - 0.55 * packed) * (np.floor(layers) + step(layers - np.floor(layers), 0.80, 0.97))
        # Farther out lie broad drifts, so the snow does not end in a straight line.
        z += (0.6 + 0.017 * np.minimum(far, 300)) * step(far, 35, 120) * (fbm(x / 95, y / 60, seed + 97, 3) + 0.15)
        if half is not None:
            d = np.hypot(np.maximum(np.abs(x) - half[0], 0), np.maximum(np.abs(y) - half[1], 0))
            level = base + 0.55 * fbm(x / 3.1, y / 3.1, seed + 50, 3)
            side = np.clip(0.5 + 0.10 * x + 0.10 * y, 0, 1)
            pile = (
                level + (0.46 * side - 0.20 + 0.20 * fbm(x / 2.6, y / 2.6, seed + 63, 3)) * np.exp(-d / 1.6) + 0.055 * fbm(x / 0.6, y / 0.6, seed + 60, 4, 0.65)
            )
            z = z + (pile + 0.6 * fine - z) * np.exp(-((d / 5.0) ** 2))
            # The mouth of the ports stays clear.
            clear = np.exp(-(((x + 9.4) / 3.6) ** 2) - (((y + 0.9) / 3.4) ** 2))
            z = z + (np.minimum(z, -1.09 + 0.12 * fbm(x / 1.3, y / 1.3, seed + 70, 3) + 0.09 * fbm(x / 0.42, y / 0.42, seed + 71, 5, 0.7)) - z) * clear
        return z

    return height


def snow(
    name: str = "snow",
    sparkle: float = 1.0,
    scale: float = 1.0,
    thin: bool = False,
    depth: float = 0.17,
    glow: Callable[[Graph], dict[str, object]] | None = None,
) -> bpy.types.Material:
    """Packed grains; light goes `depth` cm into them. With `thin` the mesh attribute `depth` says how much lies there, and the edge breaks up into specks.

    `glow` adds the shader inputs for light that comes out of the snow.
    """
    g = Graph(name)
    at = g.coords()
    broad, fine, grain, dust = (g.noise(at, size / scale, detail, 0.7) for size, detail in ((3.0, 5), (16, 4), (52, 3), (150, 2)))
    relief = g.math(
        "ADD", g.math("MULTIPLY", fine, 0.060 * scale), g.math("ADD", g.math("MULTIPLY", grain, 0.034 * scale), g.math("MULTIPLY", dust, 0.012 * scale))
    )
    normal = g.bump(relief, 1.0, 0.9)
    body = g.principled(
        Base_Color=g.mix(broad, (0.82, 0.87, 0.915), (0.93, 0.95, 0.965)),
        Roughness=0.55,
        Normal=normal,
        Specular_IOR_Level=0.35,
        Subsurface_Weight=0.75,
        Subsurface_Radius=(0.66, 0.84, 1.0),
        Subsurface_Scale=depth * scale,
        **(glow(g) if glow else {}),
    )
    # A few crystal faces turned at random catch a light as the camera moves.
    cells = g.node("ShaderNodeTexVoronoi", {"Vector": at, "Scale": 44 / scale})
    turned = g.node("ShaderNodeVectorMath", {0: cells.outputs["Color"], 1: (0.5, 0.5, 0.5)}, operation="SUBTRACT")
    facet = g.node(
        "ShaderNodeVectorMath",
        {0: g.node("ShaderNodeVectorMath", {0: turned, 3: 1.6}, operation="SCALE"), 1: g.node("ShaderNodeNewGeometry").outputs["Normal"]},
        operation="ADD",
    )
    facet = g.node("ShaderNodeVectorMath", {0: facet}, operation="NORMALIZE")
    chosen = g.math("MULTIPLY", g.math("GREATER_THAN", g.split(cells.outputs["Color"])[0], 0.93), 0.30 * sparkle)
    glint = g.node("ShaderNodeBsdfGlossy", {"Color": g.mix(chosen, (0, 0, 0), (0.9, 0.95, 1)), "Roughness": 0.10, "Normal": facet})
    # Added to the snow, not mixed with it: a facet that mirrors the dark sky must not leave a dark dot.
    shade = g.node("ShaderNodeAddShader", {0: body, 1: glint})
    if not thin:
        return g.surface(shade)
    lies = g.math(
        "ADD", g.node("ShaderNodeAttribute", attribute_name="depth").outputs["Fac"], g.math("MULTIPLY", g.math("SUBTRACT", g.noise(at, 38, 4, 0.75), 0.5), 0.95)
    )
    return g.surface(g.node("ShaderNodeMixShader", {0: g.ramp(lies, 0.10, 0.20), 1: g.node("ShaderNodeBsdfTransparent"), 2: shade}))


def powder(name: str = "powder") -> bpy.types.Material:
    """Loose grains: a little see-through ice, mostly bright scatter."""
    g = Graph(name)
    clear = g.principled(Base_Color=(0.95, 0.975, 1), Roughness=0.16, IOR=1.31, Transmission_Weight=0.75)
    lit = g.node("ShaderNodeBsdfTranslucent", {"Color": (0.88, 0.93, 0.97)})
    white = g.node("ShaderNodeBsdfDiffuse", {"Color": (0.90, 0.94, 0.97)})
    scatter = g.node("ShaderNodeMixShader", {0: 0.45, 1: white, 2: lit})
    grain = g.node("ShaderNodeMixShader", {0: 0.80, 1: clear, 2: scatter})
    # Ice this small passes most of the light on. With full shadows the grains are dark dots wherever no lamp reaches.
    passing = g.math("MULTIPLY", g.node("ShaderNodeLightPath").outputs["Is Shadow Ray"], 0.65)
    return g.surface(g.node("ShaderNodeMixShader", {0: passing, 1: grain, 2: g.node("ShaderNodeBsdfTransparent")}))


def field(
    height: Surface, reach: float = 420, count: int = 1700, near: float = 15, center: tuple[float, float] = (-2, 0), material: bpy.types.Material | None = None
) -> bpy.types.Object:
    """One mesh, fine around the centre and coarser outward to `reach`."""
    u = np.linspace(-1, 1, count, dtype=np.float32)
    axis = near * u + (reach - near) * np.sign(u) * np.abs(u) ** 6
    x, y = np.meshgrid(axis + center[0], axis + center[1])
    return grid("field", np.stack([x, y, threaded(height, x, y)], -1), [material or snow()])


def fan(
    height: Surface, eye: tuple[float, float], heading: float, spread: float, near: float, reach: float, size: tuple[int, int], material: bpy.types.Material
) -> bpy.types.Object:
    """Fine ground fanned out from under the camera; `heading` in degrees, 0 along +X."""
    r = near * (reach / near) ** np.linspace(0, 1, size[0], dtype=np.float32)
    a = np.radians(heading + np.linspace(spread / 2, -spread / 2, size[1], dtype=np.float32))
    r, a = np.meshgrid(r, a, indexing="ij")
    x, y = eye[0] + r * np.cos(a), eye[1] + r * np.sin(a)
    return grid("fan", np.stack([x, y, threaded(height, x, y)], -1), [material])


def strip(
    height: Surface, x: tuple[float, float], y: float, near: float, reach: float, size: tuple[int, int], material: bpy.types.Material
) -> bpy.types.Object:
    """Fine ground beside a camera that travels along X from `x[0]` to `x[1]` at `y` and looks along +Y, from `near` to `reach` away."""
    away = near * (reach / near) ** np.linspace(0, 1, size[0], dtype=np.float32)
    # Far rows are wider, because the view opens.
    middle, half = (x[0] + x[1]) / 2, (x[1] - x[0]) / 2
    across = np.linspace(-1, 1, size[1], dtype=np.float32)
    px, py = middle + across[None] * (half + 0.75 * away[:, None]), np.broadcast_to(y + away[:, None], (size[0], size[1]))
    px, py = px.astype(np.float32), py.astype(np.float32)
    return grid("strip", np.stack([px, py, threaded(height, px, py)], -1), [material])


def grain_shapes(material: bpy.types.Material, seed: int = 5) -> bpy.types.Collection:
    """Broken crystals: clumped lumps, plates and needles, about one unit across."""
    rng = np.random.default_rng(seed)
    shapes = bpy.data.collections.new("grains")
    for i in range(10):
        vertices: list[Point] = []
        faces: list[tuple[int, ...]] = []
        for _ in range(1 if i > 5 else rng.integers(3, 6)):
            sides = 6
            wide, tall = (0.5, 0.05) if i in (6, 7) else (0.09, 0.55) if i == 8 else (rng.uniform(0.16, 0.28), rng.uniform(0.10, 0.26))
            turn = np.linalg.qr(rng.normal(size=(3, 3)))[0]
            shift = rng.normal(size=3) * (0.22 if i <= 5 else 0)
            first = len(vertices)
            for z, r in ((-tall, wide * 0.7), (-tall * 0.6, wide), (tall * 0.6, wide), (tall, wide * 0.7)):
                for k in range(sides):
                    a = 2 * pi * k / sides
                    vertices.append(tuple(turn @ np.array([r * cos(a), r * sin(a), z]) + shift))
            for ring in range(3):
                for k in range(sides):
                    a, b = first + ring * sides + k, first + ring * sides + (k + 1) % sides
                    faces.append((a, b, b + sides, a + sides))
            faces += [tuple(reversed(range(first, first + sides))), tuple(range(first + 3 * sides, first + 4 * sides))]
        shape = add_mesh(f"grain{i}", vertices, faces, [material], smooth=False)
        bpy.context.scene.collection.objects.unlink(shape)
        shapes.objects.link(shape)
    return shapes


class Nodes:
    """A geometry node group on its own object."""

    def __init__(self, name: str, points: NDArray[np.float32], attributes: dict[str, NDArray]) -> None:
        mesh = bpy.data.meshes.new(name)
        mesh.vertices.add(len(points))
        mesh.vertices.foreach_set("co", points.astype(np.float32).reshape(-1))
        for key, value in attributes.items():
            vector = value.ndim == 2
            layer = mesh.attributes.new(key, "FLOAT_VECTOR" if vector else "FLOAT", "POINT")
            layer.data.foreach_set("vector" if vector else "value", value.astype(np.float32).reshape(-1))
        self.object = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(self.object)
        self.tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
        self.tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        self.tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        self.graph = Graph(name, self.tree)
        self.input = self.graph.node("NodeGroupInput").outputs[0]
        self.output = self.graph.node("NodeGroupOutput").inputs[0]
        self.object.modifiers.new(name, "NODES").node_group = self.tree

    def named(self, name: str, kind: str = "FLOAT") -> bpy.types.NodeSocket:
        made = self.graph.node("GeometryNodeInputNamedAttribute", data_type=kind)
        made.inputs[0].default_value = name
        return next(o for o in made.outputs if o.enabled)

    def scatter(self, shapes: bpy.types.Collection, points: object, size: object, turn: object) -> None:
        g = self.graph
        source = g.node("GeometryNodeCollectionInfo")
        source.inputs[0].default_value = shapes
        source.inputs["Separate Children"].default_value = True
        source.inputs["Reset Children"].default_value = True
        made = g.node("GeometryNodeInstanceOnPoints", {"Points": points, "Instance": source.outputs[0], "Rotation": turn, "Scale": size})
        made.inputs["Pick Instance"].default_value = True
        g.feed(self.output, made.outputs[0])


def grains(
    height: Surface,
    material: bpy.types.Material,
    center: tuple[float, float],
    spread: float,
    count: int,
    size: tuple[float, float] = (0.03, 0.10),
    seed: int = 9,
    keep: Callable[[Field, Field], NDArray[np.bool_]] | None = None,
) -> bpy.types.Object:
    """Loose grains lying on the snow, densest at the centre: `count` clumps of two hexagonal stubs, plates or needles.

    One static mesh, because Cycles exports geometry-node instances again on every frame.
    """
    rng = np.random.default_rng(seed)
    r, a = spread * rng.random(count) ** 0.75, rng.random(count) * 2 * pi
    x, y = (center[0] + r * np.cos(a)).astype(np.float32), (center[1] + r * np.sin(a)).astype(np.float32)
    if keep is not None:
        chosen = keep(x, y)
        x, y = x[chosen], y[chosen]
    scale = size[0] + (size[1] - size[0]) * rng.random(len(x)) ** 3
    middle = np.repeat(np.stack([x, y, threaded(height, x, y) + scale * 0.12], -1), 2, 0)
    scale = np.repeat(scale, 2)
    total = len(scale)
    kind = rng.random(total)
    wide = np.where(kind < 0.72, rng.uniform(0.17, 0.32, total), np.where(kind < 0.90, 0.48, 0.09))
    tall = np.where(kind < 0.72, rng.uniform(0.12, 0.28, total), np.where(kind < 0.90, 0.05, 0.55))
    w, i, j, k = np.moveaxis(rng.normal(size=(total, 4)), 1, 0)
    n = 2 / (w * w + i * i + j * j + k * k)
    turn = np.stack(
        [
            1 - n * (j * j + k * k),
            n * (i * j - k * w),
            n * (i * k + j * w),
            n * (i * j + k * w),
            1 - n * (i * i + k * k),
            n * (j * k - i * w),
            n * (i * k - j * w),
            n * (j * k + i * w),
            1 - n * (i * i + j * j),
        ],
        -1,
    ).reshape(-1, 3, 3)
    around = np.arange(6) * pi / 3
    prism = np.stack([np.tile(np.cos(around), 2), np.tile(np.sin(around), 2), np.repeat([-1.0, 1.0], 6)], -1)
    local = prism[None] * np.stack([wide, wide, tall], -1)[:, None]
    points = np.einsum("nij,nkj->nki", turn, local) + rng.normal(size=(total, 1, 3)) * 0.24
    points = points * scale[:, None, None] + middle[:, None]
    sides = [(s, (s + 1) % 6, (s + 1) % 6 + 6, s + 6) for s in range(6)]
    corners = np.array([c for side in sides for c in side] + [5, 4, 3, 2, 1, 0, 6, 7, 8, 9, 10, 11])
    starts = np.array([0, 4, 8, 12, 16, 20, 24, 30])
    mesh = bpy.data.meshes.new("grains")
    mesh.vertices.add(total * 12)
    mesh.vertices.foreach_set("co", points.astype(np.float32).reshape(-1))
    mesh.loops.add(total * 36)
    mesh.loops.foreach_set("vertex_index", (corners[None] + np.arange(total)[:, None] * 12).astype(np.int32).reshape(-1))
    mesh.polygons.add(total * 8)
    mesh.polygons.foreach_set("loop_start", (starts[None] + np.arange(total)[:, None] * 36).astype(np.int32).reshape(-1))
    mesh.update(calc_edges=True)
    return place(mesh, [material], smooth=False)


def falling(
    shapes: bpy.types.Collection,
    low: Point,
    high: Point,
    count: int,
    wind: Point,
    size: tuple[float, float],
    swirl: float = 0.6,
    seed: int = 21,
    start: float = 0,
) -> bpy.types.Object:
    """Flakes that drift through a volume and wrap around, shrinking to nothing at its faces. `wind` is per second."""
    rng = np.random.default_rng(seed)
    low_, span = np.array(low), np.array(high) - np.array(low)
    made = Nodes(
        "falling",
        rng.random((count, 3)),
        {
            "size": size[0] + (size[1] - size[0]) * rng.random(count) ** 2.5,
            "turn": rng.random((count, 3)) * 2 * pi,
            "spin": rng.normal(size=(count, 3)) * 1.6,
            "speed": 0.7 + 0.6 * rng.random(count),
        },
    )
    g = made.graph
    seconds = g.math("ADD", g.node("GeometryNodeInputSceneTime").outputs["Seconds"], start)

    def vector(op: str, a: object, b: object, scale: object = None) -> bpy.types.NodeSocket:
        node = g.node("ShaderNodeVectorMath", {0: a}, operation=op)
        if op == "SCALE":
            g.feed(node.inputs["Scale"], scale)
        else:
            g.feed(node.inputs[1], b)
        return node.outputs[0]

    travel = vector("SCALE", vector("DIVIDE", wind, tuple(span)), None, g.math("MULTIPLY", seconds, made.named("speed")))
    here = g.node("GeometryNodeInputPosition").outputs[0]
    unit = vector("FRACTION", vector("ADD", here, travel), (0, 0, 0))
    placed = vector("ADD", vector("MULTIPLY", unit, tuple(span)), tuple(low_))
    phase = vector("ADD", made.named("turn", "FLOAT_VECTOR"), vector("SCALE", made.named("spin", "FLOAT_VECTOR"), None, seconds))
    wobble = vector("SCALE", vector("SINE", phase, (0, 0, 0)), None, swirl)
    edge = g.split(vector("SUBTRACT", (0.5, 0.5, 0.5), vector("ABSOLUTE", vector("SUBTRACT", unit, (0.5, 0.5, 0.5)), (0, 0, 0))))
    room = g.math("MINIMUM", edge[0], g.math("MINIMUM", edge[1], edge[2]))
    points = g.node("GeometryNodeSetPosition", {"Geometry": made.input, "Position": vector("ADD", placed, wobble)})
    turn = g.node("FunctionNodeEulerToRotation", {0: phase})
    made.scatter(shapes, points, g.math("MULTIPLY", made.named("size"), g.math("MULTIPLY", room, 14.0, clamp=True)), turn)
    return made.object


def dusting(
    half: tuple[float, float],
    top: float,
    amount: float,
    material: bpy.types.Material,
    loose: int = 60_000,
    seed: int = 8,
    clear: tuple[float, float, float] | None = None,
) -> None:
    """Powder that settled on the lid, thickest at the far corner: a bed that thins out, and single grains on and around it."""

    def depth(x: Field, y: Field) -> Field:
        # The wind has drawn it out along x.
        value = 0.085 * x + 0.13 * y - 0.62 + amount
        value = value + 0.50 * fbm(x / 3.4, y / 1.5, seed, 4, 0.55) + 0.16 * fbm(x / 0.7, y / 0.30, seed + 9, 4, 0.6)
        # Its edge breaks up into clumps before single grains.
        value = value + 0.30 * np.maximum(fbm(x / 0.24, y / 0.17, seed + 21, 3, 0.65), -0.1)
        rim = np.minimum(half[0] - np.abs(x), half[1] - np.abs(y))
        bend = 1.05 - np.hypot(np.maximum(np.abs(x) - half[0] + 1.05, 0), np.maximum(np.abs(y) - half[1] + 1.05, 0))
        value = np.minimum(value, np.minimum(rim, np.where(bend < 1.05, bend, rim)) * 2.5)
        if clear is not None:
            value = value - 1.6 * np.exp(-((np.hypot(x - clear[0], y - clear[1]) / clear[2]) ** 4))
        return value

    def height(x: Field, y: Field) -> Field:
        d = np.maximum(depth(x, y) + 0.12, 0)
        return top + 0.30 * (1 - np.exp(-(d**1.5) * 1.3)) + np.minimum(d, 0.3) * (0.05 * fbm(x / 0.16, y / 0.16, seed + 14, 3, 0.6) + 0.02)

    x, y = np.meshgrid(np.arange(-half[0], half[0], 0.012, dtype=np.float32), np.arange(-half[1], half[1], 0.012, dtype=np.float32))
    level = threaded(depth, x, y)
    made = grid("dusting", np.stack([x, y, np.where(level > -0.5, threaded(height, x, y), top - 0.03)], -1), [snow("dusting", 0.7, 0.8, True)])
    made.data.attributes.new("depth", "FLOAT", "POINT").data.foreach_set("value", level.astype(np.float32).reshape(-1))
    rng = np.random.default_rng(seed)

    def settled(x: Field, y: Field) -> NDArray[np.bool_]:
        inside = (np.abs(x) < half[0]) & (np.abs(y) < half[1])
        return inside & (rng.random(len(x)) < np.clip(depth(x, y) * 1.6 + 0.42, 0.004, 1) ** 2)

    grains(height, material, (0, 0), 9, loose * 3, (0.010, 0.040), seed + 1, settled)


def crystal(radius: float, material: bpy.types.Material) -> bpy.types.Object:
    """The snow crystal from flake.py, lying in the XY plane."""
    data = np.load(ASSETS / "flake.npz")
    points, faces = data["vertices"] * radius, data["faces"]
    mesh = bpy.data.meshes.new("crystal")
    mesh.vertices.add(len(points))
    mesh.vertices.foreach_set("co", points.reshape(-1))
    mesh.loops.add(faces.size)
    mesh.loops.foreach_set("vertex_index", faces.reshape(-1))
    mesh.polygons.add(len(faces))
    mesh.polygons.foreach_set("loop_start", np.arange(0, faces.size, 4, dtype=np.int32))
    mesh.update(calc_edges=True)
    return place(mesh, [material], True)
