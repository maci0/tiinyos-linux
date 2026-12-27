"""Photograph the basin all round from where the box stands: blender -b --factory-startup -P pano.py -- OUT.exr [WIDTH] [SAMPLES]

The close shots use the picture as their surroundings and light. Its middle looks along +Y.
"""

import sys
from math import radians
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bpy

from far import SPIN, moon
from kit import aim, camera, hold_gpu, reset
from land import Land, Monument, ground_ice, haze, sky

EYE = (512.0, -1428.0)


def main() -> None:
    out, *more = sys.argv[sys.argv.index("--") + 1 :]
    width, samples = (int(n) for n in more) if more else (3072, 24)
    scene = reset()
    land = Land()
    land.mountains()
    land.beyond()
    mark = Monument(land)
    mark.shine(0, 0, 0)
    land.patch(EYE, 0, 360, near=1.0, reach=1500, size=(900, 3400), material=ground_ice(False).material)
    haze(0.00006)
    moon((-0.80, 0.45, 0.20), 1.25)
    sky(stars=0.8, milky=2.5, glow=1.5, toward=radians(-50), spin=SPIN)
    made = camera(18, None)
    made.data.type = "PANO"
    made.data.panorama_type = "EQUIRECTANGULAR"
    aim(made, (*EYE, land.height(*EYE) + 1.2), (EYE[0], EYE[1] + 100, land.height(*EYE) + 1.2))
    scene.render.use_motion_blur = False
    scene.render.resolution_x, scene.render.resolution_y = width, width // 2
    scene.cycles.samples, scene.cycles.adaptive_threshold = samples, 0.03
    settings = scene.render.image_settings
    settings.file_format, settings.color_depth, settings.exr_codec, settings.color_mode = "OPEN_EXR", "16", "ZIP", "RGB"
    scene.render.filepath = str(Path(out).resolve())
    hold_gpu()
    bpy.ops.render.render(write_still=True)


main()
