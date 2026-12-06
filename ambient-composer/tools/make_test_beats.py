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


def song(kind, seconds=180.0, seed=0, shift=0):
    """A full-length test song: 4-bar intro (chords only), then A / B sections (different chords, B louder)
    repeated, and a 4-bar chords-only outro. ``shift`` transposes it by semitones."""
    bpm = {"trap": 140, "house": 124, "boombap": 90}[kind]
    beat = 60 / bpm
    bar_s = 4 * beat
    bars = int(seconds / bar_s)
    A = tuple(tuple(m + shift for m in c) for c in ((57, 60, 64), (53, 57, 60), (55, 59, 62), (52, 55, 59)))
    B = tuple(tuple(m + shift for m in c) for c in ((53, 57, 60), (55, 59, 62), (60, 64, 67), (57, 60, 64)))
    out = np.zeros(int(bars * bar_s * SR) + SR)
    drums, _ = pattern(kind, bars=8, seed=seed)
    drum_bar = drums[: int(bar_s * SR) * 8, 0] / 0.8
    for b in range(bars):
        sec = "intro" if b < 4 else "outro" if b >= bars - 4 else ("A" if ((b - 4) // 16) % 2 == 0 else "B")
        prog = B if sec == "B" else A
        c = chords(bpm, 1, (prog[b % 4],))[: int(bar_s * SR)]
        place(out, c * (1.6 if sec == "B" else 1.0), b * bar_s)
        if sec in ("A", "B"):
            k = (b % 8) * int(bar_s * SR)
            place(out, drum_bar[k: k + int(bar_s * SR)] * (0.25 if sec == "B" else 0.18), b * bar_s)
    out = out / np.abs(out).max() * 0.8
    return np.stack([out, out * 0.97], axis=1).astype(np.float32), bpm


def _voice(midi_curve, sr=SR, seed=0, breath=0.02):
    """A sung-like tone following a per-sample MIDI pitch curve: harmonics with two formant bumps."""
    rng = np.random.default_rng(seed)
    f = 440 * 2 ** ((midi_curve - 69) / 12)
    ph = 2 * np.pi * np.cumsum(f) / sr
    out = np.zeros(len(f))
    for k in range(1, 30):
        fk = k * f
        amp = (1 / k) * (1 + 2.0 * np.exp(-((fk - 700) / 250) ** 2) + 1.2 * np.exp(-((fk - 2600) / 400) ** 2))
        amp = np.where(fk < sr / 2 - 500, amp, 0)
        out += amp * np.sin(k * ph)
    return out * 0.08 + rng.standard_normal(len(f)) * breath * 0.1


def singer(kind, seconds=180.0, seed=0, shift=0, detune=0.3, harmony=0):
    """A sung line for ``song(kind, seconds, seed, shift)``, already in the song's timeline.

    Two-bar phrases of chord tones on the beat (one bar rest after each), every note a known amount
    out of tune. Returns (mono vocal, notes) where notes = [(start_s, end_s, midi_sung, midi_right)].
    One note in the first B section is sung halfway between two notes, off the chord, one note wobbles
    wildly, and ``harmony`` (semitones, e.g. 3 or 4 to a chord tone above) makes a background line.
    """
    rng = np.random.default_rng(seed + 100)
    bpm = {"trap": 140, "house": 124, "boombap": 90}[kind]
    beat = 60 / bpm
    bar_s = 4 * beat
    bars = int(seconds / bar_s)
    A = ((57, 60, 64), (53, 57, 60), (55, 59, 62), (52, 55, 59))
    B = ((53, 57, 60), (55, 59, 62), (60, 64, 67), (57, 60, 64))
    n = int(bars * bar_s * SR) + SR
    curve = np.full(n, 60.0)
    env = np.zeros(n)
    notes = []
    for b in range(4, bars - 4):
        sec = "A" if ((b - 4) // 16) % 2 == 0 else "B"
        if (b - 4) % 3 == 2:
            continue  # rest bar between phrases
        chord = (B if sec == "B" else A)[b % 4]
        for q in range(4):
            if q == 3 and (b - 4) % 3 == 1:
                continue
            right = chord[(q + b) % 3] + 12 + shift
            if harmony:
                right = chord[(q + b + 1) % 3] + 12 + shift
            off = rng.uniform(-detune, detune)
            t0 = b * bar_s + q * beat
            dur = beat * 0.85
            i0, i1 = int(t0 * SR), int((t0 + dur) * SR)
            t = np.arange(i1 - i0) / SR
            sung = right + off
            curve[i0:i1] = sung + 0.25 * np.sin(2 * np.pi * 5.5 * t) * np.minimum(1, t / 0.15)
            if b == 25 and q == 1 and not harmony:  # first B section: halfway between two notes
                sung = right + 1.5
                curve[i0:i1] = sung
            if b == 28 and q == 0 and not harmony:  # a note that never settles
                sung = right
                curve[i0:i1] = right + 1.6 * np.sin(2 * np.pi * 3.0 * t) + 0.8 * np.sin(2 * np.pi * 7.3 * t)
            env[i0:i1] = np.minimum(1, np.minimum(t / 0.02, (dur - t) / 0.04))
            notes.append((round(t0, 3), round(t0 + dur, 3), sung, right))
    v = _voice(curve, seed=seed) * env
    # a short consonant at each note start
    rng2 = np.random.default_rng(seed + 7)
    for s, e, _, _ in notes:
        i = int(s * SR)
        k = int(0.012 * SR)
        v[i:i + k] += rng2.standard_normal(k) * 0.03 * np.linspace(1, 0, k)
    return v.astype(np.float32), notes
