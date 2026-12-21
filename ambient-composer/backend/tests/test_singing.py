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


def _between_harmonics_db(y, f_hz, a, b):
    """Energy between the harmonics against the energy on them (dB) for a steady note in [a, b)."""
    seg = y[a:b].astype(np.float64)
    X = np.abs(np.fft.rfft(seg * np.hanning(len(seg)))) ** 2
    df = SR / len(seg)
    on = off = 0.0
    for k in range(1, int(4000 / f_hz)):
        on += X[int(k * f_hz / df) - 2:int(k * f_hz / df) + 3].sum()
        m, w = (k + 0.5) * f_hz / df, int(0.25 * f_hz / df)
        off += X[int(m) - w:int(m) + w].sum()
    return 10 * np.log10(off / on)


def test_retune_tunes_cleanly_and_leaves_the_rest_exactly():
    """The Singing Studio's shifter: notes land on the key, the voice keeps its clean harmonics (the old
    grain-based shifter smeared noise between them: a rough, buzzy, choppy sound), and wherever nothing
    is corrected the vocal comes out sample for sample as it went in."""
    x = _sung([60, 62, 64, 65, 67], detune=0.4)
    tr = pitch.track(x, SR)
    p = pitch.plan(tr["f0"], 0, "major", hardness=0.5)
    y = pitch.retune(x, SR, tr["f0"], p["correction"])
    assert len(y) == len(x)
    after = pitch.plan(pitch.track(y, SR)["f0"], 0, "major")["notes"]
    assert len(after) >= 4 and all(abs(n["off_cents"]) <= 10 for n in after), after
    assert abs(20 * np.log10(np.std(y) / np.std(x))) < 0.5
    # a steady note moved by a third of a semitone: harmonics as clean as a voice sung there
    t = np.arange(int(1.2 * SR)) / SR
    v = mtb._voice(np.full(len(t), 57.0)).astype(np.float32)
    f0 = pitch.track(v, SR)["f0"]
    c = np.full(len(f0), 0.33)
    a, b = int(0.3 * SR), int(0.9 * SR)
    f_new = 440 * 2 ** ((57.33 - 69) / 12)
    clean = _between_harmonics_db(pitch.retune(v, SR, f0, c), f_new, a, b)
    grainy = _between_harmonics_db(pitch.psola(v, SR, f0, c), f_new, a, b)
    ref = _between_harmonics_db(mtb._voice(np.full(len(t), 57.33)).astype(np.float32), f_new, a, b)
    assert clean < ref + 3 and clean < grainy - 3, (clean, grainy, ref)
    # corrected for a moment in the middle: before it, and a moment after, nothing changed at all
    c = np.zeros(len(tr["f0"]))
    c[100:140] = 0.5
    y = pitch.retune(x, SR, tr["f0"], c)
    assert np.array_equal(y[: int(0.95 * SR)], x[: int(0.95 * SR)])
    assert np.array_equal(y[int(2.3 * SR):], x[int(2.3 * SR):])


def test_fast_runs_are_not_cut_as_unsteady():
    """A quick run of notes with leaps moves the pitch as fast as a voice hunting for the note, but it
    settles on each note: it is singing, and cutting it leaves holes (the choppy sound).
    (Up to ~7 notes a second; faster than that the tracker can't tell it from a voice hunting.)"""
    run = [57, 61, 64, 61, 57, 61, 64, 69, 64, 61, 57]
    for glide in (0.03, 0.05):
        curve = np.concatenate([np.r_[np.linspace(a, b, int(glide * SR)), np.full(int(0.1 * SR), b)]
                                for a, b in zip([run[0]] + run[:-1], run)])
        x = mtb._voice(np.r_[np.full(int(0.4 * SR), 57.0), curve, np.full(int(0.4 * SR), 57.0)]).astype(np.float32)
        p = pitch.plan(pitch.track(x, SR)["f0"], 9, "major", strictness="gentle")
        assert not p["cut"].any(), [n for n in p["notes"] if n["cut"]]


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


def test_tracker_slips_dont_chop_the_line():
    """pYIN drops out for a few frames, or jumps an octave, on real voices. Those slips must not
    become holes in the tuning or wrongly cut notes (the 'choppy' sound)."""
    x = _sung([60, 62, 64, 65, 67, 65, 64, 62], detune=0.3, dur=0.6)
    f0 = pitch.track(x, SR)["f0"]
    rng = np.random.default_rng(3)
    slipped = f0.copy()
    for i in rng.choice(np.flatnonzero(~np.isnan(f0))[10:-10], 25, replace=False):
        if rng.random() < 0.7:
            slipped[i: i + rng.integers(1, 6)] = np.nan
        else:
            slipped[i: i + 3] *= 2
    p = pitch.plan(slipped, 0, "major", hardness=0.9, strictness="gentle")
    assert not any(n["cut"] for n in p["notes"]), p["notes"]
    assert len(p["notes"]) <= 10  # still the eight notes, not dozens of fragments
    y = pitch.apply_cut(pitch.psola(x, SR, slipped, p["correction"]), SR, p["cut"])
    # no holes: inside the sung line the level never drops 6 dB below the input's
    hop = SR // 100
    m = len(x) // hop
    lv = lambda s: 20 * np.log10(np.sqrt((s[: m * hop].reshape(m, hop) ** 2).mean(1)) + 1e-6)
    assert ((lv(y) < lv(x) - 6)[5:-5]).sum() == 0
    # and every note is still tuned
    after = pitch.plan(pitch.track(y, SR)["f0"], 0, "major")["notes"]
    assert all(abs(n["off_cents"]) <= 15 for n in after), after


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


def test_take_recorded_in_the_page_uses_the_recording_clock(song):
    inst, bpm, v, _, _ = song
    a, chroma, oi = _ia(inst, bpm)
    # punch-in at 0:20 with a 1 s pre-roll: the take's first sample is at 19.0 s in the song
    take = np.r_[np.zeros(SR), v[20 * SR: 45 * SR]].astype(np.float32)
    tr = pitch.track(take, SR)
    vp = {"f0": tr["f0"], "rms": tr["rms"]}
    ov = singing._onset_env(singing._to16k(take))
    for clock_error in (0.0, 0.045, -0.06):  # the browser can't see all of the sound card's delay
        p = singing.place_vocal(vp, ov, a, chroma, oi, known=19.0 + clock_error)
        assert abs(p["offset"] - 19.0) <= 0.02 and p["sure"] and not p["alternatives"], (clock_error, p)
        assert "recorded here" in p["how"]


def test_recorded_take_through_the_api(data_dir, tmp_path, song):
    from fastapi.testclient import TestClient
    from composer.api import app
    inst, _, v, _, _ = song
    c = TestClient(app)
    sid = c.post("/api/singing", json={"name": "Booth"}).json()["id"]
    f = tmp_path / "beat.flac"
    audio_io.encode_audio(inst, f, "flac")
    with open(f, "rb") as fh:
        c.post(f"/api/singing/{sid}/inputs/inst", files={"file": ("beat.flac", fh, "audio/flac")})
    take = np.r_[np.zeros(SR), v[30 * SR: 50 * SR]].astype(np.float32)
    f = tmp_path / "take.wav"
    audio_io.encode_audio(np.stack([take, take], 1), f, "wav")
    with open(f, "rb") as fh:
        r = c.post(f"/api/singing/{sid}/inputs/inst", files={"file": ("take.wav", fh, "audio/wav")},
                   data={"recorded_offset": "29.0"})
    assert r.status_code == 400  # the beat can't be "recorded"
    with open(f, "rb") as fh:
        d = c.post(f"/api/singing/{sid}/inputs/lead", files={"file": ("take.wav", fh, "audio/wav")},
                   data={"recorded_offset": "29.03"}).json()
    assert d["inputs"]["lead"]["recorded"]["offset"] == 29.03 and d["inputs"]["lead"]["name"].startswith("Recorded")
    c.post(f"/api/singing/{sid}/make")
    d = _wait(c, sid)
    lead = d["result"]["vocals"]["lead"]
    assert abs(lead["offset"] - 29.0) <= 0.02 and "recorded here" in lead["how"] and not lead["bleed"]
    assert lead["lost_start"] == 0  # the silent pre-roll isn't "lost singing"

    # the finished song can go on an album, kept as it is (no cutting through the lyrics)
    src = c.get("/api/albums/song-sources").json()
    assert any(s["sid"] == sid and abs(s["duration"] - d["result"]["duration"]) < 0.01 for s in src)
    aid = c.post("/api/albums", json={"title": "With Vocals"}).json()["id"]
    al = c.post(f"/api/albums/{aid}/tracks", json={"items": [{"sid": sid}]}).json()
    t = al["tracks"][0]
    assert t["vocals"] and t["trim"] is False
    c.post(f"/api/albums/{aid}/plan", json={"seed": 1})
    t0 = time.time()
    while time.time() - t0 < 240:
        al = c.get(f"/api/albums/{aid}").json()
        if (al.get("job") or {}).get("status") in ("done", "error"):
            break
        time.sleep(0.2)
    assert al["job"]["status"] == "done", al["job"]
    ch = al["plan"]["tracks"][t["id"]]["choice"]
    assert ch["kind"] == "asis" and abs(ch["length"] - d["result"]["duration"]) <= 1.5


def test_trim_the_beat_before_the_vocals(data_dir, tmp_path):
    from fastapi.testclient import TestClient
    from composer.api import app
    inst, bpm = mtb.song("house", 300, 7)
    c = TestClient(app)
    sid = c.post("/api/singing", json={"name": "Trimmed"}).json()["id"]
    assert c.get(f"/api/singing/{sid}/trim").status_code == 400  # no beat yet

    def up(slot, x, name):
        f = tmp_path / name
        audio_io.encode_audio(x if x.ndim == 2 else np.stack([x, x], 1), f, "flac")
        with open(f, "rb") as fh:
            r = c.post(f"/api/singing/{sid}/inputs/{slot}", files={"file": (name, fh, "audio/flac")})
        return r
    up("inst", inst, "beat.flac")
    full = len(inst) / SR
    t = c.get(f"/api/singing/{sid}/trim").json()
    assert abs(t["full"] - full) < 0.1 and not t["locked"] and t["current"] is None
    lens = [o["length"] for o in t["options"]]
    assert lens and all(160 <= n <= 420 and n < full for n in lens)
    pick = min(lens, key=lambda n: abs(n - 210))
    d = c.post(f"/api/singing/{sid}/trim", json={"length": pick}).json()
    i = d["inputs"]["inst"]
    assert i["trim"]["length"] == pick and abs(i["duration"] - pick) <= 1.0 and i["name"] == "beat"
    y = singing._load_input(sid, "inst")
    assert np.abs(y[-int(0.3 * SR):]).max() < 0.01  # rings out to silence, no hard stop
    assert c.get(f"/api/singing/{sid}/trim").json()["current"]["length"] == pick
    # retrimming starts from the full beat, not the trimmed one
    other = max(lens)
    d = c.post(f"/api/singing/{sid}/trim", json={"length": other}).json()
    assert abs(d["inputs"]["inst"]["duration"] - other) <= 1.0
    assert c.post(f"/api/singing/{sid}/trim", json={"length": 1}).status_code == 400
    # vocals lock it: they're placed on the beat as it is
    v, _ = mtb.singer("house", 40, 7)
    assert up("lead", v, "lead.flac").status_code == 200
    assert c.get(f"/api/singing/{sid}/trim").json()["locked"]
    r = c.post(f"/api/singing/{sid}/trim", json={"length": pick})
    assert r.status_code == 400 and "before adding vocals" in r.json()["detail"]
    c.delete(f"/api/singing/{sid}/inputs/lead")
    # back to the full beat
    d = c.post(f"/api/singing/{sid}/trim", json={"length": None}).json()
    assert "trim" not in d["inputs"]["inst"] and abs(d["inputs"]["inst"]["duration"] - full) < 0.1
    assert not singing._input_path(sid, "inst_full", "npy").exists()
