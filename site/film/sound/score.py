# /// script
# requires-python = ">=3.12"
# dependencies = ["mido"]
# ///
"""Write the film's score as a MIDI file: score.py TIMELINE.json OUT.mid

The cuts and sync points come from the timeline; a beat is 20 frames. The theme is two voices, a short note on the left and a
long one on the right, that close in on each other: A and G, B flat and F, C and E. They stop there every time, one step
apart from the D between them, until the lights join and both sing it. D minor before, D major after.

Controllers: 1 dynamics, 10 place from left to right, 11 expression, 12 the slide onto D, 74 the brightness of the pulse.
"""

import json
import random
import sys
from collections import defaultdict
from collections.abc import Iterable, Sequence
from itertools import pairwise
from pathlib import Path

import mido

PPQ = 960
LEFT, RIGHT = (69, 70, 72), (79, 77, 76)
HOME = 74
CELL = (45, 55, 46, 53, 48, 52)
"""The theme as a running figure: left and right in turn."""
DEEP, TOM, HIGH, HEART, GREAT_GONG = 36, 38, 40, 43, 47
CYMBAL = 49
WIND, RUSH, GROAN, AIR, CLICK, HUM, ENTER, RACE, LOCK, DROP, SNOW, TOUCH, GRAZE, TICK, DOT = range(60, 75)

random.seed(72)
tracks: dict[str, list[tuple[float, int, mido.Message]]] = defaultdict(list)
Line = Sequence[tuple[float, float, int | tuple[int, ...]]]


def play(track: str, beat: float, length: float, pitch: int | Iterable[int], loud: float = 0.7, loose: float = 0.007, place: float | None = None) -> None:
    """One note or chord. `loud` is 0 to 1, `loose` is the timing spread in beats and `place` runs from -1, left, to 1."""
    if place is not None:
        tracks[track].append((max(beat - 0.03, 0), 2, mido.Message("control_change", control=10, value=round(63.5 + 63.5 * place))))
    for key in (pitch,) if isinstance(pitch, int) else pitch:
        start = max(beat + random.gauss(0, loose), 0)
        velocity = min(max(round(127 * loud + (random.gauss(0, 3) if loose else 0)), 1), 127)
        tracks[track].append((start, 1, mido.Message("note_on", note=key, velocity=velocity)))
        tracks[track].append((max(beat + length, start + 0.02), 0, mido.Message("note_off", note=key)))


def line(voices: str | Sequence[str], notes: Line, loud: float = 0.7, shift: int = 0) -> None:
    for voice in (voices,) if isinstance(voices, str) else voices:
        for beat, length, pitch in notes:
            keys = (pitch,) if isinstance(pitch, int) else pitch
            play(voice, beat, length, [k + shift for k in keys], loud)


def curve(voices: str | Sequence[str], points: Sequence[tuple[float, float]], number: int = 1) -> None:
    """A controller through (beat, level) points. Every voice gets its own small deviations, as players would."""
    for voice in (voices,) if isinstance(voices, str) else voices:
        # The first and last points are cues and stay in place.
        spread = [0.0, *(random.uniform(-0.14, 0.14) for _ in points[2:]), 0.0]
        shifted = (
            [(beat + move, min(max(level * (1 + random.gauss(0, 0.05)), 0), 1)) for (beat, level), move in zip(points, spread, strict=True)]
            if number == 1
            else list(points)
        )
        shifted.sort()
        for (a, x), (b, y) in pairwise(shifted):
            steps = max(round((b - a) * 32), 1)
            for i in range(steps):
                t = i / steps
                level = x + (y - x) * t * t * (3 - 2 * t) if number == 1 else x + (y - x) * t
                tracks[voice].append((a + (b - a) * t, 2, mido.Message("control_change", control=number, value=round(127 * level))))
        tracks[voice].append((shifted[-1][0], 2, mido.Message("control_change", control=number, value=round(127 * shifted[-1][1]))))


def running(track: str, start: float, end: float, shift: int, loud: Sequence[float], step: float = 0.25, cell: Sequence[int] = CELL) -> None:
    """The six-note figure in sixteenths, so its accent moves against the bar. `loud` runs from the first to the last value.

    Each group of six leans on its first note and grows toward the next group. Accented notes are longer.
    """
    count = round((end - start) / step)
    for i in range(count):
        accent = 0.12 if i % 6 == 0 else 0.05 if i % 4 == 0 else -0.10 + 0.025 * (i % 6)
        play(
            track,
            start + i * step,
            step * (1.05 if i % 6 == 0 else 0.62 + 0.04 * (i % 6)),
            cell[i % len(cell)] + shift,
            loud[0] + (loud[-1] - loud[0]) * i / count + accent + random.gauss(0, 0.05),
            0.009,
        )


def chord(beat: float, length: float, voices: dict[str, int | tuple[int, ...]], loud: float) -> None:
    for name, pitch in voices.items():
        play(name, beat, length, pitch, loud)


def hits(start: float, cell: Sequence[tuple[float, int, float]], loud: float) -> None:
    for at, key, level in cell:
        play("drums", start + at, 0.2, key, loud * level, 0.004)


def theme(voices: tuple[Sequence[str], Sequence[str]], starts: Sequence[float], apart: float, end: float, loud: float, shift: int = 0) -> None:
    """The two voices, the right one `apart` beats after the left, each note held until its own next one."""
    for names, pitches, late in ((voices[0], LEFT, 0.0), (voices[1], RIGHT, apart)):
        for i, pitch in enumerate(pitches):
            begin = starts[i] + late
            stop = starts[i + 1] + late if i < 2 else end
            for name in names:
                play(name, begin, stop - begin, pitch + shift, loud)


def side(pitch: int) -> float:
    """The left voice sits on the left, the right voice on the right and the note they share in the middle."""
    return -0.6 if pitch % 12 in {k % 12 for k in LEFT} else 0.6 if pitch % 12 in {k % 12 for k in RIGHT} else 0.0


def ice(at: dict[str, float]) -> None:
    """The wide shot and the crystal: wind, a low D that comes in late, and the theme on two woodwinds, far away."""
    play("fx", 0, at["click"] - 0.1, WIND, 0.68, 0)
    play("fx", 2.6, 3.2, GROAN, 0.50, 0)
    play("sub", 2, 6, 26, 0.8)
    curve("sub", [(0, 0.0), (2, 0.20), (5, 0.55), (8, 0.25), (11, 0.20), (15, 0.30), (17, 0.40), (18.8, 0.50)])
    line("basses", [(3.0, 5.1, 38), (8.0, 2.05, 34), (10.0, 1.1, 36)])
    line("cellos", [(4.0, 4.1, 50), (8.0, 2.05, 46), (10.0, 1.1, 48)])
    line("violas", [(8.0, 2.05, 65), (10.0, 1.2, 64)])
    curve("basses", [(3, 0.0), (5.5, 0.16), (8, 0.10), (10.5, 0.20)])
    curve("cellos", [(4, 0.0), (6, 0.12), (8.5, 0.10), (11, 0.12)])
    curve("violas", [(8.0, 0.0), (9.2, 0.10), (11.2, 0.02)])
    # The theme: a clarinet on the left and a flute on the right. Each plays one unbroken line and they never move together.
    line("clarinet", [(1.0, 2.52, 69), (3.5, 2.52, 70), (6.0, 2.5, 72)], 0.7)
    line("flute", [(1.75, 2.52, 79), (4.25, 2.52, 77), (6.75, 2.0, 76)], 0.7)
    curve("clarinet", [(0.95, 0.10), (1.6, 0.34), (2.8, 0.52), (3.45, 0.34), (4.2, 0.42), (5.2, 0.60), (5.95, 0.36), (7.0, 0.46), (8.5, 0.02), (20, 0.1)])
    curve("flute", [(1.7, 0.08), (2.4, 0.36), (3.6, 0.66), (4.2, 0.38), (4.9, 0.44), (6.0, 0.74), (6.7, 0.40), (7.6, 0.56), (8.75, 0.02), (20, 0.1)])
    for beat, pitch, length in ((1.0, 69, 1.6), (1.75, 79, 2.4), (3.5, 70, 1.6), (4.25, 77, 2.4), (6.0, 72, 1.6), (6.75, 76, 2.4)):
        play("piano", beat, length, pitch, 0.28 if pitch in LEFT else 0.32, 0.012, side(pitch) * 0.7)
    for beat, pitch, length, loud in ((8.25, 69, 0.8, 0.32), (at["touch"], 79, 1.0, 0.34), (10.0, 70, 0.55, 0.30), (10.5, 77, 1.2, 0.34)):
        play("piano", beat, length, pitch, loud, 0 if beat == at["touch"] else 0.006, side(pitch) * 0.7)
    play("fx", at["touch"], 0.5, TOUCH, 0.70, 0)


def approach(at: dict[str, float]) -> None:
    """The plug: the theme as a running figure, low and small, over an A that wants to fall to D. It is cut off before the click."""
    glide, stop = at["glide"], at["click"] - 0.25
    play("fx", glide, stop - glide + 0.1, AIR, 0.60, 0)
    for a, b, sub, low in ((glide, 13, 26, 38), (13, 15, 34, 34), (15, 17, 33, 33), (17, stop, 33, 33)):
        chord(a, b - a + 0.04, {"basses": low, "cellos": (low + 12, low + 19)}, 0.7)
        play("sub", a, b - a, sub, 0.8)
        running("pulse", a, b, -7 + (low - 38) % 12 - (12 if (low - 38) % 12 > 5 else 0), (0.55, 0.62), cell=(45, 45, 45, 52, 45, 45, 57, 45))
    curve("pulse", [(glide, 0.10), (15, 0.30), (17, 0.44), (stop, 0.66)], 74)
    curve("pulse", [(glide, 0.35), (15, 0.65), (stop, 0.9)], 11)
    # A low piano has the figure first, over strings that tremble. Short strings take it on from the second shot.
    for i in range(16):
        play("piano", 11 + i / 2, 0.55, CELL[i % 6] - (12 if i % 6 == 0 else 0), 0.30 + 0.010 * i + 0.05 * (i % 6 == 0) + random.gauss(0, 0.02), 0.010, -0.2)
    line("trem low", [(11, 2.04, (38, 45)), (13, 2.04, (34, 46)), (15, 2.04, (33, 45)), (17, stop - 17, (33, 45, 53))])
    curve("trem low", [(11, 0.0), (13, 0.16), (15, 0.26), (17, 0.44), (stop, 0.92)])
    running("cellos short", 15, stop, 0, (0.36, 0.64), cell=CELL[4:] + CELL[:4])
    running("violas short", 16, stop, 12, (0.28, 0.58))
    running("basses short", 17, stop, 0, (0.44, 0.62), 0.5, (33, 33, 45, 33))
    line("violas", [(15, 2.05, (62, 65)), (17, stop - 17, (64, 67))])
    curve(("basses", "cellos"), [(11.05, 0.16), (15, 0.30), (17, 0.46), (stop, 0.92)])
    curve("violas", [(14.9, 0.05), (16, 0.22), (17, 0.34), (stop, 0.80)])
    line("horns left", [(17, stop - 17, 57)])
    curve("horns left", [(16.9, 0.05), (17.8, 0.20), (stop, 0.52)])
    hits(17, [(0, HEART, 1.0), (0.75, TOM, 0.6), (1.0, HEART, 1.0), (1.5, TOM, 0.75), (1.75, TOM, 0.85)], 0.60)
    play("fx", at["click"] - 0.22, 0.19, GRAZE, 0.60, 0)
    play("fx", at["click"], 0.5, CLICK, 0.86, 0)


def power(at: dict[str, float]) -> None:
    """The button lights: one low pulse, a hum, and overtones that spread with the light. Then the two woodwinds with the theme again."""
    lit, hero, desk = at["wake"], at["hero"], at["desk"]
    play("fx", lit, 5.5, HUM, 0.74, 0)
    play("drums", lit, 0.2, HEART, 0.7, 0)
    play("piano", lit, 3.0, (34, 46, 58), 0.56, 0, 0.0)
    for beat in (21.5, 22.5, 23.5, 24.0, 24.5):
        play("drums", beat, 0.2, HEART, 0.34 + 0.02 * (beat - 21))
    play("sub", lit, 2.5, 34, 0.9, 0)
    play("sub", 22.5, 2.5, 33, 0.8)
    curve("sub", [(19.5, 0.8), (20.0, 0.80), (22, 0.52), (25, 0.75), (29.5, 0.7), (30.2, 0.2)])
    line("basses", [(lit, 2.54, 34), (22.5, 2.54, 33)])
    line("violas", [(20.6, 1.94, (65, 69)), (22.5, 2.54, (64, 67))])
    line("violins 2", [(21.2, 1.34, 72), (22.5, 2.54, 72)])
    curve("basses", [(19.9, 0.26), (21.5, 0.18), (25, 0.36)])
    curve("cellos", [(20.8, 0.04), (21.6, 0.24), (22.5, 0.10), (23.6, 0.12), (24.0, 0.22), (24.9, 0.18)])
    curve("violas", [(20.5, 0.02), (21.0, 0.16), (22.4, 0.05), (25, 0.07)])
    curve("violins 2", [(21.2, 0.0), (22.5, 0.05), (24.3, 0.16), (25, 0.10)])
    theme((["clarinet"], ["flute"]), (20.75, 22.5, 24.0), 0.5, 25.0, 0.76, 0)
    curve("clarinet", [(20.6, 0.24), (22.2, 0.46), (23.0, 0.36), (24.6, 0.60), (25.2, 0.40)])
    curve("flute", [(21.1, 0.12), (22.7, 0.36), (23.3, 0.26), (24.8, 0.50), (25.2, 0.30)])
    line("cellos", [(20.9, 1.64, 53), (22.5, 1.54, 52), (24.0, 1.04, 55)])
    for beat, pitch in ((20.75, 57), (21.25, 67), (22.5, 58), (23.0, 65), (24.0, 60), (24.5, 64)):
        play("harp", beat, 2.4, pitch + 12, 0.40, 0.015)
        play("piano", beat, 1.6, pitch + 12, 0.40, 0.012, side(pitch))
        play("vibes bowed", beat, 1.6, pitch + 12, 0.70, place=side(pitch))
    # The low B flat stays under all three chords, so nothing arrives yet.
    theme((["cellos"], ["cellos"]), (25, 26.5, 28), 0.5, 30.1, 0.78, -12)
    theme((["clarinet"], ["clarinet"]), (25, 26.5, 28), 0.5, 30.1, 0.62, 0)
    curve("clarinet", [(25.25, 0.34), (26.4, 0.40), (27.4, 0.34), (28.8, 0.48), (30.1, 0.06)])
    # The violins keep the theme's last E over all of it, until the desk turns it into an F. A second line falls as the theme rises.
    line("violins 1", [(24.9, 5.16, 76)], 0.68)
    curve("violins 1", [(24.8, 0.03), (29.2, 0.26), (30.1, 0.05)])
    line("violas", [(25, 3.04, 65), (28, 2.1, 67)], 0.7)
    line("violins 2", [(25, 1.04, 65), (26, 0.54, 64), (26.5, 1.54, 62), (28, 1.04, 60), (29, 1.10, 58)], 0.72)
    running("pulse", 25, 30, -11, (0.52, 0.56), cell=(45, 45, 57, 45, 52, 45, 57, 45))
    play("sub", 25, 5.0, 34, 0.9)
    play("basses", 25, 5.1, 34, 0.8)
    curve("pulse", [(25, 0.26), (28, 0.36), (29.3, 0.30), (30, 0.10)], 74)
    curve("pulse", [(25, 0.30), (28.5, 0.34), (30, 0.06)], 11)
    # Each bow of the cellos starts with weight and lets go. The last one grows instead.
    curve(
        "cellos",
        [(25.02, 0.54), (25.45, 0.36), (25.52, 0.50), (26.45, 0.26), (26.52, 0.42), (27.0, 0.50), (27.9, 0.24), (28.5, 0.32), (29.4, 0.48), (30.1, 0.10)],
    )
    curve("basses", [(25.05, 0.36), (27, 0.24), (29.4, 0.26), (30.1, 0.08)])
    curve("violas", [(25.05, 0.12), (26.6, 0.32), (28.0, 0.14), (30.1, 0.10)])
    curve("violins 2", [(25.05, 0.34), (26.4, 0.16), (27.8, 0.20), (28.1, 0.34), (30.1, 0.05)])
    hits(hero, [(0, HEART, 1.0), (1.5, HEART, 0.7), (3.0, HEART, 0.9), (4.5, HEART, 0.6)], 0.66)
    curve("sub", [(30.2, 0.2), (36, 0.2), (desk + 7, 0.3)])


def room(at: dict[str, float]) -> None:
    """The desk: a piano with felt on its hammers, one cello and muted strings, close and small."""
    for beat, low in ((30, (46, 53, 57)), (32, (48, 55, 58)), (34, (45, 52, 55)), (35.5, (46, 53, 57))):
        for i, pitch in enumerate(low):
            play("piano", beat + i * 0.13, 2.1 - i * 0.13, pitch, 0.34 - 0.02 * i, place=-0.25 + 0.1 * i)
    for beat, length, pitch, loud in (
        (30.5, 1.4, 69, 0.42), (31.0, 1.6, 79, 0.48), (32.5, 1.4, 70, 0.40), (33.0, 1.3, 77, 0.46), (34.25, 1.2, 72, 0.42), (34.75, 1.0, 76, 0.47),
        (35.0, 0.7, 57, 0.38), (35.5, 0.7, 67, 0.42), (36.0, 0.7, 58, 0.40), (36.5, 0.7, 65, 0.45),
    ):  # fmt: skip
        play("piano", beat, length, pitch, loud, place=side(pitch) * 0.6)
    play("piano", 30, 2.4, 77, 0.44, 0.008, 0.3)
    # The figure returns as quiet eighths and hands over to the tiles.
    for i in range(12):
        play("harp short", 31 + i / 2, 0.45, CELL[i % 6] + (12 if i % 2 == 0 else 0), 0.24 + 0.018 * i + random.gauss(0, 0.02), 0.012, -0.4 + 0.07 * i)
    line("cellos", [(31.5, 2.05, 53), (33.5, 1.55, 55), (35.0, 2.1, 57)], 0.7)
    curve("cellos", [(31.4, 0.06), (33.0, 0.24), (34.6, 0.28), (36.0, 0.24), (37.05, 0.12)])
    for a, b, low, middle in ((30.1, 32, 46, (57, 65)), (32, 34, 48, (58, 65)), (34, 35.5, 45, (55, 64)), (35.5, 37.05, 46, (57, 64))):
        play("violas", a, b - a + 0.05, middle, 0.6)
        play("violins 2", a, b - a + 0.05, middle[1] + 4 if middle[1] == 65 else middle[1] + 8, 0.5)
        play("basses", a, b - a + 0.05, low - 12, 0.6)
    curve(("violas", "violins 2"), [(30.2, 0.04), (31.5, 0.08), (34.5, 0.12), (37, 0.08)])
    curve("basses", [(30.2, 0.10), (33, 0.20), (37, 0.22)])


def tiles(at: dict[str, float]) -> None:
    """Eighteen agents: the theme three times, each time higher, on eighteen damped notes. The tick of each agent is exact, the players are not."""
    step = at["tile step"]
    pitches = [k + 12 for k in CELL] + [60, 70, 62, 69, 64, 67] + [k + 24 for k in CELL]
    for i, pitch in enumerate(pitches):
        place, beat = -0.75 + 1.5 * i / 17, at["tile"] + i * step
        # Players: each group of six leans on its first note and eases off, and nobody is exactly on time. Only the tick is.
        loud = 0.62 - 0.045 * (i % 6) + (0.05 if i % 6 == 3 else 0) - 0.05 * (i // 6) + random.gauss(0, 0.025)
        late = 0.002 * (i % 6) + random.gauss(0, 0.007)
        # Short bows carry the run. Plucked strings and a harp only give them an edge.
        play("violas short" if pitch < 67 else "violins short", beat + late, 0.16, pitch, loud + 0.06, 0.006, place * 0.5)
        play("harp short", beat + late, 0.20 + 0.06 * random.random(), pitch, loud - 0.08, 0.004, place)
        if i % 6 != 4:
            play("pizz", beat + late, 0.16, pitch, loud - 0.10, 0.006, place * 0.5)
        play("fx", beat, 0.05, TICK, 0.75, 0)
    for a, b, low, middle, high in ((37, 38.5, 46, (58, 65), 74), (38.5, 40, 45, (60, 65), 72), (40, 41.5, 48, (60, 64), 76), (41.5, 43.4, 45, (57, 64), 0)):
        chord(a, b - a + 0.04, {"basses": low - 12, "cellos": (low, low + 7) if high else low, "violas": middle} | ({"violins 2": high} if high else {}), 0.6)
        play("sub", a, b - a, low - 12 if low > 44 else low, 0.7)
    curve(("basses", "cellos", "violas"), [(37.05, 0.10), (40.5, 0.20), (41.4, 0.32), (41.8, 0.30), (42.5, 0.12), (43.4, 0.0)])
    curve("violins 2", [(37.05, 0.04), (40.5, 0.14), (41.5, 0.30)])
    curve("sub", [(37.05, 0.3), (41.5, 0.56), (43.6, 0.35), (44.2, 0.05)])
    # A struck chord ends the run and dies away by itself.
    play("piano", 41.5, 2.6, (45, 57, 64, 69), 0.40, 0.006, 0.0)
    play("harp", 41.5, 2.6, (57, 69, 76), 0.42, 0.012)
    running("pulse", 41.5, 44.0, -4, (0.42, 0.34), 0.5, (45, 45, 57, 45))
    curve("pulse", [(41.4, 0.12), (43.9, 0.04)], 74)
    curve("pulse", [(41.4, 0.55), (43.9, 0.15), (44.0, 0.0)], 11)
    play("drums", 41.5, 0.2, HEART, 0.56, 0)


def typing(at: dict[str, float], frames: Sequence[int]) -> None:
    """Keys in an almost silent room. The answer comes a moment after Enter, and the orchestra leans into the flight."""
    for i, frame in enumerate(frames):
        play("keys", frame / 20, 0.1, i % 14, (0.52, 0.43, 0.49, 0.41, 0.50, 0.46, 0.42)[i % 7] * (1 if i < 10 else 0.85) + random.uniform(-0.03, 0.03), 0)
    play("keys", at["enter"], 0.1, 14, 1.0, 0)
    play("fx", at["enter"], 0.1, ENTER, 0.87, 0)
    play("lamp", at["enter"] + 0.15, 0.8, (69, 79), 0.45, 0)
    play("sub", at["enter"] + 0.15, 47.99 - at["enter"] - 0.15, 33, 0.9, 0)
    curve("sub", [(at["enter"], 0.34), (47.2, 0.40), (47.9, 0.62), (48.1, 0.62)])
    chord(47.3, 0.69, {"horns left": (57, 64), "trombones": (45, 52), "cellos": (45, 52), "basses": 33, "violas": (60, 64), "violins 2": 67}, 0.7)
    curve(("horns left", "trombones", "cellos", "basses", "violas", "violins 2"), [(47.25, 0.03), (47.6, 0.22), (47.98, 0.66)])
    play("timpani roll", 47.35, 0.64, 45, 0.8, 0)
    curve("timpani roll", [(47.3, 0.05), (47.98, 0.7)])
    play("swells", 48.0, 0.75, CYMBAL, 0.38, 0)


def flight(at: dict[str, float]) -> None:
    """The light crosses the ice. Low strings and drums drive, the theme lies over them in long notes, and from the third bar the
    bass stays on A: the whole flight leans toward a D that does not come."""
    start, stop = at["launch"], at["climb"] - 0.08
    play("fx", start, stop - start, RUSH, 0.74, 0)
    play("fx", start + 0.1, stop - start - 0.1, RACE, 0.82, 0)
    for a, b, low, middle in ((48, 50, 38, (57, 60, 65)), (50, 52, 34, (58, 62, 65)), (52, 54, 33, (57, 60, 64)), (54, stop, 33, (57, 62, 64))):
        end = b - a + (0.04 if b < stop else 0)
        chord(a, end, {"basses": low, "violas": middle[1:]}, 0.8)
        if a >= 52:
            chord(a, end, {"low brass": low, "organ": middle}, 0.8)
        play("sub", a, b - a - 0.03, low, 0.95)
        play("poly", a, b - a, middle, 0.7)
        running("pulse", a, b, low - 45, (0.72, 0.80), cell=(57, 57, 52, 57, 45, 57, 64, 57))
        # Eighths in the basses and cellos. The cellos gallop from the second beat.
        for i in range(round((b - a) * 2)):
            at_beat = a + i / 2
            play(
                "basses short",
                at_beat,
                0.40,
                (low if low > 30 else low + 12),
                (0.86 if i % 4 == 0 else 0.70 if i % 2 == 0 else 0.60) + random.gauss(0, 0.04),
                0.008,
            )
            play("cellos short", at_beat, 0.34, low + 12, (0.92 if i % 4 == 0 else 0.76 if i % 2 == 0 else 0.66) + random.gauss(0, 0.05), 0.008)
            if at_beat >= 49:
                play("cellos short", at_beat + 0.25, 0.16, low + 12, 0.50 + random.gauss(0, 0.06), 0.010)
            if at_beat >= 50 and i % 2:
                play("cellos short", at_beat + 0.375, 0.10, low + 19, 0.62, 0.004)
    # The violas answer between the cellos' eighths.
    for i in range(round((stop - 50) * 2)):
        for late, pitch in ((0.25, 69), (0.375, 65 if i % 4 < 2 else 64)):
            play("violas short", 50 + i / 2 + late, 0.11, pitch, 0.60 + 0.02 * i + 0.08 * (late < 0.3) + random.gauss(0, 0.05), 0.008)
    running("violins short", 52, stop, 12, (0.60, 0.90))
    left, right = ("horns left",), ("horns right",)
    theme((left, right), (48, 50, 52), 0.75, 54.04, 0.82, -12)
    line("trombones", [(50, 2.04, 58), (52, 2.04, 60)], 0.74)
    # The six notes once more, twice as fast each time, and stopped on the fifth.
    for beat, length, pitch, voice in ((54, 0.5, 69, 0), (54.5, 0.5, 79, 1), (55, 0.25, 70, 0), (55.25, 0.25, 77, 1), (55.5, 0.42, 72, 0)):
        play((left if voice == 0 else right)[0], beat, length, pitch - 12, 0.86)
        play("violas", beat, length, pitch - 12, 0.84)
        play("trombones", beat, length, 57 if voice == 0 else 62, 0.80)
    curve(("horns left", "horns right"), [(48.05, 0.56), (50, 0.60), (54, 0.62), (stop, 0.66)])
    curve(("violas", "trombones"), [(48.05, 0.44), (50, 0.50), (54, 0.60), (stop, 0.80)])
    curve(("basses", "low brass"), [(48.05, 0.34), (50, 0.34), (54, 0.40), (stop, 0.60)])
    curve("organ", [(51.9, 0.20), (stop, 0.45)])
    curve("poly", [(47.9, 0.20), (52, 0.32), (stop, 0.66)])
    curve("pulse", [(48, 0.55), (52, 0.66), (stop, 0.92)], 74)
    curve("pulse", [(48, 0.9), (stop - 0.05, 1.0), (stop, 0.0)], 11)
    curve("sub", [(48.2, 0.30), (stop, 0.34), (56.0, 0.0), (59.9, 0.0)])
    # Few strokes at first, more in each bar, and a roll under the last one.
    play("timpani roll", 54, stop - 54, 45, 0.8, 0)
    curve("timpani roll", [(53.9, 0.05), (stop, 0.62)])
    hits(48, [(0, HEART, 0.9), (1.5, HEART, 0.8)], 0.62)
    hits(50, [(0, HEART, 1.0), (0.75, TOM, 0.6), (1.5, HEART, 0.8), (1.75, TOM, 0.7)], 0.70)
    hits(52, [(0, HEART, 1.0), (0.5, TOM, 0.6), (0.75, TOM, 0.7), (1.0, HEART, 1.0), (1.5, TOM, 0.75), (1.625, TOM, 0.6), (1.75, HEART, 0.95)], 0.72)
    hits(54, [(0, HEART, 1.0), (0.25, TOM, 0.6), (0.5, HEART, 0.95), (0.75, TOM, 0.7), (1.0, HEART, 1.0)], 0.74)
    hits(55, [(0.125 * i, HEART if i % 2 == 0 else TOM, 0.55 + 0.07 * i) for i in range(1, 5)], 0.72)
    hits(55.5, [(0.125, HIGH, 0.7), (0.25, TOM, 0.9), (0.375, HEART, 1.05)], 0.74)


def hush(at: dict[str, float]) -> None:
    """Two lamps with the same sound, two notes a third apart, and under each one its own stem filling up. In the last beat both slide to one note."""
    start, join = at["climb"], at["join"]
    play("fx", start, join - start - 0.05, WIND, 0.46, 0)
    for name, pitch, stem in (("left", LEFT[-1], (36, 48, 60)), ("right", RIGHT[-1], (40, 52, 64))):
        play("lamp", at[name], join - at[name] - 0.05, pitch, 0.86 if name == "left" else 0.96, 0)
        play("fx", at[name], 0.6, DOT, 0.60, 0)
        play("vibes bowed", at[name], join - at[name] - 0.9, pitch, 0.7, 0, side(pitch))
        play("crotales", at[name], 1.6, pitch + 12, 0.44, 0, side(pitch))
        play("glass", at[name], join - at[name] - 0.9, pitch, 0.7, 0, side(pitch))
        play("slide", start + (0.3 if name == "left" else 0.9), join - start - (0.35 if name == "left" else 0.95), stem, 0.8, 0)
    line("clarinet", [(at["left"] + 0.3, 2.0, LEFT[-1])], 0.6)
    line("flute", [(at["right"] + 0.45, 0.95, RIGHT[-1])], 0.6)
    curve(("clarinet", "flute"), [(57.2, 0.02), (58.6, 0.10), (59.4, 0.12), (62, 0.1)])
    # The strings come in after the second lamp, almost without sound, and hold both notes until the last moment.
    play("trem", at["right"] + 1.2, join - at["right"] - 1.28, (48, 52, 60, 64, 72, 76), 0.8)
    curve("trem", [(59.1, 0.0), (59.5, 0.04), (59.75, 0.10), (59.92, 0.26)])
    play("timpani roll", 59.3, 0.62, 45, 0.8, 0)
    curve("timpani roll", [(59.2, 0.0), (59.6, 0.08), (59.92, 0.28)])
    curve("lamp", [(0, 0), (59.0, 0), (59.35, 0.12), (59.90, 1.0), (60.5, 1.0), (62, 0), (78.75, 0), (79.2, 0.0)], 12)


def joined(at: dict[str, float]) -> None:
    """The two lamp notes have slid into one, which rings on through the stroke: both voices on D for the first time. Then the
    whole orchestra answers the opening: its theme, in its own rhythm, in D major, and this time with its last note."""
    join = at["join"]
    play("fx", join, 5.0, LOCK, 0.86, 0)
    play("impact", join, 6.0, DROP, 1.0, 0)
    play("fx", join + 0.35, 6.5, SNOW, 0.74, 0)
    play("drums", join, 1, (DEEP, GREAT_GONG), 1.0, 0)
    play("timpani", join + 0.014, 3.0, 38, 1.0, 0)
    play("bells", join, 4.0, 74, 0.85, 0, 0.0)
    play("lamp", join - 0.02, 5.0, (HOME, HOME + 12), 1.0, 0)
    play("glass", join, 4.0, (HOME, HOME + 12), 0.8, 0, 0.0)
    # D, G, B minor, A, and home to D. The harmony waits half a beat, so the stroke is heard first, with the lamps' D.
    for a, b, low, middle, organ in (
        (60, 62, 38, (57, 62, 66), (50, 57, 62, 66)), (62, 64, 31, (59, 62, 67), (43, 55, 59, 67)), (64, 66, 35, (59, 62, 66), (47, 54, 62, 66)), (66, 68, 33, (57, 61, 64), (45, 57, 61, 64)),
    ):  # fmt: skip
        deep, late = low - 12 if low > 36 else low, 0.5 if a == 60 else 0.0
        chord(a, b - a + 0.04, {"pedal": deep, "organ": organ}, 0.9)
        # The low brass strikes each new bass note and lets it fall. The basses keep it up.
        chord(a + late, b - a - 0.25 - late, {"low brass": (deep, deep + 12), "trombones": (low + 12, low + 19)}, 0.95)
        play("basses", a, b - a + 0.04, deep, 0.95, 0.012)
        chord(a + late, b - a - late, {"choir": middle}, 0.85)
        play("sub", a + 2 * late, b - a - 2 * late - 0.04, 26 if a == 60 else low, 0.9)
        if a > 60:
            play("timpani", a, 1.0, {31: 43, 35: 47, 33: 45}[low], 0.80)
            hits(a, [(0, DEEP, 1.0), (1.0, DEEP, 0.7), (1.5, TOM, 0.6), (1.75, TOM, 0.75)], 0.76)
        # Short strings keep moving under the long notes, in groups of six against the bar.
        third, fifth, root = middle[2], middle[0] + 12, middle[1]
        figure = (root, fifth, third, fifth, root + 12, fifth)
        begin = a if a > 60 else 61
        running("violas short", begin, b, 0, (0.46, 0.58), cell=figure)
        running("violins short", begin, b, 0, (0.42, 0.58), cell=figure)
    # The answer: the theme's own rhythm and shape, a short note left and a long note right, now in D major and closing on D.
    tune = ((60, 2.0, 62), (62, 0.75, 57), (62.75, 1.25, 67), (64, 0.75, 59), (64.75, 1.25, 66), (66, 0.75, 61), (66.75, 1.25, 64), (68, 2.4, 62))
    for beat, length, pitch in tune:
        first = max(beat, 60.25)
        play("violins 1", first, length - (first - beat) + 0.03, pitch + 12, 0.96, 0.012)
        # The violins lead in octaves, above everything else. No other section has the tune.
        play("violins high", first, length - (first - beat) + 0.03, pitch + 24, 0.90, 0.012)
        # The opening's piano and the bells mark each note at the pitch it had there.
        play("piano", beat, length, (pitch + 12, pitch), 0.86, 0.004, 0.0)
        if beat > 60:
            play("bells", beat, length + 0.4, pitch + 12, 0.62, 0, side(pitch) * 0.6)
    # The horns leave the tune alone and answer in its long notes.
    for beat, length, pitch in (
        (61.0, 0.5, 57), (61.5, 0.55, 62), (63.25, 0.25, 59), (63.5, 0.55, 62), (65.25, 0.25, 59), (65.5, 0.55, 66), (67.25, 0.25, 57), (67.5, 0.55, 61), (68.05, 1.6, 57),
    ):  # fmt: skip
        play("horns left", beat, length, pitch, 0.95, 0.012)
        if beat > 65:
            play("trumpets", beat, length, pitch, 0.90, 0.012)
        play("horns right", beat, length, pitch - 5 if pitch in (62, 57) else pitch - 4 if pitch == 66 else pitch - 3, 0.90, 0.012)
    for beat, length, pitch in ((60.25, 1.8, 57), (62, 2.04, 55), (64, 2.04, 54), (66, 2.04, 57), (68, 2.4, 50)):
        play("cellos", beat, length, pitch, 0.9, 0.012)
    curve(
        ("horns left", "horns right"),
        [(60.95, 0.80), (61.8, 0.96), (63.2, 0.84), (63.8, 1.0), (65.2, 0.84), (65.8, 1.0), (67.2, 0.88), (68, 0.96), (68.6, 0.40), (69.8, 0.02)],
    )
    curve("trumpets", [(65.2, 0.80), (65.8, 1.0), (67.2, 0.84), (68, 0.92), (68.6, 0.40), (69.7, 0.02)])
    curve(
        ("violins 1", "violins high"),
        [
            (60.2, 0.66),
            (61.6, 1.0),
            (62, 0.80),
            (62.75, 0.96),
            (63.9, 0.82),
            (64, 0.82),
            (64.75, 1.0),
            (65.9, 0.84),
            (66.75, 1.0),
            (68, 0.94),
            (68.7, 0.46),
            (69.8, 0.02),
        ],
    )
    curve("cellos", [(60.2, 0.60), (62, 0.78), (64, 0.70), (67.9, 0.86), (68.7, 0.44)])
    curve("trombones", [(60.4, 0.90), (61.9, 0.70), (62, 1.0), (63.6, 0.62), (64, 0.70), (65.9, 0.96), (66, 1.0), (67, 0.76), (67.9, 0.86), (68, 0.5)])
    curve("low brass", [(60.4, 0.90), (61.9, 0.60), (62, 0.95), (63.6, 0.50), (64, 0.60), (65.9, 0.90), (66, 1.0), (67, 0.64), (68, 0.76)])
    curve("basses", [(59.98, 0.80), (61.5, 0.86), (67.9, 0.92), (68.6, 0.40)])
    curve("choir", [(60.4, 0.20), (61.8, 0.38), (64, 0.34), (67.9, 0.60), (68.0, 0.5)])
    curve("organ", [(59.98, 0.34), (61.5, 0.40), (64, 0.40), (67.9, 0.66), (68.2, 0.50)])
    curve("pedal", [(59.98, 0.80), (61.5, 0.80), (67.9, 0.85), (68.2, 0.50)])
    curve("sub", [(60.9, 0.8), (61.4, 1.0), (68, 1.0), (68.4, 0.40)])


def night(at: dict[str, float]) -> None:
    """The sky opens and the weight goes: wide strings, voices and glass, with the theme far apart. Then the last chord, and two notes
    that become one."""
    logo = at["logo"]
    play("fx", 68, 14.6, WIND, 0.50, 0)
    play("timpani", 68, 1.4, 38, 0.56, 0)
    for a, b, low, inner, upper in (
        (68, 70, 38, (57, 62), (66, 69)), (70, 72, 41, (57, 60), (67, 72)), (72, 74, 46, (58, 62), (65, 69)), (74, 75.8, 45, (57, 62), (64, 69)),
    ):  # fmt: skip
        length = b - a + 0.06
        chord(a, length, {"cellos": (low, low + 7), "violas": inner, "choir": (*inner, *upper)}, 0.75)
        # The ground goes away under the middle of it.
        if a in (68, 74):
            chord(a, length, {"basses": low - 12, "pedal": low - 12, "sub": low - 12 if low > 41 else low}, 0.8)
        play("poly", a, b - a, (*inner, upper[0]), 0.7)
        # The organ's upper stops move in triplets.
        tones = (*inner, *upper, inner[1] + 12, upper[0])
        for i in range(round((b - a) * 3)):
            play("organ soft", a + i / 3, 0.36, tones[i % 6] + 12, 0.36)
    line("violins 2", [(68, 2.04, 69), (70, 2.04, (72, 79)), (72, 2.04, (74, 77)), (74, 1.84, (69, 76))], 0.8)
    line("violins high", [(70.5, 1.54, (84, 91)), (72, 2.04, (82, 89)), (74, 1.84, (81, 88))], 0.8)
    theme((("clarinet",), ("flute",)), (70.5, 72.5, 74.0), 0.75, 75.9, 0.76, 0)
    curve("clarinet", [(70.4, 0.30), (71.6, 0.56), (72.4, 0.42), (73.4, 0.48), (75.0, 0.34), (75.9, 0.12)])
    curve("flute", [(71.2, 0.30), (72.2, 0.60), (73.2, 0.44), (74.0, 0.48), (75.2, 0.34), (75.9, 0.12)])
    line("violins 1", [(68, 2.54, 74), (70.5, 2.04, 72), (72.5, 1.54, 74), (74, 1.9, 69)], 0.7)
    for beat, pitch in ((70.5, 81), (71.25, 91), (72.5, 82), (73.25, 89), (74.0, 84), (74.75, 88)):
        play("crotales", beat, 2.0, pitch if pitch > 83 else pitch + 12, 0.45, place=side(pitch))
        play("harp", beat, 2.0, pitch, 0.5)
        play("piano", beat, 2.0, pitch - 12, 0.46, 0.012, side(pitch))
    strings = ("violins 2", "violas", "cellos", "basses")
    curve(strings, [(68.7, 0.34), (70, 0.16), (72.6, 0.14), (74.6, 0.10), (75.8, 0.06)])
    curve("violins 1", [(68.7, 0.50), (70.2, 0.30), (72, 0.22), (74, 0.16), (75.9, 0.06)])
    curve("violins high", [(68.4, 0.05), (70, 0.18), (72, 0.18), (74, 0.15), (75.8, 0.05)])
    curve("choir", [(68.1, 0.50), (70, 0.30), (73.5, 0.20), (75.8, 0.10)])
    curve(("pedal", "organ soft"), [(68.3, 0.55), (72, 0.50), (75.8, 0.40)])
    curve("poly", [(68.1, 0.35), (72, 0.42), (75.8, 0.25)])
    curve("sub", [(68.5, 0.55), (72, 0.55), (75.7, 0.35)])

    play("drums", logo, 1, HEART, 0.70, 0)
    play("timpani", logo, 2.5, 38, 0.34, 0)
    play("bells", logo, 4.0, (62, 74), 0.44, 0)
    play("piano", logo, 5.4, (38, 50, 62, 74), 0.54, 0, 0.0)
    # Everyone holds it to the same moment, one long diminuendo, and the hall finishes it.
    last = {"horns left": 62, "horns right": 57, "organ": (50, 57, 62, 66, 69, 74), "pedal": (26, 38), "choir": (50, 57, 62, 66, 74), "basses": (26, 38), "sub": 26,
            "cellos": (50, 57), "violas": (57, 62), "violins 2": (66, 69), "violins 1": (74, 78), "violins high": 81}  # fmt: skip
    chord(logo, 5.4, last, 0.9)
    for name in last:
        top = 0.22 if name.startswith("horns") else 0.46
        curve(name, [(logo - 0.05, top), (logo + 2.2, top * 0.62), (logo + 5.4, 0.04)])
    # Left, right, one.
    for beat, pitch, loud in ((78.5, 72, 0.50), (79.0, 76, 0.52), (79.75, 74, 0.60)):
        play("lamp", beat, 1.6 if pitch == 74 else 0.72, pitch, loud, 0)
        play("piano", beat, 81.4 - beat, pitch, loud * 0.75, 0, side(pitch))
    line("clarinet", [(78.5, 1.27, 72), (79.75, 1.65, 74)], 0.7)
    line("flute", [(79.0, 0.77, 76), (79.75, 1.65, 74)], 0.7)
    curve(("clarinet", "flute"), [(78.4, 0.10), (79.6, 0.34), (80.2, 0.38), (81.4, 0.04)])
    play("piano", 79.75, 1.65, (62, 50), 0.36, 0, 0.0)
    play("crotales", 79.75, 2.6, 98, 0.30, 0, 0.0)


def main() -> None:
    timeline = json.loads(Path(sys.argv[1]).read_text())
    per_beat = timeline["fps"] * 60 / timeline["bpm"]
    at = {name: frames[0] / per_beat for name, frames in timeline["shots"].items()} | {
        name: value / per_beat for name, value in timeline["marks"].items() if isinstance(value, int)
    }
    at |= {"wake": at["lit"], "tile step": timeline["marks"]["tile_step"] / per_beat, "end": timeline["frames"] / per_beat}
    ice(at)
    approach(at)
    power(at)
    room(at)
    tiles(at)
    typing(at, timeline["marks"]["keys"])
    flight(at)
    hush(at)
    joined(at)
    night(at)
    file = mido.MidiFile(ticks_per_beat=PPQ)
    lead = mido.MidiTrack(
        [
            mido.MetaMessage("track_name", name="TiinyOS on Linux"),
            mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(timeline["bpm"])),
            mido.MetaMessage("time_signature", numerator=4, denominator=4),
        ]
    )
    lead.append(mido.MetaMessage("end_of_track", time=round(at["end"] * PPQ)))
    file.tracks.append(lead)
    for name, events in tracks.items():
        track = mido.MidiTrack([mido.MetaMessage("track_name", name=name)])
        now = 0
        for beat, _, message in sorted(events, key=lambda e: (round(e[0] * PPQ), e[1])):
            tick = round(beat * PPQ)
            track.append(message.copy(time=tick - now))
            now = tick
        file.tracks.append(track)
    file.save(sys.argv[2])
    print(f"{len(tracks)} tracks, {sum(m.type == 'note_on' for t in file.tracks for m in t)} notes, {file.length:.1f} s")


if __name__ == "__main__":
    main()
