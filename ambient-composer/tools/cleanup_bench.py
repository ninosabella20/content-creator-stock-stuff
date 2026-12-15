"""Benchmark for Clean Up (vocal_repair): realistic synthetic singing with planted faults, mixed over a
beat, split with a leaky "separation", repaired, and scored against the fault-free song.

The voice sings words: vowels with moving formants, stop consonants (a real closure: the voice drops
30+ dB for 40-90 ms, then a burst), "s"/"sh" hiss, nasals, legato glides, vibrato, drift. Those are
the things a repair must leave alone. Faults planted on top, each with its ground truth:

  chop      the level drops 5-24 dB for 20-150 ms mid-vowel and comes back (0-6 ms edges)
  tremolo   300-700 ms of the voice gated on/off 8-16 times a second, 6-14 dB deep
  dropout   10-80 ms of silence mid-vowel
  crack     40-200 ms of the pitch jumping 3-12 semitones (or an octave) and snapping back
  click     0.3-3 ms pops

Every third singer is hard auto-tuned (notes snap, no vibrato): there a quick note change looks
like a crack, so it is where false crack fixes would show.

Scores (per strength):
  fix dB     how much closer each fault region gets to the fault-free song (magnitude spectrogram
             error before / after, in dB; a missed fault scores 0, a fix that makes it worse < 0)
  found      share of planted faults with a matching fix (any level fix counts for chop/tremolo/dropout)
  false      fixes that match no planted fault, per minute of singing
  harm dB    change outside the planted faults, against the song's level (de-essing excluded)
  clean dB   change on the same songs without any faults

    .venv/bin/python tools/cleanup_bench.py [--cases 24] [--strength medium] [--set key=value ...]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "1")  # four workers: one thread each
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
import numpy as np  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "backend")]
import make_test_beats as mtb  # noqa: E402

SR = 44100
CACHE = Path(os.environ.get("BENCH_CACHE", "/tmp/cleanup_bench"))
VOWELS = {"a": (730, 1090, 2440), "e": (530, 1840, 2480), "i": (300, 2200, 2900), "o": (570, 840, 2410),
          "u": (320, 900, 2240)}


# ------------------------------------------------------------------ voice
def _smooth(a, n):
    n = max(1, int(n))
    return np.convolve(np.pad(a, (n, n), mode="edge"), np.ones(n) / n, mode="same")[n:-n]


def score_sheet(rng, seconds):
    """Phrases of syllables: (start, end, midi, vowel, consonant before it)."""
    low = rng.choice([45, 52, 57])
    scale = np.array([0, 2, 4, 5, 7, 9, 11, 12, 14, 16])
    sylls, t = [], 0.4
    while t < seconds - 2.5:
        n = int(rng.integers(4, 10))
        deg = int(rng.integers(0, 5))
        for k in range(n):
            d = float(rng.choice([0.1, 0.13, 0.18, 0.25, 0.35, 0.5, 0.7, 0.9],
                                 p=[.08, .08, .12, .2, .2, .14, .1, .08]))  # incl. fast runs
            deg = int(np.clip(deg + rng.integers(-2, 3), 0, len(scale) - 1))
            if t + d > seconds - 1:
                break
            cons = "" if k == 0 else str(rng.choice(["", "", "n", "t", "k", "s", "sh"]))
            if d < 0.16:
                cons = ""  # a fast run is sung on one vowel
            sylls.append((t, t + d, low + scale[deg], str(rng.choice(list(VOWELS))), cons))
            t += d
        t += float(rng.uniform(0.35, 0.9))
    return sylls


def sing(sylls, seconds, seed, cracks=(), tuned=False):
    """The voice for a score sheet. ``cracks``: (start, length, semitones) jumps in the pitch.
    Returns (voice, sustained mask: mid-vowel samples where a fault may be planted)."""
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    curve = np.full(n, float(sylls[0][2]))
    env = np.zeros(n)
    F = np.tile(np.array(VOWELS["a"], float), (n, 1))
    noise_env = np.zeros(n)
    noise_hp = np.zeros(n)  # 0: "s" (4 kHz up), 1: burst / "sh" (2 kHz up)
    sustained = np.zeros(n, bool)
    for i, (t0, t1, m, vw, cons) in enumerate(sylls):
        a, b = int(t0 * SR), int(t1 * SR)
        prev_m = sylls[i - 1][2] if i else m
        g = int((0.004 if tuned else 0.045) * SR)  # a hard tuner snaps between notes
        seg = np.full(b - a, float(m))
        if i and abs(sylls[i - 1][1] - t0) < 1e-6:
            seg[:g] = np.linspace(prev_m, m, g)  # legato glide from the note before
        L = b - a
        tt = np.arange(L) / SR
        if t1 - t0 >= 0.4 and not tuned:
            rate, depth = rng.uniform(5.0, 6.5), rng.uniform(0.15, 0.45)
            seg += depth * np.sin(2 * np.pi * rate * tt) * np.clip((tt - 0.2) / 0.2, 0, 1)
        curve[a:b] = seg
        F[a:b] = VOWELS[vw]
        e = np.ones(L)
        first = i == 0 or abs(sylls[i - 1][1] - t0) > 1e-6
        last = i == len(sylls) - 1 or abs(sylls[i + 1][0] - t1) > 1e-6
        if first:
            e[: int(0.03 * SR)] = np.linspace(0, 1, int(0.03 * SR))
        if last:
            k = int(0.08 * SR)
            e[-k:] *= np.linspace(1, 0, k)
        c0 = 0
        if cons in ("t", "k"):  # closure: the voice dies away and comes back with a burst
            cl = int(rng.uniform(0.04, 0.09) * SR)
            dn = int(0.012 * SR)
            e[:cl] = 10 ** (-rng.uniform(30, 45) / 20)
            e[cl:cl + dn] = np.linspace(e[0], 1, dn)
            if a - dn > 0:
                env_prev = env[a - dn:a].copy()
                env[a - dn:a] = env_prev * np.linspace(1, e[0], dn)
            bl = int(rng.uniform(0.008, 0.02) * SR)
            noise_env[a + cl - bl // 2:a + cl + bl // 2] = 0.5 * np.hanning(bl // 2 * 2)
            noise_hp[a + cl - bl // 2:a + cl + bl // 2] = 1
            c0 = cl + dn
        elif cons in ("s", "sh"):
            fl = int(rng.uniform(0.07, 0.13) * SR)
            dn = int(0.015 * SR)
            e[:fl] = 10 ** (-rng.uniform(20, 35) / 20)
            e[fl:fl + dn] = np.linspace(e[0], 1, dn)
            if a - dn > 0:
                env[a - dn:a] *= np.linspace(1, e[0], dn)
            noise_env[a:a + fl] = rng.uniform(0.15, 0.4) * np.hanning(fl) ** 0.3
            noise_hp[a:a + fl] = 0 if cons == "s" else 1
            c0 = fl + dn
        elif cons == "n":
            nl = int(rng.uniform(0.05, 0.08) * SR)
            dn = int(0.02 * SR)
            lvl = 10 ** (-rng.uniform(8, 12) / 20)
            e[:nl] = lvl
            e[nl:nl + dn] = np.linspace(lvl, 1, dn)
            F[a:a + nl] = (260, 1000, 2300)
            c0 = nl + dn
        env[a:b] = e * (1 + 0.15 * np.sin(2 * np.pi * rng.uniform(0.5, 2) * tt + rng.uniform(0, 6)))
        s0, s1 = a + c0 + int(0.06 * SR), b - int(0.06 * SR) - (int(0.08 * SR) if last else 0)
        if s1 - s0 > int(0.06 * SR):
            sustained[s0:s1] = True
    # drift and the formant moves between vowels
    curve += _smooth(rng.standard_normal(n), 0.15 * SR) * (0.05 if tuned else 0.6)
    for j in range(3):
        F[:, j] = _smooth(F[:, j], 0.03 * SR)
    for t0, L, st in cracks:
        a, b = int(t0 * SR), int((t0 + L) * SR)
        r = int(rng.uniform(0.002, 0.008) * SR)
        bump = np.ones(b - a)
        bump[:r] = np.linspace(0, 1, r)
        bump[-r:] = np.linspace(1, 0, r)
        curve[a:b] += st * bump
    f = 440 * 2 ** ((curve - 69) / 12)
    ph = 2 * np.pi * np.cumsum(f) / SR
    out = np.zeros(n)
    bw = np.array([90, 120, 160])
    for k in range(1, 40):
        fk = k * f
        amp = (1 / k ** 0.9) * (0.15 + sum(g * np.exp(-((fk - F[:, j]) / bw[j]) ** 2 / 2)
                                           for j, g in enumerate((1.0, 0.6, 0.35))))
        amp = np.where(fk < SR / 2 - 1000, amp, 0)
        out += amp * np.sin(k * ph + 0.3 * k)
    out *= env * 0.12
    from scipy import signal
    nz = np.random.default_rng(seed + 7).standard_normal(n)
    s_hp = signal.sosfilt(signal.butter(4, 4000, "high", fs=SR, output="sos"), nz)
    sh_hp = signal.sosfilt(signal.butter(4, 2000, "high", fs=SR, output="sos"), nz)
    out += noise_env * np.where(noise_hp > 0, sh_hp, s_hp) * 0.25
    out += nz * 0.002 * _smooth(env, 0.02 * SR)  # breath under the voice
    return out.astype(np.float32), sustained


# ------------------------------------------------------------------ cases
def _place(rng, ok, length, taken):
    """A start sample where [start, start+length) is all sustained vowel and clear of other faults."""
    for _ in range(400):
        a = int(rng.integers(0, len(ok) - length))
        if ok[a] and ok[a + length - 1] and ok[a:a + length].all() and not taken[a - 3000:a + length + 3000].any():
            taken[a:a + length] = True
            return a
    return None


def make_case(i):
    """Case i: (ideal song, faulted song, vocal stem from the split, music stem or None, truth)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"case{i}.npz"
    if f.exists():
        z = np.load(f, allow_pickle=True)
        return z["ideal"], z["orig"], z["est"], (z["inst"] if z["inst"].ndim else None), \
            json.loads(str(z["truth"])), z["clean_est"]
    rng = np.random.default_rng(1000 + i)
    seconds = 16.0
    sylls = score_sheet(rng, seconds)
    tuned = i % 3 == 1  # every third singer is hard auto-tuned
    clean, ok = sing(sylls, seconds, seed=i, tuned=tuned)
    n = len(clean)
    taken = np.zeros(n, bool)
    truth = []
    cracks = []
    for _ in range(2):
        L = int(rng.uniform(0.04, 0.2) * SR)
        a = _place(rng, ok, L, taken)
        if a is not None:
            st = float(rng.choice([12.0, rng.uniform(3, 9), -rng.uniform(3, 7)]))
            cracks.append((a / SR, L / SR, st))
            truth.append({"kind": "crack", "a": a, "b": a + L})
    v = sing(sylls, seconds, seed=i, cracks=cracks, tuned=tuned)[0] if cracks else clean.copy()
    gain = np.ones(n)
    for _ in range(3):
        L = int(rng.uniform(0.02, 0.15) * SR)
        a = _place(rng, ok, L, taken)
        if a is None:
            continue
        db = rng.uniform(5, 24)
        r = int(rng.uniform(0, 0.006) * SR)
        g = np.full(L, 10 ** (-db / 20))
        if r:
            g[:r] = np.linspace(1, g[0], r)
            g[-r:] = np.linspace(g[0], 1, r)
        gain[a:a + L] *= g
        truth.append({"kind": "chop", "a": a, "b": a + L, "db": round(float(db), 1)})
    if rng.random() < 0.5:
        L = int(rng.uniform(0.3, 0.7) * SR)
        a = _place(rng, ok, L, taken)
        if a is not None:
            rate, db = rng.uniform(8, 16), rng.uniform(6, 14)
            t = np.arange(L) / SR
            sq = np.clip(3 * np.sin(2 * np.pi * rate * t), -1, 1) * 0.5 + 0.5  # soft-edged square
            gain[a:a + L] *= 10 ** (-db * (1 - sq) / 20)
            truth.append({"kind": "tremolo", "a": a, "b": a + L})
    for _ in range(2):
        L = int(rng.uniform(0.01, 0.08) * SR)
        a = _place(rng, ok, L, taken)
        if a is not None:
            gain[a:a + L] = 0
            truth.append({"kind": "dropout", "a": a, "b": a + L})
    v = v * gain
    peak = float(np.abs(clean).max())
    for _ in range(3):
        L = max(14, int(rng.uniform(0.0003, 0.003) * SR))
        a = int(rng.integers(SR // 2, n - SR // 2))
        if taken[a - 3000:a + L + 3000].any():
            continue
        taken[a:a + L] = True
        v[a:a + L] += (rng.uniform(-1, 1, L) * rng.uniform(0.15, 0.6) * peak).astype(np.float32)
        truth.append({"kind": "click", "a": a, "b": a + L})
    stereo = lambda m: np.stack([m, 0.97 * m], 1).astype(np.float32)  # noqa: E731
    clean_s, v_s = stereo(clean), stereo(v)
    if i % 4 == 3:  # a vocal on its own
        inst = None
        ideal, orig, est, clean_est = clean_s, v_s, v_s, clean_s
    else:
        kind = ["trap", "house", "boombap"][i % 3]
        beat, _ = mtb.song(kind, seconds + 1, seed=i)
        beat = beat[:n].astype(np.float32)
        vr = np.sqrt(np.mean(clean_s ** 2)) / (np.sqrt(np.mean(beat ** 2)) + 1e-9)
        beat = beat * vr / rng.uniform(0.7, 2.0)
        from scipy import signal
        hp = signal.sosfiltfilt(signal.butter(2, 2000, "high", fs=SR, output="sos"), beat, axis=0)
        b1, b2 = rng.uniform(0.05, 0.25), rng.uniform(0.01, 0.06)
        leak = (b1 * hp + b2 * beat).astype(np.float32)
        ideal, orig = beat + clean_s, beat + v_s
        est, clean_est = v_s + leak, clean_s + leak
        inst = (orig - est).astype(np.float32)
    np.savez(f, ideal=ideal, orig=orig, est=est, inst=inst if inst is not None else np.array(0),
             truth=json.dumps(truth), clean_est=clean_est)
    return ideal, orig, est, inst, truth, clean_est


# ------------------------------------------------------------------ score
def _spec(x, a, b):
    from scipy import signal
    pad = 1024
    seg = x[max(0, a - pad):b + pad].mean(1) if x.ndim == 2 else x[max(0, a - pad):b + pad]
    return np.abs(signal.stft(seg, SR, nperseg=1024, noverlap=768)[2])


def _region_fix(ideal, orig, out, a, b):
    S, O, Y = _spec(ideal, a, b), _spec(orig, a, b), _spec(out, a, b)
    e0 = np.linalg.norm(O - S) + 1e-9
    e1 = np.linalg.norm(Y - S) + 1e-9
    return float(20 * np.log10(e0 / e1))


MATCH = {"chop": {"chop", "dropout"}, "tremolo": {"chop", "dropout"}, "dropout": {"chop", "dropout"},
         "crack": {"crack"}, "click": {"click"}}


def run_case(args):
    i, strength, overrides = args
    from composer import vocal_repair as vr
    p = dict(vr.STRENGTHS[strength])
    p.update(overrides)
    p.setdefault("ess_max", 0.0)
    p["ess_max"] = 0.0  # de-essing changes things on purpose: left out of the harm score
    vr.STRENGTHS["bench"] = p
    ideal, orig, est, inst, truth, clean_est = make_case(i)
    t0 = time.time()
    y, rep = vr.repair(est, "bench", inst=inst)
    secs = time.time() - t0
    out = orig + (y - est)
    res = {"case": i, "secs": secs, "faults": [], "false": [], "events": len(rep["events"])}
    used = set()
    pad = int(0.03 * SR)
    for t in truth:
        hit = [k for k, e in enumerate(rep["events"]) if e["kind"] in MATCH[t["kind"]]
               and e["time"] * SR < t["b"] + pad and e["end"] * SR > t["a"] - pad]
        used.update(hit)
        fix = _region_fix(ideal, orig, out, t["a"] - pad, t["b"] + pad)
        res["faults"].append({"kind": t["kind"], "found": bool(hit), "fix": fix, "db": t.get("db")})
    for k, e in enumerate(rep["events"]):
        if k not in used:
            res["false"].append({"kind": e["kind"], "time": e["time"]})
    mask = np.ones(len(orig), bool)
    for t in truth:
        mask[max(0, t["a"] - 3 * pad):t["b"] + 3 * pad] = False
    d = (out - orig)[mask]
    res["harm"] = float(10 * np.log10(np.sum(d ** 2) / np.sum(ideal[mask] ** 2) + 1e-14))
    sung = float((np.abs(_smooth(np.abs(ideal.mean(1)), 441)) > 1e-3).mean() * len(orig) / SR)
    res["sung_min"] = sung / 60
    yc, repc = vr.repair(clean_est, "bench", inst=None if inst is None else (ideal - clean_est))
    dc = yc - clean_est
    res["clean"] = float(10 * np.log10(np.sum(dc ** 2) / np.sum(ideal ** 2) + 1e-14))
    res["clean_events"] = [(e["kind"], e["time"]) for e in repc["events"]]
    return res


def summarize(results, verbose=False):
    faults = [f for r in results for f in r["faults"]]
    out = {}
    for k in ("chop", "tremolo", "dropout", "crack", "click", "all"):
        fs = [f for f in faults if k == "all" or f["kind"] == k]
        if not fs:
            continue
        out[k] = {"n": len(fs), "found": round(np.mean([f["found"] for f in fs]), 2),
                  "fix": round(float(np.mean([np.clip(f["fix"], -20, 30) for f in fs])), 2),
                  "worse": int(sum(f["fix"] < -1 for f in fs))}
    mins = sum(r["sung_min"] for r in results)
    out["false_per_min"] = round(sum(len(r["false"]) for r in results) / mins, 2)
    out["false_kinds"] = {k: sum(f["kind"] == k for r in results for f in r["false"])
                          for k in ("chop", "dropout", "crack", "click")}
    out["clean_events_per_min"] = round(sum(len(r["clean_events"]) for r in results) / mins, 2)
    out["harm_db"] = round(float(np.max([r["harm"] for r in results])), 1)
    out["clean_db"] = round(float(np.max([r["clean"] for r in results])), 1)
    out["secs_per_case"] = round(float(np.mean([r["secs"] for r in results])), 2)
    if verbose:
        for r in results:
            bad = [(f["kind"], round(f["fix"], 1)) for f in r["faults"] if f["fix"] < 3]
            print(f"  case {r['case']:2d}: harm {r['harm']:6.1f} clean {r['clean']:6.1f} false {r['false']} "
                  f"clean_ev {r['clean_events']} weak {bad}")
    return out


def bench(cases=24, strength="medium", overrides=None, workers=4, verbose=False, start=0):
    from multiprocessing import Pool
    jobs = [(i, strength, overrides or {}) for i in range(start, start + cases)]
    for i in range(start, start + cases):  # build the cache once, in order
        if not (CACHE / f"case{i}.npz").exists():
            make_case(i)
    with Pool(workers) as pool:
        results = pool.map(run_case, jobs)
    return summarize(results, verbose), results


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=24)
    ap.add_argument("--strength", default="medium")
    ap.add_argument("--set", nargs="*", default=[])
    ap.add_argument("--start", type=int, default=0, help="first case (24+ = songs the tuning never saw)")
    ap.add_argument("-v", action="store_true")
    a = ap.parse_args()
    ov = {k: float(v) for k, v in (s.split("=") for s in a.set)}
    s, _ = bench(a.cases, a.strength, ov, verbose=a.v, start=a.start)
    for k, v in s.items():
        print(f"{k:22s} {json.dumps(v)}")
