"""Inner loops for the score: resampling, filters, oscillators and dynamics. Compiled once and cached."""

import numpy as np
from numba import njit
from numpy.typing import NDArray

RATE = 48_000
Sound = NDArray[np.float32]


def tuned(wave: Sound, tune: float, rate: int) -> Sound:
    """The sound moved by so many semitones and brought to the common sample rate."""
    step = 2 ** (tune / 12) * rate / RATE
    points = np.arange(0, wave.shape[1] - 1, step)
    return np.stack([np.interp(points, np.arange(wave.shape[1]), side) for side in wave]).astype(np.float32)


@njit(cache=True, nogil=True, fastmath=True)
def mix_note(out: Sound, at: int, wave: Sound, start: float, step: Sound, env: Sound, left: float, right: float, width: float, soft: float) -> None:
    """Add a recording to `out`, read at a varying speed, with its own level curve, place and a one-pole low-pass."""
    count, last = len(step), wave.shape[1] - 3
    position = start
    low_l = low_r = 0.0
    for i in range(count):
        k = int(position)
        if k < 1:
            position += step[i]
            continue
        if k >= last:
            break
        f = position - k
        value_l = value_r = 0.0
        for c in range(2):
            a, b, d, e = wave[c, k - 1], wave[c, k], wave[c, k + 1], wave[c, k + 2]
            value = b + 0.5 * f * (d - a + f * (2 * a - 5 * b + 4 * d - e + f * (3 * (b - d) + e - a)))
            if c == 0:
                value_l = value
            else:
                value_r = value
        low_l += soft * (value_l - low_l)
        low_r += soft * (value_r - low_r)
        middle, side = 0.5 * (low_l + low_r), 0.5 * (low_l - low_r) * width
        n = at + i
        if 0 <= n < out.shape[1]:
            out[0, n] += (middle * left + side) * env[i]
            out[1, n] += (middle * right - side) * env[i]
        position += step[i]


@njit(cache=True, nogil=True, fastmath=True)
def low_pass(sound: Sound, cutoff: Sound, damping: float) -> Sound:
    """A two-pole low-pass whose cutoff follows a curve."""
    out = np.empty_like(sound)
    for c in range(sound.shape[0]):
        s1 = s2 = 0.0
        g = h = 0.0
        for i in range(sound.shape[1]):
            if i % 16 == 0:
                g = np.tan(np.pi * min(cutoff[i], 0.45 * RATE) / RATE)
                h = 1.0 / (1.0 + g * (g + damping))
            high = (sound[c, i] - s2 - (g + damping) * s1) * h
            band = g * high + s1
            s1 = g * high + band
            low = g * band + s2
            s2 = g * band + low
            out[c, i] = low
    return out


@njit(cache=True, nogil=True, fastmath=True)
def saws(pitch: Sound, detune: Sound, phase: Sound, pan: Sound, rate: float) -> Sound:
    """Detuned saw waves with band-limited edges. `pitch` is in hertz, sample by sample."""
    out = np.zeros((2, len(pitch)), np.float32)
    for v in range(len(detune)):
        p = phase[v]
        left, right = np.cos((pan[v] + 1) * np.pi / 4), np.sin((pan[v] + 1) * np.pi / 4)
        for i in range(len(pitch)):
            d = pitch[i] * detune[v] / rate
            value = 2 * p - 1
            if p < d:
                t = p / d
                value -= t + t - t * t - 1
            elif p > 1 - d:
                t = (p - 1) / d
                value -= t * t + t + t + 1
            out[0, i] += value * left
            out[1, i] += value * right
            p += d
            if p >= 1:
                p -= 1
    return out


@njit(cache=True, nogil=True, fastmath=True)
def ladder(sound: Sound, cutoff: Sound, resonance: float, drive: float, rate: float) -> Sound:
    """A four-pole transistor ladder with a saturating input."""
    out = np.empty_like(sound)
    for c in range(sound.shape[0]):
        a = b = d = e = 0.0
        for i in range(sound.shape[1]):
            g = np.tan(np.pi * min(cutoff[i], 0.42 * rate) / rate)
            q = g / (1 + g)
            back = ((a * q + b) * q + d) * q + e
            u = np.tanh(drive * sound[c, i] - resonance * back / (1 + g) / (1 + resonance * q * q * q * q))
            v = (u - a) * q
            y1 = v + a
            a = y1 + v
            v = (y1 - b) * q
            y2 = v + b
            b = y2 + v
            v = (y2 - d) * q
            y3 = v + d
            d = y3 + v
            v = (y3 - e) * q
            y4 = v + e
            e = y4 + v
            out[c, i] = y4
    return out


@njit(cache=True, nogil=True, fastmath=True)
def follow(level: Sound, attack: float, release: float) -> Sound:
    """A level that rises over `attack` seconds and falls over `release`."""
    out = np.empty_like(level)
    up, down = 1 - np.exp(-1 / (attack * RATE)), 1 - np.exp(-1 / (release * RATE))
    held = 0.0
    for i in range(len(level)):
        held += (level[i] - held) * (up if level[i] > held else down)
        out[i] = held
    return out


@njit(cache=True, nogil=True, fastmath=True)
def limiter(need: Sound, ahead: int, release: float) -> Sound:
    """Gain that reaches each peak's need `ahead` samples early and recovers over `release` seconds."""
    count = len(need)
    lowest = np.empty_like(need)
    queue = np.empty(count, np.int64)
    head = tail = 0
    for i in range(count + ahead):
        if i < count:
            while tail > head and need[queue[tail - 1]] >= need[i]:
                tail -= 1
            queue[tail] = i
            tail += 1
        j = i - ahead
        if j >= 0:
            while queue[head] < j:
                head += 1
            lowest[j] = need[queue[head]]
    out = np.empty_like(need)
    back = 1 - np.exp(-1 / (release * RATE))
    level = 1.0
    for i in range(count):
        level = min(lowest[i], level + (1 - level) * back)
        out[i] = level
    # A short average turns the steps into ramps that still arrive in time.
    smooth = np.empty_like(need)
    total = 0.0
    span = max(ahead, 1)
    for i in range(count):
        total += out[i]
        if i >= span:
            total -= out[i - span]
        smooth[i] = total / min(i + 1, span)
    return smooth
