"""Transition selection: picks a technique and length for every junction from the
measured compatibility of the two passages (never one fixed crossfade).

Timeline model: each block has a nominal span [start, start + duration). A
transition of length L is centred on the junction: the outgoing block plays
L/2 beyond its nominal end (post-roll from its own recording where available)
and the incoming block starts L/2 early (pre-roll), so the incoming section
reaches full level right where it musically begins.
"""
from __future__ import annotations

TECHNIQUES = {
    "continuous": "Original continuation — the recording simply carries on (no edit audible).",
    "beat_aligned_crossfade": "Beat-aligned equal-power crossfade over whole bars.",
    "equal_power_crossfade": "Equal-power crossfade, length chosen from the material.",
    "phrase_handoff": "Short handoff at a phrase end so two melodies never overlap for long.",
    "reverb_tail": "Outgoing passage dissolves into a reverb tail; next passage enters beneath it.",
    "atmospheric_blend": "Long blend through sustained, slowly evolving texture.",
    "filtered_blend": "Gradual instrumental blending: outgoing darkens (low-pass) while the "
                      "incoming opens up from a high-pass, so the two occupy different registers.",
    "atmospheric_bridge": "Incompatible passages: a harmonic bridge (time-stretched tail of the "
                          "outgoing passage morphing into the opening colour of the next) is inserted.",
    "echo_out": "Echo out: the last beat repeats and fades while the next song drops in on the beat.",
    "fade_in": "Fade in from silence.",
    "fade_out": "Final fade to silence.",
}

STYLE_SHIFT = {"smooth": 0.0, "atmospheric": 0.1, "blend": 0.04}
STYLE_LEN = {"smooth": 1.0, "atmospheric": 1.4, "blend": 1.5}


def is_flexible(block: dict) -> bool:
    return block["kind"] in ("texture", "bridge", "ai_extension")


def choose(prev: dict, nxt: dict, pair: dict | None, settings: dict, tempo_prev: dict | None) -> dict:
    """Return the transition dict stored on ``nxt['transition_in']``."""
    style = settings.get("transition_style", "smooth")
    shift = STYLE_SHIFT.get(style, 0.0)
    lenf = STYLE_LEN.get(style, 1.0)
    reverb_on = settings.get("effects", {}).get("reverb", True)
    score = pair["score"] if pair else 0.7
    notes = list(pair.get("notes", [])) if pair else []
    max_len = 0.8 * min(prev["duration"], nxt["duration"])

    def out(tech, length, reason):
        length = float(max(0.0, min(length, max_len)))
        return {"technique": tech, "duration": round(length, 2), "score": round(score, 3),
                "reason": reason, "notes": notes, "description": TECHNIQUES[tech],
                "category": "dsp"}

    if settings.get("mode", "remix") == "remix":
        return _choose_remix(prev, nxt, pair, settings, tempo_prev, out, score, notes, style)

    # 1. contiguous audio in the same recording
    if (prev.get("section_id") and nxt.get("section_id") and pair and pair.get("continuation")
            and prev["kind"] in ("original", "extended") and nxt["kind"] == "original"
            and abs(prev.get("src_end", -1) - nxt.get("src_start", -2)) < 0.05):
        return out("continuous", 0.0, "next section of the same recording")

    # 2. anything involving a flexible texture/bridge blends slowly
    if is_flexible(prev) or is_flexible(nxt):
        base = 14 if settings.get("intensity") == "strong" else 10
        return out("atmospheric_blend", base * lenf, "sustained texture on one side")

    energy_step = pair.get("energy_step", 0) if pair else 0
    harmonic = pair.get("harmonic", 0.7) if pair else 0.7
    clash = pair.get("melody_clash", False) if pair else False

    tail_db = pair.get("tail_db", -20) if pair else -20
    head_db = pair.get("head_db", -20) if pair else -20
    step_db = pair.get("loudness_step_db", 0) if pair else 0
    # 2b. a natural fade-out meeting a start from silence would leave a hole: bridge it
    if tail_db < -42 and head_db < -42:
        return out("atmospheric_bridge", 10 * lenf, "both passages fade to near-silence at the junction")

    # 3. incompatible -> bridge (planner inserts the bridge block)
    if score < 0.45 + shift or harmonic < 0.42:
        return out("atmospheric_bridge", 8 * lenf,
                   "low compatibility" if score < 0.45 + shift else "harmonic clash")

    # 4. beat-synchronisable and compatible
    if pair and pair.get("beat_sync") and score >= 0.7 + shift and tempo_prev and tempo_prev.get("bpm"):
        beat = 60.0 / tempo_prev["bpm"]
        ratio = pair.get("tempo_ratio") or 1.0
        drift = abs(1 - min((ratio, ratio * 2, ratio / 2), key=lambda r: abs(1 - r)))
        bars = 4 if drift < 0.005 else 2
        if drift > 0 and bars * 4 * beat * drift > beat / 8:
            bars = 1
        if style == "blend":
            return out("filtered_blend", bars * 4 * beat, "compatible tempo; register-separated blend")
        return out("beat_aligned_crossfade", bars * 4 * beat, f"tempi compatible ({bars} bars)")

    # 4b. very different levels at the junction: a long swell, never a quick handover
    if abs(step_db) > 9:
        return out("equal_power_crossfade", 14 * lenf, f"large level change ({step_db:+.0f} dB): long swell")

    # 5. two melodies meeting: keep the overlap short
    if clash and style != "blend":
        return out("phrase_handoff", 3.5, "melodies on both sides")

    # 6. moderate compatibility: reverb tail
    if score < 0.6 + shift and reverb_on:
        return out("reverb_tail", 7 * lenf, "moderate compatibility")

    length = 6 + 6 * max(0.0, score - 0.6) / 0.4
    if energy_step < -0.25:
        length *= 1.4  # dropping in energy: longer decrescendo
    elif energy_step > 0.3:
        length *= 1.25  # swelling up: let the new passage grow in
    if style == "blend":
        return out("filtered_blend", length * lenf, "compatible passages, register-separated blend")
    return out("equal_power_crossfade", length * lenf, "compatible passages")


def _choose_remix(prev, nxt, pair, settings, tempo_prev, out, score, notes, style):
    """DJ-style handovers between real song phrases: short, on the beat, never drones."""
    lenf = {"smooth": 1.0, "atmospheric": 1.3, "blend": 1.2}.get(style, 1.0)
    if (pair and pair.get("continuation") and prev["kind"] in ("original", "extended")
            and nxt["kind"] == "original" and abs(prev.get("src_end", -1) - nxt.get("src_start", -2)) < 0.05):
        return out("continuous", 0.0, "next phrase of the same song")
    clash = bool(pair and pair.get("melody_clash"))
    step_db = pair.get("loudness_step_db", 0) if pair else 0
    if pair and pair.get("beat_sync") and score >= 0.5 and tempo_prev and tempo_prev.get("bpm"):
        bar = 4 * 60.0 / tempo_prev["bpm"]
        bars = 2 if clash else (8 if score >= 0.75 else 4)
        while bars > 1 and bars * bar > 16:
            bars //= 2
        if style == "blend":
            return out("filtered_blend", bars * bar, f"beat-matched, {bars}-bar filter blend")
        return out("beat_aligned_crossfade", bars * bar, f"beat-matched mix over {bars} bars")
    if abs(step_db) > 8 or abs(pair.get("energy_step", 0) if pair else 0) > 0.3:
        return out("filtered_blend", 6 * lenf, "big change in level/energy: filter blend")
    if score >= 0.6:
        if clash:
            return out("phrase_handoff", 1.5 * lenf, "melodies on both sides: quick handoff at the phrase")
        return out("equal_power_crossfade", (3 + 3 * (score - 0.6) / 0.4) * lenf, "compatible phrases")
    if score >= 0.45 or style == "blend":
        return out("filtered_blend", 5 * lenf, "filter sweep between songs that differ")
    return out("echo_out", 4.0 * lenf, "songs clash: echo out, next one drops in")
