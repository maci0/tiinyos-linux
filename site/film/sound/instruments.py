# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy", "scipy", "soundfile"]
# ///
"""Map the sample libraries to SFZ instruments: instruments.py AUDIO_DIR

AUDIO_DIR holds vsco2 (VSCO 2 Community Edition) and vcsl (Versilian Community Sample Library), both CC0 and both plain
WAV files. This writes AUDIO_DIR/sfz/NAME.sfz, the synthesized effects and sfz/peaks.json, which says how long each
swell takes to reach its loudest moment so score.py can land it on a beat.
"""

import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile
from numpy.typing import NDArray
from scipy.signal import butter, fftconvolve, sosfilt

Sound = NDArray[np.float64]
ROOT = Path(sys.argv[1]).resolve()
OUT = ROOT / "sfz"
RATE = 48_000
PITCH = {name: i for i, name in enumerate(("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"))}
NAME = re.compile(r"(?:^|_)([A-Ga-g]#?)(-?\d)(?=[_.])")

STRINGS, BRASS = "vsco2/Strings", "vsco2/Brass"
# name: folder, release in seconds, glob
PITCHED = {
    "violins-spic": (f"{STRINGS}/Violin Section/Spic", 0.25, "*"),
    "violins-long": (f"{STRINGS}/Violin Section/susVib", 0.55, "*"),
    "violins-trem": (f"{STRINGS}/Violin Section/Trem", 0.45, "*"),
    "violas-spic": (f"{STRINGS}/Viola Section/spic", 0.25, "*"),
    "violas-long": (f"{STRINGS}/Viola Section/susvib", 0.55, "*"),
    "cellos-spic": (f"{STRINGS}/Cello Section/spic", 0.3, "*"),
    "cellos-long": (f"{STRINGS}/Cello Section/susvib", 0.55, "*"),
    "basses-spic": (f"{STRINGS}/Solo Contrabass/Spic", 0.3, "*"),
    "basses-long": (f"{STRINGS}/Solo Contrabass/SusNV", 0.6, "*"),
    "horns": (f"{BRASS}/F Horn/sus", 0.40, "*"),
    "trombones": (f"{BRASS}/Tenor Trombone/sus", 0.35, "*"),
    "trombones-short": (f"{BRASS}/Tenor Trombone/stac", 0.3, "*"),
    "trumpets": (f"{BRASS}/Trumpet/sus", 0.30, "*"),
    "tuba": (f"{BRASS}/Tuba/sus", 0.35, "*"),
    "organ": ("vcsl/Aerophones/Edge-blown Aerophones/Pipe Organ/Loud", 0.9, "*"),
    "organ-pedal": ("vcsl/Aerophones/Edge-blown Aerophones/Pipe Organ/Loud Pedal", 0.9, "*"),
    "glock": ("vsco2/Percussion/Glock", 1.6, "*"),
    "marimba": ("vsco2/Percussion/Marimba", 0.8, "*"),
    "harp": ("vcsl/Chordophones/Composite Chordophones/Concert Harp", 1.4, "*"),
}
DRUMS, METAL = "vsco2/VSCO 1 Percussion/drums", "vsco2/VSCO 1 Percussion/varMetal"
# key: velocity layers from soft to loud, each a glob whose matches take turns
KIT = {
    36: [f"{DRUMS}/other/ethnic/giant/mallet/*_mf_*", f"{DRUMS}/other/ethnic/giant/mallet/*_f_*", f"{DRUMS}/other/ethnic/giant/mallet/*_ff_*"],
    37: [f"{DRUMS}/other/ethnic/giant/sticks/*_mf_*", f"{DRUMS}/other/ethnic/giant/sticks/*_f_*", f"{DRUMS}/other/ethnic/giant/sticks/*_fff_*"],
    38: [f"{DRUMS}/tenor/tenor_lower/tenor_mf_*", f"{DRUMS}/tenor/tenor_lower/tenor_f_*", f"{DRUMS}/tenor/tenor_lower/tenor_fff_*"],
    39: [f"{DRUMS}/tenor/tenor_higher/tenorH_f_*", f"{DRUMS}/tenor/tenor_higher/tenorH_fff_*"],
    40: [f"{DRUMS}/bass/bdrum_mp_*", f"{DRUMS}/bass/bdrum_f_*", f"{DRUMS}/bass/bdrum_fff_*"],
    43: [
        f"{DRUMS}/snare/drum3_marching/snare3_p_*",
        f"{DRUMS}/snare/drum3_marching/snare3_mp_*",
        f"{DRUMS}/snare/drum3_marching/snare3_f_*",
        f"{DRUMS}/snare/drum3_marching/snare3_fff_*",
    ],
    45: ["vsco2/Percussion/Anvil_Hit1_v2*", "vsco2/Percussion/Anvil_Hit1_v3*"],
    47: [f"{METAL}/Cymbals/clash/crash_hit_ff_loose*", f"{METAL}/Cymbals/clash/crash_hit_fff_loose*"],
    48: ["vsco2/Percussion/susCymb1-cresc-Long_v1*"],
    49: ["vsco2/Percussion/susCymb1-cresc-Median_v1*"],
    50: [f"{METAL}/Gong/gong_hit_ff.wav", f"{METAL}/Gong/gong_hit_fff.wav"],
    51: [f"{DRUMS}/bass/bdrum_roll_long1*"],
    52: [f"{DRUMS}/snare/drum3_marching/snare3_click_*"],
}
SWELLS = (48, 49)


def load(path: Path) -> tuple[Sound, int]:
    data, rate = soundfile.read(path, always_2d=True)
    return data.mean(1), rate


def onset(sound: Sound, rate: int, share: float = 0.06) -> int:
    level = np.abs(sound)
    first = int(np.argmax(level > share * level.max()))
    return max(first - int(0.004 * rate), 0)


def pitch(sound: Sound, rate: int) -> float:
    """MIDI note of the fundamental, from the autocorrelation of half a second after the attack."""
    start = onset(sound, rate) + int(0.12 * rate)
    part = sound[start : start + rate // 2]
    part = (part - part.mean()) * np.hanning(len(part))
    full = fftconvolve(part, part[::-1])[len(part) - 1 :]
    full /= full[0]
    low, high = int(rate / 2200), min(int(rate / 27), len(full) - 1)
    window = full[low:high]
    peaks = [i for i in range(1, len(window) - 1) if window[i - 1] < window[i] >= window[i + 1] and window[i] > 0.85 * window.max()]
    lag = (peaks[0] if peaks else int(np.argmax(window))) + low
    return 69 + 12 * np.log2(rate / lag / 440)


def rms(sound: Sound, rate: int) -> float:
    size = rate // 5
    blocks = sound[: len(sound) // size * size].reshape(-1, size) if len(sound) > size else sound[None]
    return float(np.sqrt((blocks**2).mean(1)).max())


def layer(name: str) -> int:
    found = re.search(r"_vl?(\d)", name)
    if found:
        return int(found[1])
    marks = ("pp", "p", "mp", "mf", "f", "ff", "fff")
    found = re.search(r"_(ppp?|mp|mf|fff?|p|f)\d?(?=[_.])", name)
    return marks.index(found[1].replace("ppp", "pp")) if found else 0


def region(path: Path, **codes: object) -> str:
    return "<region> sample=" + str(path) + "\n" + " ".join(f"{k}={v}" for k, v in codes.items()) + "\n"


def velocities(count: int, index: int) -> dict[str, int]:
    edges = [0, *(round(127 * ((i + 1) / count) ** 0.8) for i in range(count - 1)), 127]
    return {"lovel": edges[index] + 1, "hivel": edges[index + 1]}


def pitched(name: str) -> str:
    folder, release, pattern = PITCHED[name]
    notes: dict[int, dict[int, list[Path]]] = {}
    files = [(p, m.groups()) for p in sorted((ROOT / folder).glob(f"{pattern}.wav")) if (m := NAME.search(p.name))]
    guesses = []
    for i, (path, (letter, octave)) in enumerate(files):
        key = PITCH[letter.upper()] + 12 * (int(octave) + 1)
        notes.setdefault(key, {}).setdefault(layer(path.name), []).append(path)
        if len(guesses) < 9 and i % max(len(files) // 9, 1) == 0:
            guesses.append(pitch(*load(path)) - key)
    # Libraries disagree on whether middle C is C3 or C4, so the recordings decide.
    shift = 12 * round(float(np.median(guesses)) / 12)
    keys = sorted(notes)
    top = [notes[k][max(notes[k])][0] for k in keys]
    gain = -17 - 20 * np.log10(float(np.median([rms(*load(p)) for p in top])))
    out = [f"<global> ampeg_release={release} amp_veltrack=70 volume={gain:.1f}\n"]
    for i, key in enumerate(keys):
        low = 0 if i == 0 else (keys[i - 1] + key) // 2 + 1
        high = 127 if i == len(keys) - 1 else (key + keys[i + 1]) // 2
        layers = sorted(notes[key])
        for n, which in enumerate(layers):
            turns = notes[key][which]
            for turn, path in enumerate(turns):
                sound, rate = load(path)
                out.append(
                    region(
                        path,
                        lokey=max(low + shift, 0),
                        hikey=min(high + shift, 127),
                        pitch_keycenter=key + shift,
                        offset=onset(sound, rate),
                        seq_length=len(turns),
                        seq_position=turn + 1,
                        **velocities(len(layers), n),
                    )
                )
    (OUT / f"{name}.sfz").write_text("".join(out))
    return f"{name}: {len(files)} samples, keys {keys[0] + shift} to {keys[-1] + shift}, octave shift {shift // 12:+d}, spread {np.ptp(np.array(guesses)):.1f}"


def noise(seconds: float, seed: int) -> Sound:
    return np.random.default_rng(seed).normal(size=int(seconds * RATE))


def band(sound: Sound, low: float, high: float) -> Sound:
    return sosfilt(butter(2, (low, high), "bandpass", fs=RATE, output="sos"), sound)


def swept(sound: Sound, centers: Sound, width: float) -> Sound:
    """Band-pass with a moving centre, by crossfading short filtered blocks."""
    size = 2048
    out, window = np.zeros(len(sound) + size), np.hanning(size)
    for start in range(0, len(sound) - size, size // 2):
        center = float(centers[start + size // 2])
        spectrum = np.fft.rfft(sound[start : start + size])
        away = np.log2(np.maximum(np.fft.rfftfreq(size, 1 / RATE), 1) / center) / width
        out[start : start + size] += window * np.fft.irfft(spectrum * np.exp(-(away**2)), size)
    return out[: len(sound)]


def effects() -> dict[str, Sound]:
    beat = 60 / 90

    def time(seconds: float) -> Sound:
        return np.arange(int(seconds * RATE)) / RATE

    t = time(4.0)
    boom = np.sin(2 * np.pi * np.cumsum(30 + 62 * np.exp(-t * 9)) / RATE) * np.exp(-t * 1.25) * (1 - np.exp(-t * 400))
    boom = np.tanh(1.8 * boom) + 0.25 * band(noise(4.0, 1), 40, 260) * np.exp(-t * 14)
    t = time(4 * beat)
    u = t / t[-1]
    chord = sum(np.sin(2 * np.pi * np.cumsum(f * 2 ** (u**2)) / RATE + i) for i, f in enumerate((146.8, 148.1, 220.0, 293.7, 440.0)))
    riser = (0.9 * swept(noise(t[-1] + 1 / RATE, 2)[: len(t)], 300 * 2 ** (4.6 * u), 0.6) + 0.16 * chord * u) * u**2.4
    t = time(2.4)
    whoosh = swept(noise(2.4, 3), 260 * 2 ** (3.2 * np.exp(-(((t - 1.3) / 0.45) ** 2))), 0.7) * np.exp(-(((t - 1.3) / 0.38) ** 2))
    t = time(26)
    gust = 0.45 + 0.30 * np.sin(t * 0.9) + 0.22 * np.sin(t * 2.17 + 1)
    wind = (swept(noise(26, 4), 420 * 2 ** (0.9 * np.sin(t * 0.71) + 0.4 * np.sin(t * 1.9)), 0.45) + 0.5 * band(noise(26, 5), 60, 240)) * gust
    wind *= np.minimum(1, t / 1.5) * np.minimum(1, (26 - t) / 2)
    t = time(0.5)
    tick = band(noise(0.5, 6), 2500, 9000) * np.exp(-t * 260)
    clunk = (
        1.1 * np.sin(2 * np.pi * (150 + 90 * np.exp(-t * 60)) * t) * np.exp(-t * 38)
        + 0.9 * np.sin(2 * np.pi * 1730 * t) * np.exp(-t * 90)
        + 0.6 * np.sin(2 * np.pi * 3120 * t) * np.exp(-t * 120)
        + 1.6 * tick
    )
    second = np.zeros_like(clunk)
    gap = int(0.028 * RATE)
    second[gap:] = clunk[:-gap]
    plug = clunk * 0.45 + second
    scrape = band(noise(0.5, 7), 1800, 7000) * np.exp(-(((t - 0.10) / 0.05) ** 2))
    key = band(noise(0.5, 8), 900, 5200) * np.exp(-t * 190) + 0.5 * np.sin(2 * np.pi * 310 * t) * np.exp(-t * 120)
    t = time(3.0)
    tone = sum(np.sin(2 * np.pi * 73.42 * k * t + k) / k ** (0.6 + 2.2 * np.exp(-t * 2.4)) for k in range(1, 26))
    ignite = tone * (1 - np.exp(-t * 7)) * np.exp(-t * 1.1)
    return {"boom": boom, "riser": riser, "whoosh": whoosh, "wind": wind, "plug": plug, "scrape": scrape, "key": key, "ignite": ignite}


FX_KEYS = {"boom": 60, "riser": 61, "whoosh": 62, "wind": 63, "plug": 64, "scrape": 65, "key": 66, "ignite": 67}


def main() -> None:
    OUT.mkdir(exist_ok=True)
    with ThreadPoolExecutor(6) as pool:
        for line in pool.map(pitched, PITCHED):
            print(line)
    peaks: dict[str, float] = {}
    out = ["<global> ampeg_release=1.5 amp_veltrack=75\n"]
    for key, globs in KIT.items():
        found = [sorted(ROOT.glob(g)) for g in globs]
        if not all(found):
            raise SystemExit(f"key {key}: no samples for {globs[[bool(f) for f in found].index(False)]}")
        for n, turns in enumerate(found):
            for turn, path in enumerate(turns):
                sound, rate = load(path)
                start = 0 if key in SWELLS else onset(sound, rate, 0.12)
                if key in SWELLS:
                    smooth = np.convolve(np.abs(sound), np.ones(rate // 20) / (rate // 20), "same")
                    peaks[str(key)] = float(np.argmax(smooth) / rate)
                out.append(
                    region(
                        path,
                        key=key,
                        pitch_keytrack=0,
                        loop_mode="one_shot",
                        offset=start,
                        volume=f"{-3 - 20 * np.log10(np.abs(sound).max()):.1f}",
                        seq_length=len(turns),
                        seq_position=turn + 1,
                        **velocities(len(found), n),
                    )
                )
    (OUT / "drums.sfz").write_text("".join(out))
    out = ["<global> ampeg_release=0.4 amp_veltrack=90\n"]
    for name, sound in effects().items():
        path = OUT / f"fx-{name}.wav"
        soundfile.write(path, 0.8 * sound / np.abs(sound).max(), RATE, "PCM_24")
        out.append(region(path, key=FX_KEYS[name], pitch_keytrack=0, loop_mode="one_shot"))
    (OUT / "fx.sfz").write_text("".join(out))
    (OUT / "peaks.json").write_text(json.dumps(peaks))
    print("swell peaks", peaks)


main()
