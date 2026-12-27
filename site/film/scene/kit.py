"""Shared helpers for the film's Blender scenes: device setup, shader graphs, meshes and keyframes."""

import fcntl
import os
from collections.abc import Callable, Sequence
from math import cos, pi, sin
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector

CACHE = Path(os.environ.get("TIINY_FILM", "~/.cache/tiiny-film")).expanduser()
ASSETS = CACHE / "assets"
FPS = 24
SIZE = (1920, 804)

AMBER = (1.0, 0.42, 0.07)
CORE = (1.0, 0.80, 0.50)

Color = tuple[float, float, float]
Point = tuple[float, float, float]


def reset() -> bpy.types.Scene:
    """An empty scene that renders with Cycles on the discrete AMD GPU, or on an NVIDIA one where there is no AMD."""
    # Ask an AMD card whether a batch is done instead of sleeping until it says so: on a busy machine frames take half the time.
    os.environ.setdefault("HSA_ENABLE_INTERRUPT", "0")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    # Hardware ray tracing took up to four times the memory and more time per frame here, and the card was reset twice while it started.
    prefs.use_hiprt = False
    found = []
    for kind, brand in (("HIP", "Radeon"), ("OPTIX", "GeForce")):
        prefs.compute_device_type = kind
        prefs.get_devices()
        found = [d for d in prefs.devices if d.type == kind and brand in d.name]
        if found:
            break
    if not found:
        raise SystemExit("No Radeon HIP or GeForce OptiX device")
    if prefs.compute_device_type == "HIP":
        # The driver resets the card when the desktop waits more than 2 s for it. With batches of this size it waited 0.07 s at most.
        for name in ("MAX", "BASELINE"):
            os.environ.setdefault(f"CYCLES_CONCURRENT_STATES_{name}", "524288")
        os.environ.setdefault("CYCLES_CONCURRENT_STATES_MIN", "16384")
    for device in prefs.devices:
        device.use = device in found
    scene.cycles.device = "GPU"
    scene.render.use_persistent_data = True
    scene.render.fps = FPS
    scene.render.resolution_x, scene.render.resolution_y = SIZE
    cycles = scene.cycles
    cycles.use_adaptive_sampling = True
    cycles.adaptive_threshold = 0.02
    cycles.samples = 192
    cycles.use_denoising = True
    cycles.denoiser = "OPENIMAGEDENOISE"
    # Open Image Denoise on HIP leaves speckles with streaks; on the CPU it is clean.
    cycles.denoising_use_gpu = False
    cycles.denoising_input_passes = "RGB_ALBEDO_NORMAL"
    cycles.denoising_prefilter = "ACCURATE"
    cycles.max_bounces = 10
    cycles.diffuse_bounces = 3
    cycles.glossy_bounces = 4
    cycles.transmission_bounces = 8
    # Every sheet of blowing snow costs a ray one of these.
    cycles.transparent_max_bounces = 64
    cycles.sample_clamp_indirect = 8
    cycles.caustics_reflective = False
    cycles.caustics_refractive = False
    scene.render.use_motion_blur = True
    scene.render.motion_blur_shutter = 0.5
    scene.view_settings.view_transform = "Raw"
    return scene


def hold_gpu() -> None:
    """Wait for the lock that lets one render at a time use the GPU, and keep it until the program ends. Building a scene does not need it."""
    lock = os.open(Path("~/.cache/gpu-render.lock").expanduser(), os.O_RDWR | os.O_CREAT, 0o644)
    fcntl.flock(lock, fcntl.LOCK_EX)


class Graph:
    """A shader node tree built with short calls. Numbers, colours and sockets are all accepted as inputs."""

    def __init__(self, name: str, tree: bpy.types.NodeTree | None = None) -> None:
        if tree is None:
            self.material = bpy.data.materials.new(name)
            self.material.use_nodes = True
            tree = self.material.node_tree
        self.tree = tree
        tree.nodes.clear()

    def node(self, kind: str, inputs: dict | None = None, **settings: object) -> bpy.types.Node:
        made = self.tree.nodes.new(kind)
        for key, value in settings.items():
            setattr(made, key, value)
        for key, value in (inputs or {}).items():
            self.feed(made.inputs[key], value)
        return made

    def feed(self, socket: bpy.types.NodeSocket, value: object) -> None:
        if isinstance(value, bpy.types.Node):
            value = next(o for o in value.outputs if o.enabled)
        if isinstance(value, bpy.types.NodeSocket):
            self.tree.links.new(value, socket)
        elif isinstance(value, (tuple, list)) and socket.type == "RGBA" and len(value) == 3:
            socket.default_value = (*value, 1)
        else:
            socket.default_value = value

    def math(self, op: str, a: object, b: object = 0.0, c: object = 0.0, clamp: bool = False) -> bpy.types.NodeSocket:
        return self.node("ShaderNodeMath", {0: a, 1: b, 2: c}, operation=op, use_clamp=clamp).outputs[0]

    def ramp(self, value: object, low: float, high: float, to: tuple[float, float] = (0, 1)) -> bpy.types.NodeSocket:
        made = self.node("ShaderNodeMapRange", interpolation_type="SMOOTHSTEP")
        for index, item in enumerate((value, low, high, *to)):
            self.feed(made.inputs[index], item)
        return made.outputs[0]

    def mix(self, factor: object, a: object, b: object) -> bpy.types.NodeSocket:
        made = self.node("ShaderNodeMix", data_type="RGBA")
        sockets = [s for s in made.inputs if s.enabled]
        for socket, value in zip(sockets, (factor, a, b), strict=True):
            self.feed(socket, value)
        return next(o for o in made.outputs if o.enabled)

    def noise(self, vector: object, scale: float, detail: float = 4, rough: float = 0.55, stretch: Point = (1, 1, 1)) -> bpy.types.NodeSocket:
        mapped = self.node("ShaderNodeMapping", {"Vector": vector, "Scale": stretch})
        return self.node("ShaderNodeTexNoise", {"Vector": mapped, "Scale": scale, "Detail": detail, "Roughness": rough}).outputs[0]

    def coords(self, kind: str = "Object") -> bpy.types.NodeSocket:
        return self.node("ShaderNodeTexCoord").outputs[kind]

    def split(self, vector: object) -> tuple[bpy.types.NodeSocket, ...]:
        return tuple(self.node("ShaderNodeSeparateXYZ", {0: vector}).outputs)

    def image(self, path: Path, vector: object, linear: bool = True, projection: str = "FLAT") -> bpy.types.Node:
        picture = bpy.data.images.load(str(path), check_existing=True)
        picture.colorspace_settings.name = "Non-Color" if linear else "sRGB"
        return self.node("ShaderNodeTexImage", {"Vector": vector}, image=picture, projection=projection, interpolation="Cubic")

    def bump(self, height: object, distance: float, strength: object = 1.0, normal: object = None) -> bpy.types.Node:
        made = self.node("ShaderNodeBump", {"Height": height, "Distance": distance, "Strength": strength})
        if normal is not None:
            self.feed(made.inputs["Normal"], normal)
        return made

    def cast(self, strength: object, gain: float) -> bpy.types.NodeSocket:
        """Emission that lights its surroundings `gain` times brighter than it looks, so the lamp itself keeps its colour."""
        return self.math("MULTIPLY", strength, self.math("MULTIPLY_ADD", self.node("ShaderNodeLightPath").outputs["Is Diffuse Ray"], gain - 1, 1.0))

    def surface(self, shader: object, volume: object = None) -> bpy.types.Material:
        out = self.node("ShaderNodeOutputMaterial")
        if shader is not None:
            self.feed(out.inputs["Surface"], shader)
        if volume is not None:
            self.feed(out.inputs["Volume"], volume)
        return self.material

    def dim(self) -> None:
        """Leave this material's glow out of the lamps Cycles samples. It is still seen and still lights what a ray runs into, and
        a mesh of a million glowing faces costs neither memory nor time."""
        self.material.cycles.emission_sampling = "NONE"

    def near(self, detailed: object, plain: object) -> bpy.types.NodeSocket:
        """The detailed shader where the camera sees it, directly or in a mirror, and the plain one for light bouncing off."""
        return self.node("ShaderNodeMixShader", {0: self.node("ShaderNodeLightPath").outputs["Is Diffuse Ray"], 1: detailed, 2: plain}).outputs[0]

    def principled(self, **inputs: object) -> bpy.types.Node:
        return self.node("ShaderNodeBsdfPrincipled", {k.replace("_", " "): v for k, v in inputs.items()})


def add_mesh(name: str, vertices: object, faces: object, materials: Sequence[bpy.types.Material] = (), smooth: bool = True) -> bpy.types.Object:
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    return place(mesh, materials, smooth)


def place(mesh: bpy.types.Mesh, materials: Sequence[bpy.types.Material], smooth: bool) -> bpy.types.Object:
    made = bpy.data.objects.new(mesh.name, mesh)
    bpy.context.scene.collection.objects.link(made)
    for material in materials:
        mesh.materials.append(material)
    if smooth:
        mesh.shade_smooth()
    return made


def grid(name: str, points: np.ndarray, materials: Sequence[bpy.types.Material]) -> bpy.types.Object:
    """A smooth mesh from an array of points shaped (rows, columns, 3)."""
    rows, columns, _ = points.shape
    index = np.arange(rows * columns, dtype=np.int32).reshape(rows, columns)
    quads = np.stack([index[:-1, :-1], index[:-1, 1:], index[1:, 1:], index[1:, :-1]], -1).reshape(-1)
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(rows * columns)
    mesh.vertices.foreach_set("co", points.astype(np.float32).reshape(-1))
    count = len(quads) // 4
    mesh.loops.add(len(quads))
    mesh.loops.foreach_set("vertex_index", quads)
    mesh.polygons.add(count)
    mesh.polygons.foreach_set("loop_start", np.arange(0, len(quads), 4, dtype=np.int32))
    mesh.update(calc_edges=True)
    return place(mesh, materials, True)


def pill(half: float, radius: float, steps: int = 24) -> list[tuple[float, float]]:
    """A stadium outline, counterclockwise, `half` long from its centre to its tip."""
    straight = half - radius
    points = []
    for side in (1, -1):
        for i in range(steps + 1):
            a = -pi / 2 + pi * i / steps
            points.append((side * (straight + radius * cos(a)), side * radius * sin(a)))
    return points


def rounded(half_x: float, half_y: float, radius: float, steps: int = 20) -> list[tuple[float, float]]:
    """A rounded rectangle, counterclockwise."""
    points = []
    for corner, (sx, sy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))):
        for i in range(steps + 1):
            a = corner * pi / 2 + pi / 2 * i / steps
            points.append((sx * (half_x - radius) + radius * cos(a), sy * (half_y - radius) + radius * sin(a)))
    return points


Axes = Callable[[float, float, float], Point]


def loft(
    name: str,
    rings: Sequence[tuple[Sequence[tuple[float, float]], float]],
    materials: Sequence[bpy.types.Material],
    axes: Axes = lambda a, b, c: (a, b, c),
    caps: tuple[bool, bool] = (True, True),
    smooth: bool = True,
) -> bpy.types.Object:
    """Skin outlines with equal point counts, each at its own depth."""
    vertices = [axes(a, b, depth) for ring, depth in rings for a, b in ring]
    count = len(rings[0][0])
    faces: list[tuple[int, ...]] = [
        (r * count + i, r * count + (i + 1) % count, (r + 1) * count + (i + 1) % count, (r + 1) * count + i)
        for r in range(len(rings) - 1)
        for i in range(count)
    ]
    if caps[0]:
        faces.append(tuple(reversed(range(count))))
    if caps[1]:
        faces.append(tuple(range((len(rings) - 1) * count, len(rings) * count)))
    made = add_mesh(name, vertices, faces, materials, smooth)
    edit = bmesh.new()
    edit.from_mesh(made.data)
    bmesh.ops.recalc_face_normals(edit, faces=edit.faces)
    edit.to_mesh(made.data)
    edit.free()
    return made


def crease(target: bpy.types.Object, degrees: float = 32) -> None:
    """Keep edges sharper than the angle flat-shaded."""
    target.data.set_sharp_from_angle(angle=degrees * pi / 180)


def cut(target: bpy.types.Object, cutter: bpy.types.Object) -> None:
    """Subtract the cutter for good; the hole keeps the cutter's material."""
    modifier = target.modifiers.new("cut", "BOOLEAN")
    modifier.operation = "DIFFERENCE"
    modifier.solver = "EXACT"
    modifier.material_mode = "TRANSFER"
    modifier.object = cutter
    graph = bpy.context.evaluated_depsgraph_get()
    result = bpy.data.meshes.new_from_object(target.evaluated_get(graph), depsgraph=graph)
    target.modifiers.clear()
    target.data = result
    bpy.data.objects.remove(cutter)


def join(parts: Sequence[bpy.types.Object], name: str) -> bpy.types.Object:
    with bpy.context.temp_override(active_object=parts[0], selected_editable_objects=list(parts)):
        bpy.ops.object.join()
    parts[0].name = name
    return parts[0]


def adopt(parent: bpy.types.Object, children: Sequence[bpy.types.Object]) -> None:
    for child in children:
        child.parent = parent


def empty(name: str, at: Point = (0, 0, 0)) -> bpy.types.Object:
    made = bpy.data.objects.new(name, None)
    made.location = at
    bpy.context.scene.collection.objects.link(made)
    return made


def camera(lens: float, f_stop: float | None, unit: float = 1.0) -> bpy.types.Object:
    """A 36 mm camera. `unit` is how many metres one Blender unit stands for."""
    data = bpy.data.cameras.new("camera")
    data.lens = lens
    data.sensor_width = 36
    data.clip_start = 0.02
    data.clip_end = 100_000
    if f_stop is not None:
        data.dof.use_dof = True
        data.dof.aperture_fstop = f_stop * unit
        data.dof.aperture_blades = 0
    made = bpy.data.objects.new("camera", data)
    bpy.context.scene.collection.objects.link(made)
    bpy.context.scene.camera = made
    return made


def aim(target: bpy.types.Object, eye: Point | Vector, at: Point | Vector, roll: float = 0) -> None:
    look = Vector(at) - Vector(eye)
    turn = look.to_track_quat("-Z", "Y").to_euler()
    turn.rotate_axis("Z", roll)
    target.location = eye
    target.rotation_euler = turn


def area(name: str, eye: Point, at: Point, size: tuple[float, float], power: float, color: Color, visible: bool = False) -> bpy.types.Object:
    data = bpy.data.lights.new(name, "AREA")
    data.shape = "RECTANGLE"
    data.size, data.size_y = size
    data.energy = power
    data.color = color
    made = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(made)
    aim(made, eye, at)
    made.visible_camera = visible
    return made


def ease(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return t * t * t * (t * (t * 6 - 15) + 10)


def settle(t: float, power: float = 3) -> float:
    return 1 - (1 - min(max(t, 0.0), 1.0)) ** power


def blend(a: Sequence[float], b: Sequence[float], t: float) -> Vector:
    return Vector(a).lerp(Vector(b), t)


def world(path: Path, strength: float, turn: float = 0, tint: Color = (1, 1, 1), contrast: float = 1) -> Graph:
    """Light the scene with an HDRI, multiplied by a tint."""
    made = bpy.data.worlds.new("world")
    made.cycles.sampling_method, made.cycles.sample_map_resolution = "MANUAL", 1024
    bpy.context.scene.world = made
    made.use_nodes = True
    graph = Graph("world", made.node_tree)
    mapped = graph.node("ShaderNodeMapping", {"Vector": graph.coords("Generated"), "Rotation": (0, 0, turn)})
    sky = graph.node("ShaderNodeTexEnvironment", {"Vector": mapped})
    sky.image = bpy.data.images.load(str(path), check_existing=True)
    color = sky.outputs[0]
    if contrast != 1:
        color = graph.node("ShaderNodeGamma", {0: color, 1: contrast}).outputs[0]
    color = graph.node("ShaderNodeVectorMath", {0: color, 1: tint}, operation="MULTIPLY").outputs[0]
    shade = graph.node("ShaderNodeBackground", {"Color": color, "Strength": strength})
    graph.feed(graph.node("ShaderNodeOutputWorld").inputs["Surface"], shade)
    return graph
