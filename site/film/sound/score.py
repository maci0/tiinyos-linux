# /// script
# requires-python = ">=3.12"
# dependencies = ["mido"]
# ///
"""Write the film's score as a MIDI file: score.py OUT.mid PEAKS.json

90 beats a minute at 24 frames a second puts a beat on every 16th frame, so beat 23 is the plug seating (frame 368) and
beat 40 is the bar joining (frame 640). The theme is two short notes and a long one: the two dots, then the bar.
D minor until the light arrives, D major from beat 40.
"""

import json
import random
import sys
from collections import defaultdict
from collections.abc import Iterable, Sequence
from itertools import pairwise
from pathlib import Path

import mido

PPQ, BPM = 480, 90
END = 82.0
CLICK, LIT, HERO, FLIGHT, SWELL, MERGE, DESK, AGENTS, TYPING, ENTER, NIGHT, FINAL = 23, 24, 28, 32, 38, 40, 48, 56, 64, 66, 68, 76
DEEP, STICKS, TOM, TOM_HIGH, BASS, SNARE, ANVIL, CRASH, SWELL_LONG, SWELL_SHORT, GONG, BASS_ROLL = 36, 37, 38, 39, 40, 43, 45, 47, 48, 49, 50, 51
FX = {"boom": 60, "riser": 61, "whoosh": 62, "wind": 63, "plug": 64, "scrape": 65, "key": 66, "ignite": 67}

# Pitch classes with the bass first.
CHORDS = {
    "Dm": (2, 5, 9),
    "Bb": (10, 2, 5),
    "C": (0, 4, 7),
    "Gm": (7, 10, 2),
    "A": (9, 1, 4),
    "A7": (9, 1, 4, 7),
    "F": (5, 9, 0),
    "D": (2, 6, 9),
    "A/C#": (1, 4, 9),
    "Bm": (11, 2, 6),
    "G": (7, 11, 2),
    "D/F#": (6, 9, 2),
    "D/A": (9, 2, 6),
    "Asus": (9, 2, 4),
}

random.seed(90)
tracks: dict[str, list[tuple[float, int, mido.Message]]] = defaultdict(list)


def play(track: str, beat: float, length: float, pitch: int | Iterable[int], loud: float, loose: float = 0.010) -> None:
    """One note or chord. `loud` is 0 to 1 and `loose` is the timing spread in beats."""
    for key in (pitch,) if isinstance(pitch, int) else pitch:
        start = max(beat + random.gauss(0, loose) * (beat > 0), 0)
        velocity = min(max(round(127 * loud + random.gauss(0, 3)), 1), 127)
        tracks[track].append((start, 1, mido.Message("note_on", note=key, velocity=velocity)))
        tracks[track].append((beat + length, 0, mido.Message("note_off", note=key)))


def swell(track: str, points: Sequence[tuple[float, float]]) -> None:
    """Expression (CC 11) through (beat, level) points."""
    for (a, x), (b, y) in pairwise(points):
        steps = max(int((b - a) * 8), 1)
        for i in range(steps):
            level = x + (y - x) * i / steps
            tracks[track].append((a + (b - a) * i / steps, 2, mido.Message("control_change", control=11, value=round(127 * level))))
    beat, level = points[-1]
    tracks[track].append((beat, 2, mido.Message("control_change", control=11, value=round(127 * level))))


def near(chord: str, low: int, count: int) -> list[int]:
    """`count` chord tones from `low` upward."""
    return [k for k in range(low, 109) if k % 12 in CHORDS[chord]][:count]


def climb(chord: str, low: int, count: int) -> list[int]:
    """A run that takes four chord tones up and two back."""
    tones = near(chord, low, 12)
    return [tones[i - i // 4 * 2] for i in range(count)]


def root(chord: str, low: int) -> int:
    return next(k for k in range(low, low + 12) if k % 12 == CHORDS[chord][0])


def ostinato(
    track: str, chord: str, start: float, end: float, low: int, loud: tuple[float, float], step: float = 0.25, shape: Sequence[int] = (0, 2, 1, 2, 3, 2, 1, 2)
) -> None:
    tones = near(chord, low, 5)
    count = round((end - start) / step)
    for i in range(count):
        beat = start + i * step
        accent = 0.14 if i % 4 == 0 else 0.05 if i % 2 == 0 else 0
        play(track, beat, step * 0.8, tones[shape[i % len(shape)]], loud[0] + (loud[1] - loud[0]) * i / count + accent, 0.006)


def drums(start: float, end: float, loud: float, dense: bool) -> None:
    """Two-beat cells for the big drums."""
    cell = [(0, DEEP, 1.0), (0, BASS, 0.95), (0.75, TOM, 0.72), (1.0, STICKS, 0.85), (1.5, TOM, 0.78), (1.75, TOM_HIGH, 0.66)]
    if dense:
        cell += [(0.25, TOM, 0.48), (0.5, STICKS, 0.7), (1.25, TOM_HIGH, 0.55), (1.5, DEEP, 0.8)]
    beat = start
    while beat < end - 0.01:
        for at, key, level in cell:
            if beat + at < end - 0.01:
                play("drums", beat + at, 0.2, key, loud * level, 0.006)
        beat += 2


def roll(start: float, end: float, key: int, loud: tuple[float, float], step: float = 0.125) -> None:
    count = round((end - start) / step)
    for i in range(count):
        t = i / count
        play("drums", start + i * step, step, key, loud[0] + (loud[1] - loud[0]) * t**1.5 + (0.05 if i % 2 == 0 else 0), 0.004)


def pad(chord: str, start: float, end: float, loud: float, choir: bool = False) -> None:
    """Sustained strings, and voices when asked."""
    length = end - start
    play("basses", start, length, root(chord, 28), loud)
    play("cellos", start, length, [root(chord, 38), root(chord, 38) + 7], loud)
    play("violas", start, length, near(chord, 55, 2), loud)
    play("violins", start, length, near(chord, 66, 3), loud)
    if choir:
        play("choir", start, length + 0.1, [root(chord, 43), *near(chord, 55, 2), *near(chord, 64, 3)], loud)


def brass(chord: str, start: float, end: float, loud: float, organ: bool = False) -> None:
    length = end - start - 0.06
    play("tuba", start, length, root(chord, 31), loud)
    play("trombones", start, length, [root(chord, 43), *near(chord, 50, 2)], loud)
    if organ:
        play("organ pedal", start, length, root(chord, 26), loud)
        play("organ", start, length, near(chord, 50, 5), loud * 0.9)


def theme(notes: Sequence[tuple[float, float, int]], voices: Sequence[tuple[str, int, float]]) -> None:
    for beat, length, pitch in notes:
        for voice, shift, loud in voices:
            accent = 0.06 if length >= 1 else 0
            play(voice, beat, length * 0.96, pitch + shift, loud + accent, 0.008)


def opening(peaks: dict[str, float]) -> None:
    """The opening: a drone, quiet voices and the theme on one horn."""
    play("fx", 0, 1, FX["wind"], 0.34, 0)
    play("sub", 0, 8.2, 26, 0.6)
    play("sub", 8, 6.2, 31, 0.45)
    swell("sub", [(0, 0.3), (4, 0.9), (13, 0.7), (14, 0.5), (22, 1.0)])
    play("basses", 0.1, 7.9, 38, 0.40)
    play("cellos", 0.1, 7.9, [38, 45], 0.38)
    swell("choir", [(0, 0.05), (3, 0.62), (5, 0.55), (7.5, 0.75), (10, 0.45), (13.5, 0.6), (14, 0.3), (23, 0.9), (23.1, 1.0)])
    play("choir", 0.2, 3.9, [50, 57, 62, 65], 0.55)
    play("choir", 4, 4.0, [46, 58, 62, 65], 0.58)
    play("choir", 8, 4.0, [43, 55, 62, 70], 0.48)
    play("choir", 12, 2.1, [45, 57, 61, 64], 0.48)
    swell("violins trem", [(0, 0.2), (4, 0.7), (8, 0.45), (12, 0.6), (14, 0.4), (20, 0.5), (23, 1.0), (38, 0.5), (40, 1.0)])
    play("violins trem", 0.5, 7.4, [74, 81], 0.30)
    play("violins trem", 8, 4, [74, 79], 0.26)
    play("violins trem", 12, 2, [73, 76], 0.26)
    theme([(3, 0.5, 62), (3.5, 0.5, 62), (4, 2.8, 65), (7, 0.5, 65), (7.5, 0.5, 65), (8, 2.6, 70), (11, 1, 69)], [("horns", 0, 0.42)])
    # The crystal falls to its landing on beat 12.
    for i, key in enumerate((98, 93, 91, 86, 94, 91, 86, 82, 86, 81, 79, 76)):
        play("harp", 9 + i * 0.25, 1.5, key - 12, 0.30 + 0.015 * i)
        if i % 3 == 0:
            play("glock", 9 + i * 0.25, 1.5, key, 0.30)
    play("glock", 12, 3, [93, 97], 0.62, 0)
    play("harp", 12, 3, [57, 69, 81], 0.55, 0.003)
    play("fx", 12, 1, FX["boom"], 0.30, 0)


def approach(peaks: dict[str, float]) -> None:
    """The plug moves in: running strings that get louder and stop on the click."""
    for chord, a, b, loud in (("Dm", 14, 16, (0.22, 0.30)), ("Bb", 16, 18, (0.30, 0.40)), ("C", 18, 20, (0.40, 0.50)), ("A", 20, 22.95, (0.50, 0.86))):
        ostinato("violas spic", chord, a, b, 57, loud)
        ostinato("cellos spic", chord, a, b, 45, loud, 0.5, (0, 0, 2, 0))
        if a >= 16:
            ostinato("violins spic", chord, a, b, 69, (loud[0] - 0.05, loud[1] - 0.02))
        play("basses", a, b - a, root(chord, 28), loud[1])
        play("choir", a, b - a, near(chord, 57, 4), loud[1])
    for i in range(12):
        beat = 14 + i * 0.75
        play("drums", beat, 0.2, DEEP if i % 2 == 0 else BASS, 0.30 + 0.045 * i)
    roll(20, 22.95, SNARE, (0.10, 0.80))
    roll(21.5, 22.95, TOM, (0.35, 0.85), 0.25)
    theme([(15, 0.5, 62), (15.5, 0.5, 62), (16, 1.9, 65), (18, 1.9, 67), (20, 2.9, 69)], [("horns", 0, 0.52)])
    swell("horns", [(0, 0.9), (20, 0.8), (22.9, 1.0), (30, 1.0)])
    play("trombones", 20, 2.9, [45, 52, 57], 0.60)
    swell("trombones", [(0, 0.9), (19.9, 0.35), (22.9, 1.0), (24, 1.0)])
    play("violins trem", 20, 2.92, [76, 81, 85], 0.70)
    play("fx", 19, 1, FX["riser"], 0.72, 0)
    play("drums", CLICK - peaks["49"] * BPM / 60, 1, SWELL_SHORT, 0.62, 0)
    play("fx", 22.72, 1, FX["scrape"], 0.40, 0)
    play("fx", CLICK, 1, FX["plug"], 1.0, 0)


def light() -> None:
    """The button lights: the theme in low horns and trombones."""
    play("fx", LIT, 1, FX["boom"], 1.0, 0)
    play("fx", LIT, 1, FX["ignite"], 0.8, 0)
    play("drums", LIT, 1, [DEEP, BASS, CRASH, GONG], 0.90, 0)
    pad("Dm", 24, 28, 0.62, True)
    brass("Dm", 24, 26.5, 0.88)
    swell("trombones", [(24, 1.0), (24.6, 0.62), (27, 0.7), (28, 1.0)])
    play("organ pedal", 24, 3.9, 26, 0.75)
    run = climb("Dm", 62, 14)
    for i in range(14):
        play("harp", 24.5 + i * 0.25, 1.2, run[i], 0.42 + 0.02 * i)
        play("glock", 24.5 + i * 0.25, 1.0, run[i] + 12 if run[i] + 12 < 108 else run[i], 0.22 + 0.02 * i)
    ostinato("cellos spic", "Dm", 25, 28, 45, (0.42, 0.62), 0.25, (0, 0, 2, 0))
    ostinato("violas spic", "Dm", 26, 28, 57, (0.42, 0.62))
    roll(27, 28, TOM, (0.30, 0.75), 0.25)
    notes = [
        (27, 0.5, 62),
        (27.5, 0.5, 62),
        (28, 1.5, 65),
        (29.5, 0.5, 67),
        (30, 1.0, 67),
        (31, 0.5, 64),
        (31.5, 0.5, 64),
        (32, 1.5, 69),
        (33.5, 0.5, 67),
        (34, 1.0, 65),
        (35, 0.5, 70),
        (35.5, 0.5, 70),
        (36, 1.0, 74),
        (37, 1.0, 73),
        (38, 0.95, 76),
    ]
    theme(notes, [("horns", 0, 0.82), ("trombones", -12, 0.70)])
    theme(notes[7:], [("trumpets", 0, 0.70), ("violins", 12, 0.72)])
    for chord, a, b, loud in (
        ("Bb", 28, 30, 0.62),
        ("C", 30, 32, 0.66),
        ("Dm", 32, 34, 0.74),
        ("Bb", 34, 36, 0.78),
        ("Gm", 36, 37, 0.82),
        ("A", 37, 38, 0.86),
        ("A7", 38, 39.95, 0.80),
    ):
        ostinato("violins spic", chord, a, b, 69, (loud, loud + 0.05))
        ostinato("violas spic", chord, a, b, 57, (loud, loud + 0.05))
        ostinato("cellos spic", chord, a, b, 45, (loud, loud + 0.05), 0.25, (0, 0, 2, 0))
        ostinato("basses spic", chord, a, b, 33, (loud, loud + 0.05), 0.5, (0,))
        play("basses", a, b - a, root(chord, 28), loud)
        play("tuba", a, (b - a) * 0.95, root(chord, 31), loud)
        play("choir", a, b - a, near(chord, 57, 4), loud)
    drums(28, 32, 0.80, False)
    drums(32, 38, 0.92, True)
    play("drums", 28, 1, CRASH, 0.72, 0)
    play("drums", 32, 1, [CRASH, ANVIL], 0.85, 0)
    play("fx", 28, 1, FX["boom"], 0.62, 0)
    play("fx", 32, 1, FX["boom"], 0.70, 0)
    play("fx", 32.4, 1, FX["whoosh"], 0.70, 0)


def arrival(peaks: dict[str, float]) -> None:
    """Two beats held on the dominant, two pickup notes for the two dots, then D major."""
    roll(38, 39.95, SNARE, (0.25, 0.95))
    roll(38, 39.95, TOM, (0.40, 0.95), 0.25)
    play("fx", 36, 1, FX["riser"], 0.85, 0)
    play("drums", MERGE - peaks["48"] * BPM / 60, 1, SWELL_LONG, 0.95, 0)
    play("violins trem", 38, 1.95, [76, 81, 85, 88], 0.85)
    play("timpani", 38, 1.9, 45, 0.75)
    opening_notes = [
        (39, 0.48, 69),
        (39.5, 0.48, 69),
        (40, 1.5, 74),
        (41.5, 0.5, 76),
        (42, 1.0, 76),
        (43, 0.5, 69),
        (43.5, 0.5, 69),
        (44, 1.5, 78),
        (45.5, 0.5, 76),
        (46, 1.0, 74),
        (47, 0.5, 74),
        (47.5, 0.5, 74),
    ]
    theme(opening_notes, [("trumpets", 0, 0.92), ("horns", -12, 0.95), ("violins", 12, 0.92), ("choir high", 0, 0.88)])
    for chord, a, b in (("D", 40, 42), ("A/C#", 42, 44), ("Bm", 44, 46), ("G", 46, 48)):
        pad(chord, a, b, 0.90, True)
        brass(chord, a, b, 0.92, True)
        ostinato("violas spic", chord, a, b, 57, (0.84, 0.88))
        ostinato("cellos spic", chord, a, b, 45, (0.86, 0.90), 0.25, (0, 0, 2, 0))
        play("timpani", a, 1, root(chord, 38), 0.95, 0.004)
        play("timpani", a + 1.5, 0.4, root(chord, 38), 0.75, 0.004)
    drums(40, 48, 1.0, True)
    play("drums", 40, 1, [CRASH, GONG, ANVIL], 1.0, 0)
    play("drums", 44, 1, [CRASH, ANVIL], 0.85, 0)
    play("fx", 40, 1, FX["boom"], 1.0, 0)
    play("fx", 44, 1, FX["boom"], 0.6, 0)
    play("bells", 40, 4, [62, 74], 0.95, 0)
    play("bells", 44, 4, [59, 71], 0.8, 0)
    roll(47, 48, TOM, (0.5, 0.9), 0.25)


def desk() -> None:
    """The second half of the theme in violins and horns, with light drums."""
    notes = [(48, 1.5, 81), (49.5, 0.5, 79), (50, 1.5, 83), (51.5, 0.5, 81), (52, 1.0, 78), (53, 0.5, 78), (53.5, 0.5, 78), (54, 1.95, 76)]
    theme(notes, [("violins", 0, 0.72), ("horns", -12, 0.70)])
    for chord, a, b in (("D/F#", 48, 50), ("G", 50, 52), ("Bm", 52, 54), ("A", 54, 56)):
        play("basses", a, b - a, root(chord, 28), 0.62)
        play("cellos", a, b - a, [root(chord, 38), root(chord, 38) + 7], 0.60)
        play("violas", a, b - a, near(chord, 57, 3), 0.58)
        play("choir", a, b - a, near(chord, 57, 4), 0.55)
        ostinato("violas spic", chord, a, b, 62, (0.50, 0.52))
        ostinato("cellos spic", chord, a, b, 45, (0.52, 0.55), 0.5, (0, 2))
        for i, key in enumerate(near(chord, 62, 8)):
            play("harp", a + i * 0.25, 1.2, key, 0.44)
    drums(48, 56, 0.56, False)
    play("drums", 48, 1, CRASH, 0.70, 0)
    play("fx", 48, 1, FX["boom"], 0.5, 0)
    swell("choir", [(23.2, 1.0), (47.9, 1.0), (48.2, 0.75), (56, 0.6), (63.9, 1.0), (64, 0.5), (67.9, 0.9), (68, 1.0)])


def tiles() -> None:
    """Eighteen agents light on eighteen sixteenth notes, each a step higher."""
    ladder = [62, 65, 67, 70, 72, 74, 77, 79, 76, 79, 81, 84, 86, 88, 86, 89, 91, 93]
    for i, key in enumerate(ladder):
        beat = AGENTS + i * 0.25
        play("glock", beat, 1.4, key + 12 if key < 94 else key, 0.55 + 0.018 * i, 0)
        play("marimba", beat, 0.5, key, 0.62 + 0.015 * i, 0)
        play("violins spic", beat, 0.2, key, 0.55 + 0.02 * i, 0.004)
        play("drums", beat, 0.2, TOM_HIGH if i % 2 else TOM, 0.30 + 0.022 * i, 0.003)
    for chord, a, b, loud in (("Bb", 56, 58, 0.55), ("C", 58, 60.5, 0.64), ("Dm", 60.5, 62, 0.74), ("C", 62, 63.9, 0.82)):
        ostinato("cellos spic", chord, a, b, 45, (loud, loud + 0.06), 0.25, (0, 0, 2, 0))
        ostinato("violas spic", chord, a, b, 57, (loud, loud + 0.06))
        brass(chord, a, b, loud)
        play("horns", a, b - a, near(chord, 60, 3), loud)
        play("choir", a, b - a, near(chord, 57, 4), loud)
        play("basses", a, b - a, root(chord, 28), loud)
    drums(60.5, 63.5, 0.80, True)
    play("drums", 60.5, 1, CRASH, 0.72, 0)
    play("fx", 60.5, 1, FX["boom"], 0.6, 0)
    theme([(60.5, 1.4, 86), (62, 1.8, 88)], [("violins", 0, 0.78)])


def status() -> None:
    """Almost no music under the typing. The orchestra comes back on Enter."""
    play("drums", 64, 1, [DEEP, BASS], 0.60, 0)
    play("sub", 64, 4, 26, 0.8)
    swell("sub", [(63.9, 0.9), (82, 0.9)])
    play("basses", 64, 2, 38, 0.36)
    play("violins trem", 64, 2, [74, 81], 0.24)
    swell("violins trem", [(40.1, 0.9), (63.9, 0.5), (66, 0.7), (68, 1.0)])
    for i in range(14):
        play("fx", TYPING + (2 + 2 * i) / 16, 0.1, FX["key"], 0.42 + 0.12 * random.random(), 0.004)
    play("fx", ENTER, 0.1, FX["key"], 0.85, 0)
    play("fx", ENTER, 1, FX["boom"], 0.7, 0)
    play("drums", ENTER, 1, [DEEP, BASS], 0.82, 0)
    play("glock", ENTER, 2, [86, 93], 0.55, 0)
    pad("Gm", 66, 67, 0.55, True)
    pad("A", 67, 67.95, 0.72, True)
    brass("A", 67, 67.95, 0.78)
    roll(67, 67.95, SNARE, (0.25, 0.9))
    roll(67, 67.95, TOM, (0.45, 0.95), 0.25)


def finale(peaks: dict[str, float]) -> None:
    """D, B flat, C, A, D: the theme again, ending in D major."""
    notes = [
        (67, 0.48, 69),
        (67.5, 0.48, 69),
        (68, 1.5, 74),
        (69.5, 0.5, 76),
        (70, 1.0, 77),
        (71, 0.5, 77),
        (71.5, 0.5, 77),
        (72, 1.5, 79),
        (73.5, 0.5, 81),
        (74, 1.0, 81),
        (75, 0.5, 81),
        (75.5, 0.5, 81),
        (76, 5.2, 86),
    ]
    theme(notes, [("violins", 0, 0.98), ("trumpets", 0, 0.92), ("horns", -12, 0.98), ("choir high", 0, 0.92)])
    for chord, a, b in (("D", 68, 70), ("Bb", 70, 72), ("C", 72, 74), ("Asus", 74, 75), ("A", 75, 75.96)):
        pad(chord, a, b, 0.94, True)
        brass(chord, a, b, 0.96, True)
        ostinato("violas spic", chord, a, b, 57, (0.88, 0.92))
        ostinato("cellos spic", chord, a, b, 45, (0.88, 0.92), 0.25, (0, 0, 2, 0))
        play("timpani", a, 1, root(chord, 38), 0.95, 0.004)
        if b - a > 1.5:
            play("timpani", a + 1.5, 0.4, root(chord, 38), 0.75, 0.004)
    drums(68, 75, 1.0, True)
    roll(75, 75.95, TOM, (0.6, 1.0), 0.125)
    roll(75, 75.95, SNARE, (0.4, 1.0))
    for beat, keys in ((68, (62, 74)), (70, (58, 70)), (72, (60, 72)), (74, (57, 69)), (76, (62, 74, 78))):
        play("bells", beat, 4, keys, 0.92, 0)
        play("fx", beat, 1, FX["boom"], 0.72, 0)
    for beat in (68, 72, 76):
        play("drums", beat, 1, [CRASH, ANVIL], 0.95, 0)
    play("drums", 68, 1, GONG, 0.9, 0)
    play("drums", FINAL - peaks["48"] * BPM / 60, 1, SWELL_LONG, 0.95, 0)
    play("drums", 76, 1, [DEEP, BASS, GONG], 1.0, 0)
    play("fx", 76, 1, FX["boom"], 1.0, 0)
    pad("D", 76, 80.6, 0.92, True)
    brass("D", 76, 80.3, 0.94, True)
    play("timpani", 76, 1, 38, 1.0, 0)
    for i, key in enumerate(climb("D", 62, 14)):
        play("harp", 76.5 + i * 0.125, 2.5, key, 0.6)
        play("glock", 76.5 + i * 0.125, 2.0, key + 12 if key + 12 <= 105 else key, 0.42)
    for voice in ("violins", "horns", "trumpets", "choir high", "choir", "trombones", "organ"):
        swell(voice, [(67.0, 1.0), (76, 1.0), (77.2, 0.72), (79, 0.95), (80.6, 0.6)])


def main() -> None:
    peaks = json.loads(Path(sys.argv[2]).read_text())
    opening(peaks)
    approach(peaks)
    light()
    arrival(peaks)
    desk()
    tiles()
    status()
    finale(peaks)
    file = mido.MidiFile(ticks_per_beat=PPQ)
    lead = mido.MidiTrack(
        [
            mido.MetaMessage("track_name", name="TiinyOS for Linux"),
            mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(BPM)),
            mido.MetaMessage("time_signature", numerator=4, denominator=4),
        ]
    )
    lead.append(mido.MetaMessage("end_of_track", time=round(END * PPQ)))
    file.tracks.append(lead)
    for name, events in tracks.items():
        track = mido.MidiTrack([mido.MetaMessage("track_name", name=name)])
        now = 0
        for beat, _, message in sorted(events, key=lambda e: (round(e[0] * PPQ), e[1])):
            tick = round(beat * PPQ)
            track.append(message.copy(time=tick - now))
            now = tick
        file.tracks.append(track)
    file.save(sys.argv[1])
    print(f"{len(tracks)} tracks, {sum(m.type == 'note_on' for t in file.tracks for m in t)} notes, {file.length:.1f} s")


main()
