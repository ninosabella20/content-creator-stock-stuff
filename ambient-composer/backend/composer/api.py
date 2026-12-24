"""FastAPI application: JSON API under /api, built frontend served at /."""
from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

import time

from . import album, audio_io, beats, cleanup, editor, jobs, providers, service, singing, store, tagging, vocal_remover

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
app = FastAPI(title="Cinematic Ambient Composer", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=os.environ.get("CORS_ORIGINS", "http://localhost:5173").split(","),
                   allow_methods=["*"], allow_headers=["*"])
FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "dist"


@app.exception_handler(service.UserError)
async def user_error(_: Request, e: service.UserError):
    return JSONResponse({"detail": str(e)}, status_code=400)


@app.exception_handler(jobs.JobError)
async def job_error(_: Request, e: jobs.JobError):
    return JSONResponse({"detail": str(e)}, status_code=409)


@app.on_event("startup")
def recover_interrupted() -> None:
    """Jobs that were running when the server stopped are marked as interrupted."""
    for meta in store.list_projects():
        p = store.Project(meta["id"])

        def fix(d):
            for k, j in d.get("jobs", {}).items():
                if j.get("status") in ("queued", "running"):
                    j.update(status="error", error="Interrupted because the server restarted. Start it again.")
            for r in d.get("renders", []):
                if r.get("status") in ("queued", "running"):
                    r.update(status="error", error="Interrupted because the server restarted.")
            for t in d.get("tracks", []):
                if t.get("analysis_status") == "running":
                    t["analysis_status"] = "pending"
        try:
            p.update(fix)
        except KeyError:
            pass


def _project(pid: str) -> store.Project:
    p = store.Project(pid)
    if not p.meta_path.exists():
        raise HTTPException(404, "Project not found")
    return p


# ----------------------------------------------------------------- general
@app.get("/api/health")
def health():
    ok = True
    try:
        audio_io.require_ffmpeg()
    except audio_io.AudioError:
        ok = False
    return {"ok": True, "ffmpeg": ok, "providers": providers.registry()}


@app.get("/api/projects")
def list_projects():
    return store.list_projects()


@app.post("/api/projects")
def create_project(body: dict = Body(default={})):
    return store.create(body.get("name") or "Untitled soundtrack")


@app.get("/api/projects/{pid}")
def get_project(pid: str):
    _project(pid)
    return service.project_view(pid)


@app.patch("/api/projects/{pid}")
def patch_project(pid: str, body: dict = Body(...)):
    p = _project(pid)
    from .planner import merge_settings

    def upd(d):
        if "name" in body:
            d["name"] = str(body["name"])[:120] or d["name"]
        if "settings" in body:
            d["settings"] = merge_settings({**d["settings"], **body["settings"]})
        if "ai_listening" in body:
            d["ai_listening"] = bool(body["ai_listening"])
        if "tags" in body and isinstance(body["tags"], dict):
            t = d.setdefault("tags", {})
            for k in ("title", "artist", "album", "comment"):
                if k in body["tags"]:
                    t[k] = str(body["tags"][k] or "").strip()[:200]
    p.update(upd)
    return service.project_view(pid)


@app.delete("/api/projects/{pid}")
def delete_project(pid: str):
    _project(pid)
    store.delete(pid)
    return {"ok": True}


# ------------------------------------------------------------------ tracks
def _save_upload(f: UploadFile) -> Path:
    fd, tmp = tempfile.mkstemp(suffix=Path(f.filename or "x").suffix, dir=store.ROOT if store.ROOT.exists() else None)
    with os.fdopen(fd, "wb") as out:
        shutil.copyfileobj(f.file, out, length=1024 * 1024)
    return Path(tmp)


@app.post("/api/projects/{pid}/tracks")
def upload_tracks(pid: str, files: list[UploadFile] = File(...)):
    _project(pid)
    store.ROOT.mkdir(parents=True, exist_ok=True)
    results = []
    for f in files:
        tmp = _save_upload(f)
        try:
            results.append({"ok": True, "track": service.add_track(pid, f.filename or "recording", tmp)})
        except service.UserError as e:
            results.append({"ok": False, "filename": f.filename, "error": str(e)})
        finally:
            tmp.unlink(missing_ok=True)
    return {"results": results, "project": service.project_view(pid)}


@app.put("/api/projects/{pid}/tracks/{tid}")
def replace_track(pid: str, tid: str, file: UploadFile = File(...)):
    _project(pid)
    store.ROOT.mkdir(parents=True, exist_ok=True)
    tmp = _save_upload(file)
    try:
        service.add_track(pid, file.filename or "recording", tmp, replace_tid=tid)
    finally:
        tmp.unlink(missing_ok=True)
    return service.project_view(pid)


@app.delete("/api/projects/{pid}/tracks/{tid}")
def delete_track(pid: str, tid: str):
    _project(pid)
    service.remove_track(pid, tid)
    return service.project_view(pid)


@app.post("/api/projects/{pid}/tracks/order")
def order_tracks(pid: str, body: dict = Body(...)):
    _project(pid)
    service.reorder(pid, list(body.get("order", [])))
    return service.project_view(pid)


@app.get("/api/projects/{pid}/tracks/{tid}/preview.mp3")
def track_preview(pid: str, tid: str):
    p = _project(pid)
    f = p.preview(tid)
    if not f.exists():
        raise HTTPException(404, "No preview")
    return FileResponse(f, media_type="audio/mpeg")


@app.get("/api/projects/{pid}/tracks/{tid}/audio.{fmt}")
def track_audio(pid: str, tid: str, fmt: str):
    """The recording's sound as a downloadable file (also turns a video into audio)."""
    p = _project(pid)
    if fmt not in ("mp3", "wav"):
        raise HTTPException(404, "Use .mp3 or .wav")
    d = p.load()
    t = next((x for x in d["tracks"] if x["id"] == tid), None)
    if not t or not p.cache(tid).exists():
        raise HTTPException(404, "Unknown recording")
    out = p.dir / "exports" / f"{tid}.{fmt}"
    if not out.exists():
        x = audio_io.load_cached(p.cache(tid))
        if fmt == "mp3":
            audio_io.encode_mp3(x, out, "320k")
        else:
            audio_io.encode_audio(x, out, "wav")
    stem = Path(t["filename"]).stem or "recording"
    return FileResponse(out, media_type="audio/mpeg" if fmt == "mp3" else "audio/wav", filename=f"{stem}.{fmt}")


@app.get("/api/projects/{pid}/tracks/{tid}/peaks")
def track_peaks(pid: str, tid: str):
    p = _project(pid)
    return store.read_json(p.peaks(tid), [])


# --------------------------------------------------------- analysis / plan
@app.post("/api/projects/{pid}/analyze")
def analyze(pid: str, body: dict = Body(default={})):
    _project(pid)
    return jobs.public(service.start_analysis(pid, bool(body.get("force"))))


@app.get("/api/projects/{pid}/compatibility")
def compatibility(pid: str):
    _project(pid)
    return service.compatibility(pid)


@app.post("/api/projects/{pid}/plan")
def make_plan(pid: str, body: dict = Body(default={})):
    _project(pid)
    return service.generate_plan(pid, body.get("settings"))


@app.put("/api/projects/{pid}/plan")
def edit_plan(pid: str, body: dict = Body(...)):
    _project(pid)
    return service.edit_plan(pid, body.get("blocks", []), bool(body.get("fit")))


@app.post("/api/projects/{pid}/plan/approve")
def approve(pid: str):
    _project(pid)
    service.approve_plan(pid)
    return service.project_view(pid)


@app.get("/api/projects/{pid}/plan/transitions/{block_id}/preview.mp3")
def preview(pid: str, block_id: str):
    _project(pid)
    return FileResponse(service.transition_preview(pid, block_id), media_type="audio/mpeg")


# ------------------------------------------------------------------ render
@app.post("/api/projects/{pid}/render")
def start_render(pid: str):
    _project(pid)
    return jobs.public(service.start_render(pid))


# ------------------------------------------------------------- cover art
@app.post("/api/projects/{pid}/cover")
def upload_cover(pid: str, file: UploadFile = File(...)):
    p = _project(pid)
    store.ROOT.mkdir(parents=True, exist_ok=True)
    tmp = _save_upload(file)
    try:
        meta = tagging.save_cover(tmp, p.dir / "cover.jpg")
    except audio_io.AudioError as e:
        raise service.UserError(str(e)) from e
    finally:
        tmp.unlink(missing_ok=True)
    p.update(lambda d: d.__setitem__("cover", {**meta, "updated": time.time()}))
    return service.project_view(pid)


@app.delete("/api/projects/{pid}/cover")
def delete_cover(pid: str):
    p = _project(pid)
    (p.dir / "cover.jpg").unlink(missing_ok=True)
    p.update(lambda d: d.pop("cover", None))
    return service.project_view(pid)


@app.get("/api/projects/{pid}/cover.jpg")
def get_cover(pid: str):
    p = _project(pid)
    f = p.dir / "cover.jpg"
    if not f.exists():
        raise HTTPException(404, "No cover")
    return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})


RENDER_FILES = {"composition.wav": "audio/wav", "composition.mp3": "audio/mpeg",
                "composition.flac": "audio/flac",
                "peaks.json": "application/json", "report.json": "application/json",
                "plan.json": "application/json"}


@app.get("/api/projects/{pid}/renders/{rid}/{name}")
def render_file(pid: str, rid: str, name: str, download: int = 0):
    p = _project(pid)
    if name not in RENDER_FILES or "/" in rid or ".." in rid:
        raise HTTPException(404, "Not found")
    rdir = p.render_dir(rid)
    f = rdir / name
    if name == "composition.flac":
        f = rdir / "composition.wav"  # FLAC is made from the WAV master on request
    if not f.exists():
        raise HTTPException(404, "Not found")
    d = p.load()
    stem = "".join(c if c.isalnum() or c in " -_" else "_" for c in d["name"]).strip() or "composition"
    mins = int(round((next((r for r in d["renders"] if r["id"] == rid), {}).get("duration") or 0) / 60))
    if name in ("composition.mp3", "composition.flac") and (download or name.endswith("flac")):
        tg = d.get("tags", {})
        tags = {"title": tg.get("title") or d["name"], "artist": tg.get("artist", ""),
                "album": tg.get("album") or d["name"], "comment": tg.get("comment", ""),
                "genre": "Ambient", "date": time.strftime("%Y")}
        fmt = name.rsplit(".", 1)[1]
        try:
            f = tagging.tagged(f, fmt, rdir / "tagged", p.dir / "cover.jpg", tags)
        except audio_io.AudioError as e:
            raise service.UserError(str(e)) from e
    fname = f"{stem} - ambient {mins} min{Path(name).suffix}" if download else None
    return FileResponse(f, media_type=RENDER_FILES[name], filename=fname)


# -------------------------------------------------------------- settings
@app.get("/api/settings")
def get_settings():
    return beats.public_settings()


@app.put("/api/settings/kaggle")
def put_kaggle(body: dict = Body(...)):
    if not str(body.get("username", "")).strip():
        raise service.UserError("Enter your Kaggle username.")
    return beats.save_kaggle(str(body["username"]), body.get("token") or None)


@app.post("/api/settings/kaggle/test")
def test_kaggle():
    return beats.test_connection()


# ------------------------------------------------------------ beat maker
def _beat(bid: str) -> dict:
    try:
        return beats.load(bid)
    except KeyError:
        raise HTTPException(404, "Beat not found")


@app.post("/api/live/start")
def live_start():
    return beats.live_start()


@app.post("/api/live/where")
def live_where(body: dict = Body(...)):
    """Where sessions run: {"where": "kaggle" | "colab"}."""
    return beats.set_live_where(str(body.get("where", "")))


@app.get("/api/live/colab.ipynb")
def live_colab_notebook():
    """The live notebook for Google Colab (upload it there once: File → Upload notebook)."""
    nb = beats.colab_notebook()
    return Response(json.dumps(nb, indent=1), media_type="application/x-ipynb+json",
                    headers={"Content-Disposition": 'attachment; filename="Music Studio Live (Colab).ipynb"'})


@app.get("/api/live")
def live_status(refresh: int = 0):
    return beats.live_view(refresh=bool(refresh))


@app.get("/api/run-list")
def run_list():
    return beats.run_list_view()


@app.post("/api/run-list/run")
def run_list_run():
    return beats.run_all()


@app.post("/api/run-list/{bid}")
def run_list_add(bid: str):
    _beat(bid)
    return beats.run_list_add(bid)


@app.delete("/api/run-list/{bid}")
def run_list_remove(bid: str):
    return beats.run_list_remove(bid)


@app.post("/api/live/stop")
def live_stop():
    return beats.live_stop()


@app.get("/api/beats")
def list_beats():
    return beats.list_beats()


@app.post("/api/beats")
def create_beat(body: dict = Body(default={})):
    return beats.view(beats.create(body.get("name") or "")["id"])


@app.get("/api/beats/{bid}")
def get_beat(bid: str):
    _beat(bid)
    return beats.view(bid)


@app.patch("/api/beats/{bid}")
def patch_beat(bid: str, body: dict = Body(...)):
    _beat(bid)
    beats.set_spec(bid, body)
    return beats.view(bid)


@app.delete("/api/beats/{bid}")
def delete_beat(bid: str):
    _beat(bid)
    beats.delete(bid)
    return {"ok": True}


@app.post("/api/beats/{bid}/reference")
def beat_reference(bid: str, file: UploadFile = File(...)):
    _beat(bid)
    store.ROOT.mkdir(parents=True, exist_ok=True)
    tmp = _save_upload(file)
    try:
        beats.set_reference(bid, file.filename or "reference", tmp)
    except ValueError as e:
        raise service.UserError(str(e)) from e
    finally:
        tmp.unlink(missing_ok=True)
    return beats.view(bid)


@app.delete("/api/beats/{bid}/reference")
def beat_reference_delete(bid: str):
    _beat(bid)
    beats.clear_reference(bid)
    return beats.view(bid)


@app.get("/api/beats/{bid}/reference.mp3")
def beat_reference_audio(bid: str):
    _beat(bid)
    f = beats.beats_dir() / bid / "reference.mp3"
    if not f.exists():
        raise HTTPException(404, "No reference")
    return FileResponse(f, media_type="audio/mpeg", headers={"Cache-Control": "no-cache"})


@app.post("/api/beats/{bid}/reference/understand")
def beat_reference_understand(bid: str):
    _beat(bid)
    beats.start_understand(bid)
    return beats.view(bid)


@app.post("/api/beats/{bid}/generate")
def beat_generate(bid: str):
    _beat(bid)
    beats.start_generate(bid)
    return beats.view(bid)


@app.post("/api/beats/{bid}/cancel")
def beat_cancel(bid: str):
    _beat(bid)
    beats.request_cancel(bid)
    return beats.view(bid)


@app.post("/api/beats/{bid}/feedback")
def beat_feedback(bid: str, body: dict = Body(...)):
    _beat(bid)
    beats.apply_feedback(bid, str(body.get("text", "")), list(body.get("chips", [])), body.get("version"))
    if body.get("regenerate"):
        beats.start_generate(bid)
    return beats.view(bid)


@app.patch("/api/beats/{bid}/versions/{vid}")
def beat_version(bid: str, vid: str, body: dict = Body(...)):
    _beat(bid)
    if "liked" in body:
        beats.set_liked(bid, vid, bool(body["liked"]))
    return beats.view(bid)


@app.delete("/api/beats/{bid}/versions/{vid}")
def beat_version_delete(bid: str, vid: str):
    _beat(bid)
    beats.delete_version(bid, vid)
    return beats.view(bid)


@app.get("/api/beats/{bid}/versions/{vid}/{name}")
def beat_file(bid: str, vid: str, name: str):
    d = _beat(bid)
    v = next((x for x in d["versions"] if x["id"] == vid), None)
    if not v:
        raise HTTPException(404, "Not found")
    try:
        if name == "preview.mp3":
            return FileResponse(beats.version_file(bid, vid, "preview.mp3"), media_type="audio/mpeg")
        if name == "peaks.json":
            return FileResponse(beats.version_file(bid, vid, "peaks.json"), media_type="application/json")
    except KeyError:
        raise HTTPException(404, "Not found")
    fmt = name.rsplit(".", 1)[-1]
    if name not in ("beat.mp3", "beat.wav", "beat.flac"):
        raise HTTPException(404, "Not found")
    src = beats.version_file(bid, vid, "beat.flac")
    stem = "".join(c if c.isalnum() or c in " -_" else "_" for c in d["name"]).strip() or "beat"
    fname = f"{stem} v{v.get('number', 1)}.{fmt}"
    if fmt == "flac":
        out = tagging.tagged(src, "flac", src.parent / "tagged", None, {"title": f"{d['name']} v{v.get('number', 1)}"})
        return FileResponse(out, media_type="audio/flac", filename=fname)
    out = src.parent / f"beat.{fmt}"
    if not out.exists():
        x = audio_io.decode(src)
        if fmt == "mp3":
            audio_io.encode_mp3(x, out, "320k")
        else:
            audio_io.encode_audio(x, out, "wav")
    if fmt == "mp3":
        out = tagging.tagged(out, "mp3", src.parent / "tagged", None, {"title": f"{d['name']} v{v.get('number', 1)}"})
    return FileResponse(out, media_type="audio/mpeg" if fmt == "mp3" else "audio/wav", filename=fname)


@app.post("/api/beats/{bid}/versions/{vid}/to-remix")
def beat_to_remix(bid: str, vid: str, body: dict = Body(...)):
    """Add a generated beat as a recording to a Remix project."""
    d = _beat(bid)
    v = next((x for x in d["versions"] if x["id"] == vid), None)
    if not v:
        raise HTTPException(404, "Not found")
    pid = body.get("project_id")
    if not pid:
        pid = store.create(f"Remix of {d['name']}")["id"]
    _project(pid)
    import shutil as _sh
    import tempfile as _tf
    fd, tmp = _tf.mkstemp(suffix=".flac", dir=store.ROOT)
    os.close(fd)
    _sh.copy(beats.version_file(bid, vid, "beat.flac"), tmp)
    try:
        service.add_track(pid, f"{d['name']} v{v.get('number', 1)}.flac", Path(tmp))
    finally:
        Path(tmp).unlink(missing_ok=True)
    return {"project_id": pid}


# -------------------------------------------------------------- clean up
def _clean(cid: str) -> dict:
    try:
        return cleanup.view(cid)
    except KeyError:
        raise HTTPException(404, "Unknown song")


@app.get("/api/cleanup")
def cleanup_list():
    return {"songs": cleanup.list_songs(), "strengths": list(cleanup.STRENGTHS)}


@app.post("/api/cleanup")
def cleanup_upload(files: list[UploadFile] = File(...), kind: str = Form("song"), strength: str = Form("medium")):
    store.ROOT.mkdir(parents=True, exist_ok=True)
    results = []
    for f in files:
        tmp = _save_upload(f)
        try:
            results.append({"ok": True, "song": cleanup.add_song(f.filename or "song", tmp, kind, strength)})
        except (cleanup.UserError, jobs.JobError) as e:
            results.append({"ok": False, "filename": f.filename, "error": str(e)})
        finally:
            tmp.unlink(missing_ok=True)
    return {"results": results, "songs": cleanup.list_songs()}


@app.get("/api/cleanup/{cid}")
def cleanup_get(cid: str):
    return _clean(cid)


@app.patch("/api/cleanup/{cid}")
def cleanup_patch(cid: str, body: dict = Body(...)):
    _clean(cid)
    cleanup.rename(cid, str(body.get("name") or ""))
    return _clean(cid)


@app.delete("/api/cleanup/{cid}")
def cleanup_delete(cid: str):
    _clean(cid)
    cleanup.delete(cid)
    return {"ok": True}


@app.post("/api/cleanup/{cid}/clean")
def cleanup_redo(cid: str, body: dict = Body(default={})):
    _clean(cid)
    cleanup.start(cid, body.get("strength"), body.get("kind"))
    return _clean(cid)


@app.get("/api/cleanup/{cid}/files/{stem}.{ext}")
def cleanup_file(cid: str, stem: str, ext: str):
    _clean(cid)
    try:
        f = cleanup.file(cid, stem, ext)
    except KeyError:
        raise HTTPException(404, "Not ready")
    return FileResponse(f, media_type={"mp3": "audio/mpeg", "json": "application/json", "flac": "audio/flac"}[ext],
                        headers={"Cache-Control": "no-cache"})


@app.get("/api/cleanup/{cid}/download.{fmt}")
def cleanup_download(cid: str, fmt: str):
    _clean(cid)
    if fmt not in ("mp3", "wav", "flac"):
        raise HTTPException(404, "Use .mp3, .wav or .flac")
    try:
        f, name = cleanup.export(cid, fmt)
    except KeyError:
        raise HTTPException(404, "Not ready")
    return FileResponse(f, media_type={"mp3": "audio/mpeg", "wav": "audio/wav", "flac": "audio/flac"}[fmt], filename=name)


# -------------------------------------------------------------- editor
def _ed(eid: str) -> dict:
    try:
        return editor.load(eid)
    except KeyError:
        raise HTTPException(404, "Unknown session")


@app.get("/api/editor")
def editor_list():
    return {"sessions": editor.list_sessions()}


@app.post("/api/editor")
def editor_upload(file: UploadFile = File(...)):
    store.ROOT.mkdir(parents=True, exist_ok=True)
    tmp = _save_upload(file)
    try:
        return editor.from_upload(file.filename or "beat", tmp)
    except editor.UserError as e:
        raise HTTPException(400, str(e))
    finally:
        tmp.unlink(missing_ok=True)


@app.post("/api/editor/from-beat")
def editor_from_beat(body: dict = Body(...)):
    try:
        return editor.from_beat(str(body.get("beat_id")), str(body.get("version_id")))
    except KeyError:
        raise HTTPException(404, "Unknown beat")
    except editor.UserError as e:
        raise HTTPException(400, str(e))


@app.get("/api/editor/{eid}")
def editor_get(eid: str):
    return _ed(eid)


@app.patch("/api/editor/{eid}")
def editor_patch(eid: str, body: dict = Body(...)):
    _ed(eid)
    try:
        return editor.patch(eid, body)
    except editor.UserError as e:
        raise HTTPException(400, str(e))


@app.get("/api/editor/{eid}/parts")
def editor_parts(eid: str, bpm: float, offset: float, beats_per_bar: int = 4):
    d = _ed(eid)
    if not (40 <= bpm <= 220 and -4 <= offset <= 60 and 2 <= beats_per_bar <= 7):
        raise HTTPException(400, "Bad grid.")
    return {"parts": editor.find_parts(d["id"], bpm, offset, beats_per_bar)}


@app.get("/api/editor/{eid}/harmony")
def editor_harmony(eid: str, bpm: float, offset: float, beats_per_bar: int = 4, tonic: int | None = None,
                   mode: str | None = None):
    d = _ed(eid)
    if not (40 <= bpm <= 220 and -4 <= offset <= 60 and 2 <= beats_per_bar <= 7):
        raise HTTPException(400, "Bad grid.")
    key = {"tonic": tonic % 12, "mode": "minor" if mode == "minor" else "major"} if tonic is not None else None
    return editor.find_harmony(d["id"], bpm, offset, beats_per_bar, key)


@app.delete("/api/editor/{eid}")
def editor_delete(eid: str):
    _ed(eid)
    editor.delete(eid)
    return {"ok": True}


@app.post("/api/editor/{eid}/duplicate")
def editor_duplicate(eid: str):
    _ed(eid)
    return editor.duplicate(eid)


@app.post("/api/editor/{eid}/mix")
def editor_mix(eid: str, file: UploadFile = File(...)):
    _ed(eid)
    tmp = _save_upload(file)
    try:
        return editor.save_mix(eid, tmp)
    except editor.UserError as e:
        raise HTTPException(400, str(e))
    finally:
        tmp.unlink(missing_ok=True)


@app.post("/api/editor/{eid}/samples")
def editor_add_sample(eid: str, file: UploadFile = File(...)):
    _ed(eid)
    tmp = _save_upload(file)
    try:
        return editor.add_sample(eid, file.filename or "Sound", tmp)
    except editor.UserError as e:
        raise HTTPException(400, str(e))
    finally:
        tmp.unlink(missing_ok=True)


@app.delete("/api/editor/{eid}/samples/{sid}")
def editor_remove_sample(eid: str, sid: str):
    _ed(eid)
    return editor.remove_sample(eid, sid)


@app.get("/api/editor/{eid}/samples/{sid}.flac")
def editor_sample_file(eid: str, sid: str):
    _ed(eid)
    try:
        return FileResponse(editor.sample_file(eid, sid), media_type="audio/flac", headers={"Cache-Control": "max-age=31536000"})
    except KeyError:
        raise HTTPException(404, "Not found")


@app.get("/api/editor/{eid}/files/{name}")
def editor_file(eid: str, name: str):
    _ed(eid)
    try:
        f = editor.file(eid, name)
    except KeyError:
        raise HTTPException(404, "Not found")
    mt = {"flac": "audio/flac", "json": "application/json", "mp3": "audio/mpeg"}[name.rsplit(".", 1)[-1]]
    return FileResponse(f, media_type=mt, headers={"Cache-Control": "no-cache"})


@app.get("/api/editor/{eid}/download.{fmt}")
def editor_download(eid: str, fmt: str):
    _ed(eid)
    if fmt not in ("mp3", "wav", "flac"):
        raise HTTPException(404, "Use .mp3, .wav or .flac")
    try:
        f, name = editor.export(eid, fmt)
    except KeyError:
        raise HTTPException(404, "Export the mix first")
    return FileResponse(f, media_type={"mp3": "audio/mpeg", "wav": "audio/wav", "flac": "audio/flac"}[fmt], filename=name)


# -------------------------------------------------------------- vocal remover
def _song(sid: str) -> dict:
    try:
        return vocal_remover.view(sid)
    except KeyError:
        raise HTTPException(404, "Unknown song")


@app.get("/api/vocals")
def vocals_list():
    return {"songs": vocal_remover.list_songs(), **vocal_remover.engines()}


@app.post("/api/vocals")
def vocals_upload(files: list[UploadFile] = File(...), quality: str = Form("")):
    store.ROOT.mkdir(parents=True, exist_ok=True)
    results = []
    for f in files:
        tmp = _save_upload(f)
        try:
            results.append({"ok": True, "song": vocal_remover.add_song(f.filename or "song", tmp, quality or None)})
        except (vocal_remover.UserError, jobs.JobError) as e:
            results.append({"ok": False, "filename": f.filename, "error": str(e)})
        finally:
            tmp.unlink(missing_ok=True)
    return {"results": results, "songs": vocal_remover.list_songs()}


@app.get("/api/vocals/{sid}")
def vocals_get(sid: str):
    return _song(sid)


@app.patch("/api/vocals/{sid}")
def vocals_patch(sid: str, body: dict = Body(...)):
    _song(sid)
    vocal_remover.rename(sid, body.get("name"), body.get("tags"))
    return _song(sid)


@app.delete("/api/vocals/{sid}")
def vocals_delete(sid: str):
    _song(sid)
    vocal_remover.delete(sid)
    return {"ok": True}


@app.post("/api/vocals/{sid}/separate")
def vocals_separate(sid: str, body: dict = Body(default={})):
    _song(sid)
    vocal_remover.start(sid, body.get("quality"))
    return _song(sid)


@app.get("/api/vocals/{sid}/stems/{stem}.{ext}")
def vocals_stem(sid: str, stem: str, ext: str):
    _song(sid)
    try:
        f = vocal_remover.stem_file(sid, stem, ext)
    except KeyError:
        raise HTTPException(404, "Not ready")
    return FileResponse(f, media_type={"mp3": "audio/mpeg", "json": "application/json", "flac": "audio/flac"}[ext],
                        headers={"Cache-Control": "no-cache"})


@app.get("/api/vocals/{sid}/download/{stem}.{fmt}")
def vocals_download(sid: str, stem: str, fmt: str):
    _song(sid)
    if fmt not in ("mp3", "wav", "flac"):
        raise HTTPException(404, "Use .mp3, .wav or .flac")
    try:
        f, name = vocal_remover.export(sid, stem, fmt)
    except KeyError:
        raise HTTPException(404, "Not ready")
    except audio_io.AudioError as e:
        raise vocal_remover.UserError(str(e)) from e
    return FileResponse(f, media_type={"mp3": "audio/mpeg", "wav": "audio/wav", "flac": "audio/flac"}[fmt], filename=name)


@app.post("/api/vocals/{sid}/cover")
def vocals_cover(sid: str, file: UploadFile = File(...)):
    _song(sid)
    tmp = _save_upload(file)
    try:
        vocal_remover.set_cover(sid, tmp)
    except audio_io.AudioError as e:
        raise vocal_remover.UserError(str(e)) from e
    finally:
        tmp.unlink(missing_ok=True)
    return _song(sid)


@app.delete("/api/vocals/{sid}/cover")
def vocals_cover_delete(sid: str):
    _song(sid)
    vocal_remover.remove_cover(sid)
    return _song(sid)


@app.get("/api/vocals/{sid}/cover.jpg")
def vocals_cover_get(sid: str):
    _song(sid)
    f = vocal_remover.song_dir(sid) / "cover.jpg"
    if not f.exists():
        raise HTTPException(404, "No cover")
    return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})


@app.post("/api/vocals/{sid}/to-remix")
def vocals_to_remix(sid: str, body: dict = Body(...)):
    _song(sid)
    pid = body.get("project_id")
    if pid:
        _project(pid)
    try:
        return {"project_id": vocal_remover.to_remix(sid, body.get("stem", "instrumental"), pid)}
    except KeyError:
        raise HTTPException(404, "Not ready")


# ------------------------------------------------------------ distribution
def _album(aid: str) -> dict:
    try:
        return album.view(aid)
    except KeyError:
        raise HTTPException(404, "Album not found")


@app.get("/api/albums")
def albums_list():
    return album.list_albums()


@app.post("/api/albums")
def albums_create(body: dict = Body(default={})):
    return album.view(album.create(str(body.get("title", "")))["id"])


@app.get("/api/albums/sources")
def albums_sources():
    """Beat versions that can go on an album."""
    out = []
    for b in beats.list_beats():
        d = beats.load(b["id"])
        if d["versions"]:
            out.append({"bid": d["id"], "name": d["name"], "genres": d["spec"].get("genres", []),
                        "versions": [{"vid": v["id"], "number": v["number"], "duration": v["duration"],
                                      "liked": v.get("liked", False), "bpm": v.get("bpm"), "key": v.get("key")}
                                     for v in d["versions"]]})
    return out


@app.get("/api/albums/song-sources")
def albums_song_sources():
    """Finished Singing Studio songs that can go on an album."""
    out = []
    for x in singing.list_sessions():
        if not x.get("done"):
            continue
        d = singing.load(x["id"])
        r = d["result"]
        out.append({"sid": d["id"], "name": d["name"], "duration": r.get("duration"), "made": r.get("made"),
                    "bpm": r.get("tempo"), "key": (r.get("key") or {}).get("label"), "stale": bool(d.get("stale"))})
    return out


@app.get("/api/albums/{aid}")
def albums_get(aid: str):
    return _album(aid)


@app.patch("/api/albums/{aid}")
def albums_patch(aid: str, body: dict = Body(...)):
    _album(aid)
    album.edit(aid, body)
    return _album(aid)


@app.delete("/api/albums/{aid}")
def albums_delete(aid: str):
    _album(aid)
    album.delete(aid)
    return {"ok": True}


@app.post("/api/albums/{aid}/tracks")
def albums_add_tracks(aid: str, body: dict = Body(...)):
    _album(aid)
    try:
        album.add_tracks(aid, list(body.get("items", [])))
    except KeyError:
        raise HTTPException(404, "Beat version not found")
    return _album(aid)


@app.post("/api/albums/{aid}/plan")
def albums_plan(aid: str, body: dict = Body(default={})):
    _album(aid)
    album.start_plan(aid, body.get("seed"))
    return _album(aid)


@app.post("/api/albums/{aid}/render")
def albums_render(aid: str):
    _album(aid)
    album.start_render(aid)
    return _album(aid)


@app.post("/api/albums/{aid}/cover")
def albums_cover(aid: str, file: UploadFile = File(...)):
    _album(aid)
    tmp = _save_upload(file)
    try:
        album.set_cover(aid, tmp)
    finally:
        tmp.unlink(missing_ok=True)
    return _album(aid)


@app.delete("/api/albums/{aid}/cover")
def albums_cover_delete(aid: str):
    _album(aid)
    album.remove_cover(aid)
    return _album(aid)


@app.get("/api/albums/{aid}/cover.jpg")
def albums_cover_get(aid: str):
    _album(aid)
    f = album.album_dir(aid) / "cover.jpg"
    if not f.exists():
        raise HTTPException(404, "No cover")
    return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})


@app.get("/api/albums/{aid}/files/{num}.{ext}")
def albums_file(aid: str, num: str, ext: str):
    _album(aid)
    try:
        f = album.render_file(aid, num, ext)
    except KeyError:
        raise HTTPException(404, "Not made yet")
    media = {"mp3": "audio/mpeg", "flac": "audio/flac", "json": "application/json"}[ext]
    return FileResponse(f, media_type=media, headers={"Cache-Control": "no-cache"})


@app.get("/api/albums/{aid}/release-info.txt")
def albums_info(aid: str):
    return PlainTextResponse(album.release_info(_album(aid)))


@app.get("/api/albums/{aid}/kit.zip")
def albums_kit(aid: str):
    _album(aid)
    data, name = album.kit_zip(aid)
    from urllib.parse import quote
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


# -------------------------------------------------------------- singing studio
def _sing(sid: str) -> dict:
    try:
        return singing.view(sid)
    except KeyError:
        raise HTTPException(404, "Unknown song")


@app.get("/api/singing")
def singing_list():
    return {"sessions": singing.list_sessions()}


@app.post("/api/singing")
def singing_create(body: dict = Body(default={})):
    return singing.create(body.get("name") or "")


@app.get("/api/singing/{sid}")
def singing_get(sid: str):
    return _sing(sid)


@app.patch("/api/singing/{sid}")
def singing_patch(sid: str, body: dict = Body(...)):
    _sing(sid)
    singing.edit(sid, body)
    return _sing(sid)


@app.delete("/api/singing/{sid}")
def singing_delete(sid: str):
    _sing(sid)
    singing.delete(sid)
    return {"ok": True}


@app.post("/api/singing/{sid}/inputs/{slot}")
def singing_upload(sid: str, slot: str, file: UploadFile = File(...), recorded_offset: str = Form("")):
    _sing(sid)
    if slot not in singing.SLOTS:
        raise HTTPException(404, "Unknown slot")
    store.ROOT.mkdir(parents=True, exist_ok=True)
    tmp = _save_upload(file)
    try:
        try:
            rec = float(recorded_offset) if recorded_offset.strip() else None
        except ValueError:
            raise HTTPException(400, "recorded_offset must be a number")
        singing.set_input(sid, slot, file.filename or slot, tmp, rec)
    finally:
        tmp.unlink(missing_ok=True)
    return _sing(sid)


@app.post("/api/singing/{sid}/inputs/inst/beat")
def singing_from_beat(sid: str, body: dict = Body(...)):
    _sing(sid)
    try:
        singing.set_instrumental_from_beat(sid, body.get("bid", ""), body.get("vid", ""))
    except KeyError:
        raise HTTPException(404, "Unknown beat version")
    return _sing(sid)


@app.delete("/api/singing/{sid}/inputs/{slot}")
def singing_remove(sid: str, slot: str):
    _sing(sid)
    singing.remove_input(sid, slot)
    return _sing(sid)


@app.get("/api/singing/{sid}/inputs/{slot}.{ext}")
def singing_input_file(sid: str, slot: str, ext: str):
    _sing(sid)
    try:
        f = singing.input_file(sid, slot, ext)
    except KeyError:
        raise HTTPException(404, "Not there")
    return FileResponse(f, media_type="audio/mpeg" if ext == "mp3" else "application/json",
                        headers={"Cache-Control": "no-cache"})


@app.get("/api/singing/{sid}/trim")
def singing_trim_options(sid: str):
    _sing(sid)
    return singing.trim_options(sid)


@app.post("/api/singing/{sid}/trim")
def singing_trim(sid: str, body: dict = Body(default={})):
    """{"length": seconds} trims the instrumental; {"length": null} puts the full beat back."""
    _sing(sid)
    ln = body.get("length")
    try:
        ln = int(ln) if ln is not None else None
    except (TypeError, ValueError):
        raise HTTPException(400, "length must be a number of seconds or null")
    singing.set_trim(sid, ln)
    return _sing(sid)


@app.post("/api/singing/{sid}/make")
def singing_make(sid: str):
    _sing(sid)
    singing.start_make(sid)
    return _sing(sid)


@app.get("/api/singing/{sid}/out/{name}")
def singing_out(sid: str, name: str):
    _sing(sid)
    try:
        f = singing.out_file(sid, name)
    except KeyError:
        raise HTTPException(404, "Not ready")
    types = {"mp3": "audio/mpeg", "flac": "audio/flac", "json": "application/json"}
    return FileResponse(f, media_type=types[name.rsplit(".", 1)[1]], headers={"Cache-Control": "no-cache"})


@app.get("/api/singing/{sid}/download/{what}.{fmt}")
def singing_download(sid: str, what: str, fmt: str):
    _sing(sid)
    try:
        f, name = singing.export(sid, what, fmt)
    except KeyError:
        raise HTTPException(404, "Not ready")
    return FileResponse(f, media_type={"mp3": "audio/mpeg", "wav": "audio/wav", "flac": "audio/flac"}[fmt],
                        filename=name)


@app.get("/api/jobs/{jid}")
def job(jid: str):
    j = jobs.get(jid)
    if not j:
        raise HTTPException(404, "Unknown job")
    return jobs.public(j)


# -------------------------------------------------------------- frontend
if FRONTEND.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        f = FRONTEND / path
        if path and f.is_file() and FRONTEND in f.resolve().parents:
            return FileResponse(f)
        return FileResponse(FRONTEND / "index.html")
