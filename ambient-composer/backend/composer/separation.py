"""Vocal / instrumental separation, run locally on this computer.

Two engines, both free and offline after a one-time model download:

* ``best``: Band-Split RoFormer (viperx, 12.97 dB vocal SDR on MUSDB18-HQ), via PyTorch.
  Uses the Mac's GPU (Apple "MPS") when it can, else the CPU. ~640 MB model.
* ``fast``: MDX-Net "Inst HQ 4" from Ultimate Vocal Remover, via ONNX Runtime on the CPU.
  ~60 MB model, roughly 3-5x quicker, slightly more vocal bleed.

Both return (instrumental, vocals) as float32 (n, 2) arrays at 44.1 kHz, and
instrumental + vocals == the original mix exactly (the second stem is the
remainder), so nothing is lost or added.
"""
from __future__ import annotations

import importlib.util
import logging
import threading
from pathlib import Path

import numpy as np
import requests

from . import store

log = logging.getLogger(__name__)
SR = 44100
_UVR = "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/"

MODELS = {
    "best": {
        "label": "Best (BS-RoFormer)",
        "file": "model_bs_roformer_ep_317_sdr_12.9755.ckpt",
        "url": _UVR + "model_bs_roformer_ep_317_sdr_12.9755.ckpt",
        "size": 639331213,
        "engine": "torch",
        "credit": "BS-RoFormer by viperx (model), ZFTurbo & lucidrains (code, MIT)",
    },
    "fast": {
        "label": "Fast (MDX-Net Inst HQ 4)",
        "file": "UVR-MDX-NET-Inst_HQ_4.onnx",
        "url": _UVR + "UVR-MDX-NET-Inst_HQ_4.onnx",
        "size": 59074342,
        "engine": "onnx",
        "credit": "MDX-Net Inst HQ 4 by Anjok07 & aufr33 (Ultimate Vocal Remover)",
    },
}

BS_ROFORMER_CONFIG = dict(
    dim=512, depth=12, stereo=True, num_stems=1, time_transformer_depth=1, freq_transformer_depth=1,
    freqs_per_bands=(2,) * 24 + (4,) * 12 + (12,) * 8 + (24,) * 8 + (48,) * 8 + (128, 129),
    dim_head=64, heads=8, stft_n_fft=2048, stft_hop_length=441, stft_win_length=2048, mask_estimator_depth=2)
ROFORMER_CHUNK = 352800  # 8 s, as trained
# Windows overlap only by their 10% crossfades: ~1.1x the work of no overlap instead of 2x
# for half-overlap, with no measurable loss (checked on a known mix).
ROFORMER_STEP = ROFORMER_CHUNK - ROFORMER_CHUNK // 10

# MDX-Net Inst HQ 4 parameters (UVR model_data: dim_f 2560, dim_t 2**8, n_fft 5120, compensate 1.019)
MDX = dict(n_fft=5120, hop=1024, dim_f=2560, dim_t=256, compensate=1.019)

_lock = threading.Lock()
_loaded: dict = {}


class SeparationError(RuntimeError):
    """Message meant for the user."""


def models_dir() -> Path:
    return store.ROOT / "models"


def engine_installed(quality: str) -> bool:
    mod = "torch" if MODELS[quality]["engine"] == "torch" else "onnxruntime"
    return importlib.util.find_spec(mod) is not None


def model_ready(quality: str) -> bool:
    p = models_dir() / MODELS[quality]["file"]
    return p.exists() and p.stat().st_size == MODELS[quality]["size"]


def status() -> dict:
    return {q: {"label": m["label"], "installed": engine_installed(q), "downloaded": model_ready(q),
                "size_mb": round(m["size"] / 1e6), "credit": m["credit"]} for q, m in MODELS.items()}


def default_quality() -> str:
    return "best" if engine_installed("best") else "fast"


def ensure_model(quality: str, progress=None) -> Path:
    """Download the model once (resumable), reporting progress 0..1."""
    m = MODELS[quality]
    out = models_dir() / m["file"]
    if model_ready(quality):
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_suffix(out.suffix + ".part")
    have = part.stat().st_size if part.exists() else 0
    headers = {"Range": f"bytes={have}-"} if have else {}
    try:
        with requests.get(m["url"], stream=True, timeout=60, headers=headers) as r:
            if r.status_code == 200:
                have = 0  # server ignored the range: start over
            elif r.status_code != 206:
                raise SeparationError(f"Model download failed (HTTP {r.status_code}).")
            with open(part, "ab" if have else "wb") as f:
                done, last = have, 0.0
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
                    done += len(chunk)
                    if progress and done / m["size"] - last > 0.01:
                        last = done / m["size"]
                        progress(last, f"Downloading the {m['label'].split(' ')[0].lower()} model (one time): "
                                       f"{done / 1e6:.0f} of {m['size'] / 1e6:.0f} MB")
    except requests.RequestException as e:
        raise SeparationError(f"Model download failed ({type(e).__name__}). Check the internet connection "
                              "and try again; it resumes where it stopped.") from e
    if part.stat().st_size != m["size"]:
        raise SeparationError("The model download was incomplete. Try again; it resumes where it stopped.")
    part.replace(out)
    return out


# ---------------------------------------------------------------- chunked overlap-add

def _fade_window(n: int, fade: int) -> np.ndarray:
    w = np.ones(n, dtype=np.float32)
    if fade > 0:
        ramp = np.linspace(0, 1, fade, dtype=np.float32)
        w[:fade], w[-fade:] = ramp, ramp[::-1]
    return w


def _overlap_add(x: np.ndarray, chunk: int, step: int, run, progress=None, label="") -> np.ndarray:
    """Run ``run`` on (2, chunk) windows of x (2, n) and crossfade the results."""
    n = x.shape[1]
    fade = chunk // 10
    starts = list(range(0, n + 2 * fade, step))  # the fade-in of window 0 lies in the front padding
    xp = np.pad(x, ((0, 0), (fade, starts[-1] + chunk - n - fade)), mode="constant")
    out = np.zeros_like(xp)
    weight = np.zeros(xp.shape[1], dtype=np.float32)
    win = _fade_window(chunk, fade)
    for i, s in enumerate(starts):
        out[:, s:s + chunk] += run(xp[:, s:s + chunk]) * win
        weight[s:s + chunk] += win
        if progress:
            progress((i + 1) / len(starts), label)
    out /= np.maximum(weight, 1e-8)
    return out[:, fade:fade + n]


# ---------------------------------------------------------------- engines

def _roformer(path: Path):
    import torch
    from .roformer import BSRoformer
    key = ("best", str(path))
    if key not in _loaded:
        model = BSRoformer(**BS_ROFORMER_CONFIG)
        sd = torch.load(path, map_location="cpu", weights_only=True)
        sd = sd.get("state_dict", sd) if isinstance(sd, dict) else sd
        missing, unexpected = model.load_state_dict(sd, strict=False)
        if missing or [k for k in unexpected if "rotary" not in k]:
            raise SeparationError(f"The model file does not match (missing {len(missing)}, unexpected {len(unexpected)}).")
        model.eval()
        _loaded.clear()
        _loaded[key] = model
    return _loaded[key]


def _torch_device():
    import torch
    if torch.backends.mps.is_available():
        return torch.device("mps")
    if torch.cuda.is_available():
        return torch.device("cuda")
    return torch.device("cpu")


def _separate_roformer(x: np.ndarray, path: Path, progress) -> np.ndarray:
    import torch
    model = _roformer(path)
    device = _torch_device()

    def make_run(dev):
        model.to(dev)

        def run(seg):
            with torch.inference_mode():
                t = torch.from_numpy(np.ascontiguousarray(seg))[None].to(dev)
                return model(t)[0, 0].float().cpu().numpy()
        return run

    try:
        return _overlap_add(x, ROFORMER_CHUNK, ROFORMER_STEP, make_run(device), progress, "Separating")
    except RuntimeError as e:
        if device.type == "cpu":
            raise
        log.warning("GPU separation failed (%s); using the CPU", e)
        if device.type == "mps":
            torch.mps.empty_cache()
        return _overlap_add(x, ROFORMER_CHUNK, ROFORMER_STEP, make_run(torch.device("cpu")), progress,
                            "Separating (on the CPU)")


def _mdx_session(path: Path):
    import onnxruntime as ort
    key = ("fast", str(path))
    if key not in _loaded:
        so = ort.SessionOptions()
        so.log_severity_level = 3
        _loaded.clear()
        _loaded[key] = ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"])
    return _loaded[key]


def _separate_mdx(x: np.ndarray, path: Path, progress) -> np.ndarray:
    import librosa
    sess = _mdx_session(path)
    name = sess.get_inputs()[0].name
    n_fft, hop, dim_f, dim_t = MDX["n_fft"], MDX["hop"], MDX["dim_f"], MDX["dim_t"]
    chunk = hop * (dim_t - 1)

    def run(seg):
        spec = librosa.stft(seg, n_fft=n_fft, hop_length=hop, window="hann", center=True, pad_mode="reflect")
        spec = spec[:, :dim_f, :dim_t]  # (2, dim_f, dim_t) complex
        inp = np.stack([spec.real, spec.imag], axis=1).reshape(1, 4, dim_f, dim_t).astype(np.float32)
        y = sess.run(None, {name: inp})[0].reshape(2, 2, dim_f, dim_t)
        full = np.zeros((2, n_fft // 2 + 1, dim_t), dtype=np.complex64)
        full[:, :dim_f] = y[:, 0] + 1j * y[:, 1]
        return librosa.istft(full, hop_length=hop, n_fft=n_fft, window="hann", center=True, length=chunk)

    inst = _overlap_add(x, chunk, chunk // 2, run, progress, "Separating")
    return inst * MDX["compensate"]


def separate(x: np.ndarray, quality: str = "best", progress=None) -> tuple[np.ndarray, np.ndarray]:
    """x: float32 (n, 2) at 44.1 kHz -> (instrumental, vocals), same shape."""
    if quality not in MODELS:
        raise SeparationError(f"Unknown quality '{quality}'.")
    if not engine_installed(quality):
        other = "fast" if quality == "best" else "best"
        if engine_installed(other):
            quality = other
        else:
            raise SeparationError("The separation engine isn't installed. Restart the app with the start icon; "
                                  "it installs what's missing.")
    p = progress or (lambda f, m: None)
    path = ensure_model(quality, lambda f, m: p(0.1 * f, m))
    p(0.1, "Loading the model")
    mix = np.ascontiguousarray(x.T, dtype=np.float32)  # (2, n)
    with _lock:  # one separation at a time: they use all the memory and cores they can
        if quality == "best":
            vocals = _separate_roformer(mix, path, lambda f, m: p(0.1 + 0.85 * f, m))
            inst = mix - vocals
        else:
            inst = _separate_mdx(mix, path, lambda f, m: p(0.1 + 0.85 * f, m))
            vocals = mix - inst
    return inst.T.astype(np.float32), vocals.T.astype(np.float32)
