"""Application operations used by the HTTP API (kept separate so they are testable)."""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import time
import uuid
from pathlib import Path

import numpy as np

from . import analysis as A
from . import audio_io, jobs, planner, providers, render, store
from .compat import Compat

log = logging.getLogger(__name__)
MAX_UPLOAD_MB = 4000  # videos can be large; only their sound is kept


class UserError(ValueError):
    """Message is shown to the user."""


# ------------------------------------------------------------------ tracks
def add_track(pid: str, filename: str, tmp_path: Path, replace_tid: str | None = None) -> dict:
    p = store.Project(pid)
    # The extension is only a hint: FFmpeg decides whether the file is readable, so
    # files with odd or missing extensions (e.g. from converters) still work.
    ext = Path(filename).suffix.lower()
    if ext not in audio_io.SUPPORTED and ext not in audio_io.VIDEO:
        ext = ".bin"
    size = tmp_path.stat().st_size
    if size > MAX_UPLOAD_MB * 1024 * 1024:
        raise UserError(f"{filename}: larger than {MAX_UPLOAD_MB} MB.")
    with store.lock(pid):
        d = p.load()
        if replace_tid is None and len(d["tracks"]) >= store.MAX_TRACKS:
            raise UserError(f"A project holds at most {store.MAX_TRACKS} recordings.")
        if replace_tid is not None and not any(t["id"] == replace_tid for t in d["tracks"]):
            raise UserError("Unknown recording.")
    tid = replace_tid or uuid.uuid4().hex[:8]
    src = p.source(tid, ext)
    src.parent.mkdir(parents=True, exist_ok=True)
    # remove previous source of a replaced track (any extension)
    for old in list(src.parent.glob(f"{tid}.*")) + list((p.dir / "exports").glob(f"{tid}.*")):
        old.unlink(missing_ok=True)
    shutil.move(str(tmp_path), src)
    try:
        info = audio_io.ingest(src, p.cache(tid), p.preview(tid))
    except audio_io.AudioError as e:
        src.unlink(missing_ok=True)
        raise UserError(f"{filename}: {e}") from e
    x = audio_io.load_cached(p.cache(tid))
    from_video = bool(info.get("has_video")) or ext == ".bin"
    if from_video:
        # keep a lossless copy of the sound instead of a potentially huge video
        flac = p.source(tid, ".flac")
        audio_io.encode_audio(x, flac, "flac")
        src.unlink(missing_ok=True)
        src = flac
    store.save_json(p.peaks(tid), audio_io.peaks(x, 1600))
    p.analysis_path(tid).unlink(missing_ok=True)
    p.invalidate_analysis()
    rec = {"id": tid, "filename": filename, "ext": ext, "size": size, "duration": round(info["duration"], 3),
           "format": info["codec"], "sample_rate": info["sample_rate"], "channels": info["channels"],
           "bit_rate": info.get("bit_rate"), "peak_db": info["peak_db"],
           "clipped_samples": info["clipped_samples"], "status": "ready", "analysis_status": "pending",
           "from_video": bool(info.get("has_video")), "stored_as": src.suffix.lstrip("."),
           "added": time.time()}

    def upd(d):
        if replace_tid:
            d["tracks"] = [rec if t["id"] == tid else t for t in d["tracks"]]
        else:
            d["tracks"].append(rec)
        d["plan"], d["plan_approved"] = None, False
    p.update(upd)
    return rec


def remove_track(pid: str, tid: str) -> None:
    p = store.Project(pid)

    def upd(d):
        if not any(t["id"] == tid for t in d["tracks"]):
            raise UserError("Unknown recording.")
        d["tracks"] = [t for t in d["tracks"] if t["id"] != tid]
        d["plan"], d["plan_approved"] = None, False
        d["settings"]["excluded_tracks"] = [x for x in d["settings"].get("excluded_tracks", []) if x != tid]
    p.update(upd)
    for f in list((p.dir / "sources").glob(f"{tid}.*")) + list((p.dir / "exports").glob(f"{tid}.*")) + [p.cache(tid), p.preview(tid), p.peaks(tid),
                                                          p.analysis_path(tid)]:
        Path(f).unlink(missing_ok=True)
    p.invalidate_analysis()


def reorder(pid: str, order: list[str]) -> None:
    def upd(d):
        ids = [t["id"] for t in d["tracks"]]
        if sorted(order) != sorted(ids):
            raise UserError("The new order must contain every recording exactly once.")
        d["tracks"] = sorted(d["tracks"], key=lambda t: order.index(t["id"]))
    store.Project(pid).update(upd)


# ---------------------------------------------------------------- analysis
def start_analysis(pid: str, force: bool = False) -> dict:
    p = store.Project(pid)
    d = p.load()
    if len(d["tracks"]) < store.MIN_TRACKS:
        raise UserError(f"Upload at least {store.MIN_TRACKS} recordings from the same soundtrack.")
    return jobs.submit(pid, "analysis", _analysis_job, pid, force)


def _set_track(pid, tid, **kw):
    def upd(d):
        for t in d["tracks"]:
            if t["id"] == tid:
                t.update(kw)
    store.Project(pid).update(upd)


def _analysis_job(progress, pid: str, force: bool) -> dict:
    p = store.Project(pid)
    d = p.load()
    tracks = d["tracks"]
    listener = providers.get("listener") if d.get("ai_listening") else None
    for k, t in enumerate(tracks):
        tid = t["id"]
        base = k / len(tracks) * 0.9
        if not force and p.analysis(tid) and p.analysis(tid).get("analysis_version") == 3:
            _set_track(pid, tid, analysis_status="done")
            continue
        _set_track(pid, tid, analysis_status="running")
        x = audio_io.load_cached(p.cache(tid), mmap=False)
        try:
            a = A.analyze_track(x, tid, lambda f, m: progress(base + f * 0.9 / len(tracks),
                                                              f"{t['filename']}: {m}"))
        except Exception as e:  # noqa: BLE001
            _set_track(pid, tid, analysis_status="error", analysis_error=str(e)[:300])
            raise jobs.JobError(f"Analysis of {t['filename']} failed: {e}") from e
        if listener:
            try:
                progress(base + 0.85 / len(tracks), f"{t['filename']}: AI listening")
                a["ai_listening"] = listener.listen(x, audio_io.SR)
            except Exception as e:  # noqa: BLE001
                a["ai_listening"] = {"error": str(e)[:300]}
        p.save_analysis(tid, a)
        _set_track(pid, tid, analysis_status="done", analysis_error=None)
    progress(0.93, "Comparing recordings: themes, roles, energy")
    analyses = [p.analysis(t["id"]) for t in tracks]
    info = A.finalize_project(analyses)
    p.save_info(info)
    progress(0.97, "Computing compatibility")
    comp = compatibility(pid, recompute=True)
    return {"themes": len(info["themes"]), "pairs": len(comp["section_pairs"])}


def analyses_for(pid: str) -> tuple[list[dict], dict, dict]:
    p = store.Project(pid)
    d = p.load()
    an = [p.analysis(t["id"]) for t in d["tracks"]]
    info = p.info()
    if any(a is None for a in an) or info is None:
        raise UserError("Analyse the recordings first.")
    return an, info, d


def compatibility(pid: str, recompute: bool = False) -> dict:
    p = store.Project(pid)
    if not recompute:
        c = store.read_json(p.compat_path)
        if c:
            return c
    an, info, d = analyses_for(pid)
    cm = Compat(an, info)
    tm = cm.track_matrix()
    pairs = cm.best_pairs(30)
    out = {"tracks": tm, "section_pairs": pairs, "computed": time.time()}
    store.save_json(p.compat_path, out)
    return out


def summarize_track_analysis(a: dict, info: dict) -> dict:
    heavy = {"melody_intervals", "mfcc_mean", "chroma", "head", "tail", "beats"}
    secs = []
    for s in a["sections"]:
        e = {k: v for k, v in s.items() if k not in heavy}
        e.update(info["sections"].get(s["id"], {}))
        e["description"] = A.describe_section(s, info["sections"].get(s["id"], {}))
        secs.append(e)
    out = {k: v for k, v in a.items() if k not in ("sections", "melody", "novelty")}
    out["tempo"] = {k: v for k, v in a["tempo"].items() if k != "beats"}
    out["chords"] = {"summary": a["chords"]["summary"], "confidence": a["chords"]["confidence"],
                     "method": a["chords"]["method"], "segments": a["chords"]["segments"][:120]}
    out["sections"] = secs
    out["melody_notes"] = len(a.get("melody", {}).get("notes", []))
    return out


# -------------------------------------------------------------------- plan
def generate_plan(pid: str, settings: dict | None = None) -> dict:
    an, info, d = analyses_for(pid)
    s = planner.merge_settings({**d["settings"], **(settings or {})})
    s["mode"] = "remix"  # the Ambient style is retired from the app
    if s.get("use_ai_extension") and providers.get("extension") is None:
        s["use_ai_extension"] = False  # no provider configured: plain DSP
    if len([t for t in d["tracks"] if t["id"] not in s["excluded_tracks"]]) < 1:
        raise UserError("All recordings are excluded.")
    bounds = _song_bounds(pid, [t["id"] for t in d["tracks"]]) if s.get("full_songs") else None
    pl = planner.Planner(an, info, s, [t["id"] for t in d["tracks"]], song_bounds=bounds)
    plan = pl.build()
    plan["created"] = time.time()
    plan["id"] = uuid.uuid4().hex[:8]

    def upd(dd):
        dd["settings"] = s
        dd["plan"] = plan
        dd["plan_approved"] = False
    store.Project(pid).update(upd)
    return plan


def _song_bounds(pid: str, tids: list[str]) -> dict:
    """Where each song's music starts and ends: leading and trailing silence (more than
    45 dB under the song's loud parts) is left out, so a mix never overlaps silence."""
    from .audio_io import load_cached
    p = store.Project(pid)
    out = {}
    for tid in tids:
        try:
            x = load_cached(p.cache(tid))
        except Exception:  # noqa: BLE001 - no audio: the analysis length is used
            continue
        SR = audio_io.SR
        h = SR // 20
        n = len(x) // h
        if n < 10:
            continue
        e = 10 * np.log10((x[: n * h].astype(np.float32) ** 2).reshape(n, h, -1).mean(axis=(1, 2)) + 1e-12)
        on = np.flatnonzero(e > max(-75.0, np.percentile(e, 95) - 45))
        if len(on):
            out[tid] = (max(0.0, on[0] * h / SR - 0.05), min(len(x) / SR, (on[-1] + 1) * h / SR + 0.15))
        del x
    return out


def edit_plan(pid: str, blocks: list[dict], fit: bool = False) -> dict:
    an, info, d = analyses_for(pid)
    if not d.get("plan"):
        raise UserError("Generate a plan first.")
    try:
        plan = planner.rebuild(blocks, an, info, d["settings"], [t["id"] for t in d["tracks"]], fit=fit)
    except ValueError as e:
        raise UserError(str(e)) from e
    plan["created"] = time.time()
    plan["id"] = d["plan"].get("id", uuid.uuid4().hex[:8])
    plan["edited"] = True

    def upd(dd):
        dd["plan"] = plan
        dd["plan_approved"] = False
    store.Project(pid).update(upd)
    return plan


def approve_plan(pid: str) -> None:
    def upd(d):
        if not d.get("plan"):
            raise UserError("Generate a plan first.")
        d["plan_approved"] = True
    store.Project(pid).update(upd)


def transition_preview(pid: str, block_id: str, span: float = 12.0) -> Path:
    p = store.Project(pid)
    an, info, d = analyses_for(pid)
    plan = d.get("plan")
    if not plan:
        raise UserError("Generate a plan first.")
    blocks = plan["blocks"]
    idx = next((i for i, b in enumerate(blocks) if b["id"] == block_id), None)
    if idx is None:
        raise UserError("Unknown block.")
    key = hashlib.sha1(json.dumps([blocks[max(0, idx - 1)], blocks[idx], plan["settings"]],
                                  sort_keys=True, default=str).encode()).hexdigest()[:16]
    out = p.preview_dir / f"{key}.mp3"
    if out.exists():
        return out
    j = blocks[idx]["start"]
    w = (max(0.0, j - span), min(plan["total_duration"], j + span))
    caches = {t["id"]: p.cache(t["id"]) for t in d["tracks"]}
    r = render.Renderer(caches, json.loads(json.dumps(plan)), an)
    tmp = p.preview_dir / f"{key}.wav"
    r.render(tmp, window=w)
    import soundfile as sf
    x, _ = sf.read(str(tmp), dtype="float32", always_2d=True)
    from . import dsp
    lufs = dsp.loudness(x)
    if lufs > -70:
        x = dsp.limiter(x * 10 ** ((-16 - lufs) / 20), -1.2)
    audio_io.encode_mp3(x, out, "192k")
    tmp.unlink(missing_ok=True)
    return out


# ------------------------------------------------------------------ render
def start_render(pid: str) -> dict:
    p = store.Project(pid)
    d = p.load()
    if not d.get("plan"):
        raise UserError("Generate and review a plan first.")
    if not d.get("plan_approved"):
        raise UserError("Approve the composition plan before generating the full composition.")
    rid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]

    def upd(dd):
        dd["renders"].insert(0, {"id": rid, "status": "queued", "created": time.time(),
                                 "duration": dd["plan"]["total_duration"], "settings": dd["plan"]["settings"]})
    p.update(upd)
    return jobs.submit(pid, "render", _render_job, pid, rid)


def _render_job(progress, pid: str, rid: str) -> dict:
    p = store.Project(pid)
    an, info, d = analyses_for(pid)
    plan = json.loads(json.dumps(d["plan"]))
    out = p.render_dir(rid)
    out.mkdir(parents=True, exist_ok=True)

    def set_render(**kw):
        def upd(dd):
            for r in dd["renders"]:
                if r["id"] == rid:
                    r.update(kw)
        p.update(upd)
    set_render(status="running")
    try:
        caches = {t["id"]: p.cache(t["id"]) for t in d["tracks"]}
        prov = providers.get("extension") if plan["settings"].get("use_ai_extension") else None
        r = render.Renderer(caches, plan, an, provider=prov, progress=progress)
        info_r = r.render(out / "premaster.wav")
        mi = render.master(out / "premaster.wav", out / "composition.wav", out / "composition.mp3", progress)
        (out / "premaster.wav").unlink(missing_ok=True)
        progress(0.97, "Quality checks")
        qa = render.qa_report(plan, mi, out / "composition.wav", out / "composition.mp3")
        store.save_json(out / "peaks.json", mi["peaks"])
        store.save_json(out / "plan.json", plan)
        report = {"render": info_r, "master": {k: v for k, v in mi.items() if k != "peaks"}, "qa": qa}
        store.save_json(out / "report.json", report)
        files = {f: (out / f).stat().st_size for f in ("composition.wav", "composition.mp3")}
        set_render(status="done", finished=time.time(), files=files,
                   qa={k: qa[k] for k in ("integrated_lufs", "true_peak_dbtp", "clipped_samples",
                                          "duration_s", "issues", "passed", "silence_gaps")})
        _cleanup_renders(pid)
        return {"render_id": rid}
    except Exception as e:
        set_render(status="error", error=str(e)[:400])
        (out / "premaster.wav").unlink(missing_ok=True)
        raise


def _cleanup_renders(pid: str, keep: int = 3) -> None:
    p = store.Project(pid)
    d = p.load()
    done = [r for r in d["renders"] if r["status"] in ("done", "error")]
    for r in done[keep:]:
        shutil.rmtree(p.render_dir(r["id"]), ignore_errors=True)

    def upd(dd):
        ids = {r["id"] for r in done[keep:]}
        dd["renders"] = [r for r in dd["renders"] if r["id"] not in ids]
    if done[keep:]:
        p.update(upd)


# ------------------------------------------------------------- project view
def project_view(pid: str) -> dict:
    p = store.Project(pid)
    d = p.load()
    info = p.info()
    tracks = []
    for t in d["tracks"]:
        e = dict(t)
        a = p.analysis(t["id"])
        if a and info:
            e["analysis"] = summarize_track_analysis(a, info)
        tracks.append(e)
    themes = info["themes"] if info else []
    for th in themes:
        th.pop("members", None)
    return {**d, "tracks": tracks, "themes": themes, "providers": providers.registry(),
            "limits": {"min_tracks": store.MIN_TRACKS, "max_tracks": store.MAX_TRACKS}}


__all__ = ["UserError", "np"]
