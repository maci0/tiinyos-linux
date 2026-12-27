# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy", "scipy", "soundfile"]
# ///
"""Measure the recordings the score is played with: library.py AUDIO_DIR

Writes AUDIO_DIR/index.json: for every instrument, each recording's pitch in fractions of a semitone, its first sound,
where its steady part ends and how loud it is. sections.py tunes and levels every note from these numbers.
"""

import json
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import soundfile
from numpy.typing import NDArray
from scipy.ndimage import maximum_filter1d, uniform_filter1d

Sound = NDArray[np.float64]
PITCH = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
NAME = re.compile(r"(?:^|[_.])([A-Ga-g])([#b]?)(-?\d)(?=[_.])")
LAYER = re.compile(r"_vl?(\d+)")
MARKS = ("pp", "p", "mp", "mf", "f", "ff", "fff")

STRINGS, BRASS, ORGAN = "vsco2/Strings", "vsco2/Brass", "vcsl/Aerophones/Edge-blown Aerophones/Pipe Organ"
STRUCK, SKIN = "vcsl/Idiophones/Struck Idiophones", "vcsl/Membranophones/Struck Membranophones"
GIANT = "vsco2/VSCO 1 Percussion/drums/other/ethnic/giant"
PITCHED = {
    "violins": f"{STRINGS}/Violin Section/susVib/*.wav",
    "violins trem": f"{STRINGS}/Violin Section/Trem/*.wav",
    "violins spic": f"{STRINGS}/Violin Section/Spic/*.wav",
    "violins pizz": f"{STRINGS}/Violin Section/Pizz/*.wav",
    "violin solo": "iowa/violin-?/*.aif",
    "violin vibrato": f"{STRINGS}/Solo Violin/Arco Vib/*.wav",
    "violin spic": f"{STRINGS}/Solo Violin/spic/*.wav",
    "violas": f"{STRINGS}/Viola Section/susvib/*.wav",
    "violas trem": f"{STRINGS}/Viola Section/trem/*.wav",
    "violas spic": f"{STRINGS}/Viola Section/spic/*.wav",
    "viola solo": "iowa/viola-?/*.aif",
    "cellos": f"{STRINGS}/Cello Section/susvib/*.wav",
    "cellos trem": f"{STRINGS}/Cello Section/trem/*.wav",
    "cellos spic": f"{STRINGS}/Cello Section/spic/*.wav",
    "cello solo": "iowa/cello-?/*.aif",
    "basses": f"{STRINGS}/Solo Contrabass/SusVib/*.wav",
    "basses trem": f"{STRINGS}/Solo Contrabass/Trem/*.wav",
    "basses spic": f"{STRINGS}/Solo Contrabass/Spic/*.wav",
    "bass solo": "iowa/bass-?/*.aif",
    "horn": "iowa/horn/*.aif",
    "horn soft": f"{BRASS}/F Horn/sus/*.wav",
    "trombone": "iowa/tenortrombone/*.aif",
    "trombone soft": f"{BRASS}/Tenor Trombone/sus/*.wav",
    "bass trombone": "iowa/basstrombone/*.aif",
    "tuba": "iowa/tuba/*.aif",
    "tuba soft": f"{BRASS}/Tuba/sus/*.wav",
    "trumpet": "iowa/trumpet/*.aif",
    "trumpet vib": "iowa/trumpet-vib/*.aif",
    "organ": f"{ORGAN}/Loud/*.wav",
    "organ quiet": f"{ORGAN}/Quiet/*.wav",
    "pedal": f"{ORGAN}/Loud Pedal/*.wav",
    "clarinet": "vsco2/Woodwinds/Clarinet/susLong/*.wav",
    "flute": "vsco2/Woodwinds/Flute/susNV/*.wav",
    "piano": "vcsl/Chordophones/Zithers/Grand Piano, Steinway B/Sus/*.wav",
    "harp": "vcsl/Chordophones/Composite Chordophones/Concert Harp/*.wav",
    "glass": "vcsl/Idiophones/Friction Idiophones/Wine Glasses/Sustains/*/*.wav",
    "vibes bowed": f"{STRUCK}/Vibraphone/Bowed/*.wav",
    "chimes": f"{STRUCK}/Hand Chimes/*.wav",
    "bells": f"{STRUCK}/Tubular Bells 1/*.wav",
    "crotale": "iowa/crotale/*.aif",
}
# Kettledrums are named by size, so their pitch is found from the ratios of their partials.
KETTLES = {"timpani": f"{SKIN}/Timpani 1/Hit/*.wav", "timpani roll": f"{SKIN}/Timpani 1/Roll/*.wav"}
HITS = {
    "giant mallet": f"{GIANT}/mallet/*.wav",
    "giant sticks": f"{GIANT}/sticks/*.wav",
    "bass drum": f"{SKIN}/Bass Drum 1/*.wav",
    "bass drum old": f"{SKIN}/Bass Drum 2/bassdrum_hit*.wav",
    "frame drum": f"{SKIN}/Frame Drum/HDrumL_Hit_*.wav",
    "tom mallet": "sfzi/karoryfer.big-rusty-drums/Samples/tom_22/mallet/cl/*.flac",
    "tom far": "sfzi/karoryfer.big-rusty-drums/Samples/tom_22/mallet/oh/*.flac",
    "tam-tam": "iowa/tamtam/*tamtam.ff*.aif",
    "cymbal roll": "iowa/cymbal-rolls/*mallet*.aif",
    "gong": f"{STRUCK}/Gong 1/gong_*.wav",
}


def onset(sound: Sound, rate: int, share: float) -> int:
    """The first moment above a share of the peak, less four milliseconds."""
    level = np.abs(sound)
    return max(int(np.argmax(level > share * level.max())) - int(0.004 * rate), 0)


def tune(sound: Sound, rate: int, start: int, near: float) -> float:
    """The MIDI note within 70 cents of `near`, an octave either side allowed, whose partials hold the most energy."""
    part = sound[start : start + int(1.4 * rate)]
    size = 1 << 18
    spectrum = np.abs(np.fft.rfft(part * np.hanning(len(part)), size))
    best = (-1.0, near)
    for octave in (-12, 0, 12):
        notes = near + octave + np.arange(-0.7, 0.701, 0.01)
        base = 440 * 2 ** ((notes - 69) / 12)
        total = np.zeros(len(notes))
        for k in range(1, 13):
            place = base * k * size / rate
            use = place < size / 2 - 2
            total[use] += np.minimum(spectrum[np.round(place[use]).astype(int)], spectrum.max() * 0.4) / k**0.35
        # Odd partials decide between octaves: the lower octave of a real note has none.
        top = int(np.argmax(total))
        odd = sum(spectrum[min(round(base[top] * k * size / rate), size // 2 - 1)] for k in (1, 3, 5))
        even = sum(spectrum[min(round(base[top] * k * size / rate), size // 2 - 1)] for k in (2, 4, 6))
        score = float(total[top]) * (1.0 if odd > 0.12 * even else 0.3) * (1.0 if octave == 0 else 0.92)
        if score > best[0]:
            best = (score, float(notes[top]))
    return best[1]


def kettle(sound: Sound, rate: int, start: int) -> float:
    """The MIDI note of a kettledrum: partials at 1, 1.48, 1.98 and 2.44 times the note it is heard as."""
    part = sound[start : start + int(1.5 * rate)]
    size = 1 << 18
    spectrum = np.abs(np.fft.rfft(part * np.hanning(len(part)), size))
    notes = np.arange(38, 58, 0.02)
    base = 440 * 2 ** ((notes - 69) / 12)
    total = np.zeros(len(notes))
    for ratio, weight in ((1.0, 1.0), (1.48, 1.0), (1.98, 0.8), (2.44, 0.6)):
        total += weight * np.minimum(spectrum[np.round(base * ratio * size / rate).astype(int)], spectrum.max() * 0.5)
    return float(notes[int(np.argmax(total))])


def measure(task: tuple[str, float | None]) -> dict[str, object]:
    path, near = task
    data, rate = soundfile.read(path, always_2d=True)
    mono: Sound = data.mean(1).astype(np.float64)
    # Two microphones out of phase would cancel in the mean.
    if np.sqrt((mono**2).mean()) < 0.35 * np.sqrt((data**2).mean()):
        mono = data[:, 0].astype(np.float64)
    start = onset(mono, rate, 0.05)
    power = np.sqrt(np.maximum(uniform_filter1d(mono**2, rate // 20), 1e-16))
    even = np.sqrt(np.maximum(uniform_filter1d(mono**2, rate // 6), 1e-16))
    # Sections swell in, so the held part begins where the level is reached and ends where it is lost.
    steady = float(np.percentile(even[even > 0.1 * even.max()][: 4 * rate], 60))
    held = int(np.argmax(power > 0.6 * steady))
    # Beating between players dips for less than half a second and is not the end.
    body = maximum_filter1d(even, rate // 2)[held + rate // 4 :]
    under = np.nonzero(body < steady * 0.5)[0]
    stop = min(held + rate // 4 + (int(under[0]) if len(under) else len(body)), len(mono))
    steady = float(np.sqrt((mono[held : min(stop, held + 3 * rate)] ** 2).mean()))
    fact: dict[str, object] = {
        "file": path,
        "rate": rate,
        "start": start,
        "hit": max(int(np.argmax(np.abs(mono) > 0.3 * np.abs(mono).max())) - int(0.0015 * rate), 0),
        "held": max(held, start),
        "stop": stop,
        "steady": steady,
        "peak": float(np.abs(mono).max()),
    }
    fact["top"] = float(np.argmax(power) / rate)
    if near is not None:
        begin = start + int(0.15 * rate)
        fact["pitch"] = round(tune(mono, rate, begin, near) if near > 0 else kettle(mono, rate, begin), 3)
    return fact


def layer(name: str) -> int:
    found = LAYER.search(name)
    if found:
        return int(found[1])
    marks = re.search(r"_(ppp?|mp|mf|fff?|p|f|soft|med|loud)\d?(?=[_.])", name)
    if marks is None:
        return 0
    return {"soft": 1, "med": 3, "loud": 5}.get(marks[1], MARKS.index(marks[1].replace("ppp", "pp")) if marks[1] in (*MARKS, "ppp") else 0)


def main() -> None:
    root = Path(sys.argv[1]).resolve()
    tasks: list[tuple[str, str, float | None, int]] = []
    for name, pattern in PITCHED.items():
        for path in sorted(root.glob(pattern)):
            found = NAME.search(path.name)
            if found:
                letter, mark, octave = found.groups()
                near = PITCH[letter.upper()] + {"#": 1, "b": -1, "": 0}[mark] + 12 * (int(octave) + 1)
                tasks.append((name, str(path), float(near), layer(path.name)))
    for name, pattern in KETTLES.items():
        tasks += [(name, str(path), -1.0, layer(path.name)) for path in sorted(root.glob(pattern))]
    for name, pattern in HITS.items():
        tasks += [(name, str(path), None, layer(path.name)) for path in sorted(root.glob(pattern))]
    out: dict[str, list[dict[str, object]]] = {name: [] for name in (*PITCHED, *KETTLES, *HITS)}
    with ProcessPoolExecutor(8) as pool:
        for (name, _, _, level), fact in zip(tasks, pool.map(measure, [(t[1], t[2]) for t in tasks], chunksize=8), strict=True):
            fact["layer"] = level
            out[name].append(fact)
    for name, facts in out.items():
        if not facts:
            raise SystemExit(f"no recordings for {name}")
        if name in KETTLES:
            print(f"{name:16s} {len(facts):3d}  notes {sorted({round(float(str(f['pitch'])), 1) for f in facts})}")
        elif "pitch" in facts[0]:
            # A library's octave naming is the same for all its files, so the median settles it.
            named = [t[2] for t in tasks if t[0] == name]
            shifts = [12 * round((float(str(f["pitch"])) - (n or 0)) / 12) for f, n in zip(facts, named, strict=True)]
            # A struck tube is heard an octave above its strongest partial.
            shift = 12 if name == "bells" else 12 * round(float(np.median(shifts)) / 12)
            for fact, near, own in zip(facts, named, shifts, strict=True):
                fact["pitch"] = round(float(str(fact["pitch"])) - own + shift, 3)
                fact["off"] = round(float(str(fact["pitch"])) - (near or 0) - shift, 3)
            tuned = np.array([float(str(f["off"])) for f in facts])
            # A player is rarely this far out, so such a reading is a mistake.
            for fact in (f for f, off in zip(facts, tuned, strict=True) if abs(off - np.median(tuned)) > 0.40):
                fact["pitch"] = round(float(str(fact["pitch"])) - float(str(fact["off"])) + float(np.median(tuned)), 3)
            low, high = min(float(str(f["pitch"])) for f in facts), max(float(str(f["pitch"])) for f in facts)
            print(
                f"{name:16s} {len(facts):3d}  notes {low:5.1f} to {high:5.1f}  octave {shift // 12:+d}  tuning {np.median(tuned):+.2f} spread {tuned.std():.2f}"
            )
        else:
            print(f"{name:16s} {len(facts):3d}")
    (root / "index.json").write_text(json.dumps(out))


if __name__ == "__main__":
    main()
