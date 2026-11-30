import numpy as np
import pyloudnorm
import pytest

from composer import audio_io, dsp

SR = audio_io.SR


def tone(sec=5.0, f=220.0, amp=0.3):
    t = np.arange(int(sec * SR)) / SR
    x = (amp * np.sin(2 * np.pi * f * t)).astype(np.float32)
    return np.stack([x, x], axis=1)


def test_decode_all_formats(ost):
    for f in ost.iterdir():
        if f.suffix in (".wav", ".mp3", ".flac"):
            x = audio_io.decode(f)
            assert x.ndim == 2 and x.shape[1] == 2 and len(x) > SR * 10
            assert np.abs(x).max() <= 1.01


def test_rejects_non_audio(tmp_path):
    p = tmp_path / "x.mp3"
    p.write_text("not audio")
    with pytest.raises(audio_io.AudioError):
        audio_io.probe(p)


def test_rejects_silence(tmp_path):
    import soundfile as sf
    p = tmp_path / "silent.wav"
    sf.write(p, np.zeros((SR * 3, 2)), SR)
    with pytest.raises(audio_io.AudioError, match="silent"):
        audio_io.ingest(p, tmp_path / "c.npy", tmp_path / "p.mp3")


def test_streaming_loudness_matches_pyloudnorm():
    rng = np.random.default_rng(0)
    x = (rng.standard_normal((SR * 20, 2)) * 0.05).astype(np.float32)
    x[SR * 5:SR * 10] *= 4
    m = dsp.LoudnessMeter()
    for i in range(0, len(x), 12345):
        m.add(x[i:i + 12345])
    assert abs(m.integrated() - pyloudnorm.Meter(SR).integrated_loudness(x)) < 0.01


def test_limiter_respects_ceiling():
    x = tone(amp=1.8)
    y = dsp.limiter(x, -1.0)
    assert np.abs(y).max() <= 10 ** (-1 / 20) + 1e-6


def test_equal_power_crossfade_is_constant_power():
    a, b = dsp.equal_power_out(1000), dsp.equal_power_in(1000)
    assert np.allclose(a ** 2 + b ** 2, 1, atol=1e-5)


def test_paulstretch_length_and_level():
    x = tone(4)
    y = dsp.paulstretch(x, 6, out_len=SR * 24)
    assert len(y) == SR * 24
    assert 0.5 < np.sqrt((y ** 2).mean()) / np.sqrt((x ** 2).mean()) < 1.5


def test_reverb_tail_extends():
    x = tone(1)
    y = dsp.reverb(x, 2.0, 0.3, tail=True)
    assert len(y) > len(x) and np.abs(y[len(x) + SR // 2:]).max() > 1e-4


def test_decode_falls_back_when_soxr_is_missing(ost, monkeypatch):
    """Some FFmpeg builds (e.g. Homebrew) lack libsoxr: decoding must still work."""
    monkeypatch.setattr(audio_io, "RESAMPLERS", ["resampler=not_available_engine", audio_io.RESAMPLERS[1]])
    monkeypatch.setattr(audio_io, "_RESAMPLER", None)
    f = next(p for p in ost.iterdir() if p.suffix == ".mp3")
    x = audio_io.decode(f)
    assert len(x) > SR * 10 and audio_io._RESAMPLER == audio_io.RESAMPLERS[1]
