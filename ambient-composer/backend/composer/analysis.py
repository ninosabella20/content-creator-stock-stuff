"""Musical analysis (librosa + numpy).

Two passes:

1. ``analyze_track`` – per recording: tempo/pulse, key, chords, segmentation into
   sections, per-section descriptors (loudness, brightness, onset density, harmonic
   and percussive balance, melodic activity, local key, junction features used by
   the transition engine) and heuristic timbre/mood descriptors.
2. ``finalize_project`` – across all recordings: project-relative energy, section
   roles (intro / theme / development / climax / atmospheric / ending) and
   recurring-theme detection (key-invariant subsequence DTW on upper-register
   chroma).

Everything here is signal analysis with stated confidence. Labels for timbre and
mood are heuristics derived from those measurements, not a trained classifier,
and are reported as such (``method`` fields). An optional AI listener (see
``providers``) can add model-based descriptions on top.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass

import librosa
import numpy as np

from .audio_io import SR, to_mono

log = logging.getLogger(__name__)

ASR = 22050
HOP = 512
FPS = ASR / HOP
AGG = 0.5  # seconds per segmentation frame
PITCHES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
# Krumhansl-Kessler key profiles
KK_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
KK_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
ROMAN = ["I", "bII", "II", "bIII", "III", "IV", "#IV", "V", "bVI", "VI", "bVII", "VII"]


def _r(x: float, n: int = 3) -> float:
    return float(round(float(x), n))


# --------------------------------------------------------------------------- key
def estimate_key(chroma_profile: np.ndarray) -> dict:
    """Krumhansl-Schmuckler key estimate with an honest confidence value."""
    prof = np.asarray(chroma_profile, dtype=float)
    if prof.sum() <= 0 or np.allclose(prof, prof[0]):
        return {"tonic": None, "mode": None, "label": "Uncertain", "confidence": 0.0,
                "alternatives": [], "method": "Krumhansl-Schmuckler chroma correlation"}
    scores = []
    for mode, ref in (("major", KK_MAJOR), ("minor", KK_MINOR)):
        for tonic in range(12):
            r = np.corrcoef(prof, np.roll(ref, tonic))[0, 1]
            scores.append((float(r), tonic, mode))
    scores.sort(reverse=True)
    best = scores[0]
    rel = ((best[1] + 3) % 12, "major") if best[2] == "minor" else ((best[1] - 3) % 12, "minor")
    # margin against the best key that is neither the winner nor its relative
    others = [s for s in scores[1:] if (s[1], s[2]) != rel]
    margin = best[0] - others[0][0]
    conf = 0.55 * np.clip((best[0] - 0.45) / 0.4, 0, 1) + 0.45 * np.clip(margin / 0.18, 0, 1)
    rel_score = next(s[0] for s in scores if (s[1], s[2]) == rel)
    alts = []
    if best[0] - rel_score < 0.06:
        alts.append(f"{PITCHES[rel[0]]} {rel[1]} (relative key, nearly as likely)")
    if others[0][0] > best[0] - 0.05:
        alts.append(f"{PITCHES[others[0][1]]} {others[0][2]}")
    label = f"{PITCHES[best[1]]} {best[2]}" if conf >= 0.25 else "Uncertain"
    return {"tonic": best[1], "mode": best[2], "label": label, "confidence": _r(conf, 2),
            "correlation": _r(best[0]), "alternatives": alts,
            "method": "Krumhansl-Schmuckler chroma correlation"}


def key_distance(a: dict, b: dict) -> float | None:
    """Circle-of-fifths distance (0..6) between two keys; relative keys count as 0."""
    if a.get("tonic") is None or b.get("tonic") is None:
        return None

    def major_equiv(k):  # map minor to its relative major
        return (k["tonic"] + 3) % 12 if k["mode"] == "minor" else k["tonic"]

    d = (major_equiv(b) - major_equiv(a)) * 7 % 12  # semitone diff -> fifths
    return float(min(d, 12 - d))


# ------------------------------------------------------------------------ chords
def _chord_templates() -> tuple[np.ndarray, list[str]]:
    T, names = [], []
    for q, iv in (("", (0, 4, 7)), ("m", (0, 3, 7))):
        for root in range(12):
            t = np.zeros(12)
            for w, i in zip((1.0, 0.8, 0.9), iv):
                t[(root + i) % 12] = w
            T.append(t / np.linalg.norm(t))
            names.append(PITCHES[root] + q)
    return np.array(T), names


CHORD_T, CHORD_NAMES = _chord_templates()


def estimate_chords(chroma: np.ndarray, times: np.ndarray, key: dict) -> dict:
    """Triad template matching smoothed by Viterbi decoding."""
    c = chroma / (np.linalg.norm(chroma, axis=0, keepdims=True) + 1e-9)
    sim = CHORD_T @ c  # (24, T)
    prob = np.exp(sim * 12)
    prob /= prob.sum(axis=0, keepdims=True)
    trans = librosa.sequence.transition_loop(24, 0.75)
    path = librosa.sequence.viterbi(prob, trans)
    segs = []
    for i, ch in enumerate(path):
        s = float(sim[ch, i])
        ch = int(ch)
        if segs and segs[-1]["chord"] == CHORD_NAMES[ch]:
            segs[-1]["end"] = float(times[min(i + 1, len(times) - 1)])
            segs[-1]["_s"].append(s)
        else:
            segs.append({"chord": CHORD_NAMES[ch], "start": float(times[i]),
                         "end": float(times[min(i + 1, len(times) - 1)]), "_s": [s], "_i": ch})
    out, dur_by = [], {}
    for sg in segs:
        conf = float(np.clip((np.mean(sg["_s"]) - 0.55) / 0.35, 0, 1))
        d = sg["end"] - sg["start"]
        dur_by[sg["_i"]] = dur_by.get(sg["_i"], 0) + d
        out.append({"chord": sg["chord"], "start": _r(sg["start"], 2), "end": _r(sg["end"], 2),
                    "confidence": _r(conf, 2)})
    top = sorted(dur_by, key=dur_by.get, reverse=True)[:5]
    summary = []
    for ci in top:
        name = CHORD_NAMES[ci]
        numeral = None
        if key.get("tonic") is not None:
            ci = int(ci)
            root, minor = ci % 12, ci >= 12
            n = ROMAN[(root - key["tonic"]) % 12]
            numeral = n.lower() if minor else n
        summary.append({"chord": name, "numeral": numeral,
                        "share": _r(dur_by[ci] / max(1e-9, sum(dur_by.values())), 2)})
    mean_conf = float(np.mean([o["confidence"] for o in out])) if out else 0.0
    return {"segments": out[:400], "summary": summary, "confidence": _r(mean_conf, 2),
            "method": "triad templates + Viterbi smoothing (major/minor triads only)"}


# ----------------------------------------------------------------- segmentation
def _checkerboard(L: int) -> np.ndarray:
    g = np.exp(-0.5 * (np.linspace(-1.5, 1.5, 2 * L) ** 2))
    k = np.outer(g, g)
    sign = np.ones((2 * L, 2 * L))
    sign[:L, L:] = -1
    sign[L:, :L] = -1
    return k * sign


def novelty(ssm: np.ndarray, L: int) -> np.ndarray:
    n = len(ssm)
    K = _checkerboard(L)
    pad = np.pad(ssm, L, mode="edge")
    nov = np.array([(pad[i:i + 2 * L, i:i + 2 * L] * K).sum() for i in range(n)])
    nov = np.maximum(nov, 0)
    return nov / (nov.max() + 1e-9)


def segment(feat: np.ndarray, min_len: float = 9.0, max_len: float = 70.0) -> tuple[list[int], np.ndarray]:
    """Boundaries (in AGG frames) from multi-scale Foote novelty on a cosine SSM."""
    f = feat / (np.linalg.norm(feat, axis=0, keepdims=True) + 1e-9)
    ssm = f.T @ f
    n = ssm.shape[0]
    nov = 0.5 * novelty(ssm, max(4, int(6 / AGG))) + 0.5 * novelty(ssm, max(6, int(12 / AGG)))
    wait = int(min_len / AGG)
    pk = librosa.util.peak_pick(nov, pre_max=8, post_max=8, pre_avg=20, post_avg=20,
                                delta=0.04, wait=wait)
    bounds = sorted({0, n, *[int(p) for p in pk if wait <= p <= n - wait]})
    # merge too-short sections into the neighbour with the weaker boundary
    changed = True
    while changed and len(bounds) > 2:
        changed = False
        for i in range(len(bounds) - 1):
            if (bounds[i + 1] - bounds[i]) * AGG < min_len:
                if i == 0:
                    bounds.pop(1)
                elif i + 1 == len(bounds) - 1:
                    bounds.pop(i)
                else:
                    bounds.pop(i if nov[bounds[i]] < nov[bounds[i + 1]] else i + 1)
                changed = True
                break
    # split overly long sections at the strongest internal novelty
    out = [bounds[0]]
    for a, b in zip(bounds[:-1], bounds[1:]):
        while (b - a) * AGG > max_len:
            lo, hi = a + wait, b - wait
            if hi <= lo:
                break
            cut = lo + int(np.argmax(nov[lo:hi]))
            out.append(cut)
            a = cut
        out.append(b)
    return sorted(set(out)), nov


# --------------------------------------------------------------- descriptors
def timbre_label(d: dict) -> dict:
    """Heuristic instrumentation/timbre description from spectral measurements."""
    perc, cent, onset, flat, low = (d["percussive_ratio"], d["brightness_hz"],
                                    d["onset_density"], d["flatness"], d["low_ratio"])
    tags = []
    if perc > 0.38 or (onset > 2.2 and perc > 0.28):
        tags.append(("Percussive / rhythmic (drums, ostinato or plucked attacks)", 0.55))
    if perc < 0.25 and onset < 1.3:
        if cent < 1400:
            tags.append(("Sustained, warm textures (strings / pads / choir likely)", 0.5))
        else:
            tags.append(("Sustained, bright tones (strings / brass / synth likely)", 0.45))
    elif perc < 0.32 and 1.0 <= onset <= 3.5 and cent < 2200:
        tags.append(("Melodic articulated lines (strings, winds, piano or harp)", 0.4))
    if cent > 2600:
        tags.append(("Bright, high-register content", 0.45))
    if low > 0.45:
        tags.append(("Strong low end (bass, low brass, drones)", 0.5))
    if flat > 0.08:
        tags.append(("Noise-like / textural layer (synths, effects, cymbals)", 0.35))
    if not tags:
        tags.append(("Mixed orchestral/hybrid texture", 0.3))
    return {"tags": [t for t, _ in tags], "primary": tags[0][0],
            "confidence": _r(max(c for _, c in tags), 2),
            "method": "heuristic from spectral measurements (not an instrument classifier)"}


def mood_label(energy: float, onset_n: float, bright_n: float, key: dict, pulse: float) -> dict:
    arousal = float(np.clip(0.55 * energy + 0.25 * onset_n + 0.1 * bright_n + 0.1 * pulse, 0, 1))
    mode_v = 0.0
    if key.get("mode"):
        mode_v = (0.5 if key["mode"] == "major" else -0.5) * float(key.get("confidence") or 0)
    valence = float(np.clip(0.5 + mode_v * 0.9 + 0.25 * (bright_n - 0.5), 0, 1))
    if arousal > 0.62:
        label = "Heroic / triumphant" if valence > 0.55 else "Tense / dramatic"
    elif arousal < 0.33:
        label = "Serene / hopeful" if valence > 0.55 else ("Melancholic / brooding" if valence < 0.42
                                                         else "Still / meditative")
    else:
        label = "Warm / lyrical" if valence > 0.55 else ("Mysterious / contemplative"
                                                         if valence < 0.45 else "Reflective")
    conf = 0.35 + 0.25 * float(key.get("confidence") or 0)
    return {"label": label, "arousal": _r(arousal, 2), "valence": _r(valence, 2),
            "confidence": _r(conf, 2),
            "method": "heuristic: arousal from energy/onsets/tempo, valence from mode/brightness"}


@dataclass
class Frames:
    t: np.ndarray            # frame times (s)
    rms_db: np.ndarray
    centroid: np.ndarray
    flatness: np.ndarray
    perc: np.ndarray         # percussive energy ratio per frame
    low: np.ndarray          # <200 Hz energy ratio
    onset: np.ndarray
    chroma: np.ndarray       # 12 x T (harmonic component)
    melody: np.ndarray       # predominant upper-register pitch (MIDI, NaN = none) per frame
    mfcc: np.ndarray         # 20 x T


def _frame_features(y: np.ndarray) -> Frames:
    S = np.abs(librosa.stft(y, n_fft=2048, hop_length=HOP))
    H, P = librosa.decompose.hpss(S, margin=1.5)
    T = S.shape[1]
    t = librosa.frames_to_time(np.arange(T), sr=ASR, hop_length=HOP)
    rms = librosa.feature.rms(S=S)[0]
    rms_db = 20 * np.log10(rms + 1e-6)
    freqs = librosa.fft_frequencies(sr=ASR, n_fft=2048)
    power = S ** 2
    tot = power.sum(axis=0) + 1e-12
    low = power[freqs < 200].sum(axis=0) / tot
    perc = (P ** 2).sum(axis=0) / ((H ** 2).sum(axis=0) + (P ** 2).sum(axis=0) + 1e-12)
    centroid = librosa.feature.spectral_centroid(S=S, sr=ASR)[0]
    flat = librosa.feature.spectral_flatness(S=S)[0]
    mel = librosa.feature.melspectrogram(S=power, sr=ASR, n_mels=96)
    mfcc = librosa.feature.mfcc(S=librosa.power_to_db(mel), n_mfcc=20)
    onset = librosa.onset.onset_strength(S=librosa.power_to_db(mel), sr=ASR, hop_length=HOP)
    y_h = librosa.istft(H * np.exp(1j * np.angle(librosa.stft(y, n_fft=2048, hop_length=HOP))),
                        hop_length=HOP, length=len(y))
    chroma = librosa.feature.chroma_cqt(y=y_h, sr=ASR, hop_length=HOP, bins_per_octave=36)
    melody = predominant_melody(y_h)
    n = min(T, chroma.shape[1], len(melody), len(onset))
    return Frames(t[:n], rms_db[:n], centroid[:n], flat[:n], perc[:n], low[:n], onset[:n],
                  chroma[:, :n], melody[:n], mfcc[:, :n])


def predominant_melody(y_h: np.ndarray) -> np.ndarray:
    """Predominant pitch in C4..F#6 by harmonic summation on a CQT.

    Candidates whose sub-octave is strong are penalised (they are usually upper
    partials of an accompanying lower note). Frames without a clearly dominant
    candidate are NaN. This is a lightweight salience method, not a trained
    melody extractor: it works best when the melody is the loudest upper voice.
    """
    C = np.abs(librosa.cqt(y_h, sr=ASR, hop_length=HOP, fmin=librosa.note_to_hz("C3"),
                           n_bins=72, bins_per_octave=12))
    C = C / (np.percentile(C.max(axis=0), 95) + 1e-9)
    lo, hi = 12, 42
    sal = np.zeros((hi - lo, C.shape[1]))
    for i, p in enumerate(range(lo, hi)):
        for off, w in ((0, 1.0), (12, 0.6), (19, 0.4), (24, 0.3)):
            sal[i] += w * C[p + off]
        sal[i] -= 0.7 * C[p - 12]
    sal = np.maximum(sal, 0)
    top = np.argmax(sal, axis=0)
    val = sal[top, np.arange(sal.shape[1])]
    second = np.sort(sal, axis=0)[-2]
    midi = (top + lo + 48).astype(float)  # C3 = MIDI 48
    midi[~((val / (second + 1e-9) > 1.1) & (val > 0.08))] = np.nan
    return midi


def melody_notes(midi: np.ndarray, min_dur: float = 0.12, t0: float = 0.0,
                 with_times: bool = False):
    """Note sequence from a frame contour, with A-B-A-B oscillations collapsed."""
    out, cur, n, start = [], None, 0, 0
    for k, v in enumerate(list(midi) + [np.nan]):
        if cur is not None and (np.isnan(v) or v != cur):
            if n / FPS >= min_dur and (not out or out[-1][0] != cur):
                out.append((float(cur), t0 + start / FPS))
            cur, n = None, 0
        if not np.isnan(v):
            if cur is None:
                cur, n, start = v, 1, k
            else:
                n += 1
    col: list = []
    for x in out:
        col.append(x)
        while len(col) >= 4 and col[-1][0] == col[-3][0] and col[-2][0] == col[-4][0]:
            col.pop()
            col.pop()
    return col if with_times else [c[0] for c in col]


def intervals(notes: list[float]) -> list[int]:
    return [int(np.clip(b - a, -12, 12)) for a, b in zip(notes[:-1], notes[1:])]


def _tempo(onset: np.ndarray, onset_rate: float) -> dict:
    """Tempo from onset autocorrelation peaks with a cinematic prior (~95 BPM).

    Pulse confidence is the prominence of the chosen autocorrelation peak above
    the median: sustained, free-time scores have a flat autocorrelation and are
    reported as having no clear pulse instead of a made-up BPM.
    """
    o = onset - onset.mean()
    ac = librosa.autocorrelate(o, max_size=int(4 * FPS))
    ac = ac / (ac[0] + 1e-9)
    lags = np.arange(len(ac)) / FPS
    band = np.where((lags >= 60 / 200) & (lags <= 60 / 40))[0]
    peaks = [i for i in band[1:-1] if ac[i] > ac[i - 1] and ac[i] >= ac[i + 1]]
    med = float(np.median(ac[band])) if len(band) else 0.0
    bpm, clarity = 0.0, 0.0
    if peaks:
        def score(i):
            return ac[i] * np.exp(-0.5 * (np.log2(60 / lags[i] / 95) / 0.9) ** 2)
        best = max(peaks, key=score)
        bpm, clarity = 60 / lags[best], float(ac[best])
        # octave check: dense onsets + a real peak at double tempo -> prefer it
        dbl = int(round(lags[best] / 2 * FPS))
        if bpm * 2 <= 180 and 2 < dbl < len(ac) - 2 and ac[dbl - 1:dbl + 2].max() > 0.25 \
                and onset_rate >= 0.85 * bpm * 2 / 60:
            bpm = bpm * 2
    prominence = clarity - med
    conf = float(np.clip(prominence / 0.6, 0, 1))
    pulsed = prominence >= 0.25 and bpm > 0
    beat_t = np.array([])
    if bpm > 0:
        _, beats = librosa.beat.beat_track(onset_envelope=onset, sr=ASR, hop_length=HOP,
                                           bpm=bpm, units="frames", tightness=200)
        beat_t = librosa.frames_to_time(beats, sr=ASR, hop_length=HOP)
    alt = [f"{bpm / 2:.0f}", f"{bpm * 2:.0f}"] if pulsed else []
    return {"bpm": _r(bpm, 1) if bpm > 0 else None, "confidence": _r(conf, 2),
            "pulse_clarity": _r(clarity, 2), "pulsed": bool(pulsed),
            "label": (f"{bpm:.0f} BPM" if pulsed else "No clear pulse (free-time / sustained)"),
            "octave_alternatives": alt, "beats": [_r(b, 3) for b in beat_t],
            "method": "librosa beat tracker + onset autocorrelation"}


def _agg(fr: Frames) -> tuple[np.ndarray, np.ndarray]:
    """Aggregate frame features to AGG-second blocks for segmentation."""
    step = max(1, int(round(AGG * FPS)))
    idx = np.arange(0, len(fr.t), step)
    def sync(m):
        return librosa.util.sync(np.atleast_2d(m), idx, aggregate=np.mean)
    mf = sync(fr.mfcc[1:14])
    mf = (mf - mf.mean(axis=1, keepdims=True)) / (mf.std(axis=1, keepdims=True) + 1e-6)
    ch = sync(fr.chroma)
    ch = ch / (np.linalg.norm(ch, axis=0, keepdims=True) + 1e-9)
    def z(v):
        return (v - v.mean()) / (v.std() + 1e-6)
    loud = z(sync(fr.rms_db))
    perc = z(sync(fr.perc))
    ons = z(librosa.util.sync(np.atleast_2d(fr.onset), idx, aggregate=np.mean))
    feat = np.vstack([mf * 0.6, ch * 2.2, loud * 0.9, perc * 0.6, ons * 0.5])
    feat = feat - feat.mean(axis=1, keepdims=True)
    times = np.append(fr.t[idx], fr.t[-1])[: feat.shape[1] + 1]
    return feat, times


def find_loop(feat: np.ndarray, agg_t: np.ndarray, t0: float, t1: float, beats: list[float],
              tempo: dict) -> dict | None:
    """Best internal jump (play to ``b``, continue from ``a``) for seamless extension.

    Compares 2 s feature windows (timbre, harmony, loudness, rhythm) around the two
    points; requires the repeated span to be at least 8 s (or 35 % of the section)
    so the repeat is not a short, noticeable loop. Pulsed material is snapped to
    whole bars so the beat grid survives the jump.
    """
    f = feat / (np.linalg.norm(feat, axis=0, keepdims=True) + 1e-9)
    i0, i1 = int(np.searchsorted(agg_t, t0)), int(np.searchsorted(agg_t, t1))
    W = 2  # +-1 s
    lo, hi = i0 + W + 2, i1 - W - 2
    min_gap = max(int(8 / AGG), int(0.35 * (i1 - i0)))
    if hi - lo <= min_gap:
        return None
    best = (-1.0, 0, 0)
    for b in range(lo + min_gap, hi + 1):
        for a in range(lo, b - min_gap + 1):
            sim = float(np.mean(np.sum(f[:, a - W:a + W] * f[:, b - W:b + W], axis=0)))
            if sim > best[0]:
                best = (sim, a, b)
    sim, a, b = best
    ta, tb = float(agg_t[a]), float(agg_t[b])
    if tempo.get("pulsed") and len(beats) > 8 and tempo.get("bpm"):
        bt = np.array(beats)
        ta = float(bt[np.argmin(np.abs(bt - ta))])
        bar = 4 * 60 / tempo["bpm"]
        k = max(1, round((tb - ta) / bar))
        tb = ta + k * bar
        if tb > t1 - 1:
            return None
    return {"a": _r(ta, 3), "b": _r(tb, 3), "similarity": _r(sim, 3),
            "gain_s": _r(tb - ta, 2), "usable": bool(sim >= 0.9)}


def _snap(t: float, beats: np.ndarray, onsets: np.ndarray, pulsed: bool, dur: float) -> float:
    if t <= 0.5:
        return 0.0
    if t >= dur - 0.5:
        return dur
    if pulsed and len(beats):
        b = beats[np.argmin(np.abs(beats - t))]
        if abs(b - t) < 1.2:
            return float(b)
    if len(onsets):
        o = onsets[np.argmin(np.abs(onsets - t))]
        if abs(o - t) < 0.8:
            return float(o)
    return float(t)


def _section_desc(fr: Frames, a: int, b: int, onsets: np.ndarray, t0: float, t1: float) -> dict:
    sl = slice(a, b)
    rms_db = fr.rms_db[sl]
    w = 10 ** (rms_db / 20)
    w = w / (w.sum() + 1e-9)
    loud = float(10 * np.log10((10 ** (rms_db / 10)).mean() + 1e-12))
    chroma_prof = (fr.chroma[:, sl] * w).sum(axis=1)
    notes = melody_notes(fr.melody[sl])
    iv = intervals(notes)
    note_rate = len(notes) / max(1e-9, t1 - t0)
    variety = len(set(iv)) / max(1, len(iv)) if iv else 0.0
    voiced = float(np.mean(~np.isnan(fr.melody[sl])))
    melodic = float(np.clip((note_rate - 0.3) / 0.9, 0, 1) * (0.6 + 0.4 * min(1, variety * 2)))
    n_on = int(((onsets >= t0) & (onsets < t1)).sum())
    j = max(1, int(3 * FPS))  # junction window: 3 s
    def junction(lo, hi):
        lo, hi = max(a, lo), min(b, hi)
        c = fr.chroma[:, lo:hi].mean(axis=1)
        return {"chroma": [_r(v) for v in c / (np.linalg.norm(c) + 1e-9)],
                "mfcc": [_r(v, 2) for v in fr.mfcc[:, lo:hi].mean(axis=1)],
                "loudness_db": _r(10 * np.log10((10 ** (fr.rms_db[lo:hi] / 10)).mean() + 1e-12), 2),
                "brightness_hz": _r(float(fr.centroid[lo:hi].mean()), 0),
                "melody_voiced": _r(float(np.mean(~np.isnan(fr.melody[lo:hi]))) if hi > lo else 0, 2)}
    head, tail = junction(a, a + j), junction(b - j, b)
    return {
        "loudness_db": _r(loud, 2),
        "peak_loudness_db": _r(float(np.percentile(rms_db, 95)), 2),
        "brightness_hz": _r(float(np.median(fr.centroid[sl])), 0),
        "flatness": _r(float(np.median(fr.flatness[sl])), 4),
        "percussive_ratio": _r(float((fr.perc[sl] * w).sum()), 3),
        "low_ratio": _r(float((fr.low[sl] * w).sum()), 3),
        "onset_density": _r(n_on / max(1e-9, t1 - t0), 2),
        "melodic": _r(melodic, 2),
        "melody_note_rate": _r(note_rate, 2),
        "melody_voiced": _r(voiced, 2),
        "melody_intervals": iv[:160],
        "chroma": [_r(v) for v in chroma_prof / (chroma_prof.sum() + 1e-9)],
        "mfcc_mean": [_r(v, 2) for v in fr.mfcc[:, sl].mean(axis=1)],
        "key": estimate_key(chroma_prof),
        "head": head, "tail": tail,
        "starts_quiet": bool(head["loudness_db"] < loud - 5),
        "ends_decaying": bool(tail["loudness_db"] < loud - 5),
        "dynamics": _r(float(np.percentile(rms_db, 95) - np.percentile(rms_db, 10)), 1),
    }


def analyze_track(x: np.ndarray, track_id: str, progress=None) -> dict:
    """Full per-recording analysis. ``x`` is the 44.1 kHz stereo cache."""
    def step(p, msg):
        if progress:
            progress(p, msg)
    step(0.05, "resampling")
    y = librosa.resample(to_mono(x), orig_sr=SR, target_sr=ASR, res_type="soxr_hq")
    dur = len(y) / ASR
    step(0.15, "spectral features")
    fr = _frame_features(y)
    step(0.45, "tempo and beats")
    onsets = librosa.onset.onset_detect(onset_envelope=fr.onset, sr=ASR, hop_length=HOP,
                                        units="time", backtrack=True)
    tempo = _tempo(fr.onset, len(onsets) / max(1.0, dur))
    beats = np.array(tempo["beats"])
    step(0.55, "key and harmony")
    w = 10 ** (fr.rms_db / 20)
    key = estimate_key((fr.chroma * w).sum(axis=1))
    if tempo["pulsed"] and len(beats) > 8:
        bf = librosa.time_to_frames(beats, sr=ASR, hop_length=HOP)
        bf = bf[bf < fr.chroma.shape[1]]
        csync = librosa.util.sync(fr.chroma, bf, aggregate=np.median)
        ctimes = np.append(0, beats[: csync.shape[1] - 1])
    else:
        step_n = int(FPS)
        idx = np.arange(0, fr.chroma.shape[1], step_n)
        csync = librosa.util.sync(fr.chroma, idx, aggregate=np.median)
        ctimes = fr.t[idx][: csync.shape[1]]
    chords = estimate_chords(csync, np.append(ctimes, dur), key)
    step(0.65, "structure")
    feat, agg_t = _agg(fr)
    bounds, nov = segment(feat)
    times = [_snap(float(agg_t[min(bi, len(agg_t) - 1)]), beats, onsets, tempo["pulsed"], dur)
             for bi in bounds]
    times[0], times[-1] = 0.0, dur
    times = sorted(set(round(t, 3) for t in times))
    step(0.8, "section descriptors")
    sections = []
    for i, (t0, t1) in enumerate(zip(times[:-1], times[1:])):
        if t1 - t0 < 3:
            continue
        a = int(t0 * FPS)
        b = max(a + 2, min(int(t1 * FPS), len(fr.t)))
        d = _section_desc(fr, a, b, onsets, t0, t1)
        sec_beats = [float(bt) for bt in beats if t0 <= bt < t1] if tempo["pulsed"] else []
        bi = int(np.clip(round(t0 / AGG), 0, len(nov) - 1))
        d.update({"id": f"{track_id}:s{len(sections)}", "track_id": track_id,
                  "index": len(sections), "start": _r(t0, 3), "end": _r(t1, 3),
                  "duration": _r(t1 - t0, 2),
                  "boundary_strength": _r(float(nov[bi]), 2) if i > 0 else 1.0,
                  "beats": [_r(bt, 3) for bt in sec_beats]})
        d["loop"] = find_loop(feat, agg_t, t0, t1, sec_beats, tempo)
        sections.append(d)
    # global descriptors
    glob = _section_desc(fr, 0, len(fr.t), onsets, 0, dur)
    step(0.95, "descriptors")
    return {
        "track_id": track_id, "duration": _r(dur, 3),
        "tempo": tempo, "key": key, "chords": chords,
        "loudness_db": glob["loudness_db"], "brightness_hz": glob["brightness_hz"],
        "onset_density": glob["onset_density"], "percussive_ratio": glob["percussive_ratio"],
        "melodic": glob["melodic"], "dynamics": glob["dynamics"],
        "timbre": timbre_label(glob),
        "harmony": {
            "description": _harmony_text(key, chords),
            "chroma_profile": glob["chroma"],
        },
        "sections": sections,
        "novelty": [_r(v, 3) for v in nov[:: max(1, len(nov) // 400)]],
        "melody": {"notes": [[_r(t, 2), p] for p, t in melody_notes(fr.melody, with_times=True)][:3000],
                   "method": "harmonic-summation predominant pitch (C4-F#6), oscillations collapsed"},
        "analysis_version": 3,
    }


def _harmony_text(key: dict, chords: dict) -> str:
    if not chords["summary"]:
        return "No stable harmony detected."
    nums = [c["numeral"] or c["chord"] for c in chords["summary"][:4]]
    parts = [c["chord"] + (f" ({c['numeral']})" if c["numeral"] else "") for c in chords["summary"][:4]]
    base = "Most frequent chords: " + ", ".join(parts)
    if key.get("label") == "Uncertain":
        return base + ". Tonal centre uncertain."
    return base + f". Harmonic movement centred on {key['label']} ({' – '.join(nums)})."


# ---------------------------------------------------------------- project pass
def _sw_matrix(q: list[int], y: list[int], mask_q=None, mask_y=None, self_pair=False):
    nq, ny = len(q), len(y)
    H = np.zeros((nq + 1, ny + 1))
    best, bpos = 0.0, None
    for i in range(1, nq + 1):
        if mask_q is not None and mask_q[i - 1]:
            continue
        qi, osc = q[i - 1], i > 1 and q[i - 1] == -q[i - 2]
        for j in range(1, ny + 1):
            if (mask_y is not None and mask_y[j - 1]) or (self_pair and abs(i - j) < 8):
                continue
            d = abs(qi - y[j - 1])
            sc = 2.0 if d == 0 else (0.5 if d == 1 else -1.5)
            if d <= 1 and osc:
                sc *= 0.35
            h = max(0.0, H[i - 1, j - 1] + sc, H[i - 1, j] - 1.2, H[i, j - 1] - 1.2)
            H[i, j] = h
            if h > best:
                best, bpos = h, (i, j)
    return H, best, bpos


def _traceback(H: np.ndarray, pos: tuple[int, int]) -> tuple[int, int, int, int]:
    i, j = pos
    while i > 0 and j > 0 and H[i, j] > 0:
        diag, up, left = H[i - 1, j - 1], H[i - 1, j], H[i, j - 1]
        if diag >= up and diag >= left:
            i, j = i - 1, j - 1
        elif up >= left:
            i -= 1
        else:
            j -= 1
    return i, pos[0], j, pos[1]


def local_alignments(q: list[int], y: list[int], self_pair: bool = False, k: int = 4,
                     min_score: float = 0.4) -> list[tuple[float, int, int, int, int]]:
    """Up to k non-overlapping Smith-Waterman alignments of two interval sequences.

    Scoring: exact interval +2, off by a semitone +0.5 (modal variant), else -1.5,
    gaps -1.2; matches inside back-and-forth oscillations (typical accompaniment
    figures) count 35 %. Score is normalised so ~10 matching intervals = 1.0.
    Returns (score, q_start, q_end, y_start, y_end) in interval indices.
    """
    if len(q) < 5 or len(y) < 5:
        return []
    mq, my = np.zeros(len(q), bool), np.zeros(len(y), bool)
    out = []
    for _ in range(k):
        H, best, pos = _sw_matrix(q, y, mq, my, self_pair)
        score = best / 20.0
        if pos is None or score < min_score:
            break
        a0, a1, b0, b1 = _traceback(H, pos)
        if a1 - a0 < 4 or b1 - b0 < 4:
            break
        out.append((min(1.0, score), a0, a1, b0, b1))
        mq[a0:a1] = True
        my[b0:b1] = True
        if self_pair:
            mq[b0:b1] = True
            my[a0:a1] = True
    return out


def _local_align(q: list[int], y: list[int]) -> float:
    al = local_alignments(q, y, k=1, min_score=0.0)
    return al[0][0] if al else 0.0


def theme_similarity(sa: dict, sb: dict) -> tuple[float, int]:
    """Transposition- and tempo-invariant melodic similarity (0..1+) of two sections.

    Returns (similarity, key offset in semitones between the sections' keys).
    """
    sim = max(_local_align(sa.get("melody_intervals", []), sb.get("melody_intervals", [])),
              _local_align(sb.get("melody_intervals", []), sa.get("melody_intervals", [])))
    ka, kb = sa.get("key", {}), sb.get("key", {})
    off = 0
    if ka.get("tonic") is not None and kb.get("tonic") is not None:
        off = int((kb["tonic"] - ka["tonic"]) % 12)
        off = off - 12 if off > 6 else off
    return min(1.0, sim), off


THEME_THRESHOLD = 0.5


def detect_themes(analyses: list[dict]) -> list[dict]:
    """Recurring melodic material across (and within) recordings.

    Each recording's melody note sequence is turned into intervals (transposition
    and tempo invariant). Smith-Waterman alignments between every pair of
    recordings, and of each recording with itself, give matching spans; spans
    that overlap in the same recording are merged; connected spans form a theme.
    """
    seqs = {}
    for a in analyses:
        notes = a.get("melody", {}).get("notes", [])
        seqs[a["track_id"]] = ([n[1] for n in notes], [n[0] for n in notes], a)
    spans: list[dict] = []
    edges: list[tuple[int, int, float]] = []

    def span(tid, i0, i1):
        _, times, a = seqs[tid]
        t0 = times[i0]
        t1 = times[min(i1 + 1, len(times) - 1)] if i1 + 1 < len(times) else a["duration"]
        spans.append({"track_id": tid, "start": t0, "end": max(t1, t0 + 1)})
        return len(spans) - 1

    ids = list(seqs)
    for x in range(len(ids)):
        for y in range(x, len(ids)):
            pa, pb = seqs[ids[x]][0], seqs[ids[y]][0]
            ia, ib = intervals(pa), intervals(pb)
            for sc, a0, a1, b0, b1 in local_alignments(ia, ib, self_pair=(x == y),
                                                        min_score=THEME_THRESHOLD):
                edges.append((span(ids[x], a0, a1), span(ids[y], b0, b1), sc))
    if not spans:
        return []
    # merge overlapping spans within a recording (union-find)
    parent = list(range(len(spans)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        parent[find(i)] = find(j)

    for i in range(len(spans)):
        for j in range(i + 1, len(spans)):
            si, sj = spans[i], spans[j]
            if si["track_id"] == sj["track_id"]:
                ov = min(si["end"], sj["end"]) - max(si["start"], sj["start"])
                if ov > 0.5 * min(si["end"] - si["start"], sj["end"] - sj["start"]):
                    union(i, j)
    for i, j, _ in edges:
        union(i, j)
    groups: dict[int, list[int]] = {}
    for i in range(len(spans)):
        groups.setdefault(find(i), []).append(i)
    themes = []
    secs_by = {a["track_id"]: a["sections"] for a in analyses}
    for members in groups.values():
        # occurrences = merged spans per recording region
        occ: list[dict] = []
        for i in sorted(members, key=lambda k: (spans[k]["track_id"], spans[k]["start"])):
            sp = spans[i]
            sc = max([e[2] for e in edges if i in (e[0], e[1])] or [0])
            if occ and occ[-1]["track_id"] == sp["track_id"] and sp["start"] <= occ[-1]["end"]:
                occ[-1]["end"] = max(occ[-1]["end"], sp["end"])
                occ[-1]["score"] = max(occ[-1]["score"], sc)
            else:
                occ.append({**sp, "score": sc})
        if len(occ) < 2:
            continue
        for o in occ:
            o["sections"] = [s["id"] for s in secs_by[o["track_id"]]
                             if min(s["end"], o["end"]) - max(s["start"], o["start"])
                             >= 0.35 * min(s["duration"], o["end"] - o["start"])]
            o["start"], o["end"], o["score"] = _r(o["start"], 2), _r(o["end"], 2), _r(o["score"], 2)
        tracks = sorted({o["track_id"] for o in occ})
        importance = len(tracks) + 0.3 * len(occ) + float(np.mean([o["score"] for o in occ]))
        themes.append({"occurrences": occ, "tracks": tracks, "importance": _r(importance, 2),
                       "confidence": _r(float(np.mean([o["score"] for o in occ])), 2),
                       "method": "melodic interval alignment (Smith-Waterman), key/tempo invariant"})
    themes.sort(key=lambda t: -t["importance"])
    for k, th in enumerate(themes):
        th["id"] = f"T{k + 1}"
        th["name"] = f"Theme {chr(65 + k)}" if k < 26 else f"Theme {k + 1}"
        ref = max(th["occurrences"], key=lambda o: (o["score"], o["end"] - o["start"]))
        th["reference"] = {"track_id": ref["track_id"], "start": ref["start"], "end": ref["end"]}
        th["members"] = [{"section_id": sid, "similarity": o["score"]}
                         for o in th["occurrences"] for sid in o["sections"]]
    return themes


def finalize_project(analyses: list[dict]) -> dict:
    """Project-relative energy, section roles and recurring themes."""
    secs = [s for a in analyses for s in a["sections"]]
    if not secs:
        return {"themes": [], "sections": {}}
    loud = np.array([s["loudness_db"] for s in secs])
    lo, hi = np.percentile(loud, 5), np.percentile(loud, 95)
    on = np.array([s["onset_density"] for s in secs])
    br = np.array([s["brightness_hz"] for s in secs])
    on_n = np.clip(on / (np.percentile(on, 95) + 1e-9), 0, 1)
    br_n = np.clip((br - br.min()) / (np.ptp(br) + 1e-9), 0, 1)
    tempo_by = {a["track_id"]: a["tempo"] for a in analyses}
    info: dict[str, dict] = {}
    for i, s in enumerate(secs):
        e_loud = float(np.clip((s["loudness_db"] - lo) / (hi - lo + 1e-9), 0, 1))
        energy = float(np.clip(0.5 * e_loud + 0.25 * on_n[i] + 0.1 * br_n[i]
                               + 0.15 * min(1, s["percussive_ratio"] / 0.4), 0, 1))
        tp = tempo_by[s["track_id"]]
        pulse = float(tp["confidence"]) if tp["pulsed"] else 0.0
        info[s["id"]] = {"energy": _r(energy, 3),
                         "mood": mood_label(energy, float(on_n[i]), float(br_n[i]), s["key"], pulse),
                         "timbre": timbre_label(s)}

    # ---- recurring themes: align whole-recording melody interval sequences,
    # cluster the matching time spans, then map spans onto sections.
    themes = detect_themes(analyses)
    for th in themes:
        for occ in th["occurrences"]:
            for sid in occ["sections"]:
                cur = info[sid].get("theme_similarity", 0)
                if occ["score"] >= cur:
                    info[sid]["theme_id"] = th["id"]
                    info[sid]["theme_similarity"] = occ["score"]
    # ---- roles
    energies = np.array([info[s["id"]]["energy"] for s in secs])
    climax_cut = max(0.7, float(np.percentile(energies, 85)))
    for a in analyses:
        ss = a["sections"]
        for k, s in enumerate(ss):
            e = info[s["id"]]["energy"]
            scores = {
                "intro": (0.75 if k == 0 else 0.0) + (0.25 if s["starts_quiet"] else 0) + (0.15 if e < 0.5 else 0),
                "ending": (0.6 if k == len(ss) - 1 else 0.0) + (0.3 if s["ends_decaying"] else 0) + (0.1 if e < 0.5 else 0),
                "climax": (0.7 if e >= climax_cut else 0.0) + 0.3 * s["percussive_ratio"] / 0.4,
                "atmospheric": 0.5 * (1 - s["melodic"]) + (0.3 if e < 0.45 else 0) + (0.2 if s["onset_density"] < 1 else 0),
                "theme": 0.65 * s["melodic"] + (0.35 if "theme_id" in info[s["id"]] else 0),
                "development": 0.5,
            }
            role = max(scores, key=scores.get)
            ranked = sorted(scores.values(), reverse=True)
            info[s["id"]]["role"] = role
            info[s["id"]]["role_confidence"] = _r(min(1.0, 0.4 + (ranked[0] - ranked[1])), 2)
            info[s["id"]]["role_scores"] = {k2: _r(v, 2) for k2, v in scores.items()}
    return {"themes": themes, "sections": info, "theme_threshold": THEME_THRESHOLD}


def describe_section(s: dict, extra: dict) -> str:
    role = extra.get("role", "section")
    mood = extra.get("mood", {}).get("label", "")
    names = {"intro": "Introduction", "ending": "Natural ending", "climax": "Climactic passage",
             "atmospheric": "Quiet atmospheric passage", "theme": "Melodic theme",
             "development": "Development"}
    base = names.get(role, role.title())
    return f"{base} · {mood.lower()}" if mood else base


def fmt_time(t: float) -> str:
    t = max(0.0, float(t))
    m, s = divmod(int(round(t)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


__all__ = ["analyze_track", "finalize_project", "estimate_key", "key_distance", "fmt_time",
           "describe_section", "theme_similarity", "math"]
