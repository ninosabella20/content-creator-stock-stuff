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
