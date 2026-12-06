import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tools"))


@pytest.fixture(scope="session")
def ost(tmp_path_factory) -> Path:
    """Seven short synthetic soundtrack cues with ground truth (copyright-free)."""
    import make_test_soundtrack
    d = tmp_path_factory.mktemp("ost")
    make_test_soundtrack.main([str(d), "--short"])
    return d


@pytest.fixture(scope="session")
def truth(ost):
    return {t["file"]: t for t in json.loads((ost / "ground_truth.json").read_text())}


@pytest.fixture(scope="session")
def analysed(ost):
    """(analyses, project_info, caches) for all seven cues."""
    import numpy as np
    from composer import analysis, audio_io
    caches, analyses = {}, []
    for i, f in enumerate(sorted(p for p in ost.iterdir() if p.suffix in (".wav", ".mp3", ".flac"))):
        tid = f"t{i + 1}"
        x = audio_io.decode(f)
        p = ost / f"{tid}.npy"
        np.save(p, x)
        caches[tid] = p
        a = analysis.analyze_track(x, tid)
        a["file"] = f.name
        analyses.append(a)
    return analyses, analysis.finalize_project(analyses), caches


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPOSER_DATA", str(tmp_path))
    from composer import store
    monkeypatch.setattr(store, "ROOT", tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def _fresh_kaggle_status(monkeypatch):
    """Tests simulate the notebook between polls, so never reuse a cached status."""
    from composer import kaggle_live
    monkeypatch.setattr(kaggle_live, "STATUS_MAX_AGE", 0)


class FakeKaggleLive:
    """Imitates the kaggle CLI for the live session: private datasets kept in memory."""

    def __init__(self):
        self.datasets = {}  # id -> {filename: bytes}
        self.pushed = None
        self.versions = {}  # id -> number of uploads

    def worker_publish(self, files: dict):
        self.datasets["tester/music-studio-results"].update(files)

    def jobs(self) -> dict:
        return json.loads(self.datasets["tester/music-studio-jobs"]["jobs.json"])

    def __call__(self, args, env, timeout=300):
        assert env.get("KAGGLE_API_TOKEN") == "test-token"
        cmd = args[:2]
        if cmd == ["kernels", "push"]:
            folder = Path(args[args.index("-p") + 1])
            meta = json.loads((folder / "kernel-metadata.json").read_text())
            assert "--no-run" in args and meta["kernel_type"] == "notebook" and meta["enable_gpu"] == "true"
            self.pushed = json.loads((folder / meta["code_file"]).read_text())
            return "pushed"
        if cmd == ["kernels", "list"]:
            return "ref title"
        if cmd == ["datasets", "status"]:
            if args[2] not in self.datasets:
                raise RuntimeError("404")
            return "ready"
        if cmd in (["datasets", "create"], ["datasets", "version"]):
            folder = Path(args[args.index("-p") + 1])
            meta = json.loads((folder / "dataset-metadata.json").read_text())
            if cmd[1] == "create":
                assert meta["id"] not in self.datasets
            files = {f.name: f.read_bytes() for f in folder.iterdir() if f.name != "dataset-metadata.json"}
            self.datasets[meta["id"]] = files
            self.versions[meta["id"]] = self.versions.get(meta["id"], 0) + 1
            return "ok"
        if cmd == ["datasets", "download"]:
            ds, name = args[2], args[args.index("-f") + 1]
            dest = Path(args[args.index("-p") + 1])
            data = self.datasets.get(ds, {}).get(name)
            if data is None:
                raise RuntimeError("404 file")
            (dest / name).write_bytes(data)
            return "downloaded"
        raise AssertionError(args)


class FakeNotebook:
    """The Kaggle tab: like the real loop, each step runs the next waiting job, publishes its result and
    deletes results the app has taken off jobs.json."""

    def __init__(self, fake: FakeKaggleLive, tmp: Path, setup_steps: int = 1):
        import threading
        self.fake, self.tmp, self.setup = fake, tmp, setup_steps
        self.done, self.ran = [], []
        self.lock = threading.Lock()

    def step(self, seconds=0):
        import numpy as np
        from composer import audio_io
        with self.lock:
            jobsj = self.fake.jobs()
            status = {"session": jobsj["session"], "stage": "installing the music model", "ready": False,
                      "done": list(self.done), "queue": []}
            if jobsj.get("stop"):
                status["stage"] = "stopped"
            elif self.setup > 0:
                self.setup -= 1
            else:
                listed = {j["job_id"] for j in jobsj["jobs"]}
                todo = [j for j in jobsj["jobs"] if j["job_id"] not in self.done]
                status.update(stage="ready", ready=True)
                res_ds = self.fake.datasets["tester/music-studio-results"]
                for f in [f for f in res_ds if "__" in f and f.split("__")[0] not in listed]:
                    del res_ds[f]
                if todo:
                    j = todo[0]
                    self.ran.append(j)
                    files = {}
                    if j.get("type") == "understand":
                        res = {"ok": True, "understanding": {"caption": "A warm track.", "bpm": 90,
                                                             "keyscale": "A minor", "timesignature": "4"}}
                    else:
                        res = {"ok": True, "beats": []}
                        t = np.arange(audio_io.SR * 3) / audio_io.SR
                        for i in range(int(j["variations"])):
                            x = (0.2 * np.sin(2 * np.pi * 110 * (i + 1) * t)).astype(np.float32)
                            p = self.tmp / f"{j['job_id']}__beat_{i + 1}.flac"
                            audio_io.encode_audio(np.stack([x, x], 1), p, "flac")
                            files[p.name] = p.read_bytes()
                            res["beats"].append({"file": p.name, "seed": 7 + i, "bpm": 92, "keyscale": "A minor"})
                    files[f"{j['job_id']}__result.json"] = json.dumps(res).encode()
                    self.done.append(j["job_id"])
                    status.update(done=list(self.done), queue=[x["job_id"] for x in todo[1:]])
                    self.fake.worker_publish(files)
            self.fake.worker_publish({"status.json": json.dumps(status).encode()})


@pytest.fixture()
def live(data_dir, monkeypatch):
    """A configured app with a simulated Kaggle; ``live.notebook`` runs when the app polls."""
    from composer import beats
    fake = FakeKaggleLive()
    monkeypatch.setattr(beats, "kaggle", fake)
    beats.save_kaggle("tester", "test-token")
    nb_dir = data_dir / "nb"
    nb_dir.mkdir()
    fake.notebook = FakeNotebook(fake, nb_dir)
    monkeypatch.setattr(beats, "_sleep", lambda s: (fake.notebook.step(s), __import__("time").sleep(0.01)))
    return fake
