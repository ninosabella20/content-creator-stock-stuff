"""Traditional audio processing (no AI): fades, filters, reverb, delay, stereo
width, time-stretch textures, limiting and loudness measurement.

All functions take/return float32 arrays shaped (n, 2) at 44.1 kHz unless noted.
"""
from __future__ import annotations

import numpy as np
from scipy import signal
from scipy.ndimage import minimum_filter1d, uniform_filter1d

from .audio_io import SR

_IR_CACHE: dict[tuple, np.ndarray] = {}


def stereo(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float32)
    return np.stack([x, x], axis=1) if x.ndim == 1 else x


# ------------------------------------------------------------------- fades
def equal_power_in(n: int) -> np.ndarray:
    return np.sin(np.linspace(0, np.pi / 2, max(1, n), dtype=np.float32))


def equal_power_out(n: int) -> np.ndarray:
    return np.cos(np.linspace(0, np.pi / 2, max(1, n), dtype=np.float32))


def apply_fade(x: np.ndarray, start: int, n: int, direction: str, shape: str = "equal_power") -> None:
    """In-place fade over x[start:start+n]; samples beyond a fade-out are zeroed."""
    start = max(0, start)
    n = max(0, min(n, len(x) - start))
    if direction == "in":
        x[:start] = 0
        if n:
            curve = equal_power_in(n) if shape == "equal_power" else np.linspace(0, 1, n, dtype=np.float32) ** 2
            x[start:start + n] *= curve[:, None]
    else:
        if n:
            curve = equal_power_out(n) if shape == "equal_power" else (1 - np.linspace(0, 1, n, dtype=np.float32)) ** 2
            x[start:start + n] *= curve[:, None]
        x[start + n:] = 0


# ----------------------------------------------------------------- filters
def _sos(kind: str, freq: float, order: int = 2) -> np.ndarray:
    return signal.butter(order, freq, btype=kind, fs=SR, output="sos")


def lowpass(x: np.ndarray, freq: float, order: int = 2) -> np.ndarray:
    return signal.sosfilt(_sos("lowpass", freq, order), x, axis=0).astype(np.float32)


def highpass(x: np.ndarray, freq: float, order: int = 2) -> np.ndarray:
    return signal.sosfilt(_sos("highpass", freq, order), x, axis=0).astype(np.float32)


def high_shelf_cut(x: np.ndarray, freq: float, db: float) -> np.ndarray:
    """Simple shelf: blend with a low-passed copy (db < 0 darkens)."""
    g = 10 ** (db / 20)
    lp = lowpass(x, freq, 1)
    return (lp + (x - lp) * g).astype(np.float32)


# ------------------------------------------------------------------ reverb
def synth_ir(seconds: float, predelay: float = 0.02, damping: float = 0.5, seed: int = 11) -> np.ndarray:
    """Stereo hall-like impulse response: decorrelated noise with faster decay in
    the highs (damping), a few early reflections and a short pre-delay."""
    key = (round(seconds, 2), round(predelay, 3), round(damping, 2), seed)
    if key in _IR_CACHE:
        return _IR_CACHE[key]
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    t = np.arange(n) / SR
    noise = rng.standard_normal((n, 2)).astype(np.float32)
    low = lowpass(noise, 500, 2)
    high = highpass(noise, 3500, 2)
    mid = noise - low - high
    decay = lambda T: np.exp(-6.9 * t / max(0.05, T))[:, None].astype(np.float32)  # noqa: E731
    ir = low * decay(seconds * 1.05) + mid * decay(seconds * 0.85) + \
        high * decay(seconds * (0.85 - 0.55 * damping)) * 0.7
    # gentle onset so the tail blooms rather than clicks
    ir[: int(0.03 * SR)] *= np.linspace(0, 1, int(0.03 * SR))[:, None]
    for d, g, pan in ((0.011, 0.5, 0.2), (0.019, 0.4, 0.8), (0.027, 0.35, 0.4), (0.041, 0.3, 0.7)):
        i = int(d * SR)
        ir[i, 0] += g * (1 - pan)
        ir[i, 1] += g * pan
    pd = int(predelay * SR)
    ir = np.concatenate([np.zeros((pd, 2), np.float32), ir])
    ir /= np.sqrt((ir ** 2).sum(axis=0, keepdims=True)) + 1e-9
    _IR_CACHE[key] = ir.astype(np.float32)
    return _IR_CACHE[key]


def reverb(x: np.ndarray, seconds: float = 3.5, wet: float = 0.2, predelay: float = 0.025,
           damping: float = 0.5, tail: bool = False) -> np.ndarray:
    """Convolution reverb. Returns len(x) samples, or len(x)+IR if ``tail``."""
    if wet <= 0:
        return x if not tail else np.concatenate([x, np.zeros((int(seconds * SR), 2), np.float32)])
    ir = synth_ir(seconds, predelay, damping)
    # keep the low end of the wet signal clean (less mud)
    src = highpass(x, 160, 1)
    w = np.stack([signal.oaconvolve(src[:, c], ir[:, c]) for c in range(2)], axis=1).astype(np.float32)
    n = len(x) + (len(ir) if tail else 0)
    out = np.zeros((n, 2), np.float32)
    out[: len(x)] = x * (1 - 0.5 * wet)
    m = min(n, len(w))
    out[:m] += w[:m] * wet * 1.4
    return out


# ------------------------------------------------------------------- delay
def delay(x: np.ndarray, time_s: float = 0.42, feedback: float = 0.38, wet: float = 0.12,
          taps: int = 6) -> np.ndarray:
    """Ping-pong delay; each repeat is darker than the last (tape-like)."""
    if wet <= 0:
        return x
    out = x.copy()
    mono = x.mean(axis=1)
    rep = mono
    d = int(time_s * SR)
    for k in range(1, taps + 1):
        rep = signal.sosfilt(_sos("lowpass", max(1200, 6000 - 700 * k), 1), rep).astype(np.float32)
        g = wet * feedback ** (k - 1)
        off = d * k
        if off >= len(x):
            break
        ch = 0 if k % 2 else 1
        out[off:, ch] += rep[: len(x) - off] * g
        out[off:, 1 - ch] += rep[: len(x) - off] * g * 0.35
    return out


# ------------------------------------------------------------------- space
def widen(x: np.ndarray, amount: float = 1.2) -> np.ndarray:
    """Mid/side width above ~200 Hz (bass stays centred)."""
    if abs(amount - 1) < 1e-3:
        return x
    low = lowpass(x, 200, 2)
    hi = x - low
    m = (hi[:, 0] + hi[:, 1]) * 0.5
    s = (hi[:, 0] - hi[:, 1]) * 0.5 * amount
    hi2 = np.stack([m + s, m - s], axis=1)
    lm = low.mean(axis=1, keepdims=True)
    return (hi2 + lm).astype(np.float32)


# ------------------------------------------------------------- textures
def paulstretch(x: np.ndarray, stretch: float, out_len: int | None = None,
                window_s: float = 0.37, seed: int = 3) -> np.ndarray:
    """Extreme time-stretch (Paul Nasca's algorithm) for sustained ambient beds.

    Keeps the harmonic colour and timbre of the source while dissolving rhythm and
    articulation. Pure DSP: no new musical material is invented.
    """
    x = stereo(x)
    N = int(2 ** np.round(np.log2(window_s * SR)))
    N = max(1024, N)
    if len(x) < N + 1:
        x = np.concatenate([x, np.zeros((N + 1 - len(x), 2), np.float32)])
    if out_len is None:
        out_len = int(len(x) * stretch)
    w = (1 - np.linspace(-1, 1, N) ** 2) ** 1.25
    w = w.astype(np.float32)
    hop_out = N // 2
    hop_in = hop_out / stretch
    nframes = int(np.ceil(out_len / hop_out)) + 2
    rng = np.random.default_rng(seed)
    out = np.zeros((nframes * hop_out + N, 2), np.float32)
    maxpos = len(x) - N - 1
    for c0 in range(0, nframes, 64):
        idx = np.arange(c0, min(nframes, c0 + 64))
        pos = np.minimum((idx * hop_in).astype(int), maxpos)
        frames = x[pos[:, None] + np.arange(N)[None, :]]  # (f, N, 2)
        frames = frames * w[None, :, None]
        spec = np.abs(np.fft.rfft(frames, axis=1))
        ph = rng.uniform(0, 2 * np.pi, (len(idx), spec.shape[1], 1)).astype(np.float32)
        # mostly shared phase across channels keeps the image stable but wide
        ph2 = np.concatenate([ph, ph + rng.uniform(-0.6, 0.6, ph.shape).astype(np.float32)], axis=2)
        y = np.fft.irfft(spec * np.exp(1j * ph2), n=N, axis=1).astype(np.float32)
        y *= w[None, :, None]
        for k, f in enumerate(idx):
            o = f * hop_out
            out[o:o + N] += y[k]
    out = out[N // 2: N // 2 + out_len]
    rin = np.sqrt((x ** 2).mean()) + 1e-9
    rout = np.sqrt((out ** 2).mean()) + 1e-9
    return (out * (rin / rout)).astype(np.float32)


_STRETCH_FILTER: str | None = None


def time_stretch(x: np.ndarray, rate: float) -> np.ndarray:
    """Pitch-preserving tempo change (rate > 1 = faster). Uses FFmpeg's rubberband
    filter when available (best quality), otherwise atempo. Used for small (<= 6 %)
    beat-matching nudges only."""
    import subprocess
    global _STRETCH_FILTER
    if _STRETCH_FILTER is None:
        p = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True)
        _STRETCH_FILTER = "rubberband" if " rubberband " in p.stdout else "atempo"
    af = f"rubberband=tempo={rate:.6f}:transients=crisp:pitchq=quality" if _STRETCH_FILTER == "rubberband" \
        else f"atempo={rate:.6f}"
    p = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "f32le", "-ar", str(SR), "-ac", "2",
                        "-i", "pipe:0", "-af", af, "-f", "f32le", "-ac", "2", "pipe:1"],
                       input=np.ascontiguousarray(x, dtype="<f4").tobytes(), capture_output=True)
    if p.returncode != 0:
        if _STRETCH_FILTER == "rubberband":
            _STRETCH_FILTER = "atempo"
            return time_stretch(x, rate)
        raise RuntimeError(p.stderr.decode(errors="replace")[:300])
    return np.frombuffer(p.stdout, dtype="<f4").reshape(-1, 2).copy()


def harmonic_part(x: np.ndarray) -> np.ndarray:
    """Harmonic component (median-filter HPSS) — removes drum hits before stretching."""
    import librosa
    out = []
    for c in range(2):
        out.append(librosa.effects.harmonic(np.ascontiguousarray(x[:, c]), margin=2.0))
    n = min(len(o) for o in out)
    return np.stack([o[:n] for o in out], axis=1).astype(np.float32)


# --------------------------------------------------------------- dynamics
def true_peak_env(x: np.ndarray) -> np.ndarray:
    """Per-sample peak including inter-sample peaks (4x oversampling, BS.1770 style)."""
    up = np.abs(signal.resample_poly(x, 4, 1, axis=0)).max(axis=1)
    n = len(x)
    up = up[: n * 4]
    if len(up) < n * 4:
        up = np.pad(up, (0, n * 4 - len(up)))
    return np.maximum(up.reshape(n, 4).max(axis=1), np.abs(x).max(axis=1))


def limiter(x: np.ndarray, ceiling_db: float = -1.0, window_ms: float = 6.0,
            release_ms: float = 60.0, true_peak: bool = False) -> np.ndarray:
    """Look-ahead peak limiter (gain never exceeds what keeps the peak <= ceiling)."""
    c = 10 ** (ceiling_db / 20)
    peak = true_peak_env(x) if true_peak else np.abs(x).max(axis=1)
    if peak.max() <= c:
        return x
    g = np.minimum(1.0, c / np.maximum(peak, 1e-9))
    L = max(3, int(window_ms / 1000 * SR) | 1)
    R = max(L, int(release_ms / 1000 * SR) | 1)
    g = minimum_filter1d(g, size=R)
    g = uniform_filter1d(g, size=R)
    g = np.minimum(g, minimum_filter1d(np.minimum(1.0, c / np.maximum(peak, 1e-9)), size=L))
    return (x * g[:, None]).astype(np.float32)


class LoudnessMeter:
    """Streaming ITU-R BS.1770-4 integrated loudness (K-weighting, gated 400 ms blocks)."""

    def __init__(self, sr: int = SR):
        import pyloudnorm
        m = pyloudnorm.Meter(sr)
        self.filters = [(f.b, f.a) for f in m._filters.values()]
        self.zi = [np.zeros((max(len(b), len(a)) - 1, 2)) for b, a in self.filters]
        self.sr = sr
        self.step = int(0.1 * sr)  # 100 ms; blocks = 4 steps (75 % overlap)
        self.buf = np.zeros((0, 2))
        self.steps: list[float] = []

    def add(self, x: np.ndarray) -> None:
        y = np.asarray(x, dtype=np.float64)
        for k, (b, a) in enumerate(self.filters):
            y, self.zi[k] = signal.lfilter(b, a, y, axis=0, zi=self.zi[k])
        self.buf = np.concatenate([self.buf, y])
        n = len(self.buf) // self.step
        if n:
            seg = self.buf[: n * self.step].reshape(n, self.step, 2)
            self.steps.extend((seg ** 2).mean(axis=1).sum(axis=1).tolist())
            self.buf = self.buf[n * self.step:]

    def integrated(self) -> float:
        s = np.array(self.steps)
        if len(s) < 4:
            return -70.0
        blocks = np.convolve(s, np.ones(4) / 4, mode="valid")
        lk = -0.691 + 10 * np.log10(blocks + 1e-12)
        g = blocks[lk > -70]
        if not len(g):
            return -70.0
        rel = -0.691 + 10 * np.log10(g.mean()) - 10
        g2 = g[(-0.691 + 10 * np.log10(g + 1e-12)) > rel]
        return float(-0.691 + 10 * np.log10(g2.mean())) if len(g2) else -70.0

    def short_term(self) -> np.ndarray:
        """3 s short-term loudness every 1 s (for QA plots)."""
        s = np.array(self.steps)
        if len(s) < 30:
            return np.array([])
        st = np.convolve(s, np.ones(30) / 30, mode="valid")[::10]
        return -0.691 + 10 * np.log10(st + 1e-12)


def loudness(x: np.ndarray) -> float:
    m = LoudnessMeter()
    m.add(x)
    return m.integrated()
