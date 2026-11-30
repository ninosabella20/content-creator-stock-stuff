"""Synthesise a small, copyright-free "film soundtrack" for testing the composer.

Seven cues share two leitmotifs (theme A, theme B) in different keys, tempos and
orchestrations, with deliberate structure (intro / theme / development / climax /
resolution). Ground truth (key, BPM, section boundaries, theme occurrences) is
written to ``ground_truth.json`` so the analysis can be checked against it.

    python tools/make_test_soundtrack.py OUT_DIR [--tracks 7] [--short]

This is test material, not music to be judged: it is additive synthesis, so it
sounds like a sketch orchestra. Formats rotate between WAV, MP3 and FLAC so the
ingestion path is exercised too.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

SR = 44100
RNG = np.random.default_rng(7)
NOTE = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "F": 5, "F#": 6, "Gb": 6,
        "G": 7, "G#": 8, "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11}
MINOR = [0, 2, 3, 5, 7, 8, 10]
MAJOR = [0, 2, 4, 5, 7, 9, 11]

# (scale degree, beats). Degree may exceed 6 (next octave) or be negative.
THEME_A = [(0, 1), (2, 1), (4, 2), (3, 1), (2, 0.5), (1, 0.5), (2, 2), (0, 1), (4, 1), (7, 2.5),
           (6, 0.5), (5, 1), (4, 1), (2, 1), (3, 1), (4, 4)]
THEME_B = [(4, 1.5), (5, 0.5), (4, 1), (2, 1), (0, 2), (1, 1), (2, 1), (4, 3), (3, 1), (2, 1.5),
           (1, 0.5), (0, 1), (-1, 1), (0, 4)]


def midi_to_hz(m: float) -> float:
    return 440.0 * 2 ** ((m - 69) / 12)


def degree_to_midi(root_midi: int, scale: list[int], deg: int) -> int:
    octave, idx = divmod(deg, 7)
    return root_midi + 12 * octave + scale[idx]


def envelope(n: int, a: float, d: float, s: float, r: float) -> np.ndarray:
    a_n, d_n, r_n = int(a * SR), int(d * SR), int(r * SR)
    a_n = min(a_n, n)
    env = np.full(n, s, dtype=np.float32)
    env[:a_n] = np.linspace(0, 1, a_n, endpoint=False)
    d_end = min(n, a_n + d_n)
    env[a_n:d_end] = np.linspace(1, s, d_end - a_n, endpoint=False)
    if r_n > 0 and n > r_n:
        env[-r_n:] *= np.linspace(1, 0, r_n)
    return env


INSTRUMENTS = {
    #           partial rolloff, n partials, ADSR, vibrato, voices(detune cents), noise
    "strings": dict(roll=1.15, n=12, adsr=(0.35, 0.3, 0.85, 0.6), vib=0.004, voices=(-7, 0, 6)),
    "pad": dict(roll=1.9, n=6, adsr=(1.6, 0.5, 0.9, 1.8), vib=0.001, voices=(-9, 0, 9)),
    "brass": dict(roll=0.9, n=14, adsr=(0.08, 0.2, 0.75, 0.3), vib=0.003, voices=(-3, 3)),
    "piano": dict(roll=1.4, n=10, adsr=(0.004, 1.6, 0.0, 0.4), vib=0.0, voices=(0, 1)),
    "harp": dict(roll=1.7, n=8, adsr=(0.002, 2.2, 0.0, 0.6), vib=0.0, voices=(0,)),
    "choir": dict(roll=2.2, n=8, adsr=(0.9, 0.4, 0.9, 1.0), vib=0.005, voices=(-12, -4, 4, 12)),
    "bass": dict(roll=1.6, n=7, adsr=(0.15, 0.4, 0.8, 0.5), vib=0.0, voices=(0, 3)),
    "synth": dict(roll=0.8, n=16, adsr=(0.005, 0.15, 0.35, 0.1), vib=0.0, voices=(-10, 10)),
}


def tone(freq: float, dur: float, inst: str, vel: float = 0.5) -> np.ndarray:
    spec = INSTRUMENTS[inst]
    a, d, s, r = spec["adsr"]
    tail = r
    n = int((dur + tail) * SR)
    t = np.arange(n, dtype=np.float32) / SR
    vib = 1 + spec["vib"] * np.sin(2 * np.pi * 5.2 * t + RNG.uniform(0, 6.28))
    out = np.zeros((n, 2), dtype=np.float32)
    nyq = SR / 2 * 0.9
    for vi, cents in enumerate(spec["voices"]):
        f = freq * 2 ** (cents / 1200)
        pan = 0.5 + (vi - (len(spec["voices"]) - 1) / 2) * 0.25
        phase = 2 * np.pi * np.cumsum(f * vib) / SR
        sig = np.zeros(n, dtype=np.float32)
        for k in range(1, spec["n"] + 1):
            if f * k > nyq:
                break
            amp = 1 / k ** spec["roll"]
            # higher partials decay faster for plucked instruments
            if inst in ("piano", "harp"):
                amp_t = amp * np.exp(-t * (0.6 + 0.5 * k))
                sig += (amp_t * np.sin(k * phase)).astype(np.float32)
            else:
                sig += amp * np.sin(k * phase + RNG.uniform(0, 6.28))
        out[:, 0] += sig * (1 - pan)
        out[:, 1] += sig * pan
    env = envelope(n, a, d, s if s > 0 else 0.0001, r)
    if inst in ("piano", "harp"):
        env = np.minimum(1, np.arange(n) / (0.004 * SR + 1)).astype(np.float32)
        env[-int(r * SR):] *= np.linspace(1, 0, int(r * SR))
    out *= env[:, None] * vel / max(1, len(spec["voices"]))
    return out


def timpani(dur: float = 1.2, vel: float = 0.7, pitch: float = 55) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = pitch * (1 + 0.4 * np.exp(-t * 30))
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 3.5)
    noise = RNG.standard_normal(n) * np.exp(-t * 40) * 0.3
    sig = (body + noise) * vel
    return np.stack([sig, sig], axis=1).astype(np.float32)


def snare(vel: float = 0.4) -> np.ndarray:
    n = int(0.25 * SR)
    t = np.arange(n) / SR
    sig = RNG.standard_normal(n) * np.exp(-t * 22) * vel
    sig = np.convolve(sig, [0.5, 0.5], mode="same")
    return np.stack([sig * 0.9, sig], axis=1).astype(np.float32)


def add(buf: np.ndarray, sig: np.ndarray, at: float) -> None:
    i = int(at * SR)
    if i >= len(buf):
        return
    j = min(len(buf), i + len(sig))
    buf[i:j] += sig[: j - i]


def room_reverb(x: np.ndarray, seconds: float = 2.2, wet: float = 0.25) -> np.ndarray:
    from scipy.signal import fftconvolve
    n = int(seconds * SR)
    t = np.arange(n) / SR
    ir = RNG.standard_normal((n, 2)) * np.exp(-t * 6.9 / seconds)[:, None]
    ir /= np.sqrt((ir ** 2).sum(axis=0))
    wet_sig = np.stack([fftconvolve(x[:, c], ir[:, c])[: len(x)] for c in range(2)], axis=1)
    return (x * (1 - wet) + wet_sig * wet).astype(np.float32)


# ---------------------------------------------------------------------------- cues
class Cue:
    def __init__(self, name: str, key: str, mode: str, bpm: float, minutes: float):
        self.name, self.key, self.mode, self.bpm = name, key, mode, bpm
        self.root = 48 + NOTE[key]  # C3-based
        self.scale = MINOR if mode == "minor" else MAJOR
        self.beat = 60.0 / bpm
        self.buf = np.zeros((int(minutes * 60 * SR) + SR * 4, 2), dtype=np.float32)
        self.sections: list[dict] = []
        self.themes: list[dict] = []

    def section(self, label: str, start: float, end: float) -> None:
        self.sections.append({"label": label, "start": round(start, 2), "end": round(end, 2)})

    def chord(self, deg: int, at: float, beats: float, inst: str = "pad", vel: float = 0.35,
              octave: int = 0) -> None:
        for d in (deg, deg + 2, deg + 4):
            m = degree_to_midi(self.root + 12 * octave, self.scale, d)
            add(self.buf, tone(midi_to_hz(m), beats * self.beat, inst, vel), at)
        m = degree_to_midi(self.root - 12, self.scale, deg)
        add(self.buf, tone(midi_to_hz(m), beats * self.beat, "bass", vel * 0.8), at)

    def progression(self, degs: list[int], start: float, bars: int, inst: str = "pad",
                    vel: float = 0.35, beats_per_chord: int = 4, octave: int = 0) -> float:
        t = start
        for i in range(bars):
            self.chord(degs[i % len(degs)], t, beats_per_chord, inst, vel, octave)
            t += beats_per_chord * self.beat
        return t

    def melody(self, theme: list, start: float, inst: str, vel: float = 0.5, octave: int = 1,
               label: str = "A", stretch: float = 1.0) -> float:
        t = start
        for deg, beats in theme:
            m = degree_to_midi(self.root + 12 * octave, self.scale, deg)
            add(self.buf, tone(midi_to_hz(m), beats * self.beat * stretch * 0.95, inst, vel), t)
            t += beats * self.beat * stretch
        self.themes.append({"theme": label, "start": round(start, 2), "end": round(t, 2)})
        return t

    def pulse(self, start: float, end: float, inst: str = "synth", vel: float = 0.18,
              pattern=(0, 0, 4, 0, 2, 0, 4, 7)) -> None:
        t, i = start, 0
        while t < end:
            m = degree_to_midi(self.root, self.scale, pattern[i % len(pattern)])
            add(self.buf, tone(midi_to_hz(m), self.beat * 0.45, inst, vel), t)
            t += self.beat / 2
            i += 1

    def drums(self, start: float, end: float, vel: float = 0.6, busy: bool = False) -> None:
        t, i = start, 0
        while t < end:
            if i % 4 == 0:
                add(self.buf, timpani(vel=vel, pitch=midi_to_hz(self.root - 12)), t)
            if busy and i % 2 == 1:
                add(self.buf, snare(vel * 0.6), t)
            if busy and i % 8 == 7:
                add(self.buf, snare(vel * 0.4), t + self.beat / 2)
            t += self.beat
            i += 1

    def finish(self, end: float) -> np.ndarray:
        n = int(end * SR)
        x = self.buf[:n]
        fade = int(2.5 * SR)
        x[-fade:] *= np.linspace(1, 0, fade)[:, None] ** 2
        x = room_reverb(x, 2.4, 0.28)
        peak = np.abs(x).max() + 1e-9
        return (x / peak * 0.89).astype(np.float32)


def bars(cue: Cue, n: float) -> float:
    return n * 4 * cue.beat


def cue_main_title(scale: float) -> Cue:
    c = Cue("01 Main Title", "D", "minor", 90, 4.2 * scale)
    t = 0.0
    e = c.progression([0, 5, 3, 4], t, int(6 * scale) or 2, "pad", 0.3)
    c.section("intro", t, e); t = e
    e = c.progression([0, 5, 3, 4], t, int(8 * scale) or 4, "pad", 0.3)
    c.melody(THEME_A, t, "strings", 0.55)
    c.section("theme", t, e); t = e
    e = c.progression([3, 4, 0, 5], t, int(8 * scale) or 4, "strings", 0.3)
    c.melody(THEME_B, t, "brass", 0.45, octave=1, label="B")
    c.section("development", t, e); t = e
    e = c.progression([0, 5, 3, 4], t, int(8 * scale) or 4, "strings", 0.42)
    c.melody(THEME_A, t, "brass", 0.65, octave=1)
    c.drums(t, e, 0.65, busy=True)
    c.section("climax", t, e); t = e
    e = c.progression([3, 0], t, int(4 * scale) or 2, "pad", 0.22)
    c.section("resolution", t, e + 3)
    return c, e + 3


def cue_wilds(scale: float) -> Cue:
    c = Cue("02 Into the Wilds", "F", "major", 112, 3.4 * scale)
    t = 0.0
    e = t + bars(c, int(4 * scale) or 2)
    c.pulse(t, e); c.section("intro", t, e); t = e
    e = c.progression([0, 4, 5, 3], t, int(12 * scale) or 4, "strings", 0.28)
    c.pulse(t, e, vel=0.2); c.drums(t, e, 0.45)
    c.melody(THEME_B, t, "strings", 0.5, label="B")
    c.melody(THEME_B, t + bars(c, 6), "brass", 0.45, label="B")
    c.section("theme", t, e); t = e
    e = c.progression([5, 3, 0, 4], t, int(8 * scale) or 4, "strings", 0.4)
    c.pulse(t, e, vel=0.24); c.drums(t, e, 0.6, busy=True)
    c.section("climax", t, e); t = e
    e = c.progression([0], t, 2, "pad", 0.25)
    c.section("ending", t, e + 3)
    return c, e + 3


def cue_remembrance(scale: float) -> Cue:
    c = Cue("03 Remembrance", "D", "minor", 66, 3.6 * scale)
    t = 0.0
    e = c.progression([0, 3, 5, 4], t, int(4 * scale) or 2, "piano", 0.35)
    c.section("intro", t, e); t = e
    e = c.progression([0, 3, 5, 4], t, int(8 * scale) or 4, "pad", 0.25)
    c.progression([0, 3, 5, 4], t, int(8 * scale) or 4, "piano", 0.22, octave=0)
    c.melody(THEME_A, t, "piano", 0.6, octave=1)
    c.section("theme", t, e); t = e
    e = c.progression([5, 3, 0, 4], t, int(6 * scale) or 3, "strings", 0.3)
    c.melody(THEME_A, t, "strings", 0.4, octave=1, stretch=0.75)
    c.section("development", t, e); t = e
    e = c.progression([0], t, 2, "pad", 0.2)
    c.section("ending", t, e + 4)
    return c, e + 4


def cue_night(scale: float) -> Cue:
    c = Cue("04 Night Watch", "A", "minor", 60, 4.4 * scale)
    t = 0.0
    e = c.progression([0, 5], t, int(8 * scale) or 3, "pad", 0.3, beats_per_chord=8)
    c.section("atmosphere", t, e); t = e
    e = c.progression([0, 3, 5, 6], t, int(6 * scale) or 3, "choir", 0.25, beats_per_chord=8)
    for i in range(int(6 * scale) or 3):
        c.melody([(4, 3), (2, 5)], t + i * 8 * c.beat, "harp", 0.3, octave=1, label="motif")
    c.section("choir", t, e); t = e
    e = c.progression([0], t, 2, "pad", 0.2, beats_per_chord=8)
    c.section("ending", t, e + 4)
    c.themes = [th for th in c.themes if th["theme"] != "motif"]
    return c, e + 4


def cue_battle(scale: float) -> Cue:
    c = Cue("05 The Battle", "C", "minor", 140, 3.0 * scale)
    t = 0.0
    e = t + bars(c, int(4 * scale) or 2)
    c.drums(t, e, 0.7); c.section("intro", t, e); t = e
    e = c.progression([0, 6, 5, 4], t, int(16 * scale) or 6, "brass", 0.35)
    c.drums(t, e, 0.8, busy=True); c.pulse(t, e, "synth", 0.15, pattern=(0, 0, 0, 3, 0, 0, 5, 4))
    c.melody(THEME_A, t + bars(c, 2), "brass", 0.6, octave=1)
    c.section("action", t, e); t = e
    e = c.progression([0, 5], t, int(8 * scale) or 3, "strings", 0.45)
    c.drums(t, e, 0.9, busy=True)
    c.section("climax", t, e); t = e
    e = t + 3
    add(c.buf, timpani(3.0, 1.0, midi_to_hz(c.root - 12)), t)
    c.section("ending", t, e)
    return c, e


def cue_farewell(scale: float) -> Cue:
    c = Cue("06 Farewell", "Bb", "major", 72, 3.2 * scale)
    t = 0.0
    e = c.progression([0, 4, 5, 3], t, int(4 * scale) or 2, "harp", 0.3)
    c.section("intro", t, e); t = e
    e = c.progression([0, 4, 5, 3], t, int(8 * scale) or 4, "strings", 0.25)
    c.melody(THEME_B, t, "strings", 0.55, label="B")
    c.section("theme", t, e); t = e
    e = c.progression([5, 3, 4, 0], t, int(8 * scale) or 4, "choir", 0.3)
    c.melody(THEME_B, t, "brass", 0.4, octave=0, label="B")
    c.section("swell", t, e); t = e
    e = c.progression([0], t, 2, "pad", 0.2)
    c.section("ending", t, e + 4)
    return c, e + 4


def cue_epilogue(scale: float) -> Cue:
    c = Cue("07 Epilogue", "D", "minor", 80, 3.6 * scale)
    t = 0.0
    e = c.progression([0, 5], t, int(4 * scale) or 2, "pad", 0.3)
    c.section("intro", t, e); t = e
    e = c.progression([0, 5, 3, 4], t, int(8 * scale) or 4, "strings", 0.28)
    c.melody(THEME_A, t, "choir", 0.5, octave=1)
    c.section("theme", t, e); t = e
    e = c.progression([3, 4, 0, 0], t, int(8 * scale) or 4, "strings", 0.35)
    c.melody(THEME_A, t, "strings", 0.55, octave=1); c.drums(t, e, 0.4)
    c.section("finale", t, e); t = e
    e = c.progression([0], t, 3, "pad", 0.22)
    c.section("ending", t, e + 5)
    return c, e + 5


CUES = [cue_main_title, cue_wilds, cue_remembrance, cue_night, cue_battle, cue_farewell, cue_epilogue]
FORMATS = ["wav", "mp3", "flac", "wav", "mp3", "flac", "wav"]


def write(path: Path, x: np.ndarray) -> None:
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
    args = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "s16le", "-ar", str(SR),
            "-ac", "2", "-i", "pipe:0"]
    if path.suffix == ".mp3":
        args += ["-c:a", "libmp3lame", "-b:a", "256k"]
    subprocess.run(args + [str(path)], input=pcm, check=True)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--tracks", type=int, default=7)
    ap.add_argument("--short", action="store_true", help="~40%% length cues (fast tests)")
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    scale = 0.45 if a.short else 1.0
    truth = []
    for fn, fmt in list(zip(CUES, FORMATS))[: a.tracks]:
        cue, end = fn(scale)
        x = cue.finish(end)
        path = a.out / f"{cue.name}.{fmt}"
        write(path, x)
        truth.append({"file": path.name, "key": f"{cue.key} {cue.mode}", "bpm": cue.bpm,
                      "duration": round(end, 2), "sections": cue.sections, "themes": cue.themes})
        print(f"{path.name}: {end:.1f}s {cue.key} {cue.mode} {cue.bpm} BPM", file=sys.stderr)
    (a.out / "ground_truth.json").write_text(json.dumps(truth, indent=2))


if __name__ == "__main__":
    main()
