from composer import analysis as A
from composer.compat import Compat


def test_keys_match_ground_truth(analysed, truth):
    analyses, _, _ = analysed
    hits = sum(a["key"]["label"] == truth[a["file"]]["key"] for a in analyses)
    assert hits >= 6, [(a["file"], a["key"]["label"]) for a in analyses]


def test_tempo_on_pulsed_cue_and_honest_on_free_time(analysed, truth):
    analyses, _, _ = analysed
    by = {a["file"]: a for a in analyses}
    wilds = by["02 Into the Wilds.mp3"]["tempo"]
    assert wilds["pulsed"] and abs(wilds["bpm"] - 112) < 4
    for a in analyses:
        t = a["tempo"]
        if t["pulsed"]:  # a reported tempo must be the truth or an octave of it
            true = truth[a["file"]]["bpm"]
            assert min(abs(t["bpm"] - true * m) / (true * m) for m in (0.5, 1, 2)) < 0.06, (a["file"], t)


def test_sections_tile_each_recording(analysed):
    analyses, info, _ = analysed
    for a in analyses:
        ss = a["sections"]
        assert ss[0]["start"] == 0 and abs(ss[-1]["end"] - a["duration"]) < 0.05
        for x, y in zip(ss, ss[1:]):
            assert abs(x["end"] - y["start"]) < 1e-6
        for s in ss:
            assert s["id"] in info["sections"]
            assert info["sections"][s["id"]]["role"] in ("intro", "theme", "development", "climax", "atmospheric", "ending")
            assert 0 <= info["sections"][s["id"]]["energy"] <= 1


def test_recurring_theme_spans_recordings(analysed):
    _, info, _ = analysed
    assert info["themes"], "expected at least one recurring theme"
    assert len(info["themes"][0]["tracks"]) >= 2


def test_compatibility_scores_are_bounded_and_explained(analysed):
    analyses, info, _ = analysed
    c = Compat(analyses, info)
    m = c.track_matrix()
    for row in m["matrix"]:
        for cell in row:
            assert 0 <= cell["score"] <= 1
    ids = [s["id"] for a in analyses for s in a["sections"]]
    p = c.pair(ids[0], ids[-1])
    assert p["notes"] and {"harmonic", "rhythmic", "timbral", "atmospheric"} <= set(p)


def test_key_distance():
    k = lambda t, m: {"tonic": t, "mode": m, "label": "x"}  # noqa: E731
    assert A.key_distance(k(2, "minor"), k(5, "major")) == 0  # relative
    assert A.key_distance(k(0, "major"), k(7, "major")) == 1
    assert A.key_distance(k(0, "major"), k(6, "major")) == 6
