"""Clean Up: vocal faults (cracks, dropouts, clicks, warble) are repaired and the music is untouched."""
import time

import numpy as np

import make_test_beats as mtb
from composer import audio_io, cleanup, pitch, separation, vocal_repair

SR = audio_io.SR
NOTES = [57, 60, 62, 64, 62, 60, 59, 57, 60, 64]
NOTE, GAP = 0.7, 0.15
CRACKS = [(3.0, 0.08, 4), (5.6, 0.12, 7)]   # start, length, semitones the voice jumps
DROPS = [(2.3, 0.04), (4.5, 0.03), (7.1, 0.05)]
CLICKS = [0.5, 3.9, 6.3, 8.0]
CHOPS = [(1.15, 0.07, 10), (1.9, 0.1, 9), (3.55, 0.08, 12), (6.05, 0.06, 10), (7.85, 0.09, 11)]  # start, length, dB


def _voice(faults: bool, chops: bool = False):
    curve, env = [], []
    for m in NOTES:
        t = np.arange(int(NOTE * SR)) / SR
        curve.append(m + 0.3 * np.sin(2 * np.pi * 5.5 * t) * np.clip(t / 0.25, 0, 1))
        env.append(np.minimum(1, t / 0.03) * np.minimum(1, (NOTE - t) / 0.05))
        curve.append(np.full(int(GAP * SR), m))
        env.append(np.zeros(int(GAP * SR)))
    curve, env = np.concatenate(curve), np.concatenate(env)
    if faults:
        for t0, L, st in CRACKS:
            curve[int(t0 * SR):int((t0 + L) * SR)] += st
    x = (mtb._voice(curve, seed=1, breath=0.03) * env).astype(np.float32)
    if chops:  # the level drops away abruptly for a moment mid-note and comes straight back
        for t0, L, db in CHOPS:
            x[int(t0 * SR):int((t0 + L) * SR)] *= np.float32(10 ** (-db / 20))
    if faults:
        for t0, L in DROPS:
            x[int(t0 * SR):int((t0 + L) * SR)] = 0
        for t0 in CLICKS:
            a = int(t0 * SR)
            x[a:a + 30] += np.random.default_rng(int(t0 * 10)).uniform(-0.5, 0.5, 30).astype(np.float32)
    return np.stack([x, 0.95 * x], 1)


def _note_at(t):
    return NOTES[int(t // (NOTE + GAP))]


def _lv(x, t0, t1):
    a, b = int(t0 * SR), int(t1 * SR)
    return 10 * np.log10(np.mean(x[a:b, 0].astype(np.float64) ** 2) + 1e-12)


def test_planted_faults_are_repaired():
    x = _voice(True, True)
    y, rep = vocal_repair.repair(x, "medium")
    assert y.shape == x.shape
    kinds = rep["counts"]
    assert kinds == {"crack": 2, "chop": 5, "dropout": 3, "click": 4}, rep["events"]
    # choppy spots: the level is brought back up to the voice around it
    for t0, L, db in CHOPS:
        around = (_lv(y, t0 - 0.04, t0) + _lv(y, t0 + L, t0 + L + 0.04)) / 2
        assert _lv(x, t0, t0 + L) < around - db + 3
        assert _lv(y, t0 + 0.01, t0 + L - 0.01) > around - 3.5, (t0, _lv(y, t0, t0 + L), around)
    # dropouts: the hole is filled to the level of the voice around it
    for t0, L in DROPS:
        around = (_lv(y, t0 - 0.05, t0) + _lv(y, t0 + L, t0 + L + 0.05)) / 2
        assert _lv(x, t0, t0 + L) < around - 40
        assert _lv(y, t0 + 0.005, t0 + L - 0.005) > around - 6, (t0, _lv(y, t0, t0 + L), around)
    # cracks: the pitch is back on the note
    f0 = pitch.track(y[:, 0], SR)["f0"]
    for t0, L, st in CRACKS:
        seg = f0[int(t0 * 100) + 1:int((t0 + L) * 100) - 1]
        sung = np.nanmedian(pitch.hz_to_midi(seg))
        assert abs(sung - _note_at(t0)) < 0.6, (t0, sung)
    # clicks: their crackle is gone (> 12 dB down), the voice around them is not
    from scipy import signal
    sos = signal.butter(4, 3000, "high", fs=SR, output="sos")
    hx, hy = signal.sosfiltfilt(sos, x[:, 0]), signal.sosfiltfilt(sos, y[:, 0])
    for t0 in CLICKS:
        a = int(t0 * SR)
        assert np.abs(hy[a:a + 30]).max() < np.abs(hx[a:a + 30]).max() / 4


def test_a_clean_voice_is_left_alone():
    x = _voice(False)
    for strength in ("light", "medium", "strong"):
        y, rep = vocal_repair.repair(x, strength)
        assert rep["counts"] == {"crack": 0, "chop": 0, "dropout": 0, "click": 0}, (strength, rep["events"])
        d = 20 * np.log10(np.sqrt(np.mean((y - x) ** 2)) / np.sqrt(np.mean(x ** 2)) + 1e-12)
        assert d < -20, (strength, d)
    # unshifted stretches come out of the pitch shifter sample for sample
    f0 = vocal_repair.bridge(pitch.track(x[:, 0], SR)["f0"])
    c = np.zeros(len(f0))
    c[100:140] = 1.5
    y = pitch.psola(x[:, 0].astype(np.float64), SR, f0, c, mend=False)
    assert np.abs(y[int(2.5 * SR):int(4.0 * SR)] - x[int(2.5 * SR):int(4.0 * SR), 0]).max() < 1e-5


def test_warble_is_smoothed_but_vibrato_kept():
    # hard auto-tune: the pitch snaps 2 semitones every 150 ms
    t = np.arange(int(2.0 * SR)) / SR
    steps = 60 + 2 * (np.floor(t / 0.15) % 2)
    vib = 60 + 0.4 * np.sin(2 * np.pi * 5.5 * t)
    p = vocal_repair.STRENGTHS["strong"]  # only Strong smooths warble
    for curve, want in ((steps, True), (vib, False)):
        x = mtb._voice(curve).astype(np.float32)
        f0 = pitch.track(x, SR)["f0"]
        corr, _, secs = vocal_repair.pitch_plan(f0, p)
        assert (secs > 0.5) == want, (want, secs)
        _, _, secs = vocal_repair.pitch_plan(f0, vocal_repair.STRENGTHS["medium"])
        assert secs == 0


def _wait(c, cid, limit=300):
    t0 = time.time()
    while time.time() - t0 < limit:
        s = c.get(f"/api/cleanup/{cid}").json()
        if s["status"] in ("done", "error"):
            return s
        time.sleep(0.3)
    raise TimeoutError


def test_api_flow_keeps_the_music(data_dir, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from composer.api import app
    from scipy import signal
    voc = _voice(True, True)
    inst, _ = mtb.song("trap", len(voc) / SR + 0.5, 3)
    inst = (inst[: len(voc)] * 0.6).astype(np.float32)
    mix = inst + voc
    # a real split leaves some drums and music in the vocal stem
    hp = signal.sosfiltfilt(signal.butter(2, 2000, "high", fs=SR, output="sos"), inst, axis=0)
    est = (voc + 0.15 * hp + 0.04 * inst).astype(np.float32)
    calls = []

    def fake_separate(x, quality="best", progress=None):
        calls.append(len(x))
        v = est[: len(x)]
        return x - v, v  # like the real engines: the two stems add up to the mix exactly
    monkeypatch.setattr(separation, "separate", fake_separate)
    monkeypatch.setattr(separation, "engine_installed", lambda q: True)
    f = tmp_path / "song.flac"
    audio_io.encode_audio(mix, f, "flac")
    c = TestClient(app)
    r = c.post("/api/cleanup", files=[("files", ("My Song.flac", f.read_bytes()))], data={"strength": "medium"}).json()
    assert r["results"][0]["ok"]
    cid = r["results"][0]["song"]["id"]
    s = _wait(c, cid)
    assert s["status"] == "done", s
    assert s["report"]["counts"] == {"crack": 2, "chop": 5, "dropout": 3, "click": 4}, s["report"]["events"]
    orig = audio_io.decode(cleanup.file(cid, "original", "flac"))
    out = audio_io.decode(cleanup.file(cid, "cleaned", "flac"))
    assert out.shape == orig.shape
    # wherever nobody is singing, the song is the original (24-bit FLAC rounding only)
    from scipy.ndimage import binary_dilation, uniform_filter1d
    sung = binary_dilation(uniform_filter1d(np.abs(_voice(False)[:, 0]), 441) > 1e-3, iterations=2205)
    assert np.abs(out[~sung] - orig[~sung]).max() < 1e-4
    # and away from the fixes the song is the original (24-bit FLAC rounding only)
    quiet = np.ones(len(orig), bool)
    for e in s["report"]["events"]:
        quiet[max(0, int((e["time"] - 0.1) * SR)):int((e["end"] + 0.1) * SR)] = False
    assert np.abs(out[quiet] - orig[quiet]).max() < 0.02
    # a new strength reuses the vocal split
    c.post(f"/api/cleanup/{cid}/clean", json={"strength": "strong"})
    s = _wait(c, cid)
    assert s["status"] == "done" and s["strength"] == "strong" and len(calls) == 1
    for fmt in ("mp3", "wav", "flac"):
        d = c.get(f"/api/cleanup/{cid}/download.{fmt}")
        from urllib.parse import unquote
        assert d.status_code == 200 and f"My Song (Cleaned).{fmt}" in unquote(d.headers["content-disposition"])
    # a vocal on its own: no separation at all
    g = tmp_path / "vocal.flac"
    audio_io.encode_audio(voc, g, "flac")
    r = c.post("/api/cleanup", files=[("files", ("vocal.flac", g.read_bytes()))], data={"kind": "vocals"}).json()
    s = _wait(c, r["results"][0]["song"]["id"])
    assert s["status"] == "done" and s["report"]["counts"]["dropout"] == 3 and len(calls) == 1
    # a clean song with drum bleed in its vocal stem comes back unchanged
    calls.clear()
    est = (_voice(False) + 0.15 * hp + 0.04 * inst).astype(np.float32)
    mix = inst + _voice(False)
    audio_io.encode_audio(mix, f, "flac")
    r = c.post("/api/cleanup", files=[("files", ("Clean.flac", f.read_bytes()))], data={"strength": "strong"}).json()
    cid2 = r["results"][0]["song"]["id"]
    s = _wait(c, cid2)
    assert s["status"] == "done" and s["report"]["counts"] == {"crack": 0, "chop": 0, "dropout": 0, "click": 0}, s["report"]
    a = audio_io.decode(cleanup.file(cid2, "original", "flac"))
    b = audio_io.decode(cleanup.file(cid2, "cleaned", "flac"))
    assert np.abs(a - b).max() < 1e-3
    assert c.delete(f"/api/cleanup/{cid}").json()["ok"]
    assert c.get(f"/api/cleanup/{cid}").status_code == 404


def test_words_and_quick_notes_are_left_alone():
    """A voice singing words: "t"/"k" closures with their burst of air, "s"/"sh" hiss, nasals, and a
    hard-tuned quick neighbour note that snaps away and back. None of it is a fault."""
    import cleanup_bench as bench
    sylls = [(0.3, 0.8, 60, "a", ""), (0.8, 1.3, 60, "e", "t"), (1.3, 1.8, 60, "o", "s"),
             (1.8, 2.3, 60, "a", "k"), (2.3, 2.8, 60, "i", "sh"), (2.8, 3.3, 60, "a", "n"),
             (3.3, 3.43, 64, "a", ""), (3.43, 4.2, 60, "a", ""), (4.2, 4.31, 57, "a", ""),
             (4.31, 5.2, 60, "o", "")]
    for tuned in (False, True):
        v, _ = bench.sing(sylls, 5.6, seed=3, tuned=tuned)
        x = np.stack([v, v], 1)
        for strength in ("light", "medium"):
            y, rep = vocal_repair.repair(x, strength)
            assert rep["events"] == [], (tuned, strength, rep["events"])


def test_a_flickering_note_is_evened_out():
    """A held note whose level is gated down and up 12 times a second (a glitchy export or stream, an
    overdone gate) comes back steady. Vibrato's own level wobble is left alone."""
    t = np.arange(int(2.4 * SR)) / SR
    curve = 60 + 0.3 * np.sin(2 * np.pi * 5.5 * t) * np.clip((t - 0.2) / 0.2, 0, 1)
    env = np.minimum(1, t / 0.03) * np.minimum(1, (t[-1] - t) / 0.05)
    clean = (mtb._voice(curve, seed=2, breath=0.02) * env).astype(np.float32)
    a, b = int(0.8 * SR), int(1.4 * SR)
    sq = np.clip(3 * np.sin(2 * np.pi * 12 * t[: b - a]), -1, 1) * 0.5 + 0.5
    bad = clean.copy()
    bad[a:b] *= (10 ** (-10 * (1 - sq) / 20)).astype(np.float32)
    x = np.stack([bad, bad], 1)
    y, rep = vocal_repair.repair(x, "medium")
    assert [e for e in rep["events"] if e["kind"] == "chop" and 0.75 < e["time"] < 1.45], rep["events"]
    hop = int(0.005 * SR)

    def ripple(z):  # spread (dB) of the 5-ms level across the gated stretch
        n = (b - a) // hop
        lv = 10 * np.log10((z[a:a + n * hop].astype(np.float64) ** 2).reshape(n, hop).mean(1) + 1e-12)
        return float(np.percentile(lv, 90) - np.percentile(lv, 10))
    assert ripple(y[:, 0]) < ripple(bad) - 5 and ripple(y[:, 0]) < ripple(clean) + 3
    # the same note without the gating: nothing to do
    _, rep = vocal_repair.repair(np.stack([clean, clean], 1), "medium")
    assert rep["events"] == [], rep["events"]


def test_benchmark_regression(tmp_path, monkeypatch):
    """Four songs of tools/cleanup_bench.py at Medium: every kind of fault is mostly found and
    clearly improved, and nothing else in the song changes."""
    import cleanup_bench as bench
    monkeypatch.setattr(bench, "CACHE", tmp_path)
    res = [bench.run_case((i, "medium", {})) for i in range(4)]
    s = bench.summarize(res)
    assert s["false_per_min"] == 0, s
    assert s["harm_db"] < -60 and s["clean_db"] < -60, s
    assert s["all"]["found"] >= 0.75 and s["all"]["fix"] >= 6.5, s
