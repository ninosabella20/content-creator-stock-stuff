"""Beat Maker flow with a simulated Kaggle session (no network, no GPU): run list, Run all, regenerate."""
import json
import time

from composer import beats, kaggle_live


def test_caption_and_feedback(data_dir):
    b = beats.create("Night drive")
    beats.set_spec(b["id"], {"genres": ["Lo-fi", "Hip hop"], "moods": ["Chill"], "bpm": 84,
                             "instruments": "Rhodes, vinyl crackle", "description": "late night, rain"})
    d = beats.apply_feedback(b["id"], "less reverb", ["Slower", "More bass"], None)
    assert d["spec"]["bpm"] == 74
    cap = beats.build_caption(d["spec"], d["feedback"])
    # tag style: genres, their instruments and production, the mood and the user's own words; the tempo goes
    # to the model as its own setting, not as text
    assert cap.startswith("instrumental, lo-fi, hip hop, dusty drums") and "chill" in cap and "Rhodes" in cap
    assert "BPM" not in cap and "No vocals" not in cap
    assert "deeper bass" in cap and "less reverb" in cap and len(cap) <= 512


def _wait_done(c, bid, n_versions, timeout=30):
    t = time.time()
    while time.time() - t < timeout:
        v = c.get(f"/api/beats/{bid}").json()
        if len(v["versions"]) >= n_versions and v.get("job", {}).get("status") in ("done", "error"):
            return v
        if v.get("job", {}).get("status") == "error":
            raise AssertionError(v["job"])
        time.sleep(0.05)
    raise AssertionError(f"no result: {v.get('job')}")


def test_run_list_then_run_all_then_regenerate(live):
    from fastapi.testclient import TestClient
    from composer.api import app
    c = TestClient(app)
    a = c.post("/api/beats", json={"name": "Test beat"}).json()["id"]
    b = c.post("/api/beats", json={"name": "Second"}).json()["id"]
    c.patch(f"/api/beats/{a}", json={"genres": ["Trap"], "moods": ["Dark"], "variations": 2, "duration": 180})
    c.patch(f"/api/beats/{b}", json={"genres": ["House"], "variations": 1, "duration": 240})

    # no session yet: Generate puts the beat on the run list instead of waiting in a queue
    v = c.post(f"/api/beats/{a}/generate").json()
    assert v["in_run_list"] and not v["live_active"] and "job" not in v and live.pushed is None
    c.post(f"/api/run-list/{b}")
    c.post(f"/api/run-list/{b}")  # adding twice keeps one entry
    rl = c.get("/api/run-list").json()
    assert [i["name"] for i in rl["items"]] == ["Test beat", "Second"] and rl["minutes"] > 0

    # one click: session started, both builds sent in a single upload, run back to back in order
    r = c.post("/api/run-list/run").json()
    assert r["started_now"] and r["sent"] == 2 and r["active"] and live.pushed is not None
    assert live.versions["tester/music-studio-jobs"] == 2  # created empty + one upload with both builds
    assert c.get("/api/run-list").json()["items"] == []
    va, vb = _wait_done(c, a, 2), _wait_done(c, b, 1)
    assert [x["number"] for x in va["versions"]] == [1, 2] and va["versions"][0]["bpm"] == 92
    order = [j["caption"] for j in live.notebook.ran]
    assert "trap" in order[0].lower() and "house" in order[1].lower()
    # downloaded builds are taken off the session's list, so the notebook deletes their files
    assert live.jobs()["jobs"] == []
    live.notebook.step()
    assert not [f for f in live.datasets["tester/music-studio-results"] if "__" in f]

    vid = va["versions"][1]["id"]
    for name, magic in (("beat.mp3", b"ID3"), ("beat.wav", b"RIFF"), ("beat.flac", b"fLaC"), ("preview.mp3", None)):
        f = c.get(f"/api/beats/{a}/versions/{vid}/{name}")
        assert f.status_code == 200 and (magic is None or f.content[:4].startswith(magic)), name

    # with the session up, feedback + regenerate goes straight to it
    c.patch(f"/api/beats/{a}/versions/{vid}", json={"liked": True})
    v = c.post(f"/api/beats/{a}/feedback", json={"text": "more cowbell", "chips": ["Faster"], "version": vid,
                                                 "regenerate": True}).json()
    assert not v["in_run_list"]
    v = _wait_done(c, a, 4)
    last = live.notebook.ran[-1]
    assert "more cowbell" in last["caption"] and last["bpm"] is not None

    pid = c.post(f"/api/beats/{a}/versions/{vid}/to-remix", json={}).json()["project_id"]
    assert c.get(f"/api/projects/{pid}").json()["tracks"][0]["filename"].startswith("Test beat v2")
    assert len(c.delete(f"/api/beats/{a}/versions/{vid}").json()["versions"]) == 3


def test_generate_needs_settings_and_run_list_limits(data_dir):
    from fastapi.testclient import TestClient
    from composer.api import app
    c = TestClient(app)
    bid = c.post("/api/beats", json={"name": "x"}).json()["id"]
    r = c.post(f"/api/beats/{bid}/generate")
    assert r.status_code == 409 and "Settings" in r.json()["detail"]
    beats.save_kaggle("tester", "test-token")
    ids = [beats.create(f"b{i}")["id"] for i in range(beats.MAX_RUN_LIST + 1)]
    for i in ids[:-1]:
        beats.run_list_add(i)
    r = c.post(f"/api/run-list/{ids[-1]}")
    assert r.status_code == 409 and "holds" in r.json()["detail"]
    beats.delete(ids[0])  # deleted beats drop off the list
    assert len(beats.run_list_view()["items"]) == beats.MAX_RUN_LIST - 1
    assert len(c.delete(f"/api/run-list/{ids[1]}").json()["items"]) == beats.MAX_RUN_LIST - 2


def test_cancel_before_it_starts_means_it_never_runs(live, monkeypatch):
    from composer import jobs
    import pytest
    beats.live_start()
    b = beats.create("x")
    live.notebook.setup = 10**6  # the Kaggle tab is still installing

    calls = {"n": 0}
    step = live.notebook.step

    def sleep(s):
        calls["n"] += 1
        step(s)
        if calls["n"] == 2:
            assert len(live.jobs()["jobs"]) == 1
            beats.request_cancel(b["id"])
    monkeypatch.setattr(beats, "_sleep", sleep)
    with pytest.raises(jobs.JobError, match=r"^Cancelled\.$"):
        beats._live_generate_job(lambda p, m: None, b["id"])
    assert live.jobs()["jobs"] == [] and not live.notebook.ran


def test_slow_queue_is_fine_while_builds_keep_finishing(live, monkeypatch):
    """The give-up timer only runs while the session shows no progress at all."""
    from composer import jobs
    import pytest
    beats.live_start()
    clock = {"t": 0.0}
    monkeypatch.setattr(beats, "_now", lambda: clock["t"])
    b = beats.create("x")
    beats.set_spec(b["id"], {"variations": 1, "duration": 180})
    ahead = [{"job_id": f"other{i}", "caption": "x", "duration": 180, "variations": 1} for i in range(3)]
    kaggle_live.enqueue_many(beats.kaggle, *beats._kaggle_env(), [(j, None) for j in ahead])
    step = live.notebook.step

    def slow(s):  # 30 minutes per build ahead of ours
        clock["t"] += 30 * 60
        step(s)
    monkeypatch.setattr(beats, "_sleep", slow)
    out = beats._live_generate_job(lambda p, m: None, b["id"])
    assert len(out["versions"]) == 1 and clock["t"] >= 90 * 60

    live.notebook.setup = 10**6  # now the tab stops answering: give up after 40 min without progress
    with pytest.raises(jobs.JobError, match="No progress"):
        beats._live_generate_job(lambda p, m: None, b["id"])


def test_song_form_gives_sections_that_fit_the_genre_and_length():
    """The lyrics field carries the song's sections as tags (how Suno and ACE-Step steer an instrumental)."""
    import re
    trap = beats.song_form({"genres": ["Trap"], "duration": 180})
    names = re.findall(r"\[(.+?) - ", trap)
    # a real song: the hook comes back, verses differ, a bridge, an intro and an outro
    assert names[0] == "Intro" and names[-1] == "Outro" and names.count("Hook") >= 3 and "Bridge" in names
    assert "Verse 1" in names and "Verse 2" in names
    assert "bell melody hook" in trap  # the genre's own hook instrument by default
    band = re.findall(r"\[(.+?) - ", beats.song_form({"genres": ["Alt rock"], "duration": 210}))
    assert band.index("Verse 1") < band.index("Pre-Chorus") < band.index("Chorus") < band.index("Bridge") < band.index("Final Chorus")
    club = beats.song_form({"genres": ["House"], "duration": 180}, hook="vocal chop")
    assert "[Drop - vocal chop hook, full energy]" in club and "[Build" in club
    long_ = beats.song_form({"genres": ["House"], "duration": 420})
    assert long_.count("[Drop") > club.count("[Drop")
    lt = re.findall(r"\[(.+?) - ", beats.song_form({"genres": ["Trap"], "duration": 420}))
    assert lt.count("Verse 3") == 1 and lt.count("Verse 1") == 1  # numbered in order
    # an arrangement changes the matching sections (every verse), and "Hook+" only the last hook
    arr = next(a for a in beats.ARRANGEMENTS if "Hook+" in a["tags"])
    t = beats.song_form({"genres": ["Trap"], "duration": 180}, arr, "piano")
    assert t.startswith("[Intro - full beat, piano]") and t.count("big return") == 1
    assert t.split("\n\n")[-2] == "[Hook - piano hook, big return]"
    arr = next(a for a in beats.ARRANGEMENTS if a["tags"].get("Verse") == "minimal, heavy bass")
    t = beats.song_form({"genres": ["Trap"], "duration": 180}, arr)
    assert "[Verse 1 - minimal, heavy bass]" in t and "[Verse 2 - minimal, heavy bass]" in t


def test_takes_setting_and_job(data_dir):
    b = beats.create("Takes")
    assert beats.load(b["id"])["spec"]["takes"] == 2
    beats.set_spec(b["id"], {"takes": 9, "genres": ["Drill"]})
    assert beats.load(b["id"])["spec"]["takes"] == 3
    job, _ = beats._prepare_job(b["id"])
    assert job["takes"] == 3 and all(it["lyrics"].startswith("[Intro") for it in job["plan"])


def test_versions_get_different_directions():
    """A batch isn't the same prompt N times: each version has its own arrangement and creativity;
    a reference guides every other version, not all of them."""
    import random
    p = beats._variation_plan(4, True, random.Random(1))
    assert len({x["hint"] for x in p}) == 4 and len({x["lm_temperature"] for x in p}) == 4
    assert [x["use_ref"] for x in p] == [True, False, True, False]
    assert beats._variation_plan(1, True)[0]["use_ref"]
    assert not any(x["use_ref"] for x in beats._variation_plan(3, False))
    # a regenerate draws new directions
    assert {x["hint"] for x in beats._variation_plan(2, False, random.Random(2))} != \
        {x["hint"] for x in beats._variation_plan(2, False, random.Random(3))}
