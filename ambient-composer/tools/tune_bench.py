"""Benchmark for the Singing Studio's tuning (pitch.plan + pitch.psola): how close the tuned vocal
gets to the same singer singing in tune, and how choppy it sounds.

Each case is a sung line (the Clean Up bench's singer: vowels, consonants, glides, vibrato, drift)
where every note is sung a little off: 5-55 cents, the way a decent singer misses. The same
performance is then synthesised again as an ideal tuner would leave it, for each style: every note
centred on its target, the singer's own movement (vibrato, drift) kept by (1 - hardness). The
tuner's output is compared with that.

Scores (per style, averaged over the cases):
  spec dB    log-spectrogram error against the ideal, over the singing (lower is better)
  dips/s     moments the tuned voice drops >= 4 dB under the ideal for >= 10 ms: the "choppy" sound
             (a consonant that moved by a few ms isn't counted)
  hnr        how much the harmonics-to-noise ratio dropped against the ideal (dB; roughness, buzz)
  rough      energy in the tuned voice's level wobble at 15-60 Hz against the ideal (dB; flutter, buzz)
  cents      median distance of each tuned note from its target (the after-tuning pitch track)
  jitter     frame-to-frame pitch jumps in the tuned voice beyond the ideal's (cents, 90th pct)
  cut %      share of the singing that was faded out as "too far off" (none of it is, here)

    .venv/bin/python tools/tune_bench.py [--cases 12] [--styles natural,medium,hard]
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
import numpy as np  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "backend")]
from cleanup_bench import SR, VOWELS, _smooth, score_sheet  # noqa: E402

STYLES = {"natural": 0.15, "medium": 0.5, "hard": 0.95}
SHIFTER = os.environ.get("SHIFTER", "retune")  # or psola (the old one), for comparison


def performance(sylls, seconds, seed):
    """The pitch line in parts: per-sample note (target), the singer's miss per note, and their own
    movement (vibrato + drift), plus everything else the voice needs."""
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    note = np.full(n, float(sylls[0][2]))
    miss = np.zeros(n)
    move = np.zeros(n)
    which = np.full(n, -1)
    env = np.zeros(n)
    F = np.tile(np.array(VOWELS["a"], float), (n, 1))
    noise_env = np.zeros(n)
    noise_hp = np.zeros(n)
    misses = rng.choice([-1, 1], len(sylls)) * rng.uniform(0.05, 0.55, len(sylls))
    for i, (t0, t1, m, vw, cons) in enumerate(sylls):
        a, b = int(t0 * SR), int(t1 * SR)
        L = b - a
        tt = np.arange(L) / SR
        seg = np.full(L, float(m))
        mi = np.full(L, misses[i])
        g = int(0.045 * SR)
        if i and abs(sylls[i - 1][1] - t0) < 1e-6:
            seg[:g] = np.linspace(sylls[i - 1][2], m, g)
            mi[:g] = np.linspace(misses[i - 1], misses[i], g)
        note[a:b], miss[a:b], which[a:b] = seg, mi, i
        if t1 - t0 >= 0.4:
            rate, depth = rng.uniform(5.0, 6.5), rng.uniform(0.15, 0.4)
            move[a:b] = depth * np.sin(2 * np.pi * rate * tt) * np.clip((tt - 0.2) / 0.2, 0, 1)
        F[a:b] = VOWELS[vw]
        e = np.ones(L)
        first = i == 0 or abs(sylls[i - 1][1] - t0) > 1e-6
        last = i == len(sylls) - 1 or abs(sylls[i + 1][0] - t1) > 1e-6
        if first:
            e[: int(0.03 * SR)] = np.linspace(0, 1, int(0.03 * SR))
        if last:
            k = int(0.08 * SR)
            e[-k:] *= np.linspace(1, 0, k)
        if cons in ("t", "k"):
            cl, dn = int(rng.uniform(0.04, 0.09) * SR), int(0.012 * SR)
            e[:cl] = 10 ** (-rng.uniform(30, 45) / 20)
            e[cl:cl + dn] = np.linspace(e[0], 1, dn)
            if a - dn > 0:
                env[a - dn:a] *= np.linspace(1, e[0], dn)
            bl = int(rng.uniform(0.008, 0.02) * SR)
            noise_env[a + cl - bl // 2:a + cl + bl // 2] = 0.5 * np.hanning(bl // 2 * 2)
            noise_hp[a + cl - bl // 2:a + cl + bl // 2] = 1
        elif cons in ("s", "sh"):
            fl, dn = int(rng.uniform(0.07, 0.13) * SR), int(0.015 * SR)
            e[:fl] = 10 ** (-rng.uniform(20, 35) / 20)
            e[fl:fl + dn] = np.linspace(e[0], 1, dn)
            if a - dn > 0:
                env[a - dn:a] *= np.linspace(1, e[0], dn)
            noise_env[a:a + fl] = rng.uniform(0.15, 0.4) * np.hanning(fl) ** 0.3
            noise_hp[a:a + fl] = 0 if cons == "s" else 1
        elif cons == "n":
            nl, dn = int(rng.uniform(0.05, 0.08) * SR), int(0.02 * SR)
            lvl = 10 ** (-rng.uniform(8, 12) / 20)
            e[:nl] = lvl
            e[nl:nl + dn] = np.linspace(lvl, 1, dn)
            F[a:a + nl] = (260, 1000, 2300)
        env[a:b] = e * (1 + 0.15 * np.sin(2 * np.pi * rng.uniform(0.5, 2) * tt + rng.uniform(0, 6)))
    move += _smooth(rng.standard_normal(n), 0.15 * SR) * 0.35
    for j in range(3):
        F[:, j] = _smooth(F[:, j], 0.03 * SR)
    return dict(note=note, miss=miss, move=move, which=which, env=env, F=F, noise_env=noise_env,
                noise_hp=noise_hp, n=n, seed=seed)


def render(p, curve):
    n = p["n"]
    f = 440 * 2 ** ((curve - 69) / 12)
    ph = 2 * np.pi * np.cumsum(f) / SR
    out = np.zeros(n)
    bw = np.array([90, 120, 160])
    F = p["F"]
    for k in range(1, 40):
        fk = k * f
        amp = (1 / k ** 0.9) * (0.15 + sum(g * np.exp(-((fk - F[:, j]) / bw[j]) ** 2 / 2)
                                           for j, g in enumerate((1.0, 0.6, 0.35))))
        amp = np.where(fk < SR / 2 - 1000, amp, 0)
        out += amp * np.sin(k * ph + 0.3 * k)
    out *= p["env"] * 0.12
    from scipy import signal
    nz = np.random.default_rng(p["seed"] + 7).standard_normal(n)
    s_hp = signal.sosfilt(signal.butter(4, 4000, "high", fs=SR, output="sos"), nz)
    sh_hp = signal.sosfilt(signal.butter(4, 2000, "high", fs=SR, output="sos"), nz)
    out += p["noise_env"] * np.where(p["noise_hp"] > 0, sh_hp, s_hp) * 0.25
    out += nz * 0.002 * _smooth(p["env"], 0.02 * SR)
    return out.astype(np.float32)


def ideal_curve(p, hard):
    """What a perfect tuner leaves: the note, plus (1 - hard) of the singer's movement around the
    note's own centre (the miss is gone)."""
    mv = p["move"].copy()
    w = p["which"]
    for i in np.unique(w[w >= 0]):
        idx = w == i
        mv[idx] -= np.median(mv[idx])
    return p["note"] + (1 - hard) * mv


# ------------------------------------------------------------------ scoring
def _db_env(x, ms=5):
    hop = int(ms / 1000 * SR)
    m = len(x) // hop
    return 20 * np.log10(np.sqrt((x[: m * hop].reshape(m, hop) ** 2).mean(1)) + 1e-7)


def hnr(x, curve):
    """Median harmonics-to-noise ratio (dB) of the voiced frames, measured at the known pitch ``curve``:
    energy on the harmonics (up to 4 kHz) against the energy between them. Grain-based shifting
    smears energy between the harmonics (a rough, buzzy, "processed" sound); clean shifting doesn't."""
    from scipy import signal
    nper = 4096
    f, t, Z = signal.stft(x, SR, nperseg=nper, noverlap=nper - 1024)
    P = np.abs(Z) ** 2
    df = f[1]
    out = []
    e = P.sum(0)
    for j, tc in enumerate(t):
        c = int(tc * SR)
        if c >= len(curve) or e[j] < e.max() * 1e-3:
            continue
        seg = curve[max(0, c - nper // 2):c + nper // 2]
        if np.ptp(seg) > 0.35:
            continue  # a glide or wide vibrato inside the window: harmonics smear for anyone
        f0 = 440 * 2 ** ((np.median(seg) - 69) / 12)
        h, nz = 0.0, 0.0
        for k in range(1, int(4000 / f0) + 1):
            b = k * f0 / df
            h += P[int(b) - 1:int(b) + 3, j].sum()
            m = (k + 0.5) * f0 / df
            w = max(1, int(0.5 * f0 / df) - 3)
            nz += P[int(m) - w + 1:int(m) + w, j].sum()
        if nz > 0:
            out.append(10 * np.log10(h / nz))
    return float(np.median(out)) if out else float("nan")


def score(y, ideal, p, f0_after, hard):
    from scipy import signal
    e_i, e_y = _db_env(ideal), _db_env(y)
    sing = e_i > e_i.max() - 30
    # dips: runs of >= 2 frames (10 ms) where the tuned voice is >= 4 dB under the ideal
    # (against the ideal's lowest level within +-10 ms, so a consonant moved by a few ms - which no one
    # hears - isn't counted; a hole in a vowel is)
    from scipy.ndimage import minimum_filter1d
    low = (e_y < minimum_filter1d(e_i, 5) - 4) & sing
    runs = np.flatnonzero(np.diff(np.r_[0, low.astype(np.int8), 0]))
    dips = sum(1 for a, b in zip(runs[::2], runs[1::2]) if b - a >= 2)
    secs = sing.sum() * 0.005
    # roughness: the level difference's wobble at 15-60 Hz (200 frames/s envelope)
    d = np.where(sing, e_y - e_i, 0.0)
    sos = signal.butter(2, [15, 60], "bandpass", fs=200, output="sos")
    rough = float(np.sqrt(np.mean(signal.sosfilt(sos, d)[sing] ** 2)))
    # spectral error
    _, _, S = signal.stft(ideal, SR, nperseg=2048, noverlap=1536)
    _, _, Y = signal.stft(y, SR, nperseg=2048, noverlap=1536)
    Si, Yi = 20 * np.log10(np.abs(S) + 1e-6), 20 * np.log10(np.abs(Y) + 1e-6)
    fr = Si.max(0) > Si.max() - 35
    band = slice(2, 400)  # ~40 Hz - 8.6 kHz
    spec = float(np.mean(np.abs(np.maximum(Si[band, fr], Si.max() - 70) - np.maximum(Yi[band, fr], Si.max() - 70))))
    # pitch after: per note, median cents from target; jitter beyond the ideal's
    from composer import pitch
    hop = SR // 100
    L = min(len(f0_after), len(p["note"][::hop]))
    f0_after = f0_after[:L]
    tgt = p["note"][::hop][:L]
    w = p["which"][::hop][:L]
    v = ~np.isnan(f0_after)
    m_after = np.where(v, pitch.hz_to_midi(np.where(v, f0_after, 440)), np.nan)
    cents = []
    for i in np.unique(w[w >= 0]):
        idx = (w == i) & v
        idx[np.flatnonzero(w == i)[:8]] = False  # leave the glide in
        if idx.sum() >= 5:
            cents.append(abs(float(np.median(m_after[idx] - tgt[idx]))) * 100)
    ic = ideal_curve(p, hard)[::hop][:L]
    both = v & np.roll(v, 1)
    jit = np.abs(np.diff(np.r_[m_after[0], m_after]) - np.diff(np.r_[ic[0], ic]))[both] * 100
    curve = ideal_curve(p, hard)
    return {"spec": spec, "dips": dips / max(secs, 1e-6), "rough": rough, "hnr": hnr(ideal, curve) - hnr(y, curve),
            "cents": float(np.median(cents)) if cents else float("nan"),
            "jitter": float(np.percentile(jit, 90)) if len(jit) else 0.0}


def key_of(sylls):
    """The major key every note of the sheet belongs to (the lowest such tonic, as the sheet is written)."""
    pcs = {int(s[2]) % 12 for s in sylls}
    major = [0, 2, 4, 5, 7, 9, 11]
    fits = [t for t in range(12) if all((pc - t) % 12 in major for pc in pcs)]
    low = min(int(s[2]) for s in sylls)
    return min(fits, key=lambda t: (low - t) % 12)


def run_case(args):
    i, styles = args
    from composer import pitch
    SHIFT = getattr(pitch, SHIFTER)
    rng = np.random.default_rng(5000 + i)
    seconds = 12.0
    sylls = score_sheet(rng, seconds)
    p = performance(sylls, seconds, seed=i)
    sung = render(p, p["note"] + p["miss"] + p["move"])
    tr = pitch.track(sung, SR)
    tonic = key_of(sylls)
    res = {}
    for st in styles:
        hard = STYLES[st]
        t0 = time.time()
        plan = pitch.plan(tr["f0"], tonic, "major", hardness=hard, strictness="gentle")
        y = SHIFT(sung, SR, tr["f0"], plan["correction"])
        y = pitch.apply_cut(y, SR, plan["cut"])
        secs = time.time() - t0
        ideal = render(p, ideal_curve(p, hard))
        after = pitch.track(y, SR)["f0"]
        r = score(y, ideal, p, after, hard)
        r["cut"] = 100 * plan["cut"].sum() / max(1, (~np.isnan(tr["f0"])).sum())
        r["secs"] = secs
        r["base_spec"] = score(sung, ideal, p, tr["f0"], hard)["spec"]  # untuned, for scale
        res[st] = r
    return i, res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=12)
    ap.add_argument("--styles", default="natural,medium,hard")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    styles = a.styles.split(",")
    from multiprocessing import Pool
    with Pool(a.workers) as pool:
        out = pool.map(run_case, [(i, styles) for i in range(a.cases)])
    keys = ["spec", "base_spec", "dips", "rough", "hnr", "cents", "jitter", "cut", "secs"]
    print(f"{'style':8s} " + " ".join(f"{k:>9s}" for k in keys))
    for st in styles:
        vals = [r[st] for _, r in out]
        print(f"{st:8s} " + " ".join(f"{np.nanmean([v[k] for v in vals]):9.2f}" for k in keys))


if __name__ == "__main__":
    main()
