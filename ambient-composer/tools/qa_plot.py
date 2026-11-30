"""Visual QA of a rendered composition: mel spectrogram + short-term loudness,
with plan block boundaries and transition techniques marked.

    python tools/qa_plot.py composition.wav plan.json out.png [--from S --to S]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import librosa
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from composer import dsp  # noqa: E402

COLORS = {"original": "#7aa2f7", "extended": "#9ece6a", "variation": "#e0af68", "texture": "#bb9af7",
          "bridge": "#f7768e", "ai_extension": "#2ac3de"}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("wav", type=Path)
    ap.add_argument("plan", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--from", dest="t0", type=float, default=0)
    ap.add_argument("--to", dest="t1", type=float, default=None)
    a = ap.parse_args(argv)
    plan = json.loads(a.plan.read_text())
    info = sf.info(str(a.wav))
    t1 = a.t1 or info.duration
    from scipy.signal import resample_poly
    sr = info.samplerate
    m = dsp.LoudnessMeter(sr)
    ys = []
    for blk in sf.blocks(str(a.wav), blocksize=sr * 30, start=int(a.t0 * sr), stop=int(t1 * sr),
                         dtype="float32", always_2d=True):  # streamed: works for 2 h files
        m.add(blk)
        ys.append(resample_poly(blk.mean(axis=1), 1, 4).astype(np.float32))
    y = np.concatenate(ys)
    hop = 512 if t1 - a.t0 < 300 else 2048
    M = librosa.power_to_db(librosa.feature.melspectrogram(y=y, sr=11025, hop_length=hop, n_mels=96), ref=np.max)
    st = m.short_term()
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(16, 7), sharex=True, gridspec_kw={"height_ratios": [3, 1.3]})
    ax1.imshow(M, origin="lower", aspect="auto", cmap="magma", extent=[a.t0, t1, 0, 96], vmin=-80, vmax=0)
    ax1.set_ylabel("mel band")
    for b in plan["blocks"]:
        s, e = b["start"], b["start"] + b["duration"]
        if e < a.t0 or s > t1:
            continue
        ax1.axvline(s, color="white", lw=0.6, alpha=0.6)
        ax1.add_patch(plt.Rectangle((max(s, a.t0), 90), min(e, t1) - max(s, a.t0), 6,
                                    color=COLORS.get(b["kind"], "gray"), alpha=0.9))
        tech = b.get("transition_in", {}).get("technique", "")
        if t1 - a.t0 < 1300 and a.t0 <= s <= t1:
            ax1.text(s + 0.5, 84, tech.replace("_", " ")[:14], color="white", fontsize=6, rotation=90, va="top")
    ax1.set_xlim(a.t0, t1)
    tt = a.t0 + 1.5 + np.arange(len(st))
    ax2.plot(tt, st, color="#7dcfff", lw=1)
    ax2.set_ylim(-40, -5)
    ax2.set_ylabel("LUFS (3 s)")
    ax2.set_xlabel("seconds")
    ax2.grid(alpha=0.3)
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in COLORS.values()]
    ax1.legend(handles, COLORS.keys(), loc="upper right", fontsize=7, ncol=6)
    fig.tight_layout()
    fig.savefig(a.out, dpi=110)


if __name__ == "__main__":
    main()
