"""One shot's timing: the frames it covers and the values keyed on them."""

import json
from collections.abc import Callable
from math import exp, sin
from pathlib import Path

import bpy
from mathutils import Vector

from kit import FPS, Point, aim, camera

TIMELINE = json.loads((Path(__file__).resolve().parents[1] / "timeline.json").read_text())
SHOTS: dict[str, list[int]] = TIMELINE["shots"]
KEYS: list[int] = TIMELINE["marks"].pop("keys")
MARK: dict[str, int] = TIMELINE["marks"]


class Take:
    """Bakes per-frame values into linear keyframes, one frame past each end so motion blur has both sides."""

    def __init__(self, shot: str) -> None:
        self.first, self.last = SHOTS[shot]
        self.frames = range(self.first - 1, self.last + 1)
        self.each: list[Callable[[int], None]] = []
        self.samples = 64

    def part(self, frame: float) -> float:
        return (frame - self.first) / (self.last - self.first)

    def key(self, owner: bpy.types.bpy_struct, path: str, value: Callable[[int], object]) -> None:
        for frame in self.frames:
            setattr(owner, path, value(frame))
            owner.keyframe_insert(path, frame=frame)

    def lamp(self, socket: bpy.types.NodeSocket, value: Callable[[int], float]) -> None:
        self.key(socket, "default_value", value)

    def camera(
        self,
        unit: float,
        stop: float | Callable[[int], float] | None,
        path: Callable[[int], tuple[Point | Vector, Point | Vector, float, Point | Vector | None]],
        shake: float = 0,
        roll: Callable[[int], float] = lambda f: 0,
    ) -> bpy.types.Object:
        """`path` gives eye, target, lens and the point in focus."""
        opening = None if stop is None else (lambda f: stop) if isinstance(stop, (int, float)) else stop
        made = camera(35, opening(self.first) if opening else None, unit)
        for frame in self.frames:
            eye, at, lens, sharp = path(frame)
            eye, at = Vector(eye), Vector(at)
            away = (at - eye).length
            t = frame / FPS
            at = at + Vector([away * shake * (sin(t * a + b) + 0.5 * sin(t * a * 2.3 + b * 3)) for a, b in ((1.1, 0.4), (0.9, 2.2), (1.3, 4.1))])
            aim(made, eye, at, roll(frame))
            made.data.lens = lens
            made.keyframe_insert("location", frame=frame)
            made.keyframe_insert("rotation_euler", frame=frame)
            made.data.keyframe_insert("lens", frame=frame)
            if opening:
                made.data.dof.aperture_fstop = opening(frame) * unit
                made.data.dof.keyframe_insert("aperture_fstop", frame=frame)
            if opening and sharp is not None:
                made.data.dof.focus_distance = (Vector(sharp) - eye).length
                made.data.dof.keyframe_insert("focus_distance", frame=frame)
        return made


def pulse(frame: float, at: float, fall: float) -> float:
    """0 before `at`, 1 on it, then dying away."""
    return 0.0 if frame < at else exp(-(frame - at) / fall)
