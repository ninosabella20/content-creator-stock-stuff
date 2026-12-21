"""Singing Studio: put a sung recording on an instrumental, in time and in tune, and mix the song.

A session lives in data/singing/<id>/:
  session.json            inputs, settings, placement, last result
  inputs/<slot>.npy       decoded audio (44.1 kHz stereo float32); slots: inst, lead, bv1..bv3
  inputs/<slot>.mp3|json  preview and waveform
  work/                   cached analysis (instrumental grid and harmony, vocal pitch, cleaned vocals)
  out/                    the mixed song and the A/B previews

Making the song, for every vocal:
* placement. If the instrumental can be heard in the recording (sung with the beat on speakers, or a
  DAW bounce with the beat in it) the recording is lined up on that, to the sample, and the
  instrumental is then taken out of the vocal with the Vocal Remover's model. Otherwise the recording
  is placed where its melody fits the chords and its rhythm fits the beat; when the recording is about
  as long as the instrumental it's assumed to start with it (and only the latency is found). Background
  vocals also follow the lead. Places that fit about equally well are listed so one click moves there.
* tighten timing (optional): each phrase (split at pauses of 0.3 s) moves up to 60 ms so its syllables
  land closer to the 16th-note grid, only when that clearly helps
* tuning: every note is moved to the nearest note of the instrumental's key (or to an out-of-key note
  the backing is playing right then); the style says how much of the singer's own pitch movement stays
* cutting: notes that are too far off to fix, or too unsteady to be heard as a note, are faded out,
  and a phrase that is mostly such notes is muted
* the mix: vocal chain (high-pass, compression, de-esser, presence, reverb and a tempo-synced delay),
  background vocals panned and pushed back, the instrumental dipped slightly under the lead, and the
  song mastered to -14 LUFS with a -1 dBTP limiter
"""
from __future__ import annotations

import re
import shutil
import time
import uuid
from pathlib import Path

import numpy as np

from . import audio_io, dsp, jobs, pitch, separation, store
from .audio_io import SR
from .service import UserError

SLOTS = ("inst", "lead", "bv1", "bv2", "bv3")
VOCALS = SLOTS[1:]
SLOT_NAMES = {"inst": "Instrumental", "lead": "Lead vocal", "bv1": "Background vocal 1",
              "bv2": "Background vocal 2", "bv3": "Background vocal 3"}
STYLES = {"natural": 0.15, "medium": 0.5, "hard": 0.95}
STRICTNESS = ("off", "gentle", "strict")
FPS = 100                 # analysis frames per second (matches pitch.HOP_S)
MAX_SECONDS = 8 * 60
MAX_UPLOAD_MB = 1024
TARGET_LUFS = -14.0
DEFAULT_SETTINGS = {"style": "medium", "strictness": "gentle", "tighten": True, "vocal_db": 0.0, "bv_db": 0.0,
                    "reverb": 0.5}
WORK_VERSION = 2


def root() -> Path:
    return store.ROOT / "singing"


def sess_dir(sid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{12}", sid or ""):
        raise KeyError(sid)
    return root() / sid


def load(sid: str) -> dict:
    d = store.read_json(sess_dir(sid) / "session.json")
    if d is None:
        raise KeyError(sid)
    return d


def _save(d: dict) -> None:
    d["updated"] = time.time()
    store.save_json(sess_dir(d["id"]) / "session.json", d)


def update(sid: str, fn) -> dict:
    with store.lock("singing-" + sid):
        d = load(sid)
        fn(d)
        _save(d)
        return d


def _job_key(sid: str) -> str:
    return "singing-" + sid


def _busy(sid: str) -> bool:
    return bool(jobs.running(_job_key(sid), "make"))


# ---------------------------------------------------------------- sessions
def create(name: str) -> dict:
    sid = uuid.uuid4().hex[:12]
    (sess_dir(sid) / "inputs").mkdir(parents=True, exist_ok=True)
    d = {"id": sid, "name": (name or "").strip()[:120] or "New song", "created": time.time(), "inputs": {},
         "settings": dict(DEFAULT_SETTINGS), "nudge": {}, "placement": {}, "result": None, "stale": False}
    _save(d)
    return d


def list_sessions() -> list[dict]:
    out = []
    if root().exists():
        for p in root().iterdir():
            d = store.read_json(p / "session.json")
            if d:
                out.append({"id": d["id"], "name": d["name"], "updated": d.get("updated"),
                            "inputs": sorted(d["inputs"], key=SLOTS.index), "done": bool(d.get("result"))})
    out.sort(key=lambda x: -(x["updated"] or 0))
    return out


def delete(sid: str) -> None:
    if _busy(sid):
        raise UserError("Wait until the song is finished, then delete it.")
    shutil.rmtree(sess_dir(sid), ignore_errors=True)


def rename(sid: str, name: str) -> dict:
    return update(sid, lambda d: d.update(name=(name or "").strip()[:120] or d["name"]))


def _input_path(sid: str, slot: str, ext: str) -> Path:
    return sess_dir(sid) / "inputs" / f"{slot}.{ext}"


def _mark_stale(d: dict, slots) -> None:
    for s in slots:
        d["placement"].pop(s, None)
    d["stale"] = bool(d.get("result"))


def _store_input(sid: str, slot: str, x: np.ndarray, meta: dict) -> dict:
    if slot not in SLOTS:
        raise UserError("Unknown slot.")
    if _busy(sid):
        raise UserError("Wait until the song is finished before changing recordings.")
    dur = len(x) / SR
    if dur > MAX_SECONDS:
        raise UserError(f"{meta['name']}: longer than {MAX_SECONDS // 60} minutes.")
    if dur < 2:
        raise UserError(f"{meta['name']}: shorter than 2 seconds.")
    if float(np.abs(x).max()) < 1e-4:
        raise UserError(f"{meta['name']}: the recording is silent.")
    if slot == "inst" and "trim" not in meta:  # a new instrumental: forget the untrimmed one
        _input_path(sid, "inst_full", "npy").unlink(missing_ok=True)
        _input_path(sid, "inst_full", "trim.json").unlink(missing_ok=True)
    np.save(_input_path(sid, slot, "npy"), x.astype(np.float32))
    audio_io.encode_mp3(x, _input_path(sid, slot, "mp3"), "160k")
    store.save_json(_input_path(sid, slot, "json"), audio_io.peaks(x, 1000))
    meta.update(duration=round(dur, 2), token=uuid.uuid4().hex[:10], added=time.time(),
                clipped=int((np.abs(x) >= 0.999).sum()))

    def upd(d):
        d["inputs"][slot] = meta
        if slot == "inst" and "trim" not in meta:
            d.pop("inst_full", None)
        _mark_stale(d, VOCALS if slot == "inst" else (slot,))
        if slot == "inst":
            d["nudge"] = {}
        else:
            d["nudge"].pop(slot, None)
    return update(sid, upd)


def set_input(sid: str, slot: str, filename: str, tmp: Path, recorded_offset: float | None = None) -> dict:
    """An uploaded file, or a take recorded in the page (``recorded_offset``: where the take's first
    sample falls in the instrumental, in seconds, from the browser's recording clock)."""
    load(sid)
    if recorded_offset is not None and slot == "inst":
        raise UserError("Only vocals can be recorded here.")
    if tmp.stat().st_size > MAX_UPLOAD_MB * 1024 * 1024:
        raise UserError(f"{filename}: larger than {MAX_UPLOAD_MB} MB.")
    try:
        info = audio_io.probe(tmp)
        x = audio_io.decode(tmp)
    except audio_io.AudioError as e:
        raise UserError(f"{filename}: {e}") from e
    meta = {"name": Path(filename).stem[:120] or SLOT_NAMES[slot], "filename": filename,
            "from_video": bool(info.get("has_video"))}
    if recorded_offset is not None:
        meta["recorded"] = {"offset": round(float(recorded_offset), 4)}
        meta["name"] = "Recorded here · " + time.strftime("%H:%M")
    return _store_input(sid, slot, x, meta)


def set_instrumental_from_beat(sid: str, bid: str, vid: str) -> dict:
    from . import beats
    load(sid)
    b = beats.load(bid)
    v = next((v for v in b["versions"] if v["id"] == vid), None)
    if v is None:
        raise KeyError(vid)
    x = audio_io.decode(beats.version_file(bid, vid, "beat.flac"))
    n = b["versions"].index(v) + 1
    return _store_input(sid, "inst", x, {"name": f"{b['name']} · version {n}", "bid": bid, "vid": vid,
                                         "bpm": v.get("bpm") or b.get("bpm")})


def remove_input(sid: str, slot: str) -> dict:
    if _busy(sid):
        raise UserError("Wait until the song is finished before changing recordings.")
    for ext in ("npy", "mp3", "json"):
        _input_path(sid, slot, ext).unlink(missing_ok=True)
    if slot == "inst":
        _input_path(sid, "inst_full", "npy").unlink(missing_ok=True)
        _input_path(sid, "inst_full", "trim.json").unlink(missing_ok=True)

    def upd(d):
        d["inputs"].pop(slot, None)
        if slot == "inst":
            d.pop("inst_full", None)
        d["nudge"].pop(slot, None)
        _mark_stale(d, VOCALS if slot == "inst" else (slot,))
    return update(sid, upd)


# ------------------------------------------------------------ trim the beat
def _trim_analysis(sid: str, d: dict) -> tuple[np.ndarray, dict]:
    """The untrimmed instrumental and its bar analysis (cached until a new instrumental comes in)."""
    from . import album
    full = _input_path(sid, "inst_full", "npy")
    x = np.load(full) if full.exists() else _load_input(sid, "inst")
    meta = d.get("inst_full") or d["inputs"]["inst"]
    cache = _input_path(sid, "inst_full", "trim.json")
    a = store.read_json(cache, None)
    if not (a and a.get("v") == album.ANALYSIS_VERSION and a.get("token") == meta["token"]):
        a = album.analyse_audio(x, meta.get("bpm") or d["settings"].get("bpm"))
        a["token"] = meta["token"]
        store.save_json(cache, a)
    return x, a


def _need_no_vocals(d: dict) -> None:
    if "inst" not in d["inputs"]:
        raise UserError("Add an instrumental first.")
    if any(s in d["inputs"] for s in VOCALS):
        raise UserError("Trim the beat before adding vocals: the vocals are placed on the beat as it is. "
                        "Remove the vocals to trim it.")


def trim_options(sid: str) -> dict:
    """Lengths the beat can be trimmed to (2:40-7:00), cut on the bar line with a ring-out ending,
    the same as the album planner does."""
    from . import album
    d = load(sid)
    if "inst" not in d["inputs"]:
        raise UserError("Add an instrumental first.")
    x, a = _trim_analysis(sid, d)
    opts = album.options(a)
    cur = d["inputs"]["inst"].get("trim")
    chosen = next((o for o in opts if cur and o["length"] == cur["length"]), None)
    return {"full": round(len(x) / SR, 2), "options": album._option_menu(opts, chosen, n=16),
            "current": cur, "locked": any(s in d["inputs"] for s in VOCALS),
            "tempo": round(a["tempo"]), "abrupt_end": bool(a.get("abrupt_end"))}


def set_trim(sid: str, length: int | None) -> dict:
    """Trim the instrumental to one of trim_options' lengths, or (None) put the full beat back."""
    from . import album
    d = load(sid)
    _need_no_vocals(d)
    if _busy(sid):
        raise UserError("Wait until the song is finished.")
    full = _input_path(sid, "inst_full", "npy")
    if length is None:
        if not full.exists() or not d.get("inst_full"):
            return d
        return _store_input(sid, "inst", np.load(full), dict(d["inst_full"]))
    x, a = _trim_analysis(sid, d)
    o = next((o for o in album.options(a) if o["length"] == int(length)), None)
    if o is None:
        raise UserError("That length isn't one of the offered cuts.")
    if not full.exists():
        np.save(full, x.astype(np.float32))
        update(sid, lambda dd: dd.__setitem__("inst_full", dict(dd["inputs"]["inst"])))
    y = album.render_track(x, a, o)
    base = load(sid)["inst_full"]
    meta = {k: v for k, v in base.items() if k not in ("duration", "token", "added", "clipped", "trim")}
    meta["trim"] = {"length": o["length"], "kind": o["kind"], "why": o.get("why", ""),
                    "full": round(len(x) / SR, 2)}
    return _store_input(sid, "inst", y, meta)


def edit(sid: str, body: dict) -> dict:
    def upd(d):
        if "name" in body:
            d["name"] = (body["name"] or "").strip()[:120] or d["name"]
        s = body.get("settings") or {}
        cur = d["settings"]
        for k, v in s.items():
            if k == "style" and v in STYLES:
                cur[k] = v
            elif k == "strictness" and v in STRICTNESS:
                cur[k] = v
            elif k == "tighten":
                cur[k] = bool(v)
            elif k in ("vocal_db", "bv_db"):
                cur[k] = float(np.clip(float(v), -12, 12))
            elif k == "reverb":
                cur[k] = float(np.clip(float(v), 0, 1))
        if body.get("bpm") is not None and "inst" in d["inputs"]:
            bpm = float(body["bpm"]) if body["bpm"] else None
            if bpm is not None and not 40 <= bpm <= 250:
                raise UserError("Tempo should be between 40 and 250 BPM.")
            d["inputs"]["inst"]["bpm"] = round(bpm, 2) if bpm else None
            _mark_stale(d, VOCALS)
        for slot, v in (body.get("nudge") or {}).items():
            if slot in VOCALS:
                d["nudge"][slot] = round(float(np.clip(float(v), -60, 60)), 3)
        for slot, at in (body.get("place_at") or {}).items():
            # "move to the other spot that fits": a new automatic placement, no nudge on top
            p = d["placement"].get(slot)
            if slot in VOCALS and p:
                p["offset"] = float(at)
                p["how"] = "chosen by you from the spots that fit"
                d["nudge"][slot] = 0.0
        if s or body.get("nudge") or body.get("place_at"):
            d["stale"] = bool(d.get("result"))
    return update(sid, upd)


# --------------------------------------------------------------- analysis
def _work(sid: str) -> Path:
    p = sess_dir(sid) / "work"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _load_input(sid: str, slot: str) -> np.ndarray:
    return np.load(_input_path(sid, slot, "npy"))


def _to16k(mono: np.ndarray) -> np.ndarray:
    from scipy import signal
    return signal.resample_poly(mono, 160, 441).astype(np.float32)


def _onset_env(y16: np.ndarray) -> np.ndarray:
    import librosa
    o = librosa.onset.onset_strength(y=y16, sr=16000, hop_length=160)
    return o.astype(np.float32)


def _ac(x: np.ndarray) -> np.ndarray:
    x = x - x.mean()
    n = 1 << int(np.ceil(np.log2(2 * len(x))))
    a = np.fft.irfft(np.abs(np.fft.rfft(x, n)) ** 2, n)[: len(x)]
    return a / (a[0] + 1e-12)


def estimate_tempo(onset: np.ndarray, chroma: np.ndarray) -> float:
    """BPM (78-160) from a comb over 16 beats of the onset envelope plus chord changes on bar lines.
    Busy hi-hats make every 16th-note multiple look periodic; chords only change on the real bars."""
    flux = np.r_[0, np.linalg.norm(np.maximum(0, np.diff(chroma, axis=1)), axis=0)]
    flux = np.convolve(flux, np.ones(9) / 9, "same")
    ao, af = _ac(onset), _ac(flux)
    lags = np.arange(len(ao))
    cands = np.arange(78, 160.01, 0.05)
    ks, bars = np.arange(1, 17), np.array([4, 8, 12, 16])
    sc = [np.interp(ks * 60 * FPS / t, lags, ao).mean() + np.interp(bars * 60 * FPS / t, lags, af).mean()
          for t in cands]
    return round(float(cands[int(np.argmax(sc))]), 2)


def instrumental_analysis(sid: str, d: dict) -> dict:
    """Beat grid, key and loudness of the instrumental, plus its harmony and onsets every 10 ms."""
    import librosa
    from . import album
    inp = d["inputs"]["inst"]
    cache = _work(sid) / "inst.json"
    a = store.read_json(cache)
    if a and a.get("token") == inp["token"] and a.get("v") == WORK_VERSION and a.get("bpm_in") == inp.get("bpm"):
        return a
    x = _load_input(sid, "inst")
    y16 = _to16k(audio_io.to_mono(x))
    chroma = librosa.feature.chroma_stft(y=y16, sr=16000, hop_length=160, n_fft=4096)
    np.save(_work(sid) / "inst_chroma.npy", chroma.astype(np.float32))
    onset = _onset_env(y16)
    np.save(_work(sid) / "inst_onset.npy", onset)
    a = album.analyse_audio(x, inp.get("bpm") or estimate_tempo(onset, chroma))
    t0, beat = fit_grid(a["bars"], a["beat"], onset)
    out = {"v": WORK_VERSION, "token": inp["token"], "bpm_in": inp.get("bpm"), "tempo": a["tempo"], "beat": beat, "grid_t0": t0, "bars": a["bars"],
           "key": a["key"], "lufs": a["lufs"], "start": a["start"], "end": a["end"], "duration": a["duration"]}
    store.save_json(cache, out)
    return out


def fit_grid(bars: list[float], beat: float, onset: np.ndarray) -> tuple[float, float]:
    """(first downbeat, beat length): a straight line through the bar lines (the tempo is steady), with
    its phase set on the 10 ms onset envelope the vocals are measured with, so both share one clock."""
    if len(bars) >= 4:
        b = np.asarray(bars)
        idx = np.round((b - b[0]) / (4 * beat)).astype(int)
        slope, t0 = np.polyfit(idx, b, 1)
        beat = slope / 4
    else:
        t0 = bars[0] if bars else 0.0
    t_on = np.arange(len(onset)) / FPS
    best, best_v = t0, -1.0
    for d in np.arange(-0.06, 0.0605, 0.001):
        beats_t = np.arange((t0 + d) % beat, t_on[-1], beat)
        v = float(np.interp(beats_t, t_on, onset).mean()) if len(beats_t) else 0.0
        if v > best_v:
            best, best_v = t0 + d, v
    return float(best), float(beat)


def grid(a: dict) -> np.ndarray:
    """16th-note times over the whole instrumental."""
    step = a["beat"] / 4
    t0 = a.get("grid_t0", a["bars"][0] if a["bars"] else 0.0)
    first = t0 - np.floor(t0 / step) * step
    return np.arange(first - step, a["duration"] + 1, step)


def detect_bleed(vocal: np.ndarray, inst: np.ndarray) -> dict:
    """Is the instrumental in the recording? GCC-PHAT on 8 kHz mono: a sharp peak gives the exact lag."""
    from scipy import signal
    v = signal.resample_poly(audio_io.to_mono(vocal), 80, 441)
    i = signal.resample_poly(audio_io.to_mono(inst), 80, 441)
    # the voice has little below 150 Hz, the beat a lot; low-mid is where bleed shows most clearly
    sos = signal.butter(4, [60, 1800], "bandpass", fs=8000, output="sos")
    v, i = signal.sosfilt(sos, v), signal.sosfilt(sos, i)
    n = 1 << int(np.ceil(np.log2(len(v) + len(i))))
    V, I = np.fft.rfft(v, n), np.fft.rfft(i, n)
    X = I * np.conj(V)
    cc = np.fft.irfft(X / (np.abs(X) + 1e-9), n)
    # cc[k]: inst sample (j + k) matches vocal sample j; negative lags wrap around
    k = int(np.argmax(cc))
    peak = cc[k]
    lag = k if k < n // 2 else k - n
    ex = np.r_[cc[max(0, k - 4000): max(0, k - 40)], cc[k + 40: k + 4000]]
    ratio = float(peak / (np.std(ex) + 1e-12))
    return {"bleed": ratio > 12, "lag": lag / 8000, "ratio": round(ratio, 1)}


def _vocal_mono(sid: str, d: dict, slot: str, progress, bleed: bool) -> np.ndarray:
    """The vocal as mono; with the instrumental taken out when it bled into the recording."""
    x = _load_input(sid, slot)
    if not bleed:
        return audio_io.to_mono(x)
    tok = d["inputs"][slot]["token"]
    cache = _work(sid) / f"{slot}.clean.{tok}.npy"
    if cache.exists():
        return np.load(cache)
    if not (separation.engine_installed("best") or separation.engine_installed("fast")):
        return audio_io.to_mono(x)
    _, voc = separation.separate(x, separation.default_quality(), progress)
    m = audio_io.to_mono(voc)
    for old in _work(sid).glob(f"{slot}.clean.*.npy"):
        old.unlink(missing_ok=True)
    np.save(cache, m)
    return m


def _vocal_pitch(sid: str, slot: str, mono: np.ndarray, tag: str) -> dict:
    cache = _work(sid) / f"{slot}.pitch.{tag}.npz"
    if cache.exists():
        z = np.load(cache)
        return {k: z[k] for k in z.files}
    tr = pitch.track(mono, SR)
    out = {"f0": tr["f0"], "rms": tr["rms"]}
    for old in _work(sid).glob(f"{slot}.pitch.*.npz"):
        old.unlink(missing_ok=True)
    np.savez(cache, **out)
    return out


def _pc_matrix(f0: np.ndarray, rms: np.ndarray) -> np.ndarray:
    """Frames x 12: which pitch class is being sung, weighted by level."""
    P = np.zeros((len(f0), 12), np.float32)
    v = ~np.isnan(f0)
    pc = np.round(pitch.hz_to_midi(np.where(v, f0, 440))).astype(int) % 12
    w = np.sqrt(np.maximum(rms[: len(f0)], 0)) if len(rms) >= len(f0) else np.ones(len(f0))
    P[np.flatnonzero(v), pc[v]] = w[v]
    return P


def _xcorr(ref: np.ndarray, x: np.ndarray) -> np.ndarray:
    """c[lag + len(x) - 1] = sum_j x[j] * ref[j + lag]."""
    from scipy import signal
    return signal.correlate(ref, x, mode="full", method="fft")


def _z(a: np.ndarray, valid: np.ndarray) -> np.ndarray:
    m, s = a[valid].mean(), a[valid].std() + 1e-9
    return (a - m) / s


def place_vocal(vp: dict, onset_v: np.ndarray, ia: dict, chroma: np.ndarray, onset_i: np.ndarray,
                lead_onset: np.ndarray | None = None, assume_start: bool = False,
                known: float | None = None) -> dict:
    """Where the recording fits: its melody against the chords, its rhythm against the beat (and the lead).

    ``known``: a take recorded in the page, whose place is known from the recording clock apart from
    the sound card's delay; only the 120 ms around it are searched."""
    f0, rms = vp["f0"], vp["rms"]
    nv = min(len(f0), len(onset_v))
    ni = min(chroma.shape[1], len(onset_i))
    f0, onset_v = f0[:nv], onset_v[:nv]
    voiced = np.flatnonzero(~np.isnan(f0))
    if len(voiced) < 20:
        return {"offset": 0.0, "how": "no clear singing found, so it starts with the instrumental",
                "sure": False, "alternatives": []}
    P = _pc_matrix(f0, rms)
    C = chroma[:, :ni] / (chroma[:, :ni].max(axis=0, keepdims=True) + 1e-9)
    C = C - C.mean(axis=0, keepdims=True)
    H = sum(_xcorr(C[k], P[:, k]) for k in range(12))
    ov = onset_v - onset_v.mean()
    R = _xcorr(onset_i[:ni] - onset_i[:ni].mean(), ov)
    lags = np.arange(-(nv - 1), ni)
    first, last = voiced[0], voiced[-1]
    valid = (lags + first >= -FPS) & (lags + last <= ni + FPS)
    if not valid.any():
        valid = np.ones_like(valid)
    S = _z(H, valid) + 0.6 * _z(R, valid)
    if lead_onset is not None:
        L = _xcorr(lead_onset[:ni] - lead_onset[:ni].mean(), ov)
        S = S + 0.8 * _z(L, valid)
    if assume_start:
        S = S + 3.0 * np.exp(-0.5 * (lags / (0.25 * FPS)) ** 2)
    if known is not None:
        k0 = known * FPS
        near = np.abs(lags - k0) <= 0.12 * FPS
        valid = near if near.any() else valid
        S = S + 2.5 * np.exp(-0.5 * ((lags - k0) / (0.04 * FPS)) ** 2)
    S = np.where(valid, S, -np.inf)
    best = int(np.argmax(S))
    # other spots that fit (nearly) as well: at least a bar away
    bar = int(round(4 * ia["beat"] * FPS))
    order = np.argsort(-S)
    alts = []
    for k in order[:4000]:
        if not np.isfinite(S[k]) or S[k] < S[best] - 0.6:
            break
        if all(abs(k - j) >= bar for j in [best] + alts):
            alts.append(int(k))
        if len(alts) >= 4:
            break
    if known is not None:
        fine = int(round((lags[best] / FPS - known) * 1000))
        return {"offset": round(lags[best] / FPS, 3), "score": round(float(S[best]), 2), "sure": True,
                "alternatives": [],
                "how": "recorded here, placed from the recording clock"
                       + (f" (sound-card delay corrected by {abs(fine)} ms)" if abs(fine) >= 5 else "")}
    others = S[np.abs(lags - lags[best]) >= bar]
    margin = float(S[best] - (others.max() if len(others) and np.isfinite(others.max()) else S[best] - 9))
    return {"offset": round(lags[best] / FPS, 3), "score": round(float(S[best]), 2),
            "sure": bool(margin > 0.8 or assume_start),
            "how": ("starts with the instrumental (lined up on the beat)" if assume_start
                    else "placed where the melody fits the chords and the rhythm fits the beat"),
            "alternatives": [round(lags[k] / FPS, 3) for k in alts]}


# ------------------------------------------------------------- phrases
def phrases(rms: np.ndarray, min_gap: float = 0.3) -> list[tuple[int, int]]:
    """[start, end) frames of sung phrases: sound separated by pauses of at least ``min_gap``."""
    if not len(rms):
        return []
    thr = max(1e-4, np.percentile(rms, 95) * 0.06)
    on = rms > thr
    runs, i, n = [], 0, len(on)
    while i < n:
        if on[i]:
            j = i
            while j < n and on[j]:
                j += 1
            runs.append([i, j])
            i = j
        else:
            i += 1
    merged = []
    for a, b in runs:
        if merged and a - merged[-1][1] < min_gap * FPS:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged if b - a >= 8]


def tighten(onset_v: np.ndarray, phr: list[tuple[int, int]], offset: float, g: np.ndarray) -> list[float]:
    """Per phrase, a shift (s, within +-60 ms) that brings its syllable starts closer to the 16th grid."""
    import librosa
    peaks = librosa.onset.onset_detect(onset_envelope=onset_v, sr=16000, hop_length=160, units="frames",
                                       backtrack=False)
    out = []
    for a, b in phr:
        on = peaks[(peaks >= a) & (peaks < b)] / FPS + offset
        if len(on) < 2:
            out.append(0.0)
            continue

        def err(s):
            t = on + s
            idx = np.clip(np.searchsorted(g, t), 1, len(g) - 1)
            return float(np.mean(np.minimum(np.abs(t - g[idx - 1]), np.abs(g[idx] - t))))
        shifts = np.arange(-0.06, 0.0601, 0.005)
        errs = [err(s) for s in shifts]
        k = int(np.argmin(errs))
        e0 = err(0.0)
        # only when it clearly helps: a singer laying back on purpose stays where they are
        out.append(round(float(shifts[k]), 3) if errs[k] < 0.7 * e0 and e0 - errs[k] > 0.004 else 0.0)
    return out


# ------------------------------------------------------------------- the job
def start_make(sid: str) -> dict:
    d = load(sid)
    if "inst" not in d["inputs"]:
        raise UserError("Add the instrumental first.")
    if "lead" not in d["inputs"]:
        raise UserError("Add the lead vocal first.")
    if _busy(sid):
        raise UserError("The song is already being made.")
    return jobs.submit(_job_key(sid), "make", _make_job, sid, heavy=True)


def _make_job(progress, sid: str) -> dict:
    d = load(sid)
    st = d["settings"]
    slots = [s for s in VOCALS if s in d["inputs"]]
    progress(0.02, "Listening to the instrumental (tempo, bars, key, chords)")
    ia = instrumental_analysis(sid, d)
    chroma = np.load(_work(sid) / "inst_chroma.npy")
    onset_i = np.load(_work(sid) / "inst_onset.npy")
    inst = _load_input(sid, "inst")
    n_out = len(inst)
    g16 = grid(ia)
    key = ia["key"]
    hard = STYLES[st["style"]]
    span = 0.75 / len(slots)
    placed, raw_placed, report, cuts, lead_onset_placed = {}, {}, {}, [], None
    for k, slot in enumerate(slots):
        base = 0.08 + span * k
        name = SLOT_NAMES[slot]

        def sub(f, m, base=base):
            progress(base + span * f, m)
        inp = d["inputs"][slot]
        sub(0.0, f"{name}: checking whether the instrumental can be heard in it")
        pl = d["placement"].get(slot)
        if not pl or pl.get("token") != inp["token"] or pl.get("inst_token") != d["inputs"]["inst"]["token"]:
            pl = {"token": inp["token"], "inst_token": d["inputs"]["inst"]["token"]}
            bl = detect_bleed(_load_input(sid, slot), inst)
            pl["bleed"] = bl["bleed"]
            if bl["bleed"]:
                pl.update(offset=round(bl["lag"], 4), sure=True, alternatives=[],
                          how="lined up on the instrumental that can be heard in the recording")
        mono = _vocal_mono(sid, d, slot, lambda f, m: sub(0.05 + 0.45 * f, f"{name}: taking the instrumental out · {m}"),
                           pl["bleed"])
        sub(0.5, f"{name}: following the pitch")
        vp = _vocal_pitch(sid, slot, mono, f"{inp['token']}{'c' if pl['bleed'] else ''}")
        onset_v = _onset_env(_to16k(mono))
        if "offset" not in pl:
            sub(0.6, f"{name}: finding where it goes in the song")
            ratio = len(mono) / n_out
            rec = inp.get("recorded")
            pl.update(place_vocal(vp, onset_v, ia, chroma, onset_i,
                                  lead_onset=lead_onset_placed if slot != "lead" else None,
                                  assume_start=not rec and abs(ratio - 1) < 0.15,
                                  known=rec["offset"] if rec else None))
        d = update(sid, lambda dd, pl=pl, slot=slot: dd["placement"].__setitem__(slot, pl))
        offset = pl["offset"] + d["nudge"].get(slot, 0.0)

        # phrases, optional timing tightening
        rms = vp["rms"]
        phr = phrases(rms)
        shifts = tighten(onset_v, phr, offset, g16) if st["tighten"] else [0.0] * len(phr)
        frame_shift = np.zeros(len(vp["f0"]))
        bounds = _segment_bounds(phr, len(vp["f0"]))
        for (a, b), s in zip(bounds, shifts):
            frame_shift[a:b] = s

        # tuning plan against the key and the backing's harmony where each frame lands
        sub(0.7, f"{name}: tuning to {key['label'] if key['tonic'] is not None else 'the nearest notes'}")
        f0 = vp["f0"]
        idx = np.clip(np.round(np.arange(len(f0)) + (offset + frame_shift) * FPS).astype(int), 0, chroma.shape[1] - 1)
        harmony = chroma[:, idx].T
        plan = pitch.plan(f0, key["tonic"], key["mode"], hardness=hard, strictness=st["strictness"],
                          harmony=harmony)
        cut = plan["cut"].copy()
        muted = []
        if st["strictness"] != "off":
            voiced = ~np.isnan(f0)
            for a, b in phr:
                vf = voiced[a:b].sum()
                if vf > 20 and cut[a:b].sum() > 0.6 * vf:
                    cut[a:b] = True
                    muted.append((a, b))
        tuned = pitch.retune(mono, SR, f0, plan["correction"])
        tuned = pitch.apply_cut(tuned, SR, cut)
        sub(0.9, f"{name}: putting it in place")
        placed[slot] = _place(tuned, bounds, shifts, offset, n_out)
        raw_placed[slot] = _place(mono, bounds, shifts, offset, n_out)
        if slot == "lead":
            o = _onset_env(_to16k(placed[slot]))
            lead_onset_placed = o
        notes = plan["notes"]
        moved = [abs(n["off_cents"]) for n in notes if not n["cut"]]
        sung = len(mono) / SR
        loud = np.flatnonzero(rms > max(1e-4, np.percentile(rms, 95) * 0.06)) if len(rms) else np.array([], int)
        first_s = loud[0] / FPS if len(loud) else 0.0
        last_s = (loud[-1] + 1) / FPS if len(loud) else sung
        # only singing that falls outside the beat counts as lost (silence before / after doesn't)
        lost = max(0.0, offset + last_s - n_out / SR)
        early = max(0.0, -(offset + first_s))
        mine = []
        for n in notes:
            if n["cut"]:
                why = (f"{abs(n['off_cents'])} cents {'sharp' if n['off_cents'] > 0 else 'flat'}, too far to fix"
                       if abs(n["off_cents"]) >= 45 else "pitch too unsteady to be heard as a note")
                mine.append({"slot": slot, "start": n["start"] + offset, "end": n["end"] + offset, "why": why})
        for a, b in muted:
            mine.append({"slot": slot, "start": a / FPS + offset, "end": b / FPS + offset,
                         "why": "most of this phrase was off, so the whole phrase is muted"})
        cuts.extend(_merge_cuts(mine))
        report[slot] = {"offset": round(offset, 3), "auto_offset": pl["offset"], "bleed": pl["bleed"],
                        "how": pl["how"], "sure": pl.get("sure", True), "alternatives": pl.get("alternatives", []),
                        "phrases": len(phr), "tightened": sum(1 for s in shifts if s),
                        "notes": len(notes), "cut_notes": sum(1 for n in notes if n["cut"]),
                        "median_cents_off": int(np.median(moved)) if moved else 0,
                        "lost_end": round(lost, 1) if lost > 0.3 else 0.0,
                        "lost_start": round(early, 1) if early > 0.3 else 0.0,
                        "cleaned": bool(pl["bleed"] and (_work(sid) / f"{slot}.clean.{inp['token']}.npy").exists())}
    progress(0.85, "Mixing")
    mix, vox_wet, vox_raw = mix_song(inst, placed, raw_placed, ia, st)
    progress(0.94, "Saving the song")
    out = sess_dir(sid) / "out"
    out.mkdir(exist_ok=True)
    for f in out.glob("*"):
        f.unlink()
    audio_io.encode_audio(mix, out / "mix.flac", "flac")
    audio_io.encode_mp3(mix, out / "mix.mp3", "192k")
    audio_io.encode_mp3(vox_wet, out / "vocals.mp3", "192k")
    audio_io.encode_mp3(vox_raw, out / "raw.mp3", "192k")
    audio_io.encode_audio(vox_wet, out / "vocals.flac", "flac")
    store.save_json(out / "mix.json", audio_io.peaks(mix, 1200))
    cuts.sort(key=lambda c: c["start"])
    result = {"made": time.time(), "key": key, "tempo": ia["tempo"], "vocals": report, "cuts": cuts,
              "lufs": round(dsp.loudness(mix), 1), "duration": round(len(mix) / SR, 2),
              "settings": dict(st)}
    update(sid, lambda dd: dd.update(result=result, stale=False))
    return {"cuts": len(cuts)}


def _merge_cuts(cuts: list[dict], gap: float = 0.35) -> list[dict]:
    """One entry per stretch of cut singing (neighbouring notes within ``gap`` seconds)."""
    out: list[dict] = []
    for c in sorted(cuts, key=lambda c: c["start"]):
        if out and c["start"] - out[-1]["end"] <= gap:
            o = out[-1]
            o["end"] = max(o["end"], c["end"])
            o["n"] += 1
            if c["why"] != o["why"] and not o["why"].startswith("most of"):
                o["why"] = c["why"] if c["why"].startswith("most of") else "several notes too far off or too unsteady"
        else:
            out.append({**c, "n": 1})
    for o in out:
        o["start"], o["end"] = round(o["start"], 2), round(o["end"], 2)
    return out


def _segment_bounds(phr: list[tuple[int, int]], n: int) -> list[tuple[int, int]]:
    """Phrases widened to cover the whole recording; boundaries in the middle of each pause."""
    if not phr:
        return [(0, n)]
    out = []
    for i, (a, b) in enumerate(phr):
        lo = 0 if i == 0 else (phr[i - 1][1] + a) // 2
        hi = n if i == len(phr) - 1 else (b + phr[i + 1][0]) // 2
        out.append((lo, hi))
    return out


def _place(x: np.ndarray, bounds, shifts, offset: float, n_out: int) -> np.ndarray:
    """Copy each segment of mono ``x`` into the song's timeline at offset + its shift (10 ms fades)."""
    y = np.zeros(n_out, np.float32)
    fade = int(0.01 * SR)
    hop = SR // FPS
    for (a, b), s in zip(bounds, shifts):
        sa, sb = a * hop, min(len(x), b * hop)
        seg = x[sa:sb].astype(np.float32).copy()
        if len(seg) > 2 * fade:
            seg[:fade] *= np.linspace(0, 1, fade)
            seg[-fade:] *= np.linspace(1, 0, fade)
        dst = sa + int(round((offset + s) * SR))
        lo, hi = max(0, dst), min(n_out, dst + len(seg))
        if hi > lo:
            y[lo:hi] += seg[lo - dst: hi - dst]
    return y


# --------------------------------------------------------------------- mix
def _env(x: np.ndarray, ms: float) -> np.ndarray:
    from scipy import signal
    a = np.exp(-1.0 / (ms / 1000 * SR))
    return np.sqrt(signal.lfilter([1 - a], [1, -a], x.astype(np.float64) ** 2))


def compress(x: np.ndarray, thr_db: float, ratio: float, ms: float = 25.0, makeup_db: float = 0.0) -> np.ndarray:
    lv = 20 * np.log10(_env(x, ms) + 1e-9)
    gr = np.minimum(0, (thr_db - lv) * (1 - 1 / ratio))
    return (x * 10 ** ((gr + makeup_db) / 20)).astype(np.float32)


def deess(x: np.ndarray, amount_db: float = 6.0) -> np.ndarray:
    from scipy import signal
    sos = signal.butter(2, [5500, 10000], "bandpass", fs=SR, output="sos")
    hb = signal.sosfilt(sos, x)
    e_hb = _env(hb, 5)
    e_all = _env(x, 5)
    # reduce the sibilant band when it dominates the voice
    over = np.clip(20 * np.log10((e_hb + 1e-9) / (e_all + 1e-9)) + 6, 0, None)
    g = 10 ** (-np.minimum(amount_db, over) / 20)
    return (x - hb + hb * g).astype(np.float32)


def vocal_chain(v: np.ndarray, background: bool = False) -> np.ndarray:
    """Mono in, mono out: high-pass, compression, de-esser, presence."""
    if not np.any(v):
        return v
    x = dsp.highpass(v, 150 if background else 90, 2)
    ref = np.percentile(20 * np.log10(_env(x, 50) + 1e-9)[np.abs(x) > 1e-4], 90) if np.any(np.abs(x) > 1e-4) else -20
    x = compress(x, ref - 8, 3.0, 20)
    x = compress(x, ref - 2, 8.0, 5)  # catch peaks
    x = deess(x)
    x = dsp.high_shelf_cut(x, 3500, 2.5 if not background else -1.5)
    return x.astype(np.float32)


def _pan(m: np.ndarray, pos: float) -> np.ndarray:
    ang = (pos + 1) * np.pi / 4
    return np.stack([m * np.cos(ang), m * np.sin(ang)], axis=1).astype(np.float32) * np.sqrt(2)


def _gain_to(x: np.ndarray, lufs: float) -> np.ndarray:
    cur = dsp.loudness(x)
    if cur <= -69:
        return x
    return (x * 10 ** ((lufs - cur) / 20)).astype(np.float32)


def mix_song(inst: np.ndarray, placed: dict, raw: dict, ia: dict, st: dict):
    """Returns (song, vocals with effects, raw vocals at the same levels) as stereo."""
    n = len(inst)
    inst_l = dsp.loudness(inst)
    lead_level = inst_l - 2.0 + st["vocal_db"]
    rv = st["reverb"]
    vox = np.zeros((n, 2), np.float32)
    rawmix = np.zeros((n, 2), np.float32)
    lead_env = None
    pans = {"bv1": -0.5, "bv2": 0.5, "bv3": 0.0}
    for slot, v in placed.items():
        bg = slot != "lead"
        chain = vocal_chain(v, bg)
        target = lead_level - 7.0 + st["bv_db"] if bg else lead_level
        g = 10 ** ((target - dsp.loudness(np.stack([chain, chain], 1))) / 20) if np.any(chain) else 1.0
        dry = _pan(chain * g, pans[slot]) if bg else np.stack([chain * g, chain * g], 1)
        if slot == "bv3":
            dry = dsp.widen(dry, 1.6)
        r = raw[slot]
        rg = 10 ** ((target - dsp.loudness(np.stack([r, r], 1))) / 20) if np.any(r) else 1.0
        rawmix += _pan(r * rg, pans[slot]) if bg else np.stack([r * rg, r * rg], 1)
        wet = dsp.reverb(dry, seconds=2.4 if bg else 1.9, wet=(0.32 if bg else 0.2) * rv * 2, predelay=0.03 if bg else 0.05)
        if not bg:
            wet = dsp.delay(wet, time_s=0.75 * ia["beat"], feedback=0.3, wet=0.09 * rv * 2, taps=4)
            lead_env = _env(chain * g, 80)
        vox += wet.astype(np.float32)
    # dip the instrumental by up to 1.5 dB under the lead
    duck = np.ones(n, np.float32)
    if lead_env is not None and lead_env.max() > 0:
        e = np.clip(lead_env / (np.percentile(lead_env[lead_env > 1e-5], 90) + 1e-9), 0, 1) if np.any(lead_env > 1e-5) else lead_env
        from scipy.ndimage import uniform_filter1d
        e = uniform_filter1d(e, int(0.15 * SR))
        duck = (1 - (1 - 10 ** (-1.5 / 20)) * e).astype(np.float32)
    song = inst * duck[:, None] + vox
    song = _gain_to(song, TARGET_LUFS)
    song = dsp.limiter(song, -1.0, true_peak=True)
    # previews of the vocals alone, at a comfortable level
    return song, _gain_to(vox, -16.0), _gain_to(rawmix, -16.0)


# -------------------------------------------------------------------- view
def view(sid: str) -> dict:
    d = load(sid)
    mine = [x for x in jobs._jobs.values() if x["project_id"] == _job_key(sid)]
    if mine:
        d["job"] = jobs.public(max(mine, key=lambda x: x["created"]))
    d["separation"] = {"installed": separation.engine_installed("best") or separation.engine_installed("fast")}
    a = store.read_json(_work(sid) / "inst.json") if "inst" in d["inputs"] else None
    if a and a.get("token") == d["inputs"]["inst"]["token"]:
        d["instrumental"] = {"tempo": a["tempo"], "key": a["key"]["label"], "beat": a["beat"]}
    return d


def out_file(sid: str, name: str) -> Path:
    if name not in ("mix.mp3", "mix.flac", "mix.json", "vocals.mp3", "raw.mp3", "vocals.flac"):
        raise KeyError(name)
    p = sess_dir(sid) / "out" / name
    if not p.exists():
        raise KeyError(name)
    return p


def input_file(sid: str, slot: str, ext: str) -> Path:
    if slot not in SLOTS or ext not in ("mp3", "json"):
        raise KeyError(slot)
    p = _input_path(sid, slot, ext)
    if not p.exists():
        raise KeyError(slot)
    return p


def export(sid: str, what: str, fmt: str) -> tuple[Path, str]:
    """mix | vocals as mp3 (320k) | wav (24-bit) | flac, with a file name."""
    d = load(sid)
    if what not in ("mix", "vocals") or fmt not in ("mp3", "wav", "flac"):
        raise KeyError(what)
    src = out_file(sid, f"{what}.flac")
    safe = "".join(c if c.isalnum() or c in " -_()" else "_" for c in d["name"]).strip() or "song"
    fname = f"{safe}{' (Vocals)' if what == 'vocals' else ''}.{fmt}"
    if fmt == "flac":
        return src, fname
    out = sess_dir(sid) / "out" / f"{what}.export.{fmt}"
    if not out.exists() or out.stat().st_mtime < src.stat().st_mtime:
        x = audio_io.decode(src)
        if fmt == "wav":
            audio_io.encode_audio(x, out, "wav")
        else:
            audio_io.encode_mp3(x, out, "320k")
    return out, fname
