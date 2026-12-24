"""Editor: finding the beat grid, sessions, saving the browser's mix and downloads."""
import struct

import numpy as np
import pytest

import make_test_beats as mtb
from composer import audio_io, editor

SR = audio_io.SR


@pytest.mark.parametrize("kind,pad", [("trap", 0.0), ("house", 0.37), ("boombap", 1.05)])
def test_grid_finds_tempo_and_bar_one(kind, pad):
    x, bpm = mtb.song(kind, 40, seed=5)
    x = np.concatenate([np.zeros((int(pad * SR), 2), np.float32), x])
    g = editor.find_grid(x)
    assert abs(g["bpm"] - bpm) < 0.5, g
    bar = 4 * 60 / bpm
    # bar 1 starts at the pad (or a whole bar before it, which lands on the same grid)
    err = (g["offset"] - pad) % bar
    assert min(err, bar - err) < 0.025, g
    assert g["key"]["label"]


def _wav(y):
    """32-bit float WAV, as the browser sends it (so it can hold peaks over 1)."""
    data = y.astype("<f4").tobytes()
    fmt = struct.pack("<HHIIHH", 3, 2, SR, SR * 8, 8, 32)
    return (b"RIFF" + struct.pack("<I", 4 + 8 + len(fmt) + 8 + len(data)) + b"WAVE" + b"fmt " + struct.pack("<I", len(fmt))
            + fmt + b"data" + struct.pack("<I", len(data)) + data)


def test_api_flow(data_dir, tmp_path):
    from fastapi.testclient import TestClient
    from composer.api import app
    c = TestClient(app)
    x, bpm = mtb.song("house", 20, seed=2)
    f = tmp_path / "beat.flac"
    audio_io.encode_audio(x, f, "flac")
    r = c.post("/api/editor", files={"file": ("My Beat.flac", f.read_bytes())})
    assert r.status_code == 200, r.text
    s = r.json()
    eid = s["id"]
    assert s["name"] == "My Beat" and abs(s["bpm"] - bpm) < 0.5 and s["tracks"] == []
    assert c.get(f"/api/editor/{eid}/files/beat.flac").status_code == 200
    assert len(c.get(f"/api/editor/{eid}/files/beat.json").json()) > 100
    assert c.get(f"/api/editor/{eid}/files/session.json").status_code == 404

    track = {"id": "t1", "name": "Piano", "instrument": "piano", "notes": [
        {"id": "n1", "t": 0, "d": 1, "p": 60, "v": 0.8}, {"id": "n2", "t": 1, "d": 0.5, "p": 64, "v": 2}]}
    s = c.patch(f"/api/editor/{eid}", json={"bpm": 500, "tracks": [track], "name": "Edit 1"}).json()
    assert s["bpm"] == 220 and s["name"] == "Edit 1"
    assert s["tracks"][0]["notes"][1]["v"] == 1  # kept in range
    assert c.patch(f"/api/editor/{eid}", json={"tracks": "nope"}).status_code == 400
    assert [x["id"] for x in c.get("/api/editor").json()["sessions"]] == [eid]

    # no mix yet
    assert c.get(f"/api/editor/{eid}/download.mp3").status_code == 404
    t = np.arange(SR * 3) / SR
    y = np.stack([1.4 * np.sin(2 * np.pi * 220 * t)] * 2, 1)  # too loud: gets turned down, not clipped
    s = c.post(f"/api/editor/{eid}/mix", files={"file": ("mix.wav", _wav(y))}).json()
    assert abs(s["mixed"]["duration"] - 3) < 0.05 and "Turned down 2.9 dB" in s["mixed"]["note"], s["mixed"]
    out = audio_io.decode(editor.sdir(eid) / "mix.flac")
    assert 0.95 < np.abs(out).max() <= 1.0
    assert c.get(f"/api/editor/{eid}/files/mix.mp3").status_code == 200
    for fmt in ("mp3", "wav", "flac"):
        r = c.get(f"/api/editor/{eid}/download.{fmt}")
        assert r.status_code == 200 and len(r.content) > 1000, fmt
        assert "Edit%201%20%28Edit%29." + fmt in r.headers["content-disposition"]

    d = c.post(f"/api/editor/{eid}/duplicate").json()
    assert d["id"] != eid and d["tracks"][0]["notes"][0]["p"] == 60 and d["mixed"] is None
    assert c.delete(f"/api/editor/{eid}").status_code == 200
    assert c.get(f"/api/editor/{eid}").status_code == 404
    assert c.get("/api/editor/zzz").status_code == 404


def test_open_from_beat_maker(data_dir):
    from fastapi.testclient import TestClient
    from composer import beats
    from composer.api import app
    b = beats.create("Night Drive")
    vid = "0123abcd"
    p = beats.version_file(b["id"], vid, "beat.flac")
    p.parent.mkdir(parents=True)
    x, bpm = mtb.song("trap", 15, seed=7)
    audio_io.encode_audio(x, p, "flac")
    beats.update(b["id"], lambda d: d["versions"].append({"id": vid, "number": 2, "bpm": bpm}))
    c = TestClient(app)
    s = c.post("/api/editor/from-beat", json={"beat_id": b["id"], "version_id": vid}).json()
    assert s["name"] == "Night Drive v2" and abs(s["bpm"] - bpm) < 0.5
    assert s["source"] == {"kind": "beat", "beat_id": b["id"], "version_id": vid}
    assert c.post("/api/editor/from-beat", json={"beat_id": b["id"], "version_id": "ffffffff"}).status_code == 404


def test_your_own_sounds(data_dir, tmp_path):
    """A recorded cup tap: the silence around it is cut, its ringing pitch found; a clap has no pitch."""
    from fastapi.testclient import TestClient
    from composer.api import app
    c = TestClient(app)
    x, _ = mtb.song("house", 8, seed=1)
    f = tmp_path / "beat.flac"
    audio_io.encode_audio(x, f, "flac")
    eid = c.post("/api/editor", files={"file": ("b.flac", f.read_bytes())}).json()["id"]

    t = np.arange(int(0.6 * SR)) / SR
    tap = sum(a * np.exp(-t / tau) * np.sin(2 * np.pi * 1250 * r * t) for r, a, tau in [(1, 1, 0.12), (2.2, 0.4, 0.06), (3.9, 0.2, 0.03)])
    rng = np.random.default_rng(0)
    tap[:200] += rng.normal(0, 0.3, 200)  # the click of the spoon
    pad = np.zeros(int(0.7 * SR))
    y = np.concatenate([pad, 0.3 * tap, pad]) + rng.normal(0, 1e-4, len(pad) * 2 + len(tap))
    g = tmp_path / "Cup tap.wav"
    audio_io.encode_audio(np.stack([y, y], 1).astype(np.float32), g, "wav")
    s = c.post(f"/api/editor/{eid}/samples", files={"file": ("Cup tap.wav", g.read_bytes())}).json()
    smp = s["samples"][0]
    assert smp["name"] == "Cup tap" and smp["n"] == 0 and smp["pitched"], smp
    assert smp["root"] in (86, 87, 88), smp  # 1250 Hz is between D#6 and E6
    assert 0.3 < smp["duration"] < 0.8, smp  # 1.4 s of silence cut away
    out = audio_io.decode(editor.sample_file(eid, smp["id"]), min_seconds=0.02)
    assert 0.85 < np.abs(out).max() < 0.95
    assert c.get(f"/api/editor/{eid}/samples/{smp['id']}.flac").status_code == 200

    clap = rng.normal(0, 0.4, int(0.15 * SR)) * np.exp(-np.arange(int(0.15 * SR)) / (0.03 * SR))
    h = tmp_path / "clap.wav"
    audio_io.encode_audio(np.stack([clap, clap], 1).astype(np.float32), h, "wav")
    s = c.post(f"/api/editor/{eid}/samples", files={"file": ("clap.wav", h.read_bytes())}).json()
    assert s["samples"][1]["n"] == 1 and not s["samples"][1]["pitched"] and s["samples"][1]["root"] == 60

    s = c.patch(f"/api/editor/{eid}", json={"samples": [{"id": smp["id"], "name": "Mug", "root": 70}]}).json()
    assert s["samples"][0]["name"] == "Mug" and s["samples"][0]["root"] == 70
    s = c.delete(f"/api/editor/{eid}/samples/{smp['id']}").json()
    assert [x["name"] for x in s["samples"]] == ["clap"]
    assert c.get(f"/api/editor/{eid}/samples/{smp['id']}.flac").status_code == 404
    silent = tmp_path / "silent.wav"
    audio_io.encode_audio(np.zeros((SR, 2), np.float32), silent, "wav")
    assert c.post(f"/api/editor/{eid}/samples", files={"file": ("silent.wav", silent.read_bytes())}).status_code == 400


@pytest.mark.parametrize("kind", ["trap", "house", "boombap"])
def test_parts_are_found_on_bar_lines(data_dir, kind):
    """A song with a 4-bar chords-only intro, A and B parts (other chords, louder) and a 4-bar outro, with a
    0.3-s pickup: the parts come back on exactly those bars, the intro and outro named, A repeated as A."""
    x, bpm = mtb.song(kind, 90, seed=1)
    x = np.concatenate([np.zeros((int(0.3 * SR), 2), np.float32), x])
    d = editor._new(kind, x, bpm)
    parts = editor.find_parts(d["id"], d["bpm"], d["offset"], 4)
    got = [(int(p["a"] // 4) + 1, int(p["b"] // 4), p["label"]) for p in parts]
    bars = int(90 / (4 * 60 / bpm))
    # song bars: intro 1-4, A 5-20, B 21-36, A 37-, outro (the last 4); the pickup goes with the intro
    want_starts = [0, 5, 21] + ([37] if bars > 40 else []) + [bars - 3]
    assert [g[0] for g in got] == want_starts, got
    assert got[0][2] == "Intro" and got[-1][2] == "Outro" and got[1][2] == "A" and got[2][2] == "B", got
    if bars > 40:
        assert got[3][2] == "A", got


def test_cuts_are_saved_sorted_and_merged(data_dir, tmp_path):
    from fastapi.testclient import TestClient
    from composer.api import app
    c = TestClient(app)
    x, bpm = mtb.song("house", 30, seed=2)
    f = tmp_path / "beat.flac"
    audio_io.encode_audio(x, f, "flac")
    s = c.post("/api/editor", files={"file": ("beat.flac", f.read_bytes())}).json()
    assert s["cuts"] == []
    s = c.patch(f"/api/editor/{s['id']}", json={"cuts": [[16, 32], [4, 8], [30, 40], [50, 50], "x", [-1000, -2]]}).json()
    assert s["cuts"] == [[-64.0, -2.0], [4.0, 8.0], [16.0, 40.0]]
    assert c.get(f"/api/editor/{s['id']}").json()["cuts"] == s["cuts"]
    r = c.get(f"/api/editor/{s['id']}/parts", params={"bpm": s["bpm"], "offset": s["offset"], "beats_per_bar": 4})
    assert r.status_code == 200 and r.json()["parts"] and r.json()["parts"][0]["a"] <= 0
    assert c.get(f"/api/editor/{s['id']}/parts", params={"bpm": 500, "offset": 0}).status_code == 400


@pytest.mark.parametrize("kind", ["trap", "house"])
def test_harmony_finds_each_bars_chord(data_dir, kind):
    """The test songs play Am-F-G-Em (intro, A) and F-G-C-Am (B), one chord per bar: every bar's chord comes
    back right, and the louder B part reads as louder."""
    x, bpm = mtb.song(kind, 90, seed=1)
    d = editor._new(kind, x, bpm)
    h = editor.find_harmony(d["id"], d["bpm"], d["offset"], 4, d["key"])
    names = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
    got = {b["bar"]: (names[b["root"]] + ("m" if b["minor"] else "")) if b["root"] is not None else "-" for b in h["bars"]}
    loop_a, loop_b = ["Am", "F", "G", "Em"], ["F", "G", "C", "Am"]
    # bars 0-3 intro, 4-19 A, 20-35 B (bars counted from 0 = bar 1)
    for k in range(0, 20):
        assert got[k] == loop_a[k % 4], (k, got)
    for k in range(20, 36):
        assert got[k] == loop_b[k % 4], (k, got)
    en = {b["bar"]: b["energy"] for b in h["bars"]}
    assert min(en[k] for k in range(21, 35)) > max(en[k] for k in range(5, 19))
