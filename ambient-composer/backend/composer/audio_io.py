"""Audio ingestion: probing, decoding (FFmpeg), cached float arrays, waveform peaks.

Uploaded files are never modified. Each one is decoded once to a 44.1 kHz stereo
float32 ``.npy`` cache that the analysis and renderer memory-map, so long
compositions never need every source fully in RAM.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np

SR = 44100
SUPPORTED = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aif", ".aiff", ".aac", ".opus", ".wma"}
# Video files are accepted too: only their sound is used (the picture is discarded).
VIDEO = {".mov", ".mp4", ".m4v", ".mkv", ".webm", ".avi", ".3gp", ".mts"}


class AudioError(RuntimeError):
    """A file could not be read as audio (message is shown to the user)."""


def require_ffmpeg() -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise AudioError("FFmpeg is not installed. Install it (e.g. `apt install ffmpeg` or "
                         "`brew install ffmpeg`) and restart the server.")


def probe(path: Path) -> dict:
    require_ffmpeg()
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,codec_name,sample_rate,channels,disposition:format=duration,bit_rate,format_name",
         "-of", "json", str(path)], capture_output=True, text=True)
    if p.returncode != 0:
        raise AudioError("This file could not be read as audio or video. Try exporting it again as "
                         "MP3, WAV, FLAC or a normal MOV/MP4 video.")
    info = json.loads(p.stdout or "{}")
    all_streams = info.get("streams") or []
    streams = [s for s in all_streams if s.get("codec_type") == "audio"]
    has_video = any(s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")
                    for s in all_streams)
    if not streams:
        if has_video:
            raise AudioError("This video has no sound track. (A Mac screen recording only captures sound "
                             "if a microphone or audio source is selected in the recording options.)")
        raise AudioError("The file contains no audio.")
    s, f = streams[0], info.get("format", {})
    dur = float(f.get("duration") or 0)
    if dur <= 0:
        raise AudioError("Could not determine the duration of the file.")
    return {"codec": s.get("codec_name"), "sample_rate": int(s.get("sample_rate") or 0),
            "channels": int(s.get("channels") or 0), "duration": dur,
            "bit_rate": int(f.get("bit_rate") or 0) or None, "has_video": has_video}


# Best resampler first; FFmpeg builds without libsoxr (e.g. some Homebrew builds) fall back
# to FFmpeg's own resampler with high-quality settings. The working one is remembered.
RESAMPLERS = ["resampler=soxr", "resampler=swr:filter_size=64:phase_shift=10:cutoff=0.97"]
_RESAMPLER: str | None = None


def decode(path: Path, sr: int = SR, min_seconds: float = 1.0) -> np.ndarray:
    """Decode any FFmpeg-readable file to float32 stereo (n, 2) at ``sr``."""
    require_ffmpeg()
    global _RESAMPLER
    order = [_RESAMPLER] if _RESAMPLER else RESAMPLERS
    p = None
    for rs in order:
        p = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path), "-vn",
             "-af", f"aresample={rs}", "-ar", str(sr), "-ac", "2", "-f", "f32le", "pipe:1"],
            capture_output=True)
        if p.returncode == 0:
            _RESAMPLER = rs
            break
    if p.returncode != 0:
        raise AudioError(f"Decoding failed: {p.stderr.decode(errors='replace').strip()[:300]}")
    x = np.frombuffer(p.stdout, dtype="<f4")
    if x.size < max(2, int(sr * min_seconds)) * 2:
        if min_seconds >= 1:
            raise AudioError("The recording is shorter than one second.")
        raise AudioError("The recording is too short.")
    return x[: x.size // 2 * 2].reshape(-1, 2).copy()


def ingest(src: Path, cache_npy: Path, preview_mp3: Path) -> dict:
    """Probe + decode + cache. Returns basic facts about the recording."""
    info = probe(src)
    x = decode(src)
    peak = float(np.abs(x).max())
    if peak < 1e-4:
        raise AudioError("The recording is silent.")
    cache_npy.parent.mkdir(parents=True, exist_ok=True)
    np.save(cache_npy, x)
    encode_mp3(x, preview_mp3, bitrate="160k")
    info.update({"duration": len(x) / SR, "peak_db": round(20 * np.log10(peak), 2),
                 "clipped_samples": int((np.abs(x) >= 0.999).sum())})
    return info


def load_cached(cache_npy: Path, mmap: bool = True) -> np.ndarray:
    return np.load(cache_npy, mmap_mode="r" if mmap else None)


def to_mono(x: np.ndarray) -> np.ndarray:
    return np.asarray(x, dtype=np.float32).mean(axis=1)


def peaks(x: np.ndarray, buckets: int = 1600) -> list[list[float]]:
    """[min, max] per bucket of the mono mix, for waveform drawing."""
    m = to_mono(x) if x.ndim == 2 else np.asarray(x, dtype=np.float32)
    buckets = max(1, min(buckets, len(m)))
    edges = np.linspace(0, len(m), buckets + 1).astype(int)
    out = []
    for a, b in zip(edges[:-1], edges[1:]):
        seg = m[a:max(b, a + 1)]
        out.append([round(float(seg.min()), 4), round(float(seg.max()), 4)])
    return out


def encode_audio(x: np.ndarray, out: Path, fmt: str, sr: int = SR, bits: int = 24,
                 metadata: dict | None = None) -> None:
    """Lossless FLAC or WAV from a float array: 24-bit, or 16-bit with triangular dither."""
    out.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.ascontiguousarray(np.clip(x, -1, 1), dtype="<f4").tobytes()
    if bits == 16:
        codec = ["-af", "aresample=osf=s16:dither_method=triangular"]
        codec += ["-c:a", "flac", "-sample_fmt", "s16"] if fmt == "flac" else ["-c:a", "pcm_s16le"]
    else:
        codec = ["-c:a", "flac", "-sample_fmt", "s32"] if fmt == "flac" else ["-c:a", "pcm_s24le"]
    for k, v in (metadata or {}).items():
        if v not in (None, ""):
            codec += ["-metadata", f"{k}={v}"]
    p = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "f32le", "-ar", str(sr),
                        "-ac", "2", "-i", "pipe:0", *codec, str(out)], input=pcm, capture_output=True)
    if p.returncode != 0:
        raise AudioError(f"Audio encoding failed: {p.stderr.decode(errors='replace')[:300]}")


def encode_mp3(x: np.ndarray, out: Path, bitrate: str = "320k", sr: int = SR) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.ascontiguousarray(np.clip(x, -1, 1), dtype="<f4").tobytes()
    p = subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "f32le", "-ar", str(sr),
         "-ac", "2", "-i", "pipe:0", "-c:a", "libmp3lame", "-b:a", bitrate, str(out)],
        input=pcm, capture_output=True)
    if p.returncode != 0:
        raise AudioError(f"MP3 encoding failed: {p.stderr.decode(errors='replace')[:300]}")
