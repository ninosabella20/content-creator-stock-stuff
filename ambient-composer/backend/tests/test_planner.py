import pytest

from composer import planner


@pytest.mark.parametrize("mode", ["remix", "ambient"])
@pytest.mark.parametrize("minutes", [15, 30, 45, 60, 90, 120])
def test_every_duration_is_exact_and_well_formed(analysed, minutes, mode):
    analyses, info, _ = analysed
    plan = planner.Planner(analyses, info, {"duration_min": minutes, "mode": mode}).build()
    assert abs(plan["total_duration"] - minutes * 60) < 1e-3
    blocks = plan["blocks"]
    t = 0.0
    for a, b in zip(blocks, blocks[1:]):
        assert a["section_id"] != b["section_id"] or b["kind"] in ("bridge", "texture") or a["kind"] in ("bridge", "texture")
    for b in blocks:
        assert abs(b["start"] - t) < 1e-3 and b["duration"] > 0
        t += b["duration"]
        assert b["transition_in"]["technique"]
    assert blocks[0]["transition_in"]["technique"] == "fade_in"
    assert blocks[-1]["transition_out"]["technique"] == "fade_out"
    # longer pieces have more arc acts, not just more of the same
    assert len(plan["acts"]) == {15: 4, 30: 5, 45: 6, 60: 6, 90: 9, 120: 9}[minutes]


def test_themes_return_and_repeats_are_limited(analysed):
    analyses, info, _ = analysed
    plan = planner.Planner(analyses, info, {"duration_min": 60, "mode": "ambient"}).build()
    s = plan["summary"]
    if info["themes"]:
        times = [a["time"] for a in s["theme_appearances"]]
        assert min(times) < 20 * 60 and max(times) > 35 * 60  # introduced early, returns late
    # no original passage played twice within 3 minutes
    last = {}
    for b in plan["blocks"]:
        if b["kind"] in ("original", "extended"):
            for sid in b.get("section_ids", [b["section_id"]]):
                if sid in last:
                    assert b["start"] - last[sid] > 180, sid
                last[sid] = b["start"]


def test_transition_lengths_vary(analysed):
    analyses, info, _ = analysed
    plan = planner.Planner(analyses, info, {"duration_min": 30, "mode": "ambient"}).build()
    lens = {round(b["transition_in"]["duration"], 1) for b in plan["blocks"][1:]
            if b["transition_in"]["technique"] != "continuous"}
    techs = {b["transition_in"]["technique"] for b in plan["blocks"]}
    assert len(lens) >= 3 and len(techs) >= 3


def test_excluded_track_not_used(analysed):
    analyses, info, _ = analysed
    ex = analyses[0]["track_id"]
    plan = planner.Planner(analyses, info, {"duration_min": 30, "excluded_tracks": [ex]}).build()
    assert all(b["track_id"] != ex for b in plan["blocks"])


def test_settings_change_the_material_mix(analysed):
    analyses, info, _ = analysed
    soft = planner.Planner(analyses, info, {"duration_min": 30, "mode": "ambient", "intensity": "subtle", "melodic_preservation": "high"}).build()
    strong = planner.Planner(analyses, info, {"duration_min": 30, "mode": "ambient", "intensity": "strong", "melodic_preservation": "low"}).build()
    assert soft["summary"]["original_share"] > strong["summary"]["original_share"]


@pytest.mark.parametrize("mode", ["remix", "ambient"])
def test_rebuild_after_edit(analysed, mode):
    analyses, info, _ = analysed
    s = {"duration_min": 30, "mode": mode}
    plan = planner.Planner(analyses, info, s).build()
    blocks = [b for b in plan["blocks"] if b["kind"] != "bridge"]
    blocks.insert(1, blocks.pop(4))  # move
    blocks.pop(6)  # remove
    if mode == "ambient":
        blocks[2] = {**blocks[2], "kind": "texture", "duration": 90}
    else:
        blocks[2] = {**blocks[2], "kind": "variation"}
    p2 = planner.rebuild(blocks, analyses, info, plan["settings"], fit=True)
    assert abs(p2["total_duration"] - 1800) < 1e-3
    for b in p2["blocks"][1:]:
        assert b["transition_in"]["technique"]


def test_remix_uses_only_real_song_audio(analysed):
    """Remix mode: no stretched textures/bridges, short phrases, DJ-style transitions,
    tempo nudges within +-6 %, theme hooks come back."""
    analyses, info, _ = analysed
    plan = planner.Planner(analyses, info, {"duration_min": 30}).build()  # remix is the default
    assert plan["settings"]["mode"] == "remix"
    kinds = {b["kind"] for b in plan["blocks"]}
    assert kinds <= {"original", "variation", "extended"}, kinds
    techs = {b["transition_in"]["technique"] for b in plan["blocks"]}
    assert not techs & {"atmospheric_bridge", "atmospheric_blend", "reverb_tail"}
    assert len(techs - {"fade_in", "continuous"}) >= 3
    for b in plan["blocks"]:
        assert 0.94 <= b.get("rate", 1.0) <= 1.06
        if b["kind"] in ("original", "variation") and not b.get("ending"):
            assert b["base_duration"] <= 50
    assert plan["blocks"][-1].get("ending")
    used = {b["track_id"] for b in plan["blocks"]}
    assert len(used) >= 6
