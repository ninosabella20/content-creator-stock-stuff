import subprocess
from pathlib import Path

import pytest


def _ff(*args):
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args], check=True)


@pytest.fixture(scope="module")
def media(ost, tmp_path_factory):
    d = tmp_path_factory.mktemp("media")
    wavs = sorted(p for p in ost.iterdir() if p.suffix == ".wav")
    # iPhone/QuickTime-style MOV: H.264 video + AAC audio
    _ff("-f", "lavfi", "-i", "testsrc=size=320x240:rate=25", "-i", str(wavs[0]), "-shortest",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", str(d / "cue one.mov"))
    _ff("-f", "lavfi", "-i", "testsrc=size=320x240:rate=25", "-i", str(wavs[1]), "-shortest",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(d / "cue two.mp4"))
    # screen recording without sound
    _ff("-f", "lavfi", "-i", "testsrc=size=320x240:rate=25", "-t", "5", "-c:v", "libx264",
        "-pix_fmt", "yuv420p", str(d / "silent screen.mov"))
    # converter output with no extension (e.g. VLC "Convert" without a file name extension)
    _ff("-i", str(wavs[2]), "-c:a", "libmp3lame", "-f", "mp3", str(d / "converted"))
    return d


def test_videos_and_extensionless_files_are_accepted(media, data_dir):
    from fastapi.testclient import TestClient
    from composer.api import app
    from composer import store
    c = TestClient(app)
    pid = c.post("/api/projects", json={"name": "Video"}).json()["id"]
    names = ["cue one.mov", "cue two.mp4", "converted", "silent screen.mov"]
    r = c.post(f"/api/projects/{pid}/tracks",
               files=[("files", (n, (media / n).read_bytes())) for n in names]).json()
    res = {x.get("track", {}).get("filename") or x.get("filename"): x for x in r["results"]}
    assert res["cue one.mov"]["ok"] and res["cue one.mov"]["track"]["from_video"]
    assert res["cue two.mp4"]["ok"] and res["cue two.mp4"]["track"]["stored_as"] == "flac"
    assert res["converted"]["ok"] and res["converted"]["track"]["duration"] > 10
    assert not res["silent screen.mov"]["ok"] and "no sound track" in res["silent screen.mov"]["error"]
    # the video itself is not kept: only a lossless FLAC of its sound
    tid = res["cue one.mov"]["track"]["id"]
    srcs = list((store.Project(pid).dir / "sources").glob(f"{tid}.*"))
    assert [s.suffix for s in srcs] == [".flac"]
    # video -> audio download
    for fmt, magic in (("mp3", (b"ID3", b"\xff\xfb")), ("wav", (b"RIFF",))):
        a = c.get(f"/api/projects/{pid}/tracks/{tid}/audio.{fmt}")
        assert a.status_code == 200 and a.content[:4].startswith(magic) or a.content[:3] in magic
        assert f'cue%20one.{fmt}' in a.headers["content-disposition"] or f"cue one.{fmt}" in a.headers["content-disposition"]
    # three readable inputs are enough to analyse
    j = c.post(f"/api/projects/{pid}/analyze", json={}).json()
    import time
    while c.get(f"/api/jobs/{j['id']}").json()["status"] not in ("done", "error"):
        time.sleep(0.5)
    assert c.get(f"/api/jobs/{j['id']}").json()["status"] == "done"
