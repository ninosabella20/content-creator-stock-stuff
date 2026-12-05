"""Beat Maker flow with a simulated Kaggle (no network, no GPU)."""
import ast
import json
import re
import subprocess
import time
from pathlib import Path

import numpy as np
import pytest

from composer import audio_io, beats, kaggle_job


def test_job_script_is_valid_python_and_embeds_the_job():
    job = {"job_id": "abc12345", "caption": 'Instrumental "trap" beat, dark', "bpm": 140, "key": "",
           "timesig": "4", "duration": 60, "variations": 2, "steps": 8}
    src = kaggle_job.render_script(job)
    ast.parse(src)
    m = re.search(r"JOB = json\.loads\((.*)\)\n", src)
    assert json.loads(ast.literal_eval(m.group(1)))["caption"] == job["caption"]
    meta = kaggle_job.kernel_metadata("someone", beats.KERNEL_SLUG)
    assert meta["id"] == "someone/music-studio-beat-maker" and meta["enable_gpu"] == "true"
    assert meta["title"].lower().replace(" ", "-") == beats.KERNEL_SLUG  # title must map to the slug


def test_caption_and_feedback(data_dir):
    b = beats.create("Night drive")
    beats.set_spec(b["id"], {"genres": ["Lo-fi", "Hip hop"], "moods": ["Chill"], "bpm": 84,
                             "instruments": "Rhodes, vinyl crackle", "description": "late night, rain"})
    d = beats.apply_feedback(b["id"], "less reverb", ["Slower", "More bass"], None)
    assert d["spec"]["bpm"] == 74
    cap = beats.build_caption(d["spec"], d["feedback"])
    assert "Instrumental lo-fi, hip hop beat" in cap and "74 BPM" in cap
    assert "deeper bass" in cap and "less reverb" in cap and len(cap) <= 512


class FakeKaggle:
    """Imitates the kaggle CLI: push stores the job, status completes, output writes files."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.job = None
        self.calls = []

    def __call__(self, args, env, timeout=300):
        self.calls.append(args[:2])
        assert env.get("KAGGLE_API_TOKEN") == "test-token"
        if args[:2] == ["kernels", "push"]:
            folder = Path(args[args.index("-p") + 1])
            src = (folder / "beat_job.py").read_text()
            m = re.search(r"JOB = json\.loads\((.*)\)\n", src)
            self.job = json.loads(ast.literal_eval(m.group(1)))
            meta = json.loads((folder / "kernel-metadata.json").read_text())
            assert meta["id"] == "tester/music-studio-beat-maker"
            return "Kernel version 1 successfully pushed."
        if args[:2] == ["kernels", "status"]:
            return 'tester/music-studio-beat-maker has status "KernelWorkerStatus.COMPLETE"'
        if args[:2] == ["kernels", "output"]:
            out = Path(args[args.index("-p") + 1])
            n = int(self.job["variations"])
            t = np.arange(int(audio_io.SR * 4)) / audio_io.SR
            res = {"ok": True, "stage": "done", "job_id": self.job["job_id"], "beats": []}
            for i in range(n):
                x = (0.3 * np.sin(2 * np.pi * (110 + 55 * i) * t)).astype(np.float32)
                audio_io.encode_audio(np.stack([x, x], 1), out / f"beat_{i + 1}.flac", "flac")
                res["beats"].append({"file": f"beat_{i + 1}.flac", "seed": 1000 + i, "bpm": 92, "keyscale": "A minor"})
            (out / "result.json").write_text(json.dumps(res))
            (out / "log.txt").write_text("ok")
            return "Output file downloaded"
        if args[:2] == ["kernels", "list"]:
            return "ref title"
        raise AssertionError(args)


def test_generate_feedback_download_and_send_to_remix(data_dir, monkeypatch):
    from fastapi.testclient import TestClient
    from composer.api import app
    fake = FakeKaggle(data_dir)
    monkeypatch.setattr(beats, "kaggle", fake)
    monkeypatch.setattr(beats, "_sleep", lambda s: None)
    c = TestClient(app)
    bid = c.post("/api/beats", json={"name": "Test beat"}).json()["id"]
    r = c.post(f"/api/beats/{bid}/generate")
    assert r.status_code == 409 and "Settings" in r.json()["detail"]  # not configured yet
    assert c.put("/api/settings/kaggle", json={"username": "tester", "token": "test-token"}).json()["kaggle"]["has_token"]
    assert c.post("/api/settings/kaggle/test").json()["ok"]
    assert "token" not in json.dumps(c.get("/api/settings").json()).replace("has_token", "").replace("token_source", "")
    c.patch(f"/api/beats/{bid}", json={"genres": ["Trap"], "moods": ["Dark"], "variations": 2, "duration": 30})
    c.post(f"/api/beats/{bid}/generate")
    for _ in range(200):
        v = c.get(f"/api/beats/{bid}").json()
        if v.get("job", {}).get("status") in ("done", "error"):
            break
        time.sleep(0.05)
    assert v["job"]["status"] == "done", v["job"]
    assert [x["number"] for x in v["versions"]] == [1, 2] and v["versions"][0]["bpm"] == 92
    assert "trap" in fake.job["caption"].lower()
    vid = v["versions"][1]["id"]
    for name, magic in (("beat.mp3", b"ID3"), ("beat.wav", b"RIFF"), ("beat.flac", b"fLaC"), ("preview.mp3", None)):
        f = c.get(f"/api/beats/{bid}/versions/{vid}/{name}")
        assert f.status_code == 200 and (magic is None or f.content[:4].startswith(magic)), name
    # feedback + regenerate adds two more versions with the adjustment in the caption
    c.patch(f"/api/beats/{bid}/versions/{vid}", json={"liked": True})
    c.post(f"/api/beats/{bid}/feedback", json={"text": "more cowbell", "chips": ["Faster"], "version": vid, "regenerate": True})
    for _ in range(200):
        v = c.get(f"/api/beats/{bid}").json()
        if len(v["versions"]) == 4 and v["job"]["status"] == "done":
            break
        time.sleep(0.05)
    assert len(v["versions"]) == 4 and "more cowbell" in fake.job["caption"] and fake.job["bpm"] == 102
    # use in a remix project
    pid = c.post(f"/api/beats/{bid}/versions/{vid}/to-remix", json={}).json()["project_id"]
    proj = c.get(f"/api/projects/{pid}").json()
    assert proj["tracks"][0]["filename"].startswith("Test beat v2")
    assert c.delete(f"/api/beats/{bid}/versions/{vid}").json()["versions"].__len__() == 3


def test_failed_kaggle_run_reports_the_stage(data_dir, monkeypatch):
    fake = FakeKaggle(data_dir)

    def failing(args, env, timeout=300):
        if args[:2] == ["kernels", "output"]:
            out = Path(args[args.index("-p") + 1])
            (out / "result.json").write_text(json.dumps({"ok": False, "stage": "installing ACE-Step",
                                                          "job_id": fake.job["job_id"], "error": "no GPU"}))
            (out / "log.txt").write_text("pip failed")
            return ""
        return fake(args, env, timeout)
    monkeypatch.setattr(beats, "kaggle", failing)
    monkeypatch.setattr(beats, "_sleep", lambda s: None)
    beats.save_kaggle("tester", "test-token")
    b = beats.create("x")
    from composer import jobs
    with pytest.raises(jobs.JobError, match="installing ACE-Step"):
        beats._generate_job(lambda p, m: None, b["id"], b["spec"], [])
    assert subprocess  # keep import used


def _hanging_kaggle(fake, statuses):
    """status returns each of ``statuses`` in turn (then repeats the last); records deletes."""
    seq = list(statuses)
    deleted = []

    def k(args, env, timeout=300):
        if args[:2] == ["kernels", "status"]:
            st = seq.pop(0) if len(seq) > 1 else seq[0]
            return f'tester/music-studio-beat-maker has status "KernelWorkerStatus.{st}"'
        if args[:2] == ["kernels", "delete"]:
            deleted.append(args[2])
            return "deleted"
        if args[:2] == ["kernels", "logs"]:
            return "== stage: checking GPU\n== stage: installing ACE-Step\n"
        return fake(args, env, timeout)
    return k, deleted


def test_cancel_stops_the_run_on_kaggle(data_dir, monkeypatch):
    from composer import jobs
    fake = FakeKaggle(data_dir)
    k, deleted = _hanging_kaggle(fake, ["QUEUED"])
    monkeypatch.setattr(beats, "kaggle", k)
    b = beats.create("x")
    calls = {"n": 0}

    def fake_sleep(s):
        calls["n"] += 1
        if calls["n"] == 3:
            beats.request_cancel(b["id"])
    monkeypatch.setattr(beats, "_sleep", fake_sleep)
    beats.save_kaggle("tester", "test-token")
    with pytest.raises(jobs.JobError, match="Cancelled.*stopped on Kaggle"):
        beats._generate_job(lambda p, m: None, b["id"], b["spec"], [])
    assert deleted == ["tester/music-studio-beat-maker"]


def test_queue_timeout_stops_the_run_and_live_stage_is_shown(data_dir, monkeypatch):
    from composer import jobs
    fake = FakeKaggle(data_dir)
    k, deleted = _hanging_kaggle(fake, ["RUNNING"])
    monkeypatch.setattr(beats, "kaggle", k)
    monkeypatch.setattr(beats, "_sleep", lambda s: None)
    clock = {"t": 1000.0}

    def fake_time():
        clock["t"] += 300.0
        return clock["t"]
    monkeypatch.setattr(beats, "_now", fake_time)
    beats.save_kaggle("tester", "test-token")
    b = beats.create("x")
    msgs = []
    with pytest.raises(jobs.JobError, match="longer than 45 minutes"):
        beats._generate_job(lambda p, m: msgs.append(m), b["id"], b["spec"], [])
    assert deleted and any("installing ACE-Step" in m for m in msgs)


def test_expired_job_does_nothing_on_kaggle(tmp_path):
    job = {"job_id": "e1", "caption": "x", "duration": 30, "variations": 1, "expires_at": 1.0}
    src = kaggle_job.render_script(job).replace('OUT = "/kaggle/working"', f'OUT = "{tmp_path}"')
    src = src.replace('sh("nvidia-smi")', 'raise AssertionError("must not run")')
    exec(compile(src, "beat_job.py", "exec"), {"__name__": "__main__"})
    res = json.loads((tmp_path / "result.json").read_text())
    assert res["stage"] == "expired" and res["ok"] is False
