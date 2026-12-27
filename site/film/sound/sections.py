"""Play sampled instruments: every note is tuned, seated and shaped, and every desk of a section plays its own recording."""

import json
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
import soundfile
from numpy.typing import NDArray
from scipy.ndimage import uniform_filter1d

# isort: split
from dsp import RATE, Sound, low_pass, mix_note

LENGTH = 74 * RATE


@dataclass(frozen=True)
class Note:
    start: float
    """Seconds."""
    length: float
    pitch: int
    loud: float


@dataclass(frozen=True)
class Track:
    notes: tuple[Note, ...]
    curves: dict[int, NDArray[np.float64]] = field(hash=False)
    """Controller number to rows of (seconds, 0 to 1). 1 is dynamics, 10 place, 11 expression, 74 brightness."""

    def place(self, seconds: float) -> float | None:
        """Where a note sits, -1 left to 1 right, if the score says so."""
        rows = self.curves.get(10)
        if rows is None:
            return None
        return float(rows[max(int(np.searchsorted(rows[:, 0], seconds + 0.001, "right")) - 1, 0), 1]) * 2 - 1

    def curve(self, number: int, default: float) -> Sound:
        rows = self.curves.get(number)
        if rows is None:
            return np.full(LENGTH, default, np.float32)
        # Controllers move in 1/64 beat steps, so a short average hides them.
        line = np.interp(np.arange(0, LENGTH, 64) / RATE, rows[:, 0], rows[:, 1])
        return np.interp(np.arange(LENGTH), np.arange(0, LENGTH, 64), np.convolve(np.pad(line, 6, "edge"), np.ones(13) / 13, "valid")).astype(np.float32)


@dataclass(frozen=True)
class Part:
    """How a sampled section plays. `soft` and `loud` name recordings; dynamics fade from one to the other."""

    loud: tuple[str, ...]
    soft: tuple[str, ...] = ()
    desks: int = 4
    seat: float = 0.0
    spread: float = 0.25
    mode: str = "sustain"
    attack: float = 0.025
    release: float = 0.16
    dark: float = 1400
    """Low-pass in hertz with no dynamics."""
    bright: float = 16000
    floor: float = -22
    """Level in dB with no dynamics."""
    vibrato: float = 0
    cents: float = 5
    late: float = 0.012
    """How far apart the desks play, in seconds."""
    early: float = 0.03
    """How far ahead of the beat a slow attack starts, in seconds."""
    ranks: tuple[tuple[int, float, str], ...] = ()
    """Organ stops: semitones, dB, recordings."""
    slide: float = 0.0
    """How much of the way from the last note is heard, for connected notes."""
    lag: float = 0.0
    """How far apart the players follow a crescendo, in seconds."""
    free: float = 0.0
    """How much each player's loudness wanders from the score, as a share of it."""
    bow: float = 0.0
    """Seconds between bow changes or breaths."""
    width: float = 0.6


@dataclass(frozen=True)
class Take:
    file: str
    rate: int
    start: int
    hit: int
    """Where a stroke lands."""
    held: int
    """Where a slow note has reached its level."""
    stop: int
    steady: float
    peak: float
    top: float
    layer: int
    pitch: float


class Library:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.index: dict[str, list[dict[str, Any]]] = json.loads((root / "index.json").read_text())

    @cache  # noqa: B019 - one library lives as long as the program
    def takes(self, name: str, loud: float) -> tuple[Take, ...]:
        """Recordings of an instrument: for each pitch, all that were played at the layer nearest to `loud`."""
        made = [Take(**{k: f.get(k, 0.0) for k in Take.__dataclass_fields__}) for f in self.index[name]]
        out: dict[int, list[Take]] = {}
        for take in made:
            out.setdefault(round(take.pitch), []).append(take)
        chosen = []
        for same in out.values():
            layers = sorted({t.layer for t in same})
            want = layers[round(min(loud, 1) * (len(layers) - 1))]
            chosen += [t for t in same if t.layer == want]
        return tuple(sorted(chosen, key=lambda t: t.pitch))

    @cache  # noqa: B019
    def wave(self, file: str) -> Sound:
        data, _ = soundfile.read(self.root / file if not file.startswith("/") else file, dtype="float32", always_2d=True)
        data = data.T
        return np.ascontiguousarray(data if data.shape[0] == 2 else np.repeat(data[:1], 2, 0), np.float32)

    @cache  # noqa: B019
    def even(self, take: Take) -> Sound:
        """The recording with its held part brought to one level, so that repeating it does not pulse. The attack stays as played."""
        wave = self.wave(take.file).copy()
        rate = take.rate
        level = np.sqrt(np.maximum(uniform_filter1d((wave.astype(np.float64) ** 2).mean(0), int(0.18 * rate)), 1e-14))
        gain = np.clip(take.steady / level, 0.4, 4.0)
        t = (np.arange(wave.shape[1]) - take.held) / rate
        share = np.clip((t - 0.10) / 0.30, 0, 1)
        return np.asarray(wave * gain**share, np.float32)


def pick(takes: tuple[Take, ...], pitch: float, desk: int, rng: np.random.Generator) -> Take:
    """The nearest recording for the first desk, the next nearest for the second and so on, within a minor third."""
    order = sorted(takes, key=lambda t: abs(t.pitch - pitch) + rng.random() * 0.4)
    close = [t for t in order[: max(desk + 1, 3)] if abs(t.pitch - pitch) < 2.6] or order[:1]
    return close[desk % len(close)]


def stretch(wave: Sound, take: Take, need: int) -> Sound:
    """Lengthen a held note by repeating its steady part with crossfades."""
    stop = min(take.stop, wave.shape[1])
    if take.held + need < stop:
        return wave
    fade = int(0.16 * take.rate)
    first = take.held + int(0.12 * (stop - take.held))
    if stop - first < 3 * fade:
        return wave
    lead = wave[0, stop - fade : stop]
    # Line the joint up with the wave.
    reach = int(0.012 * take.rate)
    scores = [float(np.dot(lead[::3], wave[0, first + s : first + s + fade][::3])) for s in range(0, reach, 4)]
    first += int(np.argmax(scores)) * 4
    t = np.linspace(0, np.pi / 2, fade, dtype=np.float32)
    parts, have = [wave[:, : stop - fade]], stop - fade
    join = wave[:, stop - fade : stop] * np.cos(t) + wave[:, first : first + fade] * np.sin(t)
    while have < take.held + need + fade:
        parts += [join, wave[:, first + fade : stop - fade]]
        have += stop - fade - first
    return np.concatenate(parts, 1)


def drift(count: int, cents: float, rng: np.random.Generator, vibrato: float, rate: float, wait: float) -> NDArray[np.float64]:
    """Slow wander in cents, and a vibrato that sets in after `wait` seconds."""
    t = np.arange(0, count + 256, 256) / RATE
    wander = np.interp(t, np.arange(0, t[-1] + 0.8, 0.35), rng.normal(size=len(np.arange(0, t[-1] + 0.8, 0.35))) * cents)
    speed = rate * (1 + 0.05 * np.sin(t * 1.3 + rng.random() * 6))
    swing = vibrato * np.clip((t - wait) / 0.45, 0, 1) * np.sin(2 * np.pi * np.cumsum(speed) * 256 / RATE + rng.random() * 6)
    return np.interp(np.arange(count), np.arange(len(t)) * 256, wander + swing)


def connected(notes: tuple[Note, ...]) -> list[tuple[bool, float, bool]]:
    """For each note: whether it follows from the last one, from which pitch, and whether the next one follows from it."""
    out = []
    for i, note in enumerate(notes):
        before = [n for n in notes[max(i - 6, 0) : i] if abs(n.start + n.length - note.start) < 0.09 and n.start < note.start - 0.05]
        after = [n for n in notes[i + 1 : i + 7] if abs(note.start + note.length - n.start) < 0.09 and n.start > note.start + 0.05]
        close = min(before, key=lambda n: abs(n.pitch - note.pitch), default=None)
        out.append((close is not None, float(close.pitch) if close else 0.0, bool(after)))
    return out


@dataclass(frozen=True)
class Player:
    """One desk. It hears the conductor a little early or late, and has its own idea of loud, bright and in tune."""

    late: float
    cents: float
    place: float
    level: float
    lag: float
    wander: Sound
    vibrato: float
    speed: float


def seats(part: Part, rng: np.random.Generator) -> list[Player]:
    out = []
    for d in range(part.desks):
        slow, quick = rng.normal(size=int(LENGTH / RATE / 0.9) + 3), rng.normal(size=int(LENGTH / RATE / 0.21) + 3)
        at = np.arange(0, LENGTH, 512) / RATE
        wander = np.interp(at, np.arange(len(slow)) * 0.9, slow) + 0.6 * np.interp(at, np.arange(len(quick)) * 0.21, quick)
        out.append(
            Player(
                late=float(np.clip(rng.normal(), -1.6, 1.6)) * part.late,
                cents=float(rng.normal()) * part.cents,
                place=float(np.clip(part.seat + part.spread * (2 * (d + 0.5) / part.desks - 1), -1, 1)),
                level=10 ** (float(rng.normal()) * 1.5 / 20),
                lag=float(rng.normal()) * part.lag,
                wander=np.interp(np.arange(LENGTH), np.arange(0, LENGTH, 512), wander).astype(np.float32),
                vibrato=part.vibrato * float(rng.uniform(0.5, 1.5)),
                speed=float(rng.uniform(4.7, 6.1)),
            )
        )
    return out


def sides(place: float) -> tuple[float, float]:
    angle = (place + 1) * np.pi / 4
    return float(np.cos(angle) * np.sqrt(2)), float(np.sin(angle) * np.sqrt(2))


def held(library: Library, part: Part, track: Track, rng: np.random.Generator) -> Sound:
    """Slow notes. Each player has a loud and a soft recording for every note, and a curve of their own between them."""
    total = np.zeros((2, LENGTH), np.float32)
    dynamics, links = track.curve(1, 1.0), connected(track.notes)
    # The section agrees on how a note goes: its weight, how much it swells and when. Each player then does it a little differently.
    ways = [(float(rng.normal()), float(rng.normal()), float(rng.uniform(0.5, 2.2))) for _ in track.notes]
    for d, player in enumerate(seats(part, rng)):
        buses = {"loud": np.zeros((2, LENGTH), np.float32)}
        if part.soft:
            buses["soft"] = np.zeros((2, LENGTH), np.float32)
        for note, (follows, last, leads), (weight, swell, peak) in zip(track.notes, links, ways, strict=True):
            place = track.place(note.start)
            left, right = sides(player.place if place is None else place)
            swell = part.free * (9 * swell + 8 * float(rng.normal()))
            weight = part.free * (5 * weight + 5 * float(rng.normal()))
            peak *= float(rng.uniform(0.7, 1.4))
            pull = float(rng.uniform(0.6, 2.2))
            early = part.early - player.late - float(rng.normal()) * part.late * 0.5
            let_go = float(rng.normal()) * part.late * 1.6
            for shift, gain, stop in part.ranks or ((0, 0.0, ""),):
                pitch = note.pitch + shift
                for bus, out in buses.items():
                    names = (stop,) if stop else getattr(part, bus)
                    take = pick(library.takes(names[d % len(names)], float(bus == "loud")), pitch, d // len(names) % 3, rng)
                    wave = library.even(take)
                    ratio = 2 ** ((pitch - take.pitch + (player.cents + rng.normal() * part.cents * 0.4) / 100) / 12) * take.rate / RATE
                    # The recorded attack is kept and starts early enough to be on time. A slow swell is cut short: the score has its own.
                    lead = min((take.held - take.start) / take.rate, 0.22)
                    start, attack = float(take.held - lead * take.rate), part.attack if lead < 0.03 else min(part.attack, 0.03)
                    if follows:
                        # A connected note joins after its own attack, under the end of the last one.
                        start, attack, lead = take.held + 0.04 * take.rate, float(rng.uniform(0.05, 0.10)), 0.0
                    begin = note.start - early - lead * 0.6
                    length = max(note.length + early + lead * 0.6 + let_go, 0.05)
                    tail = part.release * (0.55 if leads else float(rng.uniform(0.7, 1.3)))
                    count = int((length + tail * 5) * RATE)
                    wave = stretch(wave, take, int(count * ratio) + 8)
                    t = np.arange(count) / RATE
                    env = np.minimum(t / (attack * pull), 1)
                    env = env * env * (3 - 2 * env) * np.exp(-np.maximum(t - length, 0) / tail)
                    if part.free:
                        env *= 10 ** ((weight + swell * np.sin(np.pi * np.minimum(t / length, 1) ** peak)) / 20)
                    env *= np.maximum(1 + (note.loud - 0.7) * (1.1 * np.exp(-t / 0.22) + 0.5), 0.1)
                    bend = drift(count, part.cents * 0.45, rng, player.vibrato, player.speed, float(rng.uniform(0.2, 1.0)))
                    if part.bow:
                        turn, dips = float(rng.uniform(0.5, 1.1)) * part.bow, np.zeros(count)
                        while turn < length - 0.4:
                            # A new bow: a short gap, then a firmer start.
                            dips += -9 * np.exp(-(((t - turn) / 0.035) ** 2)) + 2.2 * np.exp(-(((t - turn - 0.11) / 0.06) ** 2))
                            turn += float(rng.uniform(0.6, 1.3)) * part.bow
                        env = env * 10 ** (dips / 20)
                    if follows and part.slide:
                        bend = bend + np.clip((last - note.pitch) * 100, -160, 160) * part.slide * np.exp(-t / rng.uniform(0.025, 0.05))
                    level = player.level * 10 ** (gain / 20) / take.steady
                    mix_note(
                        out,
                        int(begin * RATE),
                        wave,
                        start,
                        (ratio * 2 ** (bend / 1200)).astype(np.float32),
                        (env * level).astype(np.float32),
                        left,
                        right,
                        part.width,
                        1.0,
                    )
        shift = int(player.lag * RATE)
        own = np.clip(np.roll(dynamics, shift) * (1 + part.free * player.wander), 0, 1).astype(np.float32)
        sound = buses["loud"]
        if part.soft:
            # The change of recording follows the score alone. A player's own wandering must not flip between them.
            share = np.clip((np.roll(dynamics, shift) - 0.42) / 0.45, 0, 1)
            share = share * share * (3 - 2 * share)
            sound = sound * np.sqrt(share) + buses["soft"] * np.sqrt(1 - share)
        cutoff = (part.dark * (part.bright / part.dark) ** own * 2 ** (0.3 * player.wander)).astype(np.float32)
        total += low_pass(sound, cutoff, 1.25) * 10 ** (part.floor * (1 - own) / 20)
    return total


def struck(library: Library, part: Part, track: Track, rng: np.random.Generator) -> Sound:
    """Short and ringing notes, from the recording made at the nearest strength."""
    total = np.zeros((2, LENGTH), np.float32)
    ring = part.mode == "ring"
    players = seats(part, rng)
    last: dict[int, str] = {}
    for i, note in enumerate(track.notes):
        place = track.place(note.start)
        # Down and up: every second stroke is a little lighter, darker and longer.
        up = 0.0 if ring or i % 2 == 0 else 1.0
        together = 1 + (0 if ring else 0.25 * part.free) * rng.normal()
        hurry = 0 if ring else float(rng.normal()) * part.late * 0.4
        for d, player in enumerate(players):
            left, right = sides(player.place if place is None else place)
            own = float(np.clip(note.loud * together * (1 - 0.10 * up) * (1 + (0 if ring else 0.4 * part.free) * rng.normal()), 0.03, 1))
            take = pick(library.takes(part.loud[d % len(part.loud)], round(own * 8) / 8), note.pitch, 0 if ring else int(rng.integers(8)), rng)
            if not ring and take.file == last.get(d):
                # Nobody plays the same recording twice in a row.
                take = pick(library.takes(part.loud[d % len(part.loud)], round(own * 8) / 8), note.pitch, int(rng.integers(8)), rng)
            last[d] = take.file
            wave = library.wave(take.file)
            ratio = 2 ** ((note.pitch - take.pitch + (player.cents + rng.normal() * part.cents * 0.6) / 100) / 12) * take.rate / RATE
            begin = note.start if ring else note.start - part.early + hurry + player.late * 0.6 + float(rng.normal()) * part.late * 0.8
            start = float(take.hit if ring else take.start)
            length, tail = note.length * (1 if ring else float(rng.uniform(0.85, 1.25)) + 0.15 * up), part.release
            count = min(int((length + tail * 6) * RATE), int((wave.shape[1] - start) / ratio))
            t = np.arange(count) / RATE
            env = np.minimum(t / 0.0008, 1) * np.exp(-np.maximum(t - length, 0) / tail)
            level = player.level * own**1.6 / (take.peak if ring else max(take.peak * 0.4, take.steady))
            soft = 1 - np.exp(-2 * np.pi * (part.dark + (part.bright - part.dark) * own**2.2 * (1 - 0.3 * up)) / RATE)
            step = np.full(count, ratio, np.float32)
            mix_note(total, int(begin * RATE), wave, start, step, (env * level).astype(np.float32), left, right, part.width, float(min(soft, 1.0)))
    return total


def play(library: Library, part: Part, track: Track, seed: int) -> Sound:
    return (held if part.mode == "sustain" else struck)(library, part, track, np.random.default_rng(seed))
