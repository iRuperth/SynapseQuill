"""
sfx.py — the reel's sound effects: a whoosh on each scene change, a low impact
when a goal goes in or a red card comes out, and the referee's whistle at kick-
off and full time.

They are synthesised, so the repo carries no audio files and no licence
question. A real recording still wins where synthesis is weak: a crowd roar made
of noise sounds like static, so there is no fake one — drop crowd_goal.wav (or
.mp3) into assets/sfx/, e.g. a roar from the YouTube Audio Library, and it plays
on every goal.

Everything here sits UNDER the narration: the voice is the product, and an
effect that masks a scorer's name has cost more than it added.
"""

from pathlib import Path

import numpy as np

SR = 44100
_SFX_DIR = Path(__file__).resolve().parent.parent / "assets" / "sfx"

# Peak level of each effect in the final mix (narration peaks near 1.0).
GAIN = {"whoosh": 0.14, "impact": 0.30, "whistle": 0.09, "final_whistle": 0.09,
        "crowd": 0.30, "red": 0.32}


def _norm(x: np.ndarray) -> np.ndarray:
    peak = float(np.max(np.abs(x))) or 1.0
    return x / peak


def _lowpass(x: np.ndarray, cutoff: np.ndarray) -> np.ndarray:
    """One-pole low-pass with a per-sample cutoff (Hz)."""
    alpha = 1.0 - np.exp(-2.0 * np.pi * cutoff / SR)
    out = np.empty_like(x)
    acc = 0.0
    for i in range(len(x)):
        acc += alpha[i] * (x[i] - acc)
        out[i] = acc
    return out


def whoosh(duration: float = 0.42) -> np.ndarray:
    """Air rushing past: noise whose brightness rises and falls."""
    n = int(SR * duration)
    t = np.arange(n) / SR
    rng = np.random.default_rng(7)
    sweep = np.sin(np.pi * t / duration) ** 2
    bright = _lowpass(rng.standard_normal(n), 250.0 + 3800.0 * sweep)
    rumble = _lowpass(bright, np.full(n, 180.0))
    return _norm((bright - rumble) * np.sin(np.pi * t / duration) ** 1.5)


def impact(duration: float = 0.9) -> np.ndarray:
    """A deep hit: a sine falling from ~120 Hz to ~40 Hz with a short click."""
    n = int(SR * duration)
    t = np.arange(n) / SR
    freq = 40.0 + 80.0 * np.exp(-t * 9.0)
    body = np.sin(2 * np.pi * np.cumsum(freq) / SR) * np.exp(-t * 4.5)
    rng = np.random.default_rng(11)
    click = _lowpass(rng.standard_normal(n), np.full(n, 2500.0)) * np.exp(-t * 70.0)
    return _norm(body + 0.35 * _norm(click))


def whistle(blasts: tuple[tuple[float, float], ...] = ((0.0, 0.55),)) -> np.ndarray:
    """A referee's pea whistle: ~3 kHz warbled ~30 times a second by the pea.
    `blasts` are (start, length) pairs in seconds."""
    end = max(s + d for s, d in blasts) + 0.05
    out = np.zeros(int(SR * end))
    rng = np.random.default_rng(3)
    for start, length in blasts:
        n = int(SR * length)
        t = np.arange(n) / SR
        freq = 3150.0 + 140.0 * np.sin(2 * np.pi * 31.0 * t)
        phase = 2 * np.pi * np.cumsum(freq) / SR
        tone = np.sin(phase) + 0.22 * np.sin(2 * phase)
        tone *= 0.78 + 0.22 * np.sin(2 * np.pi * 31.0 * t + 0.6)
        breath = rng.standard_normal(n) * 0.04
        env = np.minimum(1.0, np.minimum(t / 0.015, (length - t) / 0.04))
        i = int(SR * start)
        out[i:i + n] += (tone + breath) * np.clip(env, 0.0, 1.0)
    return _norm(out)


def final_whistle() -> np.ndarray:
    """Full time: two short blasts and a long one."""
    return whistle(((0.0, 0.22), (0.36, 0.22), (0.72, 0.8)))


def _recording(name: str) -> np.ndarray | None:
    """A mono recording from assets/sfx/<name>.(wav|mp3), or None."""
    for ext in ("wav", "mp3", "m4a"):
        path = _SFX_DIR / f"{name}.{ext}"
        if not path.exists():
            continue
        try:
            from moviepy import AudioFileClip
            clip = AudioFileClip(str(path))
            data = clip.to_soundarray(fps=SR)
            clip.close()
            mono = data.mean(axis=1) if data.ndim == 2 else data
            mono = mono[: int(SR * 4.0)]               # a roar, not a soundtrack
            fade = np.minimum(1.0, (len(mono) - np.arange(len(mono))) / (SR * 0.8))
            return _norm(mono * fade)
        except Exception:  # noqa: BLE001
            return None
    return None


_SYNTHS = {"whoosh": whoosh, "impact": impact, "whistle": whistle,
           "final_whistle": final_whistle, "red": impact}


def track(total: float, cues: list[tuple[float, str]]):
    """One stereo AudioArrayClip of length `total` with every effect placed at
    its cue time, or None when there are no cues. `cues` are (seconds, name)
    with name in GAIN."""
    if not cues:
        return None
    from moviepy.audio.AudioClip import AudioArrayClip

    buf = np.zeros(int(SR * total) + 1)
    cache: dict[str, np.ndarray | None] = {}
    for at, name in cues:
        if name not in cache:
            cache[name] = _recording("crowd_goal") if name == "crowd" else _SYNTHS[name]()
        sound = cache[name]
        if sound is None:
            continue
        i = int(SR * max(at, 0.0))
        if i >= len(buf):
            continue
        seg = sound[: len(buf) - i] * GAIN[name]
        buf[i:i + len(seg)] += seg
    return AudioArrayClip(np.stack([buf, buf], axis=1), fps=SR)


def soft_limit(frame: np.ndarray, knee: float = 0.85) -> np.ndarray:
    """Leave everything under `knee` untouched and round off what is above it,
    so an effect landing on a shouted '¡GOL!' bends instead of clipping."""
    a = np.abs(frame)
    over = a > knee
    if not np.any(over):
        return frame
    room = 1.0 - knee
    out = frame.copy()
    out[over] = np.sign(frame[over]) * (knee + room * np.tanh((a[over] - knee) / room))
    return out
