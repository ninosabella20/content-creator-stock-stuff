"""Vocal pitch: tracking, note-level tuning to a key, and TD-PSOLA pitch shifting.

* ``track``   pYIN fundamental frequency every 10 ms (with voicing probability)
* ``notes``   voiced runs split into notes where the pitch steps; each note gets its median pitch
* ``plan``    per note: the nearest note of the key, how far off the singer was, whether the note is
              "way off" (too far from the key for a nudge, or too wobbly to hear as a note), and a
              per-frame correction in semitones. ``hardness`` 0 keeps the singer's own vibrato and
              slides (the whole note is moved), 1 flattens every note onto the pitch (hard-tune)
* ``psola``   TD-PSOLA: grains of two pitch periods around each glottal pulse are re-spaced at the
              new period, so pitch changes while timing and the voice's formants stay put
"""
from __future__ import annotations

import numpy as np

HOP_S = 0.01
FMIN, FMAX = 65.0, 1050.0
SCALES = {"major": [0, 2, 4, 5, 7, 9, 11], "minor": [0, 2, 3, 5, 7, 8, 10]}


def hz_to_midi(f):
    return 69 + 12 * np.log2(np.asarray(f) / 440.0)


def track(y: np.ndarray, sr: int) -> dict:
    """pYIN on a 16 kHz copy: f0 (Hz, NaN when unvoiced), voiced flags and probabilities per 10 ms."""
    import librosa
    from scipy import signal
    y16 = signal.resample_poly(y, 16000, sr) if sr != 16000 else y
    hop = int(16000 * HOP_S)
    f0, vflag, vprob = librosa.pyin(y16.astype(np.float32), fmin=FMIN, fmax=FMAX, sr=16000, frame_length=1024,
                                    hop_length=hop, center=True)
    rms = librosa.feature.rms(y=y16, frame_length=1024, hop_length=hop)[0][: len(f0)]
    # very quiet frames are breath / bleed, not singing
    gate = rms > max(1e-4, np.percentile(rms, 95) * 0.03)
    vflag = vflag & gate[: len(vflag)]
    f0 = np.where(vflag, f0, np.nan)
    return {"f0": f0, "voiced": vflag, "prob": vprob, "rms": rms}


def clean(f0: np.ndarray, max_gap: int = 7) -> np.ndarray:
    """The tracker's slips mended, so a held line stays one line: single-frame octave jumps are put back
    in their octave, and dropouts of up to ``max_gap`` frames (70 ms) inside a note, or between two
    syllables on nearby pitches, are filled by gliding across them. Unfixed, each slip turns into a
    hole in the tuning or a note wrongly cut, which is what makes a tuned voice sound choppy."""
    f0 = np.asarray(f0, float)
    v = ~np.isnan(f0)
    if v.sum() < 3:
        return f0.copy()
    midi = np.full(len(f0), np.nan)
    midi[v] = hz_to_midi(f0[v])
    # octave slips: a frame an octave away from the local median of its neighbours
    idx = np.flatnonzero(v)
    vm = midi[idx]
    for k in range(len(idx)):
        lo, hi = max(0, k - 7), min(len(idx), k + 8)
        near = idx[lo:hi]
        close = np.abs(near - idx[k]) <= 12
        med = float(np.median(vm[lo:hi][close]))
        d = vm[k] - med
        if abs(abs(d) - 12) < 1.5:
            midi[idx[k]] = vm[k] - 12 * np.sign(d)
    # short dropouts between voiced frames on close pitches
    edges = np.flatnonzero(np.diff(v.astype(np.int8)))
    for e in edges:
        if v[e] and not v[e + 1]:  # a gap starts after e
            j = e + 1
            while j < len(v) and not v[j]:
                j += 1
            if j < len(v) and j - e - 1 <= max_gap and abs(midi[j] - midi[e]) < 3.0:
                midi[e + 1:j] = np.interp(np.arange(e + 1, j), [e, j], [midi[e], midi[j]])
    out = np.full(len(f0), np.nan)
    ok = ~np.isnan(midi)
    out[ok] = 440.0 * 2 ** ((midi[ok] - 69) / 12)
    return out


def scale_pcs(tonic: int | None, mode: str | None) -> list[int]:
    if tonic is None:
        return list(range(12))  # unknown key: chromatic
    return sorted((tonic + s) % 12 for s in SCALES.get(mode or "major", SCALES["major"]))


def nearest_in_scale(m: float, pcs: list[int]) -> float:
    base = np.floor(m)
    cands = [base + k for k in range(-2, 4) if int(base + k) % 12 in pcs]
    return float(min(cands, key=lambda c: abs(c - m)))


def notes(midi: np.ndarray, min_frames: int = 6) -> list[tuple[int, int]]:
    """[start, end) frame ranges of notes: voiced runs, split where the (smoothed) pitch steps."""
    from scipy.ndimage import median_filter
    v = ~np.isnan(midi)
    out = []
    i, n = 0, len(midi)
    while i < n:
        if not v[i]:
            i += 1
            continue
        j = i
        while j < n and v[j]:
            j += 1
        seg = midi[i:j]
        sm = median_filter(seg, size=min(9, len(seg) | 1), mode="nearest")
        start = 0
        for k in range(1, len(seg)):
            ref = np.median(sm[start:k])
            if abs(sm[k] - ref) > 0.75 and k - start >= min_frames and np.all(np.abs(sm[k:k + 4] - ref) > 0.6):
                out.append((i + start, i + k))
                start = k
        out.append((i + start, j))
        i = j
    return [(a, b) for a, b in out if b - a >= 3]


def plan(f0: np.ndarray, tonic: int | None, mode: str | None, hardness: float = 0.3,
         strictness: str = "gentle", harmony: np.ndarray | None = None) -> dict:
    """Correction (semitones per frame) and the notes to cut.

    ``harmony`` (frames x 12, optional): the instrumental's chroma at each vocal frame. A note
    outside the key that the backing is actually playing (a blue note, a borrowed chord) is tuned
    to that note instead of being treated as wrong.
    """
    from scipy.ndimage import uniform_filter1d
    f0 = clean(f0)
    midi = np.where(np.isnan(f0), np.nan, hz_to_midi(np.where(np.isnan(f0), 440, f0)))
    pcs = scale_pcs(tonic, mode)
    corr = np.zeros(len(midi))
    cut = np.zeros(len(midi), bool)
    report = []
    # (far off, off and not in the chord, wobble, pitch speed)
    lim_dev, lim_amb, lim_wobble, lim_speed = {"off": (9, 9, 99, 999), "gentle": (0.85, 0.45, 1.6, 16.0),
                                               "strict": (0.6, 0.35, 1.1, 13.0)}[strictness]
    unsteady = _unsteady(midi, lim_speed)
    for a, b in notes(midi):
        seg = midi[a:b]
        med = float(np.median(seg))
        tgt = nearest_in_scale(med, pcs)
        semi = float(np.round(med))
        h = None
        if harmony is not None:
            h = harmony[min(a, len(harmony) - 1): max(a + 1, min(b, len(harmony)))].mean(0)
            h = h - h.min()
            if h.max() <= 0:
                h = None
        if h is not None and int(semi) % 12 not in pcs and abs(med - semi) < 0.4 \
                and h[int(semi) % 12] >= 0.6 * h.max():
            tgt = semi  # the backing plays this note: it's not a mistake
        dev = med - tgt
        # halfway between notes it's a guess which note was meant; tune only if the backing plays it
        in_chord = h is None or h[int(tgt) % 12] >= 0.5 * h.max()
        # wobble: how far the pitch strays from its own slow trend. Vibrato (+-0.5 st) gives ~0.35;
        # a voice hunting for the note or cracking gives well over 1
        trend = uniform_filter1d(seg, size=min(25, len(seg)), mode="nearest")
        fast = seg - uniform_filter1d(seg, size=min(5, len(seg)), mode="nearest")
        wobble = float(np.std(seg - trend) + 2 * np.std(fast))
        shaky = unsteady[a:b].mean() > 0.5
        if shaky:
            wobble = max(wobble, lim_wobble)
        off = abs(dev) >= lim_dev or (abs(dev) >= lim_amb and not in_chord)
        way_off = ((off or wobble >= lim_wobble) and (b - a) * HOP_S >= 0.12) or shaky
        if way_off:
            cut[a:b] = True
        # natural: move the whole note; hard: also flatten the singer's own movement around it
        c = (tgt - med) + hardness * (med - seg)
        corr[a:b] = c
        report.append({"start": round(a * HOP_S, 2), "end": round(b * HOP_S, 2), "sung": round(med, 2),
                       "target": tgt, "off_cents": int(round(dev * 100)), "wobble": round(wobble, 2), "cut": bool(way_off)})
    # smooth the correction's steps so note changes glide like a real voice (faster when harder)
    # (never a hard step: even hard-tune takes 30 ms, or the jump itself is heard as a click)
    w = max(3, int(round((1 - hardness) * 6 + 1)))
    if w > 1:
        kern = np.ones(w) / w
        v = ~np.isnan(midi)
        corr = np.where(v, np.convolve(corr, kern, mode="same"), 0.0)
    return {"correction": corr, "cut": cut, "notes": report, "scale": pcs}


def _unsteady(midi: np.ndarray, limit: float) -> np.ndarray:
    """Frames inside >= 0.2 s stretches where the pitch keeps moving fast (mean speed over 250 ms
    above ``limit`` semitones per second). Even wide vibrato averages ~12 st/s and note changes are brief; a voice
    hunting for the note or cracking stays well above 15."""
    from scipy.ndimage import median_filter
    v = ~np.isnan(midi)
    out = np.zeros(len(midi), bool)
    if limit >= 999 or v.sum() < 25:
        return out
    # gaps filled first: a 0 next to the voice would read as a jump of hundreds of semitones per second
    idx = np.flatnonzero(v)
    m = np.interp(np.arange(len(midi)), idx, midi[idx])
    m = median_filter(m, size=3, mode="nearest")
    speed = np.abs(np.gradient(m)) / HOP_S
    speed[~v] = 0
    edge = ~(v & np.roll(v, 1) & np.roll(v, -1))
    speed[edge] = 0  # jumps at the start / end of voicing aren't singing
    from scipy.ndimage import uniform_filter1d
    fast = (uniform_filter1d(speed, size=25, mode="nearest") > limit) & v
    i = 0
    while i < len(fast):
        if fast[i]:
            j = i
            while j < len(fast) and fast[j]:
                j += 1
            # a fast run of notes (a melisma, quick leaps) moves just as fast, but it holds still on
            # each note in between; a voice hunting for the note, or cracking, hardly ever does
            # (held: >= 40 ms nearly still; a wobbling voice only pauses for an instant at each turn)
            still = (speed[i:j] < 8.0) & v[i:j]
            e = np.flatnonzero(np.diff(np.r_[0, still.astype(np.int8), 0]))
            held = sum(b - a for a, b in zip(e[::2], e[1::2]) if b - a >= 4) / max(1, int(v[i:j].sum()))
            if j - i >= 20 and held < 0.3:
                out[i:j] = True
            i = j
        else:
            i += 1
    return out


def _frames_to_samples(arr: np.ndarray, n: int, sr: int) -> np.ndarray:
    t = np.arange(len(arr)) * HOP_S * sr
    return np.interp(np.arange(n), t, arr)


def psola(x: np.ndarray, sr: int, f0: np.ndarray, semitones: np.ndarray, mend: bool = True) -> np.ndarray:
    """Shift the pitch of mono ``x`` by ``semitones`` (per 10 ms frame) where ``f0`` is voiced.
    ``mend=False`` keeps ``f0`` as given (for a voice that really did jump, e.g. a crack)."""
    from scipy import signal
    n = len(x)
    if mend:
        f0 = clean(f0)
    voiced = ~np.isnan(f0)
    if not voiced.any() or not np.any(np.abs(semitones[voiced]) > 0.01):
        return x.copy()
    f0s = _frames_to_samples(np.where(voiced, f0, 0.0), n, sr)
    ratio = 2 ** (_frames_to_samples(np.where(voiced, semitones, 0.0), n, sr) / 12)
    vmask = _frames_to_samples(voiced.astype(float), n, sr) > 0.5
    lp = signal.sosfiltfilt(signal.butter(2, 900, "low", fs=sr, output="sos"), x)
    y = np.zeros(n)
    wsum = np.zeros(n)
    # voiced regions in samples
    edges = np.flatnonzero(np.diff(np.r_[0, vmask.astype(np.int8), 0]))
    for a, b in zip(edges[::2], edges[1::2]):
        if b - a < int(0.03 * sr):
            continue
        # analysis marks on glottal pulses
        marks = []
        T = sr / max(f0s[a], FMIN)
        m = a + int(np.argmax(lp[a: a + int(T)]))
        while m < b:
            marks.append(m)
            T = sr / max(f0s[m], FMIN)
            c = int(m + T)
            lo, hi = int(c - 0.25 * T), int(c + 0.25 * T) + 1
            if lo >= b:
                break
            hi = min(hi, n)
            m = lo + int(np.argmax(lp[lo:hi])) if hi > lo else c
            if m <= marks[-1]:
                m = marks[-1] + int(T)
        marks = np.array(marks)
        if len(marks) < 3:
            continue
        # synthesis marks at the new period; each copies the nearest analysis grain
        # the step to the next synthesis mark is the measured distance between the analysis marks
        # there (not 1/f0), so with no shift every grain lands back exactly where it came from
        # and the voice comes out unchanged, in phase with the original
        s = float(marks[0])
        while s < b:
            si = int(s)
            k = int(np.argmin(np.abs(marks - si)))
            T = int(sr / max(f0s[marks[k]], FMIN))
            g0, g1 = marks[k] - T, marks[k] + T
            o0 = si - T
            if g0 >= 0 and g1 <= n and o0 >= 0 and o0 + 2 * T <= n:
                w = np.hanning(2 * T)
                y[o0: o0 + 2 * T] += x[g0:g1] * w
                wsum[o0: o0 + 2 * T] += w
            step = (marks[k + 1] - marks[k]) if k + 1 < len(marks) else (marks[k] - marks[k - 1])
            r = ratio[min(si, n - 1)]
            if abs(r - 1) < 1e-4:
                # nothing to shift: lock back onto the voice (always moving forward)
                nxt = float(marks[k] + max(1, step))
                s = nxt if nxt > s else s + max(1, step)
            else:
                s += max(1.0, float(step)) / max(0.5, r)
    filled = wsum > 1e-3
    y[filled] /= np.maximum(wsum[filled], 0.6)
    # blend: shifted signal in voiced regions, original elsewhere, with 20 ms ramps (shorter ones
    # are heard as a flutter wherever the voice drifts in and out of voicing)
    m = (vmask & filled).astype(float)
    k = int(0.02 * sr)
    m = np.convolve(m, np.ones(k) / k, mode="same")
    return (m * y + (1 - m) * x).astype(np.float32)


def apply_cut(x: np.ndarray, sr: int, cut: np.ndarray) -> np.ndarray:
    """Silence the cut frames with 40 ms fades (a shorter fade cuts the line off with a click)."""
    if not cut.any():
        return x
    keep = 1.0 - _frames_to_samples(cut.astype(float), len(x), sr)
    k = int(0.04 * sr)
    keep = np.clip(np.convolve(keep, np.ones(k) / k, mode="same"), 0, 1)
    return (x * keep).astype(np.float32)


# ---------------------------------------------------------------- retune: the smooth pitch shifter
def _fill(a: np.ndarray, max_gap: int, rest: float, ease: int = 8) -> np.ndarray:
    """NaN frames filled: gaps up to ``max_gap`` frames by a straight line between their ends, longer
    gaps (and the ends) by easing from the nearest value to ``rest`` over ``ease`` frames."""
    a = np.asarray(a, float)
    v = ~np.isnan(a)
    out = np.full(len(a), rest)
    if not v.any():
        return out
    idx = np.flatnonzero(v)
    out[v] = a[v]
    for p, q in zip(idx[:-1], idx[1:]):
        if q - p <= 1:
            continue
        if q - p - 1 <= max_gap:
            out[p + 1:q] = np.interp(np.arange(p + 1, q), [p, q], [a[p], a[q]])
        else:
            k = np.arange(1, q - p)
            out[p + 1:q] = rest + (a[p] - rest) * np.clip(1 - k / ease, 0, 1) \
                + (a[q] - rest) * np.clip(1 - (q - p - k) / ease, 0, 1)
    k = np.arange(idx[0])
    out[:idx[0]] = rest + (a[idx[0]] - rest) * np.clip(1 - (idx[0] - k) / ease, 0, 1)
    k = np.arange(1, len(a) - idx[-1])
    out[idx[-1] + 1:] = rest + (a[idx[-1]] - rest) * np.clip(1 - k / ease, 0, 1)
    return out


_SINC_TAPS = 16


def _sinc_table(steps: int = 512) -> np.ndarray:
    """Kaiser-windowed sinc kernels for ``steps`` fractional positions (rows), 16 taps each."""
    half = _SINC_TAPS // 2
    fr = np.arange(steps)[:, None] / steps
    k = np.arange(-half + 1, half + 1)[None, :] - fr  # tap offsets from the read point
    w = np.kaiser(2 * half + 1, 8.0)
    win = np.interp(k + half, np.arange(2 * half + 1), w)
    h = np.sinc(k * 0.97) * 0.97 * win  # a hair under Nyquist, so nothing folds back
    return (h / h.sum(1, keepdims=True)).astype(np.float64)


_TABLE = None


def _read(x: np.ndarray, pos: np.ndarray) -> np.ndarray:
    """``x`` (n,) or (n, ch) read at fractional sample positions, band-limited."""
    global _TABLE
    if _TABLE is None:
        _TABLE = _sinc_table()
    steps = len(_TABLE)
    half = _SINC_TAPS // 2
    n = len(x)
    pad = np.pad(x, ((half + 1, half + 1),) + ((0, 0),) * (x.ndim - 1))
    out = np.empty((len(pos),) + x.shape[1:], np.float64)
    for c0 in range(0, len(pos), 1 << 16):
        p = np.clip(pos[c0:c0 + (1 << 16)], 0, n - 1)
        i = np.floor(p).astype(np.int64)
        f = np.minimum((p - i) * steps, steps - 1).astype(np.int64)
        h = _TABLE[f]  # (m, taps)
        base = i + 2  # pad index of x[i - half + 1] (x[j] is pad[j + half + 1])
        acc = 0.0
        for t in range(_SINC_TAPS):
            col = pad[base + t]
            acc = acc + (h[:, t, None] * col if x.ndim == 2 else h[:, t] * col)
        exact = p == i  # on a sample: that sample, untouched
        if exact.any():
            acc[exact] = x[i[exact]]
        out[c0:c0 + len(p)] = acc
    return out


def retune(x: np.ndarray, sr: int, f0: np.ndarray, semitones: np.ndarray, mend: bool = True) -> np.ndarray:
    """Shift the pitch of ``x`` (mono or (n, ch)) by ``semitones`` per 10 ms frame, smoothly.

    The voice is resampled at the new rate all the way through (no grains, so nothing rough or
    phasey), and to keep it in time a whole pitch period is skipped or repeated whenever it drifts
    more than half a period: the jump is placed where the waveform matches itself best and crossfaded
    over one period, so it can't be heard (and never across a consonant). The shift bridges the
    tracker's short dropouts, so a held note doesn't flip between tuned and untuned sound; where
    nothing is shifted the voice eases back to its exact original timing. Formants move with the
    pitch, by at most a few percent for a tuning correction.
    """
    x = np.asarray(x)
    n = len(x)
    if mend:
        f0 = clean(f0)
    f0 = np.asarray(f0, float)
    v = ~np.isnan(f0)
    st = np.asarray(semitones, float)[: len(f0)]
    if n == 0 or not v.any() or not np.any(np.abs(st[v]) > 0.003):
        return x.astype(np.float32).copy()
    # the shift carries across short breaks in the voice (a glottal stop, a tracker dropout) and
    # eases off over 40 ms into consonants and silences, which are left as they are
    st_f = _fill(np.where(v, st, np.nan), 6, 0.0, ease=4)
    gap = int(round(0.35 / HOP_S))
    lp_f = _fill(np.where(v, np.log2(np.where(v, f0, 1.0)), np.nan), gap, np.log2(150.0))
    t = np.arange(len(f0)) * HOP_S * sr
    r = 2 ** (np.interp(np.arange(n), t, st_f) / 12)
    per = sr / 2 ** np.interp(np.arange(n), t, lp_f)
    idx = np.arange(n, dtype=float)
    mono = x.mean(1) if x.ndim == 2 else x
    # jumps only inside steady voice: never across a consonant's burst or hiss
    from scipy.ndimage import binary_erosion
    steady = binary_erosion(v, iterations=2)
    ok = np.interp(np.arange(n), t, steady.astype(float)) > 0.99
    active = np.abs(r - 1) > 1e-7
    pos = np.empty(n)
    jumps = []  # (sample, jump, crossfade length)
    D = 0.0  # how far the read point lags the output (samples)
    e = np.flatnonzero(np.diff(np.r_[0, active.astype(np.int8), 0]))
    bounds = sorted(set([0, n] + list(e)))
    for a, b in zip(bounds[:-1], bounds[1:]):
        if not active[a]:
            # no shift here: ease back into the original timing (the read speed differs by at most
            # 0.25%, a few cents), so where nothing is corrected the voice ends up exactly as it was
            if abs(D) < 1e-3:
                pos[a:b] = idx[a:b]
                D = 0.0
            else:
                T = max(2 * abs(D) / 0.0025, 0.05 * sr)  # D (1 - k/T)^2: steepest at the start
                k = np.arange(b - a)
                pos[a:b] = idx[a:b] - D * np.clip(1 - k / T, 0, None) ** 2
                D = D * max(0.0, 1 - (b - a) / T) ** 2
            continue
        raw = (a - D) + np.concatenate([[0.0], np.cumsum(r[a:b - 1])])
        jt = 0.0
        s0 = a
        while s0 < b:
            d = idx[s0:b] - raw[s0 - a:] + jt
            over = np.flatnonzero((np.abs(d) > 0.6 * per[s0:b]) & ok[s0:b])
            if not len(over):
                break
            s = s0 + int(over[0])
            P = per[s]
            sign = 1.0 if d[over[0]] < 0 else -1.0  # reading ahead: go back a period, behind: forward
            pos_s = raw[s - a] - jt
            # the jump length near one period where the waveform repeats best
            W = int(max(32, round(P)))
            a0 = int(round(pos_s))
            lo, hi = int(0.8 * P), int(1.25 * P) + 1
            best, J = -2.0, P
            if a0 - hi - W >= 0 and a0 + hi + W < n:
                ref = mono[a0:a0 + W]
                ref_n = np.sqrt(np.dot(ref, ref)) + 1e-12
                for j in range(lo, hi):
                    c = mono[int(a0 - sign * j):int(a0 - sign * j) + W]
                    cc = np.dot(ref, c) / (ref_n * (np.sqrt(np.dot(c, c)) + 1e-12))
                    if cc > best:
                        best, J = cc, float(j)
            jt += sign * J
            K = int(max(16, round(min(P, 0.02 * sr))))
            jumps.append((s, sign * J, K))
            s0 = s + K
        seg = raw.copy()
        for s, J, _ in [j for j in jumps if a <= j[0] < b]:
            seg[s - a:] -= J
        pos[a:b] = seg
        D = b - (seg[-1] + r[b - 1])
    y = _read(x.astype(np.float64), pos)
    for s, J, K in jumps:
        e = min(n, s + K)
        w = 0.5 - 0.5 * np.cos(np.pi * np.arange(e - s) / K)  # 0 -> 1
        old = _read(x.astype(np.float64), pos[s:e] + J)
        if x.ndim == 2:
            w = w[:, None]
        y[s:e] = (1 - w) * old + w * y[s:e]
    return y.astype(np.float32)
