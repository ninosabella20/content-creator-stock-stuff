"""Live Kaggle session for the Beat Maker.

Background ("commit") runs on Kaggle can queue for a long time, while interactive
sessions start in about a minute. Kaggle doesn't let apps start interactive sessions,
so the app prepares a notebook and opens it; the user clicks Run All once. The
notebook then installs ACE-Step, loads the model once and keeps serving jobs.

The app and the notebook talk through two private Kaggle datasets in the user's
account (no tunnels, nothing exposed):

* ``music-studio-jobs``    – written by the app: ``jobs.json`` {session, stop, jobs[]} and the
  short reference clips (``ref_<job_id>.mp3``) that jobs point to
* ``music-studio-results`` – written by the notebook: ``status.json`` plus finished
  beats as flat files ``<job_id>__beat_<n>.flac`` and ``<job_id>__result.json``.

The notebook needs the user's Kaggle token as a Kaggle Secret named
``KAGGLE_API_TOKEN`` (one-time setup) to read/write those datasets.
"""
from __future__ import annotations

import json
import tempfile
import threading
import time
import uuid
from pathlib import Path

from . import store

NOTEBOOK_SLUG = "music-studio-live"
JOBS_SLUG = "music-studio-jobs"
RESULTS_SLUG = "music-studio-results"
IDLE_EXIT_MIN = 30  # the notebook stops itself this long after its last job finished (or after it got ready)
MAX_PENDING = 12    # builds waiting in a session at once
STATUS_MAX_AGE = 8  # seconds; several builds waiting at once share one status download
_lock = threading.Lock()

WORKER = r'''
# Music Studio - live Beat Maker session. Started from the Music Studio app.
# Keep this tab open while you make beats; it stops by itself __IDLE__ min after the last job finished.
import json, os, shutil, subprocess, sys, time, traceback, glob

USER = "__USER__"
JOBS = f"{USER}/__JOBS__"
RESULTS = f"{USER}/__RESULTS__"
IDLE_EXIT = __IDLE__ * 60
ACE = "/tmp/ace"
OUT = "/tmp/ms_results"
SCORE_SRC = __SCORE__  # picks the best take (Music Studio's beat_quality.py)
# Kaggle sets KAGGLE_KERNEL_RUN_TYPE, Colab sets COLAB_RELEASE_TAG (Colab also has a /kaggle folder)
ON_KAGGLE = bool(os.environ.get("KAGGLE_KERNEL_RUN_TYPE"))
ON_COLAB = not ON_KAGGLE and (bool(os.environ.get("COLAB_RELEASE_TAG")) or os.path.isdir("/content"))
HOST = "Colab" if ON_COLAB else "Kaggle"
LOG_DIR = "/content" if ON_COLAB else ("/kaggle/working" if os.path.isdir("/kaggle/working") else "/tmp")
os.makedirs(LOG_DIR, exist_ok=True)
LOG = open(LOG_DIR + "/live_log.txt", "a", buffering=1)


def log(*a):
    msg = " ".join(str(x) for x in a)
    print(time.strftime("%H:%M:%S"), msg, flush=True)
    LOG.write(time.strftime("%H:%M:%S ") + msg + "\n")


def sh(cmd, cwd=None, env=None, check=True):
    r = subprocess.run(cmd, shell=True, cwd=cwd, env=env, stdout=LOG, stderr=subprocess.STDOUT)
    if check and r.returncode != 0:
        raise RuntimeError("command failed (%s): %s" % (r.returncode, cmd))
    return r.returncode


# ---- 1. credentials for the private datasets (a Kaggle Secret, or a Colab secret)
try:
    if ON_COLAB:
        from google.colab import userdata
        os.environ["KAGGLE_API_TOKEN"] = userdata.get("KAGGLE_API_TOKEN")
    else:
        from kaggle_secrets import UserSecretsClient
        os.environ["KAGGLE_API_TOKEN"] = UserSecretsClient().get_secret("KAGGLE_API_TOKEN")
except Exception as e:
    print("\n" + "!" * 70)
    print("Music Studio needs your Kaggle token as a Secret (one-time setup):")
    if ON_COLAB:
        print("  Click the key icon in the left bar (Secrets) -> + Add new secret: name KAGGLE_API_TOKEN,")
        print("  value = your Kaggle token, switch 'Notebook access' on, then Runtime -> Run all again.")
    else:
        print("  Add-ons -> Secrets -> + Add Secret: label KAGGLE_API_TOKEN, value = your token,")
        print("  tick it to attach it to this notebook, then click Run All again.")
    print("!" * 70)
    raise SystemExit(f"Missing secret: {e}")
if subprocess.run("nvidia-smi", shell=True, capture_output=True).returncode != 0:
    print("\n" + "!" * 70)
    print("No GPU in this session. " + ("Runtime -> Change runtime type -> T4 GPU -> Save, then Run all again."
                                        if ON_COLAB else "Settings (right panel) -> Accelerator -> GPU T4 x2."))
    print("!" * 70)
    raise SystemExit("no GPU")
sh("pip install -q -U kaggle six")
os.makedirs(OUT, exist_ok=True)

meta = {"title": "Music Studio Results", "id": RESULTS, "licenses": [{"name": "CC0-1.0"}]}
json.dump(meta, open(os.path.join(OUT, "dataset-metadata.json"), "w"))
STATUS = {"stage": "starting", "ready": False, "session": None, "done": [], "error": None, "host": HOST}


def publish(note):
    STATUS["updated"] = time.time()
    json.dump(STATUS, open(os.path.join(OUT, "status.json"), "w"))
    rc = sh(f'kaggle datasets version -p {OUT} -m "{note}" -d -q', check=False)
    if rc != 0:
        log("warning: could not publish results (will retry with the next update)")


def read_jobs():
    d = "/tmp/ms_jobs"
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    if sh(f"kaggle datasets download {JOBS} -f jobs.json -p {d} -o -q", check=False) != 0:
        return None
    for f in glob.glob(d + "/*"):
        if f.endswith(".zip"):
            sh(f"cd {d} && unzip -o -q {f}", check=False)
    try:
        return json.load(open(os.path.join(d, "jobs.json")))
    except Exception:
        return None


first = read_jobs()
if not first:
    raise SystemExit("Could not read the job list. Is the KAGGLE_API_TOKEN secret correct?")
SESSION = first.get("session")
STATUS["session"] = SESSION
STATUS["stage"] = "installing the music model"
publish("installing")

# ---- 2. install ACE-Step and load the model once
try:
    log("GPU:", subprocess.run("nvidia-smi --query-gpu=name,memory.total --format=csv,noheader", shell=True,
                               capture_output=True, text=True).stdout.strip())
    if not os.path.isdir(ACE):
        sh(f"git clone --depth 1 https://github.com/ACE-Step/ACE-Step-1.5.git {ACE}")
    # MPLBACKEND: Kaggle sets a notebook-only matplotlib backend that crashes ACE-Step's own matplotlib
    env = dict(os.environ, UV_LINK_MODE="copy", MPLBACKEND="Agg")
    sh("pip install -q uv")
    sh("uv sync", cwd=ACE, env=env)
    sh("uv run acestep-download", cwd=ACE, env=env)
    # the larger, better-sounding XL model when the GPU (16 GB) and memory can hold it; the server falls back
    # to the standard model by itself if it doesn't load or misbehaves
    gpu_mb = subprocess.run("nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits", shell=True,
                            capture_output=True, text=True).stdout.split()
    ram_gb = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    if gpu_mb and float(gpu_mb[0]) >= 14000 and ram_gb >= 24:
        STATUS["stage"] = "installing the music model"
        if sh("uv run acestep-download --model acestep-v15-xl-turbo", cwd=ACE, env=env, check=False) != 0:
            log("could not download the XL model; using the standard one")
    open(os.path.join(ACE, "ms_score.py"), "w").write(SCORE_SRC)
    log("model installed")
except Exception as e:
    STATUS.update(stage="failed", error=f"install: {e}")
    publish("failed")
    raise

SERVER = r"""
import json, os, sys, time, shutil, traceback
import torch
import soundfile as sf
from acestep.handler import AceStepHandler
from acestep.llm_inference import LLMHandler
from acestep.inference import GenerationParams, GenerationConfig, generate_music, understand_music
import ms_score
root = os.getcwd()
XL, STD = "acestep-v15-xl-turbo", "acestep-v15-turbo"
dit = AceStepHandler()
llm = LLMHandler()
MODEL = {"name": None}


def load_dit(name, offload):
    torch.cuda.empty_cache()
    try:
        msg, ok = dit.initialize_service(project_root=root, config_path=name, device="cuda", offload_to_cpu=offload)
    except Exception as e:
        msg, ok = "%s: %s" % (type(e).__name__, e), False
    print("DIT", name, ok, str(msg)[:300], flush=True)
    if ok:
        MODEL["name"] = "XL turbo" if name == XL else "turbo"
    return ok


gpu_gb = torch.cuda.get_device_properties(0).total_memory / 2**30
ram_gb = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
# XL on a 16 GB card: the decoder and text encoder wait in normal memory between uses, as ACE-Step advises
if not (gpu_gb >= 14 and ram_gb >= 24 and os.path.isdir(os.path.join(root, "checkpoints", XL)) and load_dit(XL, True)):
    if not load_dit(STD, False):
        raise SystemExit("the music model did not load")
print("LM", llm.initialize(checkpoint_dir=os.path.join(root, "checkpoints"), lm_model_path="acestep-5Hz-lm-1.7B",
                           backend="pt", device="cuda", offload_to_cpu=MODEL["name"] == "XL turbo")[1], flush=True)
print("READY", MODEL["name"], flush=True)


def fall_back(why):
    # XL misbehaved (out of memory, or silent/broken audio): the standard model for the rest of the session
    print("falling back to the standard model:", why, flush=True)
    if not load_dit(STD, False):
        raise RuntimeError("the standard model did not load either")
    llm.offload_to_cpu = False


def understand(path):
    # the model's own description of a reference clip (caption, tempo, key, metre)
    codes = dit.convert_src_audio_to_codes(path)
    if not codes or not codes.startswith("<|audio_code_"):
        return {"ok": False, "error": (codes or "no audio codes")[:300]}
    r = understand_music(llm, audio_codes=codes, temperature=0.3)
    if not r.success:
        return {"ok": False, "error": r.error or r.status_message}
    return {"ok": True, "understanding": {"caption": r.caption, "bpm": r.bpm, "keyscale": r.keyscale,
                                           "timesignature": r.timesignature, "language": r.language}}


def one_take(p):
    res = generate_music(dit, llm, p, GenerationConfig(batch_size=1, audio_format="flac", use_random_seed=True),
                         save_dir="/tmp/ace_out")
    got = getattr(res, "audios", []) or []
    if not got:
        raise RuntimeError(str(getattr(res, "error", None) or "no audio"))
    a = got[0]
    y, sr = sf.read(a["path"], always_2d=True)
    sc = ms_score.score(y, sr, p.bpm)
    return a, sc


def best_of(p, takes, label):
    # several takes of the same version, scored; the best one is kept (Suno-style "pick the best take")
    found = []
    for t in range(takes):
        print("PROGRESS %s, take %d of %d" % (label, t + 1, takes), flush=True)
        try:
            a, sc = one_take(p)
        except Exception as e:
            if "out of memory" in str(e).lower() and MODEL["name"] == "XL turbo":
                fall_back("out of memory")
                a, sc = one_take(p)
            else:
                raise
        print("take score", sc["score"], sc.get("reason") or "", json.dumps(sc["parts"]), flush=True)
        found.append((a, sc))
        torch.cuda.empty_cache()
    if all(sc["broken"] for _, sc in found) and MODEL["name"] == "XL turbo":
        fall_back("broken audio")
        return best_of(p, takes, label)
    k = ms_score.best([sc for _, sc in found])
    return found[k][0], found[k][1], [sc["score"] for _, sc in found]


for line in sys.stdin:
    job = json.loads(line)
    if job.get("type") == "understand":
        try:
            out = understand(job["ref_path"])
        except Exception as e:
            out = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
            traceback.print_exc()
        print("RESULT " + json.dumps(out, default=str), flush=True)
        continue
    try:
        params = GenerationParams(task_type="text2music", caption=job["caption"], lyrics="[Instrumental]",
                                  instrumental=True, bpm=job.get("bpm"), keyscale=job.get("key") or "",
                                  timesignature="4", duration=float(job["duration"]), inference_steps=8,
                                  shift=3.0, seed=-1, thinking=True,
                                  reference_audio=job.get("ref_path") or None)
        want = int(job["variations"])
        takes = int(min(3, max(1, int(job.get("takes") or 1))))
        plan = job.get("plan") or [{"hint": "", "lm_temperature": 0.85, "use_ref": True}] * want
        # one version at a time, each with its own arrangement direction, song sections, creativity and seed,
        # so the batch doesn't come back as the same song several times
        beats, err = [], None
        for i, it in enumerate(plan[:want]):
            extra = ". ".join(x.rstrip(".") for x in (it.get("hook"), it.get("hint")) if x)
            cap = (job["caption"].rstrip(".") + ". " + extra + ".")[:512] if extra else job["caption"]
            p1 = GenerationParams(**{**params.__dict__, "caption": cap,
                                     "lyrics": it.get("lyrics") or "[Instrumental]",
                                     "lm_temperature": float(it.get("lm_temperature", 0.85)),
                                     "reference_audio": (job.get("ref_path") or None) if it.get("use_ref") else None})
            try:
                a, sc, scores = best_of(p1, takes, "version %d of %d" % (i + 1, want))
            except Exception as e:
                err = "%s: %s" % (type(e).__name__, e)
                traceback.print_exc()
                continue
            if sc["broken"]:
                err = "the model returned broken audio (%s)" % sc.get("reason")
                continue
            name = "%s__beat_%d.flac" % (job["job_id"], i + 1)
            shutil.copy(a["path"], os.path.join("/tmp/ms_results", name))
            pp = a.get("params") or {}
            beats.append({"file": name, "seed": pp.get("seed"), "bpm": pp.get("bpm"), "keyscale": pp.get("keyscale"),
                          "model": MODEL["name"], "score": sc["score"], "takes": scores})
        out = {"ok": bool(beats), "error": None if beats else err, "beats": beats, "model": MODEL["name"]}
    except Exception as e:
        out = {"ok": False, "error": "%s: %s" % (type(e).__name__, e), "beats": []}
        traceback.print_exc()
    print("RESULT " + json.dumps(out, default=str), flush=True)
"""
open(os.path.join(ACE, "ms_server.py"), "w").write(SERVER)
STATUS["stage"] = "loading the model"
publish("loading")
proc = subprocess.Popen("uv run python ms_server.py", shell=True, cwd=ACE, env=env, text=True,
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=LOG, bufsize=1)
for line in proc.stdout:
    log("server:", line.strip())
    if line.startswith("READY"):
        STATUS["model"] = line[5:].strip() or None
        break
else:
    STATUS.update(stage="failed", error="the model did not load (see live_log.txt)")
    publish("failed")
    raise SystemExit("model failed to load")
STATUS.update(stage="ready", ready=True, idle_since=time.time(), idle_exit=IDLE_EXIT, queue=[])
publish("ready")
log("READY - go back to Music Studio and press Generate")

# ---- 3. serve jobs
while True:
    jobs = read_jobs() or {}
    if jobs.get("session") != SESSION:
        log("a newer session was started from the app; stopping this one")
        break
    if jobs.get("stop"):
        log("stopped from the app")
        break
    listed = {j["job_id"] for j in jobs.get("jobs", [])}
    todo = [j for j in jobs.get("jobs", []) if j["job_id"] not in STATUS["done"]]
    if todo:
        j = todo[0]
        kind = j.get("type", "generate")
        STATUS.update(stage="listening to your reference" if kind == "understand" else "generating", current=j["job_id"],
                      queue=[x["job_id"] for x in todo[1:]], idle_since=None)
        log(kind, j["job_id"], (j.get("caption") or j.get("ref") or "")[:80])
        publish("start " + j["job_id"])  # lets the app show "generating" instead of "in the queue"
        t = time.time()
        if j.get("ref"):
            os.makedirs("/tmp/ms_refs", exist_ok=True)
            j["ref_path"] = os.path.join("/tmp/ms_refs", j["ref"])
            if not os.path.exists(j["ref_path"]):
                sh(f"kaggle datasets download {JOBS} -f {j['ref']} -p /tmp/ms_refs -o -q", check=False)
                for z in glob.glob("/tmp/ms_refs/*.zip"):
                    sh(f"cd /tmp/ms_refs && unzip -o -q {z} && rm -f {z}", check=False)
            if not os.path.exists(j["ref_path"]):
                log("reference clip missing; continuing without it")
                j.pop("ref_path")
        proc.stdin.write(json.dumps(j) + "\n")
        proc.stdin.flush()
        res = None
        for line in proc.stdout:
            if line.startswith("RESULT "):
                res = json.loads(line[7:])
                break
            if line.startswith("PROGRESS "):  # "version 1 of 2, take 2 of 3": shown in the app
                STATUS["step"] = line[9:].strip()
                publish("step " + j["job_id"])
            log("server:", line.strip())
        res = res or {"ok": False, "error": "the music model stopped (see live_log.txt)", "beats": []}
        res["job_id"], res["seconds"] = j["job_id"], round(time.time() - t, 1)
        json.dump(res, open(os.path.join(OUT, f"{j['job_id']}__result.json"), "w"))
        # results stay until the app has downloaded them (it then takes the job off jobs.json)
        for f in os.listdir(OUT):
            if "__" in f and f.split("__")[0] not in listed | {j["job_id"]}:
                os.remove(os.path.join(OUT, f))
        STATUS["done"].append(j["job_id"])
        STATUS.update(stage="ready", current=None, step=None, queue=[x["job_id"] for x in todo[1:]], idle_since=time.time())
        publish("job " + j["job_id"])
        log("done", j["job_id"], "in", res["seconds"], "s")
        continue
    gone = [f for f in os.listdir(OUT) if "__" in f and f.split("__")[0] not in listed]
    if gone:  # downloaded by the app: drop them so later uploads stay small
        for f in gone:
            os.remove(os.path.join(OUT, f))
        publish("tidy")
    if time.time() - (STATUS.get("idle_since") or time.time()) > IDLE_EXIT:
        log("no jobs for a while; stopping to save your GPU hours")
        break
    time.sleep(15)

STATUS.update(stage="stopped", ready=False)
publish("stopped")
proc.kill()
print("Session finished. You can close this tab.")
'''


def worker_source(user: str) -> str:
    score_src = (Path(__file__).parent / "beat_quality.py").read_text()
    return (WORKER.replace("__SCORE__", repr(score_src)).replace("__USER__", user).replace("__JOBS__", JOBS_SLUG)
            .replace("__RESULTS__", RESULTS_SLUG).replace("__IDLE__", str(IDLE_EXIT_MIN)))


WHERE = ("kaggle", "colab")
COLAB_URL = "https://colab.research.google.com/"


def notebook_json(user: str, where: str = "kaggle") -> dict:
    """The live notebook. The same code runs on Kaggle and on Google Colab (free T4 there too); on both it
    talks to the app through the two Kaggle datasets."""
    src = worker_source(user)
    if where == "colab":
        intro = ["# Music Studio – live Beat Maker (Google Colab)\n",
                 "**Runtime → Run all** and keep this tab open. Go back to Music Studio; it shows when the model is ready.\n\n",
                 "One-time setup:\n",
                 "1. **Runtime → Change runtime type → T4 GPU → Save**.\n",
                 "2. Click the **key icon** in the left bar (Secrets) → **Add new secret**: name `KAGGLE_API_TOKEN`, "
                 "value = your Kaggle API token, and switch **Notebook access** on.\n"]
        meta = {"accelerator": "GPU", "colab": {"gpuType": "T4", "name": "Music Studio Live (Colab)"}}
    else:
        intro = ["# Music Studio – live Beat Maker\n",
                 "Click **Run All** (top) and keep this tab open. Go back to Music Studio; it shows when the model is ready.\n",
                 "One-time setup: **Add-ons → Secrets → Add Secret** named `KAGGLE_API_TOKEN` with your Kaggle API token, attached to this notebook."]
        meta = {}
    return {"cells": [{"cell_type": "markdown", "metadata": {}, "source": intro},
                      {"cell_type": "code", "execution_count": None, "metadata": {}, "outputs": [],
                       "source": src.splitlines(keepends=True)}],
            "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                         "language_info": {"name": "python"}, **meta},
            "nbformat": 4, "nbformat_minor": 4}


def notebook_url(user: str, where: str = "kaggle") -> str:
    if where == "colab":
        return COLAB_URL  # the notebook lives in the user's Google Drive (uploaded once); Colab lists it there
    return f"https://www.kaggle.com/code/{user}/{NOTEBOOK_SLUG}/edit"


# ------------------------------------------------------------- app side
def _state_path() -> Path:
    return store.ROOT / "live.json"


def state() -> dict:
    return store.read_json(_state_path(), {}) or {}


def _save_state(s: dict) -> None:
    store.ROOT.mkdir(parents=True, exist_ok=True)
    store.save_json(_state_path(), s)


def _dataset_meta(user: str, slug: str, title: str) -> dict:
    return {"title": title, "id": f"{user}/{slug}", "licenses": [{"name": "CC0-1.0"}]}


def refs_dir() -> Path:
    return store.ROOT / "live_refs"


def _publish_jobs(kg, env: dict, user: str, payload: dict, create: bool = False) -> None:
    """Upload jobs.json plus the reference clips its jobs use (a dataset version replaces all files)."""
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / "jobs.json").write_text(json.dumps(payload))
        for j in payload.get("jobs", []):
            src = refs_dir() / j["ref"] if j.get("ref") else None
            if src and src.exists():
                (td / j["ref"]).write_bytes(src.read_bytes())
        (td / "dataset-metadata.json").write_text(json.dumps(_dataset_meta(user, JOBS_SLUG, "Music Studio Jobs")))
        if create:
            kg(["datasets", "create", "-p", str(td), "-q"], env, timeout=180)
        else:
            kg(["datasets", "version", "-p", str(td), "-m", "update", "-d", "-q"], env, timeout=180)


def _ensure_datasets(kg, env: dict, user: str, payload: dict) -> None:
    def exists(slug):
        try:
            kg(["datasets", "status", f"{user}/{slug}"], env, timeout=60)
            return True
        except Exception:  # noqa: BLE001
            return False
    if exists(JOBS_SLUG):
        _publish_jobs(kg, env, user, payload)
    else:
        _publish_jobs(kg, env, user, payload, create=True)
    if not exists(RESULTS_SLUG):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            (td / "status.json").write_text(json.dumps({"stage": "not started", "ready": False, "session": None,
                                                         "done": []}))
            (td / "dataset-metadata.json").write_text(
                json.dumps(_dataset_meta(user, RESULTS_SLUG, "Music Studio Results")))
            kg(["datasets", "create", "-p", str(td), "-q"], env, timeout=180)


def start(kg, env: dict, user: str, where: str = "kaggle") -> dict:
    """New session: fresh job list, datasets present, Kaggle notebook updated (not run). For Colab the
    user runs their uploaded copy of the notebook; it picks the new session up from the job list."""
    with _lock:
        sid = uuid.uuid4().hex[:10]
        payload = {"session": sid, "stop": False, "jobs": [], "created": time.time()}
        _ensure_datasets(kg, env, user, payload)
        if where == "kaggle":
            _push_notebook(kg, env, user)
        s = {"session": sid, "started": time.time(), "stopped": False, "jobs": [], "user": user, "where": where,
             "status": {"stage": "waiting for Run All", "ready": False}}
        _save_state(s)
        return s


def _push_notebook(kg, env: dict, user: str) -> None:
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / "live.ipynb").write_text(json.dumps(notebook_json(user)))
        meta = {"id": f"{user}/{NOTEBOOK_SLUG}", "title": "Music Studio Live", "code_file": "live.ipynb",
                "language": "python", "kernel_type": "notebook", "is_private": "true",
                "enable_gpu": "true", "enable_internet": "true", "machine_shape": "NvidiaTeslaT4",
                "dataset_sources": [], "competition_sources": [], "kernel_sources": [], "model_sources": []}
        (td / "kernel-metadata.json").write_text(json.dumps(meta))
        kg(["kernels", "push", "-p", str(td), "--no-run"], env, timeout=180)


def active() -> bool:
    s = state()
    return bool(s.get("session")) and not s.get("stopped") and \
        time.time() - s.get("started", 0) < 12 * 3600 and s.get("status", {}).get("stage") not in ("stopped", "failed")


def refresh_status(kg, env: dict, user: str, max_age: float = 0) -> dict:
    """Read status.json from the results dataset (small download); reuse it if under ``max_age`` s old."""
    s = state()
    if not s.get("session") or time.time() - s.get("status_checked", 0) < max_age:
        return s
    with tempfile.TemporaryDirectory() as td:
        try:
            kg(["datasets", "download", f"{user}/{RESULTS_SLUG}", "-f", "status.json", "-p", td, "-o", "-q"],
               env, timeout=90)
            st = _read_downloaded(Path(td), "status.json")
        except Exception:  # noqa: BLE001
            st = None
    if st and st.get("session") == s["session"]:
        s["status"] = st
        s["status_checked"] = time.time()
        _save_state(s)
    return s


def _unzip(d: Path) -> None:
    """Kaggle may deliver a single file as <name>.zip; unpack in place."""
    import zipfile
    for z in d.glob("*.zip"):
        with zipfile.ZipFile(z) as zf:
            zf.extractall(d)
        z.unlink()


def _read_downloaded(d: Path, name: str):
    _unzip(d)
    p = d / name
    return json.loads(p.read_text()) if p.exists() else None


def enqueue(kg, env: dict, user: str, job: dict, ref_audio: Path | None = None) -> None:
    """Add a job; ``ref_audio`` (a short MP3) is uploaded with it as ``job['ref']``."""
    enqueue_many(kg, env, user, [(job, ref_audio)])


def enqueue_many(kg, env: dict, user: str, items: list[tuple[dict, Path | None]]) -> None:
    """Add several jobs in one upload; the notebook runs them in this order."""
    for job, ref_audio in items:
        if ref_audio is not None and ref_audio.exists():
            refs_dir().mkdir(parents=True, exist_ok=True)
            name = f"ref_{job['job_id']}.mp3"
            (refs_dir() / name).write_bytes(ref_audio.read_bytes())
            job["ref"] = name
    with _lock:
        s = state()
        pending = s.setdefault("jobs", [])
        if len(pending) + len(items) > MAX_PENDING:
            raise RuntimeError(f"At most {MAX_PENDING} builds can wait in a session; let some finish first.")
        pending.extend(j for j, _ in items)
        _save_state(s)
        _publish_jobs(kg, env, user, {"session": s["session"], "stop": False, "jobs": s["jobs"]})


def forget(kg, env: dict, user: str, job_ids: list[str]) -> None:
    """Take finished (downloaded), failed or cancelled jobs off the list. A job the notebook hasn't
    started is then never run, and the notebook deletes the job's result files."""
    with _lock:
        s = state()
        before = len(s.get("jobs", []))
        s["jobs"] = [j for j in s.get("jobs", []) if j["job_id"] not in job_ids]
        if len(s["jobs"]) == before:
            return
        keep = {j.get("ref") for j in s["jobs"]}
        for f in refs_dir().glob("ref_*.mp3") if refs_dir().exists() else []:
            if f.name not in keep:
                f.unlink(missing_ok=True)
        _save_state(s)
        if s.get("session") and not s.get("stopped"):
            _publish_jobs(kg, env, user, {"session": s["session"], "stop": False, "jobs": s["jobs"]})


def stop(kg, env: dict, user: str) -> dict:
    with _lock:
        s = state()
        if s.get("session"):
            _publish_jobs(kg, env, user, {"session": s["session"], "stop": True, "jobs": []})
        s["stopped"] = True
        _save_state(s)
        return s


def fetch_result(kg, env: dict, user: str, job_id: str, dest: Path) -> dict | None:
    """Download <job_id>__result.json and its beats if published; else None."""
    dest.mkdir(parents=True, exist_ok=True)
    try:
        kg(["datasets", "download", f"{user}/{RESULTS_SLUG}", "-f", f"{job_id}__result.json", "-p", str(dest),
            "-o", "-q"], env, timeout=90)
        res = _read_downloaded(dest, f"{job_id}__result.json")
    except Exception:  # noqa: BLE001
        return None
    if not res:
        return None
    for b in res.get("beats", []):
        kg(["datasets", "download", f"{user}/{RESULTS_SLUG}", "-f", b["file"], "-p", str(dest), "-o", "-q"],
           env, timeout=600)
        _unzip(dest)
    return res
