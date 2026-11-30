"""Pluggable AI providers. The composer works fully without any of them.

Three separate capability types (kept distinct on purpose):

* ``listener``  – AI-assisted *analysis*: describes instrumentation/mood of audio
                  (does not change the sound).
* ``extension`` – AI *generation*: produces new audio continuing a passage.
* ``stems``     – AI-assisted source separation (used to clean texture sources).

Providers are configured with environment variables only; keys never reach the
frontend. ``registry()`` reports what is available and why.
"""
from __future__ import annotations

from .base import Provider
from .demucs_local import DemucsStems
from .gemini_listener import GeminiListener
from .stable_audio import StableAudioExtension

ALL = [GeminiListener, StableAudioExtension, DemucsStems]


def registry() -> list[dict]:
    return [cls().describe() for cls in ALL]


def get(kind: str) -> Provider | None:
    for cls in ALL:
        p = cls()
        if p.kind == kind and p.available():
            return p
    return None


__all__ = ["registry", "get", "Provider"]
