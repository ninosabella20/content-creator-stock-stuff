"""Reference-track profile on synthetic beats with known patterns (tools/make_test_beats.py)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import make_test_beats  # noqa: E402

from composer import reference  # noqa: E402


@pytest.fixture(scope="module")
def profiles():
    return {k: reference.profile(make_test_beats.pattern(k)[0])[0] for k in ("trap", "house", "boombap")}


def test_tempo_and_genre(profiles):
    for kind, bpm, genre in (("trap", 140, "Trap"), ("house", 124, "House"), ("boombap", 90, "Hip hop")):
        p = profiles[kind]
        assert abs(p["bpm"] - bpm) <= 2, kind
        assert p["genres"][0]["genre"] == genre, (kind, p["genres"])


def test_drum_pattern(profiles):
    t, h, b = (profiles[k]["drums"] for k in ("trap", "house", "boombap"))
    assert t["snare_spacing_beats"] >= 3.5 and t["hats_per_beat"] >= 3.3       # half-time clap, 16th hats
    assert h["kick_on_beats"] >= 0.9 and abs(h["snare_spacing_beats"] - 2) < 0.2  # four on the floor, 2 & 4
    assert b["swing"]["swung"] and abs(b["swing"]["ratio"] - 0.66) < 0.04     # swung 8ths
    assert not t["swing"]["swung"] and not h["swing"]["swung"]


def test_harmony_and_wording(profiles):
    for p in profiles.values():
        assert p["chord_loop"] == ["Am", "F", "G", "Em"]
        assert p["key"] in ("A minor", "C major")  # relative keys share every note
    assert "heavy 808 sub-bass" in profiles["trap"]["suggested"]["instruments"]
    assert "half-time clap/snare" in profiles["trap"]["suggested"]["instruments"]
    assert "four-on-the-floor kick" in profiles["house"]["suggested"]["instruments"]
    assert "swung" in profiles["boombap"]["suggested"]["description"]
    assert "chord loop Am – F – G – Em" in profiles["house"]["suggested"]["description"]


def test_busiest_window_and_swing_helper():
    import numpy as np
    x = np.zeros((44100 * 60, 2), np.float32)
    x[44100 * 20: 44100 * 50] = 0.5
    s, e = reference.busiest_window(x)
    assert 44100 * 19 <= s <= 44100 * 21 and e - s == 44100 * 30
    T = 0.5
    straight = np.arange(0, 20, T / 2)
    swung = np.sort(np.concatenate([np.arange(0, 20, T), np.arange(0, 20, T) + 0.66 * T]))
    assert reference.swing_ratio(straight, T)["swung"] is False
    assert abs(reference.swing_ratio(swung, T)["ratio"] - 0.66) < 0.01
