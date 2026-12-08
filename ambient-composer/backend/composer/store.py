"""File-based project storage (one folder per project, JSON metadata, atomic writes)."""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import uuid
from pathlib import Path

from .planner import DEFAULT_SETTINGS

ROOT = Path(os.environ.get("COMPOSER_DATA", Path(__file__).resolve().parents[2] / "data"))
MAX_TRACKS = 20
MIN_TRACKS = 3
_locks: dict[str, threading.RLock] = {}
_glock = threading.Lock()


def lock(pid: str) -> threading.RLock:
    with _glock:
        return _locks.setdefault(pid, threading.RLock())


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False))
    os.replace(tmp, path)


def _read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


class Project:
    def __init__(self, pid: str):
        self.id = pid
        self.dir = ROOT / "projects" / pid

    # paths
    @property
    def meta_path(self) -> Path:
        return self.dir / "project.json"

    def source(self, tid: str, ext: str) -> Path:
        return self.dir / "sources" / f"{tid}{ext}"

    def cache(self, tid: str) -> Path:
        return self.dir / "cache" / f"{tid}.npy"

    def preview(self, tid: str) -> Path:
        return self.dir / "cache" / f"{tid}.preview.mp3"

    def peaks(self, tid: str) -> Path:
        return self.dir / "cache" / f"{tid}.peaks.json"

    def analysis_path(self, tid: str) -> Path:
        return self.dir / "analysis" / f"{tid}.json"

    @property
    def info_path(self) -> Path:
        return self.dir / "analysis" / "project_info.json"

    @property
    def compat_path(self) -> Path:
        return self.dir / "analysis" / "compatibility.json"

    def render_dir(self, rid: str) -> Path:
        return self.dir / "renders" / rid

    @property
    def preview_dir(self) -> Path:
        return self.dir / "previews"

    # metadata
    def load(self) -> dict:
        d = _read_json(self.meta_path)
        if d is None:
            raise KeyError(self.id)
        return d

    def save(self, d: dict) -> None:
        d["updated"] = time.time()
        _write_json(self.meta_path, d)

    def update(self, fn) -> dict:
        with lock(self.id):
            d = self.load()
            fn(d)
            self.save(d)
            return d

    def analysis(self, tid: str) -> dict | None:
        return _read_json(self.analysis_path(tid))

    def save_analysis(self, tid: str, a: dict) -> None:
        _write_json(self.analysis_path(tid), a)

    def info(self) -> dict | None:
        return _read_json(self.info_path)

    def save_info(self, info: dict) -> None:
        _write_json(self.info_path, info)

    def invalidate_analysis(self) -> None:
        for p in (self.info_path, self.compat_path):
            p.unlink(missing_ok=True)


def create(name: str) -> dict:
    pid = uuid.uuid4().hex[:12]
    p = Project(pid)
    d = {"id": pid, "name": name.strip()[:120] or "Untitled soundtrack", "created": time.time(),
         "tracks": [], "settings": json.loads(json.dumps(DEFAULT_SETTINGS)), "plan": None,
         "plan_approved": False, "renders": [], "jobs": {}, "ai_listening": False}
    p.dir.mkdir(parents=True, exist_ok=True)
    p.save(d)
    return d


def list_projects() -> list[dict]:
    out = []
    base = ROOT / "projects"
    if not base.exists():
        return out
    for d in base.iterdir():
        m = _read_json(d / "project.json")
        if m:
            out.append({"id": m["id"], "name": m["name"], "created": m["created"],
                        "updated": m.get("updated"), "tracks": len(m["tracks"]),
                        "renders": len([r for r in m.get("renders", []) if r.get("status") == "done"]),
                        "duration_min": m.get("settings", {}).get("duration_min")})
    out.sort(key=lambda x: -(x.get("updated") or 0))
    return out


def delete(pid: str) -> None:
    p = Project(pid)
    with lock(pid):
        shutil.rmtree(p.dir, ignore_errors=True)


def save_json(path: Path, data) -> None:
    _write_json(path, data)


def read_json(path: Path, default=None):
    return _read_json(path, default)
