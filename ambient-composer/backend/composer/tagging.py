"""Cover art and tags for exported files.

MP3 (ID3v2.3 APIC) and FLAC (METADATA_BLOCK_PICTURE) carry embedded cover art that
players and file browsers show. WAV has no standard picture field, so WAV exports
get no artwork. Tagging happens at download time, so changing the cover never
needs a re-render; results are cached by content hash.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

from .audio_io import AudioError

MAX_COVER_PX = 1400


def save_cover(src: Path, out: Path) -> dict:
    """Validate an uploaded image and store it as a square-safe JPEG (≤ 1400 px)."""
    p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=codec_name,width,height:format=format_name", "-of", "json", str(src)],
                       capture_output=True, text=True)
    info = json.loads(p.stdout or "{}") if p.returncode == 0 else {}
    st = (info.get("streams") or [{}])[0]
    fmt = info.get("format", {}).get("format_name", "")
    if not st.get("width") or not any(k in fmt for k in ("image", "png", "jpeg", "mjpeg", "webp", "bmp", "gif", "tiff")):
        raise AudioError("That file is not an image. Use a JPG or PNG.")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.jpg")
    r = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-frames:v", "1",
                        "-vf", f"scale='min({MAX_COVER_PX},iw)':'min({MAX_COVER_PX},ih)':force_original_aspect_ratio=decrease,format=yuvj420p",
                        "-q:v", "2", str(tmp)], capture_output=True)
    if r.returncode != 0 or not tmp.exists():
        raise AudioError("The image could not be read. Try saving it again as JPG or PNG.")
    tmp.replace(out)
    w, h = int(st["width"]), int(st["height"])
    return {"width": w, "height": h, "square": abs(w - h) <= max(w, h) * 0.02}


def tagged(src: Path, fmt: str, cache_dir: Path, cover: Path | None, tags: dict) -> Path:
    """Return a copy of ``src`` as ``fmt`` (mp3 | flac) with tags and cover embedded."""
    h = hashlib.sha1()
    h.update(f"{src.stat().st_size}:{src.stat().st_mtime_ns}:{fmt}".encode())
    h.update(json.dumps(tags, sort_keys=True).encode())
    if cover and cover.exists():
        h.update(cover.read_bytes())
    out = cache_dir / f"{h.hexdigest()[:16]}.{fmt}"
    if out.exists():
        return out
    cache_dir.mkdir(parents=True, exist_ok=True)
    for old in cache_dir.glob(f"*.{fmt}"):  # keep only the latest variant per format
        old.unlink(missing_ok=True)
    args = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(src)]
    has_cover = bool(cover and cover.exists())
    if has_cover:
        args += ["-i", str(cover), "-map", "0:a", "-map", "1:v", "-disposition:v", "attached_pic",
                 "-metadata:s:v", "title=Album cover", "-metadata:s:v", "comment=Cover (front)"]
    else:
        args += ["-map", "0:a"]
    if fmt == "mp3":
        args += ["-c:a", "copy", "-id3v2_version", "3"]
    elif fmt == "flac":
        args += ["-c:a", "flac", "-sample_fmt", "s32", "-compression_level", "5"]
    else:
        raise AudioError("Cover art can only be embedded in MP3 or FLAC.")
    if has_cover:
        args += ["-c:v", "copy"]
    for k, v in tags.items():
        if v:
            args += ["-metadata", f"{k}={v}"]
    tmp = out.with_suffix(f".tmp.{fmt}")
    r = subprocess.run(args + ["-f", fmt, str(tmp)], capture_output=True)
    if r.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise AudioError("Tagging failed: " + r.stderr.decode(errors="replace")[:300])
    tmp.replace(out)
    return out
