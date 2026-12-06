"""Background jobs (analysis, rendering) on a small thread pool with progress."""
from __future__ import annotations

import logging
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor

from . import store

log = logging.getLogger(__name__)
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="composer-job")
# Long, all-cores jobs (vocal separation) queue here one at a time, so they never block analysis or renders.
_heavy = ThreadPoolExecutor(max_workers=1, thread_name_prefix="composer-heavy")
# Jobs that mostly wait on Kaggle (polling) get their own threads, so a few builds waiting in a
# session never hold up analysis or renders.
_io = ThreadPoolExecutor(max_workers=16, thread_name_prefix="composer-io")
_jobs: dict[str, dict] = {}
_lock = threading.Lock()


class JobError(RuntimeError):
    """Error whose message is meant for the user."""


def get(jid: str) -> dict | None:
    return _jobs.get(jid)


def running(pid: str, kind: str) -> dict | None:
    for j in _jobs.values():
        if j["project_id"] == pid and j["type"] == kind and j["status"] in ("queued", "running"):
            return j
    return None


def submit(pid: str, kind: str, fn, *args, heavy: bool = False, io: bool = False) -> dict:
    with _lock:
        if running(pid, kind):
            raise JobError(f"A {kind} job is already running for this project.")
        jid = uuid.uuid4().hex[:10]
        job = {"id": jid, "project_id": pid, "type": kind, "status": "queued", "progress": 0.0,
               "message": "Queued", "error": None, "created": time.time(), "result": None}
        _jobs[jid] = job
    _mirror(job)

    def progress(p: float, msg: str) -> None:
        job["progress"] = round(max(job["progress"], min(1.0, p)), 3)
        job["message"] = msg
        if time.time() - job.get("_last_save", 0) > 1.5:
            job["_last_save"] = time.time()
            _mirror(job)

    def run():
        job["status"], job["started"] = "running", time.time()
        _mirror(job)
        try:
            job["result"] = fn(progress, *args)
            job["status"], job["progress"], job["message"] = "done", 1.0, "Finished"
        except JobError as e:
            job["status"], job["error"] = "error", str(e)
        except Exception as e:  # noqa: BLE001
            log.error("job %s failed\n%s", jid, traceback.format_exc())
            job["status"], job["error"] = "error", f"Unexpected error: {e}"
        job["finished"] = time.time()
        _mirror(job)

    (_heavy if heavy else _io if io else _pool).submit(run)
    return job


def public(job: dict) -> dict:
    return {k: v for k, v in job.items() if not k.startswith("_") and k != "result"}


def _mirror(job: dict) -> None:
    try:
        p = store.Project(job["project_id"])
        p.update(lambda d: d.setdefault("jobs", {}).__setitem__(job["type"], public(job)))
    except KeyError:
        pass
