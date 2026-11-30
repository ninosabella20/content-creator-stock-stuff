"""AI passage extension with Stability AI's Stable Audio (audio inpainting).

The context passage is uploaded with silence appended; the appended region is
masked and generated, conditioned on the original audio and a text prompt.
Disabled unless STABILITY_API_KEY is set AND the project enables AI extension.

Status: NOT verified in this repository (no key available during development).
Endpoint and form fields follow Stability's published v2beta audio API and can
be overridden with environment variables if the API changes.
"""
from __future__ import annotations

import os

import numpy as np
import requests

from .base import Provider, decode_bytes, to_mp3_bytes

ENDPOINT = os.environ.get("STABILITY_AUDIO_ENDPOINT",
                          "https://api.stability.ai/v2beta/audio/stable-audio-2/inpaint")
MODEL = os.environ.get("STABILITY_AUDIO_MODEL", "stable-audio-2.5")
MAX_SECONDS = 190


class StableAudioExtension(Provider):
    name = "Stable Audio (Stability AI) inpainting"
    kind = "extension"
    env_vars = ["STABILITY_API_KEY", "STABILITY_AUDIO_ENDPOINT (optional)", "STABILITY_AUDIO_MODEL (optional)"]
    cost = "≈ $0.20 per generation (partner pricing seen Nov 2026; check Stability's pricing page)."
    license_note = ("Stability states its training data is licensed; you remain responsible for rights in "
                    "the uploaded soundtrack and the output. Not suitable for distributing derivative "
                    "works of copyrighted scores without permission.")
    quality_note = ("Continues the timbre and harmony of the context; exact melodies are not guaranteed to "
                    "be preserved. Untested here — enable only after listening tests.")

    def __init__(self):
        self.key = os.environ.get("STABILITY_API_KEY", "")

    def available(self) -> bool:
        return bool(self.key)

    def unavailable_reason(self) -> str:
        return "set STABILITY_API_KEY to enable (untested integration)"

    def extend(self, context: np.ndarray, sr: int, seconds: float, prompt: str | None = None) -> np.ndarray:
        ctx = context[-int(min(len(context) / sr, 60) * sr):]
        total = min(MAX_SECONDS, len(ctx) / sr + seconds)
        gen = total - len(ctx) / sr
        padded = np.concatenate([ctx, np.zeros((int(gen * sr), 2), np.float32)])
        files = {"audio": ("context.mp3", to_mp3_bytes(padded, sr, "192k", mono=False), "audio/mpeg")}
        data = {"prompt": prompt or "cinematic ambient orchestral continuation, same instruments and key, "
                                    "slow evolving, no drums",
                "duration": str(int(np.ceil(total))), "mask_start": f"{len(ctx) / sr:.2f}",
                "mask_end": f"{total:.2f}", "model": MODEL, "output_format": "mp3"}
        r = requests.post(ENDPOINT, headers={"authorization": f"Bearer {self.key}", "accept": "audio/*"},
                          files=files, data=data, timeout=300)
        if r.status_code != 200:
            raise RuntimeError(f"Stable Audio returned {r.status_code}: {r.text[:200]}")
        y = decode_bytes(r.content, sr)
        out = y[len(ctx):]
        return out[: int(seconds * sr)]
