"""Musical compatibility between sections (and, aggregated, between recordings).

A transition A -> B is scored from what actually sounds at the junction (the
last ~3 s of A against the first ~3 s of B) plus whole-section character:

* harmonic   – key relationship on the circle of fifths (relative keys = same
               family) and cosine similarity of the junction chroma vectors
* rhythmic   – tempo ratio (incl. 2:1) when both have a clear pulse, otherwise
               similarity of rhythmic density; also says whether beat-sync works
* timbral    – distance of MFCC means (instrumentation / timbre), junction and
               whole section
* atmospheric – energy step at the junction, brightness step, mood (arousal /
               valence) distance

Weights shift with context: for pulse-less, sustained material the rhythmic
component matters less. Every score carries the measurements behind it.
"""
from __future__ import annotations

import math

import numpy as np

from .analysis import PITCHES, key_distance


def _cos(a, b) -> float:
    a, b = np.asarray(a, float), np.asarray(b, float)
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))


def _mfcc_sim(a, b) -> float:
    a, b = np.asarray(a[1:13], float), np.asarray(b[1:13], float)
    d = np.linalg.norm(a - b) / math.sqrt(len(a))
    return float(np.exp(-d / 12.0))


def key_relation(ka: dict, kb: dict) -> tuple[float, str]:
    if ka.get("tonic") is None or kb.get("tonic") is None or \
            ka.get("label") == "Uncertain" or kb.get("label") == "Uncertain":
        return 0.6, "key uncertain for at least one side"
    d = key_distance(ka, kb)
    same = ka["tonic"] == kb["tonic"] and ka["mode"] == kb["mode"]
    if same:
        return 1.0, f"same key ({ka['label']})"
    if d == 0:
        if ka["tonic"] == kb["tonic"]:
            return 0.85, f"parallel keys ({ka['label']} / {kb['label']})"
        return 0.92, f"relative keys ({ka['label']} / {kb['label']})"
    if ka["tonic"] == kb["tonic"]:
        return 0.8, f"parallel keys ({ka['label']} / {kb['label']})"
    score = {1: 0.82, 2: 0.6, 3: 0.4, 4: 0.28, 5: 0.2, 6: 0.15}[int(d)]
    names = {1: "a fifth apart", 2: "two steps on the circle of fifths",
             3: "distant keys", 4: "distant keys", 5: "remote keys", 6: "tritone-related keys"}
    return score, f"{names[int(d)]} ({ka['label']} → {kb['label']})"


def transition_score(a: dict, b: dict, ia: dict, ib: dict, tempo_a: dict, tempo_b: dict) -> dict:
    """Directional compatibility of ending ``a`` and starting ``b``.

    ``a``/``b`` are section analyses, ``ia``/``ib`` their project-level info
    (energy, mood), ``tempo_*`` the recordings' tempo analysis.
    """
    notes = []
    # harmonic
    kr, ktxt = key_relation(a["key"], b["key"])
    jc = _cos(a["tail"]["chroma"], b["head"]["chroma"])
    harmonic = 0.55 * kr + 0.45 * jc
    notes.append(ktxt)
    if jc > 0.85:
        notes.append("junction harmonies closely related")
    elif jc < 0.6:
        notes.append("junction harmonies clash or differ")
    # rhythmic
    pulsed = tempo_a.get("pulsed") and tempo_b.get("pulsed")
    da, db = a["onset_density"], b["onset_density"]
    density = 1 - abs(da - db) / (max(da, db) + 1.0)
    sync = False
    ratio = None
    if pulsed and tempo_a.get("bpm") and tempo_b.get("bpm"):
        r = tempo_b["bpm"] / tempo_a["bpm"]
        best = min((abs(math.log2(r * m)), m) for m in (0.5, 1, 2))
        ratio = r
        tempo_s = float(np.exp(-best[0] / 0.05))
        sync = best[0] < math.log2(1.03)
        rhythmic = 0.6 * tempo_s + 0.4 * density
        notes.append(f"tempi {tempo_a['bpm']:.0f} → {tempo_b['bpm']:.0f} BPM" +
                     (" (beat-sync possible)" if sync else " (not beat-synchronisable)"))
        w_r = 0.2
    else:
        rhythmic = 0.5 + 0.5 * density
        w_r = 0.08
        notes.append("no shared clear pulse: blend freely, no beat-sync needed")
    # timbral
    timbral = 0.6 * _mfcc_sim(a["tail"]["mfcc"], b["head"]["mfcc"]) + \
        0.4 * _mfcc_sim(a["mfcc_mean"], b["mfcc_mean"])
    # atmospheric
    de = abs(ia["energy"] - ib["energy"])
    ldb = b["head"]["loudness_db"] - a["tail"]["loudness_db"]
    bright = abs(math.log2((b["head"]["brightness_hz"] + 50) / (a["tail"]["brightness_hz"] + 50)))
    ma, mb = ia.get("mood", {}), ib.get("mood", {})
    mood_d = math.hypot(ma.get("arousal", 0.5) - mb.get("arousal", 0.5),
                        ma.get("valence", 0.5) - mb.get("valence", 0.5))
    atmospheric = float(np.clip(1 - 0.9 * de - 0.25 * bright - 0.5 * mood_d, 0, 1))
    if de > 0.35:
        notes.append("large energy change")
    w_h, w_t, w_a = 0.36, 0.2, 0.44 - w_r + 0.08
    total = (w_h * harmonic + w_r * rhythmic + w_t * timbral + w_a * atmospheric) / \
        (w_h + w_r + w_t + w_a)
    # melodic collision risk: both sides carry an active melody at the junction
    clash = a["tail"].get("melody_voiced", 0) > 0.5 and b["head"].get("melody_voiced", 0) > 0.5
    if clash:
        notes.append("melodies active on both sides: avoid long overlap")
    return {
        "score": round(float(total), 3),
        "harmonic": round(float(harmonic), 3), "rhythmic": round(float(rhythmic), 3),
        "timbral": round(float(timbral), 3), "atmospheric": round(float(atmospheric), 3),
        "beat_sync": bool(sync), "tempo_ratio": round(ratio, 3) if ratio else None,
        "energy_step": round(float(ib["energy"] - ia["energy"]), 3),
        "loudness_step_db": round(float(ldb), 1), "melody_clash": bool(clash),
        "tail_db": a["tail"]["loudness_db"], "head_db": b["head"]["loudness_db"],
        "notes": notes,
    }


class Compat:
    """Lazily computed, cached section-pair compatibility for one project."""

    def __init__(self, analyses: list[dict], project_info: dict):
        self.sections = {s["id"]: s for a in analyses for s in a["sections"]}
        self.info = project_info["sections"]
        self.tempo = {a["track_id"]: a["tempo"] for a in analyses}
        self.analyses = {a["track_id"]: a for a in analyses}
        self._cache: dict[tuple[str, str], dict] = {}

    def pair(self, a_id: str, b_id: str) -> dict:
        k = (a_id, b_id)
        if k not in self._cache:
            a, b = self.sections[a_id], self.sections[b_id]
            sc = transition_score(a, b, self.info[a_id], self.info[b_id],
                                  self.tempo[a["track_id"]], self.tempo[b["track_id"]])
            # original continuation inside one recording is seamless by definition
            if a["track_id"] == b["track_id"] and b["index"] == a["index"] + 1:
                sc = {**sc, "score": max(sc["score"], 0.97), "continuation": True,
                      "notes": ["original continuation (seamless)"] + sc["notes"]}
            self._cache[k] = sc
        return self._cache[k]

    def track_matrix(self) -> dict:
        tids = list(self.analyses)
        m = []
        for ta in tids:
            row = []
            for tb in tids:
                if ta == tb:
                    row.append({"score": 1.0})
                    continue
                pairs = [self.pair(sa["id"], sb["id"]) for sa in self.analyses[ta]["sections"]
                         for sb in self.analyses[tb]["sections"]]
                pairs.sort(key=lambda p: -p["score"])
                top = pairs[: max(1, len(pairs) // 4)]
                ka, kb = self.analyses[ta]["key"], self.analyses[tb]["key"]
                row.append({
                    "score": round(float(np.mean([p["score"] for p in top])), 3),
                    "best": round(float(pairs[0]["score"]), 3),
                    "harmonic": round(float(np.mean([p["harmonic"] for p in top])), 3),
                    "rhythmic": round(float(np.mean([p["rhythmic"] for p in top])), 3),
                    "timbral": round(float(np.mean([p["timbral"] for p in top])), 3),
                    "atmospheric": round(float(np.mean([p["atmospheric"] for p in top])), 3),
                    "key_relation": key_relation(ka, kb)[1],
                })
            m.append(row)
        return {"tracks": tids, "matrix": m,
                "method": "mean of the best quarter of section-to-section transition scores"}

    def best_pairs(self, n: int = 24) -> list[dict]:
        out = []
        ids = list(self.sections)
        for a in ids:
            for b in ids:
                if self.sections[a]["track_id"] == self.sections[b]["track_id"]:
                    continue
                p = self.pair(a, b)
                out.append({"from": a, "to": b, **p})
        out.sort(key=lambda p: -p["score"])
        worst = out[-max(1, n // 3):]
        return out[:n] + [{**w, "avoid": True} for w in worst]


__all__ = ["Compat", "transition_score", "key_relation", "PITCHES"]
