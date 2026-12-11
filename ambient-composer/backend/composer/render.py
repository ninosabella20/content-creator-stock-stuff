"""Render a composition plan to audio, then master and export.

Rendering streams block by block into a float32 pre-master WAV (memory use is
bounded by the longest block, not the composition length). Mastering is a
second streaming pass: one static gain to the loudness target, a look-ahead
peak limiter, 24-bit WAV, then a 320 kbps MP3 from that WAV. A QA report
(loudness, true peak, clipping, gaps, loudness jumps at transitions, exact
duration) is produced from the finished file.
"""
from __future__ import annotations

import json
import logging
import subprocess
import time
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from . import dsp
from .audio_io import SR, AudioError, load_cached

log = logging.getLogger(__name__)
TARGET_LUFS = -16.0
CEILING_DB = -1.2


class Renderer:
    def __init__(self, caches: dict[str, Path], plan: dict, analyses: list[dict],
                 provider=None, progress=None):
        self.caches = caches
        self.plan = plan
        self.blocks = plan["blocks"]
        self.tempo = {a["track_id"]: a["tempo"] for a in analyses}
        self.sections = {s["id"]: s for a in analyses for s in a["sections"]}
        self.provider = provider
        self.progress = progress or (lambda p, m: None)
        self._src: dict[str, np.ndarray] = {}
        self.events: list[dict] = []  # per-block notes for the report (fallbacks etc.)

    # ------------------------------------------------------------ sources
    def src(self, tid: str) -> np.ndarray:
        if tid not in self._src:
            self._src[tid] = load_cached(self.caches[tid])
        return self._src[tid]

    def read(self, tid: str, t0: float, t1: float) -> np.ndarray:
        x = self.src(tid)
        a, b = int(round(t0 * SR)), int(round(t1 * SR))
        out = np.zeros((max(0, b - a), 2), np.float32)
        lo, hi = max(0, a), min(len(x), b)
        if hi > lo:
            out[lo - a:hi - a] = x[lo:hi]
        return out

    # ------------------------------------------------------------- blocks
    def _lens(self, i: int) -> tuple[float, float]:
        b = self.blocks[i]
        lin = b.get("transition_in", {}).get("duration", 0.0) if i > 0 else 0.0
        lout = self.blocks[i + 1]["transition_in"]["duration"] if i + 1 < len(self.blocks) else 0.0
        return float(lin), float(lout)

    def _raw(self, b: dict, pre: float, post: float) -> tuple[np.ndarray, float, float]:
        """Unprocessed audio for a block incl. pre/post-roll. Returns (audio, pre, post)
        where pre/post are the roll lengths actually obtained."""
        kind = b["kind"]
        tid = b["track_id"]
        total_src = len(self.src(tid)) / SR
        if kind in ("original", "variation"):
            got_pre = min(pre, b["src_start"])
            got_post = min(post, total_src - b["src_end"])
            x = self.read(tid, b["src_start"] - got_pre, b["src_end"] + got_post)
            return self._fill_rolls(x, tid, b, pre, got_pre, post, got_post), pre, post
        if kind == "extended":
            lp = b["loop"]
            want_pre, want_post = pre, post
            pre = min(pre, b["src_start"])
            post = min(post, total_src - b["src_end"])
            first = self.read(tid, b["src_start"] - pre, lp["b"])
            xf = int(0.35 * SR)
            second = self.read(tid, lp["a"] - xf / SR, b["src_end"] + post)
            reps = max(1, int(lp.get("reps", 1)))
            parts = [first]
            for r in range(reps):
                seg = second if r == reps - 1 else self.read(tid, lp["a"] - xf / SR, lp["b"])
                tail = parts[-1]
                head = seg[:xf] * dsp.equal_power_in(xf)[:, None]
                tail[-xf:] = tail[-xf:] * dsp.equal_power_out(xf)[:, None] + head
                parts.append(seg[xf:])
            x = np.concatenate(parts)
            return self._fill_rolls(x, tid, b, want_pre, pre, want_post, post), want_pre, want_post
        n = int(round((b["duration"] + pre + post) * SR))
        if kind == "ai_extension" and self.provider is not None:
            try:
                ctx = self.read(tid, b["src_start"], b["src_end"])
                y = self.provider.extend(ctx, SR, n / SR, prompt=b.get("prompt"))
                if y is not None and len(y) >= n:
                    self.events.append({"block": b["id"], "event": "ai_extension_ok",
                                        "provider": getattr(self.provider, "name", "?")})
                    return y[:n].astype(np.float32), pre, post
            except Exception as e:  # noqa: BLE001 - provider failures fall back to DSP
                self.events.append({"block": b["id"], "event": "ai_extension_failed", "error": str(e)[:300]})
            kind = "texture"
        if kind == "ai_extension":
            kind = "texture"  # no provider configured at render time
        if kind == "texture":
            # stretch the loudest, most sustained window of the section: a span that
            # includes a fade-out would otherwise turn into a long near-silence
            sec = self.sections.get(b["section_id"])
            span = b["src_end"] - b["src_start"]
            if sec and sec["duration"] > span + 0.5:
                whole = self.read(tid, sec["start"], sec["end"])
                srcx = self._loudest(whole, span)
            else:
                srcx = self.read(tid, b["src_start"], b["src_end"])
            srcx = self._trim_quiet(srcx)
            if self._percussive(b):
                srcx = dsp.harmonic_part(srcx)
            y = dsp.paulstretch(srcx, max(1.0, n / max(1, len(srcx))), out_len=n,
                                seed=abs(hash(b["id"])) % 10000)
            f = min(len(y) // 4, int(2.5 * SR))
            dsp.apply_fade(y, 0, f, "in", "smooth")
            dsp.apply_fade(y, len(y) - f, f, "out", "smooth")
            return y, pre, post
        if kind == "bridge":
            # use the loudest 2.5 s near each edge: a passage that ends (or starts) in a
            # fade would otherwise give a stretched silence
            a_src = self._loudest(self.read(tid, max(0.0, b["src_end"] - 9.0), b["src_end"]))
            to = self.sections[b["to_section_id"]]
            b_src = self._loudest(self.read(b["to_track_id"], to["start"], to["start"] + 9.0))
            ya = dsp.paulstretch(a_src, n / len(a_src), out_len=n, seed=5)
            yb = dsp.paulstretch(b_src, n / len(b_src), out_len=n, seed=6)
            u = np.linspace(0, 1, n, dtype=np.float32)
            ga = np.cos(np.clip(u * 1.25, 0, 1) * np.pi / 2)
            gb = np.sin(np.clip(u * 1.25 - 0.25, 0, 1) * np.pi / 2)
            y = ya * ga[:, None] + yb * gb[:, None]
            if b.get("dip"):
                y *= (1 - 0.5 * np.sin(np.pi * u) ** 2)[:, None]  # ~-6 dB in the middle
            return y.astype(np.float32), pre, post
        raise AudioError(f"Unknown block kind {kind}")

    def _fill_rolls(self, x, tid, b, want_pre, got_pre, want_post, got_post):
        """At a recording's start/end there is no audio to overlap with. Synthesise
        the missing pre/post-roll as a short time-stretched 'freeze' of the nearest
        sustained sound so the crossfade never collapses into a hole."""
        need_pre = int(round((want_pre - got_pre) * SR))
        need_post = int(round((want_post - got_post) * SR))
        if need_pre > SR // 4:
            src = self._trim_quiet(self.read(tid, b["src_start"], min(b["src_end"], b["src_start"] + 8)))
            fz = dsp.paulstretch(self._loudest(src, 2.0), 1, out_len=need_pre, seed=21)
            dsp.apply_fade(fz, 0, need_pre // 2, "in", "smooth")
            x = np.concatenate([fz, x])
        elif need_pre > 0:
            x = np.concatenate([np.zeros((need_pre, 2), np.float32), x])
        if need_post > SR // 4:
            src = self._trim_quiet(self.read(tid, max(b["src_start"], b["src_end"] - 8), b["src_end"]))
            fz = dsp.paulstretch(self._loudest(src, 2.0), 1, out_len=need_post, seed=22)
            dsp.apply_fade(fz, len(fz) - need_post // 2, need_post // 2, "out", "smooth")
            x = np.concatenate([x, fz])
        elif need_post > 0:
            x = np.concatenate([x, np.zeros((need_post, 2), np.float32)])
        return x

    def _skip_quiet_edges(self, i: int, b: dict) -> dict:
        """Remix: a chopped phrase that starts in a song's quiet fade-in (or ends in its
        fade-out) would leave a dip between songs. Slide its window past near-silent
        edges, keeping its length. Only for phrases cut on both sides (no continuations,
        not the opening or the ending)."""
        if self.plan.get("settings", {}).get("mode") != "remix" or b["kind"] not in ("original", "variation") \
                or b.get("full_song"):
            return b
        if i == 0 or i == len(self.blocks) - 1 or b.get("ending"):
            return b
        if b["transition_in"]["technique"] == "continuous" or \
                self.blocks[i + 1]["transition_in"]["technique"] == "continuous":
            return b
        x = self.read(b["track_id"], b["src_start"], b["src_end"])
        h = int(0.1 * SR)
        n = len(x) // h
        if n < 20:
            return b
        e = 10 * np.log10((x[: n * h] ** 2).reshape(n, h, 2).mean(axis=(1, 2)) + 1e-12)
        loud = np.where(e > np.percentile(e, 90) - 18)[0]
        if not len(loud):
            return b
        q_in, q_out = loud[0] * 0.1, (n - 1 - loud[-1]) * 0.1
        q_in, q_out = min(q_in, 8.0), min(q_out, 8.0)
        shift = (q_in if q_in > 0.4 else 0.0) - (q_out if q_out > 0.4 else 0.0)
        if abs(shift) < 0.4:
            return b
        total = len(self.src(b["track_id"])) / SR
        shift = float(np.clip(shift, -b["src_start"], total - b["src_end"]))
        if abs(shift) < 0.4:
            return b
        nb = dict(b)
        nb["src_start"], nb["src_end"] = b["src_start"] + shift, b["src_end"] + shift
        self.events.append({"block": b["id"], "event": "skipped_quiet_edge", "shift_s": round(shift, 2)})
        return nb

    @staticmethod
    def _loudest(x: np.ndarray, win: float = 2.5) -> np.ndarray:
        w = int(win * SR)
        if len(x) <= w:
            return x
        e = np.convolve((x ** 2).mean(axis=1), np.ones(int(0.1 * SR)), mode="valid")[:: int(0.1 * SR)]
        k = int(win / 0.1)
        if len(e) <= k:
            return x[-w:]
        sums = np.convolve(e, np.ones(k), mode="valid")
        i = int(np.argmax(sums)) * int(0.1 * SR)
        return x[i:i + w]

    @staticmethod
    def _trim_quiet(x: np.ndarray, below_db: float = 24.0, min_s: float = 1.5) -> np.ndarray:
        """Drop leading/trailing material far quieter than the passage (fade tails)."""
        h = int(0.25 * SR)
        if len(x) < 3 * h:
            return x
        n = len(x) // h
        e = 10 * np.log10((x[: n * h] ** 2).reshape(n, h, 2).mean(axis=(1, 2)) + 1e-12)
        keep = np.where(e > e.max() - below_db)[0]
        if not len(keep):
            return x
        a, b = keep[0] * h, (keep[-1] + 1) * h
        if b - a < min_s * SR:
            c = (a + b) // 2
            a, b = max(0, c - int(min_s * SR / 2)), min(len(x), c + int(min_s * SR / 2))
        return x[a:b]

    def _percussive(self, b: dict) -> bool:
        s = self.sections.get(b["section_id"], {})
        return s.get("percussive_ratio", 0) > 0.25

    def _process(self, b: dict, x: np.ndarray) -> np.ndarray:
        p = b.get("processing", {})
        sw = p.get("sweep")
        if sw and len(x) > SR:
            # filter that gradually opens (remix build / muffled-then-open reprise)
            k = int(min(len(x), sw["seconds"] * SR))
            f = dsp.highpass(x[:k], sw["from_hz"], 2) if sw["type"] == "highpass" else dsp.lowpass(x[:k], sw["from_hz"], 2)
            # keep the filtered part close in level (an effect, not a drop-out)
            rx, rf = np.sqrt((x[:k] ** 2).mean()) + 1e-9, np.sqrt((f ** 2).mean()) + 1e-9
            f = f * float(np.clip(0.75 * rx / rf, 1.0, 3.0))
            m = (np.linspace(0, 1, k, dtype=np.float32) ** 2)[:, None]
            x = x.copy()
            x[:k] = f * (1 - m) + x[:k] * m
        if p.get("bed_db") is not None and len(x) > SR * 4:
            seed_src = x[: int(min(len(x), 4 * SR))]
            bed = dsp.paulstretch(seed_src, len(x) / len(seed_src), out_len=len(x), seed=9)
            bed = dsp.lowpass(bed, 1800, 2)
            rx, rb = np.sqrt((x ** 2).mean()) + 1e-9, np.sqrt((bed ** 2).mean()) + 1e-9
            f = int(min(len(bed) // 3, 5 * SR))
            dsp.apply_fade(bed, 0, f, "in", "smooth")
            dsp.apply_fade(bed, len(bed) - f, f, "out", "smooth")
            x = x + bed * (rx / rb) * 10 ** (p["bed_db"] / 20)
        if p.get("highpass_hz"):
            x = dsp.highpass(x, p["highpass_hz"], 2)
        if p.get("lowpass_hz"):
            x = dsp.lowpass(x, p["lowpass_hz"], 2)
        if p.get("delay_wet"):
            x = dsp.delay(x, p.get("delay_time", 0.42), 0.38, p["delay_wet"])
        if p.get("reverb_wet"):
            x = dsp.reverb(x, p.get("reverb_decay", 4.0), p["reverb_wet"])
        if p.get("width", 1.0) != 1.0:
            x = dsp.widen(x, p["width"])
        if p.get("gain_trim_db"):
            x = x * 10 ** (p["gain_trim_db"] / 20)
        return x.astype(np.float32)

    def _shape(self, i: int, x: np.ndarray, pre: float, post: float, lin: float, lout: float) -> None:
        """Apply transition envelopes in place (x covers [T-pre, T+d+post])."""
        b = self.blocks[i]
        tin = b.get("transition_in", {})
        n = len(x)
        if i == 0:
            dsp.apply_fade(x, 0, int(tin.get("duration", 6) * SR), "in", "smooth")
        elif tin.get("technique") != "continuous" and lin > 0:
            start = int(round((pre - lin / 2) * SR)) if pre >= lin / 2 else 0
            length = int(round((lin / 2 + min(pre, lin / 2)) * SR))
            if tin.get("technique") == "reverb_tail":
                start, length = start + length // 4, length - length // 4  # enter under the tail
            if tin.get("technique") == "echo_out":  # drop in right on the junction
                jx = int(round(pre * SR))
                start, length = max(0, jx - int(0.03 * SR)), int(0.03 * SR)
            if tin.get("technique") == "filtered_blend" and length > 0:
                seg = x[start:start + length]
                m = np.linspace(0, 1, len(seg), dtype=np.float32)[:, None]
                x[start:start + length] = dsp.highpass(seg, 900, 2) * (1 - m) + seg * m
            dsp.apply_fade(x, start, length, "in")
        if i == len(self.blocks) - 1:
            fo = b.get("transition_out", {}).get("duration", 20)
            k = int(fo * SR)
            dsp.apply_fade(x, n - k, k, "out", "smooth")
            return
        nxt = self.blocks[i + 1]["transition_in"]
        tech = nxt.get("technique")
        if tech == "continuous" or lout <= 0:
            return
        j = n - int(round(post * SR))  # junction sample
        start = j - int(round(lout / 2 * SR))
        length = int(round((lout / 2 + post) * SR))
        if tech == "echo_out":
            tp = self.tempo.get(b["track_id"], {})
            beat = 60.0 / (tp["bpm"] * b.get("rate", 1.0)) if tp.get("pulsed") and tp.get("bpm") else 0.5
            while beat < 0.3:
                beat *= 2
            bn = int(beat * SR)
            chunk = x[max(0, j - bn):j].copy()
            fl = int(min(0.12, beat / 3) * SR)
            dsp.apply_fade(x, j - fl, fl, "out")
            k, g, pos = 1, 0.55, j
            while len(chunk) and pos < n and k <= 6:
                rep = dsp.lowpass(chunk, max(900.0, 6000.0 / k), 1) * g
                e = min(len(rep), n - pos)
                rep = rep[:e].copy()
                if k % 2:
                    rep[:, 1] *= 0.6
                else:
                    rep[:, 0] *= 0.6
                x[pos:pos + e] += rep
                pos += bn
                g *= 0.6
                k += 1
            return
        if tech == "reverb_tail":
            dry_len = int(min(2.0, lout / 2) * SR)
            src = x[max(0, j - int(3 * SR)):j]
            tail = dsp.reverb(src, 6.0, 1.0, tail=True)[len(src):]
            tail = tail * 0.55
            ts = j
            k = min(len(tail), n - ts)
            dsp.apply_fade(x, j - dry_len, dry_len, "out")
            if k > 0:
                tl = tail[:k].copy()
                dsp.apply_fade(tl, 0, k, "out", "smooth")
                x[ts:ts + k] += tl
            return
        if tech == "filtered_blend" and length > 0:
            seg = x[start:start + length]
            m = np.linspace(0, 1, len(seg), dtype=np.float32)[:, None]
            x[start:start + length] = seg * (1 - m) + dsp.lowpass(seg, 600, 2) * m
        dsp.apply_fade(x, start, length, "out")

    def render_block(self, i: int) -> tuple[np.ndarray, float]:
        """Rendered, shaped, gain-staged audio of block i and its timeline start (s)."""
        b = self.blocks[i]
        lin, lout = self._lens(i)
        want_pre = 0.0 if (i == 0 or b["transition_in"]["technique"] == "continuous") else lin / 2
        want_post = 0.0 if i == len(self.blocks) - 1 else lout / 2
        if i + 1 < len(self.blocks) and self.blocks[i + 1]["transition_in"]["technique"] == "continuous":
            want_post = 0.0
        b = self._skip_quiet_edges(i, b)
        rate = float(b.get("rate", 1.0) or 1.0)
        if abs(rate - 1) > 1e-4 and b["kind"] in ("original", "variation", "extended"):
            # remix tempo match: read the source with extra context, stretch, cut exactly
            ctx = 0.5
            x, pre_s, post_s = self._raw(b, want_pre * rate + ctx, want_post * rate + ctx)
            y = dsp.time_stretch(x, rate)
            pre_full, post_full = pre_s / rate, post_s / rate
            pre, post = min(want_pre, pre_full), min(want_post, post_full)
            a = int(round((pre_full - pre) * SR))
            n_core = int(round(b["duration"] * SR))
            n = int(round(pre * SR)) + n_core + int(round(post * SR))
            x = y[a:a + n]
            if len(x) < n:
                x = np.concatenate([x, np.zeros((n - len(x), 2), np.float32)])
        else:
            x, pre, post = self._raw(b, want_pre, want_post)
        x = self._process(b, x)
        # gain staging on the nominal part
        a0, a1 = int(pre * SR), len(x) - int(post * SR)
        core = x[a0:a1] if a1 - a0 > SR else x
        meas = dsp.loudness(core)
        e = 0.5 * float(b.get("energy", 0.4)) + 0.5 * float(b.get("target_energy", 0.4))
        remix = self.plan.get("settings", {}).get("mode") == "remix"
        target = (-19.0 + 6.0 * (e - 0.4)) if remix else (-21.0 + 9.0 * (e - 0.4))
        prev_level = getattr(self, "_prev_level", None)
        if prev_level is not None and b["transition_in"]["technique"] not in ("continuous",):
            # no adjacent blocks more than 4 LU apart: changes of level happen gradually
            target = float(np.clip(target, prev_level - 4.0, prev_level + 4.0))
        gain_db = float(np.clip(target - meas, -12, 10)) if meas > -60 else 0.0
        if i > 0 and b["transition_in"]["technique"] == "continuous" and "gain_db" in self.blocks[i - 1]:
            gain_db = self.blocks[i - 1]["gain_db"]  # same recording continues: same level
        b["gain_db"] = round(gain_db, 2)
        self._prev_level = meas + gain_db if meas > -60 else getattr(self, "_prev_level", None)
        x *= 10 ** (gain_db / 20)
        self._shape(i, x, pre, post, lin, lout)
        return x, b["start"] - pre

    # -------------------------------------------------------------- full
    def render(self, out_wav: Path, window: tuple[float, float] | None = None) -> dict:
        """Stream the whole plan (or a time window) into a float32 WAV."""
        total = self.plan["total_duration"] if window is None else window[1] - window[0]
        w0 = 0.0 if window is None else window[0]
        n_total = int(round(total * SR))
        out_wav.parent.mkdir(parents=True, exist_ok=True)
        meter = dsp.LoudnessMeter()
        f = sf.SoundFile(str(out_wav), "w", SR, 2, "FLOAT")
        acc = np.zeros((0, 2), np.float32)
        acc_start = 0  # sample index (relative to window) of acc[0]
        written = 0
        peak = 0.0
        t0 = time.time()
        idx = range(len(self.blocks))
        if window is not None:
            idx = [i for i in idx if self.blocks[i]["start"] - 20 < window[1]
                   and self.blocks[i]["start"] + self.blocks[i]["duration"] + 20 > window[0]]
        idx = list(idx)

        def flush(upto: int):
            nonlocal acc, acc_start, written, peak
            upto = min(upto, n_total)
            k = upto - acc_start
            if k <= 0:
                return
            if len(acc) < k:
                acc = np.concatenate([acc, np.zeros((k - len(acc), 2), np.float32)])
            chunk = acc[:k]
            f.write(chunk)
            meter.add(chunk)
            peak = max(peak, float(np.abs(chunk).max()) if len(chunk) else 0)
            written += k
            acc = acc[k:]
            acc_start = upto

        for n_done, i in enumerate(idx):
            x, start_t = self.render_block(i)
            p = int(round((start_t - w0) * SR))
            if p < acc_start:  # can only happen at window start: drop the earlier part
                x = x[acc_start - p:]
                p = acc_start
            off = p - acc_start
            need = off + len(x)
            if len(acc) < need:
                acc = np.concatenate([acc, np.zeros((need - len(acc), 2), np.float32)])
            acc[off:off + len(x)] += x
            if n_done + 1 < len(idx):
                j = idx[n_done + 1]
                nb = self.blocks[j]
                lin = nb["transition_in"]["duration"] if nb["transition_in"]["technique"] != "continuous" else 0
                flush(int(round((nb["start"] - lin / 2 - w0) * SR)))
            self.progress(0.05 + 0.75 * (n_done + 1) / len(idx),
                          f"Rendering block {n_done + 1}/{len(idx)} ({self.blocks[i]['label']})")
        flush(n_total)
        if written < n_total:  # defensive: never leave a short file
            pad = np.zeros((n_total - written, 2), np.float32)
            f.write(pad)
            meter.add(pad)
            written = n_total
        f.close()
        return {"samples": written, "seconds": written / SR, "premaster_lufs": round(meter.integrated(), 2),
                "premaster_peak_db": round(20 * np.log10(peak + 1e-12), 2),
                "render_seconds": round(time.time() - t0, 1), "events": self.events}


# --------------------------------------------------------------- mastering
def master(premaster: Path, out_wav: Path, out_mp3: Path, progress=None,
           target_lufs: float = TARGET_LUFS, ceiling_db: float = CEILING_DB) -> dict:
    progress = progress or (lambda p, m: None)
    info = sf.info(str(premaster))
    m = dsp.LoudnessMeter()
    for blk in sf.blocks(str(premaster), blocksize=SR * 30, dtype="float32", always_2d=True):
        m.add(blk)
    pre_lufs = m.integrated()
    gain = 10 ** ((target_lufs - pre_lufs) / 20) if pre_lufs > -70 else 1.0
    progress(0.85, "Mastering (loudness + limiter)")
    meter = dsp.LoudnessMeter()
    peaks_buckets = []
    n = info.frames
    bucket = max(1, n // 2400)
    tp_max = 0.0
    clip = 0
    ctx = int(0.2 * SR)
    with sf.SoundFile(str(premaster)) as fin, \
            sf.SoundFile(str(out_wav), "w", SR, 2, "PCM_24") as fout:
        pos = 0
        prev_tail = np.zeros((0, 2), np.float32)
        carry = np.zeros((0, 2), np.float32)
        while pos < n:
            blk = fin.read(SR * 20, dtype="float32", always_2d=True)
            if not len(blk):
                break
            pos += len(blk)
            look = fin.read(ctx, dtype="float32", always_2d=True)
            if len(look):
                fin.seek(fin.tell() - len(look))
            seg = np.concatenate([prev_tail, blk, look]) * gain
            lim = dsp.limiter(seg, ceiling_db, true_peak=True)
            out = lim[len(prev_tail):len(prev_tail) + len(blk)]
            prev_tail = blk[-ctx:] * 1.0
            out = np.clip(out, -0.9999, 0.9999)
            fout.write(out)
            meter.add(out)
            clip += int((np.abs(out) >= 0.9999).sum())
            up = resample_poly(out, 4, 1, axis=0)
            tp_max = max(tp_max, float(np.abs(up).max()))
            carry = np.concatenate([carry, out])
            while len(carry) >= bucket:
                c = carry[:bucket].mean(axis=1)
                peaks_buckets.append([round(float(c.min()), 4), round(float(c.max()), 4)])
                carry = carry[bucket:]
    progress(0.93, "Encoding MP3 (320 kbps)")
    p = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(out_wav),
                        "-c:a", "libmp3lame", "-b:a", "320k", "-ar", str(SR), "-ac", "2", str(out_mp3)],
                       capture_output=True)
    if p.returncode != 0:
        raise AudioError("MP3 encoding failed: " + p.stderr.decode(errors="replace")[:300])
    st = meter.short_term()
    return {"integrated_lufs": round(meter.integrated(), 2), "target_lufs": target_lufs,
            "true_peak_dbtp": round(20 * np.log10(tp_max + 1e-12), 2),
            "clipped_samples": clip, "gain_db": round(20 * np.log10(gain), 2),
            "short_term": [round(float(v), 1) for v in st], "peaks": peaks_buckets}


def qa_report(plan: dict, master_info: dict, wav: Path, mp3: Path) -> dict:
    """Objective checks of the finished files."""
    st = np.array(master_info["short_term"])
    info = sf.info(str(wav))
    dur = info.frames / info.samplerate
    issues = []
    # silence gaps (short-term loudness under -50 LUFS) away from the very start/end
    gaps = []
    if len(st):
        quiet = st < -50
        run = 0
        for k, q in enumerate(quiet):
            run = run + 1 if q else 0
            if run == 3 and 10 < k < len(st) - 30:
                gaps.append(k)
    if gaps:
        issues.append(f"{len(gaps)} near-silent gap(s) (≥3 s) at " +
                      ", ".join(f"{g // 60}:{g % 60:02d}" for g in gaps[:6]))
    # loudness jumps at transitions (3 s short-term before vs after the junction)
    jumps = []
    for b in plan["blocks"][1:]:
        j = int(b["start"])
        if 4 <= j < len(st) - 4:
            d = float(st[j + 3] - st[j - 3])
            jumps.append({"time": b["start"], "block": b["id"], "delta_lu": round(d, 1),
                          "technique": b["transition_in"]["technique"]})
    # edits only: "continuous" junctions are the recording's own dynamics, untouched
    big = [x for x in jumps if abs(x["delta_lu"]) > 10 and x["technique"] != "continuous"]
    if big:
        issues.append(f"{len(big)} edited transition(s) change loudness by more than 10 LU within 6 s")
    inner = st[15:-30] if len(st) > 60 else st
    diffs = np.abs(np.diff(inner)) if len(inner) > 2 else np.array([0])
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=sample_rate,channels,bit_rate",
                            "-of", "json", str(mp3)], capture_output=True, text=True)
    mp3i = json.loads(probe.stdout or "{}")
    mp3_dur = float(mp3i.get("format", {}).get("duration", 0))
    if abs(dur - plan["total_duration"]) > 0.05:
        issues.append(f"WAV duration {dur:.2f}s differs from plan {plan['total_duration']:.2f}s")
    if master_info["clipped_samples"]:
        issues.append(f"{master_info['clipped_samples']} samples at full scale")
    if master_info["true_peak_dbtp"] > -0.5:
        issues.append(f"true peak {master_info['true_peak_dbtp']} dBTP")
    reps = plan["summary"].get("max_section_repeats", 0)
    return {
        "duration_s": round(dur, 3), "planned_s": plan["total_duration"],
        "mp3_duration_s": round(mp3_dur, 2), "sample_rate": info.samplerate, "channels": info.channels,
        "wav_subtype": info.subtype, "mp3": (mp3i.get("streams") or [{}])[0],
        "integrated_lufs": master_info["integrated_lufs"], "true_peak_dbtp": master_info["true_peak_dbtp"],
        "clipped_samples": master_info["clipped_samples"],
        "max_1s_loudness_step_lu": round(float(diffs.max()), 1) if len(diffs) else 0,
        "loudness_range_p10_p95": [round(float(np.percentile(st, 10)), 1), round(float(np.percentile(st, 95)), 1)] if len(st) else None,
        "transition_loudness": jumps, "silence_gaps": len(gaps), "max_section_repeats": reps,
        "issues": issues, "passed": not issues,
    }
