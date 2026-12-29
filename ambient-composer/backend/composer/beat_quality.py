"""Scores a generated beat so the best of several takes can be kept automatically.

This is the "generate several, keep the best" step that Suno-style services do (two takes per prompt)
and that ACE-Step's own guide recommends ("large batch + automatic scoring"). It runs inside the Kaggle
notebook right after each take, so only the winner is sent back, and is also used by the app.

The file is self-contained (numpy + scipy only, no package imports) because the notebook copies its
source next to the ACE-Step server.

What a take is marked down for, each measured on the whole track:

* broken audio: silent, NaN, or almost nothing there
* dropouts: stretches that fall far below the track's normal level away from the start and end
* clipping, or a take squashed flat
* a lopsided tone: a spectrum far from the gentle downward tilt of finished mixes, or with big holes/humps
* hiss: a steady noise floor in the top octave that never drops between hits
* a weak groove: no clear repeating pulse (or one far from the asked tempo)
* no movement (one flat loudness for minutes) or wild jumps in level
* no song structure: one loop for the whole track instead of parts that change (verse, chorus, bridge...)
* phase problems between left and right
"""
from __future__ import annotations

import numpy as np
from scipy.signal import resample_poly, stft

ANALYSIS_SR = 22050
WEIGHTS = {"dropouts": 1.5, "clipping": 2.0, "tone": 2.0, "hiss": 1.0, "groove": 2.0, "movement": 1.0, "structure": 2.0,
           "stereo": 1.0}


def _mono(x: np.ndarray) -> np.ndarray:
    return x.mean(axis=1) if x.ndim == 2 else x


def _db(v):
    return 10 * np.log10(np.maximum(v, 1e-12))


def _clamp01(v: float) -> float:
    return float(min(1.0, max(0.0, v)))


def score(x: np.ndarray, sr: int, bpm: float | None = None) -> dict:
    """Quality score 0-100 (higher is better) with the part scores (each 0-1) behind it."""
    x = np.asarray(x, dtype=np.float64)
    if x.ndim == 1:
        x = x[:, None]
    if x.size == 0 or not np.isfinite(x).all():
        return {"score": 0.0, "broken": True, "reason": "no audio or invalid samples", "parts": {}}
    rms = float(np.sqrt(np.mean(x ** 2)))
    if rms < 10 ** (-50 / 20) or len(x) < 5 * sr:
        return {"score": 0.0, "broken": True, "reason": "silent or too short", "parts": {}}

    parts = {}
    clip_frac = float(np.mean(np.abs(x) >= 0.999))
    # 0.1 % of samples at full scale scores 0; so does a take squashed flat (peaks barely above the average)
    sec = len(x) // sr
    w = x[: sec * sr].reshape(sec, sr, -1)
    crest = float(np.median(_db(np.max(w ** 2, axis=(1, 2)) / (np.mean(w ** 2, axis=(1, 2)) + 1e-12))))
    parts["clipping"] = min(_clamp01(1 - clip_frac / 0.001), _clamp01((crest - 4.0) / 4.0))

    if x.shape[1] >= 2:
        l, r = x[:, 0], x[:, 1]
        corr = float(np.sum(l * r) / (np.sqrt(np.sum(l * l) * np.sum(r * r)) + 1e-12))
        parts["stereo"] = _clamp01((corr + 0.1) / 0.5)  # negative correlation = phase trouble
    else:
        parts["stereo"] = 1.0

    m = _mono(x)
    if sr != ANALYSIS_SR:
        g = np.gcd(int(sr), ANALYSIS_SR)
        m = resample_poly(m, ANALYSIS_SR // g, int(sr) // g)
    sr2 = ANALYSIS_SR

    # dropouts + movement, from 0.5-s loudness
    hop = sr2 // 2
    n = len(m) // hop
    win = m[: n * hop].reshape(n, hop)
    lev = _db(np.mean(win ** 2, axis=1))
    body = lev[6:-6] if n > 20 else lev  # the first and last 3 s may fade in/out
    med = float(np.median(body))
    drops = float(np.mean(body < med - 25))
    parts["dropouts"] = _clamp01(1 - drops / 0.05)  # 5 % of the track gone scores 0
    k = 6  # 3-s averages
    lt = _db(np.convolve(10 ** (lev / 10), np.ones(k) / k, mode="valid"))[3:-3]
    spread = float(np.std(lt)) if len(lt) > 4 else 0.0
    # 1.5-6 dB of movement over the song is normal; a static loop or big jumps are not
    parts["movement"] = _clamp01(min(spread / 1.5, 1.0) * (1.0 if spread <= 6 else max(0.0, 1 - (spread - 6) / 6)))

    # spectrum
    f, _, Z = stft(m, sr2, nperseg=2048, noverlap=1024, boundary=None)
    P = np.abs(Z) ** 2
    avg = P.mean(axis=1)
    edges = 62.5 * 2 ** np.arange(0, 8.5, 0.5)  # half-octave bands 62.5 Hz - 11 kHz
    centers, bands = [], []
    for lo, hi in zip(edges[:-1], edges[1:]):
        sel = (f >= lo) & (f < hi)
        if sel.any():
            centers.append(np.sqrt(lo * hi))
            bands.append(avg[sel].mean())
    oct_ = np.log2(np.array(centers) / 1000.0)
    bdb = _db(np.array(bands))
    slope, icpt = np.polyfit(oct_, bdb, 1)
    resid = bdb - (slope * oct_ + icpt)
    rough = float(np.sqrt(np.mean(resid ** 2)))
    # finished beats sit around -3 to -7 dB per octave (per-bin power); far off means dull or harsh
    slope_pen = max(0.0, abs(slope + 5.0) - 2.5) / 4.0
    parts["tone"] = _clamp01(1 - slope_pen - max(0.0, rough - 6.0) / 12.0)

    top = (f >= 7000) & (f < 10500)
    mid = (f >= 300) & (f < 3000)
    te = P[top].sum(axis=0)
    me = P[mid].sum(axis=0) + 1e-12
    floor = float(np.percentile(te, 10) / (np.median(te) + 1e-12))
    loud_top = float(_db(np.median(te) / np.median(me)))
    # a top octave that is both fairly loud and never dips between hits is hiss, not hi-hats
    parts["hiss"] = _clamp01(1 - max(0.0, floor - 0.35) / 0.45 * _clamp01((loud_top + 30) / 15))

    # groove: how clearly the onset envelope repeats at a musical pulse
    flux = np.maximum(0.0, np.diff(_db(P[(f > 30) & (f < 8000)] + 1e-10), axis=1)).sum(axis=0)
    flux = flux - np.convolve(flux, np.ones(16) / 16, mode="same")
    flux = np.maximum(flux, 0)
    fps = sr2 / 1024
    if len(flux) > fps * 8 and flux.std() > 0:
        e = (flux - flux.mean()) / flux.std()
        ac = np.correlate(e, e, mode="full")[len(e) - 1:] / len(e)
        lo, hi = int(fps * 60 / 200), int(fps * 60 / 50)
        lags = np.arange(lo, min(hi, len(ac)))
        pk = float(ac[lags].max()) if len(lags) else 0.0
        clarity = _clamp01((pk - 0.05) / 0.35)
        if bpm:
            period = fps * 60 / float(bpm)
            near = []
            for mult in (0.5, 1.0, 2.0):
                c = int(round(period * mult))
                if lo <= c < len(ac):
                    near.append(ac[max(lo, c - 2): c + 3].max())
            on_tempo = _clamp01((max(near) - 0.02) / max(pk - 0.02, 1e-6)) if near else 0.5
            clarity *= 0.6 + 0.4 * on_tempo
        parts["groove"] = clarity
    else:
        parts["groove"] = 0.0

    parts["structure"] = _structure(P, f, sr2 / 1024, len(m) / sr2)

    tot = sum(WEIGHTS[k] * parts[k] for k in WEIGHTS) / sum(WEIGHTS.values())
    return {"score": round(100 * tot, 1), "broken": False, "reason": None,
            "parts": {k: round(v, 3) for k, v in parts.items()}}


def _structure(P: np.ndarray, f: np.ndarray, fps: float, seconds: float) -> float:
    """How song-like the form is: the sound changes clearly every so often (new sections), and the
    sections differ in weight (quiet verse, big chorus). A loop repeated for minutes scores low."""
    edges = 40 * 2 ** np.arange(0, 9.5, 0.5)  # half-octave bands, 40 Hz - 9 kHz
    bands = np.array([P[(f >= lo) & (f < hi)].sum(axis=0) for lo, hi in zip(edges[:-1], edges[1:])])
    w = max(1, int(round(2 * fps)))  # 2-s windows
    n = bands.shape[1] // w
    if n < 16:
        return 0.5
    B = _db(bands[:, : n * w].reshape(len(bands), n, w).mean(axis=2)).T  # (windows, bands)
    loud = B.max(axis=1)
    F = B - B.mean(axis=1, keepdims=True)  # the spectrum's shape (what plays), apart from level
    F = np.c_[F, (loud - loud.mean())[:, None]]
    F = F / (np.linalg.norm(F, axis=1, keepdims=True) + 1e-9)
    S = F @ F.T
    L = 4  # 8 s either side
    K = np.ones((2 * L, 2 * L))
    K[:L, L:] = K[L:, :L] = -1
    pad = np.pad(S, L, mode="edge")
    nov = np.array([(pad[i:i + 2 * L, i:i + 2 * L] * K).sum() / (4 * L * L) for i in range(n)])
    nov[: L] = nov[-L:] = 0  # the very start and end (fades) don't count
    peaks = [i for i in range(1, n - 1) if nov[i] >= nov[i - 1] and nov[i] > nov[i + 1] and nov[i] > 0.08]
    kept: list[int] = []
    for i in sorted(peaks, key=lambda i: -nov[i]):
        if all(abs(i - j) >= 4 for j in kept):
            kept.append(i)
    want = max(3.0, seconds / 45)  # a section change every ~30-45 s is normal for a song
    changes = _clamp01(len(kept) / want)
    lev = np.convolve(loud, np.ones(4) / 4, mode="valid")[2:-2]
    contrast = float(np.percentile(lev, 90) - np.percentile(lev, 15)) if len(lev) > 8 else 0.0
    weight = _clamp01((contrast - 1.0) / 4.0)  # 5 dB between the quiet and the big parts scores full
    return round(0.6 * changes + 0.4 * weight, 3)


def best(scores: list[dict]) -> int:
    """Index of the best take (broken takes never win while another one works)."""
    return max(range(len(scores)), key=lambda i: (not scores[i].get("broken"), scores[i].get("score", 0)))
