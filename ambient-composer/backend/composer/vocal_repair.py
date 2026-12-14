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
    # crack: semitones off the line, longest crack (s); warble: smoothing frames, largest change (st);
    # dropout: dB under the voice around it; click: x the loudest crackle nearby; ess: hiss share (dB) and most cut (dB)
    "light": dict(crack_st=3.0, crack_len=0.16, warble_w=3, warble_max=0.35, drop_db=34, click_k=5.0,
                  ess_db=-2.0, ess_max=3.0),
    "medium": dict(crack_st=2.2, crack_len=0.22, warble_w=5, warble_max=0.6, drop_db=28, click_k=3.5,
                   ess_db=-4.0, ess_max=5.0),
    "strong": dict(crack_st=1.6, crack_len=0.3, warble_w=7, warble_max=0.9, drop_db=22, click_k=2.6,
                   ess_db=-6.0, ess_max=8.0),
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


def pitch_plan(f0: np.ndarray, p: dict) -> tuple[np.ndarray, list[dict], float]:
    """Correction in semitones per frame for cracks and warble; the cracks found; seconds smoothed."""
    from scipy.ndimage import median_filter, uniform_filter1d
    v = ~np.isnan(f0)
    midi = np.full(len(f0), np.nan)
    midi[v] = pitch.hz_to_midi(f0[v])
    corr = np.zeros(len(f0))
    cracks = []
    max_len = int(round(p["crack_len"] / HOP))
    fixed = midi.copy()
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
            # a crack snaps: the pitch jumps in (or out) within two frames, a sung ornament glides
            jump_in = abs(seg[min(i + 1, n - 1)] - seg[i - 1])
            jump_out = abs(seg[j] - seg[j - 2])
            if max(jump_in, jump_out) < 0.6 * p["crack_st"]:
                continue
            octave = abs(abs(float(np.median(seg[i:j])) - before) - 12) < 1.5
            if octave and L < 4:
                continue  # an octave slip this short is the tracker's mistake, not the voice
            line = np.linspace(before, after, L)
            corr[a + i:a + j] = line - seg[i:j]
            fixed[a + i:a + j] = line
            cracks.append({"time": round((a + i) * HOP, 2), "end": round((a + j) * HOP, 2), "kind": "crack",
                           "detail": f"pitch jumped {float(np.median(np.abs(seg[i:j] - line))):.1f} semitones"
                           + (" (octave flip)" if octave else "") + ", put back on the note"})
    # warble: smooth the pitch line inside each voiced run (vibrato survives, steps glide)
    smooth_frames = 0
    w = p["warble_w"]
    for a, b in _runs(v):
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
        c[~(moving | jitter)] = 0.0
        crack_here = corr[a:b] != 0
        c[crack_here] = 0.0
        corr[a:b] += c
        smooth_frames += int((c != 0).sum())
    # never a hard step in the correction itself (10 ms ramps)
    corr = np.convolve(corr, np.ones(3) / 3, mode="same")
    corr[~v] = 0.0
    return corr, cracks, smooth_frames * HOP


def apply_pitch(x: np.ndarray, f0: np.ndarray, corr: np.ndarray) -> np.ndarray:
    """PSOLA where the correction is non-zero, the untouched vocal everywhere else (15 ms blends)."""
    on = np.abs(corr) > 0.02
    if not on.any():
        return x
    from scipy.ndimage import binary_dilation
    on = binary_dilation(on, iterations=2)
    m = _frames_to_samples(on.astype(float), len(x))
    k = int(0.015 * SR)
    m = np.clip(np.convolve(m, np.ones(k) / k, mode="same"), 0, 1)[:, None]
    chans = x if x.ndim == 2 else x[:, None]
    y = np.stack([pitch.psola(chans[:, c].astype(np.float64), SR, f0, corr, mend=False)
                  for c in range(chans.shape[1])], axis=1)
    out = m * y + (1 - m) * chans
    return (out if x.ndim == 2 else out[:, 0]).astype(np.float32)


# --------------------------------------------------------------- dropouts
def _level_db(m: np.ndarray, hop: int) -> np.ndarray:
    n = len(m) // hop
    return 10 * np.log10((m[: n * hop].astype(np.float64) ** 2).reshape(n, hop).mean(1) + 1e-12)


def find_dropouts(m: np.ndarray, p: dict) -> list[tuple[int, int]]:
    """Sample ranges where the voice cuts out mid-note: deep, abrupt, short, sung on both sides."""
    hop = int(0.005 * SR)
    lv = _level_db(m, hop)
    if len(lv) < 40:
        return []
    loud = float(np.percentile(lv, 95))
    out = []
    low = lv < loud - p["drop_db"]
    for i, j in _runs(low):
        L = j - i
        if L < 2 or L > 16 or i < 10 or j > len(lv) - 10:
            continue
        left, right = float(np.mean(lv[i - 8:i])), float(np.mean(lv[j:j + 8]))
        if min(left, right) < loud - 25 or abs(left - right) > 9:
            continue  # not in the middle of a sung line
        dip = float(lv[i:j].mean())
        if min(left, right) - dip < p["drop_db"]:
            continue
        # a cut is abrupt on both edges (a sung stop consonant fades over 15+ ms)
        edge_in = lv[i - 2] - lv[i:i + 2].min()
        edge_out = lv[j + 1] - lv[j - 2:j].min()
        if min(edge_in, edge_out) < 0.6 * p["drop_db"]:
            continue
        out.append((i * hop, j * hop))
    return out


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
def find_clicks(m: np.ndarray, p: dict) -> list[tuple[int, int]]:
    """Bursts of crackle (above 3 kHz) at most ~4 ms long, far louder than the moments around them."""
    from scipy import signal
    hp = signal.sosfiltfilt(signal.butter(4, 3000, "high", fs=SR, output="sos"), m)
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
    out = []
    for i, j in _runs(hot):
        if j - i > 2:
            continue  # longer bursts are consonants
        out.append((max(0, i * blk - blk // 2), min(len(m), j * blk + blk // 2)))
    return out


def remove_clicks(x: np.ndarray, clicks: list[tuple[int, int]]) -> np.ndarray:
    """Take the crackle (the part above 3 kHz) out of each click, with a smooth window."""
    if not clicks:
        return x
    from scipy import signal
    sos = signal.butter(4, 3000, "high", fs=SR, output="sos")
    y = x.copy()
    pad = int(0.005 * SR)
    for a, b in clicks:
        a0, b0 = max(0, a - pad), min(len(x), b + pad)
        seg = x[a0:b0]
        hp = signal.sosfiltfilt(sos, seg, axis=0)
        w = np.hanning(b0 - a0)
        w = w[:, None] if x.ndim == 2 else w
        y[a0:b0] = seg - hp * w
    return y


# -------------------------------------------------------------- sibilance
def deess(x: np.ndarray, p: dict) -> tuple[np.ndarray, float]:
    """Turn the band above 5.5 kHz down while it carries more than its share of the voice."""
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
    cut = np.convolve(cut, np.ones(4) / 4, mode="same")
    secs = float((cut > 1.0).sum() * hop / SR)
    if not (cut > 0.05).any():
        return x, 0.0
    g = 10 ** (-np.interp(np.arange(len(m)), np.arange(n) * hop + hop / 2, cut) / 20)
    g = g[:, None] if x.ndim == 2 else g
    return (x - hi + hi * g).astype(np.float32), secs


# ------------------------------------------------------------------- all
def repair(voc: np.ndarray, strength: str = "medium", progress=None) -> tuple[np.ndarray, dict]:
    """The repaired vocal (same shape and length) and what was done."""
    p = STRENGTHS.get(strength, STRENGTHS["medium"])
    progress = progress or (lambda f, msg: None)
    x = np.asarray(voc, np.float32)
    events: list[dict] = []
    progress(0.05, "Finding clicks")
    clicks = find_clicks(_mono(x).astype(np.float64), p)
    x = remove_clicks(x, clicks)
    events += [{"time": round(a / SR, 2), "end": round(b / SR, 2), "kind": "click",
                "detail": "click removed"} for a, b in clicks]
    progress(0.15, "Finding dropouts")
    gaps = find_dropouts(_mono(x), p)
    x = fill_dropouts(x, gaps)
    events += [{"time": round(a / SR, 2), "end": round(b / SR, 2), "kind": "dropout",
                "detail": f"{(b - a) / SR * 1000:.0f} ms gap filled"} for a, b in gaps]
    progress(0.3, "Following the pitch")
    f0 = bridge(pitch.track(_mono(x), SR)["f0"])
    progress(0.6, "Fixing cracks and warble")
    corr, cracks, smoothed = pitch_plan(f0, p)
    x = apply_pitch(x, f0, corr)
    events += cracks
    progress(0.85, "Softening harsh s sounds")
    x, ess = deess(x, p)
    events.sort(key=lambda e: e["time"])
    report = {"strength": strength, "events": events,
              "counts": {k: sum(e["kind"] == k for e in events) for k in ("crack", "dropout", "click")},
              "smoothed_s": round(smoothed, 1), "deessed_s": round(ess, 1)}
    return x.astype(np.float32), report
