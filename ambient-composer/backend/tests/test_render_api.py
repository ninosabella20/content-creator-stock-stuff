import json
import time

import numpy as np
import soundfile as sf

from composer import planner, render


import pytest


@pytest.mark.parametrize("mode", ["remix", "ambient"])
def test_render_master_and_qa(analysed, tmp_path, mode):
    analyses, info, caches = analysed
    plan = planner.Planner(analyses, info, {"duration_min": 15, "mode": mode}).build()
    r = render.Renderer(caches, plan, analyses)
    r.render(tmp_path / "pre.wav")
    mi = render.master(tmp_path / "pre.wav", tmp_path / "c.wav", tmp_path / "c.mp3")
    qa = render.qa_report(plan, mi, tmp_path / "c.wav", tmp_path / "c.mp3")
    info_w = sf.info(str(tmp_path / "c.wav"))
    assert info_w.frames == round(15 * 60 * 44100)
    assert info_w.samplerate == 44100 and info_w.channels == 2 and info_w.subtype == "PCM_24"
    assert qa["clipped_samples"] == 0 and qa["true_peak_dbtp"] < -0.5
    assert abs(qa["integrated_lufs"] + 16) < 0.6
    assert qa["silence_gaps"] == 0
    assert abs(qa["mp3_duration_s"] - 900) < 0.2 and qa["mp3"]["bit_rate"] == "320000"
    x, _ = sf.read(str(tmp_path / "c.wav"), frames=44100)
    assert np.abs(x[:100]).max() < 0.01  # smooth beginning


def _wait(c, jid, limit=600):
    t0 = time.time()
    while time.time() - t0 < limit:
        j = c.get(f"/api/jobs/{jid}").json()
        if j["status"] in ("done", "error"):
            return j
        time.sleep(0.5)
    raise TimeoutError


def test_api_workflow_three_and_seven_tracks(ost, data_dir):
    from fastapi.testclient import TestClient
    from composer.api import app
    c = TestClient(app)
    files = sorted(p for p in ost.iterdir() if p.suffix in (".wav", ".mp3", ".flac"))
    # 3 tracks
    pid = c.post("/api/projects", json={"name": "Three"}).json()["id"]
    assert c.post(f"/api/projects/{pid}/analyze", json={}).status_code == 400  # needs >= 3
    r = c.post(f"/api/projects/{pid}/tracks", files=[("files", (f.name, f.read_bytes())) for f in files[:3]]).json()
    assert all(x["ok"] for x in r["results"])
    assert _wait(c, c.post(f"/api/projects/{pid}/analyze", json={}).json()["id"])["status"] == "done"
    plan = c.post(f"/api/projects/{pid}/plan", json={"settings": {"duration_min": 15}}).json()
    assert abs(plan["total_duration"] - 900) < 1e-3
    assert c.post(f"/api/projects/{pid}/render").status_code == 400  # not approved
    c.post(f"/api/projects/{pid}/plan/approve")
    assert _wait(c, c.post(f"/api/projects/{pid}/render").json()["id"])["status"] == "done"
    proj = c.get(f"/api/projects/{pid}").json()
    rid = proj["renders"][0]["id"]
    assert proj["renders"][0]["qa"]["clipped_samples"] == 0
    mp3 = c.get(f"/api/projects/{pid}/renders/{rid}/composition.mp3?download=1")
    assert mp3.status_code == 200 and mp3.content[:3] in (b"ID3", b"\xff\xfb")
    part = c.get(f"/api/projects/{pid}/renders/{rid}/composition.wav", headers={"Range": "bytes=0-11"})
    assert part.status_code == 206 and part.content[:4] == b"RIFF"
    # cover art embedded in the rendered composition (MP3 + FLAC)
    import subprocess
    img = data_dir / "art.png"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=600x600",
                    "-frames:v", "1", str(img)], check=True)
    c.post(f"/api/projects/{pid}/cover", files={"file": ("art.png", img.read_bytes())})
    for fmt, magic in (("mp3", b"ID3"), ("flac", b"fLaC")):
        dl = c.get(f"/api/projects/{pid}/renders/{rid}/composition.{fmt}?download=1")
        assert dl.status_code == 200 and dl.content[:4].startswith(magic), fmt
        f = data_dir / f"dl.{fmt}"
        f.write_bytes(dl.content)
        pr = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:stream_disposition=attached_pic",
                             "-of", "json", str(f)], capture_output=True, text=True).stdout
        assert '"attached_pic": 1' in pr, fmt
    # 7 tracks + limit
    pid7 = c.post("/api/projects", json={"name": "Seven"}).json()["id"]
    r = c.post(f"/api/projects/{pid7}/tracks", files=[("files", (f.name, f.read_bytes())) for f in files]).json()
    assert sum(x["ok"] for x in r["results"]) == 7
    assert _wait(c, c.post(f"/api/projects/{pid7}/analyze", json={}).json()["id"])["status"] == "done"
    comp = c.get(f"/api/projects/{pid7}/compatibility").json()
    assert len(comp["tracks"]["matrix"]) == 7
    plan = c.post(f"/api/projects/{pid7}/plan", json={"settings": {"duration_min": 60}}).json()
    assert abs(plan["total_duration"] - 3600) < 1e-3
    used = {b["track_id"] for b in plan["blocks"]}
    assert len(used) >= 6
    # edit: remove a recording -> plan invalidated
    tid = proj["tracks"][0]["id"]
    v = c.delete(f"/api/projects/{pid}/tracks/{tid}").json()
    assert v["plan"] is None and len(v["tracks"]) == 2
    # reorder
    ids = [t["id"] for t in c.get(f"/api/projects/{pid7}").json()["tracks"]][::-1]
    assert [t["id"] for t in c.post(f"/api/projects/{pid7}/tracks/order", json={"order": ids}).json()["tracks"]] == ids
    json.dumps(plan)


def test_remix_with_twenty_songs(data_dir, tmp_path):
    """The Remix takes up to 20 songs: all are analysed, the plan uses most of them, the mix renders
    clean, and a 21st is refused."""
    import make_test_beats as mtb
    from fastapi.testclient import TestClient
    from composer import audio_io
    from composer.api import app
    c = TestClient(app)
    pid = c.post("/api/projects", json={"name": "Twenty"}).json()["id"]
    kinds = ["house", "boombap", "trap"]
    files = []
    for i in range(21):
        x, _ = mtb.song(kinds[i % 3], 45, 100 + i)
        f = tmp_path / f"song{i + 1:02d}.flac"
        audio_io.encode_audio(x, f, "flac")
        files.append(f)
    r = c.post(f"/api/projects/{pid}/tracks", files=[("files", (f.name, f.read_bytes())) for f in files[:20]]).json()
    assert sum(x["ok"] for x in r["results"]) == 20
    r = c.post(f"/api/projects/{pid}/tracks", files=[("files", (files[20].name, files[20].read_bytes()))]).json()
    assert not r["results"][0]["ok"] and "at most 20" in r["results"][0]["error"]
    t0 = time.time()
    assert _wait(c, c.post(f"/api/projects/{pid}/analyze", json={}).json()["id"], 900)["status"] == "done"
    t_an = time.time() - t0
    assert len(c.get(f"/api/projects/{pid}/compatibility").json()["tracks"]["matrix"]) == 20
    t0 = time.time()
    plan = c.post(f"/api/projects/{pid}/plan", json={"settings": {"duration_min": 15, "mode": "remix"}}).json()
    t_plan = time.time() - t0
    assert abs(plan["total_duration"] - 900) < 1e-3
    used = {b["track_id"] for b in plan["blocks"] if b.get("track_id")}
    assert len(used) >= 15, len(used)
    c.post(f"/api/projects/{pid}/plan/approve")
    t0 = time.time()
    assert _wait(c, c.post(f"/api/projects/{pid}/render").json()["id"], 900)["status"] == "done"
    t_render = time.time() - t0
    proj = c.get(f"/api/projects/{pid}").json()
    assert proj["renders"][0]["qa"]["clipped_samples"] == 0
    print(f"20 songs: analysis {t_an:.0f}s, plan {t_plan:.1f}s, 15-min render {t_render:.0f}s, {len(used)} songs used")


def test_full_songs_remix(analysed, tmp_path):
    """Full songs: whole songs mixed one into the next, ordered for the best transitions; every
    song plays before any comes back; the render overlaps the songs' real starts and ends."""
    import itertools
    analyses, info, caches = analysed
    lens = {a["track_id"]: a["duration"] for a in analyses}
    pl = planner.Planner(analyses, info, {"duration_min": 15, "mode": "remix", "full_songs": True})
    plan = pl.build()
    bs = plan["blocks"]
    assert all(b.get("full_song") and b["kind"] == "original" for b in bs)
    assert [b["label"] for b in bs if b["round"] == 1] == ["Full song"] * len(analyses)
    assert all(b["label"] == "Full song (again)" for b in bs if b["round"] > 1)
    order = [b["track_id"] for b in bs]
    n = len(analyses)
    # no song comes back until every song has played, and never twice in a row
    for k in range(0, len(order), n):
        assert len(set(order[k:k + n])) == len(order[k:k + n])
    assert all(a != b for a, b in zip(order, order[1:]))
    if sum(lens.values()) < 800:
        assert len(order) > n and {b["round"] for b in bs} >= {1, 2}
    # the whole song is heard: the mix-in starts at the song's first note, the mix-out ends at its last
    for i, b in enumerate(bs):
        rate = b["rate"]
        lin = b["transition_in"]["duration"] if i else 0.0
        lout = bs[i + 1]["transition_in"]["duration"] if i + 1 < len(bs) else 0.0
        assert abs(b["src_start"] - lin / 2 * rate - b["song_start"]) < 0.01
        assert abs(b["src_end"] + lout / 2 * rate - b["song_end"]) < 0.01
        assert b["song_end"] - b["song_start"] > 0.9 * lens[b["track_id"]] - 3
    # the first round's order is the best (or as good as the best) of all orders by transition
    first = order[:n]
    val = lambda o: sum(pl._song_link(x, y) for x, y in zip(o, o[1:]))
    if n <= 7:
        best = max(val(list(p)) for p in itertools.permutations(first))
        assert val(first) >= best - 0.05, (val(first), best)
    assert plan["target_duration"] == plan["total_duration"] and abs(plan["total_duration"] - 900) < 300
    # it renders to the planned length with no silent gaps
    r = render.Renderer(caches, plan, analyses)
    r.render(tmp_path / "pre.wav")
    mi = render.master(tmp_path / "pre.wav", tmp_path / "c.wav", tmp_path / "c.mp3")
    qa = render.qa_report(plan, mi, tmp_path / "c.wav", tmp_path / "c.mp3")
    assert qa["clipped_samples"] == 0 and qa["silence_gaps"] == 0, qa
    assert abs(sf.info(str(tmp_path / "c.wav")).duration - plan["total_duration"]) < 0.05
    # editing keeps the songs whole and in the user's order
    moved = [bs[1], bs[0]] + bs[2:]
    re = planner.rebuild(moved, analyses, info, plan["settings"])
    assert [b["track_id"] for b in re["blocks"]] == [b["track_id"] for b in moved]
    assert all(b["full_song"] for b in re["blocks"])
