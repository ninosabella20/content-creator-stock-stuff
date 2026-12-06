"""Singing Studio: pitch correction, cutting way-off notes, placing recordings, and the whole song."""
import time

import numpy as np
import pytest

import make_test_beats as mtb
from composer import audio_io, dsp, pitch, singing

SR = audio_io.SR


def _sung(notes_midi, detune, dur=0.5):
    curve = np.concatenate([np.full(int(dur * SR), m + detune) for m in notes_midi])
    t = np.arange(len(curve)) / SR
    curve = curve + 0.2 * np.sin(2 * np.pi * 5.5 * t)
    env = np.ones(len(curve))
    return (mtb._voice(curve) * env).astype(np.float32)


def test_psola_moves_notes_onto_the_key_and_keeps_length():
    x = _sung([60, 62, 64, 65, 67], detune=0.4)
    tr = pitch.track(x, SR)
    p = pitch.plan(tr["f0"], 0, "major", hardness=0.5)
    assert all(35 <= n["off_cents"] <= 45 and not n["cut"] for n in p["notes"])
    y = pitch.psola(x, SR, tr["f0"], p["correction"])
    assert len(y) == len(x)
    after = pitch.plan(pitch.track(y, SR)["f0"], 0, "major")["notes"]
    assert len(after) >= 4 and all(abs(n["off_cents"]) <= 15 for n in after), after
    # the level (and so the voice) is kept
    assert abs(20 * np.log10(np.std(y) / np.std(x))) < 1.5


def test_way_off_and_unsteady_notes_are_cut_unless_the_backing_plays_them():
    # C major; D#4 (63) is a semitone off the key, between D and E
    x = _sung([60, 63, 67], detune=0.0)
    f0 = pitch.track(x, SR)["f0"]
    gentle = pitch.plan(f0, 0, "major", strictness="gentle")["notes"]
    assert [n["cut"] for n in gentle] == [False, True, False]
    assert not any(n["cut"] for n in pitch.plan(f0, 0, "major", strictness="off")["notes"])
    # the backing plays an Eb chord under that note: it's meant, so it's kept (and tuned to Eb)
    harm = np.zeros((len(f0), 12))
    harm[:, [3, 7, 10]] = 1
    keep = pitch.plan(f0, 0, "major", strictness="gentle", harmony=harm)["notes"]
    assert not keep[1]["cut"] and keep[1]["target"] == 63
    # a note that never settles
    t = np.arange(int(0.6 * SR)) / SR
    wob = mtb._voice(64 + 1.6 * np.sin(2 * np.pi * 3 * t) + 0.8 * np.sin(2 * np.pi * 7.3 * t))
    n = pitch.plan(pitch.track(wob.astype(np.float32), SR)["f0"], 0, "major")["notes"]
    assert n and all(x["cut"] for x in n)


@pytest.fixture(scope="module")
def song():
    inst, bpm = mtb.song("house", 100, 1)
    v, notes = mtb.singer("house", 100, 1)
    bv, _ = mtb.singer("house", 100, 1, harmony=1, detune=0.15)
    return inst, bpm, v[: len(inst)], notes, bv[: len(inst)]


def _ia(inst, bpm):
    from composer import album
    import librosa
    a = album.analyse_audio(inst, bpm)
    y16 = singing._to16k(inst.mean(axis=1))
    oi = singing._onset_env(y16)
    a["grid_t0"], a["beat"] = singing.fit_grid(a["bars"], a["beat"], oi)
    return a, librosa.feature.chroma_stft(y=y16, sr=16000, hop_length=160, n_fft=4096), oi


def test_placement_without_bleed(song):
    inst, bpm, v, _, _ = song
    a, chroma, oi = _ia(inst, bpm)

    def place(rec, assume):
        tr = pitch.track(rec, SR)
        return singing.place_vocal({"f0": tr["f0"], "rms": tr["rms"]}, singing._onset_env(singing._to16k(rec)),
                                   a, chroma, oi, assume_start=assume)
    # full take with 120 ms of recording latency: lined up with the start, latency found
    p = place(np.r_[np.zeros(int(0.12 * SR)), v][: len(v)].astype(np.float32), True)
    assert abs(p["offset"] + 0.12) <= 0.02, p
    # a 30 s take recorded on its own: put where its melody and rhythm fit
    p = place(np.r_[np.zeros(int(0.5 * SR)), v[40 * SR: 70 * SR]].astype(np.float32), False)
    assert abs(p["offset"] - 39.5) <= 0.02 or any(abs(x - 39.5) <= 0.02 for x in p["alternatives"]), p


def test_bleed_gives_the_exact_lag(song):
    inst, _, v, _, _ = song
    from scipy import signal
    room = signal.lfilter([0.3, 0.1], [1, -0.5], inst[:, 0])
    rec = np.r_[np.zeros(int(1.234 * SR)), v + room[: len(v)] * 0.5].astype(np.float32)
    b = singing.detect_bleed(np.stack([rec, rec], 1), inst)
    assert b["bleed"] and abs(b["lag"] + 1.234) < 0.001
    assert not singing.detect_bleed(np.stack([v, v], 1), inst)["bleed"]


def test_tighten_pulls_a_late_phrase_onto_the_grid(song):
    inst, bpm, v, _, _ = song
    a, _, _ = _ia(inst, bpm)
    late = np.r_[np.zeros(int(0.045 * SR)), v[: 20 * SR]].astype(np.float32)
    tr = pitch.track(late, SR)
    phr = singing.phrases(tr["rms"])
    assert len(phr) >= 3
    shifts = singing.tighten(singing._onset_env(singing._to16k(late)), phr, 0.0, singing.grid(a))
    moved = [s for s in shifts if s]
    assert moved and all(-0.06 <= s <= -0.03 for s in moved), shifts


def _wait(c, sid, timeout=300):
    t = time.time()
    while time.time() - t < timeout:
        d = c.get(f"/api/singing/{sid}").json()
        j = d.get("job") or {}
        if j.get("status") in ("done", "error"):
            assert j["status"] == "done", j
            return d
        time.sleep(0.2)
    raise AssertionError("did not finish")


def test_singing_flow(data_dir, tmp_path, song):
    from fastapi.testclient import TestClient
    from composer.api import app
    inst, bpm, v, notes, bv = song
    c = TestClient(app)
    sid = c.post("/api/singing", json={"name": "First Take"}).json()["id"]
    assert c.post(f"/api/singing/{sid}/make").status_code == 400  # nothing there yet

    def up(slot, x, name):
        f = tmp_path / name
        audio_io.encode_audio(x if x.ndim == 2 else np.stack([x, x], 1), f, "flac")
        with open(f, "rb") as fh:
            r = c.post(f"/api/singing/{sid}/inputs/{slot}", files={"file": (name, fh, "audio/flac")})
        assert r.status_code == 200, r.text
        return r.json()
    up("inst", inst, "beat.flac")
    up("lead", np.r_[np.zeros(int(0.08 * SR)), v][: len(v)].astype(np.float32), "lead.flac")  # 80 ms latency
    d = up("bv1", (bv * 0.8).astype(np.float32), "bv.flac")
    assert set(d["inputs"]) == {"inst", "lead", "bv1"}
    assert c.post(f"/api/singing/{sid}/inputs/bv9", files={"file": ("x.flac", b"x", "audio/flac")}).status_code == 404

    c.post(f"/api/singing/{sid}/make")
    d = _wait(c, sid)
    r = d["result"]
    assert r["key"]["label"] == "C major" and abs(r["tempo"] - bpm) < 0.5
    lead = r["vocals"]["lead"]
    assert abs(lead["offset"] + 0.08) <= 0.02 and not lead["bleed"]
    assert abs(r["vocals"]["bv1"]["offset"]) <= 0.02
    assert abs(r["lufs"] - singing.TARGET_LUFS) < 0.5
    # the planted in-between note (bar 25, beat 2) and the wobbly one (bar 28, beat 1) were cut
    bar = 4 * 60 / bpm
    for b, q in ((25, 1), (28, 0)):
        t = b * bar + q * bar / 4 - 0.08
        assert any(cu["slot"] == "lead" and cu["start"] - 0.1 <= t <= cu["end"] for cu in r["cuts"]), (t, r["cuts"])
    assert len([cu for cu in r["cuts"] if cu["slot"] == "lead"]) <= 4
    mix = audio_io.decode(singing.out_file(sid, "mix.flac"))
    assert len(mix) == len(inst) and np.abs(mix).max() <= 10 ** (-0.9 / 20)
    # the vocal really is in the song and in tune: the tuned vocals file has notes near the key
    voc = audio_io.to_mono(audio_io.decode(singing.out_file(sid, "vocals.flac")))
    seg = voc[int(10 * SR): int(20 * SR)]
    after = pitch.plan(pitch.track(seg, SR)["f0"], 0, "major")["notes"]
    assert np.median([abs(n["off_cents"]) for n in after]) < 12
    for what, fmt in (("mix", "mp3"), ("mix", "wav"), ("vocals", "flac")):
        res = c.get(f"/api/singing/{sid}/download/{what}.{fmt}")
        assert res.status_code == 200 and len(res.content) > 10000
    assert c.get(f"/api/singing/{sid}/out/mix.json").status_code == 200

    # nudging the lead a beat later: the song is marked out of date, and the next make uses it
    d = c.patch(f"/api/singing/{sid}", json={"nudge": {"lead": 60 / bpm}, "settings": {"style": "hard"}}).json()
    assert d["stale"] and d["settings"]["style"] == "hard"
    c.post(f"/api/singing/{sid}/make")
    d = _wait(c, sid)
    assert not d["stale"] and abs(d["result"]["vocals"]["lead"]["offset"] - (60 / bpm - 0.08)) <= 0.02
    d = c.delete(f"/api/singing/{sid}/inputs/bv1").json()
    assert "bv1" not in d["inputs"] and d["stale"]
    assert c.delete(f"/api/singing/{sid}").json()["ok"]
