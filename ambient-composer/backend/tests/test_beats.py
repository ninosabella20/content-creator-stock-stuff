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
    assert "Instrumental lo-fi, hip hop beat" in cap and "74 BPM" in cap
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
