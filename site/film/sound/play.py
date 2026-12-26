# /// script
# requires-python = ">=3.12"
# dependencies = ["mido", "numpy", "scipy", "soundfile"]
# ///
"""Play score.mid through the samplers and mix it: play.py AUDIO_DIR SCORE.mid OUT.wav

Most tracks go to sfizz with the SFZ files from instruments.py. The voices and a second string section come from
MuseScore_General.sf2 through FluidSynth. SFIZZ is the path of libsfizz where it is not installed.
"""

import ctypes
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from ctypes.util import find_library
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import mido
import numpy as np
import soundfile
from numpy.typing import NDArray
from scipy.signal import butter, fftconvolve, sosfilt

Sound = NDArray[np.floating]
# A sample position and a mido message, whose fields exist only at run time.
Events = list[tuple[int, Any]]
ROOT = Path(sys.argv[1]).resolve()
RATE, BLOCK = 48_000, 512
LENGTH = 1312 / 24
BEAT = 60 / 90
TOTAL = int((LENGTH + 0.5) * RATE)


@dataclass(frozen=True)
class Voice:
    """How one MIDI track sounds. `level` is the loudness of its loudest moments in dB, `early` starts slow attacks ahead of the beat."""

    source: str
    level: float
    pan: float = 0
    hall: float = 0.35
    early: float = 0
    low_cut: float = 30


# A number after "sf2:" is a General MIDI program, with its bank after the slash.
MIX: dict[str, tuple[Voice, ...]] = {
    "basses": (Voice("basses-long", -23, 0.35, 0.30, 0.05), Voice("sf2:43/0", -24, 0.25, 0.3, 0.03)),
    "cellos": (Voice("cellos-long", -22, 0.30, 0.35, 0.06), Voice("sf2:49/40", -24, 0.35, 0.4, 0.05)),
    "violas": (Voice("violas-long", -23, 0.12, 0.38, 0.06), Voice("sf2:49/30", -25, 0.1, 0.4, 0.05)),
    "violins": (
        Voice("violins-long", -19.5, -0.32, 0.42, 0.06, 150),
        Voice("sf2:49/20", -21, -0.45, 0.45, 0.05, 150),
        Voice("sf2:49/25", -23, -0.1, 0.45, 0.05, 150),
    ),
    "violins trem": (Voice("violins-trem", -25, -0.30, 0.5, 0.04, 150),),
    "violins spic": (Voice("violins-spic", -22, -0.38, 0.30, 0.012, 150), Voice("sf2:48/20", -28, -0.2, 0.35, 0.01, 150)),
    "violas spic": (Voice("violas-spic", -22.5, 0.10, 0.28, 0.012, 90), Voice("sf2:48/30", -29, 0.2, 0.3, 0.01, 90)),
    "cellos spic": (Voice("cellos-spic", -20.5, 0.32, 0.26, 0.012, 45), Voice("sf2:48/40", -28, 0.3, 0.3, 0.01, 45)),
    "basses spic": (Voice("basses-spic", -23, 0.38, 0.25, 0.012),),
    "horns": (Voice("horns", -18.5, -0.22, 0.50, 0.05, 70), Voice("sf2:60/0", -22, -0.35, 0.5, 0.03, 70)),
    "trombones": (Voice("trombones", -20, 0.24, 0.38, 0.04, 45), Voice("trombones-short", -24, 0.24, 0.35, 0.01, 45)),
    "trumpets": (Voice("trumpets", -20, 0.10, 0.42, 0.03, 140), Voice("sf2:56/0", -25, 0.2, 0.45, 0.02, 140)),
    "tuba": (Voice("tuba", -22, 0.30, 0.32, 0.04),),
    "choir": (Voice("sf2:52/0", -19.5, 0, 0.65, 0.08, 90), Voice("sf2:53/0", -24, 0, 0.7, 0.08, 90)),
    "choir high": (Voice("sf2:52/0", -20, 0, 0.65, 0.07, 180),),
    "organ": (Voice("organ", -24, 0, 0.45, 0.03, 60),),
    "organ pedal": (Voice("organ-pedal", -22, 0, 0.35, 0.03, 26),),
    "harp": (Voice("harp", -25, -0.45, 0.50, 0, 60),),
    "glock": (Voice("glock", -27, -0.18, 0.60, 0, 300),),
    "marimba": (Voice("marimba", -24, 0.18, 0.40),),
    "bells": (Voice("sf2:14/0", -22, 0.08, 0.55),),
    "timpani": (Voice("sf2:47/0", -16, 0.12, 0.34),),
    "drums": (Voice("drums", -5, 0, 0.26),),
    "sub": (Voice("sine", -21, 0, 0),),
    "fx": (Voice("fx", -10.5, 0, 0.14, 0, 22),),
}

# The conductor: (beat, dB) for the whole orchestra.
SHAPE = (
    (0, 0),
    (4, 1),
    (8, -1),
    (13, -1),
    (14, -2),
    (20, -2),
    (22.9, 0.5),
    (24, 0),
    (26, -3.5),
    (28, -2),
    (32, -1),
    (37, -0.5),
    (38, -4),
    (39.9, 0),
    (40, 2),
    (47.5, 1),
    (48, -4),
    (55, -5),
    (56, -6),
    (60.4, -3),
    (60.5, -1.5),
    (63.9, -1),
    (64, -6),
    (65.9, -6),
    (66, -5),
    (67.9, -1),
    (68, 2),
    (75.9, 1),
    (76, 2.5),
    (80, 0),
)


def library() -> ctypes.CDLL:
    path = os.environ.get("SFIZZ") or find_library("sfizz")
    if path is None:
        raise SystemExit("libsfizz is not installed. Install it, or set SFIZZ to the library's path.")
    lib = ctypes.CDLL(path)
    pointer, number = ctypes.c_void_p, ctypes.c_int
    lib.sfizz_create_synth.restype = pointer
    lib.sfizz_load_file.argtypes, lib.sfizz_load_file.restype = [pointer, ctypes.c_char_p], ctypes.c_bool
    lib.sfizz_set_sample_rate.argtypes = [pointer, ctypes.c_float]
    lib.sfizz_render_block.argtypes = [pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_float)), number, number]
    for name in ("set_samples_per_block", "set_num_voices"):
        getattr(lib, f"sfizz_{name}").argtypes = [pointer, number]
    for name in ("send_note_on", "send_note_off", "send_cc"):
        getattr(lib, f"sfizz_{name}").argtypes = [pointer, number, number, number]
    for name in ("free", "enable_freewheeling"):
        getattr(lib, f"sfizz_{name}").argtypes = [pointer]
    return lib


def timeline(track: mido.MidiTrack, ticks: int, early: float) -> Events:
    now, out = 0, []
    for message in track:
        now += message.time
        if not message.is_meta:
            out.append((max(int((now / ticks * BEAT - early) * RATE), 0), message))
    return out


def sampled(lib: ctypes.CDLL, name: str, events: Events) -> Sound:
    synth = lib.sfizz_create_synth()
    lib.sfizz_set_sample_rate(synth, RATE)
    lib.sfizz_set_samples_per_block(synth, BLOCK)
    lib.sfizz_set_num_voices(synth, 256)
    lib.sfizz_enable_freewheeling(synth)
    if not lib.sfizz_load_file(synth, str(ROOT / "sfz" / f"{name}.sfz").encode()):
        raise SystemExit(f"sfizz could not load {name}.sfz")
    out = np.zeros((2, TOTAL // BLOCK * BLOCK), np.float32)
    lib.sfizz_send_cc(synth, 0, 11, 127)
    at = 0
    for start in range(0, out.shape[1], BLOCK):
        while at < len(events) and events[at][0] < start + BLOCK:
            when, message = events[at]
            delay = max(when - start, 0)
            if message.type == "note_on":
                lib.sfizz_send_note_on(synth, delay, message.note, message.velocity)
            elif message.type == "note_off":
                lib.sfizz_send_note_off(synth, delay, message.note, 0)
            at += 1
        rows = (ctypes.POINTER(ctypes.c_float) * 2)(*(out[c, start:].ctypes.data_as(ctypes.POINTER(ctypes.c_float)) for c in range(2)))
        lib.sfizz_render_block(synth, rows, 2, BLOCK)
    lib.sfizz_free(synth)
    return out


def soundfont(program: int, bank: int, events: Events) -> Sound:
    # One tick per sample block of 1/4800 s keeps the timing exact without a tempo map.
    file = mido.MidiFile(ticks_per_beat=4800)
    track = mido.MidiTrack(
        [mido.MetaMessage("set_tempo", tempo=1_000_000), mido.Message("control_change", control=0, value=bank), mido.Message("program_change", program=program)]
    )
    file.tracks.append(track)
    now = 0
    for when, message in events:
        if message.type == "control_change":
            continue
        tick = round(when / RATE * 4800)
        track.append(message.copy(time=max(tick - now, 0)))
        now = max(tick, now)
    with tempfile.TemporaryDirectory() as folder:
        score, wav = Path(folder) / "track.mid", Path(folder) / "track.wav"
        file.save(score)
        subprocess.run(
            [
                "fluidsynth",
                "-ni",
                "-q",
                "-R",
                "0",
                "-C",
                "0",
                "-g",
                "0.5",
                "-o",
                "synth.midi-bank-select=gs",
                "-O",
                "float",
                "-T",
                "wav",
                "-r",
                str(RATE),
                "-F",
                str(wav),
                str(ROOT / "sf/MuseScore_General.sf2"),
                str(score),
            ],
            check=True,
            timeout=120,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        sound, _ = soundfile.read(wav, dtype="float32", always_2d=True)
    return fit(np.asarray(sound.T, np.float32))


def fit(sound: Sound) -> Sound:
    out = np.zeros((2, TOTAL), np.float32)
    count = min(TOTAL, sound.shape[1])
    out[:, :count] = sound[:, :count]
    return out


def sine(events: Events) -> Sound:
    out, held = np.zeros(TOTAL), {}
    for when, message in events:
        if message.type == "note_on":
            held[message.note] = (when, message.velocity)
        elif message.type == "note_off" and message.note in held:
            start, velocity = held.pop(message.note)
            t = np.arange(min(when, TOTAL) - start) / RATE
            shape = np.minimum(1, t / 0.5) * np.minimum(1, (t[-1] - t) / 0.4)
            wave = np.sin(2 * np.pi * 440 * 2 ** ((message.note - 69) / 12) * t)
            out[start : start + len(t)] += velocity / 127 * shape * np.tanh(1.4 * wave)
    return np.stack([out, out]).astype(np.float32)


def expression(events: Events) -> Sound:
    """CC 11 as a gain curve, applied here so both samplers follow it alike."""
    points = [(when, message.value / 127) for when, message in events if message.type == "control_change" and message.control == 11]
    if not points:
        return np.ones(TOTAL, np.float32)
    return (np.interp(np.arange(TOTAL), [x for x, _ in points], [y for _, y in points]) ** 1.5).astype(np.float32)


def loud(sound: Sound) -> float:
    """RMS in dB of the loudest tenth of the 400 ms blocks that hold any sound."""
    size = int(0.4 * RATE)
    blocks = (sound[:, : sound.shape[1] // size * size].reshape(2, -1, size) ** 2).mean((0, 2))
    blocks = np.sort(blocks[blocks > 1e-9])
    return float(10 * np.log10(blocks[-max(len(blocks) // 10, 1) :].mean())) if len(blocks) else -120.0


def hall(seconds: float = 3.1) -> Sound:
    """An impulse response for a large hall: a few early reflections, then noise that loses its highs as it fades."""
    rng = np.random.default_rng(17)
    count = int(seconds * 1.25 * RATE)
    t = np.arange(count) / RATE
    out = np.zeros((2, count))
    for side in range(2):
        for low, high, time in ((40, 250, 1.10), (250, 1200, 1.0), (1200, 3800, 0.74), (3800, 11000, 0.42)):
            sos = butter(2, (low, high), "bandpass", fs=RATE, output="sos")
            out[side] += sosfilt(sos, rng.normal(size=count)) * 10 ** (-3 * t / (seconds * time))
        out[side] *= 1 - np.exp(-np.maximum(t - 0.024, 0) * 55)
        for _ in range(14):
            out[side, int((0.012 + 0.075 * rng.random()) * RATE)] += rng.choice((-1, 1)) * rng.uniform(1.5, 4)
    return (out / np.sqrt((out**2).sum(1, keepdims=True))).astype(np.float32)


def limit(sound: Sound, ceiling: float) -> Sound:
    """Look-ahead limiter: 4 ms ahead, 120 ms to recover."""
    ahead = int(0.004 * RATE)
    need = np.minimum(1, ceiling / np.maximum(np.abs(sound).max(0), 1e-9))
    size = 48
    blocks = np.array([need[i : i + size].min() for i in range(0, len(need), size)])
    reach = ahead // size + 1
    held = np.array([blocks[max(i - 1, 0) : i + reach + 1].min() for i in range(len(blocks))])
    gain, back = np.empty_like(held), np.exp(-size / (0.12 * RATE))
    level = 1.0
    for i, target in enumerate(held):
        level = min(target, 1 - (1 - level) * back)
        gain[i] = level
    smooth = np.interp(np.arange(len(need)), (np.arange(len(gain)) + 0.5) * size, gain)
    return np.clip(sound * smooth, -ceiling, ceiling).astype(np.float32)


def glue(sound: Sound, threshold: float, ratio: float) -> Sound:
    """A slow bus compressor, 25 ms attack and 260 ms release."""
    size = 480
    power = np.sqrt((sound[:, : sound.shape[1] // size * size].reshape(2, -1, size) ** 2).mean((0, 2)) + 1e-12)
    level, gains = 0.0, []
    for value in 20 * np.log10(power):
        want = max(value - threshold, 0) * (1 - 1 / ratio)
        level += (want - level) * (1 - np.exp(-size / RATE / (0.025 if want > level else 0.26)))
        gains.append(-level)
    curve = np.interp(np.arange(sound.shape[1]), (np.arange(len(gains)) + 0.5) * size, gains)
    return (sound * 10 ** (curve / 20)).astype(np.float32)


def brighten(sound: Sound) -> Sound:
    """Clear a little of the low middle and open the top."""
    f = np.fft.rfftfreq(sound.shape[1], 1 / RATE)

    def shelf(center: float, gain: float) -> NDArray[np.float64]:
        return gain / (1 + (center / np.maximum(f, 1)) ** 2)

    bell = -2.2 * np.exp(-((np.log2(np.maximum(f, 1) / 420) / 0.8) ** 2))
    return np.fft.irfft(np.fft.rfft(sound) * 10 ** ((bell + shelf(2600, 3.5) + shelf(7500, 4.5)) / 20), sound.shape[1]).astype(np.float32)


def main() -> None:
    lib = library()
    file = mido.MidiFile(sys.argv[2])
    parts = {track.name: track for track in file.tracks[1:]}
    unknown = set(parts) - set(MIX)
    if unknown:
        raise SystemExit(f"No voice for {sorted(unknown)}")

    def render(job: tuple[str, Voice]) -> tuple[str, Voice, Sound]:
        name, voice = job
        events = timeline(parts[name], file.ticks_per_beat, voice.early)
        if voice.source == "sine":
            sound = sine(events)
        elif voice.source.startswith("sf2:"):
            program, bank = voice.source[4:].split("/")
            sound = soundfont(int(program), int(bank), events)
        else:
            sound = fit(sampled(lib, voice.source, events))
        return name, voice, sound * expression(events)

    jobs = [(name, voice) for name in parts for voice in MIX[name]]
    dry, wet = np.zeros((2, TOTAL), np.float32), np.zeros((2, TOTAL), np.float32)
    effects = np.zeros((2, TOTAL), np.float32)
    with ThreadPoolExecutor(6) as pool:
        for name, voice, sound in pool.map(render, jobs):
            level = loud(sound)
            if level < -90:
                raise SystemExit(f"{name} ({voice.source}) is silent")
            sound = sosfilt(butter(2, voice.low_cut, "highpass", fs=RATE, output="sos"), sound) * 10 ** ((voice.level - level) / 20)
            angle = (voice.pan + 1) * np.pi / 4
            sound = np.stack([sound[0] * np.cos(angle), sound[1] * np.sin(angle)]) * np.sqrt(2)
            (effects if name == "fx" else dry)[:] += sound.astype(np.float32)
            wet += (sound * voice.hall).astype(np.float32)
            print(f"{name:14s} {voice.source:16s} {level:6.1f} dB -> {voice.level}", flush=True)
    response = hall()
    room = np.stack([fftconvolve(wet[c], response[c])[:TOTAL] for c in range(2)]) * 1.25
    # The hall is shut off too for the beat before the click, so it lands in silence.
    t = np.arange(TOTAL) / RATE / BEAT
    hush = 1 - 0.965 * np.clip((t - 22.97) / 0.10, 0, 1) * np.clip((24.0 - t) / 0.02, 0, 1)
    ride = 10 ** (np.interp(t, [beat for beat, _ in SHAPE], [level for _, level in SHAPE]) / 20)
    mix = brighten((dry + room) * hush * ride + effects * np.where(t < 23, 0.55, 1))
    mix = glue(mix.astype(np.float32), -13, 1.5)
    mix = limit(mix * 10 ** (-3.5 / 20), 10 ** (-1.2 / 20))
    fade = np.clip((LENGTH - np.arange(TOTAL) / RATE) / 1.6, 0, 1) ** 1.3
    soundfile.write(sys.argv[3], (mix * fade)[:, : int(LENGTH * RATE)].T, RATE, "PCM_24")


main()
