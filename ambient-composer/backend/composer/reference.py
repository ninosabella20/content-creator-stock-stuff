"""Reference-track profile for the Beat Maker: measured on this computer, turned into form values.

Takes the busiest 30 s of the clip (after removing vocals when the Vocal Remover's
Fast model is available) and measures what a producer would describe:
drum pattern (kick, snare/clap placement, hi-hat rate and rolls, swing), how much
sub-bass there is, the chord loop, tone, stereo width, lo-fi character and how the
energy develops. From that it suggests genres, moods and the wording for the model.
Every value is a measurement or a rule of thumb on measurements, so the page shows
the evidence next to each suggestion.
"""
from __future__ import annotations

import logging
from collections import Counter

import numpy as np

from . import audio_io

log = logging.getLogger(__name__)
SR = audio_io.SR
EXCERPT_S = 30.0


# ------------------------------------------------------------------ helpers
def busiest_window(x: np.ndarray, seconds: float = EXCERPT_S) -> tuple[int, int]:
    """Start/end sample of the loudest ``seconds`` (smoothed RMS), whole clip if shorter."""
    n = len(x)
    w = int(seconds * SR)
    if n <= w:
        return 0, n
    hop = SR // 2
    m = np.abs(x).mean(axis=1) if x.ndim == 2 else np.abs(x)
    frames = np.array([np.sqrt(np.mean(m[i:i + hop] ** 2)) for i in range(0, n - hop, hop)])
    k = w // hop
    sums = np.convolve(frames, np.ones(k), mode="valid")
    start = int(np.argmax(sums)) * hop
    return start, min(n, start + w)


def _peaks(env: np.ndarray, times: np.ndarray, rel: float = 0.3, min_gap: float = 0.045) -> np.ndarray:
    """Onset times from a band envelope: local maxima above ``rel`` of a robust max."""
    if env.size < 3:
        return np.zeros(0)
    top = np.percentile(env, 99.5) or 1.0
    e = env / top
    base = np.convolve(e, np.ones(9) / 9, mode="same")
    is_peak = (e[1:-1] > e[:-2]) & (e[1:-1] >= e[2:]) & (e[1:-1] > rel) & (e[1:-1] > base[1:-1] + 0.08)
    idx = np.where(is_peak)[0] + 1
    out, last = [], -1.0
    for i in idx:
        if times[i] - last >= min_gap:
            out.append(times[i])
            last = times[i]
    return np.array(out)


def _band_env(P: np.ndarray, freqs: np.ndarray, lo: float, hi: float) -> np.ndarray:
    band = P[(freqs >= lo) & (freqs < hi)]
    if band.size == 0:
        return np.zeros(P.shape[1])
    db = np.log1p(100 * band)
    d = np.diff(db, axis=1, prepend=db[:, :1])
    return np.maximum(d, 0).mean(axis=0)


def chord_loop(segments: list[dict], max_len: int = 4) -> list[str]:
    """Most frequent repeating chord sequence (2-4 chords) from chord segments."""
    seq = []
    for s in segments:
        if s.get("confidence", 0) < 0.12 or s["chord"] in ("N", "", None):
            continue
        if not seq or seq[-1] != s["chord"]:
            seq.append(s["chord"])
    for n in range(max_len, 1, -1):
        grams = Counter(tuple(seq[i:i + n]) for i in range(len(seq) - n + 1) if len(set(seq[i:i + n])) == n)
        if grams:
            g, c = grams.most_common(1)[0]
            if c >= 2:
                return list(g)
    return list(dict.fromkeys(seq))[:max_len] if len(seq) >= 2 else []


# ------------------------------------------------------------------ measurements
def swing_ratio(hits: np.ndarray, T: float) -> dict | None:
    """Swing from inter-onset gaps. Pairs of 8ths (span T) or 16ths (span T/2) that alternate
    long-short are swung; ratio = long gap / pair span (0.5 straight, 0.67 triplet swing)."""
    g = np.diff(hits)
    best = None
    for level, L in (("8th", T), ("16th", T / 2)):
        short = g[(g > 0.22 * L) & (g < 0.44 * L)]
        long_ = g[(g > 0.56 * L) & (g < 0.8 * L)]
        straight = g[(g >= 0.44 * L) & (g <= 0.56 * L)]
        n = len(short) + len(long_)
        if len(short) >= 3 and len(long_) >= 3 and n > 1.5 * len(straight):
            r = float(np.median(long_) / (np.median(long_) + np.median(short)))
            cand = {"level": level, "ratio": round(r, 3), "swung": True}
        elif len(straight) >= 4:
            cand = {"level": level, "ratio": 0.5, "swung": False}
        else:
            continue
        if best is None or (cand["swung"] and not best["swung"]):
            best = cand
        if not cand["swung"]:
            break  # straight at the 8th level: done
    return best

def drum_profile(y: np.ndarray, bpm: float | None) -> dict:
    """Drum facts from a mono signal at SR: kick/snare/hat onsets and how they are spaced."""
    import librosa
    sr = 22050
    y = librosa.resample(np.asarray(y, dtype=np.float32), orig_sr=SR, target_sr=sr)
    S = np.abs(librosa.stft(y, n_fft=2048, hop_length=256))
    _, P = librosa.decompose.hpss(S, margin=2.0)
    freqs = librosa.fft_frequencies(sr=sr, n_fft=2048)
    times = librosa.frames_to_time(np.arange(S.shape[1]), sr=sr, hop_length=256)
    kick = _peaks(_band_env(P, freqs, 30, 120), times, 0.35, 0.12)
    snare = _peaks(_band_env(P, freqs, 1200, 4500), times, 0.35, 0.1)
    hats = _peaks(_band_env(P, freqs, 7000, 11000), times, 0.25, 0.04)
    dur = len(y) / sr
    out = {"kick_per_s": round(len(kick) / dur, 2), "snare_per_s": round(len(snare) / dur, 2),
           "hats_per_s": round(len(hats) / dur, 2)}
    if not bpm:
        return out
    T = 60.0 / bpm
    beats = dur / T
    out["hats_per_beat"] = round(len(hats) / beats, 2)
    out["kick_per_beat"] = round(len(kick) / beats, 2)
    out["snare_per_beat"] = round(len(snare) / beats, 2)
    # Everything below uses gaps between hits, not a beat grid, so a slightly-off tempo can't drift.
    # four-on-the-floor: most kick-to-kick gaps are one beat
    if len(kick) >= 6:
        g = np.diff(kick) / T
        out["kick_on_beats"] = round(float(np.mean(np.abs(g - 1.0) < 0.1)), 2)
    if len(hats) >= 4:
        gaps = np.diff(hats)
        out["hat_roll"] = bool(np.mean(gaps < T / 5.5) > 0.08)  # bursts faster than 16ths
    sw = swing_ratio(hats, T) if len(hats) >= 8 else None
    if sw is None and len(hats) < 8:
        sw = swing_ratio(np.sort(np.concatenate([hats, snare, kick])), T)
    if sw is not None:
        out["swing"] = sw
    # where snares sit in a 4-beat cycle (phase-free): spacing between snares in beats
    if len(snare) >= 4:
        sp = np.diff(snare) / T
        sp = sp[(sp > 0.3) & (sp < 4.6)]
        if len(sp):
            out["snare_spacing_beats"] = round(float(np.median(sp)), 2)
    return out


def tone_profile(x: np.ndarray) -> dict:
    """Bass weight, high-frequency roll-off and stereo width of a stereo signal."""
    import librosa
    m = x.mean(axis=1)
    S = np.abs(librosa.stft(m, n_fft=4096, hop_length=2048)) ** 2
    f = librosa.fft_frequencies(sr=SR, n_fft=4096)
    tot = S.sum() + 1e-12
    sub = S[(f >= 25) & (f < 90)].sum() / tot
    low = S[(f >= 90) & (f < 250)].sum() / tot
    spec = S.mean(axis=1)
    cum = np.cumsum(spec) / (spec.sum() + 1e-12)
    roll95 = float(f[np.searchsorted(cum, 0.995)])
    mid, side = (x[:, 0] + x[:, 1]) / 2, (x[:, 0] - x[:, 1]) / 2
    width = float(np.sqrt(np.mean(side ** 2)) / (np.sqrt(np.mean(mid ** 2)) + 1e-9))
    return {"sub_share": round(float(sub), 3), "low_share": round(float(low), 3),
            "rolloff_hz": round(roll95), "stereo_width": round(width, 3)}


# ------------------------------------------------------------------ interpretation
def _in(b, lo, hi):
    return b is not None and lo <= b <= hi


def guess_genres(f: dict) -> list[dict]:
    """Score genres from measured features. Returns [{genre, score, why}] best first."""
    bpm = f.get("bpm")
    d = f.get("drums", {})
    t = f.get("tone", {})
    hpb = d.get("hats_per_beat", 0)
    swing = bool((d.get("swing") or {}).get("swung"))
    four = d.get("kick_on_beats", 0) >= 0.75
    sub = t.get("sub_share", 0)
    snare_sp = d.get("snare_spacing_beats")
    lofi = t.get("rolloff_hz", 20000) < 9000
    perc = f.get("percussive", 0.2)
    half = bpm / 2 if bpm and bpm > 120 else bpm
    dbl = bpm * 2 if bpm and bpm < 100 else bpm
    S: dict[str, tuple[float, list[str]]] = {}

    def add(g, s, why):
        sc, w = S.get(g, (0.0, []))
        S[g] = (sc + s, w + ([why] if why else []))

    if _in(bpm, 125, 175) or _in(dbl, 125, 175):
        if hpb >= 2.8 or d.get("hat_roll"):
            add("Trap", 2, "fast hi-hats/rolls over a half-time feel")
        if snare_sp and snare_sp >= 1.7:
            add("Trap", 1, "snare/clap every other beat at half time")
        if sub > 0.25:
            add("Trap", 1, "heavy sub-bass")
    if (_in(bpm, 136, 150) or _in(dbl, 136, 150)) and swing:
        add("Drill", 2.5, "swung/triplet hi-hats around 140 BPM")
        if sub > 0.25:
            add("Drill", 0.5, "sliding-808 weight in the sub")
    if _in(half, 65, 95) and lofi:
        add("Lo-fi", 2, "rolled-off, dusty top end")
    if _in(half, 65, 95) and swing:
        add("Lo-fi", 0.5, "lazy swing")
        add("Hip hop", 1, "swung groove")
    if _in(half, 80, 100) and snare_sp and 0.8 <= snare_sp <= 2.3 and not four:
        add("Hip hop", 1.5, "boom-bap backbeat")
    if four and _in(bpm, 115, 131):
        add("House", 3, "kick on every beat at house tempo")
    if four and _in(bpm, 125, 150):
        add("Techno", 2 + (0.5 if f.get("brightness_hz", 3000) < 2200 else 0), "four-on-the-floor, driving")
    if _in(bpm, 160, 180) and hpb >= 2.5 and not four:
        add("Drum and bass", 2.5, "fast broken beat around 170 BPM")
    if _in(bpm, 88, 100) and four and snare_sp and snare_sp < 1.6:
        add("Reggaeton", 2, "kick on every beat with syncopated snares (dembow-like)")
    if _in(bpm, 95, 118) and swing and not four:
        add("Afrobeats", 1.5, "syncopated, swung percussion at a mid tempo")
    if _in(half, 60, 80) and perc < 0.25 and not lofi and not swing and f.get("onset_density", 9) < 4:
        add("R&B", 1.5, "slow, smooth, more harmony than drums")
    if _in(bpm, 100, 130) and snare_sp and 1.7 <= snare_sp <= 2.3 and f.get("brightness_hz", 0) > 2500:
        add("Pop", 1, "bright backbeat")
    if perc < 0.12 and f.get("onset_density", 5) < 2.5:
        add("Ambient", 2, "few drums, sustained sound")
        add("Cinematic", 1.5, "sustained, wide arrangement")
    out = [{"genre": g, "score": round(sc, 2), "why": "; ".join(dict.fromkeys(w))} for g, (sc, w) in S.items()]
    return sorted(out, key=lambda r: -r["score"])


def guess_moods(f: dict) -> list[str]:
    minor = f.get("mode") == "minor"
    bright = f.get("brightness_hz", 2000)
    energy = f.get("energy", 0.5)
    bpm = f.get("bpm") or 100
    m = []
    if minor:
        m.append("Dark" if bright < 2600 or energy > 0.55 else "Sad")
    else:
        m.append("Uplifting" if energy > 0.55 else "Happy")
    if energy > 0.65 and bpm >= 120:
        m.append("Aggressive" if minor else "Energetic")
    elif energy < 0.4:
        m.append("Chill" if not minor else "Mysterious")
    if f.get("tone", {}).get("rolloff_hz", 20000) < 9000:
        m.append("Nostalgic")
    if f.get("tone", {}).get("stereo_width", 0) > 0.45 and energy < 0.5:
        m.append("Dreamy")
    return list(dict.fromkeys(m))[:3]


def describe(f: dict) -> dict:
    """Producer-style phrases: instruments/elements and an overall description."""
    d, t = f.get("drums", {}), f.get("tone", {})
    inst, desc = [], []
    sub = t.get("sub_share", 0)
    if sub > 0.35:
        inst.append("heavy 808 sub-bass")
    elif sub > 0.18:
        inst.append("deep bass")
    if d.get("kick_on_beats", 0) >= 0.75:
        inst.append("four-on-the-floor kick")
    elif d.get("kick_per_beat", 0) >= 0.4:
        inst.append("punchy kick")
    sp = d.get("snare_spacing_beats")
    if sp and d.get("snare_per_beat", 9) <= 1.2:  # more than that is usually other instruments, not a snare
        inst.append("half-time clap/snare" if sp >= 3 else "snare on 2 and 4" if sp >= 1.6 else "busy snare pattern")
    hpb = d.get("hats_per_beat", 0)
    if d.get("hat_roll"):
        inst.append("rapid hi-hat rolls")
    elif hpb >= 3.3:
        inst.append("16th-note hi-hats")
    elif hpb >= 1.6:
        inst.append("8th-note hi-hats")
    sw = d.get("swing") or {}
    if sw.get("swung"):
        desc.append("swung 16th-note groove (triplet feel)" if sw["level"] == "16th" else "swung, laid-back groove")
    reg = f.get("melody_register")
    if reg:
        desc.append(f"{reg} melody")
    if f.get("chord_loop"):
        desc.append(f"chord loop {' – '.join(f['chord_loop'])}")
    if f.get("key"):
        desc.append(f"in {f['key']}")
    roll = t.get("rolloff_hz", 20000)
    b = f.get("brightness_hz", 2500)
    desc.append("dusty, rolled-off lo-fi top end" if roll < 9000 else "dark, warm tone" if b < 1800
                else "bright, crisp mix" if b > 3200 else "warm, balanced tone")
    w = t.get("stereo_width", 0)
    if w > 0.45:
        desc.append("wide stereo")
    elif w < 0.08:
        desc.append("narrow, centred mix")
    if f.get("arc"):
        desc.append(f["arc"])
    return {"instruments": ", ".join(inst), "description": ", ".join(desc)}


# ------------------------------------------------------------------ main
def profile(x: np.ndarray, separate=None, progress=None) -> dict:
    """Full reference profile from a stereo clip. ``separate(x) -> (inst, voc)`` is optional."""
    from . import analysis
    p = progress or (lambda f, m: None)
    x = x[: SR * 240]
    p(0.05, "Reading tempo, key and structure")
    a = analysis.analyze_track(x, "ref")
    info = analysis.finalize_project([a])
    secs = list(info["sections"].values())
    energies = [s["energy"] for s in secs]
    s0, s1 = busiest_window(x)
    ex = np.ascontiguousarray(x[s0:s1])
    vocal_share = None
    inst = ex
    if separate is not None:
        p(0.35, "Removing vocals from the busiest 30 seconds")
        try:
            inst, voc = separate(ex)
            vocal_share = round(float(np.sqrt(np.mean(voc ** 2)) / (np.sqrt(np.mean(ex ** 2)) + 1e-9)), 3)
        except Exception as e:  # noqa: BLE001 – the profile still works on the full mix
            log.warning("reference separation skipped: %s", e)
            inst = ex
    p(0.7, "Measuring drums, bass and tone")
    # key, chords and melody from the (vocal-free) excerpt with sub-bass filtered out: 808s and kicks
    # carry little pitch information but dominate the energy and pull the key off
    from scipy.signal import butter, sosfiltfilt
    harm_src = inst if vocal_share is not None and vocal_share > 0.12 else ex  # separation only when it helps
    hp = sosfiltfilt(butter(4, 110, "highpass", fs=SR, output="sos"), harm_src, axis=0).astype(np.float32)
    ai = analysis.analyze_track(hp, "ref-harmony")
    key_src = ai if ai["key"]["label"] != "Uncertain" else a
    bpm = a["tempo"]["bpm"] if a["tempo"]["pulsed"] else None
    if bpm and bpm < 60:  # beat trackers often lock onto half time on short or sparse clips
        bpm = bpm * 2
    drums = drum_profile(inst.mean(axis=1), bpm)
    tone = tone_profile(inst)
    loop = chord_loop((ai.get("chords") or {}).get("segments", []))
    notes = [n[1] for n in ai.get("melody", {}).get("notes", [])]
    reg = None
    if len(notes) >= 8:
        med = float(np.median(notes))
        reg = "high-register" if med >= 74 else "low-register" if med < 60 else "mid-register"
    arc = None
    if len(energies) >= 3:
        k = max(1, len(energies) // 3)
        first, last = np.mean(energies[:k]), np.mean(energies[-k:])
        peak = max(energies)
        arc = ("builds from a sparse intro to a full drop" if peak - first > 0.25 and energies.index(peak) > 0
               else "steady energy throughout" if peak - min(energies) < 0.15 else
               "drops out and comes back in" if min(energies[1:-1] or [1]) < min(first, last) - 0.15 else None)
    f = {"bpm": bpm, "bpm_alternatives": a["tempo"].get("octave_alternatives", []),
         "tempo_confidence": a["tempo"]["confidence"],
         "key": key_src["key"]["label"] if key_src["key"]["label"] != "Uncertain" else "",
         "mode": key_src["key"].get("mode"), "key_confidence": key_src["key"]["confidence"],
         "chord_loop": loop, "harmony": ai.get("harmony", {}).get("description", ""),
         "brightness_hz": a["brightness_hz"], "percussive": a["percussive_ratio"],
         "onset_density": a["onset_density"], "loudness_db": a["loudness_db"],
         "energy": round(float(np.mean(energies)) if energies else 0.5, 2), "arc": arc,
         "melody_register": reg, "drums": drums, "tone": tone, "vocal_share": vocal_share,
         "excerpt": [round(s0 / SR, 1), round(s1 / SR, 1)], "duration": round(len(x) / SR, 1)}
    f["genres"] = guess_genres(f)[:3]
    g = f["genres"]
    f["genre_confident"] = bool(g and g[0]["score"] >= 2 and (len(g) == 1 or g[0]["score"] - g[1]["score"] >= 1))
    f["moods"] = guess_moods(f)
    f["suggested"] = describe(f)
    p(1.0, "Done")
    return f, inst
