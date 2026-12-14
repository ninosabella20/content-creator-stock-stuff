"""Clean Up: repairs the vocal of a finished song (or a vocal on its own) and leaves the music as it is.

A full song is split into vocals and music first (the Vocal Remover's separation; the two add back
up to the original exactly). Only the vocal is repaired (``vocal_repair``), and the result is
``original + (repaired vocal - vocal)``: wherever nothing was fixed, the song is the original sample
for sample, and the music is never processed at all.

Each song lives in data/cleanup/<id>/:
  song.json                     metadata, status, settings and the report of fixes
  original.flac|mp3|json        the upload (players and waveform)
  vocals.flac                   the separated vocal (kept, so a new strength needs no new split)
  cleaned.flac|mp3|json         the result
"""
from __future__ import annotations

import re
import shutil
import time
import uuid
from pathlib import Path

import numpy as np

from . import audio_io, jobs, separation, store, vocal_repair
from .service import UserError

MAX_UPLOAD_MB = 2048
KINDS = ("song", "vocals")  # full song (vocals + music) | a vocal on its own
STRENGTHS = tuple(vocal_repair.STRENGTHS)


def root() -> Path:
    return store.ROOT / "cleanup"


def song_dir(cid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{12}", cid or ""):
        raise KeyError(cid)
    return root() / cid


def load(cid: str) -> dict:
    d = store.read_json(song_dir(cid) / "song.json")
    if d is None:
        raise KeyError(cid)
    return d


def _save(d: dict) -> None:
    d["updated"] = time.time()
    store.save_json(song_dir(d["id"]) / "song.json", d)


def update(cid: str, fn) -> dict:
    with store.lock("cleanup-" + cid):
        d = load(cid)
        fn(d)
        _save(d)
        return d


def _key(cid: str) -> str:
    return "cleanup-" + cid


def _write(sdir: Path, stem: str, x) -> None:
    audio_io.encode_audio(x, sdir / f"{stem}.flac", "flac")
    audio_io.encode_mp3(x, sdir / f"{stem}.mp3", "192k")
    store.save_json(sdir / f"{stem}.json", audio_io.peaks(x, 1200))
    if (sdir / "exports").exists():
        for old in (sdir / "exports").glob(f"{stem}.*"):
            old.unlink(missing_ok=True)


def add_song(filename: str, tmp: Path, kind: str = "song", strength: str = "medium") -> dict:
    if tmp.stat().st_size > MAX_UPLOAD_MB * 1024 * 1024:
        raise UserError(f"{filename}: larger than {MAX_UPLOAD_MB} MB.")
    cid = uuid.uuid4().hex[:12]
    sdir = song_dir(cid)
    sdir.mkdir(parents=True, exist_ok=True)
    try:
        info = audio_io.probe(tmp)
        x = audio_io.decode(tmp)
    except audio_io.AudioError as e:
        shutil.rmtree(sdir, ignore_errors=True)
        raise UserError(f"{filename}: {e}") from e
    _write(sdir, "original", x)
    d = {"id": cid, "name": Path(filename).stem[:120] or "Song", "filename": filename, "created": time.time(),
         "duration": round(len(x) / audio_io.SR, 2), "from_video": bool(info.get("has_video")),
         "kind": kind if kind in KINDS else "song", "strength": strength if strength in STRENGTHS else "medium",
         "status": "queued", "error": None, "report": None, "seconds": None, "cleaned": None}
    _save(d)
    start(cid)
    return d


def start(cid: str, strength: str | None = None, kind: str | None = None) -> dict:
    load(cid)
    if jobs.running(_key(cid), "clean"):
        raise UserError("This song is already being cleaned.")

    def upd(d):
        if strength in STRENGTHS:
            d["strength"] = strength
        if kind in KINDS and kind != d["kind"]:
            d["kind"] = kind
            (song_dir(cid) / "vocals.flac").unlink(missing_ok=True)
        d.update(status="queued", error=None)
    update(cid, upd)
    return jobs.submit(_key(cid), "clean", _clean_job, cid, heavy=True)


def _clean_job(progress, cid: str) -> dict:
    sdir = song_dir(cid)
    d = update(cid, lambda dd: dd.update(status="processing"))
    t0 = time.time()
    try:
        x = audio_io.decode(sdir / "original.flac")
        if d["kind"] == "vocals":
            voc = x
        elif (sdir / "vocals.flac").exists():
            progress(0.0, "Using the vocal split from before")
            voc = audio_io.decode(sdir / "vocals.flac")
        else:
            q = separation.default_quality()
            if not separation.engine_installed(q):
                raise separation.SeparationError(
                    "Separating the vocal needs the Vocal Remover's engine. Restart the app with ./run.sh to "
                    "install it, or choose “Vocal only” if this file has no music.")
            _, voc = separation.separate(x, q, lambda f, m: progress(0.6 * f, "Separating the vocal: " + m))
            audio_io.encode_audio(voc, sdir / "vocals.flac", "flac")
        n = min(len(x), len(voc))
        x, voc = x[:n], voc[:n]
        lo = 0.0 if d["kind"] == "vocals" else 0.6
        inst = None if d["kind"] == "vocals" else x - voc  # the music: anything in it is never a fault
        fixed, report = vocal_repair.repair(voc, d["strength"], lambda f, m: progress(lo + (0.95 - lo) * f, m),
                                            inst=inst)
        out = x + (fixed - voc)  # the music, and every untouched moment, stays the original
        peak = float(np.abs(out).max()) if len(out) else 0.0
        if peak > 0.999:
            out = out * (0.999 / peak)
            report["level_note"] = f"turned down {20 * np.log10(peak / 0.999):.1f} dB to avoid clipping"
        progress(0.96, "Saving")
        _write(sdir, "cleaned", out.astype(np.float32))
        report["changed_db"] = _changed_db(x, out)
    except (separation.SeparationError, audio_io.AudioError) as e:
        update(cid, lambda dd: dd.update(status="error", error=str(e)))
        raise jobs.JobError(str(e)) from e
    except Exception as e:
        update(cid, lambda dd: dd.update(status="error", error=f"Unexpected error: {e}"))
        raise
    secs = round(time.time() - t0, 1)
    update(cid, lambda dd: dd.update(status="done", report=report, seconds=secs, error=None, cleaned=time.time()))
    return {"seconds": secs, "fixes": len(report["events"])}


def _changed_db(a: np.ndarray, b: np.ndarray) -> float | None:
    """How much of the sound changed: the difference's level against the original's (dB)."""
    da = float(np.sqrt(np.mean((b - a) ** 2)))
    ra = float(np.sqrt(np.mean(a ** 2))) + 1e-12
    return None if da == 0 else round(20 * np.log10(da / ra), 1)


def view(cid: str) -> dict:
    d = load(cid)
    j = jobs.running(_key(cid), "clean")
    if j:
        d["job"] = jobs.public(j)
    elif d["status"] in ("queued", "processing"):
        d["status"], d["error"] = "error", "Stopped when the app was closed. Press Retry."
    return d


def list_songs() -> list[dict]:
    out = []
    if root().exists():
        for p in root().iterdir():
            if (p / "song.json").exists():
                try:
                    out.append(view(p.name))
                except KeyError:
                    pass
    out.sort(key=lambda d: -d["created"])
    return out


def delete(cid: str) -> None:
    if jobs.running(_key(cid), "clean"):
        raise UserError("Wait until this song has finished cleaning, then delete it.")
    shutil.rmtree(song_dir(cid), ignore_errors=True)


def rename(cid: str, name: str) -> dict:
    return update(cid, lambda d: d.update(name=name.strip()[:120]) if name and name.strip() else None)


def file(cid: str, stem: str, ext: str) -> Path:
    if stem not in ("original", "cleaned") or ext not in ("flac", "mp3", "json"):
        raise KeyError(stem)
    f = song_dir(cid) / f"{stem}.{ext}"
    if not f.exists():
        raise KeyError(stem)
    return f


def export(cid: str, fmt: str) -> tuple[Path, str]:
    """The cleaned song as mp3 (320k) | wav | flac, and its file name."""
    d = load(cid)
    src = file(cid, "cleaned", "flac")
    safe = "".join(c if c.isalnum() or c in " -_()" else "_" for c in d["name"]).strip() or "song"
    name = f"{safe} (Cleaned).{fmt}"
    if fmt == "flac":
        return src, name
    out = song_dir(cid) / "exports" / f"cleaned.{fmt}"
    if not out.exists():
        x = audio_io.decode(src)
        if fmt == "wav":
            audio_io.encode_audio(x, out, "wav")
        else:
            audio_io.encode_mp3(x, out, "320k")
    return out, name
