"""Optional local stem separation with Demucs (htdemucs), if installed.

Used only to remove drums/percussion from a passage before it is turned into a
sustained texture (otherwise the built-in harmonic/percussive separation is used).
For orchestral scores Demucs puts most of the orchestra in a single "other"
stem, so it does not give per-section stems; its benefit here is a cleaner
drum removal on hybrid/electronic scores. Install: ``pip install demucs`` (pulls
PyTorch, ~1–2 GB; model weights download on first use).
"""
from __future__ import annotations

import importlib.util

import numpy as np

from .base import Provider


class DemucsStems(Provider):
    name = "Demucs stem separation (local)"
    kind = "stems"
    env_vars = []
    cost = "Free, local CPU/GPU (≈1–3× real time on CPU)."
    license_note = "MIT licensed model and code."
    quality_note = "Removes drums/bass cleanly on hybrid scores; little benefit on purely orchestral ones."

    def available(self) -> bool:
        return importlib.util.find_spec("demucs") is not None

    def unavailable_reason(self) -> str:
        return "pip install demucs (optional, large)"

    def remove_drums(self, x: np.ndarray, sr: int) -> np.ndarray:
        import torch
        from demucs.apply import apply_model
        from demucs.pretrained import get_model
        model = get_model("htdemucs")
        model.eval()
        wav = torch.tensor(x.T[None], dtype=torch.float32)
        if sr != model.samplerate:
            import torchaudio
            wav = torchaudio.functional.resample(wav, sr, model.samplerate)
        with torch.no_grad():
            src = apply_model(model, wav, split=True, overlap=0.25)[0]
        names = model.sources
        keep = sum(src[names.index(n)] for n in names if n != "drums")
        if sr != model.samplerate:
            import torchaudio
            keep = torchaudio.functional.resample(keep, model.samplerate, sr)
        y = keep.numpy().T.astype(np.float32)
        return y[: len(x)]
