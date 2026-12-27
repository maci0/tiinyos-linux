"""Render the film's pictures: blender -b --factory-startup -P shots.py -- SHOT [options]

Frame numbers are film frames, so `--frames 372-392` is the moment the plug seats. The frames are linear EXR files,
which grade.py turns into the film. A frame that already exists is skipped, so a stopped render picks up where it was.
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bpy

import close
import far
from kit import CACHE, hold_gpu, reset
from take import SHOTS, Take

BUILD = {name: getattr(far, name, None) or getattr(close, name) for name in SHOTS}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("shot", choices=SHOTS)
    parser.add_argument("--frames", help="FIRST-LAST or a comma list; the whole shot when left out")
    parser.add_argument("--every", type=int, default=1)
    parser.add_argument("--percent", type=int, default=100, help="200 for 4K")
    parser.add_argument("--samples", type=int)
    parser.add_argument("--out", type=Path, default=CACHE / "frames")
    options = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    first, last = SHOTS[options.shot]
    if options.frames and "-" in options.frames:
        first, last = (int(n) for n in options.frames.split("-"))
        last += 1
    frames = [int(n) for n in options.frames.split(",")] if options.frames and "-" not in options.frames else list(range(first, last, options.every))
    begun = time.time()
    scene = reset()
    bpy.context.preferences.edit.keyframe_new_interpolation_type = "LINEAR"
    take = Take(options.shot)
    BUILD[options.shot](take)
    scene.render.resolution_percentage = options.percent
    scene.cycles.samples = options.samples or take.samples
    scene.cycles.adaptive_threshold = 0.04
    folder = options.out.resolve()
    settings = scene.render.image_settings
    # DWAA loses a little and keeps the much larger 4K files small.
    settings.file_format, settings.color_depth, settings.exr_codec, settings.color_mode = "OPEN_EXR", "16", "ZIP" if options.percent <= 100 else "DWAA", "RGB"
    folder.mkdir(parents=True, exist_ok=True)
    print(f"BUILT {options.shot} in {time.time() - begun:.1f} s", flush=True)
    hold_gpu()
    for frame in frames:
        target = folder / f"{frame:04d}.exr"
        if target.exists():
            continue
        started = time.time()
        scene.frame_set(frame)
        for hook in take.each:
            hook(frame)
        # Written under another name first, so a stopped render never leaves half a frame behind.
        part = folder / f"part-{options.shot}.exr"
        scene.render.filepath = str(part)
        bpy.ops.render.render(write_still=True)
        part.rename(target)
        print(f"FRAME {frame} {time.time() - started:.1f} s", flush=True)


main()
