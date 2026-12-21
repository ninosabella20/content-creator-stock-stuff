"""Vocal repair: takes the faults out of a sung vocal without changing what is sung.

Works on the vocal alone (a separated stem or a dry take), stereo, 44.1 kHz. Each step only touches
the moments it finds, and leaves the rest of the vocal sample for sample as it was:

* ``cracks``     the pitch breaks away (a flip toward the octave, a squeak) and snaps back within a
                 fraction of a second: those frames are shifted back onto the line the voice was on
                 (TD-PSOLA, from the note before to the note after)
* ``warble``     the fast, steppy pitch of a cheap or overdone auto-tune: the pitch line is smoothed
                 just enough that note changes glide (vibrato, slower than ~8 Hz, is kept)
* ``dropouts``   the voice cuts out for a few hundredths of a second mid-note (a choppy export, a bad
                 edit, a glitchy stream): the hole is filled by continuing the voice from both sides,
                 pitch-period aligned
* ``clicks``     pops a few milliseconds long: their crackle (the part above 3 kHz) is taken out
* ``sibilance``  "s" and "t" sounds that hiss harder than the voice: turned down, only while they do

``repair`` returns the repaired vocal and a report of every fix (time and what was done).
"""
from __future__ import annotations

import numpy as np

from . import pitch

SR = 44100
HOP = 0.01  # pitch frames

STRENGTHS = {
    # Each step's sensitivity; measured on tools/cleanup_bench.py (sung words over beats, with leaky
    # separation): Light and Medium made no false fixes there, Strong a few (it finds the most).
    # crack: semitones off the line, longest crack (s), how fast it must snap (st per 10 ms), the
    #   longest a small (< 5 st) one may last, octave flips up to crack_fill_s rebuilt, not shifted;
    # warble: smoothing frames (0 = off), largest change (st); chop: dB the voice drops mid-note,
    #   how sharp its edges (ms, plus half a pitch period), how alike the dip must sound (0-1) and
#   how little its harmonics may change shape (dB);
    # dropout: dB under the voice around it; click: x the loudest crackle nearby;
    # ess: hiss share (dB) and most cut (dB); trem: how strong (rms dB) a 7.5-20 Hz flicker of a held
    #   note's level must be to be evened out
    "light": dict(crack_st=3.0, crack_len=0.16, snap_st=1.2, short_s=0.0, crack_fill_s=0.15, fill_octave_only=1,
                  warble_w=0, warble_max=0.0, chop_db=9.0, edge_ms=5.0, chop_sim=0.7, chop_shape=2.2, drop_db=34,
                  click_k=4.0, ess_db=-2.0, ess_max=3.0, trem_db=3.0),
    "medium": dict(crack_st=2.2, crack_len=0.22, snap_st=1.0, short_s=0.09, crack_fill_s=0.15, fill_octave_only=1,
                   warble_w=0, warble_max=0.0, chop_db=7.0, edge_ms=6.0, chop_sim=0.6, chop_shape=2.5, drop_db=28,
                   click_k=2.5, ess_db=-4.0, ess_max=5.0, trem_db=2.2),
    "strong": dict(crack_st=1.6, crack_len=0.3, snap_st=0.9, short_s=0.1, crack_fill_s=0.15, fill_octave_only=1,
                   warble_w=5, warble_max=0.6, chop_db=5.0, edge_ms=7.0, chop_sim=0.55, chop_shape=3.0, drop_db=22,
                   click_k=2.0, ess_db=-6.0, ess_max=8.0, trem_db=1.6),
}


def _mono(x: np.ndarray) -> np.ndarray:
    return x.mean(axis=1) if x.ndim == 2 else x


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    e = np.flatnonzero(np.diff(np.r_[0, mask.astype(np.int8), 0]))
    return list(zip(e[::2], e[1::2]))


def _frames_to_samples(a: np.ndarray, n: int) -> np.ndarray:
    t = np.arange(len(a)) * HOP * SR
    return np.interp(np.arange(n), t, a)


# ------------------------------------------------------------------ pitch
def bridge(f0: np.ndarray, max_gap: int = 6) -> np.ndarray:
    """f0 with short unvoiced gaps (up to 60 ms) between voiced frames filled by a glide. The tracker
    usually loses the voice for a few frames at each edge of a crack, which would hide it."""
    f0 = np.asarray(f0, float).copy()
    v = ~np.isnan(f0)
    for a, b in _runs(~v):
        if a > 0 and b < len(f0) and b - a <= max_gap:
            ma, mb = pitch.hz_to_midi(f0[a - 1]), pitch.hz_to_midi(f0[b])
            mid = np.linspace(ma, mb, b - a + 2)[1:-1]
            f0[a:b] = 440.0 * 2 ** ((mid - 69) / 12)
    return f0


def transition_ms(m: np.ndarray, center: int, f_a: float, f_b: float, at: list | None = None) -> float:
    """How long (ms) the voice takes to get from pitch ``f_a`` to ``f_b`` around sample ``center``,
    from its period measured cycle by cycle every millisecond (20% to 80% of the way). A crack
    flips within a cycle or two; a sung slide takes tens of milliseconds. ``at``, when given, gets
    the sample where it is halfway."""
    Ta, Tb = SR / f_a, SR / f_b
    lo, hi = int(min(Ta, Tb) * 0.85), int(max(Ta, Tb) * 1.15) + 1
    W = int(1.1 * max(Ta, Tb))
    step = int(0.001 * SR)
    span = int(0.06 * SR)
    st_b = 12 * np.log2(Ta / Tb)
    if abs(st_b) < 0.5 or center - span < 0 or center + span + W + hi > len(m):
        return 999.0
    fr = []
    for c in range(center - span, center + span, step):
        seg = m[c:c + W]
        e1 = float(np.dot(seg, seg)) + 1e-12
        best, bl = -2.0, lo
        for L in range(lo, hi):
            nxt = m[c + L:c + L + W]
            r = float(np.dot(seg, nxt)) / np.sqrt(e1 * (float(np.dot(nxt, nxt)) + 1e-12))
            if r > best:
                best, bl = r, L
        fr.append(12 * np.log2(Ta / bl) / st_b)
    fr = np.convolve(np.array(fr), np.ones(3) / 3, mode="same")
    k20 = np.flatnonzero(fr >= 0.2)
    if not len(k20):
        return 999.0
    k80 = np.flatnonzero(fr[k20[0]:] >= 0.8)
    if not len(k80):
        return 999.0
    if at is not None:
        k50 = np.flatnonzero(fr >= 0.5)
        at.append(center - span + int(k50[0]) * step + W // 2)
    return float(k80[0])  # frames are 1 ms


def pitch_plan(f0: np.ndarray, p: dict, f0_shift: np.ndarray | None = None,
               audio: np.ndarray | None = None) -> tuple[np.ndarray, list[dict], float]:
    """Correction in semitones per frame for cracks and warble; the cracks found; seconds smoothed.
    ``f0_shift`` (a copy of f0), when given, gets the pitch the voice really has inside each crack
    (the tracker blurs the jump over a few frames), which is what the pitch shifter must work from."""
    from scipy.ndimage import median_filter, uniform_filter1d
    v = ~np.isnan(f0)
    midi = np.full(len(f0), np.nan)
    midi[v] = pitch.hz_to_midi(f0[v])
    corr = np.zeros(len(f0))
    cracks = []
    max_len = int(round(p["crack_len"] / HOP))
    fixed = midi.copy()
    crack_mask = np.zeros(len(f0), bool)
    for a, b in _runs(v):
        seg = midi[a:b]
        n = len(seg)
        if n < 10:
            continue
        ref = median_filter(seg, size=min(n | 1, 2 * max_len + 7), mode="nearest")
        bad = np.abs(seg - ref) > p["crack_st"]
        for i, j in _runs(bad):
            L = j - i
            if L > max_len or i < 3 or j > n - 3:
                continue
            before = float(np.median(seg[max(0, i - 6):i]))
            after = float(np.median(seg[j:j + 6]))
            if abs(before - after) > 1.0:
                continue  # the line moved on to another note: a real note change
            # a crack snaps in and out (the tracker moves at its fastest, ~1.5 st a frame); a sung
            # note slides there and back (well under 1 st a frame)
            snap_in = np.abs(np.diff(seg[max(0, i - 3):min(n, i + 3)])).max()
            snap_out = np.abs(np.diff(seg[max(0, j - 3):min(n, j + 3)])).max()
            size = float(np.median(np.abs(seg[i:j] - before)))
            octave = abs(abs(float(np.median(seg[i:j])) - before) - 12) < 1.5
            pl = float(np.median(seg[i:j]))
            k_i = next((k for k in range(max(0, i - 4), j) if abs(seg[k] - before) >= abs(pl - before) / 2), i)
            k_o = next((k for k in range(min(n, j + 4) - 1, k_i, -1) if abs(seg[k] - after) >= abs(pl - after) / 2), j - 1)
            dur = (k_o + 1 - k_i) * HOP
            if audio is not None and not octave:
                # measured in the waveform: does the voice flip, or slide?
                hz = lambda mm: 440.0 * 2 ** ((mm - 69) / 12)  # noqa: E731
                ats: list = []
                t_in = transition_ms(audio, int((a + k_i) * HOP * SR), hz(before), hz(pl), ats)
                t_out = transition_ms(audio, int((a + k_o + 1) * HOP * SR), hz(pl), hz(after), ats)
                if max(t_in, t_out) > p.get("snap_ms", 15.0):
                    continue
                if len(ats) == 2:
                    dur = (ats[1] - ats[0]) / SR  # exact: the tracker makes a snapped note look shorter

                def lvl(c):  # dB over 10 ms
                    w = audio[max(0, c - 220):c + 220]
                    return 10 * np.log10(float(np.mean(w ** 2)) + 1e-12) if len(w) else -120.0
                mid = lvl(int((a + (i + j) / 2) * HOP * SR))
                edges = [lvl(int((a + k + 0.5) * HOP * SR) + d) for k in (k_i, k_o + 1)
                         for d in range(-int(0.02 * SR), int(0.02 * SR) + 1, int(0.005 * SR))]
                if min(edges) < mid - 10:
                    continue  # the voice stops at the jump: a new word, not a crack
            elif min(snap_in, snap_out) < p.get("snap_st", 1.1):
                continue
            if size < 5 and dur > p.get("short_s", 0.12):
                continue  # a small step held this long is a quick note in the melody (in a tuned
                #           voice those snap just like a crack does)
            if octave and L < 4:
                continue  # an octave slip this short is the tracker's mistake, not the voice
            # the voice flips at one moment: where the blurred track crosses halfway, in and out
            plateau = float(np.median(seg[i:j]))
            half = abs(plateau - before) / 2
            k_in = next((k for k in range(max(0, i - 4), j) if abs(seg[k] - before) >= half), i)
            k_out = next((k for k in range(min(n, j + 4) - 1, k_in, -1) if abs(seg[k] - after) >= half), j - 1) + 1
            Lk = k_out - k_in
            line = np.linspace(before, after, Lk)
            corr[a + k_in:a + k_out] = line - plateau
            fixed[a + k_in:a + k_out] = line
            crack_mask[a + k_in:a + k_out] = True
            if f0_shift is not None:
                f0_shift[a + k_in:a + k_out] = 440.0 * 2 ** ((plateau - 69) / 12)
            cracks.append({"time": round((a + k_in) * HOP, 2), "end": round((a + k_out) * HOP, 2), "kind": "crack",
                           "k": (a + k_in, a + k_out), "octave": bool(octave),
                           "detail": f"pitch jumped {abs(plateau - (before + after) / 2):.1f} semitones"
                           + (" (octave flip)" if octave else "") + ", put back on the note"})
    # warble: smooth the pitch line inside each voiced run (vibrato survives, steps glide)
    smooth_frames = 0
    w = p["warble_w"]
    for a, b in (_runs(v) if w else []):
        if b - a < w + 2:
            continue
        seg = fixed[a:b]
        sm = uniform_filter1d(seg, size=w, mode="nearest")
        c = np.clip(sm - seg, -p["warble_max"], p["warble_max"])
        c[np.abs(c) < 0.08] = 0.0  # under ~8 cents nobody hears it: leave the voice alone
        # only at note changes (where a hard auto-tune snaps) and where the pitch jitters faster than
        # 30 ms; a held note's vibrato swings around its centre by well under 0.6 st and is left alone
        from scipy.ndimage import binary_dilation
        moving = np.abs(seg - median_filter(seg, size=min(len(seg) | 1, 25), mode="nearest")) > 0.6
        moving = binary_dilation(moving, iterations=3)
        fast = np.abs(seg - uniform_filter1d(seg, size=3, mode="nearest"))
        jitter = uniform_filter1d(fast, size=9, mode="nearest") >= 0.07
        # and only where the pitch snaps (a hard tuner's step); a sung glide is the singer's own
        from scipy.ndimage import maximum_filter1d
        snaps = maximum_filter1d(np.r_[0.0, np.abs(np.diff(seg))], size=7, mode="nearest") >= p.get("snap_st", 1.0)
        c[~((moving | jitter) & snaps)] = 0.0
        crack_here = corr[a:b] != 0
        c[crack_here] = 0.0
        corr[a:b] += c
        smooth_frames += int((c != 0).sum())
    # never a hard step in the correction itself (10 ms ramps)
    sm = np.convolve(corr, np.ones(3) / 3, mode="same")
    corr = np.where(crack_mask, corr, sm)  # a crack is switched back at the moment it flipped
    corr[~v] = 0.0
    return corr, cracks, smooth_frames * HOP


def apply_pitch(x: np.ndarray, f0: np.ndarray, corr: np.ndarray) -> np.ndarray:
    """Small corrections (smoothing a warble, up to 1.5 semitones) with the smooth resampling shifter,
    which leaves the voice's sound as it was and everything around exactly in place; big ones (a crack
    put back on the line) with PSOLA, which keeps the vowel's formants over a big jump, blended into
    the vocal over 15 ms."""
    on = np.abs(corr) > 0.02
    if not on.any():
        return x
    from scipy.ndimage import binary_dilation
    big = binary_dilation(np.abs(corr) > 1.5, iterations=2)
    small = np.where(big, 0.0, corr)
    y0 = pitch.retune(x, SR, f0, small, mend=False) if np.any(np.abs(small) > 0.02) else x
    if not big.any():
        return y0.astype(np.float32)
    m = _frames_to_samples(big.astype(float), len(x))
    k = int(0.015 * SR)
    m = np.clip(np.convolve(m, np.ones(k) / k, mode="same"), 0, 1)
    chans = y0 if y0.ndim == 2 else y0[:, None]
    f1 = f0 * 2 ** (small / 12)
    y = np.stack([pitch.psola(chans[:, c].astype(np.float64), SR, f1, np.where(big, corr, 0.0), mend=False)
                  for c in range(chans.shape[1])], axis=1)
    m = m[:, None]
    out = m * y + (1 - m) * chans
    return (out if y0.ndim == 2 else out[:, 0]).astype(np.float32)


# --------------------------------------------------------------- dropouts
def _level_db(m: np.ndarray, hop: int) -> np.ndarray:
    n = len(m) // hop
    return 10 * np.log10((m[: n * hop].astype(np.float64) ** 2).reshape(n, hop).mean(1) + 1e-12)


def _timbre(m: np.ndarray, a: int, b: int) -> float:
    """How alike (0-1) the sound in [a, b) is to the 40 ms just before it: cosine of their
    magnitude spectra, 100 Hz - 4 kHz, so level doesn't count, only what it sounds like."""
    L = max(b - a, int(0.02 * SR))
    pre = m[max(0, a - int(0.04 * SR)):a]
    seg = m[a:a + L]
    if len(pre) < 64 or len(seg) < 64:
        return 1.0
    nf = 4096
    f = np.fft.rfftfreq(nf, 1 / SR)
    band = (f > 100) & (f < 4000)
    A = np.abs(np.fft.rfft(pre * np.hanning(len(pre)), nf))[band]
    B = np.abs(np.fft.rfft(seg * np.hanning(len(seg)), nf))[band]
    return float(np.dot(A, B) / (np.linalg.norm(A) * np.linalg.norm(B) + 1e-12))


def _env_db(m: np.ndarray, hop: int, win: int, sos=None) -> np.ndarray:
    """Level (dB) every ``hop`` samples over ``win``-sample windows, optionally of one band."""
    from scipy import signal
    from scipy.ndimage import uniform_filter1d
    y = signal.sosfiltfilt(sos, m) if sos is not None else m
    pw = uniform_filter1d(y.astype(np.float64) ** 2, max(1, win), mode="nearest")
    n = len(m) // hop
    return 10 * np.log10(pw[hop // 2::hop][:n] + 1e-12)


def _sync_db(m: np.ndarray, f0: np.ndarray, hop: int, sos=None, mult: float = 1.0) -> np.ndarray:
    """Level (dB) every ``hop`` samples over a window of one pitch period of the voice (5 ms where
    there is no pitch): steady through a held note, however low, and still sharp at an edge."""
    from scipy import signal
    y = signal.sosfiltfilt(sos, m) if sos is not None else m
    cs = np.concatenate([[0.0], np.cumsum(y.astype(np.float64) ** 2)])
    n = len(m) // hop
    c = np.arange(n) * hop + hop // 2
    f = np.asarray(f0, float)
    fr = np.clip(c / (HOP * SR), 0, len(f) - 1).astype(int) if len(f) else np.zeros(n, int)
    hz = np.where(np.isnan(f[fr]), 200.0, f[fr]) if len(f) else np.full(n, 200.0)
    w = np.clip(SR / hz * mult, 0.0025 * SR, 0.012 * SR).astype(int)
    lo = np.clip(c - w // 2, 0, len(m))
    hi = np.clip(lo + w, 0, len(m))
    return 10 * np.log10((cs[hi] - cs[lo]) / np.maximum(hi - lo, 1) + 1e-12)


def _edge(env: np.ndarray, k0: int, k1: int, hi: float, lo: float, rising: bool) -> tuple[int, int]:
    """Where a level edge inside env[k0:k1] starts and ends: the last frame still at ``hi`` before the
    first frame down at ``lo`` (falling), or the mirror image (rising). (-1, -1) when there is none."""
    seg = env[max(0, k0):k1]
    if rising:
        seg = seg[::-1]
    low = np.flatnonzero(seg <= lo)
    if not len(low):
        return -1, -1
    up = np.flatnonzero(seg[: low[0]] >= hi)
    if not len(up):
        return -1, -1
    s, e = int(up[-1]), int(low[0])
    if rising:
        n = len(seg)
        s, e = n - 1 - e, n - 1 - s
        return max(0, k0) + s, max(0, k0) + e
    return max(0, k0) + s, max(0, k0) + e


def _harmonics_db(z: np.ndarray, f: float, n: int = 15) -> np.ndarray:
    """Level (dB) of the first ``n`` harmonics of pitch ``f`` in z: the peak within 3% of each,
    so vibrato moving them a little doesn't matter."""
    nf = 8192
    X = np.abs(np.fft.rfft(z * np.hanning(len(z)), nf))
    out = []
    for k in range(1, n + 1):
        lo, hi = int(k * f * 0.97 / (SR / nf)), int(np.ceil(k * f * 1.03 / (SR / nf))) + 1
        if hi >= len(X):
            break
        out.append(X[lo:hi].max())
    return 20 * np.log10(np.array(out) + 1e-12)


def _reshape_db(m: np.ndarray, f0: np.ndarray, a: int, b: int) -> float:
    """How much the voice's harmonics change shape (dB spread) in [a, b) against either side. A
    chop turns every harmonic down by the same amount (~0-2 dB spread); a consonant like "n" or
    "m" moves the resonances (3-10 dB)."""
    w, g = int(0.04 * SR), int(0.005 * SR)
    L = max(b - a, int(0.02 * SR))
    c = (a + b) // 2
    if c - L // 2 < 0 or a - g - w < 0 or b + g + w > len(m):
        return 0.0
    hop = int(HOP * SR)

    def at(s0, s1):  # the window's own pitch
        seg = f0[s0 // hop:max(s0 // hop + 1, s1 // hop)]
        seg = seg[~np.isnan(seg)]
        return float(np.median(seg)) if len(seg) else float("nan")
    wins = [(c - L // 2, c + L // 2), (a - g - w, a - g), (b + g, b + g + w)]
    fs = [at(*wv) for wv in wins]
    fref = next((f for f in fs if f == f), float("nan"))
    if not fref == fref:
        return 0.0
    hs = [_harmonics_db(m[s0:s1], f if f == f else fref) for (s0, s1), f in zip(wins, fs)]
    k = min(len(h) for h in hs)
    D, R = hs[0][:k], (hs[1][:k] + hs[2][:k]) / 2
    ok = (D > D.max() - 25) & (R > R.max() - 30)
    return float(np.std((D - R)[ok])) if ok.sum() >= 3 else 0.0


def find_chops(m: np.ndarray, f0: np.ndarray, inst_db: np.ndarray | None, p: dict) -> list[dict]:
    """Moments where the voice drops away mid-note and comes straight back: the level falls by
    ``chop_db`` or more within a few milliseconds, stays down 10-150 ms, and the same note carries
    on after. Deep ones (the voice is gone) are filled, shallower ones are turned back up.

    What singing does on its own is left alone: a "t" or "k" (the voice closes off for a moment and
    comes back with a burst of air), an "s" or "sh" (the voice gives way to hiss), a word fading out,
    and any stop the music makes at the same moment."""
    from scipy import signal
    from scipy.ndimage import maximum_filter1d
    hop = int(0.005 * SR)
    body_sos = signal.butter(4, 2500, "low", fs=SR, output="sos")
    hiss_sos = signal.butter(4, 3500, "high", fs=SR, output="sos")
    lv = _sync_db(m, f0, hop, body_sos, 2.0)
    n = len(lv)
    if n < 60:
        return []
    h1 = 44  # ~1 ms frames for the edges
    L1 = _sync_db(m, f0, h1, body_sos)
    H1 = _sync_db(m, f0, h1, hiss_sos)
    loud = float(np.percentile(lv, 95))
    ref = maximum_filter1d(lv, size=41, mode="nearest")  # the voice's level over the 200 ms around
    midi = np.full(len(f0), np.nan)
    ok = ~np.isnan(f0)
    midi[ok] = pitch.hz_to_midi(f0[ok])

    def note(t0, t1):  # median pitch (st) of the voice between two 5-ms frames, or None
        seg = midi[max(0, t0 // 2):max(t0 // 2 + 1, t1 // 2)]
        seg = seg[~np.isnan(seg)]
        return float(np.median(seg)) if len(seg) >= 2 else None
    out = []
    edge_ms = p.get("edge_ms", 6.0)
    for i, j in _runs(lv < ref - p["chop_db"]):
        L = j - i
        if L < 2 or L > 30 or i < 12 or j > n - 12:
            continue
        left, right = float(np.median(lv[i - 8:i])), float(np.median(lv[j:j + 8]))
        if min(left, right) < loud - 22 or abs(left - right) > 6:
            continue  # not in the middle of a sung line
        dip = float(np.median(lv[i:j]))
        depth = min(left, right) - dip
        if depth < p["chop_db"]:
            continue
        nl, nr = note(i - 10, i), note(j, j + 10)
        if nl is None or nr is None or abs(nl - nr) > 1.0:
            continue  # not the same note on both sides
        # the edges, to the millisecond: a fault switches the voice off and on within a few ms, a
        # consonant or a word's end takes longer
        r = hop // h1
        a0, a1 = _edge(L1, i * r - 25, j * r + 3, left - 0.2 * depth, left - 0.8 * depth, False)
        b0, b1 = _edge(L1, i * r - 3, j * r + 25, right - 0.2 * depth, right - 0.8 * depth, True)
        if a0 < 0 or b0 < 0 or b0 <= a1:
            continue
        f_here = f0[min(len(f0) - 1, i // 2)]
        lim = edge_ms + 0.5 * (1000.0 / f_here if f_here == f_here else 5.0)  # the window blurs a period
        if a1 - a0 > lim or b1 - b0 > lim:
            continue
        # hiss that stays up while the voice's body drops is an "s"; a burst of air as it comes
        # back is a "t" or "k"
        hl = float(np.median(H1[max(0, a0 - 40):a0 - 3])) if a0 > 10 else -120.0
        hr = float(np.median(H1[b1 + 3:b1 + 40]))
        hd = float(np.median(H1[a1:b0 + 1]))
        if min(hl, hr) - hd < 0.4 * depth:
            continue
        if H1[max(0, b0 - 3):b1 + 25].max() > max(hl, hr) + 8:
            continue
        if inst_db is not None:
            il, ir = float(np.median(inst_db[i - 8:i])), float(np.median(inst_db[j:j + 8]))
            if min(il, ir) - float(np.median(inst_db[i:j])) > 0.5 * depth:
                continue  # the music drops out with it: the song's own stop, not a fault
        a, b = a0 * h1, (b1 + 1) * h1
        # the voice still there, only quieter (the dip sounds like the moment before it): lift it;
        # gone: fill it from both sides
        deep = depth >= p["drop_db"] or dip < loud - 40
        if not deep and (_timbre(m, a, b) < p.get("chop_sim", 0.6)
                         or _reshape_db(m, f0, a, b)
                         > p.get("chop_shape", 2.5)):
            continue  # quieter *and* a different sound: a consonant like "n" or "m", not a fault
        gone = deep
        out.append({"a": a, "b": b, "depth": depth, "left": left, "right": right, "fill": bool(gone)})
    return out


def find_flutter(m: np.ndarray, f0: np.ndarray, inst: np.ndarray | None, p: dict) -> list[dict]:
    """Stretches where a held note flickers: its level goes down and up 7.5-20 times a second, by
    ``trem_db`` (rms dB) or more, for a quarter of a second or longer. That is a voice gated on and
    off (a glitchy stream or export, an overdone gate, a cheap auto-tune breaking up), heard as a
    choppy, stuttering note. Vibrato's own level wobble (5-7 Hz, 1-3 dB) and the syllables of
    words (the pitch, the vowel or the consonants change; the voice stops between them) are left
    alone, as is music that pumps the same way.

    Returns the gain (dB, per 5-ms frame) that lifts each trough to the level around it."""
    from scipy import signal
    from scipy.ndimage import maximum_filter1d, uniform_filter1d, median_filter
    thr = p.get("trem_db", 0.0)
    if thr <= 0:
        return []
    hop = int(0.005 * SR)
    body_sos = signal.butter(4, 2500, "low", fs=SR, output="sos")
    # level over whole pitch periods (>= 10 ms): a window that cuts a period in two ripples with the
    # waveform itself, and on a low voice that ripple lands right in the flicker band
    y = signal.sosfiltfilt(body_sos, m)
    cs = np.concatenate([[0.0], np.cumsum(y.astype(np.float64) ** 2)])
    n = len(m) // hop
    if n < 100:
        return []
    c = np.arange(n) * hop + hop // 2
    fr = np.clip(c // int(HOP * SR), 0, len(f0) - 1)
    hz = np.where(np.isnan(f0[fr]), 200.0, f0[fr])
    per = SR / hz
    w = (np.maximum(1, np.ceil(0.01 * hz)) * per).astype(int)
    lo = np.clip(c - w // 2, 0, len(m))
    hi = np.clip(lo + w, 0, len(m))
    lv = 10 * np.log10((cs[hi] - cs[lo]) / np.maximum(hi - lo, 1) + 1e-12)
    loud = float(np.percentile(lv, 95))
    v10 = ~np.isnan(f0)
    vo = np.zeros(n, bool)
    k = np.minimum(np.arange(n) // 2, len(f0) - 1)
    vo[:] = v10[k] if len(f0) else False
    # band 7.5-20 Hz of the level, only where the voice sings
    base = np.where(vo, lv, uniform_filter1d(lv, 30, mode="nearest"))
    sos = signal.butter(2, [7.5, 20], "bandpass", fs=200, output="sos")
    bp = signal.sosfiltfilt(sos, base - uniform_filter1d(base, 30, mode="nearest"))
    am = np.sqrt(np.maximum(uniform_filter1d(bp ** 2, 40, mode="nearest"), 0))
    am_s = np.sqrt(np.maximum(uniform_filter1d(bp ** 2, 12, mode="nearest"), 0))
    midi = np.full(len(f0), np.nan)
    midi[v10] = pitch.hz_to_midi(f0[v10])
    ibp = None
    if inst is not None:
        il = _env_db(inst, hop, 2 * hop)[:n]
        ibp = signal.sosfiltfilt(sos, il - uniform_filter1d(il, 30, mode="nearest"))
    out = []
    for i, j in _runs((am > thr) & vo):
        if j - i < 50 or i < 10 or j > n - 10:
            continue
        seg_m = midi[i // 2:j // 2]
        if np.isnan(seg_m).mean() > 0.1:
            continue  # the voice stops in between: syllables, not one note
        sm = median_filter(seg_m[~np.isnan(seg_m)], 5, mode="nearest")
        if np.ptp(sm) > 1.6:
            continue  # the pitch moves: a run of notes
        if np.median(lv[i:j]) < loud - 24:
            continue
        b = bp[i:j]
        ac = np.correlate(b, b, "full")[len(b) - 1:]
        ac = ac / (ac[0] + 1e-12)
        lags = np.arange(len(ac))
        win = (lags >= 10) & (lags <= 27)  # 7.5-20 Hz
        if not win.any() or ac[win].max() < 0.3:
            continue  # not a steady flicker
        if ibp is not None and np.corrcoef(b, ibp[i:j])[0, 1] > 0.5:
            continue  # the music pumps with it
        # gating keeps the sound, only the level changes: troughs sound like the peaks
        a_s, b_s = i * hop, j * hop
        tr = lv[i:j] < np.percentile(lv[i:j], 30)
        pk = lv[i:j] > np.percentile(lv[i:j], 70)
        def spec(mask):
            idx = np.flatnonzero(mask) + i
            z = np.concatenate([m[q * hop:(q + 1) * hop] for q in idx])
            f = np.fft.rfftfreq(8192, 1 / SR)
            Z = np.abs(np.fft.rfft(z[:8192] * np.hanning(min(len(z), 8192)), 8192)) ** 2
            # the envelope in third-octave bands: vibrato moves single harmonics between the two
            # sets of frames, a different sound (a consonant, another vowel) moves the bands
            edges = 100 * 2 ** (np.arange(17) / 3)
            return np.sqrt([Z[(f >= lo_) & (f < hi_)].sum() for lo_, hi_ in zip(edges[:-1], edges[1:])])
        A, B = spec(tr), spec(pk)
        if float(np.dot(A, B) / (np.linalg.norm(A) * np.linalg.norm(B) + 1e-12)) < 0.85:
            continue
        top = uniform_filter1d(maximum_filter1d(lv, 27, mode="nearest"), 9, mode="nearest")
        g = np.clip(top[i:j] - lv[i:j], 0, 18.0)
        if np.percentile(g, 90) > 16:
            continue  # troughs that deep are the voice stopping (consonants, dropouts), not a flicker
        # a dip far deeper than the flicker's own troughs is something else (a consonant at the
        # stretch's edge): it is lifted no more than the flicker is
        g = np.minimum(g, np.percentile(g, 75) + 2.0)
        # a flicker's trough lasts under half its cycle; a longer low stretch is the voice itself
        # (a consonant, the end of a phrase) and is left as it is
        period = lags[win][np.argmax(ac[win])]
        for ra, rb in _runs(g > 3.0):
            if rb - ra > 0.75 * period:
                g[ra:rb] = 0.0
        # only where it flickers right then (the 0.2-s measure that found the stretch runs over
        # into the singing either side)
        here = maximum_filter1d((am_s[i:j] > thr).astype(float), 9, mode="nearest")
        g = uniform_filter1d(g * uniform_filter1d(here, 5, mode="nearest"), 3, mode="nearest")
        out.append({"a": a_s, "b": b_s, "gain_db": g, "depth": float(np.percentile(g, 90)),
                    "rate": float(200.0 / (lags[win][np.argmax(ac[win])]))})
    return out


def lift_flutter(x: np.ndarray, flut: list[dict]) -> np.ndarray:
    if not flut:
        return x
    y = x.copy()
    hop = int(0.005 * SR)
    for c in flut:
        a, b = c["a"], c["b"]
        g_db = c["gain_db"]
        t = np.arange(b - a)
        g = 10 ** (np.interp(t, np.arange(len(g_db)) * hop + hop / 2, g_db) / 20)
        r = min(int(0.02 * SR), (b - a) // 4)
        w = np.ones(b - a)
        w[:r] = np.linspace(0, 1, r)
        w[len(w) - r:] = np.linspace(1, 0, r)
        g = 1 + (g - 1) * w
        y[a:b] = x[a:b] * (g[:, None] if x.ndim == 2 else g)
    return y


def lift_chops(x: np.ndarray, chops: list[dict], f0: np.ndarray | None = None) -> np.ndarray:
    """Turn each shallow chop back up to the level the voice had either side, following its level
    millisecond by millisecond (so the edges are lifted exactly as far as they dropped)."""
    if not chops:
        return x
    from scipy import signal
    y = x.copy()
    m = _mono(x)
    body = signal.butter(4, 2500, "low", fs=SR, output="sos")
    h1 = 44
    pad = int(0.006 * SR)
    for c in chops:
        a0, b0 = max(0, c["a"] - pad), min(len(x), c["b"] + pad)
        if f0 is not None:
            k0 = a0 // int(HOP * SR)
            fseg = f0[k0:k0 + (b0 - a0) // int(HOP * SR) + 2]
            sub = m[k0 * int(HOP * SR):b0]
            lv = _sync_db(sub, fseg, h1, body)[(a0 - k0 * int(HOP * SR)) // h1:]
            lv = lv[: (b0 - a0) // h1]
        else:
            lv = _env_db(m[a0:b0], h1, 88, body)
        if not len(lv):
            continue
        tgt = np.linspace(c["left"], c["right"], len(lv))
        g_db = np.clip(tgt - lv, 0, min(c["depth"] + 3, 24.0))
        g_db = np.convolve(g_db, np.ones(3) / 3, mode="same")
        g = 10 ** (np.interp(np.arange(b0 - a0), np.arange(len(lv)) * h1 + h1 / 2, g_db) / 20)
        r = min(pad, (b0 - a0) // 2)
        w = np.ones(b0 - a0)
        w[:r] = np.linspace(0, 1, r)
        w[len(w) - r:] = np.linspace(1, 0, r)
        g = 1 + (g - 1) * w
        y[a0:b0] = x[a0:b0] * (g[:, None] if x.ndim == 2 else g)
    return y


def _best_shift(m: np.ndarray, ref0: int, ref1: int, lo: int, hi: int, sign: int) -> int:
    """Shift s in [lo, hi] whose audio (ref moved by sign*s) best matches the reference window."""
    ref = m[ref0:ref1]
    best, best_v = lo, -2.0
    nr = np.linalg.norm(ref) + 1e-9
    for s in range(lo, hi + 1, 2):
        a0, a1 = ref0 + sign * s, ref1 + sign * s
        if a0 < 0 or a1 > len(m):
            continue
        cand = m[a0:a1]
        v = float(np.dot(ref, cand) / (nr * (np.linalg.norm(cand) + 1e-9)))
        if v > best_v:
            best, best_v = s, v
    return best


def fill_dropouts(x: np.ndarray, gaps: list[tuple[int, int]]) -> np.ndarray:
    """Fill each gap with the voice continued from before (fading out) and after (fading in), each
    copy taken a whole number of pitch periods away so it lines up with the waveform at the edge."""
    if not gaps:
        return x
    y = x.copy()
    m = _mono(x)
    f = int(0.004 * SR)  # crossfade into the fill
    W = int(0.02 * SR)
    for a, b in gaps:
        a0, b0 = a - f, b + f
        L = b0 - a0
        if a0 - L - int(0.03 * SR) - W < 0 or b0 + L + int(0.03 * SR) + W > len(m):
            continue
        s = _best_shift(m, a0 - W, a0, L, L + int(0.025 * SR), -1)   # earlier audio
        r = _best_shift(m, b0, b0 + W, L, L + int(0.025 * SR), +1)   # later audio
        ramp = np.linspace(0, 1, L)[:, None] if x.ndim == 2 else np.linspace(0, 1, L)
        fill = x[a0 - s:b0 - s] * (1 - ramp) + x[a0 + r:b0 + r] * ramp
        w = np.ones(L)
        w[:f] = np.linspace(0, 1, f)
        w[-f:] = np.linspace(1, 0, f)
        w = w[:, None] if x.ndim == 2 else w
        y[a0:b0] = x[a0:b0] * (1 - w) + fill * w
    return y


# ----------------------------------------------------------------- clicks
def find_clicks(m: np.ndarray, p: dict, inst: np.ndarray | None = None) -> list[tuple[int, int]]:
    """Bursts of crackle (above 3 kHz) at most ~4 ms long, far louder than the moments around them.
    Not where the music has a hit of its own (a drum leaking into the separated vocal)."""
    from scipy import signal
    sos = signal.butter(4, 3000, "high", fs=SR, output="sos")
    hp = signal.sosfiltfilt(sos, m)
    ihp = signal.sosfiltfilt(sos, inst) if inst is not None else None
    blk = int(0.002 * SR)
    n = len(hp) // blk
    if n < 50:
        return []
    pk = np.abs(hp[: n * blk]).reshape(n, blk).max(1)
    # the loudest crackle in the 24 ms on each side, not counting the neighbouring blocks: a voice's
    # own pulses repeat every few ms at a similar height, a click stands alone far above them
    from scipy.ndimage import maximum_filter1d
    near = maximum_filter1d(pk, size=13, mode="nearest")
    left = np.r_[np.zeros(2), near[:-2]]
    right = np.r_[near[2:], np.zeros(2)]
    around = np.maximum(np.roll(left, 6), np.roll(right, -6)) + 1e-6
    floor = 10 ** (-50 / 20)
    hot = (pk > p["click_k"] * around) & (pk > floor)
    hot[:8] = hot[-8:] = False
    # the voice's body level, to tell a "t" or "k" (the voice closes, a burst of air, a vowel
    # starts) from a click
    body = _env_db(m, int(0.005 * SR), int(0.005 * SR), signal.butter(4, 2500, "low", fs=SR, output="sos"))
    loud = float(np.percentile(body, 95)) if len(body) else 0.0
    out = []
    for i, j in _runs(hot):
        if j - i > 2:
            continue  # longer bursts are consonants
        c5 = i * blk // int(0.005 * SR)
        before = body[max(0, c5 - 8):max(0, c5 - 1)]
        after = body[c5 + 3:c5 + 10]  # not the click's own frames
        if len(before) and len(after) and before.min() < loud - p.get("stop_gap_db", 25) \
                and after.max() > loud - 20:
            continue  # released from a closure into a vowel: a stop consonant
        a, b = max(0, i * blk - blk // 2), min(len(m), j * blk + blk // 2)
        if ihp is not None:
            w0, w1 = max(0, a - int(0.015 * SR)), min(len(m), b + int(0.015 * SR))
            if np.abs(ihp[w0:w1]).max() > 0.3 * pk[i:j].max():
                continue  # the music hits here: it's bleed, not a click
        out.append((a, b))
    return out


def _ar_fill(seg: np.ndarray, lo: int, hi: int, order: int) -> np.ndarray:
    """seg with samples [lo, hi) rebuilt from the waveform around them: an all-pole (AR) model of
    the sound is fitted to both sides, and the missing samples are the ones it predicts best
    (least-squares AR interpolation, the classic way to take a click out of a recording)."""
    from scipy.linalg import solve_toeplitz
    x = seg.astype(np.float64)
    ctx = np.r_[x[:lo], x[hi:]]
    if len(ctx) < 4 * order:
        return x
    r = np.correlate(ctx, ctx, "full")[len(ctx) - 1:len(ctx) + order]
    if r[0] <= 0:
        return x
    r[0] *= 1.0001
    try:
        c = solve_toeplitz(r[:order], r[1:order + 1])
    except np.linalg.LinAlgError:
        return x
    a = np.r_[1.0, -c]
    # only the prediction errors that involve a missing sample matter: the window [lo-order, hi+order)
    w0, w1 = lo - order, hi + order
    if w0 < 0 or w1 > len(x):
        return x
    xw = x[w0:w1]
    n = len(xw)
    rows = n - order
    A = np.zeros((rows, n))
    idx = np.arange(rows)
    for k in range(order + 1):
        A[idx, idx + order - k] = a[k]
    miss = np.zeros(n, bool)
    miss[order:order + hi - lo] = True
    Am, Ak = A[:, miss], A[:, ~miss]
    try:
        xm = np.linalg.solve(Am.T @ Am, -Am.T @ (Ak @ xw[~miss]))
    except np.linalg.LinAlgError:
        return x
    y = x.copy()
    y[lo:hi] = xm
    return y


def remove_clicks(x: np.ndarray, clicks: list[tuple[int, int]]) -> np.ndarray:
    """Rebuild each click's samples from the voice around it (AR interpolation)."""
    if not clicks:
        return x
    from scipy import signal
    y = x.copy()
    pad = int(0.0004 * SR)
    ctx = int(0.012 * SR)
    sos = signal.butter(4, 3000, "high", fs=SR, output="sos")
    m = _mono(x).astype(np.float64)
    for a, b in clicks:
        # just the samples where the crackle is (the detector works in 2-ms blocks)
        a0, b0 = max(0, a - 64), min(len(x), b + 64)
        hp = np.abs(signal.sosfiltfilt(sos, m[a0:b0]))
        hot = np.flatnonzero(hp > 0.25 * hp.max()) if len(hp) and hp.max() > 0 else np.array([], int)
        if len(hot):
            a, b = a0 + int(hot[0]), a0 + int(hot[-1]) + 1
        lo, hi = max(0, a - pad), min(len(x), b + pad)
        s0, s1 = max(0, lo - ctx), min(len(x), hi + ctx)
        order = min(48, (s1 - s0 - (hi - lo)) // 6)
        if order < 8:
            continue
        if x.ndim == 2:
            for c in range(x.shape[1]):
                y[s0:s1, c] = _ar_fill(x[s0:s1, c], lo - s0, hi - s0, order)
        else:
            y[s0:s1] = _ar_fill(x[s0:s1], lo - s0, hi - s0, order)
    return y


# -------------------------------------------------------------- sibilance
def deess(x: np.ndarray, p: dict, inst: np.ndarray | None = None) -> tuple[np.ndarray, float]:
    """Turn the band above 5.5 kHz down while it carries more than its share of the voice, and is
    louder than the music's (otherwise it is hi-hats leaking into the separated vocal)."""
    from scipy import signal
    sos = signal.butter(4, 5500, "high", fs=SR, output="sos")
    hi = signal.sosfiltfilt(sos, x, axis=0)
    m, mh = _mono(x), _mono(hi)
    hop = int(0.005 * SR)
    e_all, e_hi = _level_db(m, hop), _level_db(mh, hop)
    n = len(e_all)
    if n < 10:
        return x, 0.0
    loud = float(np.percentile(e_all, 95))
    excess = (e_hi - e_all) - p["ess_db"]
    cut = np.where(e_all > loud - 30, np.clip(excess, 0, p["ess_max"]), 0.0)
    if inst is not None:
        e_ih = _level_db(_mono(signal.sosfiltfilt(sos, inst, axis=0)), hop)[:n]
        cut[e_hi[: len(e_ih)] < e_ih + 3] = 0.0
    cut = np.convolve(cut, np.ones(4) / 4, mode="same")
    secs = float((cut > 1.0).sum() * hop / SR)
    if not (cut > 0.05).any():
        return x, 0.0
    g = 10 ** (-np.interp(np.arange(len(m)), np.arange(n) * hop + hop / 2, cut) / 20)
    g = g[:, None] if x.ndim == 2 else g
    return (x - hi + hi * g).astype(np.float32), secs


# ------------------------------------------------------------------- all
def leak_model(est: np.ndarray, inst: np.ndarray) -> np.ndarray:
    """The part of the music that leaked into a separated vocal, predicted from the music stem: per
    frequency, the share of the music found in the vocal where nobody sings (a least-squares fit, so
    a voice or breath in those moments does not count; it does not line up with the music)."""
    from scipy import signal
    nper, nov = 2048, 1536
    em, im = _mono(est).astype(np.float64), _mono(inst).astype(np.float64)
    _, _, E = signal.stft(em, nperseg=nper, noverlap=nov)
    _, _, I = signal.stft(im, nperseg=nper, noverlap=nov)
    lv = 10 * np.log10(np.mean(np.abs(E) ** 2, axis=0) + 1e-14)
    loud = float(np.percentile(lv, 95))
    absent = lv < loud - 25
    if absent.sum() < 40:
        absent = lv < np.percentile(lv, 30)
    num = np.real(E[:, absent] * np.conj(I[:, absent])).sum(1)
    den = (np.abs(I[:, absent]) ** 2).sum(1) + 1e-12
    G = np.clip(num / den, 0.0, 1.0)
    G = np.convolve(G, np.ones(5) / 5, mode="same")
    ch = inst if inst.ndim == 2 else inst[:, None]
    out = np.zeros(ch.shape, np.float64)
    for c in range(ch.shape[1]):
        _, _, S = signal.stft(ch[:, c].astype(np.float64), nperseg=nper, noverlap=nov)
        _, y = signal.istft(S * G[:, None], nperseg=nper, noverlap=nov)
        k = min(len(y), len(out))
        out[:k, c] = y[:k]
    return (out if inst.ndim == 2 else out[:, 0]).astype(np.float32)


def octave_up(m: np.ndarray, f0: np.ndarray) -> np.ndarray:
    """Per 10-ms frame: the voice is really an octave above the tracked pitch (a flip up into a
    higher register that the tracker, which can't tell a pitch from its octave below, reads as the
    same note). Then only every other harmonic of the tracked pitch is there."""
    from scipy import signal
    flag = np.zeros(len(f0), bool)
    v = np.flatnonzero(~np.isnan(f0))
    if not len(v):
        return flag
    nper = 2048
    win = signal.windows.hann(nper)
    hop = int(HOP * SR)
    freqs = np.fft.rfftfreq(nper, 1 / SR)
    for k in v:
        c = k * hop
        a = c - nper // 2
        if a < 0 or a + nper > len(m):
            continue
        spec = np.abs(np.fft.rfft(m[a:a + nper] * win)) ** 2
        F = f0[k]
        h = np.arange(1, 9) * F
        h = h[h < 8000]
        if len(h) < 6:
            continue
        idx = np.clip(np.round(h / (SR / nper)).astype(int), 1, len(freqs) - 2)
        pw = np.maximum(np.maximum(spec[idx - 1], spec[idx]), spec[idx + 1])
        odd, even = pw[0::2].sum(), pw[1::2].sum()
        flag[k] = 10 * np.log10(odd / (even + 1e-18) + 1e-18) < -15
    # a single frame is noise; flips last a few frames
    from scipy.ndimage import binary_opening
    return binary_opening(flag, iterations=1)


def voice_present(m: np.ndarray, f0: np.ndarray, inst: np.ndarray | None) -> np.ndarray:
    """Per 10-ms frame: someone is singing here (pitched, near the voice's own level, and not just
    the music leaking into a separated vocal). Nothing outside these frames is ever changed."""
    hop = int(HOP * SR)
    lv = _level_db(m, hop)
    n = min(len(f0), len(lv))
    pres = np.zeros(len(f0), bool)
    loud = float(np.percentile(lv, 95)) if len(lv) else 0.0
    ok = (~np.isnan(f0[:n])) & (lv[:n] > loud - 30)
    if inst is not None:
        li = _level_db(_mono(inst), hop)
        ok &= lv[:n] > li[:n] - 12
    pres[:n] = ok
    return pres


def repair(voc: np.ndarray, strength: str = "medium", progress=None,
           inst: np.ndarray | None = None) -> tuple[np.ndarray, dict]:
    """The repaired vocal (same shape and length) and what was done. ``inst``: the music it was
    separated from (when there is any). The music that leaked into the vocal is predicted from it
    and set aside first: only the voice is repaired, the leak goes back exactly as it was."""
    p = STRENGTHS.get(strength, STRENGTHS["medium"])
    progress = progress or (lambda f, msg: None)
    est = np.asarray(voc, np.float32)
    leak = leak_model(est, inst) if inst is not None else None
    x = est - leak if leak is not None else est
    im = _mono(inst).astype(np.float64) if inst is not None else None
    events: list[dict] = []
    progress(0.05, "Finding clicks")
    clicks = find_clicks(_mono(x).astype(np.float64), p, im)
    x = remove_clicks(x, clicks)
    events += [{"time": round(a / SR, 2), "end": round(b / SR, 2), "kind": "click",
                "detail": "click removed"} for a, b in clicks]
    progress(0.15, "Following the voice")
    f0_raw = pitch.track(_mono(x), SR)["f0"]
    progress(0.4, "Finding choppy spots")
    hop5 = int(0.005 * SR)
    f0_b = bridge(f0_raw, 15)
    chops = find_chops(_mono(x), f0_b, _level_db(im, hop5) if im is not None else None, p)
    x = fill_dropouts(x, [(c["a"], c["b"]) for c in chops if c["fill"]])
    x = lift_chops(x, [c for c in chops if not c["fill"]], f0_b)
    flut = find_flutter(_mono(x), f0_b, im, p)
    x = lift_flutter(x, flut)
    for c in flut:
        events.append({"time": round(c["a"] / SR, 2), "end": round(c["b"] / SR, 2), "kind": "chop",
                       "detail": f"choppy note (the level flickered {c['rate']:.0f} times a second, up to "
                                 f"{c['depth']:.0f} dB), evened out"})
    for c in chops:
        ms = (c["b"] - c["a"]) / SR * 1000
        events.append({"time": round(c["a"] / SR, 2), "end": round(c["b"] / SR, 2),
                       "kind": "dropout" if c["fill"] else "chop",
                       "detail": f"{ms:.0f} ms gap filled" if c["fill"]
                       else f"voice dipped {c['depth']:.0f} dB for {ms:.0f} ms, brought back up"})
    progress(0.5, "Fixing cracks")
    f0 = bridge(f0_raw, 9)  # the notes are the same after the gaps are mended: no need to track again
    pres = voice_present(_mono(x), f0, inst)
    f0 = np.where(pres, f0, np.nan)
    up = octave_up(_mono(x).astype(np.float64), f0)
    f0 = np.where(up, f0 * 2, f0)
    f0s = f0.copy()
    corr, cracks, smoothed = pitch_plan(f0, p, f0s, _mono(x).astype(np.float64))
    # a short crack is rebuilt from the voice either side (like a gap); a longer one is shifted back
    hop10 = int(HOP * SR)
    short = [c for c in cracks if (c["k"][1] - c["k"][0]) * HOP <= p.get("crack_fill_s", 0.0)
             and (c["octave"] or not p.get("fill_octave_only", 0))]
    for c in short:
        corr[max(0, c["k"][0] - 2):c["k"][1] + 2] = 0.0
    x = apply_pitch(x, f0s, corr)
    x = fill_dropouts(x, [(c["k"][0] * hop10 - int(0.005 * SR), c["k"][1] * hop10 + int(0.005 * SR)) for c in short])
    for c in cracks:
        c.pop("k"), c.pop("octave")
    events += cracks
    progress(0.85, "Softening harsh s sounds")
    x, ess = deess(x, p, inst)
    if leak is not None:
        x = x + leak
    events.sort(key=lambda e: e["time"])
    report = {"strength": strength, "events": events,
              "counts": {k: sum(e["kind"] == k for e in events) for k in ("crack", "chop", "dropout", "click")},
              "smoothed_s": round(smoothed, 1), "deessed_s": round(ess, 1)}
    return x.astype(np.float32), report
