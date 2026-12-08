"""Live Kaggle session flow with a simulated Kaggle (datasets in memory) and notebook."""
import ast
import json
import re
import shutil
import time
from pathlib import Path

import numpy as np

from composer import audio_io, beats, kaggle_live
from conftest import FakeKaggleLive


def test_worker_notebook_is_valid():
    nb = kaggle_live.notebook_json("tester")
    code = "".join(nb["cells"][1]["source"])
    ast.parse(code)
    server = re.search(r'SERVER = r"""(.*?)"""', code, re.S).group(1)
    ast.parse(server)
    assert 'JOBS = f"{USER}/music-studio-jobs"' in code and "KAGGLE_API_TOKEN" in code
    assert kaggle_live.notebook_url("tester") == "https://www.kaggle.com/code/tester/music-studio-live/edit"


def test_live_session_generates_through_the_kaggle_tab(data_dir, monkeypatch):
    from composer import jobs
    fake = FakeKaggleLive()
    monkeypatch.setattr(beats, "kaggle", fake)
    beats.save_kaggle("tester", "test-token")
    st = beats.live_start()
    assert st["active"] and st["url"].endswith("/music-studio-live/edit")
    assert set(fake.datasets) == {"tester/music-studio-jobs", "tester/music-studio-results"}
    sid = json.loads(fake.datasets["tester/music-studio-jobs"]["jobs.json"])["session"]
    assert fake.pushed["cells"][1]["cell_type"] == "code"

    b = beats.create("live")
    beats.set_spec(b["id"], {"variations": 2, "duration": 180})
    calls = {"n": 0}

    def notebook_step(seconds):
        """Each poll: the simulated notebook reads jobs.json and answers."""
        calls["n"] += 1
        jobsj = json.loads(fake.datasets["tester/music-studio-jobs"]["jobs.json"])
        status = {"session": sid, "stage": "installing the music model", "ready": False, "done": []}
        if calls["n"] >= 2 and jobsj["jobs"]:
            j = jobsj["jobs"][0]
            t = np.arange(audio_io.SR * 3) / audio_io.SR
            files = {}
            res = {"ok": True, "job_id": j["job_id"], "beats": []}
            tmp = data_dir / "nb"
            tmp.mkdir(exist_ok=True)
            for i in range(j["variations"]):
                x = (0.2 * np.sin(2 * np.pi * 220 * (i + 1) * t)).astype(np.float32)
                p = tmp / f"{j['job_id']}__beat_{i + 1}.flac"
                audio_io.encode_audio(np.stack([x, x], 1), p, "flac")
                files[p.name] = p.read_bytes()
                res["beats"].append({"file": p.name, "seed": 7, "bpm": 100, "keyscale": "C minor"})
            files[f"{j['job_id']}__result.json"] = json.dumps(res).encode()
            status.update(stage="ready", ready=True, done=[j["job_id"]])
            fake.worker_publish(files)
        fake.worker_publish({"status.json": json.dumps(status).encode()})

    monkeypatch.setattr(beats, "_sleep", notebook_step)
    msgs = []
    out = beats._live_generate_job(lambda p, m: msgs.append(m), b["id"])
    assert len(out["versions"]) == 2
    d = beats.load(b["id"])
    assert [v["number"] for v in d["versions"]] == [1, 2] and d["versions"][0]["bpm"] == 100
    assert any("installing the music model" in m for m in msgs)
    view = beats.live_view()
    assert view["ready"] and view["stage"] == "ready"
    # generate() now routes to the live session
    assert kaggle_live.active()
    # stop
    assert not beats.live_stop()["active"]
    assert json.loads(fake.datasets["tester/music-studio-jobs"]["jobs.json"])["stop"] is True
    assert jobs  # imported for symmetry


def test_live_session_failure_is_reported(data_dir, monkeypatch):
    import pytest
    from composer import jobs
    fake = FakeKaggleLive()
    monkeypatch.setattr(beats, "kaggle", fake)
    beats.save_kaggle("tester", "test-token")
    beats.live_start()
    sid = kaggle_live.state()["session"]
    fake.worker_publish({"status.json": json.dumps({"session": sid, "stage": "failed", "error": "install: boom",
                                                    "done": []}).encode()})
    monkeypatch.setattr(beats, "_sleep", lambda s: None)
    b = beats.create("x")
    with pytest.raises(jobs.JobError, match="install: boom"):
        beats._live_generate_job(lambda p, m: None, b["id"])
    assert shutil and time


def test_reference_clip_is_heard_and_guides_generation(data_dir, monkeypatch, tmp_path):
    """Reference: profiled locally, sent with jobs, described by the music model, used in the caption."""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    import make_test_beats
    fake = FakeKaggleLive()
    monkeypatch.setattr(beats, "kaggle", fake)
    beats.save_kaggle("tester", "test-token")
    beats.live_start()
    sid = kaggle_live.state()["session"]
    b = beats.create("ref")
    x, _ = make_test_beats.pattern("house", bars=16)
    src = tmp_path / "ref.wav"
    audio_io.encode_audio(x, src, "wav")
    monkeypatch.setattr(beats, "start_understand", lambda bid: None)  # run it by hand below
    d = beats.set_reference(b["id"], "club track.wav", src)
    assert d["spec"]["genres"][0] == "House" and abs(d["spec"]["bpm"] - 124) <= 2
    assert "four-on-the-floor kick" in d["spec"]["instruments"] and d["spec"]["use_reference_audio"]
    assert {"tempo", "genre", "instruments"} <= set(d["reference"]["filled"])
    ref_mp3 = beats.beats_dir() / b["id"] / "reference.mp3"
    assert 25 <= audio_io.probe(ref_mp3)["duration"] <= 31  # the busiest 30 s

    seen = {}

    def notebook_step(seconds):
        jobsj = json.loads(fake.datasets["tester/music-studio-jobs"]["jobs.json"])
        status = {"session": sid, "stage": "ready", "ready": True, "done": []}
        for j in jobsj["jobs"]:
            seen[j["job_id"]] = j
            if j.get("ref"):
                assert j["ref"] in fake.datasets["tester/music-studio-jobs"]  # the clip travels with the job
            if j.get("type") == "understand":
                res = {"ok": True, "understanding": {
                    "caption": "An energetic deep house track with a warm bassline, male vocals and lush pads.",
                    "bpm": 124, "keyscale": "A minor", "timesignature": "4", "language": "en"}}
            else:
                p = data_dir / f"{j['job_id']}__beat_1.flac"
                audio_io.encode_audio(x[: audio_io.SR * 3], p, "flac")
                fake.worker_publish({p.name: p.read_bytes()})
                res = {"ok": True, "beats": [{"file": p.name, "seed": 1, "bpm": 124, "keyscale": "A minor"}]}
            fake.worker_publish({f"{j['job_id']}__result.json": json.dumps(res).encode()})
            status["done"].append(j["job_id"])
        fake.worker_publish({"status.json": json.dumps(status).encode()})

    monkeypatch.setattr(beats, "_sleep", notebook_step)
    beats._live_understand_job(lambda p, m: None, b["id"])
    d = beats.load(b["id"])
    assert d["reference"]["model"]["keyscale"] == "A minor" and d["spec"]["use_model_caption"]
    cap = beats.build_caption(d["spec"], d["feedback"], beats.model_caption(d))
    assert "In the style of: An energetic deep house track with a warm bassline" in cap
    style = cap.split("In the style of:")[1].split("No vocals")[0].lower()
    assert "vocal" not in style and "male" not in style and len(cap) <= 512

    beats.set_spec(b["id"], {"variations": 1})
    out = beats._live_generate_job(lambda p, m: None, b["id"])
    gen = [j for j in seen.values() if j.get("type") != "understand"][0]
    assert gen["ref"].startswith("ref_") and "In the style of" in gen["caption"]
    v = beats.load(b["id"])["versions"][0]
    assert out["versions"] == [v["id"]] and v["used_reference"]

    # turning the guide off sends no clip; removing the reference clears it
    beats.set_spec(b["id"], {"use_reference_audio": False})
    beats._live_generate_job(lambda p, m: None, b["id"])
    assert "ref" not in list(seen.values())[-1]
    d = beats.clear_reference(b["id"])
    assert d["reference"] is None and not ref_mp3.exists()


def test_colab_option(data_dir, monkeypatch):
    """Sessions can run in Google Colab: same notebook code, same datasets, no Kaggle notebook push."""
    from fastapi.testclient import TestClient
    from composer.api import app
    nb = kaggle_live.notebook_json("tester", "colab")
    code = "".join(nb["cells"][1]["source"])
    ast.parse(code)
    assert "google.colab" in code and nb["metadata"]["accelerator"] == "GPU"
    assert "Run all" in "".join(nb["cells"][0]["source"])
    fake = FakeKaggleLive()
    monkeypatch.setattr(beats, "kaggle", fake)
    beats.save_kaggle("tester", "test-token")
    c = TestClient(app)
    assert c.get("/api/live").json()["where"] == "kaggle"
    assert c.post("/api/live/where", json={"where": "gpu-farm"}).status_code in (400, 409)
    v = c.post("/api/live/where", json={"where": "colab"}).json()
    assert v["where"] == "colab" and v["url"].startswith("https://colab.research.google.com")
    r = c.get("/api/live/colab.ipynb")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert json.loads(r.content)["metadata"]["colab"]["gpuType"] == "T4"
    st = c.post("/api/live/start").json()
    assert st["active"] and st["where"] == "colab" and "colab.research.google.com" in st["url"]
    assert fake.pushed is None  # nothing pushed to Kaggle: the user runs their copy in Colab
    assert set(fake.datasets) == {"tester/music-studio-jobs", "tester/music-studio-results"}
    assert beats._h("Generating on Kaggle") == "Generating on Colab"
    c.post("/api/live/where", json={"where": "kaggle"})
    assert beats._h("Generating on Kaggle") == "Generating on Colab"  # the running session is still in Colab


def test_session_queue_is_shown(data_dir, monkeypatch):
    fake = FakeKaggleLive()
    monkeypatch.setattr(beats, "kaggle", fake)
    beats.save_kaggle("tester", "test-token")
    beats.live_start()
    a, b, c = (beats.create(n)["id"] for n in ("Alpha", "Bravo", "Charlie"))
    s = kaggle_live.state()
    s["jobs"] = [{"job_id": "j1", "bid": a, "variations": 2, "duration": 180},
                 {"job_id": "j2", "bid": b, "variations": 4, "duration": 240},
                 {"job_id": "j3", "bid": c, "variations": 1, "duration": 300}]
    s["status"] = {"stage": "generating", "ready": True, "current": "j2", "done": ["j1"], "session": s["session"]}
    kaggle_live._save_state(s)
    q = beats.live_view()["queue"]
    assert [(x["name"], x["state"], x["position"]) for x in q] == [
        ("Alpha", "downloading", 0), ("Bravo", "generating", 0), ("Charlie", "waiting", 1)]
