from __future__ import annotations

import io
import subprocess

import numpy as np


class Provider:
    name = "base"
    kind = "none"            # listener | extension | stems
    category = "AI"
    env_vars: list[str] = []
    cost = ""
    license_note = ""
    tested = False           # verified end-to-end in this repository's test runs
    quality_note = ""

    def available(self) -> bool:
        return False

    def unavailable_reason(self) -> str:
        return "not configured"

    def describe(self) -> dict:
        ok = self.available()
        return {"name": self.name, "kind": self.kind, "available": ok,
                "reason": None if ok else self.unavailable_reason(), "env_vars": self.env_vars,
                "cost": self.cost, "license": self.license_note, "tested": self.tested,
                "quality_note": self.quality_note}


def to_mp3_bytes(x: np.ndarray, sr: int, bitrate: str = "96k", mono: bool = True) -> bytes:
    y = x.mean(axis=1) if (mono and x.ndim == 2) else x
    ch = 1 if y.ndim == 1 else 2
    p = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "f32le", "-ar", str(sr),
                        "-ac", str(ch), "-i", "pipe:0", "-c:a", "libmp3lame", "-b:a", bitrate, "-f", "mp3",
                        "pipe:1"], input=np.ascontiguousarray(y, dtype="<f4").tobytes(), capture_output=True,
                       check=True)
    return p.stdout


def decode_bytes(data: bytes, sr: int) -> np.ndarray:
    p = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-ar", str(sr),
                        "-ac", "2", "-f", "f32le", "pipe:1"], input=data, capture_output=True, check=True)
    return np.frombuffer(p.stdout, dtype="<f4").reshape(-1, 2).copy()


__all__ = ["Provider", "to_mp3_bytes", "decode_bytes", "io"]
