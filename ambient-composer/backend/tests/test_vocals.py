"""Vocal Remover: chunking maths, model download, service + API flow, and the real
engines when they are installed (they are optional in CI)."""
import importlib.util
import subprocess
import time

import numpy as np
import pytest

from composer import audio_io, separation, vocal_remover


def _wav(path, seconds=6.0, sr=44100):
    t = np.arange(int(seconds * sr)) / sr
    music = 0.2 * np.sin(2 * np.pi * 110 * t) + 0.1 * np.sin(2 * np.pi * 220 * t)
    voice = 0.15 * np.sin(2 * np.pi * (300 + 40 * np.sin(2 * np.pi * 3 * t)) * t) * (np.sin(2 * np.pi * 0.5 * t) > 0)
    x = np.stack([music + voice, music + 0.9 * voice], axis=1).astype(np.float32)
    audio_io.encode_audio(x, path, "wav")
    return x


@pytest.mark.parametrize("n", [1000, 352800, 352800 * 3 + 12345])
@pytest.mark.parametrize("chunk,step", [(352800, separation.ROFORMER_STEP), (261120, 130560)])
def test_overlap_add_is_exact_for_identity(n, chunk, step):
    x = np.random.default_rng(0).standard_normal((2, n)).astype(np.float32)
    y = separation._overlap_add(x, chunk, step, lambda s: s)
    assert y.shape == x.shape
    assert np.abs(y - x).max() < 1e-5


def test_model_download_resumes(data_dir, monkeypatch):
    blob = bytes(range(256)) * 400
    monkeypatch.setitem(separation.MODELS, "fast", {**separation.MODELS["fast"], "size": len(blob)})
    calls = []

    class Resp:
        def __init__(self, start):
            self.status_code = 206 if start else 200
            self.body = blob[start:]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def iter_content(self, n):
            for i in range(0, len(self.body), 1000):
                yield self.body[i:i + 1000]

    def fake_get(url, stream, timeout, headers):
        start = int(headers["Range"].split("=")[1].rstrip("-")) if headers else 0
        calls.append(start)
        return Resp(start)

    monkeypatch.setattr(separation.requests, "get", fake_get)
    part = separation.models_dir() / (separation.MODELS["fast"]["file"] + ".part")
    part.parent.mkdir(parents=True)
    part.write_bytes(blob[:30000])  # an earlier, interrupted download
    p = separation.ensure_model("fast")
    assert p.read_bytes() == blob and calls == [30000] and not part.exists()
    assert separation.ensure_model("fast") == p and calls == [30000]  # cached: no new download


def _fake_separate(x, quality="best", progress=None):
    if progress:
        progress(0.5, "Separating")
    return x * 0.75, x * 0.25


def _wait(client, sid, timeout=60):
    t = time.time()
    while time.time() - t < timeout:
        d = client.get(f"/api/vocals/{sid}").json()
        if d["status"] in ("done", "error"):
            return d
        time.sleep(0.1)
    raise AssertionError("separation did not finish")


def test_api_flow(data_dir, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from composer.api import app
    monkeypatch.setattr(separation, "separate", _fake_separate)
    monkeypatch.setattr(separation, "engine_installed", lambda q: True)
    c = TestClient(app)
    src = tmp_path / "My Song.wav"
    x = _wav(src, 7.37)
    with open(src, "rb") as f:
        r = c.post("/api/vocals", files=[("files", ("My Song.wav", f, "audio/wav"))], data={"quality": "fast"})
    assert r.status_code == 200, r.text
    res = r.json()["results"][0]
    assert res["ok"], res
    sid = res["song"]["id"]
    d = _wait(c, sid)
    assert d["status"] == "done" and d["quality"] == "fast" and d["stems"] == list(vocal_remover.STEMS)

    lst = c.get("/api/vocals").json()
    assert [s["id"] for s in lst["songs"]] == [sid] and set(lst["engines"]) == {"best", "fast"}
    assert lst["speed"]["fast"]["ratio"] > 0

    # stems add back up to the original; downloads have the right names and formats
    inst = audio_io.decode(vocal_remover.stem_file(sid, "instrumental", "flac"))
    voc = audio_io.decode(vocal_remover.stem_file(sid, "vocals", "flac"))
    assert len(inst) == len(voc) == len(x)  # exactly the uploaded length, nothing cut or padded
    assert np.abs(inst + voc - x).max() < 1e-3
    assert len(c.get(f"/api/vocals/{sid}/stems/vocals.json").json()) == 1200
    for fmt in ("mp3", "wav", "flac"):
        r = c.get(f"/api/vocals/{sid}/download/instrumental.{fmt}")
        assert r.status_code == 200
        from urllib.parse import unquote
        assert f'My Song (Instrumental).{fmt}' in unquote(r.headers["content-disposition"])
    assert c.get(f"/api/vocals/{sid}/download/drums.mp3").status_code == 404

    # cover art ends up in the MP3
    cover = tmp_path / "cover.png"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=300x300",
                    "-frames:v", "1", str(cover)], check=True)
    with open(cover, "rb") as f:
        assert c.post(f"/api/vocals/{sid}/cover", files={"file": ("c.png", f, "image/png")}).json()["has_cover"]
    c.patch(f"/api/vocals/{sid}", json={"name": "Renamed", "tags": {"artist": "Me"}})
    r = c.get(f"/api/vocals/{sid}/download/instrumental.mp3")
    mp3 = tmp_path / "dl.mp3"
    mp3.write_bytes(r.content)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format_tags=title,artist",
                            "-of", "json", str(mp3)], capture_output=True, text=True).stdout
    assert '"video"' in probe and "Renamed (Instrumental)" in probe and '"Me"' in probe

    # send the instrumental to a new Remix project
    pid = c.post(f"/api/vocals/{sid}/to-remix", json={"stem": "instrumental"}).json()["project_id"]
    proj = c.get(f"/api/projects/{pid}").json()
    assert proj["tracks"][0]["filename"] == "Renamed (Instrumental).flac"

    # redo with the other quality, then delete
    c.post(f"/api/vocals/{sid}/separate", json={"quality": "best"})
    assert _wait(c, sid)["quality"] == "best"
    assert c.delete(f"/api/vocals/{sid}").json()["ok"]
    assert c.get(f"/api/vocals/{sid}").status_code == 404


def test_bad_upload_and_interrupted_song(data_dir, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from composer.api import app
    c = TestClient(app)
    junk = tmp_path / "notes.txt"
    junk.write_text("not audio")
    with open(junk, "rb") as f:
        res = c.post("/api/vocals", files=[("files", ("notes.txt", f, "text/plain"))]).json()["results"][0]
    assert not res["ok"] and res["error"].startswith("notes.txt:")
    assert c.get("/api/vocals").json()["songs"] == []

    # a song left "processing" by a closed app shows as interrupted, with a retry hint
    monkeypatch.setattr(vocal_remover, "start", lambda sid, q=None: None)
    src = tmp_path / "a.wav"
    _wav(src, 2)
    d = vocal_remover.add_song("a.wav", src)
    vocal_remover.update(d["id"], lambda s: s.update(status="processing"))
    v = c.get(f"/api/vocals/{d['id']}").json()
    assert v["status"] == "error" and "Retry" in v["error"]


def test_separation_errors_reach_the_song(data_dir, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from composer.api import app

    def broken(x, quality="best", progress=None):
        raise separation.SeparationError("Model download failed (HTTP 503).")
    monkeypatch.setattr(separation, "separate", broken)
    c = TestClient(app)
    src = tmp_path / "b.wav"
    _wav(src, 2)
    with open(src, "rb") as f:
        sid = c.post("/api/vocals", files=[("files", ("b.wav", f, "audio/wav"))]).json()["results"][0]["song"]["id"]
    d = _wait(c, sid)
    assert d["status"] == "error" and "HTTP 503" in d["error"]


@pytest.mark.skipif(importlib.util.find_spec("torch") is None, reason="PyTorch not installed")
def test_roformer_architecture_runs_and_is_mask_based():
    import torch
    from composer.roformer import BSRoformer
    torch.manual_seed(0)
    cfg = dict(separation.BS_ROFORMER_CONFIG, dim=32, depth=1, heads=2, dim_head=16)
    m = BSRoformer(**cfg).eval()
    keys = set(m.state_dict())
    assert "layers.0.0.layers.0.0.to_qkv.weight" in keys and "mask_estimators.0.to_freqs.61.0.0.weight" in keys
    x = torch.randn(1, 2, 44100)
    with torch.inference_mode():
        y = m(x)
    assert y.shape == (1, 1, 2, 44100) and torch.isfinite(y).all()


@pytest.mark.skipif(not (separation.engine_installed("fast") and separation.model_ready("fast")),
                    reason="ONNX Runtime or the MDX model not available")
def test_real_fast_engine_on_synthetic_mix():
    x = np.random.default_rng(1).standard_normal((44100 * 3, 2)).astype(np.float32) * 0.05
    inst, voc = separation.separate(x, "fast")
    assert inst.shape == x.shape and np.abs(inst + voc - x).max() < 1e-4
