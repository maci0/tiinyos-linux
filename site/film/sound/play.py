# /// script
# requires-python = ">=3.12"
# dependencies = ["mido", "numba", "numpy", "scipy", "soundfile"]
# ///
"""Play score.mid and mix it: play.py AUDIO_DIR SCORE.mid OUT.wav

AUDIO_DIR holds index.json from library.py, the room recordings in rooms/ and the choir in sf/. Finished tracks are kept in
AUDIO_DIR/stems and played again only when their notes or the code change.
"""

import hashlib
import subprocess
import sys
import tempfile
import zlib
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path

import mido
import numpy as np
import soundfile
from numpy.typing import NDArray
from scipy.signal import butter, oaconvolve, resample_poly, sosfilt, sosfiltfilt

# isort: split
from clips import CLIPS, LEAD, PRESSES, cut, effects
from dsp import RATE, Sound, follow, limiter, tuned
from sections import LENGTH, Library, Note, Part, Track, play
from synth import add, machine, thump

ROOT = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path()
SECONDS = 70
CEILING = -1.3
"""Highest sample in dB. The peaks between samples stay below -1."""


@dataclass(frozen=True)
class Voice:
    """How a track sounds. `level` is in dB, for its loudest tenth, or for its highest peak where it is struck."""

    sound: Part | str
    level: float
    near: float = 0.25
    """Send to the stage of the concert hall. `far` is the back of the same hall, `great` the minster."""
    far: float = 0.15
    great: float = 0.10
    low_cut: float = 30
    struck: bool = False


def strings(loud: tuple[str, ...], soft: tuple[str, ...], seat: float, desks: int = 7, **more: float) -> Part:
    shape: dict[str, float] = {
        "attack": 0.07,
        "release": 0.20,
        "dark": 8000,
        "vibrato": 14,
        "cents": 11,
        "early": 0.045,
        "slide": 0.35,
        "bow": 1.7,
        "late": 0.060,
        "lag": 0.22,
        "free": 0.45,
    } | more
    return Part(loud, soft, desks, seat, 0.34, **shape)  # ty: ignore[invalid-argument-type]


def short(names: tuple[str, ...], seat: float, desks: int = 5) -> Part:
    return Part(names, desks=desks, seat=seat, spread=0.24, mode="short", release=0.18, dark=8000, bright=18000, late=0.036, early=0.012, cents=14, free=1.2)


def struck(name: str, seat: float = 0.0, release: float = 0.5, dark: float = 2500, bright: float = 16000, width: float = 0.7) -> Part:
    return Part((name,), desks=1, seat=seat, spread=0, mode="ring", release=release, dark=dark, bright=bright, late=0, cents=0, width=width)


BRASS: dict[str, float] = {
    "late": 0.040,
    "lag": 0.18,
    "free": 0.30,
    "attack": 0.05,
    "release": 0.18,
    "vibrato": 3,
    "cents": 8,
    "early": 0.035,
    "slide": 0.25,
    "floor": -20,
    "bow": 3.2,
}

VOICES: dict[str, Voice] = {
    "violins 1": Voice(strings(("violin vibrato", "violin solo", "violins", "violin solo"), ("violins", "violin vibrato", "violins", "violin solo"), -0.52), -20, 0.20, 0.14, 0.08, 160),
    "violins 2": Voice(strings(("violin solo", "violins", "violin vibrato"), ("violin vibrato", "violins", "violin solo"), -0.20), -22.5, 0.20, 0.14, 0.08, 150),
    "violins high": Voice(strings(("violin vibrato", "violins", "violin solo"), ("violin vibrato", "violins", "violins"), -0.35, 4, attack=0.12), -30, 0.22, 0.22, 0.16, 300),
    "violas": Voice(strings(("viola solo", "violas"), ("violas", "viola solo", "violas"), 0.18, 6), -22.5, 0.20, 0.13, 0.07, 110),
    "cellos": Voice(strings(("cello solo", "cellos"), ("cellos", "cello solo", "cellos"), 0.42, 6), -20.5, 0.18, 0.11, 0.06, 55),
    "basses": Voice(strings(("bass solo", "basses"), ("basses", "bass solo"), 0.50, 4, dark=3000, bright=14000), -19.5, 0.20, 0.10, 0.06, 32),
    # The two voices of the theme, one for each stem. Their takes are long enough to need no loop.
    "clarinet": Voice(Part(("clarinet",), ("clarinet",), 1, -0.50, 0, attack=0.09, release=0.22, dark=3500, bright=15000, late=0.015, cents=3, early=0.05, slide=0.7, free=0.25, vibrato=2, width=0.4, floor=-20), -25, 0.30, 0.40, 0.35, 120),
    "flute": Voice(Part(("flute",), ("flute",), 1, 0.50, 0, attack=0.09, release=0.22, dark=4500, bright=16000, late=0.015, cents=3, early=0.05, slide=0.7, free=0.25, vibrato=5, width=0.4, floor=-20), -28, 0.30, 0.40, 0.35, 200),
    "trem low": Voice(Part(("cellos trem", "basses trem"), desks=6, seat=0.35, spread=0.4, attack=0.12, release=0.10, dark=1600, bright=14000, late=0.02, cents=6, floor=-26, lag=0.08, free=0.15), -23, 0.3, 0.2, 0.10, 32),
    "violins short": Voice(short(("violins spic", "violin spic", "violin solo"), -0.50, 6), -23, 0.11, 0.05, 0.03, 170),
    "violas short": Voice(short(("violas spic", "viola solo"), 0.15), -23, 0.11, 0.05, 0.03, 110),
    "trem": Voice(Part(("violins trem", "violas trem", "cellos trem"), desks=6, seat=0, spread=0.6, attack=0.10, release=0.05, dark=2600, late=0.02, cents=6, floor=-26, lag=0.05, free=0.12), -33, 0.4, 0.3, 0.12, 60),
    "cellos short": Voice(short(("cellos spic",), 0.40, 6), -20, 0.10, 0.04, 0.02, 60),
    "basses short": Voice(short(("basses spic",), 0.48, 4), -22.5, 0.08, 0.03, 0.02, 35),
    "horns left": Voice(Part(("horn",), ("horn soft",), 5, -0.50, 0.24, dark=2000, bright=14000, **BRASS), -18.5, 0.50, 0.55, 0.24, 75),  # ty: ignore[invalid-argument-type]
    "horns right": Voice(Part(("horn",), ("horn soft",), 5, 0.50, 0.24, dark=2000, bright=14000, **BRASS), -18.5, 0.50, 0.55, 0.24, 75),  # ty: ignore[invalid-argument-type]
    "trombones": Voice(Part(("trombone",), ("trombone soft",), 4, 0.30, 0.2, dark=1600, bright=15000, **BRASS), -24.5, 0.35, 0.35, 0.18, 55),  # ty: ignore[invalid-argument-type]
    "low brass": Voice(Part(("bass trombone", "tuba"), ("tuba soft",), 4, 0.15, 0.2, dark=1200, bright=12000, **BRASS), -23.5, 0.22, 0.18, 0.14, 32),  # ty: ignore[invalid-argument-type]
    "trumpets": Voice(Part(("trumpet", "trumpet vib"), (), 3, 0.05, 0.3, dark=3000, bright=15000, **BRASS), -25, 0.32, 0.32, 0.24, 180),  # ty: ignore[invalid-argument-type]
    "choir": Voice("soundfont", -26, 0.3, 0.4, 0.45, 100),
    "organ": Voice(Part(("organ",), desks=1, spread=0, attack=0.05, release=0.12, dark=6000, vibrato=0, cents=2, floor=-12, width=1.0,
        ranks=((0, 0, "organ"), (-12, -7, "organ"), (12, -4, "organ"), (19, -11, "organ"), (24, -10, "organ"))), -26, 0.2, 0.4, 0.5, 60),
    "organ soft": Voice(Part(("organ quiet",), desks=1, spread=0, attack=0.02, release=0.10, dark=5000, vibrato=0, cents=2, floor=-14, width=1.0,
        ranks=((0, 0, "organ quiet"), (12, -6, "organ quiet"))), -28, 0.2, 0.4, 0.5, 200),
    "pedal": Voice(Part(("pedal",), desks=1, spread=0, attack=0.06, release=0.15, dark=3000, vibrato=0, cents=2, floor=-12,
        ranks=((0, 0, "pedal"), (12, -3, "pedal"))), -20, 0.12, 0.2, 0.25, 26),
    "pulse": Voice("pulse", -21, 0.06, 0.02, 0.02, 38),
    "poly": Voice("poly", -29, 0.15, 0.15, 0.10, 120),
    "sub": Voice("sub", -16.5, 0, 0, 0, 24),
    "lamp": Voice("lamp", -17, 0.10, 0.20, 0.35, 90, struck=True),
    "slide": Voice("slide", -30, 0.15, 0.15, 0.20, 34),
    "glass": Voice(Part(("glass",), desks=1, spread=0, attack=0.20, release=0.55, dark=5000, cents=2, early=0.03, width=1.0), -35, 0.2, 0.4, 0.6, 300),
    "vibes bowed": Voice(Part(("vibes bowed",), desks=1, spread=0, attack=0.12, release=0.7, dark=5000, cents=2, early=0.03, width=1.0), -34, 0.2, 0.4, 0.6, 200),
    "piano": Voice(struck("piano", 0, 0.22, 2200, 14000, 0.9), -15.5, 0.16, 0.05, 0.05, 45, True),
    "crotales": Voice(struck("crotale", 0, 1.5), -31, 0.2, 0.4, 0.5, 500, True),
    "harp": Voice(struck("harp", -0.45, 0.9), -21, 0.3, 0.3, 0.2, 90, True),
    "bells": Voice(struck("chimes", 0.2, 2.5), -17, 0.2, 0.3, 0.4, 110, True),
    "timpani": Voice(struck("timpani", 0.12, 0.7, 900, 9000), -6, 0.22, 0.20, 0.15, 40, True),
    "timpani roll": Voice(Part(("timpani roll",), desks=1, seat=0.12, spread=0, attack=0.06, release=0.10, dark=350, bright=6000, cents=0, early=0, floor=-26), -20, 0.22, 0.2, 0.15, 40),
    "pizz": Voice(struck("violins pizz", 0, 0.07, 3500), -14, 0.30, 0.10, 0, 120, True),
    "harp short": Voice(struck("harp", 0, 0.05, 4000), -14, 0.30, 0.10, 0, 100, True),
    "drums": Voice("drums", 1.5, 0.16, 0.14, 0.10, 26, True),
    "swells": Voice("swells", -15, 0.15, 0.2, 0.2, 40, True),
    "impact": Voice("effects", 2.0, 0, 0, 0.02, 20, struck=True),
    "keys": Voice("typing", -18, 0.16, 0, 0, 90, True),
    "fx": Voice("effects", 0, 0.05, 0.03, 0.08, 22),
}  # fmt: skip


@dataclass(frozen=True)
class Hit:
    """One drum in an ensemble hit. `far` moves it off centre and `late` behind the beat, in milliseconds."""

    name: str
    level: float
    tune: float = 0
    pan: float = 0
    late: float = 0


KIT: dict[int, tuple[Hit, ...]] = {
    36: (
        Hit("giant mallet", 0, -3, -0.2),
        Hit("giant mallet", -4, -5, 0.25, 7),
        Hit("bass drum", 0, 0, 0.05, 2),
        Hit("tom mallet", -7, -5, -0.35, 11),
        Hit("thump", 1),
    ),
    38: (Hit("tom mallet", 0, -2, -0.35), Hit("tom mallet", -3, -4, 0.35, 8), Hit("giant sticks", -4, 0, 0.1, 3), Hit("tom far", -9, -2, 0.5, 12)),
    40: (Hit("giant sticks", 0, 4, -0.4), Hit("frame drum", -2, 2, 0.4, 5), Hit("tom mallet", -7, 4, 0.15, 9)),
    43: (Hit("bass drum old", 0, -2), Hit("thump", -5)),
    47: (Hit("tam-tam", 0, -5), Hit("gong", -4, -5, 0.2)),
}
KIT_LEVEL = {36: 0.0, 38: -5.0, 40: -8.5, 43: -5.0, 47: -11.0}
DAMP = {36: 0.50, 38: 0.22, 40: 0.16}
"""Seconds. Short drums leave room for the bass between strokes."""
KEYBED = (
    ("holypanda", "GENERIC_R0"), ("topre", "GENERIC_R1"), ("alpaca", "GENERIC_R0"), ("redink", "GENERIC_R0"), ("blackink", "GENERIC_R2"), ("turquoise", "GENERIC_R0"), ("holypanda", "GENERIC_R2"),
    ("mxblack", "GENERIC_R0"), ("topre", "GENERIC_R0"), ("alpaca", "GENERIC_R2"), ("blackink", "GENERIC_R0"), ("cream", "GENERIC_R0"), ("redink", "GENERIC_R2"), ("mxbrown", "GENERIC_R0"), ("topre", "SPACE"),
)  # fmt: skip
"""A recorded key for every character, and the last one for Enter."""
RUN_UP = ("18crash", "17crash")
"""Cymbal rolls, taken in turn."""


@cache
def onset(library: Library, file: str) -> int:
    """The first sample that belongs to the stroke."""
    level = np.abs(library.wave(file)).max(0)
    return max(int(np.argmax(level > 0.12 * level.max())) - 24, 0)


def drums(library: Library, track: Track, seed: int) -> Sound:
    """Every hit is a group of players: recorded drums a few milliseconds apart over one low skin."""
    rng = np.random.default_rng(seed)
    out = np.zeros((2, LENGTH), np.float32)
    for note in track.notes:
        for hit in KIT[note.pitch]:
            level = 10 ** ((hit.level + KIT_LEVEL[note.pitch]) / 20) * note.loud**1.7 * 10 ** (rng.normal() * 0.7 / 20)
            at = note.start + hit.late / 1000 * rng.uniform(0.6, 1.4)
            if hit.name == "thump":
                wave: NDArray[np.floating] = thump(0, rng)
                add(out, at, wave / np.abs(wave).max() * level)
                continue
            takes = library.takes(hit.name, round(note.loud * 8) / 8)
            take = takes[int(rng.integers(len(takes)))]
            sound = tuned(library.wave(take.file)[:, onset(library, take.file) :], hit.tune + rng.normal() * 0.15, take.rate)
            sound = sound * np.exp(-np.arange(sound.shape[1]) / RATE / DAMP.get(note.pitch, 9.0))
            sides = np.array([[min(1.0, 1 - hit.pan)], [min(1.0, 1 + hit.pan)]])
            add(out, at, sound / np.abs(sound).max() * level * sides)
    return out


def typing(library: Library, track: Track, seed: int) -> Sound:
    """Recorded keys, each with the sound of its own way back up. The bottom of the stroke is on the note."""
    rng = np.random.default_rng(seed)
    out = np.zeros((2, LENGTH), np.float32)
    clip = library.root / "effects" / f"{PRESSES.file}.wav"
    for note in track.notes:
        board, name = KEYBED[note.pitch]
        wide = note.pitch == len(KEYBED) - 1
        if clip.exists():
            one = replace(PRESSES, low=60) if wide else replace(PRESSES, tune=float(rng.uniform(-0.6, 0.9)))
            add(out, note.start - LEAD, cut(clip, one, 0.3, 11 if wide else note.pitch % 11) * note.loud**1.5)
            continue
        way = "GENERIC" if name.startswith("GENERIC") else name
        for file, late, level in (
            (f"press/{name}", 0.0, 1.0),
            (f"release/{way}", 0.13 if wide else float(rng.uniform(0.055, 0.105)), float(rng.uniform(0.12, 0.30))),
        ):
            path = f"keys/src/assets/audio/{board}/{file}.mp3"
            wave = library.wave(path)
            sound = tuned(wave, -3 if wide else rng.uniform(1.0, 4.0), 44100)
            # Thin keys on a laptop: no case under them, except for Enter.
            sound = np.asarray(sosfilt(butter(1, (60 if wide else 700, 2600 + 2400 * note.loud), "bandpass", fs=RATE, output="sos"), sound))
            if not late:
                sound = sound[:, max(int(np.argmax(np.abs(sound).max(0) > 0.25 * np.abs(sound).max())) - 24, 0) :]
            fade = np.minimum((sound.shape[1] - np.arange(sound.shape[1])) / (0.012 * RATE), 1)
            add(out, note.start + late, sound / np.abs(sound).max() * fade * level * note.loud**1.5 * np.array([[1.0], [0.9 + 0.2 * rng.random()]]))
    return out


def swells(library: Library, track: Track, seed: int) -> Sound:
    """Cymbal rolls. Each is loudest on its note, starts the note's length before it, and is stopped by hand."""
    out = np.zeros((2, LENGTH), np.float32)
    for i, note in enumerate(track.notes):
        name = RUN_UP[(i + seed) % len(RUN_UP)]
        fact = next(f for f in library.index["cymbal roll"] if Path(str(f["file"])).name.startswith(name))
        rate = int(fact["rate"])
        # `top` counts from the first sound in the file.
        peak = int(fact["start"]) + int(float(fact["top"]) * rate)
        first = max(peak - int(note.length * rate), 0)
        sound = tuned(library.wave(str(fact["file"]))[:, first : peak + int(0.3 * rate)], 0, rate)
        t = np.arange(sound.shape[1]) / RATE
        before = (peak - first) / rate
        level = np.minimum(t / before, 1) ** 1.6 * np.exp(-np.maximum(t - before, 0) / 0.022)
        add(out, note.start - before, sound / np.abs(sound).max() * level * note.loud**1.5)
    return out


def soundfont(track: Track) -> Sound:
    """The recorded choir, two programs together. Its dynamics are applied afterwards."""
    total = np.zeros((2, LENGTH), np.float32)
    for program, gain, early in ((52, 1.0, 0.09), (53, 0.6, 0.07)):
        file = mido.MidiFile(ticks_per_beat=4800)
        part = mido.MidiTrack([mido.MetaMessage("set_tempo", tempo=1_000_000), mido.Message("program_change", program=program)])
        file.tracks.append(part)
        events = [(max(n.start - early, 0), 1, mido.Message("note_on", note=n.pitch, velocity=round(127 * n.loud))) for n in track.notes]
        events += [(n.start + n.length - early, 0, mido.Message("note_off", note=n.pitch)) for n in track.notes]
        now = 0
        for seconds, _, message in sorted(events, key=lambda e: (e[0], e[1])):
            tick = round(seconds * 4800)
            part.append(message.copy(time=tick - now))
            now = tick
        with tempfile.TemporaryDirectory() as folder:
            score, wav = Path(folder) / "track.mid", Path(folder) / "track.wav"
            file.save(score)
            command = ["fluidsynth", "-ni", "-q", "-R", "0", "-C", "0", "-g", "0.5", "-O", "float", "-T", "wav", "-r", str(RATE), "-F", str(wav)]
            subprocess.run([*command, str(ROOT / "sf/MuseScore_General.sf2"), str(score)], check=True, timeout=120, capture_output=True)
            sound = soundfile.read(wav, dtype="float32", always_2d=True)[0].T
        count = min(sound.shape[1], LENGTH)
        total[:, :count] += sound[:, :count] * gain
    return np.asarray(total * 10 ** (-26 * (1 - track.curve(1, 1.0)) / 20), np.float32)


def read(path: str) -> dict[str, Track]:
    file = mido.MidiFile(path)
    tempo = next(m.tempo for m in file.tracks[0] if m.type == "set_tempo") / 1e6 / file.ticks_per_beat
    out = {}
    for track in file.tracks[1:]:
        now, notes, curves = 0.0, [], {}
        held: dict[int, list[tuple[float, int]]] = {}
        for message in track:
            now += message.time * tempo
            if message.type == "note_on":
                held.setdefault(message.note, []).append((now, message.velocity))
            elif message.type == "note_off":
                start, velocity = held[message.note].pop(0)
                notes.append(Note(start, now - start, message.note, velocity / 127))
            elif message.type == "control_change":
                curves.setdefault(message.control, []).append((now, message.value / 127))
        out[track.name] = Track(tuple(sorted(notes, key=lambda n: (n.start, n.pitch))), {k: np.array(v) for k, v in curves.items()})
    return out


def loudest(sound: Sound, struck: bool) -> float:
    """Highest peak, or the RMS of the loudest tenth of the 400 ms blocks that hold any sound, in dB."""
    if struck:
        return float(20 * np.log10(np.abs(sound).max() + 1e-9))
    size = int(0.4 * RATE)
    blocks = (sound[:, : sound.shape[1] // size * size].reshape(2, -1, size) ** 2).mean((0, 2))
    blocks = np.sort(blocks[blocks > 1e-9 * blocks.max()])
    return float(10 * np.log10(blocks[-max(len(blocks) // 10, 1) :].mean()))


def stem(name: str, track: Track) -> Path:
    """Play one track, or find it from last time."""
    voice = VOICES[name]
    here = Path(__file__).parent
    code = b"".join((here / f"{module}.py").read_bytes() for module in ("dsp", "sections", "synth"))
    if voice.sound in ("drums", "swells", "soundfont", "typing"):
        code += Path(__file__).read_bytes()
    if voice.sound in ("effects", "typing"):
        code += (here / "clips.py").read_bytes() + b"".join(file.read_bytes() for file in sorted((ROOT / "effects").glob("*.wav")))
    curves = b"".join(bytes([k]) + v.tobytes() for k, v in sorted(track.curves.items()))
    mark = hashlib.sha256(code + repr((voice.sound, voice.low_cut, track.notes)).encode() + curves).hexdigest()[:16]
    path = ROOT / "stems" / f"{name.replace(' ', '-')}.{mark}.npy"
    if path.exists():
        return path
    seed, library = zlib.crc32(name.encode()) % 100_000, Library(ROOT)
    if isinstance(voice.sound, Part):
        sound = play(library, voice.sound, track, seed)
    elif voice.sound in ("drums", "swells", "typing"):
        sound = {"drums": drums, "swells": swells, "typing": typing}[voice.sound](library, track, seed)
    elif voice.sound == "soundfont":
        sound = soundfont(track)
    elif voice.sound == "effects":
        sound = effects(ROOT / "effects", track, seed)
    else:
        sound = machine(voice.sound)(track, seed)
    sound = sound * track.curve(11, 1.0)
    sound = np.asarray(sosfilt(butter(2, voice.low_cut, "highpass", fs=RATE, output="sos"), sound), np.float32)
    path.parent.mkdir(exist_ok=True)
    for old in path.parent.glob(f"{name.replace(' ', '-')}.*.npy"):
        old.unlink()
    if not np.isfinite(sound).all() or not sound.any():
        raise SystemExit(f"{name} came out silent or broken")
    np.save(path, sound)
    return path


@cache
def rooms() -> dict[str, Sound]:
    """Room responses without the direct sound, each with the same energy.

    The concert hall was recorded with a soundfield microphone. Two virtual cardioids 110 degrees apart make it stereo.
    """
    out = {}
    for name, file in (("near", "jack-lyons-1"), ("far", "jack-lyons-3"), ("great", "york-minster")):
        data, rate = soundfile.read(ROOT / f"rooms/{file}.wav", dtype="float64", always_2d=True)
        data = data.T
        if data.shape[0] == 4:
            w, x, y, _ = data
            turn = np.radians(55)
            data = np.stack([np.sqrt(2) * w + np.cos(turn) * x + sign * np.sin(turn) * y for sign in (1, -1)])
        if rate != RATE:
            data = resample_poly(data, 1, rate // RATE, axis=1)
        first = int(np.argmax(np.abs(data).max(0)))
        data = data[:, first:]
        t = np.arange(data.shape[1]) / RATE
        data = data * np.clip((t - 0.003) / 0.004, 0, 1) * np.clip((data.shape[1] / RATE - t) / 0.5, 0, 1)
        # The tail of the hall must not cloud the bass.
        data = sosfilt(butter(2, 130, "highpass", fs=RATE, output="sos"), data)
        out[name] = (data / np.sqrt((data**2).sum(1).mean())).astype(np.float32)
    return out


Points = tuple[tuple[float, float], ...]
# In beats and dB: the whole mix, the held instruments, the send to the minster, and all sound but the effects.
SHAPE: Points = (
    (0, -1), (6, -1), (10, 1), (11, 2), (15, -0.5), (17, -2.5), (18.9, -4.5), (18.99, -4.5), (19, 0), (20, -2.5), (25, -3), (30, 0.5), (31, 3.5), (36.5, 3.5), (37, 0), (41, -1), (43, -1),
    (44.3, 4), (46.8, 3), (47.2, -1.5), (48, -3.5), (55.9, -4), (56.6, -5), (57, -0.5), (59.9, -4), (60, -1.5), (62, -1.8), (64, -2.5), (67.9, -2.2), (68.6, -4), (72, -6.5), (75.9, -7.5),
    (76, -5), (83.1, -4.5), (83.9, -80),
)  # fmt: skip
# A small gap for the crystal. The stroke of the join is heard first, then the orchestra behind it.
BED: Points = ((0, 0), (8.85, 0), (8.97, -5), (9.12, -5), (9.6, 0), (59.99, 0), (60, -14), (60.15, -11), (60.75, -3), (61.25, 0))
# What is left below 65 Hz. The join is the first time all of it is heard.
LOWS: Points = (
    (0, -1),
    (11, -2),
    (19, -4),
    (20, -2),
    (30, -2),
    (48, -5),
    (56, -5),
    (59.9, -7),
    (60, 0),
    (62, -1),
    (68, -1),
    (68.5, -2),
    (84, -3),
)
GREAT: Points = (
    (0, 4), (10, 0), (15, -2), (18, 0), (20, -6), (25, -4), (29, -6), (30, -40), (47, -40), (48, -2), (55, 0), (56, 2), (57, 2), (59, 4), (60, 2), (68, 6), (70, 11), (75, 11), (76, 5), (84, 7),
)  # fmt: skip
# More of the hall while everyone plays.
HALL: Points = ((0, 0), (59.9, 0), (60, 7), (67.5, 7), (69, 2), (76, 2), (77, 0), (84, 0))
STOPS: Points = (
    (0, 0),
    (18.90, 0),
    (18.985, -14),
    (19.0, -90),
    (19.985, -90),
    (20.0, 0),
    (59.94, 0),
    (59.97, -26),
    (59.995, -26),
    (60.0, 0),
    (81, 0),
    (83.6, -60),
    (84, -90),
)
EVEN = {
    "violins 1": -15, "violins high": -19, "horns left": -19, "horns right": -20, "trumpets": -22, "cellos": -23, "basses": -22, "trombones": -26, "low brass": -26,
    "violins short": -30, "violas short": -28, "choir": -30,
}  # fmt: skip
"""While everyone plays, the level each section is held at, in dB RMS. Its recordings differ by up to 18 dB from note to note."""
SCENES = (
    ("wide", 0, 6), ("crystal", 6, 11), ("glide", 11, 15), ("seat", 15, 18.8), ("click", 18.9, 19.9), ("wake", 20, 25), ("hero", 25, 30), ("desk", 30, 37), ("tiles", 37, 41.25),
    ("hold", 41.25, 44), ("status", 44, 47), ("lift", 47, 48), ("flight", 48, 56), ("climb", 56, 59), ("slide", 59, 60), ("join", 60, 64), ("theme", 64, 68), ("night", 68, 76),
    ("last", 76, 79), ("end", 79, 83.5),
)  # fmt: skip


def air() -> Sound:
    """The hall with nobody playing: low rumble, soft hiss, and people who sit still but not perfectly."""
    rng = np.random.default_rng(4)
    spectrum = np.fft.rfft(rng.normal(size=(2, LENGTH)), axis=1)
    pitch = np.maximum(np.fft.rfftfreq(LENGTH, 1 / RATE), 20)
    out = np.fft.irfft(spectrum * (60 / pitch) ** 0.75 / (1 + (pitch / 9000) ** 4), LENGTH, axis=1)
    out *= 10 ** (-63 / 20) / np.sqrt((out**2).mean())
    for at in np.cumsum(rng.exponential(1.1, 90)):
        count = int(rng.uniform(0.05, 0.35) * RATE)
        low = rng.uniform(250, 1500)
        rustle = (
            np.asarray(sosfilt(butter(1, (low, low * 3), "bandpass", fs=RATE, output="sos"), rng.normal(size=count)))
            * np.hanning(count)
            * rng.random(count) ** 2
        )
        add(out, float(at), rustle / np.abs(rustle).max() * 10 ** (rng.uniform(-62, -50) / 20), float(rng.uniform(-0.9, 0.9)))
    return out.astype(np.float32)


def ride(points: Points, beat: float) -> Sound:
    at, level = np.array(points).T
    return (10 ** (np.interp(np.arange(LENGTH) / RATE / beat, at, level) / 20)).astype(np.float32)


def loudness(sound: Sound) -> NDArray[np.float64]:
    """Power after the K weighting of ITU-R BS.1770, sample by sample."""
    shelf = (1.53512485958697, -2.69169618940638, 1.19839281085285, 1.0, -1.69065929318241, 0.73248077421585)
    high = (1.0, -2.0, 1.0, 1.0, -1.99004745483398, 0.99007225036621)
    return (np.asarray(sosfilt(np.array([shelf, high]), sound.astype(np.float64))) ** 2).sum(0)


def held_even(sound: Sound, target: float, beat: float) -> Sound:
    """The sound with a hand on its fader from the join to the end of the theme. Pauses stay pauses."""
    power = np.maximum(sosfiltfilt(butter(1, 1.2, fs=RATE, output="sos"), (sound**2).mean(0).astype(np.float64)), 1e-12)
    level = 10 * np.log10(power)
    when = np.interp(np.arange(LENGTH) / RATE / beat, (60.1, 60.6, 68, 68.6), (0, 1, 1, 0))
    turn = np.clip(target - level, -12, 12) * np.clip((level - target + 24) / 8, 0, 1) * when
    return np.asarray(sound * 10 ** (turn / 20), np.float32)


def mix(tracks: dict[str, Track], paths: dict[str, Path], beat: float) -> Sound:
    names = ("dry", "low", "hits", "fx", "near", "far", "great")
    bus = {name: np.zeros((2, LENGTH), np.float32) for name in names}
    for name in tracks:
        voice, sound = VOICES[name], np.load(paths[name])
        gain = voice.level - (0 if name == "fx" else loudest(sound, voice.struck))
        sound = sound * np.float32(10 ** (gain / 20))
        if name in EVEN:
            sound = held_even(sound, EVEN[name], beat)
        bus[
            (
                "hits"
                if name in ("drums", "timpani")
                else "fx" if name in ("fx", "keys", "lamp", "impact") else "low" if name in ("sub", "basses", "low brass", "pedal", "pulse") else "dry"
            )
        ] += sound
        for room in ("near", "far", "great"):
            bus[room] += sound * np.float32(getattr(voice, room))
    bus["dry"] += air()
    # The drums push the held bass down for a moment.
    beaten = np.abs(sosfilt(butter(2, 130, "lowpass", fs=RATE, output="sos"), bus["hits"])).max(0).astype(np.float32)
    bus["low"] *= 1 / (1 + 2.8 * np.minimum(follow(beaten, 0.002, 0.11), 0.6))
    # Tape on the drums: their peaks round off before the limiter sees them.
    bus["hits"] = np.tanh(bus["hits"] * 0.5) / np.float32(0.5)
    bus["great"] *= ride(GREAT, beat)
    wet = np.zeros((2, LENGTH), np.float32)
    for room, answer in rooms().items():
        wet += np.asarray(oaconvolve(bus[room], answer, axes=1))[:, :LENGTH].astype(np.float32)
    # The effects also have a room of their own, about 0.1 s long. It outlasts the cut before the click. The lamps are here too, so they ring across the gap before the join.
    close = rooms()["near"] * np.exp(-np.arange(rooms()["near"].shape[1]) / RATE / 0.040).astype(np.float32)
    bus["fx"] += 0.38 * np.asarray(oaconvolve(bus["fx"], close / np.sqrt((close**2).sum(1).mean()), axes=1))[:, :LENGTH].astype(np.float32)
    wet *= ride(HALL, beat)
    total = ((bus["dry"] + bus["low"]) * ride(BED, beat) + bus["hits"] + wet) * ride(STOPS, beat) + bus["fx"]
    total *= ride(SHAPE, beat)
    low = np.asarray(sosfiltfilt(butter(2, 65, fs=RATE, output="sos"), total), np.float32)
    total += low * (ride(LOWS, beat) - 1)
    # The lowest octaves in the middle, and all of it a little narrower than the players sit.
    middle, side = (total[0] + total[1]) / 2, (total[0] - total[1]) / 2
    side = 0.80 * np.asarray(sosfilt(butter(4, 95, "highpass", fs=RATE, output="sos"), side), np.float32)
    return np.stack([middle + side, middle - side])[:, : SECONDS * RATE]


def tilt(sound: Sound) -> Sound:
    """A fixed tone curve: weight at 80 Hz, less at 420 Hz where every section meets, and some presence and air."""
    spectrum = np.fft.rfft(sound, axis=1)
    pitch = np.maximum(np.fft.rfftfreq(sound.shape[1], 1 / RATE), 1)
    shape = np.zeros(len(pitch))
    for center, width, level in ((80, 0.9, 2.5), (420, 1.1, -3.0), (1900, 0.9, 1.5)):
        shape += level * np.exp(-((np.log2(pitch / center) / width) ** 2))
    for center, level in ((3500, 0.5), (7500, 6.0)):
        shape += level / (1 + (center / pitch) ** 3)
    shape -= 6 * np.maximum(np.log2(pitch / 15000), 0)
    return np.fft.irfft(spectrum * 10 ** (shape / 20), sound.shape[1], axis=1).astype(np.float32)


def master(sound: Sound, gain: float) -> Sound:
    """A slow compressor for the loudest passages, then a limiter that also sees the peaks between samples.

    It looks 14 ms ahead, half a period of the lowest D, so its gain cannot ripple between two crests and roughen the low notes.
    """
    sound = sound * np.float32(10 ** (gain / 20))
    # It listens above 110 Hz only, or the low stroke would push the orchestra down.
    heard = np.asarray(sosfilt(butter(2, 110, "highpass", fs=RATE, output="sos"), sound), np.float32)
    level = np.sqrt(follow((heard**2).mean(0), 0.030, 0.35))
    over = np.maximum(20 * np.log10(level + 1e-6) + 15, 0)
    sound = (sound * 10 ** (-over * 0.30 / 20)).astype(np.float32)
    ceiling = 10 ** (CEILING / 20)
    between = np.abs(resample_poly(sound, 4, 1, axis=1)).reshape(2, -1, 4).max((0, 2))
    squeeze = limiter(np.minimum(ceiling / np.maximum(between, 1e-9), 1).astype(np.float32), int(0.014 * RATE), 0.16)
    print(f"limiter: {20 * np.log10(squeeze.min()):.1f} dB at {squeeze.argmin() / RATE:.2f} s, {np.mean(squeeze < 0.9) * 100:.1f} % of the time over 1 dB")
    return np.clip(sound * squeeze, -ceiling, ceiling)


def main() -> None:
    tracks = read(sys.argv[2])
    for name in sorted({clip.file for clip in (*CLIPS.values(), PRESSES)}):
        if not (ROOT / "effects" / f"{name}.wav").exists():
            print(f"no {name}.wav: synthesized instead")
    beat = 60 / 72
    with ProcessPoolExecutor(8) as pool:
        # The longest first, so the last one does not wait alone.
        order = sorted(tracks, key=lambda n: -len(tracks[n].notes))
        paths = dict(zip(order, pool.map(stem, order, [tracks[n] for n in order]), strict=True))
    sound = tilt(mix(tracks, paths, beat))
    join = slice(int(61 * beat * RATE), int(67.8 * beat * RATE))
    gain = 1.8 + 0.691 - 10 * np.log10(loudness(sound)[join].mean())
    sound = master(sound, float(gain))
    power = loudness(sound)
    print("  ".join(f"{name} {-0.691 + 10 * np.log10(power[int(a * beat * RATE) : int(b * beat * RATE)].mean() + 1e-12):.1f}" for name, a, b in SCENES))
    fade = np.minimum((SECONDS * RATE - np.arange(sound.shape[1])) / (0.05 * RATE), 1)
    noise = np.random.default_rng(1).triangular(-1, 0, 1, sound.shape) / 2**23
    soundfile.write(sys.argv[3], (sound * fade + noise).T, RATE, subtype="PCM_24")


if __name__ == "__main__":
    main()
