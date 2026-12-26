"""Snow at arm's length, in centimetres: the field around the box, its grains, powder on the lid and falling flakes."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from math import cos, pi, sin

import bpy
import numpy as np
from kit import AMBER, Graph, Point, add_mesh, grid, place
from numpy.typing import NDArray

Field = NDArray[np.float32]
Surface = Callable[[Field, Field], Field]


def lattice(x: Field, y: Field, seed: int) -> Field:
    """Gradient noise, about -0.7 to 0.7."""
    ix, iy = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    fx, fy = (x - ix).astype(np.float32), (y - iy).astype(np.float32)
    ux, uy = fx * fx * fx * (fx * (fx * 6 - 15) + 10), fy * fy * fy * (fy * (fy * 6 - 15) + 10)

    def corner(dx: int, dy: int) -> Field:
        h = ((ix + dx) * 374761393 + (iy + dy) * 668265263 + seed * 1442695041) & 0xFFFFFFFF
        h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
        angle = ((h ^ (h >> 16)) & 0xFFFF) * np.float32(2 * pi / 65536)
        return np.cos(angle) * (fx - dx) + np.sin(angle) * (fy - dy)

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
    ridge = 1 - np.abs(fbm(x * 0.22 + bend, y * 0.85 + bend * 1.6, seed + 7, 3)) * 2.4
    return np.maximum(ridge, 0) ** 2.2


def step(value: Field, low: float, high: float) -> Field:
    t = np.clip((value - low) / (high - low), 0, 1)
    return t * t * (3 - 2 * t)


def ground(half: tuple[float, float] | None = (7.1, 4.0), base: float = -0.80, seed: int = 3) -> Surface:
    """Snow height over the plane. With `half` the wind has piled it against a box of that size."""

    def height(x: Field, y: Field) -> Field:
        z = base + 1.5 * fbm(x / 26, y / 26, seed, 3) + 0.62 * (sastrugi(x / 7.5, y / 7.5) - 0.35)
        z += 0.16 * fbm(x / 2.1, y / 2.1, seed + 20, 4) + 0.035 * fbm(x / 0.32, y / 0.32, seed + 30, 3, 0.6)
        if half is not None:
            d = np.hypot(np.maximum(np.abs(x) - half[0], 0), np.maximum(np.abs(y) - half[1], 0))
            level = base + 0.55 * fbm(x / 3.1, y / 3.1, seed + 50, 3)
            side = np.clip(0.5 + 0.10 * x + 0.10 * y, 0, 1)
            pile = level + (0.75 * side - 0.15) * np.exp(-d / 1.3) + 0.10 * fbm(x / 0.7, y / 0.7, seed + 60, 3)
            z = z + (pile - z) * np.exp(-((d / 5.0) ** 2))
            # The mouth of the ports stays clear.
            clear = np.exp(-(((x + 9.4) / 3.6) ** 2) - (((y + 0.9) / 3.4) ** 2))
            z = z + (np.minimum(z, -1.20 + 0.12 * fbm(x / 1.3, y / 1.3, seed + 70, 3)) - z) * clear
        return z

    return height


def snow(name: str = "snow", sparkle: float = 1.0, scale: float = 1.0) -> bpy.types.Material:
    g = Graph(name)
    at = g.coords()
    fine = g.noise(at, 9 / scale, 5, 0.75)
    grain = g.noise(at, 34 / scale, 3, 0.7)
    cells = g.node("ShaderNodeTexVoronoi", {"Vector": at, "Scale": 26 / scale})
    normal = g.bump(g.math("ADD", fine, g.math("MULTIPLY", grain, 0.6)), 0.05 * scale, 0.75)
    # A few crystal faces turned at random catch a light as the camera moves.
    turned = g.node("ShaderNodeVectorMath", {0: cells.outputs["Color"], 1: (0.5, 0.5, 0.5)}, operation="SUBTRACT")
    facet = g.node("ShaderNodeVectorMath", {0: g.node("ShaderNodeVectorMath", {0: turned, 3: 1.6}, operation="SCALE"),
                                            1: g.node("ShaderNodeNewGeometry").outputs["Normal"]}, operation="ADD")
    facet = g.node("ShaderNodeVectorMath", {0: facet}, operation="NORMALIZE")
    body = g.principled(
        Base_Color=g.mix(fine, (0.80, 0.86, 0.91), (0.93, 0.955, 0.97)), Roughness=0.62, Normal=normal,
        Subsurface_Weight=1.0, Subsurface_Radius=(0.35, 0.75, 1.0), Subsurface_Scale=0.42 * scale, Specular_IOR_Level=0.3,
    )
    glint = g.node("ShaderNodeBsdfGlossy", {"Color": (0.9, 0.95, 1), "Roughness": 0.12, "Normal": facet})
    chosen = g.math("MULTIPLY", g.math("GREATER_THAN", g.split(cells.outputs["Color"])[0], 0.86), 0.34 * sparkle)
    return g.surface(g.node("ShaderNodeMixShader", {0: chosen, 1: body, 2: glint}))


def ice(name: str = "ice", rough: float = 0.06, tint: Point = (0.93, 0.97, 1.0)) -> bpy.types.Material:
    g = Graph(name)
    return g.surface(g.principled(Base_Color=tint, Roughness=rough, IOR=1.31, Transmission_Weight=1.0))


def powder(name: str = "powder") -> bpy.types.Material:
    """Loose grains: half see-through ice, half bright scatter."""
    g = Graph(name)
    clear = g.principled(Base_Color=(0.95, 0.975, 1), Roughness=0.16, IOR=1.31, Transmission_Weight=0.75)
    lit = g.node("ShaderNodeBsdfTranslucent", {"Color": (0.88, 0.93, 0.97)})
    white = g.node("ShaderNodeBsdfDiffuse", {"Color": (0.90, 0.94, 0.97)})
    scatter = g.node("ShaderNodeMixShader", {0: 0.45, 1: white, 2: lit})
    return g.surface(g.node("ShaderNodeMixShader", {0: 0.55, 1: clear, 2: scatter}))


def field(height: Surface, reach: float = 420, count: int = 1700, near: float = 15, center: tuple[float, float] = (-2, 0), material: bpy.types.Material | None = None) -> bpy.types.Object:
    """One mesh, fine around the centre and coarser outward to `reach`."""
    u = np.linspace(-1, 1, count, dtype=np.float32)
    axis = near * u + (reach - near) * np.sign(u) * np.abs(u) ** 6
    x, y = np.meshgrid(axis + center[0], axis + center[1])
    return grid("field", np.stack([x, y, threaded(height, x, y)], -1), [material or snow()])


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


def grains(height: Surface, material: bpy.types.Material, center: tuple[float, float], spread: float, count: int,
           size: tuple[float, float] = (0.03, 0.10), seed: int = 9, keep: Callable[[Field, Field], NDArray[np.bool_]] | None = None) -> bpy.types.Object:
    """Loose grains lying on the snow, densest at the centre: `count` clumps of three hexagonal stubs, plates or needles.

    One static mesh, because Cycles exports geometry-node instances again on every frame.
    """
    rng = np.random.default_rng(seed)
    r, a = spread * rng.random(count) ** 0.75, rng.random(count) * 2 * pi
    x, y = (center[0] + r * np.cos(a)).astype(np.float32), (center[1] + r * np.sin(a)).astype(np.float32)
    if keep is not None:
        chosen = keep(x, y)
        x, y = x[chosen], y[chosen]
    scale = size[0] + (size[1] - size[0]) * rng.random(len(x)) ** 3
    middle = np.repeat(np.stack([x, y, threaded(height, x, y) + scale * 0.12], -1), 3, 0)
    scale = np.repeat(scale, 3)
    total = len(scale)
    kind = rng.random(total)
    wide = np.where(kind < 0.72, rng.uniform(0.17, 0.32, total), np.where(kind < 0.90, 0.48, 0.09))
    tall = np.where(kind < 0.72, rng.uniform(0.12, 0.28, total), np.where(kind < 0.90, 0.05, 0.55))
    w, i, j, k = np.moveaxis(rng.normal(size=(total, 4)), 1, 0)
    n = 2 / (w * w + i * i + j * j + k * k)
    turn = np.stack([1 - n * (j * j + k * k), n * (i * j - k * w), n * (i * k + j * w), n * (i * j + k * w), 1 - n * (i * i + k * k),
                     n * (j * k - i * w), n * (i * k - j * w), n * (j * k + i * w), 1 - n * (i * i + j * j)], -1).reshape(-1, 3, 3)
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


def falling(shapes: bpy.types.Collection, low: Point, high: Point, count: int, wind: Point, size: tuple[float, float], swirl: float = 0.6,
            seed: int = 21, start: float = 0) -> bpy.types.Object:
    """Flakes that drift through a volume and wrap around, shrinking to nothing at its faces. `wind` is per second."""
    rng = np.random.default_rng(seed)
    low_, span = np.array(low), np.array(high) - np.array(low)
    made = Nodes("falling", rng.random((count, 3)), {
        "size": size[0] + (size[1] - size[0]) * rng.random(count) ** 2.5, "turn": rng.random((count, 3)) * 2 * pi,
        "spin": rng.normal(size=(count, 3)) * 1.6, "speed": 0.7 + 0.6 * rng.random(count),
    })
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


def dusting(half: tuple[float, float], top: float, amount: float = 0.5, seed: int = 8, clear: tuple[float, float, float] | None = None) -> bpy.types.Object:
    """Powder that settled on the lid, thickest at the far corner."""
    step_ = 0.022
    x, y = np.meshgrid(np.arange(-half[0], half[0], step_, dtype=np.float32), np.arange(-half[1], half[1], step_, dtype=np.float32))
    corner = 0.085 * x + 0.13 * y - 0.62 + amount
    clumps = 0.62 * fbm(x / 1.9, y / 1.9, seed, 4, 0.6) + 0.34 * fbm(x / 0.42, y / 0.42, seed + 9, 3, 0.6) + 0.16 * fbm(x / 0.12, y / 0.12, seed + 14, 2)
    depth = corner + clumps
    rim = np.minimum(half[0] - np.abs(x), half[1] - np.abs(y))
    bend = 1.05 - np.hypot(np.maximum(np.abs(x) - half[0] + 1.05, 0), np.maximum(np.abs(y) - half[1] + 1.05, 0))
    depth = np.minimum(depth, np.minimum(rim, np.where(bend < 1.05, bend, rim)) * 3)
    if clear is not None:
        depth -= 1.6 * np.exp(-((np.hypot(x - clear[0], y - clear[1]) / clear[2]) ** 4))
    z = top - 0.012 + 0.34 * (1 - np.exp(-np.maximum(depth, 0) * 1.9)) + 0.018 * fbm(x / 0.09, y / 0.09, seed + 30, 2)
    rows, columns = x.shape
    keep = depth > 0
    whole = keep[:-1, :-1] | keep[1:, :-1] | keep[:-1, 1:] | keep[1:, 1:]
    index = np.arange(rows * columns).reshape(rows, columns)
    quads = np.stack([index[:-1, :-1], index[:-1, 1:], index[1:, 1:], index[1:, :-1]], -1)[whole]
    used, faces = np.unique(quads, return_inverse=True)
    points = np.stack([x, y, np.where(keep, z, top - 0.012)], -1).reshape(-1, 3)[used]
    return add_mesh("dusting", points.tolist(), faces.reshape(-1, 4).tolist(), [snow("dusting", 0.8)])


def crystal(radius: float, material: bpy.types.Material, seed: int = 2) -> bpy.types.Object:
    """A stellar snow crystal: six ridged arms with side branches on a hexagonal plate, lying in the XY plane."""
    rng = np.random.default_rng(seed)
    vertices: list[Point] = []
    faces: list[tuple[int, ...]] = []

    def bar(ax: float, ay: float, bx: float, by: float, wide: float, thick: float, taper: float) -> None:
        length = np.hypot(bx - ax, by - ay)
        ux, uy = (bx - ax) / length, (by - ay) / length
        first = len(vertices)
        for along, scale in ((0, 1), (0.86, taper), (1, 0.12)):
            px, py = ax + (bx - ax) * along, ay + (by - ay) * along
            w, h = wide * scale, thick * (0.45 + 0.55 * scale)
            for side, up in ((-1, 0), (-0.45, 0.75), (0, 1), (0.45, 0.75), (1, 0), (0.45, -0.6), (-0.45, -0.6)):
                vertices.append((px - uy * w * side, py + ux * w * side, h * up))
        for ring in range(2):
            for k in range(7):
                a, b = first + ring * 7 + k, first + ring * 7 + (k + 1) % 7
                faces.append((a, b, b + 7, a + 7))
        faces.extend([tuple(reversed(range(first, first + 7))), tuple(range(first + 14, first + 21))])

    spots = [(0.20, 0.20), (0.32, 0.17), (0.44, 0.34), (0.55, 0.30), (0.66, 0.27), (0.76, 0.17), (0.86, 0.09)]
    spots = [(at + rng.normal() * 0.008, size * rng.uniform(0.85, 1.1)) for at, size in spots]
    for arm in range(6):
        a = arm * pi / 3
        bar(0, 0, radius * cos(a), radius * sin(a), radius * 0.030, radius * 0.022, 0.7)
        for at, size in spots:
            for side in (-1, 1):
                b = a + side * pi / 3
                px, py = radius * at * cos(a), radius * at * sin(a)
                reach = radius * size * rng.uniform(0.95, 1.05)
                bar(px, py, px + reach * cos(b), py + reach * sin(b), radius * 0.021, radius * 0.016, 0.65)
                if size > 0.25:
                    for t in (0.42, 0.68):
                        qx, qy = px + reach * t * cos(b), py + reach * t * sin(b)
                        bar(qx, qy, qx + reach * 0.26 * cos(a), qy + reach * 0.26 * sin(a), radius * 0.014, radius * 0.011, 0.6)
    for size, thick in ((0.17, 0.020), (0.11, 0.030), (0.055, 0.038)):
        first = len(vertices)
        for z in (-thick * 0.5, thick):
            for k in range(6):
                a = k * pi / 3 + pi / 6
                vertices.append((radius * size * cos(a), radius * size * sin(a), radius * z))
        faces.extend((first + k, first + (k + 1) % 6, first + 6 + (k + 1) % 6, first + 6 + k) for k in range(6))
        faces.extend([tuple(reversed(range(first, first + 6))), tuple(range(first + 6, first + 12))])
    return add_mesh("crystal", vertices, faces, [material], smooth=False)


def ember() -> bpy.types.Material:
    """Grains thrown up by the light glow faintly."""
    g = Graph("ember")
    return g.surface(g.node("ShaderNodeEmission", {"Color": AMBER, "Strength": 6.0}))
