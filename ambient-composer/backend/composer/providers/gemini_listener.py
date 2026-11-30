"""AI listening (analysis only) with Google's Gemini API.

Sends a short, low-bitrate mono excerpt of a recording and asks for a structured
description of instrumentation and emotional character. Results are labelled
"AI classification" in the UI and shown next to (never instead of) the signal
measurements. Opt-in per project because audio leaves the machine.
"""
from __future__ import annotations

import base64
import json
import os
import re

import requests

from .base import Provider, to_mp3_bytes

BASE = os.environ.get("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta")
PROMPT = """You are a film-music analyst. Listen to this excerpt from a soundtrack cue.
Return ONLY JSON with this shape:
{"instrumentation":[{"name":"...","confidence":0.0}],"ensemble":"orchestral|electronic|hybrid|choral|solo|other",
 "mood":["..."],"energy":"low|medium|high","texture":"one sentence","melody":"one sentence about the main melodic idea, or 'none'"}
Confidence is your own 0-1 certainty. List at most 6 instruments, most prominent first. If unsure, say so with low confidence."""


class GeminiListener(Provider):
    name = "Gemini audio understanding"
    kind = "listener"
    env_vars = ["GEMINI_API_KEY", "GEMINI_LISTEN_MODEL (optional)"]
    cost = "Free tier available; paid tier roughly $0.0003–0.001 per 30 s excerpt (audio input tokens)."
    license_note = "Audio excerpts are sent to Google. Check the Gemini API terms for your use."
    quality_note = ("Describes instrumentation and mood from listening; useful where heuristics are weak "
                    "(e.g. telling strings from synth pads). It can be wrong and is labelled as AI.")

    def __init__(self):
        self.key = os.environ.get("GEMINI_API_KEY", "")
        self.model = os.environ.get("GEMINI_LISTEN_MODEL", "")

    def available(self) -> bool:
        return bool(self.key)

    def unavailable_reason(self) -> str:
        return "set GEMINI_API_KEY to enable"

    def _model(self) -> str:
        if self.model:
            return self.model
        r = requests.get(f"{BASE}/models", headers={"x-goog-api-key": self.key}, timeout=30)
        r.raise_for_status()
        names = [m["name"].split("/")[-1] for m in r.json().get("models", [])
                 if "generateContent" in m.get("supportedGenerationMethods", [])]
        flash = [n for n in names if "flash" in n and not any(x in n for x in ("tts", "image", "live", "lite", "preview-tts"))]

        def ver(n):
            m = re.search(r"(\d+(?:\.\d+)?)", n)
            return float(m.group(1)) if m else 0

        flash.sort(key=lambda n: (ver(n), "preview" not in n), reverse=True)
        self.model = flash[0] if flash else "gemini-2.5-flash"
        return self.model

    def listen(self, x, sr: int, seconds: float = 30.0) -> dict:
        n = len(x)
        w = int(min(n, seconds * sr))
        start = max(0, (n - w) // 2)
        audio = to_mp3_bytes(x[start:start + w], sr, "64k")
        model = self._model()
        body = {"contents": [{"parts": [{"inline_data": {"mime_type": "audio/mp3",
                                                         "data": base64.b64encode(audio).decode()}},
                                        {"text": PROMPT}]}],
                "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"}}
        r = requests.post(f"{BASE}/models/{model}:generateContent", json=body,
                          headers={"x-goog-api-key": self.key}, timeout=120)
        if r.status_code != 200:
            raise RuntimeError(f"Gemini returned {r.status_code}: {r.text[:200]}")
        parts = r.json()["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts)
        m = re.search(r"\{.*\}", text, re.S)
        data = json.loads(m.group(0) if m else text)
        data["model"] = model
        data["excerpt"] = [round(start / sr, 1), round((start + w) / sr, 1)]
        data["method"] = "AI classification (Gemini audio understanding) — may be wrong"
        return data
