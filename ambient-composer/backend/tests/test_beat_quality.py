"""Picking the best take: the score prefers a clean, grooving beat over damaged copies of it, and the
light mastering lands at the target loudness without squashing."""
import numpy as np
import pytest

import make_test_beats as mtb
from composer import audio_io, beat_quality as bq, beats, dsp

SR = audio_io.SR


@pytest.mark.parametrize("kind", ["trap", "house", "boombap"])
def test_clean_take_beats_damaged_ones(kind):
    x, bpm = mtb.song(kind, 60, seed=2)
    x = x / np.abs(x).max() * 0.8
    rng = np.random.default_rng(0)
    drop = x.copy()
    for s in range(5, 55, 9):
        drop[int(s * SR):int((s + 1.5) * SR)] *= 0.001
    bad = {"dropouts": drop, "hiss": x + rng.normal(0, 0.03, x.shape), "clipped": np.clip(x * 4, -1, 1),
           "dull": dsp.lowpass(x, 1200, 4), "smeared": dsp.lowpass(dsp.reverb(x, 6, 0.9), 3000),
           "phase": np.stack([x[:, 0], -x[:, 1]], 1)}
    good = bq.score(x, SR, bpm)
    assert not good["broken"]
    for name, y in bad.items():
        s = bq.score(y, SR, bpm)
        assert s["score"] < good["score"] - 3, (name, s, good)
    silent = bq.score(x * 1e-4, SR, bpm)
    assert silent["broken"] and silent["score"] == 0
    assert bq.score(np.full((SR * 10, 2), np.nan), SR)["broken"]
    scores = [bq.score(bad["hiss"], SR, bpm), silent, good]
    assert bq.best(scores) == 2 and bq.best([silent, scores[0]]) == 1


def test_polish_reaches_loudness_without_squashing():
    x, bpm = mtb.song("trap", 60, seed=3)
    x = (x / np.abs(x).max() * 0.3).astype(np.float32)
    y, info = beats.polish(x)
    assert abs(info["lufs"] - beats.POLISH_LUFS) < 1.0 and info["gain_db"] > 3
    up = np.abs(np.asarray(__import__("scipy.signal", fromlist=["x"]).resample_poly(y, 4, 1, axis=0))).max()
    assert 20 * np.log10(up) <= beats.POLISH_CEILING + 0.3
    # low end in mono: below 80 Hz the sides are nearly gone
    side = dsp.lowpass(((y[:, 0] - y[:, 1]) / 2)[:, None], 80, 4)
    mid = dsp.lowpass(((y[:, 0] + y[:, 1]) / 2)[:, None], 80, 4)
    assert np.sqrt(np.mean(side ** 2)) < 0.2 * np.sqrt(np.mean(mid ** 2)) + 1e-6
    # a hissy take gets its top end eased, a normal one doesn't
    assert info["top_cut_db"] == 0
    hissy = (x + np.random.default_rng(1).normal(0, 0.05, x.shape)).astype(np.float32)
    assert beats.polish(hissy)[1]["top_cut_db"] > 1


def test_notebook_carries_the_scorer():
    from composer import kaggle_live
    src = kaggle_live.worker_source("someone")
    compile(src, "worker", "exec")
    ns = {}
    i = src.index("SCORE_SRC = ")
    exec(src[i:src.index("\n", i)], ns)
    assert "def score(" in ns["SCORE_SRC"] and "acestep-v15-xl-turbo" in src and "PROGRESS" in src


@pytest.mark.parametrize("kind", ["trap", "house", "boombap"])
def test_a_song_with_sections_beats_one_loop(kind):
    """A take that loops one 8-bar idea for two minutes loses to a song whose parts change."""
    x, bpm = mtb.song(kind, 120, seed=2)
    x = x / np.abs(x).max() * 0.8
    bar = int(4 * 60 / bpm * SR)
    loop = np.tile(x[5 * bar:13 * bar], (len(x) // (8 * bar) + 1, 1))[:len(x)]
    song, looped = bq.score(x, SR, bpm), bq.score(loop, SR, bpm)
    assert looped["parts"]["structure"] < 0.1 < song["parts"]["structure"]
    assert looped["score"] < song["score"] - 5
