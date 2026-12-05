"""Synthetic drum patterns with known answers (trap, house, swung boom bap) for reference-analysis tests."""
import numpy as np
from scipy.signal import butter, sosfilt

SR = 44100


def _env(n, tau):
    return np.exp(-np.arange(n) / (tau * SR))


def kick():
    n = int(0.35 * SR)
    f = 45 + 80 * _env(n, 0.03)
    return np.sin(2 * np.pi * np.cumsum(f) / SR) * _env(n, 0.12)


def clap(rng):
    n = int(0.18 * SR)
    return sosfilt(butter(4, [1000, 5000], "bandpass", fs=SR, output="sos"), rng.standard_normal(n)) * _env(n, 0.05) * 1.5


def hat(rng):
    n = int(0.05 * SR)
    return sosfilt(butter(4, 7000, "highpass", fs=SR, output="sos"), rng.standard_normal(n)) * _env(n, 0.012) * 0.6


def sub(freq, seconds):
    n = int(seconds * SR)
    return np.sin(2 * np.pi * freq * np.arange(n) / SR) * np.minimum(1, _env(n, seconds * 0.8) * 1.2) * 0.5


def chords(bpm, bars, prog=((57, 60, 64), (53, 57, 60), (55, 59, 62), (52, 55, 59))):
    beat = 60 / bpm
    out = np.zeros(int(bars * 4 * beat * SR) + SR)
    for b in range(bars):
        notes = prog[b % len(prog)]
        n = int(4 * beat * SR)
        t = np.arange(n) / SR
        tone = sum(np.sin(2 * np.pi * 440 * 2 ** ((m - 69) / 12) * t) for m in notes) / 3
        s = int(b * 4 * beat * SR)
        out[s:s + n] += tone * 0.12 * np.minimum(1, _env(n, 3.0) * 1.5)
    return out


def place(out, s, start):
    i = int(start * SR)
    e = min(len(out), i + len(s))
    out[i:e] += s[: e - i]


def pattern(kind, bars=12, seed=0):
    rng = np.random.default_rng(seed)
    bpm = {"trap": 140, "house": 124, "boombap": 90}[kind]
    beat = 60 / bpm
    out = np.zeros(int(bars * 4 * beat * SR) + SR)
    for bar in range(bars):
        t0 = bar * 4 * beat
        if kind == "trap":  # half-time clap on 3, 16th hats with rolls, 808 notes
            for k in (0, 1.75, 2.5):
                place(out, kick(), t0 + k * beat)
            place(out, clap(rng), t0 + 2 * beat)
            for i in range(16):
                place(out, hat(rng), t0 + i * beat / 4)
            if bar % 2:
                for i in range(8):
                    place(out, hat(rng) * 0.7, t0 + 3 * beat + i * beat / 8)
            place(out, sub(45, 1.6 * beat), t0)
            place(out, sub(40, 1.4 * beat), t0 + 2.5 * beat)
        elif kind == "house":  # kick every beat, clap 2 & 4, offbeat hats
            for b in range(4):
                place(out, kick(), t0 + b * beat)
                place(out, hat(rng), t0 + (b + 0.5) * beat)
            place(out, clap(rng), t0 + beat)
            place(out, clap(rng), t0 + 3 * beat)
        else:  # boom bap: swung 8th hats, snare on 2 and 4
            place(out, kick(), t0)
            place(out, kick(), t0 + 2.5 * beat)
            place(out, clap(rng), t0 + beat)
            place(out, clap(rng), t0 + 3 * beat)
            for b in range(4):
                place(out, hat(rng), t0 + b * beat)
                place(out, hat(rng) * 0.8, t0 + (b + 0.66) * beat)
    out += chords(bpm, bars)
    out = out / np.abs(out).max() * 0.8
    return np.stack([out, out * 0.97], axis=1).astype(np.float32), bpm
