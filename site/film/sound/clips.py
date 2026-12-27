"""Generated effects: a clip is cut so that its own mark, such as a click, falls on the note. A clip that is missing is synthesized."""

from collections import Counter
from dataclasses import dataclass
from functools import cache
from math import gcd
from pathlib import Path

import numpy as np
import soundfile
from scipy.signal import butter, resample_poly, sosfilt

# isort: split
from dsp import RATE, Sound, tuned
from sections import LENGTH, Track
from synth import EARLY, EFFECTS, add

LEAD = 0.001
"""Seconds of a clip that are kept before its mark, so that the fade at its start does not touch the stroke."""


@dataclass(frozen=True)
class Clip:
    file: str
    mark: float | None = None
    """About where the mark is, in seconds. The note is laid on the first sharp rise within `reach` of it. Without one the clip just starts."""
    level: float = 0.0
    """In dB, against the synthesized voice."""
    skip: float = 0.0
    """Seconds left out at the start of a clip without a mark."""
    low: float = 30
    high: float = 20000
    tune: float = 0.0
    rise: float = 0.001
    fall: float = 0.05
    reach: float = 0.12
    edge: float = 0.25
    """How much of the stroke's peak counts as its start."""
    every: float = 0.0
    """Seconds from one sound to the next in a clip that holds several. They are used in turn."""
    count: int = 1
    under: float | None = None
    """How loud the synthesized voice stays under the clip, in dB."""
    again: float = 0.0
    """Where a clip is shorter than its note it starts over, left and right exchanged, across a fade of so many seconds."""


CLIPS = {
    60: Clip("wind-lake", level=5, low=60, high=900, rise=1.2, fall=0.8, every=6.0, count=3, under=-3, again=2.0),
    61: Clip("wind-lake", level=11, skip=13.4, low=90, high=900, rise=0.5, fall=0.06, under=-6),
    62: Clip("boom2", 0.5, 3, low=30, fall=0.8),
    63: Clip("drag", level=-2, low=1500, rise=0.4, fall=0.7, again=0.7, under=-1),
    64: Clip("plug", 1.2, -5, low=50, high=9000, fall=0.2, edge=0.5, under=-6),
    65: Clip("power", 0.41, low=40, fall=0.6, under=-5),
    66: Clip("keys", 11.32, -5, low=50, high=250, fall=0.1, edge=0.7),
    67: Clip("race", 7.31, -2, low=40, fall=0.6, again=0.5),
    68: Clip("lamps", 0.25, low=60, tune=-12, fall=0.4),
    70: Clip("race", 7.48, 8, low=35, high=7000, tune=-5, rise=0.05, fall=1.5),
    71: Clip("crystal", 5.10, -5, low=2000, fall=0.1, reach=0.08),
    72: Clip("plug", 1.01, low=800, rise=0.004, fall=0.03, reach=0.05),
    73: Clip("lamps", 0.25, -6, low=1500, fall=0.05, every=2.0, count=6),
    74: Clip("lamps", 0.25, 12.5, low=250, tune=-7, fall=0.3, every=2.0, count=2),
}
"""By key, as in the table of synthesized effects."""
PRESSES = Clip("keys", 0.32, low=180, fall=0.06, edge=0.7, every=1.0, count=12)
"""Single keys. The last one is Enter."""


@cache
def clip_wave(path: Path) -> Sound:
    data, rate = soundfile.read(path, dtype="float32", always_2d=True)
    data = data.T if data.shape[1] == 2 else np.repeat(data[:, :1].T, 2, 0)
    part = gcd(rate, RATE)
    return np.asarray(data if rate == RATE else resample_poly(data, RATE // part, rate // part, axis=1), np.float32)


@cache
def stroke(path: Path, about: float, reach: float, edge: float) -> int:
    """The first sample of the strongest stroke near `about`. It is looked for above 500 Hz, where strokes are sharp."""
    first = max(int((about - reach) * RATE), 0)
    near = clip_wave(path)[:, first : int((about + reach) * RATE)]
    level = np.abs(sosfilt(butter(2, 500, "highpass", fs=RATE, output="sos"), near)).max(0)
    return first + int(np.argmax(level > edge * level.max()))


def cut(path: Path, clip: Clip, length: float, turn: int = 0) -> Sound:
    """`length` seconds of the clip from `LEAD` before its mark on, at full scale. `turn` counts the uses of the clip."""
    at = turn % clip.count * clip.every
    begin = int((clip.skip + at) * RATE) if clip.mark is None else max(stroke(path, clip.mark + at, clip.reach, clip.edge) - int(LEAD * RATE), 0)
    sound = tuned(clip_wave(path)[:, begin:], clip.tune, RATE)[:, : int(length * RATE)]
    sound = np.asarray(sosfilt(butter(1, (clip.low, clip.high), "bandpass", fs=RATE, output="sos"), sound))
    t = np.arange(sound.shape[1]) / RATE
    sound = sound * np.minimum(t / clip.rise, 1) * np.clip((t[-1] - t) / clip.fall, 0, 1)
    return (sound / np.abs(sound).max()).astype(np.float32)


def effects(folder: Path, track: Track, seed: int) -> Sound:
    """Each note plays its effect for its length, at its velocity in 0.5 dB steps below full scale."""
    out = np.zeros((2, LENGTH), np.float32)
    turns: Counter[int] = Counter()
    for i, note in enumerate(track.notes):
        loud, clip = (note.loud * 127 - 127) * 0.5, CLIPS.get(note.pitch)
        path = folder / f"{clip.file}.wav" if clip else None
        if clip and path and path.exists():
            at, left, side = note.start, note.length, 1
            while left > 0:
                sound = cut(path, clip, left, turns[note.pitch])
                add(out, at - (0 if clip.mark is None else LEAD), sound[::side] * 10 ** ((loud + clip.level) / 20))
                step = sound.shape[1] / RATE - clip.again
                # Done when the clip lasts as long as the note, and also when the next turn would be nothing but fade.
                left, at, side = (left - step if clip.again and step > 0 and left - step > clip.again + 0.01 else 0), at + step, -side
            turns[note.pitch] += 1
            if clip.under is None:
                continue
            loud += clip.under
        made = EFFECTS[note.pitch - 60](note.length, np.random.default_rng(seed * 1000 + i))
        add(out, note.start - EARLY.get(note.pitch, 0), made / np.abs(made).max() * 10 ** (loud / 20))
    return out
