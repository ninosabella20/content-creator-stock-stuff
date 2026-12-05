"""The script that runs on a Kaggle GPU to generate beats with ACE-Step 1.5.

``render_script(job)`` returns Python source with the job embedded. It runs as a
private Kaggle "script" kernel (GPU + internet), installs ACE-Step in its own
environment (uv), generates the requested variations and writes to
/kaggle/working: ``beat_<n>.flac`` plus ``result.json`` (status, seeds, the
tempo/key the model chose) and ``log.txt``. Models download to /tmp so they are
not counted as notebook output.
"""
from __future__ import annotations

import json

ACE_REPO = "https://github.com/ACE-Step/ACE-Step-1.5.git"

_TEMPLATE = r'''
# Music Studio - Beat Maker job (generated; safe to delete)
import json, os, shutil, subprocess, sys, time, traceback, glob

JOB = json.loads(__JOB_JSON__)
OUT = "/kaggle/working"
ACE = "/tmp/ace"
os.makedirs(OUT, exist_ok=True)
LOG = open(os.path.join(OUT, "log.txt"), "a", buffering=1)
STATUS = {"ok": False, "stage": "starting", "job_id": JOB["job_id"], "started": time.time(), "beats": []}


def save():
    STATUS["updated"] = time.time()
    with open(os.path.join(OUT, "result.json"), "w") as f:
        json.dump(STATUS, f)


def stage(name):
    STATUS["stage"] = name
    print("== stage:", name, flush=True)
    LOG.write("== stage: %s\n" % name)
    save()


def sh(cmd, cwd=None, env=None):
    LOG.write("$ %s\n" % cmd)
    t = time.time()
    r = subprocess.run(cmd, shell=True, cwd=cwd, env=env, stdout=LOG, stderr=subprocess.STDOUT)
    LOG.write("(exit %s after %.0fs)\n" % (r.returncode, time.time() - t))
    if r.returncode != 0:
        raise RuntimeError("command failed (%s): %s" % (r.returncode, cmd))


GEN = r"""
import json, os, sys, shutil
job = json.load(open(sys.argv[1]))
from acestep.handler import AceStepHandler
from acestep.llm_inference import LLMHandler
from acestep.inference import GenerationParams, GenerationConfig, generate_music
root = os.getcwd()
dit = AceStepHandler()
print("init dit:", dit.initialize_service(project_root=root, config_path="acestep-v15-turbo", device="cuda"), flush=True)
llm = LLMHandler()
print("init lm:", llm.initialize(checkpoint_dir=os.path.join(root, "checkpoints"),
                                 lm_model_path=job.get("lm", "acestep-5Hz-lm-1.7B"), backend="pt", device="cuda"), flush=True)
params = GenerationParams(task_type="text2music", caption=job["caption"], lyrics="[Instrumental]",
                          instrumental=True, bpm=job.get("bpm"), keyscale=job.get("key") or "",
                          timesignature=job.get("timesig") or "", duration=float(job["duration"]),
                          inference_steps=int(job.get("steps", 8)), shift=3.0, seed=-1, thinking=True)
import torch
want = int(job["variations"])
per = max(1, int(360 // max(1.0, float(job["duration"]))))  # <= 6 min of audio per GPU batch (T4 has 15 GiB)
out, err, ok = [], None, False
while len(out) < want:
    b = min(per, want - len(out))
    try:
        res = generate_music(dit, llm, params, GenerationConfig(batch_size=b, audio_format="flac", use_random_seed=True),
                             save_dir="/tmp/ace_out")
    except Exception as e:
        if "out of memory" in str(e).lower() and b > 1:
            print("GPU memory full with %d at once; retrying one at a time" % b, flush=True)
            per = 1
            torch.cuda.empty_cache()
            continue
        raise
    print("success:", getattr(res, "success", None), getattr(res, "error", None), getattr(res, "status_message", None), flush=True)
    got = getattr(res, "audios", []) or []
    if not got:
        err = getattr(res, "error", None) or "the model returned no audio"
        break
    ok = True
    for a in got:
        dst = "/kaggle/working/beat_%d.flac" % (len(out) + 1)
        shutil.copy(a["path"], dst)
        p = a.get("params") or {}
        meta = {"file": os.path.basename(dst), "seed": p.get("seed")}
        for k in ("bpm", "keyscale", "timesignature", "duration", "caption"):
            if k in p:
                meta[k] = p[k]
        out.append(meta)
json.dump({"success": ok and bool(out), "error": err,
           "beats": out}, open("/tmp/gen_result.json", "w"), default=str)
"""

try:
    if JOB.get("expires_at") and time.time() > JOB["expires_at"]:
        # Kaggle only started this run after the app had stopped waiting: do nothing
        STATUS["error"] = "expired: started after the app stopped waiting"
        stage("expired")
        raise SystemExit(0)
    stage("checking GPU")
    sh("nvidia-smi")
    stage("installing ACE-Step")
    sh("pip install -q uv")
    if not os.path.isdir(ACE):
        sh("git clone --depth 1 %s %s" % (JOB["repo"], ACE))
    # MPLBACKEND: Kaggle sets a notebook-only matplotlib backend that crashes ACE-Step's own matplotlib
    env = dict(os.environ, ACESTEP_CHECKPOINTS_DIR=os.path.join(ACE, "checkpoints"), UV_LINK_MODE="copy", MPLBACKEND="Agg")
    sh("uv sync", cwd=ACE, env=env)
    stage("downloading the model")
    sh("uv run acestep-download", cwd=ACE, env=env)
    stage("generating")
    with open("/tmp/job.json", "w") as f:
        json.dump(JOB, f)
    with open(os.path.join(ACE, "gen_job.py"), "w") as f:
        f.write(GEN)
    sh("uv run python gen_job.py /tmp/job.json", cwd=ACE, env=env)
    res = json.load(open("/tmp/gen_result.json"))
    STATUS["beats"] = res["beats"]
    STATUS["ok"] = bool(res["beats"])
    STATUS["error"] = None if res["beats"] else (res.get("error") or "the model returned no audio")
    stage("done")
except SystemExit:
    pass
except Exception as e:
    STATUS["ok"] = False
    STATUS["error"] = "%s: %s" % (type(e).__name__, e)
    LOG.write(traceback.format_exc())
    save()
    print("FAILED:", STATUS["error"], flush=True)
finally:
    STATUS["finished"] = time.time()
    save()
    LOG.close()
'''


def render_script(job: dict) -> str:
    """Kaggle kernel source for one generation job."""
    payload = {**job, "repo": job.get("repo", ACE_REPO)}
    return _TEMPLATE.replace("__JOB_JSON__", repr(json.dumps(payload)))


def kernel_metadata(username: str, slug: str, code_file: str = "beat_job.py") -> dict:
    return {
        "id": f"{username}/{slug}",
        "title": slug.replace("-", " ").title(),
        "code_file": code_file,
        "language": "python",
        "kernel_type": "script",
        "is_private": "true",
        "enable_gpu": "true",
        "enable_internet": "true",
        "machine_shape": "NvidiaTeslaT4",
        "dataset_sources": [],
        "competition_sources": [],
        "kernel_sources": [],
        "model_sources": [],
    }
