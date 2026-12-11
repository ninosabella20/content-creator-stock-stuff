"""Composition planner: turns analysed sections into a continuous, long-form plan.

The plan is built left to right on a dramatic arc that is scaled to the requested
length (more acts for 90/120 min, merged acts for 15/30 min). At every step each
candidate block — an original passage, a seamless extension, a varied reprise or
an ambient texture derived from a passage — is scored on:

* transition compatibility with what is playing (measured, see ``compat``)
* fit to the act's target energy at that moment
* fit to the act's preferred section roles
* theme policy (introduce the main theme early, keep themes out of the deep
  ambient act, bring them back – preferably another recording's statement – in
  the return act, quiet reprise in the resolution)
* repetition (recency and count, scaled by the "variation" setting)
* recording coverage, texture/melody balance of the act, optional track order

A one-step lookahead avoids choices that leave no good continuation. Incompatible
junctions get an atmospheric bridge instead of a forced crossfade. The final
coda absorbs rounding so the plan hits the requested duration exactly.
"""
from __future__ import annotations

import copy
import math
import uuid

import numpy as np

from . import transitions
from .analysis import fmt_time
from .compat import Compat

DEFAULT_SETTINGS = {
    "mode": "remix",                    # remix (real songs, chopped & blended) | ambient (stretched textures)
    "duration_min": 60,
    "intensity": "subtle",              # ambient mode: subtle | moderate | strong
    "melodic_preservation": "high",     # low | medium | high
    "variation": "medium",              # low | medium | high
    "transition_style": "smooth",       # smooth | atmospheric | blend
    "effects": {"reverb": True, "delay": True, "spatial": True, "textures": True},
    "excluded_tracks": [],
    "respect_track_order": False,
    "full_songs": False,                # remix: whole songs back to back (DJ set) instead of chopped phrases
    "use_ai_extension": False,
    "seed": 1,
}

ACT_DEFS = {
    "establish": dict(name="Establishing the atmosphere", e=(0.18, 0.42),
                      roles=["intro", "atmospheric", "theme"], theme="introduce_main", texture=0.35),
    "introduce": dict(name="Introducing the themes", e=(0.38, 0.55),
                      roles=["theme", "development", "intro"], theme="introduce", texture=0.18),
    "themes": dict(name="Themes and development", e=(0.38, 0.72),
                   roles=["theme", "development", "climax"], theme="introduce", texture=0.15),
    "develop": dict(name="Melodic development", e=(0.5, 0.78),
                    roles=["development", "theme", "climax"], theme="develop", texture=0.12),
    "ambient": dict(name="Deep ambient passage", e=(0.3, 0.14),
                    roles=["atmospheric", "ending", "intro"], theme="avoid", texture=0.75),
    "variations": dict(name="Interlude: variations", e=(0.25, 0.45),
                       roles=["theme", "atmospheric"], theme="vary", texture=0.4),
    "ascent": dict(name="Second ascent", e=(0.45, 0.8),
                   roles=["development", "climax", "theme"], theme="develop", texture=0.12),
    "nocturne": dict(name="Nocturne", e=(0.3, 0.14), roles=["atmospheric", "ending"],
                     theme="avoid", texture=0.7),
    "return": dict(name="Return of the themes", e=(0.42, 0.85), roles=["theme", "climax"],
                   theme="return", texture=0.12),
    "resolution": dict(name="Emotional resolution", e=(0.5, 0.08),
                       roles=["ending", "theme", "atmospheric"], theme="return_quiet", texture=0.45),
    "return_resolve": dict(name="Return and resolution", e=(0.55, 0.1),
                           roles=["theme", "ending", "climax"], theme="return", texture=0.3),
}

ARCS = {
    15: [("establish", 3.3), ("themes", 5.4), ("ambient", 3.0), ("return_resolve", 3.3)],
    30: [("establish", 5), ("introduce", 6), ("develop", 6), ("ambient", 5), ("return_resolve", 8)],
    45: [("establish", 7.5), ("introduce", 7.5), ("develop", 7.5), ("ambient", 7.5),
         ("return", 7.5), ("resolution", 7.5)],
    60: [("establish", 10), ("introduce", 10), ("develop", 10), ("ambient", 10),
         ("return", 10), ("resolution", 10)],
    90: [("establish", 9), ("introduce", 11), ("develop", 12), ("ambient", 11), ("variations", 11),
         ("ascent", 10), ("nocturne", 9), ("return", 10), ("resolution", 7)],
    120: [("establish", 11), ("introduce", 13), ("develop", 14), ("ambient", 14), ("variations", 14),
          ("ascent", 13), ("nocturne", 13), ("return", 14), ("resolution", 14)],
}

INTENSITY = {
    "subtle": dict(stretch=4.0, tex_mult=0.6, reverb=0.12, tex_reverb=0.32, decay=3.2, delay=0.06,
                   width=1.08, tex_len=(40, 110), deep_len=(90, 160)),
    "moderate": dict(stretch=6.0, tex_mult=1.0, reverb=0.2, tex_reverb=0.42, decay=4.2, delay=0.1,
                     width=1.18, tex_len=(45, 100), deep_len=(110, 200)),
    "strong": dict(stretch=9.0, tex_mult=1.35, reverb=0.3, tex_reverb=0.52, decay=5.5, delay=0.15,
                   width=1.3, tex_len=(60, 130), deep_len=(140, 260)),
}
PRESERVE = {"low": 1.25, "medium": 1.0, "high": 0.8}
VARIATION = {"low": 0.6, "medium": 1.0, "high": 1.5}
VARIATION_TREATMENTS = ["distant", "intimate", "veiled"]
REMIX_TREATMENTS = ["sweep", "muffled", "sweep", "muffled"]
# Remix mode: same arc, DJ-set naming; no "avoid themes" act (the breakdown keeps hooks)
REMIX_ACT_NAMES = {"establish": "Intro", "introduce": "Build-up", "themes": "Main section", "develop": "First peak",
                   "ambient": "Breakdown", "variations": "Remix section", "ascent": "Second build",
                   "nocturne": "Second breakdown", "return": "Final peak", "resolution": "Outro",
                   "return_resolve": "Final peak & outro"}
MAX_TEMPO_NUDGE = 0.06  # remix: tempo-match the next song by at most +-6 %


def merge_settings(s: dict | None) -> dict:
    out = copy.deepcopy(DEFAULT_SETTINGS)
    for k, v in (s or {}).items():
        if k == "effects" and isinstance(v, dict):
            out["effects"].update(v)
        elif k in out:
            out[k] = v
    out["duration_min"] = float(out["duration_min"])
    if out["mode"] not in ("remix", "ambient"):
        out["mode"] = "remix"
    if out["mode"] == "remix":
        out["use_ai_extension"] = False  # AI extension only replaces ambient textures
    out["full_songs"] = bool(out["full_songs"]) and out["mode"] == "remix"
    return out


def arc_for(duration_min: float) -> list[dict]:
    key = min(ARCS, key=lambda k: abs(k - duration_min))
    tmpl = ARCS[key]
    total = sum(m for _, m in tmpl)
    acts, t = [], 0.0
    for kind, m in tmpl:
        d = m / total * duration_min * 60
        acts.append({"kind": kind, **ACT_DEFS[kind], "start": t, "end": t + d})
        t += d
    acts[-1]["end"] = duration_min * 60
    return acts


def act_at(acts: list[dict], t: float) -> dict:
    for a in acts:
        if t < a["end"]:
            return a
    return acts[-1]


def target_energy(acts: list[dict], t: float) -> float:
    a = act_at(acts, t)
    u = np.clip((t - a["start"]) / max(1, a["end"] - a["start"]), 0, 1)
    u = u * u * (3 - 2 * u)
    return float(a["e"][0] + (a["e"][1] - a["e"][0]) * u)


class Planner:
    def __init__(self, analyses: list[dict], project_info: dict, settings: dict | None = None,
                 track_order: list[str] | None = None, provider_caps: dict | None = None,
                 song_bounds: dict | None = None):
        self.settings = merge_settings(settings)
        # full songs: where each song's music starts and ends (silence trimmed), from the audio
        self.song_bounds = song_bounds or {}
        excl = set(self.settings["excluded_tracks"])
        self.analyses = [a for a in analyses if a["track_id"] not in excl]
        if not self.analyses:
            raise ValueError("All recordings are excluded; include at least one.")
        self.all_analyses = analyses
        self.info = project_info["sections"]
        self.themes = project_info.get("themes", [])
        self.compat = Compat(analyses, project_info)
        self.track_order = [t for t in (track_order or [a["track_id"] for a in analyses]) if t not in excl]
        self.sections = {s["id"]: s for a in self.analyses for s in a["sections"] if s["duration"] >= 6}
        self.remix = self.settings["mode"] == "remix"
        # remix: short phrases, chopped and recombined; ambient: long passages
        self.passages = self._build_passages(48.0 if self.remix else 110.0)
        self.long_passages = self._build_passages(150.0) if self.remix else self.passages
        self.tempo = {a["track_id"]: a["tempo"] for a in analyses}
        self.D = self.settings["duration_min"] * 60
        self.acts = arc_for(self.settings["duration_min"])
        if self.remix:
            for a in self.acts:
                a["name"] = REMIX_ACT_NAMES.get(a["kind"], a["name"])
                a["texture"] = 0.0
                if a["theme"] == "avoid":
                    a["theme"] = "develop"
                if a["kind"] in ("ambient", "nocturne"):
                    a["roles"] = ["atmospheric", "theme", "intro", "development"]
        self.I = INTENSITY[self.settings["intensity"]]
        self.rng = np.random.default_rng(int(self.settings.get("seed", 1)))
        self.main_theme = self.themes[0]["id"] if self.themes else None
        self.provider_caps = provider_caps or {}
        self.source_seconds = sum(a["duration"] for a in self.analyses)

    # ----------------------------------------------------------- passages
    def _build_passages(self, max_len: float = 110.0) -> dict:
        """Runs of 1-5 consecutive sections of one recording (kept in original order)."""
        out = {}
        by_track: dict[str, list[dict]] = {}
        for s in self.sections.values():
            by_track.setdefault(s["track_id"], []).append(s)
        for tid, ss in by_track.items():
            ss.sort(key=lambda x: x["index"])
            for k in range(len(ss)):
                total = 0.0
                for m in range(k, min(len(ss), k + 5)):
                    if m > k and ss[m]["index"] != ss[m - 1]["index"] + 1:
                        break
                    total += ss[m]["duration"]
                    if total > max_len and m > k:
                        break
                    if total >= 8:
                        out[self._pid(ss[k:m + 1])] = self._passage(ss[k:m + 1])
        return out

    @staticmethod
    def _pid(secs: list[dict]) -> str:
        return secs[0]["id"] if len(secs) == 1 else f"{secs[0]['id']}..{secs[-1]['id'].split(':')[-1]}"

    def _passage(self, secs: list[dict]) -> dict:
        dur = sum(x["duration"] for x in secs)
        w = [x["duration"] / dur for x in secs]
        info = [self.info[x["id"]] for x in secs]
        role_d: dict[str, float] = {}
        theme_d: dict[str, float] = {}
        for x, inf in zip(secs, info):
            role_d[inf.get("role", "development")] = role_d.get(inf.get("role", "development"), 0) + x["duration"]
            if inf.get("theme_id"):
                theme_d[inf["theme_id"]] = theme_d.get(inf["theme_id"], 0) + x["duration"]
        theme = max(theme_d, key=theme_d.get) if theme_d else None
        if theme and theme_d[theme] < 0.35 * dur:
            theme = None
        role = max(role_d, key=role_d.get)
        if "climax" in role_d and role_d["climax"] >= 0.3 * dur:
            role = "climax"
        if len(secs) > 1 and info[-1].get("role") == "ending" and role_d.get("ending", 0) >= 0.3 * dur:
            role = "ending"
        return {"sids": [x["id"] for x in secs], "track_id": secs[0]["track_id"],
                "start": secs[0]["start"], "end": secs[-1]["end"], "duration": round(dur, 3),
                "energy": round(float(sum(i["energy"] * ww for i, ww in zip(info, w))), 3),
                "peak_energy": max(i["energy"] for i in info), "role": role, "theme_id": theme,
                "percussive": max(x["percussive_ratio"] for x in secs),
                "ends_decaying": secs[-1].get("ends_decaying", False),
                "first_index": secs[0]["index"], "last_index": secs[-1]["index"]}

    # ------------------------------------------------------------- blocks
    def _block(self, kind: str, pid: str, duration: float | None = None, **kw) -> dict:
        P = self.passages.get(pid) or self.long_passages.get(pid)
        if P is None:  # plain section id (user edit or single section)
            sec = self.sections[pid]
            P = self._passage([sec])
        sid = P["sids"][0]
        s = self.sections[sid]
        b = {"id": uuid.uuid4().hex[:10], "kind": kind, "track_id": P["track_id"], "section_id": sid,
             "section_ids": P["sids"], "last_section_id": P["sids"][-1], "passage_id": pid,
             "src_start": P["start"], "src_end": P["end"], "role": P["role"],
             "theme_id": P["theme_id"], "energy": P["energy"]}
        if kind == "original":
            b["duration"] = P["duration"]
        elif kind == "extended":
            lp = s["loop"]
            b["loop"] = {"a": lp["a"], "b": lp["b"], "reps": 1}
            b["duration"] = round(s["duration"] + lp["gain_s"], 3)
        elif kind == "variation":
            b["duration"] = P["duration"]
            b["treatment"] = kw.get("treatment", "distant")
            b["energy"] = round(b["energy"] * 0.8, 3)
        elif kind in ("texture", "ai_extension"):
            d = float(duration or 60)
            stretch = self.I["stretch"]
            span = min(s["duration"], max(3.0, d / stretch))
            stretch = min(16.0, d / span)
            # centre the source span on the section's middle (most settled part)
            mid = (s["start"] + s["end"]) / 2
            b["src_start"] = round(max(s["start"], mid - span / 2), 3)
            b["src_end"] = round(min(s["end"], b["src_start"] + span), 3)
            b["stretch"] = round(stretch, 2)
            b["duration"] = round(d, 3)
            b["energy"] = round(b["energy"] * 0.55, 3)
            if kind == "texture":
                b["theme_id"] = None  # a stretched texture no longer states the melody
        b.update({k: v for k, v in kw.items() if k not in ("treatment",)})
        b["base_duration"] = b["duration"]  # length at original speed (remix may nudge tempo)
        b["rate"] = 1.0
        return b

    def _candidates(self, st: dict, t: float, act: dict, max_d: float, relax: bool = False) -> list[dict]:
        out = []
        tex_lo, tex_hi = self.I["deep_len"] if act["kind"] in ("ambient", "nocturne") else self.I["tex_len"]
        # an unvaried original never returns sooner than this (remixes reuse hooks more freely)
        hard = max(120.0, self.D * 0.04) if self.remix else max(180.0, self.D * 0.08)
        if relax:  # very little material: allow sooner returns (as varied reprises)
            hard = 30.0

        def recent(sids):
            return any(t - st["last"].get(x, -1e9) < hard for x in sids)
        for pid, P in self.passages.items():
            if P["duration"] > max_d:
                continue
            uses = max(st["uses"].get(x, 0) for x in P["sids"])
            if uses and recent(P["sids"]):
                out.append(("variation", pid, None)) if t - max(st["last"].get(x, -1e9) for x in P["sids"]) > min(120.0, hard) else None
                continue
            if uses == 0:
                out.append(("original", pid, None))
            else:
                out.append(("variation", pid, None))
                if self.settings["variation"] != "high":
                    out.append(("original", pid, None))
        for sid, s in self.sections.items():
            lp = s.get("loop")
            if lp and lp.get("usable") and s["duration"] >= 16 and s["duration"] + lp["gain_s"] <= max_d \
                    and not recent([sid]):
                out.append(("extended", sid, None))
            if self.remix:
                continue  # remix mode never time-stretches: everything stays recognisable
            if self.settings["effects"].get("textures", True) or act["kind"] in ("ambient", "nocturne"):
                if s["percussive_ratio"] < 0.45 and max_d >= 30:
                    d = float(self.rng.uniform(tex_lo, tex_hi))
                    out.append(("texture", sid, min(d, max_d)))
        return out

    def _score(self, st: dict, prev: dict | None, kind: str, pid: str, d: float | None,
               t: float) -> tuple[float, dict]:
        P = self.passages.get(pid) or self._passage([self.sections[pid]])
        sid = P["sids"][0]
        s = self.sections[sid]
        inf = {"energy": P["energy"], "role": P["role"], "theme_id": P["theme_id"]}
        act = act_at(self.acts, t)
        dur = d if d else P["duration"]
        if kind == "extended":
            dur = s["duration"] + s["loop"]["gain_s"]
        mid_t = t + dur / 2
        why = {}
        # transition
        if prev is None:
            tr = 0.75
        else:
            pair = self.compat.pair(prev.get("last_section_id", prev["section_id"]), sid)
            tr = pair["score"]
            if pair.get("continuation") and prev["kind"] in ("original", "extended") and kind == "original":
                run = st["run"]
                cap = ({"low": 2, "medium": 1, "high": 1} if self.remix
                       else {"low": 3, "medium": 2, "high": 1})[self.settings["variation"]]
                tr = 1.0 if run < cap else 0.55
            if prev["kind"] in ("texture", "bridge") or kind == "texture":
                tr = 0.55 + 0.45 * tr
        why["transition"] = round(tr, 3)
        # energy
        e_block = inf["energy"] * (0.55 if kind == "texture" else 0.8 if kind == "variation" else 1.0)
        e_fit = 1 - min(1.0, abs(e_block - target_energy(self.acts, mid_t)) * 1.7)
        why["energy"] = round(e_fit, 3)
        # role
        role = inf.get("role", "development")
        roles = act["roles"]
        r_fit = (1 - 0.18 * roles.index(role)) if role in roles else 0.25
        if kind == "texture":
            r_fit = max(r_fit, 0.6 if act["kind"] in ("ambient", "nocturne", "establish", "resolution") else 0.35)
        why["role"] = round(r_fit, 3)
        # longer coherent passages: fewer edits, more of the original flow
        why["continuity"] = round(0.18 * min(1.0, dur / 70.0), 3) if kind != "texture" else 0.0
        # theme policy
        th = inf.get("theme_id") if kind != "texture" else None
        pol = act["theme"]
        heard = st["themes"].get(th, []) if th else []
        tp = 0.0
        if th:
            since = (t - heard[-1]) if heard else None
            if pol == "introduce_main":
                tp = 0.45 if (th == self.main_theme and not heard) else 0.1
            elif pol == "introduce":
                tp = 0.4 if not heard else (-0.1 if since is not None and since < 240 else 0.05)
            elif pol in ("develop", "vary"):
                tp = 0.15 if heard else 0.25
                if pol == "vary" and kind == "variation":
                    tp += 0.25
            elif pol == "avoid":
                tp = -0.45
            elif pol in ("return", "return_quiet"):
                if heard and since is not None and since > self.D * 0.2:
                    tp = 0.55 + (0.2 if th == self.main_theme else 0)
                    # a different recording's statement of the theme = transformed return
                    if sid not in st["theme_sections"].get(th, set()):
                        tp += 0.15
                elif heard:
                    tp = 0.1
                else:
                    tp = 0.2
                if pol == "return_quiet" and inf["energy"] > 0.6:
                    tp -= 0.25
            if since is not None and since < 120:
                tp -= 0.3
        why["theme"] = round(tp, 3)
        # repetition
        vf = VARIATION[self.settings["variation"]] * (0.7 if self.remix else 1.0)
        sids = P["sids"] if kind not in ("texture", "extended") else [sid]
        uses = max(st["uses"].get(x, 0) for x in sids)
        rep = 0.0
        if uses:
            rep += 0.28 * uses * vf
            last = max(st["last"].get(x, -1e9) for x in sids)
            window = max(240.0, self.D * 0.18)
            if t - last < window:
                rep += 0.7 * vf * (1 - (t - last) / window)
            if any((x, kind) in st["kinds_used"] for x in sids):
                rep += 0.25 * vf
        if prev and set(sids) & set(prev.get("section_ids", [prev["section_id"]])):
            rep += 1.0
        why["repetition"] = round(-rep, 3)
        # coverage + track order
        cov = 0.0
        tid = s["track_id"]
        if tid not in st["tracks"] and t < self.D * 0.75:
            cov += 0.18
            if self.settings["respect_track_order"]:
                nxt = next((x for x in self.track_order if x not in st["tracks"]), None)
                cov += 0.35 if tid == nxt else -0.25
        if prev and prev["track_id"] == tid and not (prev["kind"] in ("original", "extended") and kind == "original"
                                                     and s["index"] == self.sections[prev.get("last_section_id", prev["section_id"])]["index"] + 1):
            cov -= 0.12
        why["coverage"] = round(cov, 3)
        # act material balance
        tex_target = np.clip(act["texture"] * self.I["tex_mult"] * PRESERVE[self.settings["melodic_preservation"]], 0.05, 0.9)
        act_time = st["act_time"].get(act["kind"], 0.0)
        tex_share = st["act_tex"].get(act["kind"], 0.0) / act_time if act_time > 0 else 0.0
        if self.remix:
            mix = 0.0
            if kind == "extended":
                mix += 0.1  # loops are remix vocabulary
        elif kind == "texture":
            mix = 0.35 * (tex_target - tex_share) / max(tex_target, 0.1)
        else:
            mix = 0.25 * (tex_share - tex_target) / max(tex_target, 0.1) * 0.5
        if kind in ("original", "extended") and self.settings["melodic_preservation"] == "high":
            mix += 0.08
        if kind == "variation" and self.settings["melodic_preservation"] == "low":
            mix += 0.06
        if kind == "extended" and self.D / max(1, self.source_seconds) > 2.5:
            mix += 0.08  # long target relative to material: extensions help avoid repeats
        why["balance"] = round(float(mix), 3)
        # climax placement: big passages belong to the developing / returning acts
        if role == "climax" and act["kind"] in ("establish", "ambient", "nocturne", "resolution") and kind != "texture":
            why["placement"] = -0.35
        total = (1.4 * tr + 1.0 * e_fit + 0.9 * r_fit + tp - rep + cov + mix + why["continuity"]
                 + why.get("placement", 0))
        return float(total), why

    def _apply(self, st: dict, b: dict, t: float) -> None:
        sid = b["section_id"]
        for x in (b.get("section_ids") or [sid]) if b["kind"] not in ("texture", "extended") else [sid]:
            st["uses"][x] = st["uses"].get(x, 0) + 1
            st["last"][x] = t
            st["kinds_used"].add((x, b["kind"]))
        st["tracks"].add(b["track_id"])
        act = act_at(self.acts, t + b["duration"] / 2)["kind"]
        st["act_time"][act] = st["act_time"].get(act, 0) + b["duration"]
        if b["kind"] in ("texture", "bridge"):
            st["act_tex"][act] = st["act_tex"].get(act, 0) + b["duration"]
        if b.get("theme_id") and b["kind"] != "texture":
            st["themes"].setdefault(b["theme_id"], []).append(t)
            st["theme_sections"].setdefault(b["theme_id"], set()).add(sid)
        st["run"] = st["run"] + 1 if b.get("_continuation") else 1

    def _new_state(self) -> dict:
        return {"uses": {}, "last": {}, "kinds_used": set(), "tracks": set(), "themes": {},
                "theme_sections": {}, "act_time": {}, "act_tex": {}, "run": 1}

    def _pick(self, st, prev, t, max_d, exclude_kinds=(), only=None):
        act = act_at(self.acts, t)
        cands = self._candidates(st, t, act, max_d)
        if not [c for c in cands if c[0] not in exclude_kinds]:
            cands = self._candidates(st, t, act, max_d, relax=True)
        if only:
            cands = [c for c in cands if only(c)]
        cands = [c for c in cands if c[0] not in exclude_kinds]
        if not cands:
            return None
        scored = []
        for kind, sid, d in cands:
            sc, why = self._score(st, prev, kind, sid, d, t)
            sc += float(self.rng.gumbel()) * 0.06
            scored.append((sc, kind, sid, d, why))
        scored.sort(key=lambda x: -x[0])
        best, best_val = None, -1e9
        for sc, kind, sid, d, why in scored[:8]:
            b = self._make(kind, sid, d, st)
            # one-step lookahead
            st2 = {k: (copy.copy(v) if isinstance(v, (dict, set)) else v) for k, v in st.items()}
            self._apply(st2, b, t)
            t2 = t + b["duration"]
            nxt = 0.0
            if t2 < self.D - 60:
                nc = self._candidates(st2, t2, act_at(self.acts, t2), self.D)
                vals = [self._score(st2, b, k2, s2, d2, t2)[0] for k2, s2, d2 in nc[:: max(1, len(nc) // 40)]]
                nxt = max(vals) if vals else 0.0
            val = sc + 0.5 * nxt
            if val > best_val:
                best_val, best = val, (b, why, sc)
        return best

    def _make(self, kind, sid, d, st):
        if kind == "variation":
            P = self.passages.get(sid)
            n = max(st["uses"].get(x, 0) for x in (P["sids"] if P else [sid]))
            tr = REMIX_TREATMENTS if self.remix else VARIATION_TREATMENTS
            return self._block(kind, sid, treatment=tr[(n - 1) % len(tr)])
        return self._block(kind, sid, d)

    # --------------------------------------------------------- full songs
    def _song_secs(self, tid: str) -> list[dict]:
        a = next(x for x in self.all_analyses if x["track_id"] == tid)
        return sorted(a["sections"], key=lambda x: x["index"])

    def _song_span(self, tid: str) -> tuple[float, float]:
        a = next(x for x in self.all_analyses if x["track_id"] == tid)
        lo, hi = self.song_bounds.get(tid) or (0.0, a["duration"])
        lo, hi = max(0.0, float(lo)), min(float(a["duration"]), float(hi))
        if hi - lo < 8:
            lo, hi = 0.0, float(a["duration"])
        return round(lo, 3), round(hi, 3)

    def _song_link(self, a: str, b: str) -> float:
        """How well song ``a``'s ending runs into song ``b``'s opening (higher is better)."""
        sa, sb = self._song_secs(a), self._song_secs(b)
        if not sa or not sb:
            return 0.5
        pair = self.compat.pair(sa[-1]["id"], sb[0]["id"])
        sc = float(pair.get("score", 0.5))
        ta, tb = self.tempo.get(a, {}), self.tempo.get(b, {})
        if ta.get("pulsed") and tb.get("pulsed") and ta.get("bpm") and tb.get("bpm"):
            r = min((ta["bpm"] / (tb["bpm"] * m) for m in (0.5, 1, 2)), key=lambda x: abs(math.log(x)))
            if abs(r - 1) <= MAX_TEMPO_NUDGE:
                sc += 0.15 * (1 - abs(r - 1) / MAX_TEMPO_NUDGE)  # beat-matchable: a real DJ mix
        return sc

    def _song_order(self, songs: list[str], after: str | None, heard: set | None = None) -> list[str]:
        """Order ``songs`` for the best run of transitions (starting after ``after``, which
        must not come straight back). Greedy paths from every start, then improved by moving
        single songs while that helps. Transitions already ``heard`` count a little less, so
        a later round isn't the same set again."""
        if len(songs) <= 1:
            return list(songs)
        heard = heard or set()
        link = {(a, b): self._song_link(a, b) - (0.12 if (a, b) in heard else 0.0)
                for a in songs + ([after] if after else []) for b in songs if a != b}

        def value(order):
            v = sum(link[(x, y)] for x, y in zip(order, order[1:]))
            return v + (link[(after, order[0])] if after else 0.0)

        starts = [x for x in songs if x != after] or list(songs)
        best = None
        for s0 in starts:
            order, left = [s0], set(songs) - {s0}
            while left:
                nxt = max(sorted(left), key=lambda y: link[(order[-1], y)])
                order.append(nxt)
                left.discard(nxt)
            if best is None or value(order) > value(best):
                best = order
        improved = True
        while improved:
            improved = False
            for i in range(len(best)):
                for j in range(len(best)):
                    if i == j:
                        continue
                    cand = best[:i] + best[i + 1:]
                    cand.insert(j, best[i])
                    if after and cand[0] == after:
                        continue
                    if value(cand) > value(best) + 1e-9:
                        best, improved = cand, True
        return best

    def _song_block(self, tid: str, rnd: int, lo: float | None = None, hi: float | None = None) -> dict:
        secs = self._song_secs(tid)
        if lo is None or hi is None:
            lo, hi = self._song_span(tid)
        info = [self.info.get(x["id"], {}) for x in secs]
        dur = sum(x["duration"] for x in secs) or 1.0
        energy = sum(i.get("energy", 0.5) * x["duration"] for i, x in zip(info, secs)) / dur
        return {"id": uuid.uuid4().hex[:10], "kind": "original", "full_song": True, "round": rnd,
                "track_id": tid, "section_id": secs[0]["id"], "section_ids": [x["id"] for x in secs],
                "last_section_id": secs[-1]["id"], "passage_id": f"song:{tid}",
                "song_start": lo, "song_end": hi, "src_start": lo, "src_end": hi,
                "role": "theme", "theme_id": None, "energy": round(float(energy), 3),
                "ends_decaying": bool(secs[-1].get("ends_decaying")),
                "duration": round(hi - lo, 3), "base_duration": round(hi - lo, 3), "rate": 1.0,
                "why": {"full_song": "played in full" if rnd == 1 else "every song has played: this one comes back"}}

    def _build_full_songs(self) -> dict:
        """Whole songs back to back, each mixed into the next. Every song plays once (in the
        order with the best transitions) before any comes back; then the next round starts."""
        songs = [a["track_id"] for a in self.analyses]
        if self.settings.get("respect_track_order"):
            songs = [t for t in self.track_order if t in songs]
        D = self.D
        blocks: list[dict] = []
        t, rnd, last = 0.0, 0, None
        heard: set = set()
        while t < D and rnd < 50:
            rnd += 1
            order = songs if self.settings.get("respect_track_order") else self._song_order(songs, last, heard)
            for tid in order:
                lo, hi = self._song_span(tid)
                d = hi - lo - (6.0 if blocks else 0.0)  # about one mix of overlap
                # stop at the song boundary closest to the requested length
                if blocks and t + d - D > D - t:
                    t = D
                    break
                blocks.append(self._song_block(tid, rnd))
                if last:
                    heard.add((last, tid))
                t += d
                last = tid
                if t >= D:
                    break
        return self._finish_full_songs(blocks)

    def _finish_full_songs(self, blocks: list[dict]) -> dict:
        """Transitions, then each song's window set so the mix overlaps the real start and
        end of the songs (the incoming song starts from its first note, the outgoing one
        plays to its last), and nothing in between is cut."""
        plan = self.finalize(blocks)
        for _ in range(3):
            out = plan["blocks"]
            for i, b in enumerate(out):
                rate = float(b.get("rate", 1.0) or 1.0)
                lin = out[i]["transition_in"]["duration"] if i else 0.0
                lout = out[i + 1]["transition_in"]["duration"] if i + 1 < len(out) else 0.0
                lo, hi = b["song_start"], b["song_end"]
                b["src_start"] = round(lo + lin / 2 * rate, 3)
                b["src_end"] = round(max(b["src_start"] + 4, hi - lout / 2 * rate), 3)
                b["base_duration"] = round(b["src_end"] - b["src_start"], 3)
                b["duration"] = round(b["base_duration"] / rate, 3)
            plan = self.finalize(out, insert_bridges=False)
        out = plan["blocks"]
        last = out[-1]
        last["transition_out"]["duration"] = round(min(last["duration"] * 0.5, 3.0 if last.get("ends_decaying") else 5.0), 2)
        rounds = sorted({b["round"] for b in out})
        acts = []
        for r in rounds:
            rb = [b for b in out if b["round"] == r]
            e = float(np.mean([b["energy"] for b in rb]))
            acts.append({"kind": f"round{r}", "name": "Every song" if r == 1 else f"Round {r}",
                         "start": rb[0]["start"], "end": round(rb[-1]["start"] + rb[-1]["duration"], 3),
                         "energy": [round(e, 3), round(e, 3)]})
        for b in out:
            b["act"] = next(a["name"] for a in acts if a["kind"] == f"round{b['round']}")
            b["target_energy"] = b["energy"]  # levels follow the songs, not an arc
        plan["acts"] = acts
        plan["target_duration"] = plan["total_duration"]
        plan["requested_duration"] = self.D
        return plan

    # -------------------------------------------------------------- build
    def build(self) -> dict:
        if self.remix and self.settings.get("full_songs"):
            return self._build_full_songs()
        st = self._new_state()
        blocks: list[dict] = []
        t = 0.0
        D = self.D
        end_phase = min(max(150.0, D * 0.12), 480.0)
        prev = None
        guard = 0
        while D - t > end_phase and guard < 400:
            guard += 1
            pick = self._pick(st, prev, t, max_d=D - t - end_phase * 0.6)
            if not pick:
                break
            b, why, sc = pick
            if prev is not None:
                pair = self.compat.pair(prev["last_section_id"], b["section_id"])
                b["_continuation"] = bool(pair.get("continuation") and prev["kind"] in ("original", "extended")
                                          and b["kind"] == "original" and abs(prev["src_end"] - b["src_start"]) < 0.05)
            b["why"] = why
            b["score"] = round(sc, 3)
            self._apply(st, b, t)
            blocks.append(b)
            t += b["duration"]
            prev = b
        if self.remix:
            return self._finish_remix(st, blocks, t, prev)
        # ---- ending: keep filling until a natural ending passage + short coda fit
        def ending_choice(R):
            cands = [pid for pid, P in self.passages.items()
                     if (P["role"] == "ending" or P["ends_decaying"]) and P["duration"] <= R - 25]
            if not cands:
                return None
            def end_score(pid):
                sc, _ = self._score(st, prev, "original", pid, None, max(t, D - R))
                return sc + (0.4 if self.passages[pid]["theme_id"] == self.main_theme else 0) \
                    + (0.3 if self.passages[pid]["ends_decaying"] else 0)
            pid = max(cands, key=end_score)
            used = max(st["uses"].get(x, 0) for x in self.passages[pid]["sids"])
            return self._block("original" if used == 0 else "variation", pid, treatment="distant")
        ending_block = ending_choice(D - t)
        guard = 0
        while guard < 40:
            guard += 1
            R = D - t
            room = R - (ending_block["duration"] if ending_block else 0) - 40
            if room < 45 or prev is None:
                break
            pick = self._pick(st, prev, t, max_d=room)
            if not pick:
                break
            b, why, sc = pick
            if b["kind"] == "texture" and room - b["duration"] < 45:
                b = self._block("texture", b["section_id"], room)
            b["why"], b["score"] = why, round(sc, 3)
            self._apply(st, b, t)
            blocks.append(b)
            t += b["duration"]
            prev = b
            ending_block = ending_choice(D - t) or ending_block
        if ending_block and ending_block["duration"] <= D - t - 20:
            ending_block["why"] = {"ending": "natural ending passage"}
            self._apply(st, ending_block, t)
            blocks.append(ending_block)
            t += ending_block["duration"]
            prev = ending_block
        coda_sid = (ending_block or prev or blocks[-1])["section_id"]
        coda = self._block("texture", coda_sid, max(20.0, D - t))
        coda["theme_id"] = None
        coda["coda"] = True
        coda["why"] = {"coda": "final dissolve"}
        blocks.append(coda)
        if self.settings.get("use_ai_extension"):
            # AI generation replaces DSP textures (never the coda); the renderer falls
            # back to the DSP texture if the provider fails
            for b in blocks:
                if b["kind"] == "texture" and not b.get("coda"):
                    b["kind"] = "ai_extension"
                    b["fallback"] = "texture"
        plan = self.finalize(blocks)
        if abs(plan["total_duration"] - D) > 1e-6:
            # bridges were inserted: shrink/grow flexible textures to hit the target
            plan = self.fit_duration(plan["blocks"], D)
        return plan

    # ------------------------------------------------------- remix ending
    def _finish_remix(self, st, blocks, t, prev) -> dict:
        """Fill with phrases, then end on a real ending passage trimmed to land exactly
        on the requested length (no stretched coda)."""
        D = self.D
        longest = max((P["duration"] for P in self.long_passages.values()), default=60.0)
        reserve = min(90.0, longest * 0.9)
        guard = 0
        while D - t > reserve and guard < 200:
            guard += 1
            pick = self._pick(st, prev, t, max_d=D - t - 15)
            if not pick:
                break
            b, why, sc = pick
            b["why"], b["score"] = why, round(sc, 3)
            self._apply(st, b, t)
            blocks.append(b)
            t += b["duration"]
            prev = b
        R = D - t
        cands = [pid for pid, P in self.long_passages.items() if P["duration"] >= R]
        if not cands:
            cands = [max(self.long_passages, key=lambda k: self.long_passages[k]["duration"])]

        def end_score(pid):
            P = self.long_passages[pid]
            sc = self.compat.pair(prev["last_section_id"], P["sids"][0])["score"] if prev else 0.7
            used = max(st["uses"].get(x, 0) for x in P["sids"])
            return (sc + (0.6 if P["role"] == "ending" or P["ends_decaying"] else 0)
                    + (0.3 if P["theme_id"] == self.main_theme else 0) - 0.2 * used)
        pid = max(cands, key=end_score)
        used = max(st["uses"].get(x, 0) for x in self.long_passages[pid]["sids"])
        end = self._block("original" if used == 0 else "variation", pid, treatment="muffled")
        if end["duration"] > R:  # keep the natural ending, start later in the passage
            end["src_start"] = round(end["src_end"] - R, 3)
            end["duration"] = end["base_duration"] = round(R, 3)
        end["ending"] = True
        end["why"] = {"ending": "the music's own ending, trimmed to fit"}
        blocks.append(end)
        plan = self.finalize(blocks)
        if abs(plan["total_duration"] - D) > 1e-3:
            plan = self.fit_duration(plan["blocks"], D)
        return plan

    def _apply_rates(self, out: list[dict]) -> None:
        """Remix: nudge each new song's tempo (max +-6 %) to the one playing, so beats
        line up through the crossfade; continuations keep the same speed."""
        bpm_now = None
        for i, b in enumerate(out):
            tp = self.tempo.get(b["track_id"], {})
            tech = b.get("transition_in", {}).get("technique")
            rate = 1.0
            if i and tech == "continuous":
                rate = out[i - 1].get("rate", 1.0)
            elif i and b.get("_sync_rate"):
                rate = b["_sync_rate"]
            b["rate"] = round(float(rate), 4)
            base = b.get("base_duration", b["duration"])
            b["duration"] = round(base / rate, 3)
            if tp.get("pulsed") and tp.get("bpm"):
                bpm_now = tp["bpm"] * rate
            b.pop("_sync_rate", None)
        return bpm_now

    def _sync_pair(self, prev: dict, b: dict, pair: dict | None) -> dict | None:
        """Remix: if both songs have a clear beat and their tempi are within 6 % (or an
        octave of it), report them as beat-synchronisable at the matched rate."""
        if not (self.remix and pair):
            return pair
        ta, tb = self.tempo.get(prev["track_id"], {}), self.tempo.get(b["track_id"], {})
        if not (ta.get("pulsed") and tb.get("pulsed") and ta.get("bpm") and tb.get("bpm")):
            return pair
        if pair.get("continuation"):
            return pair
        a_bpm = ta["bpm"] * prev.get("rate", 1.0)
        r = min((a_bpm / (tb["bpm"] * m) for m in (0.5, 1, 2)), key=lambda x: abs(math.log(x)))
        if abs(r - 1) <= MAX_TEMPO_NUDGE:
            b["_sync_rate"] = r
            return {**pair, "beat_sync": True, "tempo_ratio": 1.0,
                    "notes": [f"tempo matched ({tb['bpm']:.0f} → {a_bpm:.0f} BPM, {(r - 1) * 100:+.1f} %)"]
                    + list(pair.get("notes", []))[:2]}
        return pair

    # ---------------------------------------------------------- finalize
    def finalize(self, blocks: list[dict], insert_bridges: bool = True) -> dict:
        """Compute transitions (inserting bridges), processing, timeline, summary."""
        blocks = [b for b in blocks if b["kind"] != "bridge"] if insert_bridges else list(blocks)
        out: list[dict] = []
        for i, b in enumerate(blocks):
            b = dict(b)
            b.pop("_continuation", None)
            if not out:
                b["transition_in"] = {"technique": "fade_in", "duration": 8.0 if not transitions.is_flexible(b) else 14.0,
                                      "description": transitions.TECHNIQUES["fade_in"], "score": None,
                                      "reason": "opening", "notes": [], "category": "dsp"}
                out.append(b)
                continue
            prev = out[-1]
            pair = None
            if prev.get("section_id") and b.get("section_id") and prev["kind"] != "bridge":
                pair = self.compat.pair(prev.get("last_section_id") or prev["section_id"], b["section_id"])
            pair = self._sync_pair(prev, b, pair)
            tr = transitions.choose(prev, b, pair, self.settings, self.tempo.get(prev["track_id"]))
            if tr["technique"] == "atmospheric_bridge" and insert_bridges and not self.remix:
                blen = 26.0 if self.settings["transition_style"] != "atmospheric" else 34.0
                br = {"id": uuid.uuid4().hex[:10], "kind": "bridge", "track_id": prev["track_id"],
                      "section_id": prev["section_id"], "to_section_id": b["section_id"],
                      "to_track_id": b["track_id"], "duration": blen, "energy": round(min(prev["energy"], b["energy"]) * 0.5, 3),
                      "role": "bridge", "theme_id": None,
                      "section_ids": [prev.get("last_section_id") or prev["section_id"]],
                      "src_start": max(prev["src_end"] - 3.0, prev["src_start"]), "src_end": prev["src_end"],
                      "bridge_reason": tr["reason"], "bridge_notes": tr["notes"],
                      "dip": bool(pair and pair["harmonic"] < 0.5)}
                br["transition_in"] = transitions.choose(prev, br, None, self.settings, None)
                out.append(br)
                b["transition_in"] = transitions.choose(br, b, None, self.settings, None)
            else:
                b["transition_in"] = tr
            out.append(b)
        if self.remix:
            self._apply_rates(out)
        last = out[-1]
        fade = (min(last["duration"] * 0.5, 8.0 if last.get("ends_decaying") or self._ends_naturally(last) else 14.0)
                if self.remix else min(last["duration"] * 0.85, max(20.0, 0.12 * self.D / 6)))
        last["transition_out"] = {"technique": "fade_out", "duration": round(fade, 2),
                                  "description": transitions.TECHNIQUES["fade_out"]}
        t = 0.0
        for b in out:
            b["start"] = round(t, 3)
            b["act"] = act_at(self.acts, t + b["duration"] / 2)["name"]
            b["target_energy"] = round(target_energy(self.acts, t + b["duration"] / 2), 3)
            b["processing"] = self.processing(b)
            b["label"], b["description"] = self.describe(b)
            t += b["duration"]
        return {"blocks": out, "total_duration": round(t, 3), "target_duration": self.D,
                "acts": [{"kind": a["kind"], "name": a["name"], "start": round(a["start"], 2),
                          "end": round(a["end"], 2), "energy": a["e"]} for a in self.acts],
                "settings": self.settings, "summary": self.summary(out, t)}

    def _ends_naturally(self, b: dict) -> bool:
        s = self.sections.get(b.get("last_section_id") or b["section_id"]) or {}
        return bool(s.get("ends_decaying"))

    def fit_duration(self, blocks: list[dict], target: float) -> dict:
        if self.remix:
            return self._fit_remix(blocks, target)
        plan = self.finalize(blocks)
        diff = target - plan["total_duration"]
        flex = [b for b in plan["blocks"] if b["kind"] == "texture"]
        if flex and abs(diff) > 0.01:
            tot = sum(b["duration"] for b in flex)
            for b in flex:
                nd = max(20.0, b["duration"] + diff * b["duration"] / tot)
                span = b["src_end"] - b["src_start"]
                b["stretch"] = round(min(16.0, nd / max(1e-3, span)), 2)
                b["duration"] = round(nd, 3)
            plan = self.finalize(plan["blocks"], insert_bridges=False)
            # exact landing on the coda
            rest = target - plan["total_duration"]
            if abs(rest) > 1e-6:
                plan["blocks"][-1]["duration"] = round(plan["blocks"][-1]["duration"] + rest, 3)
                plan = self.finalize(plan["blocks"], insert_bridges=False)
        return plan

    def _fit_remix(self, blocks: list[dict], target: float) -> dict:
        """Remix: hit the length by moving the start of the final passage (its own
        ending is kept); it may reach back into earlier music of the same recording."""
        plan = self.finalize(blocks)
        for _ in range(6):
            diff = target - plan["total_duration"]
            if abs(diff) < 1e-3:
                break
            # adjust the start of the last phrases (latest first), each by at most 30 s
            for b in reversed(plan["blocks"]):
                if abs(diff) < 1e-3:
                    break
                if b["kind"] not in ("original", "variation"):
                    continue
                rate = b.get("rate", 1.0)
                want = float(np.clip(diff * rate, -30.0, 30.0))
                new_base = max(4.0, b["base_duration"] + want)
                new_start = max(0.0, b["src_end"] - new_base)
                got = (b["src_end"] - new_start) - b["base_duration"]
                if abs(got) < 1e-4:
                    continue
                b["src_start"] = round(new_start, 3)
                b["base_duration"] = round(b["src_end"] - new_start, 3)
                b["duration"] = round(b["base_duration"] / rate, 3)
                diff -= got / rate
            plan = self.finalize(plan["blocks"], insert_bridges=False)
        return plan

    # --------------------------------------------------------- processing
    def processing(self, b: dict) -> dict:
        fx = self.settings["effects"]
        I = self.I
        tempo = self.tempo.get(b["track_id"], {})
        dly_t = (0.75 * 60 / tempo["bpm"]) if tempo.get("pulsed") and tempo.get("bpm") else 0.42
        while dly_t < 0.25:
            dly_t *= 2
        p = {"reverb_wet": 0.0, "reverb_decay": I["decay"], "delay_wet": 0.0, "delay_time": round(dly_t, 3),
             "width": 1.0, "lowpass_hz": None, "highpass_hz": None, "bed_db": None, "gain_trim_db": 0.0}
        kind = "texture" if b["kind"] == "ai_extension" else b["kind"]
        if self.remix:
            # keep the songs dry and punchy; colour comes from filters and edits
            if fx.get("reverb"):
                p["reverb_wet"], p["reverb_decay"] = (0.1 if kind == "variation" else 0.05), 2.2
            if fx.get("spatial"):
                p["width"] = 1.05
            if fx.get("textures") and kind in ("original", "variation") and not b.get("full_song") and \
                    act_at(self.acts, b.get("start", 0) + b["duration"] / 2)["kind"] in ("ambient", "nocturne"):
                p["bed_db"] = -24.0  # a faint sustained layer under the breakdown only
            if kind == "variation":
                tr = b.get("treatment", "sweep")
                p["gain_trim_db"] = -1.0
                if tr == "sweep":  # high-pass build that opens into the full sound
                    p["sweep"] = {"type": "highpass", "from_hz": 800, "seconds": round(min(10.0, b["duration"] * 0.45), 1)}
                else:  # muffled (low-passed, "next room") that opens up
                    p["sweep"] = {"type": "lowpass", "from_hz": 1100, "seconds": round(min(10.0, b["duration"] * 0.5), 1)}
            for k in ("reverb_wet", "delay_wet", "width"):
                p[k] = round(float(p[k]), 3)
            return p
        if fx.get("reverb"):
            p["reverb_wet"] = I["tex_reverb"] if kind in ("texture", "bridge") else I["reverb"]
            if b.get("role") == "climax" and kind == "original":
                p["reverb_wet"] *= 0.6  # keep big passages defined
        if fx.get("delay") and kind in ("texture", "variation", "bridge"):
            p["delay_wet"] = I["delay"]
        if fx.get("spatial"):
            p["width"] = I["width"] * (1.1 if kind in ("texture", "bridge") else 1.0)
        if kind in ("texture", "bridge"):
            p["lowpass_hz"] = 7000 if self.settings["intensity"] != "strong" else 5200
            p["highpass_hz"] = 45
        if kind == "variation":
            tr = b.get("treatment", "distant")
            if tr == "distant":
                p["lowpass_hz"], p["reverb_wet"], p["gain_trim_db"] = 4200, p["reverb_wet"] + (0.15 if fx.get("reverb") else 0), -2.5
                p["width"] *= 1.1 if fx.get("spatial") else 1
            elif tr == "intimate":
                p["highpass_hz"], p["lowpass_hz"], p["gain_trim_db"] = 180, 9000, -3.5
                p["reverb_wet"] *= 0.6
            else:  # veiled
                p["lowpass_hz"], p["gain_trim_db"] = 2600, -3.0
                p["delay_wet"] = max(p["delay_wet"], 0.08 if fx.get("delay") else 0)
            if fx.get("textures"):
                p["bed_db"] = -17.0
        if kind == "extended" and fx.get("textures") and self.settings["intensity"] != "subtle":
            p["bed_db"] = -20.0
        for k in ("reverb_wet", "delay_wet", "width"):
            p[k] = round(float(p[k]), 3)
        return p

    # ---------------------------------------------------------- describe
    def _sec_name(self, sid: str) -> str:
        s = self.sections.get(sid) or self.compat.sections.get(sid)
        return f"{fmt_time(s['start'])}–{fmt_time(s['end'])}"

    def describe(self, b: dict) -> tuple[str, str]:
        kind = b["kind"]
        span = f"{fmt_time(b['src_start'])}–{fmt_time(b['src_end'])}"
        th = next((x["name"] for x in self.themes if x["id"] == b.get("theme_id")), None)
        role = b.get("role") or ""
        if b.get("full_song"):
            rate = b.get("rate", 1.0)
            nudge = f" · tempo {(rate - 1) * 100:+.1f} %" if abs(rate - 1) > 0.002 else ""
            whole = f"{fmt_time(b['song_start'])}–{fmt_time(b['song_end'])}"
            return ("Full song" if b.get("round", 1) == 1 else "Full song (again)",
                    f"The whole song ({whole}), mixed in and out{nudge}")
        if kind == "original":
            return ("Original passage", f"Original {role} {span}" + (f" · {th}" if th else ""))
        if kind == "extended":
            lp = b["loop"]
            return ("Extended passage", f"{span}, seamlessly extended by repeating "
                    f"{fmt_time(lp['a'])}–{fmt_time(lp['b'])} once (DSP edit, no new material)"
                    + (f" · {th}" if th else ""))
        rate = b.get("rate", 1.0)
        nudge = f" · tempo {(rate - 1) * 100:+.1f} %" if abs(rate - 1) > 0.002 else ""
        if self.remix and kind == "original":
            return ("Song phrase" if not b.get("ending") else "Ending",
                    f"{span} as recorded{nudge}" + (f" · {th}" if th else ""))
        if self.remix and kind == "extended":
            lp = b["loop"]
            return ("Loop", f"{span} with {fmt_time(lp['a'])}–{fmt_time(lp['b'])} looped once{nudge}"
                    + (f" · {th}" if th else ""))
        if self.remix and kind == "variation":
            how = {"sweep": "high-pass filter build that opens up", "muffled": "muffled low-pass that opens up"}
            return ("Remixed reprise", f"{span} again with a {how.get(b.get('treatment'), 'filter')}{nudge}"
                    + (f" · {th}" if th else ""))
        if kind == "variation":
            return ("Varied reprise", f"Reprise of {span} with a '{b.get('treatment')}' treatment "
                    f"(filtering, space, layering — DSP, not new composition)" + (f" · {th}" if th else ""))
        if kind == "texture":
            if b.get("coda"):
                return ("Coda", f"Final dissolve: {span} time-stretched ×{b['stretch']} into a sustained "
                        f"texture that fades to silence (DSP)")
            return ("Ambient texture", f"Sustained texture from {span}, time-stretched ×{b['stretch']} "
                    f"(PaulStretch DSP — keeps the harmony and timbre, dissolves rhythm)")
        if kind == "bridge":
            return ("Atmospheric bridge", f"Harmonic bridge from the end of {span} into "
                    f"{self._sec_name(b['to_section_id'])} ({b.get('bridge_reason')}) — DSP")
        if kind == "ai_extension":
            return ("AI extension", f"AI-generated continuation conditioned on {span}")
        return (kind, span)

    # ------------------------------------------------------------ summary
    def summary(self, blocks: list[dict], total: float) -> dict:
        by_kind: dict[str, float] = {}
        by_track: dict[str, float] = {}
        techniques: dict[str, int] = {}
        for b in blocks:
            by_kind[b["kind"]] = by_kind.get(b["kind"], 0) + b["duration"]
            by_track[b["track_id"]] = by_track.get(b["track_id"], 0) + b["duration"]
            tech = b.get("transition_in", {}).get("technique")
            if tech:
                techniques[tech] = techniques.get(tech, 0) + 1
        appearances = []
        for b in blocks:
            if b.get("theme_id") and b["kind"] in ("original", "extended", "variation"):
                th = next((x for x in self.themes if x["id"] == b["theme_id"]), None)
                appearances.append({"theme_id": b["theme_id"], "theme": th["name"] if th else b["theme_id"],
                                    "time": b["start"], "block_id": b["id"], "kind": b["kind"],
                                    "track_id": b["track_id"]})
        scores = [b["transition_in"]["score"] for b in blocks
                  if b.get("transition_in", {}).get("score") is not None
                  and b["transition_in"]["technique"] != "continuous"]
        warnings = []
        ratio = total / max(1.0, self.source_seconds)
        if ratio > 4:
            warnings.append(
                f"The included recordings contain {fmt_time(self.source_seconds)} of music for a "
                f"{fmt_time(total)} composition (×{ratio:.1f}). "
                + ("Every song plays once per round, so they come back many times; "
                   if self.settings.get("full_songs") else
                   "Phrases will come back fairly often (as remixed reprises and loops); "
                   if self.remix else "Much of the length comes from time-stretched textures and varied reprises; ")
                + "more source material gives more variety.")
        orig_share = (by_kind.get("original", 0) + by_kind.get("extended", 0)) / max(1, total)
        unused = [a["track_id"] for a in self.analyses if a["track_id"] not in by_track]
        if unused:
            warnings.append("Not used because nothing fitted musically: " + ", ".join(unused))
        repeats = {}
        for b in blocks:
            if b["kind"] in ("original", "extended", "variation"):
                repeats[b["section_id"]] = repeats.get(b["section_id"], 0) + 1
        return {
            "minutes_by_kind": {k: round(v / 60, 2) for k, v in by_kind.items()},
            "minutes_by_track": {k: round(v / 60, 2) for k, v in by_track.items()},
            "original_share": round(orig_share, 3),
            "transitions": techniques,
            "mean_transition_score": round(float(np.mean(scores)), 3) if scores else None,
            "min_transition_score": round(float(np.min(scores)), 3) if scores else None,
            "theme_appearances": appearances,
            "max_section_repeats": max(repeats.values()) if repeats else 0,
            "block_count": len(blocks),
            "warnings": warnings,
            "source_seconds": round(self.source_seconds, 1),
        }


def rebuild(plan_blocks: list[dict], analyses: list[dict], project_info: dict, settings: dict,
            track_order: list[str] | None = None, fit: bool = False) -> dict:
    """Recompute a user-edited plan: validate blocks, refresh durations for changed
    sections, re-select transitions/bridges, recompute the timeline."""
    pl = Planner(analyses, project_info, {**settings, "excluded_tracks": []}, track_order)
    pl.sections = {s["id"]: s for a in analyses for s in a["sections"]}
    if pl.settings.get("full_songs"):
        # full songs: the user's order (moves / removals) is kept; songs stay whole
        known = {a["track_id"] for a in analyses}
        seen: set[str] = set()
        rnd = 1
        songs = []
        for b in plan_blocks:
            tid = b.get("track_id")
            if b.get("kind") == "bridge" or tid not in known:
                continue
            if tid in seen:
                rnd, seen = rnd + 1, set()
            seen.add(tid)
            songs.append(pl._song_block(tid, rnd, b.get("song_start"), b.get("song_end")))
            songs[-1]["id"] = b.get("id") or songs[-1]["id"]
        if not songs:
            raise ValueError("The plan is empty.")
        return pl._finish_full_songs(songs)
    clean = []
    for b in plan_blocks:
        if b.get("kind") == "bridge":
            continue
        sid = b.get("section_id")
        if sid not in pl.sections:
            continue
        kind = b.get("kind", "original")
        if kind not in ("original", "extended", "variation", "texture", "ai_extension"):
            kind = "original"
        key = (b.get("passage_id") if kind in ("original", "variation")
               and (b.get("passage_id") in pl.passages or b.get("passage_id") in pl.long_passages) else sid)
        if kind == "extended" and not (pl.sections[sid].get("loop") or {}).get("usable"):
            kind = "original"
        nb = pl._block(kind, key, b.get("duration") if kind in ("texture", "ai_extension") else None,
                       treatment=b.get("treatment", "distant"))
        nb["id"] = b.get("id") or nb["id"]
        if b.get("coda"):
            nb["coda"] = True
            nb["theme_id"] = None
        if b.get("ending"):
            nb["ending"] = True
        # user trim of an original passage (kept inside the passage, >= 4 s; a remix
        # ending may reach back into the same recording)
        if kind in ("original", "variation") and b.get("src_start") is not None and b.get("src_end") is not None:
            lo, hi = (0.0 if b.get("ending") else nb["src_start"]), nb["src_end"]
            a0 = float(np.clip(b["src_start"], lo, hi - 4))
            a1 = float(np.clip(b["src_end"], a0 + 4, hi))
            nb["src_start"], nb["src_end"] = round(a0, 3), round(a1, 3)
            nb["duration"] = nb["base_duration"] = round(a1 - a0, 3)
        clean.append(nb)
    if not clean:
        raise ValueError("The plan is empty.")
    if fit:
        return pl.fit_duration(clean, pl.D)
    return pl.finalize(clean)


__all__ = ["Planner", "rebuild", "merge_settings", "DEFAULT_SETTINGS", "arc_for", "math"]
