"""Voices without recordings: analogue-style synthesizers and the sound effects."""

from collections.abc import Callable

import numpy as np
from numpy.typing import NDArray
from scipy.signal import butter, resample_poly, sosfilt

# isort: split
from dsp import RATE, Sound, ladder, low_pass, saws
from sections import LENGTH, Track

Wave = NDArray[np.float64]


def hertz(note: float) -> float:
    return float(440 * 2 ** ((note - 69) / 12))


def add(out: Sound, at: float, sound: NDArray[np.floating], pan: float = 0.0) -> None:
    """Mix a mono or stereo sound in at a time in seconds."""
    if sound.ndim == 1:
        angle = (pan + 1) * np.pi / 4
        sound = np.stack([sound * np.cos(angle), sound * np.sin(angle)]) * np.sqrt(2)
    first = round(at * RATE)
    skip = max(-first, 0)
    count = min(sound.shape[1] - skip, out.shape[1] - max(first, 0))
    if count > 0:
        out[:, max(first, 0) : max(first, 0) + count] += sound[:, skip : skip + count].astype(np.float32)


def adsr(count: int, held: float, attack: float, decay: float, sustain: float, release: float) -> Wave:
    t = np.arange(count) / RATE
    level = np.minimum(t / attack, 1) * (sustain + (1 - sustain) * np.exp(-np.maximum(t - attack, 0) / decay))
    return level * np.exp(-np.maximum(t - held, 0) / release)


def band(sound: Wave, low: float, high: float, order: int = 2) -> Wave:
    return np.asarray(sosfilt(butter(order, (low, high), "bandpass", fs=RATE, output="sos"), sound))


def noise(seconds: float, rng: np.random.Generator) -> Wave:
    return rng.normal(size=int(seconds * RATE))


def swept(sound: Wave, centers: Wave, width: float) -> Wave:
    """Band-pass with a moving centre and `width` in octaves, by crossfading filtered blocks."""
    size = 2048
    out, window = np.zeros(len(sound) + size), np.hanning(size)
    pitches = np.fft.rfftfreq(size, 1 / RATE)
    for start in range(0, len(sound) - size, size // 2):
        away = np.log2(np.maximum(pitches, 1) / float(centers[start + size // 2])) / width
        out[start : start + size] += window * np.fft.irfft(np.fft.rfft(sound[start : start + size]) * np.exp(-(away**2)), size)
    return out[: len(sound)]


def slow(count: int, every: float, rng: np.random.Generator) -> Wave:
    """Smooth random movement, about -1 to 1, with a new direction every `every` seconds."""
    points = rng.normal(size=int(count / RATE / every) + 5) * 0.6
    t = np.arange(count) / RATE / every + 1
    k, f = t.astype(int), t % 1
    a, b, c, d = points[k - 1], points[k], points[k + 1], points[k + 2]
    return b + 0.5 * f * (c - a + f * (2 * a - 5 * b + 4 * c - d + f * (3 * (b - c) + d - a)))


def unison(note: float, count: int, voices: int, cents: float, spread: float, rng: np.random.Generator, bend: Wave | None = None) -> Sound:
    """Detuned saws at twice the sample rate, then brought down."""
    line = np.full(count * 2, hertz(note))
    if bend is not None:
        line = line * 2 ** (np.repeat(bend, 2) / 12)
    line = line * 2 ** (np.repeat(slow(count, 0.8, rng), 2)[: count * 2] * 3 / 1200)
    detune = 2 ** (np.linspace(-1, 1, voices) * cents / 1200) if voices > 1 else np.ones(1)
    pans = np.linspace(-1, 1, voices)[rng.permutation(voices)] * spread if voices > 1 else np.zeros(1)
    return saws(line.astype(np.float32), detune.astype(np.float32), rng.random(voices).astype(np.float32), pans.astype(np.float32), RATE * 2) / np.sqrt(voices)


def pulse(track: Track, seed: int) -> Sound:
    """The machine under the orchestra: short notes from two saws and a square an octave down, through a ladder filter."""
    rng = np.random.default_rng(seed)
    out = np.zeros((2, LENGTH), np.float32)
    bright = track.curve(74, 0.4)
    for note in track.notes:
        count = int((note.length + 0.12) * RATE)
        raw = unison(note.pitch, count, 3, 7, 0.35, rng)
        t = np.arange(count * 2) / RATE / 2
        square = np.sign(np.sin(2 * np.pi * hertz(note.pitch - 12) * t + 0.3)) * 0.45
        mix = raw * 0.6 + square.astype(np.float32)
        base = 90 * 2 ** (5.2 * float(bright[min(int(note.start * RATE), LENGTH - 1)]))
        cutoff = base * 2 ** (2.6 * note.loud * np.exp(-t / 0.055))
        sound = ladder(mix.astype(np.float32), cutoff.astype(np.float32), 1.5, 1.3, RATE * 2)
        sound = resample_poly(sound, 1, 2, axis=1)[:, :count] * adsr(count, note.length, 0.002, 0.11, 0.30, 0.03) * (0.35 + 0.65 * note.loud)
        add(out, note.start, sound)
    return out


def poly(track: Track, seed: int) -> Sound:
    """A wide, slow string machine."""
    rng = np.random.default_rng(seed)
    out = np.zeros((2, LENGTH), np.float32)
    dynamics = track.curve(1, 1.0)
    for note in track.notes:
        count = int((note.length + 1.6) * RATE)
        raw = unison(note.pitch, count, 7, 11, 1.0, rng)
        sound = resample_poly(raw, 1, 2, axis=1)[:, :count]
        add(out, note.start, sound * adsr(count, note.length, 0.35, 1.0, 0.9, 0.45) * note.loud)
    return np.asarray(low_pass(out, (260 * 2 ** (4.4 * dynamics)).astype(np.float32), 1.1) * 10 ** (-18 * (1 - dynamics) / 20), np.float32)


def sub(track: Track, seed: int) -> Sound:
    """A sine with a little of its second and third harmonic, so small speakers hear it too."""
    out = np.zeros((2, LENGTH), np.float32)
    for note in track.notes:
        count = int((note.length + 0.8) * RATE)
        t = np.arange(count) / RATE
        wave = np.sin(2 * np.pi * hertz(note.pitch) * t)
        wave = wave + 0.22 * np.sin(4 * np.pi * hertz(note.pitch) * t + 0.4) + 0.09 * np.sin(6 * np.pi * hertz(note.pitch) * t)
        add(out, note.start, wave * adsr(count, note.length, 0.06, 1.5, 0.85, 0.16) * note.loud)
    return np.asarray(out * 10 ** (-24 * (1 - track.curve(1, 1.0)) / 20), np.float32)


def lamp(track: Track, seed: int) -> Sound:
    """A tone like a lamp coming on: glass partials that beat, over a filament hum. Each note ends where the next voice needs it.

    Notes that carry a bend controller (12) slide to the nearest D as the controller rises.
    """
    rng = np.random.default_rng(seed)
    out = np.zeros((2, LENGTH), np.float32)
    bend = track.curve(12, 0.0)
    for note in track.notes:
        count = int((note.length + 2.6) * RATE)
        first = int(note.start * RATE)
        goal = min((n for n in range(note.pitch - 6, note.pitch + 7) if n % 12 == 2), key=lambda n: abs(n - note.pitch))
        line = hertz(note.pitch) * 2 ** (np.interp(np.arange(count) + first, np.arange(LENGTH), bend) * (goal - note.pitch) / 12)
        turn = 2 * np.pi * np.cumsum(line) / RATE
        t = np.arange(count) / RATE
        side = np.zeros((2, count))
        for ratio, level, fall in ((1, 1.0, 9.0), (2.002, 0.42, 5.0), (3.01, 0.20, 3.0), (4.17, 0.10, 1.4), (5.43, 0.06, 0.7), (6.8, 0.035, 0.35)):
            for ear in range(2):
                beat = 1 + 0.0004 * (rng.random() - 0.5)
                side[ear] += level * np.sin(turn * ratio * beat + rng.random() * 6) * np.exp(-t / fall)
        filament = np.tanh(3 * np.sin(turn / 4)) * 0.10 * np.exp(-t / 1.2) * (1 + 0.5 * slow(count, 0.06, rng))
        glow = np.minimum(t / 0.030, 1) * np.exp(-np.maximum(t - note.length, 0) / 0.5)
        pan = -0.62 if note.pitch % 12 in (9, 10, 0) else 0.62 if note.pitch % 12 in (7, 5, 4) else 0.0
        middle = 1 - np.interp(np.arange(count) + first, np.arange(LENGTH), bend)
        angle = (pan * middle + 1) * np.pi / 4
        # Both lamps strike alike. The stem under each answers two octaves below its note.
        base = hertz(note.pitch - 24) if pan else 0
        strike = band(np.random.default_rng(7).normal(size=count), 2000, 9000) * np.exp(-t / 0.004) * 0.8
        # The stem is 140 m of ice: its answer sinks as it travels down, and comes back from the ground 0.31 s later.
        sink = 2 * np.pi * np.cumsum(base * (1 + 0.5 * np.exp(-t / 0.10))) / RATE
        stem = (np.sin(sink) + 0.5 * np.sin(2 * sink + 1) + 0.35 * np.sin(3.02 * sink)) * np.exp(-t / 0.55) * np.minimum(t / 0.006, 1)
        strike = strike + 1.1 * stem if pan else 0 * t
        add(out, note.start, strike * note.loud, pan)
        add(out, note.start + 0.31, np.convolve(strike, np.ones(24) / 24, "same") * note.loud * 0.4, -pan * 0.3)
        add(out, note.start, (side + filament) * np.stack([np.cos(angle), np.sin(angle)]) * glow * note.loud)
    return out


def slide(track: Track, seed: int) -> Sound:
    """The two stems filling with light. The C voices rise on the left and the E voices on the right; in the last 0.8 s all of them
    slide to the D between them and to the middle, and arrive as their notes end."""
    rng = np.random.default_rng(seed)
    out = np.zeros((2, LENGTH), np.float32)
    for note in track.notes:
        count = int(note.length * RATE)
        goal = min((n for n in range(note.pitch - 6, note.pitch + 7) if n % 12 == 2), key=lambda n: abs(n - note.pitch))
        t = np.arange(count) / RATE
        share, home = t / note.length, 0.75 if goal < note.pitch else -0.75
        for _ in range(2):
            path = np.clip((t - note.length + 0.8 + rng.uniform(0, 0.08)) / 0.70, 0, 1)
            path = path * path * (3 - 2 * path)
            raw = unison(note.pitch + rng.normal() * 0.06, count, 3, 7, 0.0, rng, path * (goal - note.pitch))
            mouth = 240 * 2 ** (2.6 * share**1.7 + 0.25 * slow(count, 0.3, rng))
            sound = resample_poly(ladder(raw, np.repeat(mouth, 2)[: count * 2].astype(np.float32), 3.3, 0.9, RATE * 2), 1, 2, axis=1)[:, :count].mean(0)
            angle = (home * (1 - path) + 1) * np.pi / 4
            level = (0.06 + 0.34 * share**3) * np.minimum(t / 0.05, 1) * np.minimum((note.length - t) / 0.012, 1) * note.loud
            add(out, note.start, np.stack([sound * np.cos(angle), sound * np.sin(angle)]) * level)
    return out


def tick(_: float, __: np.random.Generator) -> Wave:
    """The small hard edge under each agent's note, the same every time."""
    t = np.arange(int(0.05 * RATE)) / RATE
    return band(np.random.default_rng(5).normal(size=len(t)), 3200, 12000) * np.exp(-t / 0.0014)


def ring(modes: tuple[tuple[float, float, float], ...], seconds: float, rng: np.random.Generator) -> Wave:
    """A struck object: frequency, level and fall time in milliseconds of each mode."""
    t = np.arange(int(seconds * RATE)) / RATE
    return np.sum([level * np.sin(2 * np.pi * f * t + rng.random()) * np.exp(-t / (fall / 1000)) for f, level, fall in modes], axis=0)


def wind(seconds: float, rng: np.random.Generator) -> Wave:
    """Air over open ice: a low body, and a whistle that rises with each gust."""
    count = int(seconds * RATE)
    sides = []
    gust = 0.5 + 0.5 * slow(count, 2.3, rng)
    for _ in range(2):
        own = np.clip(gust + 0.25 * slow(count, 0.9, rng), 0.05, 1.6)
        whistle = swept(noise(seconds, rng), 380 * 2 ** (1.1 * own + 0.25 * slow(count, 0.5, rng)), 0.22) * own**2
        body = swept(noise(seconds, rng), 150 * 2 ** (0.8 * own), 0.9) * own
        snow = band(noise(seconds, rng), 3500, 9000) * own**3 * 0.10
        sides.append(body + 0.4 * whistle + 1.2 * snow)
    edge = np.minimum(np.arange(count) / RATE / 1.6, 1) * np.minimum((count - np.arange(count)) / RATE / 0.7, 1)
    return np.stack(sides) * edge


def rush(seconds: float, rng: np.random.Generator) -> Wave:
    """Air at speed for the flight, opening from the middle to both sides."""
    count = int(seconds * RATE)
    t = np.linspace(0, 1, count)
    sides = []
    for _ in range(2):
        flutter = 1 + 0.35 * slow(count, 0.09, rng)
        sides.append(swept(noise(seconds, rng), 260 * 2 ** (2.4 * t + 0.4 * slow(count, 0.6, rng)), 0.8) * flutter + 0.6 * band(noise(seconds, rng), 45, 160))
    wide = np.stack(sides)
    middle = wide.mean(0)
    return (middle + (wide - middle) * np.minimum(t * 6, 1)) * np.minimum(t * 5, 1) * (0.6 + 0.4 * t) * np.minimum((1 - t) * count / RATE / 0.05, 1)


def race(seconds: float, rng: np.random.Generator) -> Wave:
    """Light running through ice: cracks that come closer together and brighter as it speeds up, from the far left to the middle.

    High pitches travel faster in an ice sheet. A crack nearby is a snap, and one far away arrives as a short falling chirp.
    """
    count = int(seconds * RATE)
    out = np.zeros((2, count + RATE))
    at = 0.0
    while at < seconds - 0.05:
        share, away = at / seconds, float(rng.random()) ** 1.3
        span, top, low = 0.004 + 0.045 * away, rng.uniform(3500, 9000), rng.uniform(500, 1300) * 2 ** (0.8 * share)
        t = np.arange(int(span * RATE)) / RATE
        spread = np.sin(2 * np.pi * np.cumsum(low * (span / (t * (1 - np.sqrt(low / top)) + span * np.sqrt(low / top))) ** 2) / RATE) * (1 - t / span) ** 1.5
        burst = rng.normal(size=int(rng.uniform(0.0004, 0.0040) * RATE)) * rng.random()
        burst[0] += 1
        sound = np.convolve(np.convolve(burst, np.ones(1 + int(5 * away)) / (1 + int(5 * away))), spread)
        angle = (np.clip(-0.9 * np.cos(np.pi * share * 1.5) + rng.normal() * 0.35, -1, 1) + 1) * np.pi / 4
        first = int(at * RATE)
        out[:, first : first + len(sound)] += (
            sound
            / np.abs(sound).max()
            * np.array([[np.cos(angle)], [np.sin(angle)]])
            * rng.uniform(0.15, 1.0) ** 1.5
            * (0.45 - 0.2 * away)
            * (0.35 + 0.65 * share)
        )
        at += (rng.exponential(0.7) + 0.2) * (0.30 * (1 - share) + 0.035)
    # The far cracks are only their lowest part: slow falling booms under everything.
    for at in np.arange(0.4, seconds - 0.8, 0.62) + rng.uniform(-0.15, 0.15, len(np.arange(0.4, seconds - 0.8, 0.62))):
        t = np.arange(int(0.6 * RATE)) / RATE
        boom = np.sin(2 * np.pi * np.cumsum(52 + 45 * np.exp(-t / 0.03)) / RATE) * np.minimum(t / 0.004, 1) * np.exp(-t / 0.16)
        angle = (rng.uniform(-0.8, 0.8) + 1) * np.pi / 4
        out[:, int(at * RATE) : int(at * RATE) + len(t)] += boom * np.array([[np.cos(angle)], [np.sin(angle)]]) * rng.uniform(0.15, 0.4)
    # Between the cracks the sheet itself sings: noise through a narrow gap that climbs two octaves on A.
    t = np.linspace(0, 1, count)
    song = sum(swept(noise(seconds, rng), 220 * k * 2 ** (2 * t + 0.02 * slow(count, 0.4, rng)), 0.05) / k for k in (1, 2, 3))
    song = np.asarray(song) / np.abs(song).max() * (0.25 + 0.75 * t) * np.minimum(t * 12, 1) * np.minimum((1 - t) * 40, 1)
    angle = (np.clip(-0.9 * np.cos(np.pi * t * 1.5), -1, 1) + 1) * np.pi / 4
    out[:, :count] += 0.6 * song * np.stack([np.cos(angle), np.sin(angle)])
    return out


def groan(seconds: float, rng: np.random.Generator) -> Wave:
    """The ice sheet settling: a deep bowed tone that slips."""
    count = int(seconds * RATE)
    t = np.arange(count) / RATE
    line = 58 * 2 ** (0.35 * slow(count, 0.55, rng) - 0.5 * t / seconds)
    turn = 2 * np.pi * np.cumsum(line) / RATE
    rub = 1 + 0.8 * np.sign(np.sin(turn * 0.25 + 2 * slow(count, 0.2, rng)))
    body = sum(np.sin(turn * k + k) / k**0.9 for k in range(1, 14))
    sound = band(np.asarray(body) * rub, 50, 900) + 0.15 * band(noise(seconds, rng)[:count] * np.maximum(np.sin(turn * 0.5), 0) ** 6, 300, 2400)
    shape = np.sin(np.pi * np.minimum(t / seconds, 1)) ** 1.5
    return np.stack([sound, np.roll(sound, 190)]) * shape


def plug_air(seconds: float, rng: np.random.Generator) -> Wave:
    """A cable sleeve gliding over dry snow: thousands of grains, as many and as bright as the plug is fast, over a breath of air."""
    count = int(seconds * RATE)
    t = np.linspace(0, 1, count)
    pace = np.minimum(t / 0.12, 1) * (0.55 + 0.45 * np.cos(np.pi * np.clip((t - 0.35) / 0.65, 0, 1))) + 0.06
    # Fine friction is noise that never settles; now and then a coarser grain gives way.
    fine = np.stack([noise(seconds, rng) * np.abs(noise(seconds, rng)) for _ in range(2)]) * pace * (1 + 0.5 * slow(count, 0.03, rng))
    grains = np.zeros((2, count + RATE // 10))
    for at in rng.random(int(60 * seconds)):
        span, place = int(rng.uniform(0.003, 0.014) * RATE), float(np.clip(rng.normal(0, 0.5) * (1 - at), -1, 1))
        grain, first = np.convolve(rng.normal(size=span), np.ones(4) / 2, "same") * np.hanning(span), int(at * count)
        angle = (place + 1) * np.pi / 4
        grains[:, first : first + span] += grain * 1.4 * rng.random() * float(pace[first]) * np.array([[np.cos(angle)], [np.sin(angle)]])
    snow = np.asarray(sosfilt(butter(2, (3000, 11000), "bandpass", fs=RATE, output="sos"), fine + grains[:, :count]))
    air = np.stack([swept(noise(seconds, rng), 420 * 2 ** (0.9 * pace), 0.7) for _ in range(2)]) * pace
    return (0.55 * snow / np.sqrt((snow**2).mean()) + 1.1 * air / np.sqrt((air**2).mean())) * np.minimum((1 - t) * 20, 1)


def click(_: float, rng: np.random.Generator) -> Wave:
    """A USB-C plug seating: the steel shell meets the port, the latch springs in 10.4 ms later, and the case answers briefly.

    No part has one clear pitch, so it stays metal and not wood.
    """
    out = np.zeros(int(0.16 * RATE))
    for at, level, low, high, fall in (
        (0.0, 0.15, 2600, 14000, 0.0010),
        (0.0031, 0.10, 3600, 9000, 0.0014),
        (0.0104, 1.0, 1300, 12000, 0.0016),
        (0.0127, 0.45, 3000, 15000, 0.0010),
    ):
        t = np.arange(int(0.09 * RATE)) / RATE
        # Steel this small rings at many unrelated pitches for a few milliseconds.
        modes = tuple((float(rng.uniform(low, high)), float(rng.uniform(0.15, 0.5)), float(rng.uniform(1.2, 4.5))) for _ in range(14))
        tick = band(rng.normal(size=len(t)), low, high) * np.exp(-t / fall) * 1.5 + ring(modes, 0.09, rng)
        first = int(at * RATE)
        out[first : first + len(t)] += tick / np.abs(tick).max() * level
    t = np.arange(len(out)) / RATE
    thud = band(rng.normal(size=len(t)), 110, 420) * np.exp(-np.maximum(t - 0.0104, 0) / 0.012) * np.clip((t - 0.0104) / 0.0015, 0, 1)
    case = ring(((271, 0.6, 16), (388, 0.7, 13), (545, 0.4, 9)), 0.16, rng) * np.clip((t - 0.0104) / 0.0012, 0, 1)
    return (out + 0.16 * thud / np.abs(thud).max() + 0.24 * case[: len(out)]) * np.minimum((0.16 - t) / 0.05, 1)


def touch(_: float, rng: np.random.Generator) -> Wave:
    """A snow crystal meeting glass: a few grains of ice within 40 ms, with almost no weight."""
    out = np.zeros(int(0.30 * RATE))
    for at, level in ((0.0, 1.0), (0.0047, 0.5), (0.0113, 0.7), (0.0205, 0.3), (0.0388, 0.2)):
        t = np.arange(int(0.05 * RATE)) / RATE
        modes = tuple((float(rng.uniform(4500, 13000)), float(rng.uniform(0.2, 0.6)), float(rng.uniform(1, 5))) for _ in range(6))
        tick = band(rng.normal(size=len(t)), 4000, 15000) * np.exp(-t / 0.0007) + ring(modes, 0.05, rng)
        first = int(at * RATE)
        out[first : first + len(t)] += tick / np.abs(tick).max() * level
    # Ice is softer than it looks: no hard front, and a breath of powder after it.
    t = np.arange(len(out)) / RATE
    powder = band(rng.normal(size=len(t)), 5000, 14000) * np.minimum(t / 0.004, 1) * np.exp(-t / 0.035) * 0.05
    return np.convolve(out, np.hanning(16) / 7.5, "same") + powder


def graze(_: float, rng: np.random.Generator) -> Wave:
    t = np.arange(int(0.12 * RATE)) / RATE
    return band(rng.normal(size=len(t)), 2800, 9000) * np.exp(-(((t - 0.05) / 0.018) ** 2)) * (1 + np.sin(2 * np.pi * 210 * t))


def enter(_: float, rng: np.random.Generator) -> Wave:
    """What the wide key hits: the case under it and the desk under that."""
    t = np.arange(int(0.45 * RATE)) / RATE
    return ring(((88, 1.5, 55), (131, 1.3, 38), (208, 1.1, 22), (437, 0.7, 12), (720, 0.3, 7)), 0.45, rng) * np.minimum(t / 0.0008, 1) + band(
        rng.normal(size=len(t)), 300, 1600
    ) * np.exp(-t / 0.005)


def hum(seconds: float, rng: np.random.Generator) -> Wave:
    """Current entering the box: a relay closes, and the overtones of the orchestra's low B flat light up one after another, from left to right."""
    count = int(seconds * RATE)
    t = np.arange(count) / RATE
    turn = 2 * np.pi * 58.27 * t
    out = np.zeros((2, count))
    for k in range(1, 25):
        opens = 0.085 * (k - 1)
        glow = np.clip((t - opens) / 0.25, 0, 1) * (0.25 + 0.75 * np.exp(-np.maximum(t - opens, 0) / (1.6 / k**0.3)))
        angle = (np.clip(-0.8 + 1.6 * k / 24, -1, 1) * (k > 3) + 1) * np.pi / 4
        out += (
            np.sin(turn * k * (1 + 0.0006 * rng.normal()) + rng.random() * 6)
            * glow
            / k**0.80
            * (1 + 0.3 * slow(count, 0.12, rng))
            * np.array([[np.cos(angle)], [np.sin(angle)]])
        )
    air = swept(noise(seconds, rng), 300 * 2 ** (3.4 * np.minimum(t / 1.4, 1)), 0.5) * np.minimum(t / 0.5, 1) * np.exp(-np.maximum(t - 1.2, 0) / 0.8) * 0.08
    relay = band(rng.normal(size=count), 700, 6000) * np.exp(-t / 0.0018) * 0.8 + np.sin(2 * np.pi * 116.5 * t) * np.exp(-t / 0.03) * np.minimum(t / 0.001, 1)
    return (out + air + relay) * np.minimum((seconds - t) / 0.8, 1)


def lock(_: float, rng: np.random.Generator) -> Wave:
    """The two lamps meeting: one heavy contact, then the structure ringing."""
    seconds = 5.0
    t = np.arange(int(seconds * RATE)) / RATE
    strike = band(rng.normal(size=len(t)), 900, 9000) * np.exp(-t / 0.006) * 0.7
    metal = ring(
        ((146.8, 0.9, 900), (293.7, 0.6, 1500), (440.6, 0.45, 1300), (741, 0.4, 420), (1187, 0.35, 260), (1761, 0.25, 180), (2890, 0.2, 90)), seconds, rng
    )
    return np.stack([metal + strike, metal * 0.96 + strike])


def drop(_: float, __: np.random.Generator) -> Wave:
    """The deepest note of the film, for under the drums: a low D that opens within 50 ms of the stroke, swells and dies slowly."""
    t = np.arange(int(6.5 * RATE)) / RATE
    turn = 2 * np.pi * np.cumsum(36.71 * (1 + 0.25 * np.exp(-t / 0.060))) / RATE
    level = (1 - np.exp(-t / 0.045)) * (0.45 * np.exp(-t / 0.45) + 0.55 * (1 - np.exp(-t / 0.35)) * np.exp(-t / 1.1))
    return (np.sin(turn) + 0.40 * np.sin(2 * turn) + 0.12 * np.sin(3 * turn)) * level


def thump(_: float, rng: np.random.Generator) -> Wave:
    """The skin of a very large drum, for the weight under recorded ones."""
    t = np.arange(int(1.6 * RATE)) / RATE
    turn = 2 * np.pi * np.cumsum(47 + 58 * np.exp(-t / 0.020)) / RATE
    return np.sin(turn) * np.exp(-t / 0.24) * np.minimum(t / 0.001, 1) + 0.10 * band(rng.normal(size=len(t)), 60, 420) * np.exp(-t / 0.05)


def snowfall(seconds: float, rng: np.random.Generator) -> Wave:
    """Snow breaking off and pouring down a tall face: a tear, a roar that grows, then powder."""
    count = int(seconds * RATE)
    t = np.arange(count) / RATE
    sides = []
    for _ in range(2):
        roar = swept(noise(seconds, rng), 700 * 2 ** (-1.6 * np.minimum(t / 2.2, 1) + 0.3 * slow(count, 0.15, rng)), 1.3)
        roar *= np.minimum(t / 0.5, 1) * np.exp(-np.maximum(t - 1.4, 0) / 1.1) * (1 + 0.4 * slow(count, 0.06, rng))
        low = band(noise(seconds, rng), 28, 110) * np.exp(-(((t - 1.5) / 0.8) ** 2)) * 0.9
        clods = np.zeros(count)
        for _ in range(26):
            at = int(np.clip(rng.normal(1.6, 0.6), 0.1, seconds - 0.4) * RATE)
            u = np.arange(int(0.25 * RATE)) / RATE
            clods[at : at + len(u)] += np.sin(2 * np.pi * rng.uniform(50, 120) * u) * np.exp(-u / rng.uniform(0.02, 0.07)) * rng.uniform(0.2, 1.0)
        powder = band(noise(seconds, rng), 3000, 10000) * np.minimum(t / 1.2, 1) * np.exp(-np.maximum(t - 1.2, 0) / 1.5) * 0.18
        sides.append(roar + low + 0.6 * clods + powder)
    return np.stack(sides) * np.minimum((seconds - t) / 0.8, 1)


EFFECTS: tuple[Callable[[float, np.random.Generator], Wave], ...] = (
    wind, rush, groan, plug_air, click, hum, enter, race, lock, drop, snowfall, touch, graze, tick, tick,
)  # fmt: skip
"""Keys 60 and up."""
EARLY = {64: 0.0104}
"""Seconds before the note. The latch of the plug is the mark, and its shell touches first."""


def machine(name: str) -> Callable[[Track, int], Sound]:
    """The synthesizer behind a voice name."""
    return {
        "pulse": pulse, "poly": poly, "sub": sub, "lamp": lamp, "slide": slide,
    }[name]  # fmt: skip
