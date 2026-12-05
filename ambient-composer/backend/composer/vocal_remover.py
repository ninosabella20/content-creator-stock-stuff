"""Vocal Remover: split songs (or videos) into an instrumental and an a cappella, locally.

Each song lives in data/vocals/<id>/:
  song.json                 metadata and status
  original.flac             the uploaded sound (videos keep only their audio)
  <stem>.flac               instrumental / vocals, lossless
  <stem>.mp3, <stem>.json   192k preview for the players and waveform peaks
  cover.jpg                 optional cover art, embedded in MP3/FLAC downloads
Songs are separated one at a time (each uses all the memory and cores it can).
"""
from __future__ import annotations

import re
import shutil
import time
import uuid
from pathlib import Path

from . import audio_io, jobs, separation, store
from .service import UserError  # shown to the user as a 400 with its message

STEMS = ("original", "instrumental", "vocals")
MAX_UPLOAD_MB = 2048


def root() -> Path:
    return store.ROOT / "vocals"


def song_dir(sid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{12}", sid or ""):
        raise KeyError(sid)
    return root() / sid


def load(sid: str) -> dict:
    d = store.read_json(song_dir(sid) / "song.json")
    if d is None:
        raise KeyError(sid)
    return d


def _save(d: dict) -> None:
    d["updated"] = time.time()
    store.save_json(song_dir(d["id"]) / "song.json", d)


def update(sid: str, fn) -> dict:
    with store.lock("vocals-" + sid):
        d = load(sid)
        fn(d)
        _save(d)
        return d


def _job_key(sid: str) -> str:
    return "vocals-" + sid


def add_song(filename: str, tmp: Path, quality: str | None = None) -> dict:
    """Store an upload, then queue its separation."""
    if tmp.stat().st_size > MAX_UPLOAD_MB * 1024 * 1024:
        raise UserError(f"{filename}: larger than {MAX_UPLOAD_MB} MB.")
    sid = uuid.uuid4().hex[:12]
    sdir = song_dir(sid)
    sdir.mkdir(parents=True, exist_ok=True)
    try:
        info = audio_io.probe(tmp)
        x = audio_io.decode(tmp)
    except audio_io.AudioError as e:
        shutil.rmtree(sdir, ignore_errors=True)
        raise UserError(f"{filename}: {e}") from e
    _write_stem(sdir, "original", x)
    d = {"id": sid, "name": Path(filename).stem[:120] or "Song", "filename": filename, "created": time.time(),
         "duration": round(len(x) / audio_io.SR, 2), "from_video": bool(info.get("has_video")),
         "status": "queued", "quality": None, "error": None, "stems": ["original"], "seconds": None,
         "tags": {"artist": "", "album": ""}, "has_cover": False}
    _save(d)
    start(sid, quality)
    return d


def _write_stem(sdir: Path, stem: str, x) -> None:
    audio_io.encode_audio(x, sdir / f"{stem}.flac", "flac")
    audio_io.encode_mp3(x, sdir / f"{stem}.mp3", "192k")
    store.save_json(sdir / f"{stem}.json", audio_io.peaks(x, 1200))
    for old in (sdir / "exports").glob(f"{stem}.*") if (sdir / "exports").exists() else []:
        old.unlink(missing_ok=True)


def start(sid: str, quality: str | None = None) -> dict:
    quality = quality if quality in separation.MODELS else separation.default_quality()
    load(sid)
    if jobs.running(_job_key(sid), "separate"):
        raise UserError("This song is already being processed.")

    def upd(d):
        d.update(status="queued", error=None, requested_quality=quality)
    update(sid, upd)
    return jobs.submit(_job_key(sid), "separate", _separate_job, sid, quality, heavy=True)


def _separate_job(progress, sid: str, quality: str) -> dict:
    sdir = song_dir(sid)
    progress(0.0, "Starting")
    t0 = time.time()
    update(sid, lambda d: d.update(status="processing"))
    had_model = separation.model_ready(quality)
    try:
        x = audio_io.decode(sdir / "original.flac")
        used = quality if separation.engine_installed(quality) else separation.default_quality()
        inst, voc = separation.separate(x, used, lambda f, m: progress(0.95 * f, m))
        progress(0.96, "Saving")
        _write_stem(sdir, "instrumental", inst)
        _write_stem(sdir, "vocals", voc)
    except (separation.SeparationError, audio_io.AudioError) as e:
        update(sid, lambda d: d.update(status="error", error=str(e)))
        raise jobs.JobError(str(e)) from e
    except Exception as e:
        update(sid, lambda d: d.update(status="error", error=f"Unexpected error: {e}"))
        raise
    secs = round(time.time() - t0, 1)
    if had_model and used == quality and len(x) > audio_io.SR * 10:
        _record_speed(used, secs / (len(x) / audio_io.SR))

    def done(d):
        d.update(status="done", quality=used, seconds=secs, error=None,
                 engine=separation.MODELS[used]["label"], stems=list(STEMS), separated=time.time())
    update(sid, done)
    return {"seconds": secs}


def view(sid: str) -> dict:
    d = load(sid)
    j = jobs.running(_job_key(sid), "separate")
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


def delete(sid: str) -> None:
    if jobs.running(_job_key(sid), "separate"):
        raise UserError("Wait until this song has finished processing, then delete it.")
    shutil.rmtree(song_dir(sid), ignore_errors=True)


def rename(sid: str, name: str | None = None, tags: dict | None = None) -> dict:
    def upd(d):
        if name and name.strip():
            d["name"] = name.strip()[:120]
        if tags:
            for k in ("artist", "album"):
                if k in tags:
                    d["tags"][k] = str(tags[k])[:200]
    return update(sid, upd)


def stem_file(sid: str, stem: str, ext: str) -> Path:
    if stem not in STEMS or ext not in ("flac", "mp3", "json"):
        raise KeyError(stem)
    f = song_dir(sid) / f"{stem}.{ext}"
    if not f.exists():
        raise KeyError(stem)
    return f


def export(sid: str, stem: str, fmt: str) -> tuple[Path, str]:
    """A downloadable file (mp3 | wav | flac) with tags and cover, plus its file name."""
    from . import tagging
    d = load(sid)
    src = stem_file(sid, stem, "flac")
    sdir = song_dir(sid)
    label = {"original": "", "instrumental": " (Instrumental)", "vocals": " (Vocals only)"}[stem]
    safe = "".join(c if c.isalnum() or c in " -_()" else "_" for c in d["name"]).strip() or "song"
    fname = f"{safe}{label}.{fmt}"
    if fmt == "wav":
        out = sdir / "exports" / f"{stem}.wav"
        if not out.exists():
            audio_io.encode_audio(audio_io.decode(src), out, "wav")
        return out, fname
    base = src
    if fmt == "mp3":
        base = sdir / "exports" / f"{stem}.mp3"
        if not base.exists():
            audio_io.encode_mp3(audio_io.decode(src), base, "320k")
    tags = {"title": d["name"] + label, "artist": d["tags"].get("artist", ""),
            "album": d["tags"].get("album", ""), "comment": "Separated with Music Studio"}
    return tagging.tagged(base, fmt, sdir / "tagged" / stem, sdir / "cover.jpg", tags), fname


def set_cover(sid: str, tmp: Path) -> dict:
    from . import tagging
    tagging.save_cover(tmp, song_dir(sid) / "cover.jpg")
    return update(sid, lambda d: d.update(has_cover=True))


def remove_cover(sid: str) -> dict:
    (song_dir(sid) / "cover.jpg").unlink(missing_ok=True)
    return update(sid, lambda d: d.update(has_cover=False))


def to_remix(sid: str, stem: str, project_id: str | None) -> str:
    from . import service

    d = load(sid)
    src = stem_file(sid, stem, "flac")
    pid = project_id or store.create(f"Remix of {d['name']}")["id"]
    tmp = store.ROOT / f"tmp-{uuid.uuid4().hex[:8]}.flac"
    shutil.copy(src, tmp)
    label = {"original": "", "instrumental": " (Instrumental)", "vocals": " (Vocals)"}[stem]
    try:
        service.add_track(pid, f"{d['name']}{label}.flac", tmp)
    finally:
        tmp.unlink(missing_ok=True)
    return pid


# Processing time per second of audio, used for estimates until this computer has measured its own.
# fast: measured ~0.8 on 4 CPU cores; best: a guess for an Apple GPU (it is ~6 on a CPU).
DEFAULT_SPEED = {"fast": 0.9, "best": 2.0}


def _record_speed(quality: str, ratio: float) -> None:
    p = root() / "speed.json"
    sp = store.read_json(p, {}) or {}
    old = sp.get(quality)
    sp[quality] = round(ratio if old is None else 0.5 * old + 0.5 * ratio, 3)  # smooth over songs
    store.save_json(p, sp)


def speeds() -> dict:
    measured = store.read_json(root() / "speed.json", {}) or {}
    return {q: {"ratio": measured.get(q, DEFAULT_SPEED[q]), "measured": q in measured} for q in DEFAULT_SPEED}


def engines() -> dict:
    return {"engines": separation.status(), "default_quality": separation.default_quality(), "speed": speeds()}
