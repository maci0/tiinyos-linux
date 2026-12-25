#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy==2.5.1"]
# ///
"""Synthesize the film's score: score.py OUT.wav

Wind and a hollow fifth until the plug clicks, a swell while the light travels, then
four chords. The last one starts with the end card.
"""

import sys
import wave

import numpy as np
from numpy.typing import NDArray

Audio = NDArray[np.float64]

RATE = 48_000
# film.ts holds the same times, in seconds.
PLUG = 5.0
IGNITE = 7.5
LENGTH = 26.0

COUNT = int(RATE * LENGTH)
T: Audio = np.arange(COUNT) / RATE
RNG = np.random.default_rng(7)
CHORDS = (  # MIDI notes
    (38, 50, 57, 62, 66, 69, 73),
    (35, 47, 54, 62, 66, 69, 74),
    (31, 43, 50, 59, 62, 66, 69),
    (38, 50, 57, 62, 66, 69, 74),
)
MELODY = (81, 78, 74, 85, 81, 78, 86, 85, 81, 78, 74, 81, 78, 86)


def hertz(note: float) -> float:
    return 440 * 2 ** ((note - 69) / 12)


def ramp(start: float, end: float) -> Audio:
    u = np.clip((T - start) / (end - start), 0, 1)
    return u * u * (3 - 2 * u)


def tone(frequency: float, t: Audio) -> Audio:
    return np.sin(2 * np.pi * frequency * t)


def filtered(sound: Audio, low: float, high: float) -> Audio:
    """Keep the band from low to high hertz, 12 dB per octave."""
    f = np.fft.rfftfreq(len(sound), 1 / RATE)
    gain = 1 / np.sqrt(1 + (f / high) ** 4)
    if low > 0:
        gain = gain * (f / low) ** 2 / np.sqrt(1 + (f / low) ** 4)
    return np.fft.irfft(np.fft.rfft(sound, axis=0) * gain[:, None], len(sound), axis=0)


def pan(sound: Audio, position: float) -> Audio:
    angle = (position + 1) * np.pi / 4
    return sound[:, None] * np.array([np.cos(angle), np.sin(angle)])


def pad(note: int, start: float, end: float, gain: float, position: float, bright: float) -> Audio:
    sound = np.zeros(COUNT)
    for detune, weight in ((0.9965, 0.5), (1, 0.7), (1.0035, 0.5)):
        phase = 2 * np.pi * hertz(note) * detune * T + RNG.uniform(0, 6)
        overtones = 0.34 * np.sin(2 * phase) + 0.16 * np.sin(3 * phase) + 0.07 * np.sin(4 * phase)
        sound += weight * (np.sin(phase) + bright * overtones)
    envelope = ramp(start, start + 1.6) * (1 - ramp(end - 1.4, end + 0.8))
    breath = 1 + 0.06 * np.sin(2 * np.pi * 0.23 * T + note)
    return pan(sound * envelope * breath * gain * 1.2, position)


def add_bell(mix: Audio, at: float, note: int, gain: float, position: float) -> None:
    first = int(at * RATE)
    t = np.arange(min(COUNT - first, int(3.2 * RATE))) / RATE
    f = hertz(note)
    sound = tone(f, t) + 0.42 * tone(f * 2.76, t) * np.exp(-t * 3.2) + 0.2 * tone(f * 5.4, t) * np.exp(-t * 7)
    mix[first : first + len(t)] += pan(sound * np.exp(-t * 1.7) * np.minimum(1, t * 500) * gain, position)


def room(sound: Audio) -> Audio:
    length = int(2.8 * RATE)
    decay = np.exp(-np.arange(length) / RATE * 2.3)[:, None]
    echo = filtered(RNG.standard_normal((length, 2)) * decay, 0, 3800)
    echo /= np.sqrt((echo**2).sum(0))
    size = 1 << int(np.ceil(np.log2(COUNT + length)))
    return np.fft.irfft(np.fft.rfft(sound, size, axis=0) * np.fft.rfft(echo, size, axis=0), size, axis=0)[:COUNT]


def score() -> Audio:
    gust = 0.5 + 0.5 * np.sin(2 * np.pi * T / 7.3 + 0.6) * np.sin(2 * np.pi * T / 3.1 + 1.9)
    wind = (0.055 + 0.05 * gust) * (1 - 0.62 * ramp(IGNITE - 0.2, IGNITE + 2))
    mix = filtered(RNG.standard_normal((COUNT, 2)), 180, 700) * wind[:, None]
    for note, position in ((38, -0.1), (45, 0.25)):
        mix += pad(note, 0, IGNITE, 0.05, position, 0.35)

    # The light travels from the box to the big mark.
    swell = ramp(PLUG, IGNITE) * np.exp(-np.maximum(0, T - IGNITE) * 18)
    mix += filtered(RNG.standard_normal((COUNT, 2)), 900, 5200) * (swell**2.4 * 0.12)[:, None]
    rise = 2 * np.pi * np.cumsum(55 * 2 ** ramp(PLUG, IGNITE)) / RATE
    mix += ((np.sin(rise) + 0.3 * np.sin(2 * rise)) * swell**1.5 * 0.12)[:, None]

    # The plug: two contacts and a small body.
    t = np.arange(int(0.09 * RATE)) / RATE
    for delay, gain, pitch in ((-0.03, 0.55, 3100), (-0.002, 0.9, 1900)):
        first = int((PLUG + delay) * RATE)
        click = tone(pitch, t) * np.exp(-t * 170) + 0.7 * RNG.standard_normal(len(t)) * np.exp(-t * 330)
        mix[first : first + len(t)] += ((click + 0.8 * tone(170, t) * np.exp(-t * 60)) * gain * 0.3)[:, None]

    # The big light comes on.
    first = int(IGNITE * RATE)
    t = np.arange(COUNT - first) / RATE
    boom = np.sin(2 * np.pi * (36.7 * t + 9 * (1 - np.exp(-t * 9)))) * np.exp(-t * 1.25)
    mix[first:] += (boom * 0.5 * np.minimum(1, t * 200))[:, None]
    for i, note in enumerate((74, 78, 81, 86, 90)):
        add_bell(mix, IGNITE + 0.05 * i, note, 0.05, (-1) ** i * 0.7)

    part = (LENGTH - IGNITE) / len(CHORDS)
    for c, chord in enumerate(CHORDS):
        start = IGNITE + c * part
        for i, note in enumerate(chord):
            voice = pad(
                note, start - (0.5 if c else 0), start + part, 0.062 if i < 2 else 0.038, (-1) ** i * 0.12 * i, 1
            )
            if c == 0:
                voice *= (1 + 0.9 * np.exp(-np.maximum(0, T - IGNITE) * 1.2))[:, None]
            mix += voice
    for i, note in enumerate(MELODY):
        at = IGNITE + 0.02 + i * part / 4
        if at < LENGTH - 2.2:
            add_bell(mix, at, note, 0.045 if i % 4 else 0.075, (-1) ** i * 0.5)

    mix += 0.32 * room(filtered(mix, 140, RATE))
    mix *= (np.minimum(1, T / 0.5) * (1 - ramp(LENGTH - 1.6, LENGTH - 0.05)))[:, None]
    return np.tanh(mix / np.abs(mix).max() * 1.5) / np.tanh(1.5) * 0.86


if __name__ == "__main__":
    with wave.open(sys.argv[1], "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes((score() * 32767).astype("<i2").tobytes())
