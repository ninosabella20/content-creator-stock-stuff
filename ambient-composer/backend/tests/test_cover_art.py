import json
import subprocess

import numpy as np
import pytest

from composer import audio_io, tagging


def _ff(*a):
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *a], check=True)


def _probe(path):
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "stream=codec_type,codec_name,width:stream_disposition=attached_pic:format_tags",
                        "-of", "json", str(path)], capture_output=True, text=True, check=True)
    return json.loads(p.stdout)


@pytest.fixture()
def media(tmp_path):
    x = (np.sin(np.arange(44100 * 3) / 44100 * 2 * np.pi * 220) * 0.3).astype(np.float32)
    x = np.stack([x, x], 1)
    audio_io.encode_audio(x, tmp_path / "c.wav", "wav")
    audio_io.encode_mp3(x, tmp_path / "c.mp3")
    _ff("-f", "lavfi", "-i", "testsrc=size=2000x2000", "-frames:v", "1", str(tmp_path / "art.png"))
    (tmp_path / "notes.png").write_text("not an image")
    return tmp_path


def test_cover_is_resized_and_embedded_in_mp3_and_flac(media):
    meta = tagging.save_cover(media / "art.png", media / "cover.jpg")
    assert meta["square"] and _probe(media / "cover.jpg")["streams"][0]["width"] == 1400
    tags = {"title": "Northern Lights", "artist": "Me"}
    for src, fmt in ((media / "c.mp3", "mp3"), (media / "c.wav", "flac")):
        out = tagging.tagged(src, fmt, media / "tagged", media / "cover.jpg", tags)
        info = _probe(out)
        pics = [s for s in info["streams"] if s["codec_type"] == "video"]
        assert pics and pics[0]["disposition"]["attached_pic"] == 1, fmt
        ft = {k.lower(): v for k, v in info["format"].get("tags", {}).items()}
        assert ft["title"] == "Northern Lights" and ft["artist"] == "Me"
    # cached: same inputs -> same file
    assert tagging.tagged(media / "c.mp3", "mp3", media / "tagged", media / "cover.jpg", tags).exists()


def test_tags_without_cover_and_bad_image(media):
    out = tagging.tagged(media / "c.mp3", "mp3", media / "t2", None, {"title": "X"})
    assert not [s for s in _probe(out)["streams"] if s["codec_type"] == "video"]
    with pytest.raises(audio_io.AudioError):
        tagging.save_cover(media / "notes.png", media / "bad.jpg")


def test_cover_api(media, data_dir):
    from fastapi.testclient import TestClient
    from composer.api import app
    c = TestClient(app)
    pid = c.post("/api/projects", json={"name": "Cover"}).json()["id"]
    assert c.post(f"/api/projects/{pid}/cover", files={"file": ("n.png", b"nope")}).status_code == 400
    v = c.post(f"/api/projects/{pid}/cover", files={"file": ("art.png", (media / "art.png").read_bytes())}).json()
    assert v["cover"]["width"] == 2000
    assert c.get(f"/api/projects/{pid}/cover.jpg").content[:2] == b"\xff\xd8"
    v = c.patch(f"/api/projects/{pid}", json={"tags": {"title": "T", "artist": "A"}}).json()
    assert v["tags"] == {"title": "T", "artist": "A"}
    assert c.delete(f"/api/projects/{pid}/cover").json().get("cover") is None
