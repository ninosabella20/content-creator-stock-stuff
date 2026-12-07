"""Distribution: turn Beat Maker versions into a release that is ready for a distributor (RouteNote).

An album lives in data/albums/<id>/:
  album.json              details, tracks, plan, checks
  cover.jpg               3000 x 3000 cover
  render/NN.flac|mp3|json the finished tracks (16-bit 44.1 kHz FLAC), previews, waveform peaks

Planning a release, for every track:
* the beat is analysed once (beat grid with bar lines, per-bar harmony / timbre / level, key, tempo,
  loudness of its start and end); the result is cached next to the version
* candidate lengths come from cutting one passage out of the middle between two bar lines whose
  surroundings sound alike (the cut is beat-aligned and crossfaded, so the song keeps its own intro and
  ending), or, as a weaker fallback, ending early on a bar line with a fade
* lengths are then chosen together under the release rules: all different (at least 3 s apart), none
  under 2:40 or over 7:00, at most one at 6:55 or longer, the favourite among the longest
* the order is chosen for flow: neighbouring keys and tempos that fit, end-to-start levels that match,
  and an energy arc that builds to about two thirds of the way and settles at the end; the favourite
  lands in the first three
"""
from __future__ import annotations

import io
import itertools
import math
import random
import re
import shutil
import subprocess
import time
import uuid
import zipfile
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from . import audio_io, beats, dsp, jobs, store
from .analysis import estimate_key
from .audio_io import SR
from .compat import key_relation
from .service import UserError

MAX_LEN = 420.0        # 7:00
LONG_LEN = 415.0       # 6:55 and up counts as "the 7-minute one" (at most one)
MIN_LEN = 160.0        # 2:40
MIN_GAP = 3            # seconds between any two track lengths
TAIL = 0.4             # silence after the last sound
TARGET_LUFS = -14.0    # Spotify's playback level; every track gets the same
MAX_TRACKS = 20
COVER_PX = 3000
ANALYSIS_VERSION = 4


def root() -> Path:
    return store.ROOT / "albums"


def album_dir(aid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{12}", aid or ""):
        raise KeyError(aid)
    return root() / aid


def load(aid: str) -> dict:
    d = store.read_json(album_dir(aid) / "album.json")
    if d is None:
        raise KeyError(aid)
    return d


def _save(d: dict) -> None:
    d["updated"] = time.time()
    store.save_json(album_dir(d["id"]) / "album.json", d)


def update(aid: str, fn) -> dict:
    with store.lock("album-" + aid):
        d = load(aid)
        fn(d)
        _save(d)
        return d


def _job_key(aid: str) -> str:
    return "album-" + aid


# ------------------------------------------------------------------ albums
def create(title: str) -> dict:
    aid = uuid.uuid4().hex[:12]
    album_dir(aid).mkdir(parents=True, exist_ok=True)
    d = {"id": aid, "created": time.time(), "tracks": [], "favorite": None, "plan": None, "keep_order": False,
         "rendered": None, "has_cover": False, "cover_source": None,
         "details": {"title": (title or "").strip()[:120] or "Untitled album", "artist": "", "real_name": "",
                     "genre": "Hip-Hop/Rap", "genre2": "", "release_date": (date.today() + timedelta(days=28)).isoformat(),
                     "label": "", "year": date.today().year, "language": "Instrumental (no lyrics)",
                     "ai_note": ""}}
    _save(d)
    return d


def list_albums() -> list[dict]:
    out = []
    if root().exists():
        for p in root().iterdir():
            d = store.read_json(p / "album.json")
            if d:
                out.append({"id": d["id"], "title": d["details"]["title"], "artist": d["details"]["artist"],
                            "tracks": len(d["tracks"]), "updated": d.get("updated"), "has_cover": d["has_cover"]})
    out.sort(key=lambda x: -(x["updated"] or 0))
    return out


def delete(aid: str) -> None:
    if jobs.running(_job_key(aid), "plan") or jobs.running(_job_key(aid), "render"):
        raise UserError("Wait until the album has finished processing, then delete it.")
    shutil.rmtree(album_dir(aid), ignore_errors=True)


def _source(bid: str, vid: str) -> tuple[dict, dict, Path]:
    b = beats.load(bid)
    v = next((v for v in b["versions"] if v["id"] == vid), None)
    if v is None:
        raise KeyError(vid)
    return b, v, beats.version_file(bid, vid, "beat.flac")


def _song_source(sid: str) -> tuple[dict, Path]:
    """A finished Singing Studio song (the mixed song, vocals and beat)."""
    from . import singing
    s = singing.load(sid)
    if not s.get("result"):
        raise KeyError(sid)
    return s, singing.out_file(sid, "mix.flac")


def _key(t: dict) -> tuple:
    return ("song", t["sid"]) if t.get("sid") else (t["bid"], t["vid"])


def track_file(t: dict) -> Path:
    return _song_source(t["sid"])[1] if t.get("sid") else beats.version_file(t["bid"], t["vid"], "beat.flac")


def add_tracks(aid: str, items: list[dict]) -> dict:
    """Beat versions ({bid, vid}) or Singing Studio songs ({sid}). Beats are trimmed by the app unless
    you say otherwise; songs with vocals are kept as they are (cutting would chop the lyrics)."""
    new = []
    for it in items:
        if it.get("sid"):
            s, f = _song_source(str(it["sid"]))
            new.append({"id": uuid.uuid4().hex[:8], "sid": s["id"], "title": s["name"],
                        "source": f"Singing Studio: {s['name']}", "source_len": s["result"]["duration"],
                        "bpm": s["result"].get("tempo"), "key": s["result"]["key"].get("label"),
                        "vocals": True, "trim": False, "made": s["result"]["made"]})
            continue
        b, v, f = _source(str(it.get("bid")), str(it.get("vid")))
        if not f.exists():
            raise UserError(f"{b['name']} v{v['number']} has no audio file.")
        new.append({"id": uuid.uuid4().hex[:8], "bid": b["id"], "vid": v["id"],
                    "title": f"{b['name']}" if not v.get("number") or v["number"] == 1 else f"{b['name']} {v['number']}",
                    "source": f"{b['name']} v{v['number']}", "source_len": v.get("duration"),
                    "bpm": v.get("bpm"), "key": v.get("key"), "trim": True})

    def upd(d):
        have = {_key(t) for t in d["tracks"]}
        add = []
        for t in new:
            if _key(t) not in have:
                have.add(_key(t))
                add.append(t)
        if len(d["tracks"]) + len(add) > MAX_TRACKS:
            raise UserError(f"An album can hold up to {MAX_TRACKS} tracks here.")
        d["tracks"].extend(add)
        _invalidate(d)
    return update(aid, upd)


def _invalidate(d: dict) -> None:
    d["plan"] = None
    d["rendered"] = None


def edit(aid: str, body: dict) -> dict:
    """Details, track titles, favourite, removal, manual order, a chosen length, keep-my-order."""
    def upd(d):
        det = body.get("details") or {}
        for k in ("title", "artist", "real_name", "genre", "genre2", "release_date", "label", "language", "ai_note"):
            if k in det:
                d["details"][k] = str(det[k] or "").strip()[:200]
        if "year" in det:
            try:
                d["details"]["year"] = int(det["year"])
            except (TypeError, ValueError):
                pass
        if "titles" in body:
            for t in d["tracks"]:
                if t["id"] in body["titles"]:
                    t["title"] = str(body["titles"][t["id"]]).strip()[:100] or t["title"]
        if "favorite" in body:
            d["favorite"] = body["favorite"] if any(t["id"] == body["favorite"] for t in d["tracks"]) else None
            _invalidate(d)
        if "remove" in body:
            d["tracks"] = [t for t in d["tracks"] if t["id"] != body["remove"]]
            if d["favorite"] == body["remove"]:
                d["favorite"] = None
            _invalidate(d)
        if "trim" in body:  # {track_id: bool}: let the app trim it, or keep it as it is
            for t in d["tracks"]:
                if t["id"] in body["trim"]:
                    t["trim"] = bool(body["trim"][t["id"]])
            _invalidate(d)
        if "keep_order" in body:
            d["keep_order"] = bool(body["keep_order"])
        if "order" in body:  # manual order: the plan keeps its lengths, the files are made again
            ids = [i for i in body["order"] if any(t["id"] == i for t in d["tracks"])]
            if sorted(ids) == sorted(t["id"] for t in d["tracks"]):
                d["tracks"].sort(key=lambda t: ids.index(t["id"]))
                if d["plan"]:
                    d["plan"]["order"] = ids
                    d["plan"]["flow"] = _flow_notes(d, ids)
                d["rendered"] = None
        if "length" in body and d["plan"]:  # {track_id: seconds} picked from that track's options
            for tid, sec in body["length"].items():
                p = d["plan"]["tracks"].get(tid)
                opt = next((o for o in (p or {}).get("options", []) if o["length"] == int(sec)), None)
                if opt:
                    p["choice"] = opt
            d["plan"]["problems"] = rule_problems(d)
            d["rendered"] = None
    return update(aid, upd)


# ---------------------------------------------------------------- analysis
def _analysis_path(bid: str, vid: str) -> Path:
    return beats.version_file(bid, vid, "album_analysis.json")


def analyse(bid: str, vid: str) -> dict:
    """Bar grid and per-bar features of a beat version (cached)."""
    cache = _analysis_path(bid, vid)
    a = store.read_json(cache, None)
    if a and a.get("v") == ANALYSIS_VERSION:
        return a
    x = audio_io.decode(beats.version_file(bid, vid, "beat.flac"))
    hint = None
    try:
        hint = _source(bid, vid)[1].get("bpm")
    except KeyError:
        pass
    a = analyse_audio(x, float(hint) if hint else None)
    store.save_json(cache, a)
    return a


def analyse_track(t: dict) -> dict:
    """analyse() for any album track: beat version or Singing Studio song."""
    if not t.get("sid"):
        return analyse(t["bid"], t["vid"])
    from . import singing
    s, f = _song_source(t["sid"])
    cache = singing.sess_dir(t["sid"]) / "out" / "album_analysis.json"
    a = store.read_json(cache, None)
    if a and a.get("v") == ANALYSIS_VERSION and a.get("made") == s["result"]["made"]:
        return a
    a = analyse_audio(audio_io.decode(f), s["result"].get("tempo"))
    a["made"] = s["result"]["made"]
    store.save_json(cache, a)
    return a


def asis_option(a: dict) -> dict:
    return {"kind": "asis", "length": int(round(a["end"] - a["start"] + TAIL)), "score": 1.0,
            "why": "kept as it is"}


def _cos(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))


def _tempo(onset: np.ndarray, fps: float, hint: float | None) -> float:
    """Onset-autocorrelation tempo, pulled towards the tempo the beat was made at (if known)."""
    import librosa
    o = onset - onset.mean()
    ac = librosa.autocorrelate(o, max_size=int(4 * fps))
    ac = ac / (ac[0] + 1e-9)
    best, best_v = float(hint or 100.0), -1e9
    centre, width = (hint, 0.12) if hint else (110.0, 0.7)
    for i in range(int(fps * 60 / 185), min(len(ac) - 1, int(fps * 60 / 55))):
        if ac[i] > ac[i - 1] and ac[i] >= ac[i + 1]:
            d = 0.5 * (ac[i - 1] - ac[i + 1]) / (ac[i - 1] - 2 * ac[i] + ac[i + 1] - 1e-12)  # sub-frame peak
            bpm = 60 * fps / (i + float(np.clip(d, -0.5, 0.5)))
            v = ac[i] * math.exp(-0.5 * (math.log2(bpm / centre) / width) ** 2)
            if v > best_v:
                best, best_v = bpm, v
    if hint and abs(math.log2(best / hint)) < 0.1:
        return float(hint)  # the beat was generated at this tempo; the autocorrelation only has whole frames
    return float(best)


def analyse_audio(x: np.ndarray, bpm_hint: float | None = None) -> dict:
    import librosa
    from scipy import signal
    mono = x.mean(axis=1)
    fr = int(0.05 * SR)
    n = len(mono) // fr
    db = 20 * np.log10(np.sqrt((mono[: n * fr].reshape(n, fr) ** 2).mean(axis=1)) + 1e-9)
    loud = np.where(db > max(-50.0, db.max() - 45))[0]
    s0 = loud[0] * fr / SR if len(loud) else 0.0
    s1 = (loud[-1] + 1) * fr / SR if len(loud) else len(mono) / SR
    y = signal.resample_poly(mono[int(s0 * SR): int(s1 * SR)], 1, 2).astype(np.float32)
    sr, hop = SR // 2, 512
    S = np.abs(librosa.stft(y, n_fft=2048, hop_length=hop))
    onset = librosa.onset.onset_strength(S=librosa.amplitude_to_db(S, ref=np.max), sr=sr)
    tempo = _tempo(onset, sr / hop, bpm_hint)
    _, bfr = librosa.beat.beat_track(onset_envelope=onset, sr=sr, hop_length=hop, bpm=tempo, tightness=300)
    freqs = librosa.fft_frequencies(sr=sr, n_fft=2048)
    low = S[freqs < 150].sum(axis=0)
    low_on = np.maximum(0, np.diff(low, prepend=low[:1]))
    chroma = librosa.feature.chroma_stft(S=S ** 2, sr=sr)
    bars, phase = [], 0
    if len(bfr) >= 16:
        # the downbeat is where chords change and the kick / bass hits hardest (with a kick on every
        # beat, only the chord changes tell the bar line apart)
        flux = np.r_[0, np.linalg.norm(np.diff(chroma, axis=1), axis=0)]
        win = max(1, int(0.08 * sr / hop))
        flux = np.convolve(flux, np.ones(2 * win + 1), mode="same")
        lo = np.convolve(low_on, np.ones(2 * win + 1), mode="same")

        def at(env, p):
            return env[bfr[p::4]].mean() / (env[bfr].mean() + 1e-9)
        phase = int(np.argmax([at(lo, p) + 1.5 * at(flux, p) for p in range(4)]))
        bars = [s0 + t for t in librosa.frames_to_time(bfr[phase::4], sr=sr, hop_length=hop)]
    mel = librosa.feature.melspectrogram(S=S ** 2, sr=sr, n_mels=64)
    mfcc = librosa.feature.mfcc(S=librosa.power_to_db(mel), n_mfcc=13)[1:]
    rms = librosa.feature.rms(S=S)[0]
    ft = librosa.frames_to_time(np.arange(S.shape[1]), sr=sr, hop_length=hop) + s0
    feats = []
    for i in range(len(bars) - 1):
        m = (ft >= bars[i]) & (ft < bars[i + 1])
        if not m.any():
            m = np.argmin(np.abs(ft - bars[i])) == np.arange(len(ft))
        feats.append({"chroma": chroma[:, m].mean(axis=1).round(4).tolist(),
                      "mfcc": mfcc[:, m].mean(axis=1).round(3).tolist(),
                      "db": round(float(20 * np.log10(rms[m].mean() + 1e-9)), 2)})
    key = estimate_key(chroma.mean(axis=1))
    edge = int(16 * sr / hop)
    seg = x[int(s0 * SR): int(s1 * SR)]
    end_db = db[max(0, int(s1 * 20) - 10): int(s1 * 20)]
    return {"v": ANALYSIS_VERSION, "duration": round(len(x) / SR, 3), "start": round(s0, 3), "end": round(s1, 3),
            "tempo": round(tempo, 2), "beat": 60.0 / tempo if tempo > 0 else 0.5, "bars": [round(b, 4) for b in bars],
            "bar_phase": phase, "feats": feats,
            "key": {k: key[k] for k in ("tonic", "mode", "label", "confidence")},
            "lufs": round(dsp.loudness(seg), 2) if len(seg) > SR else -70.0,
            "start_db": round(float(20 * np.log10(rms[:edge].mean() + 1e-9)), 2),
            "end_db": round(float(20 * np.log10(rms[-edge:].mean() + 1e-9)), 2),
            "brightness": round(float(librosa.feature.spectral_centroid(S=S, sr=sr).mean()), 1),
            "onset_rate": round(float((librosa.onset.onset_detect(onset_envelope=onset, sr=sr).size) / max(1, s1 - s0)), 3),
            "abrupt_end": bool(len(end_db) and end_db.mean() > db.max() - 20)}


# -------------------------------------------------------------- candidates
def _phrase_weight(bars_removed: int) -> float:
    return 1.0 if bars_removed % 8 == 0 else 0.9 if bars_removed % 4 == 0 else 0.7 if bars_removed % 2 == 0 else 0.5


def options(a: dict) -> list[dict]:
    """Every length this track can have (best way to get each whole second), with a 0..1 quality."""
    content = a["end"] - a["start"]
    best: dict[int, dict] = {}

    def offer(o):
        o["length"] = int(round(o["length"]))
        if MIN_LEN <= o["length"] <= MAX_LEN and o["score"] > best.get(o["length"], {"score": -1})["score"]:
            best[o["length"]] = o

    if content + TAIL <= MAX_LEN:
        offer({"kind": "full", "length": content + TAIL, "score": 1.0, "why": "the whole song" + (", with a ring-out added where it stops abruptly" if a.get("abrupt_end") else ", untouched")})
    bars, F = a["bars"], a["feats"]
    nb = len(F)
    if nb >= 12:
        ch = np.array([f["chroma"] for f in F])
        mf = np.array([f["mfcc"] for f in F])
        ch = ch - ch.mean(axis=0)
        mf = (mf - mf.mean(axis=0)) / (mf.std(axis=0) + 1e-6)
        lv = np.array([f["db"] for f in F])
        lv_scale = max(3.0, float(np.percentile(lv, 90) - np.percentile(lv, 10)))

        def sim(i, j):
            # the bars right after each cut point, and the bar before them, should sound alike
            parts = []
            for k in (-1, 0, 1):
                if 0 <= i + k < nb and 0 <= j + k < nb:
                    c = 0.5 * (_cos(ch[i + k], ch[j + k]) + 1)
                    m = 0.5 * (_cos(mf[i + k], mf[j + k]) + 1)
                    lvl = max(0.0, 1 - abs(lv[i + k] - lv[j + k]) / lv_scale)
                    parts.append(0.4 * c + 0.4 * m + 0.2 * lvl)
            return float(np.mean(parts)) if parts else 0.0

        first = 0
        for i in range(1, nb - 2):
            if bars[i] - a["start"] < 16:
                continue
            for j in range(i + 2, nb):
                if a["end"] - bars[j] < 16:
                    break
                L = content - (bars[j] - bars[i]) + TAIL
                if L < MIN_LEN:
                    break
                if L > MAX_LEN:
                    continue
                s = sim(i, j)
                aligned = 1.0 if (i - first) % 4 == 0 else 0.9
                score = 0.97 * (s ** 1.5) * _phrase_weight(j - i) * aligned
                offer({"kind": "edit", "length": L, "score": round(score, 4), "cut": [bars[i], bars[j]],
                       "why": f"{j - i} bars from {_mmss(bars[i] - a['start'])} to {_mmss(bars[j] - a['start'])} "
                              "taken out, beat-matched crossfade"
                              + ("; its abrupt ending gets a ring-out" if a.get("abrupt_end") else "")})
    # fallback: end early on a bar line with a fade over the last 2 bars
    bar_len = 4 * a["beat"]
    for i, b in enumerate(bars):
        end = b + 2 * bar_len
        if end > a["end"] - 4:
            break
        L = end - a["start"] + TAIL
        if L >= MIN_LEN:
            offer({"kind": "fade", "length": L, "score": 0.5 if i % 4 == 0 else 0.42, "end": b, "fade": 2 * bar_len,
                   "why": f"ends at {_mmss(end - a['start'])}: winds down, stops on the beat and rings out"})
    if not bars:
        for t in np.arange(MIN_LEN - TAIL, min(MAX_LEN, content), 1.0):
            offer({"kind": "fade", "length": t + TAIL, "score": 0.35, "end": a["start"] + t - 3, "fade": 3.0,
                   "why": f"ends at {_mmss(t)}: winds down and rings out"})
    return sorted(best.values(), key=lambda o: o["length"])


def _mmss(t: float) -> str:
    t = max(0, int(round(t)))
    return f"{t // 60}:{t % 60:02d}"


# ------------------------------------------------------------ length rules
def rule_problems(d: dict) -> list[str]:
    plan = d.get("plan") or {}
    lens = {t["id"]: plan["tracks"][t["id"]]["choice"]["length"] for t in d["tracks"]
            if t["id"] in plan.get("tracks", {}) and plan["tracks"][t["id"]].get("choice")}
    return _check(lens, d.get("favorite"), {t["id"] for t in d["tracks"] if not t.get("trim", True)})


def _gaps_ok(lens: dict[str, int], fixed=frozenset()) -> bool:
    """Every length different (3 s apart), except between two tracks kept as they are."""
    items = sorted(lens.items(), key=lambda kv: kv[1])
    return all(b[1] - a[1] >= MIN_GAP or (a[0] in fixed and b[0] in fixed) for a, b in zip(items, items[1:]))


def _check(lens: dict[str, int], fav: str | None, fixed=frozenset()) -> list[str]:
    """The length rules. Tracks kept as they are (``fixed``) are your call: only the trimmed ones
    have to fit 2:40-7:00 and the one-at-7:00 rule, and the favourite is compared with them."""
    out = []
    cut = {t: v for t, v in lens.items() if t not in fixed}
    vals = sorted(cut.values())
    if any(v > MAX_LEN for v in vals):
        out.append("A track is longer than 7:00.")
    if any(v < MIN_LEN for v in vals):
        out.append("A track is shorter than 2:40.")
    if sum(v >= LONG_LEN for v in vals) > 1:
        out.append("More than one track is 6:55 or longer (only one may be about 7 minutes).")
    if not _gaps_ok(lens, fixed):
        out.append(f"Two tracks are within {MIN_GAP} seconds of each other; every length should be different.")
    if fav in cut:
        k = max(1, min(3, math.ceil(len(vals) / 3)))
        if cut[fav] < sorted(vals, reverse=True)[k - 1]:
            out.append("Your favourite isn't one of the longest tracks.")
    return out


def choose_lengths(opts: dict[str, list[dict]], fav: str | None, seed: int = 0, fixed=frozenset()) -> dict[str, dict]:
    """Pick one option per track: rules first, then quality of the cuts, spread and the favourite's place.
    ``fixed``: tracks kept as they are (one option each), outside the length rules."""
    rng = random.Random(seed)
    if fav in fixed:
        fav = None
    ids = list(opts)
    n = len(ids)

    # each plan (seed) favours a different mix of good lengths, so "Re-plan" gives a new set
    taste = {(t, o["length"]): rng.uniform(0, 0.12) for t in ids for o in opts[t]}

    def total(sel):
        lens = {t: o["length"] for t, o in sel.items()}
        if _check(lens, fav, fixed):
            return -1e9
        q = sum(o["score"] + taste[(t, o["length"])] for t, o in sel.items()) / n
        vals = sorted(lens.values())
        gap = min((b - a for a, b in zip(vals, vals[1:])), default=10)
        spread = 0.12 * min(gap, 8) / 8 + 0.1 * min(1.0, (vals[-1] - vals[0]) / 90) if n > 1 else 0
        favb = 0.0
        if fav in lens:
            favb += 0.25 if lens[fav] == vals[-1] else 0.12
        return q + spread + favb

    def feasible_pick(t, sel):
        others = {u: o["length"] for u, o in sel.items() if u != t}
        good = []
        for o in opts[t]:
            lens = dict(others, **{t: o["length"]})
            if not _gaps_ok(lens, fixed) or sum(v >= LONG_LEN for u, v in lens.items() if u not in fixed) > 1:
                continue
            good.append(o)
        return good

    best, best_v = None, -1e18
    for restart in range(12):
        sel = {}
        order = sorted(ids, key=lambda t: (t != fav, rng.random()))
        hi = MAX_LEN - 10
        free = set()  # tracks allowed to be longer than the favourite
        if fav in opts:
            # the favourite first, as long as it can well be; then all but (k - 1) others stay below it
            good = opts[fav]
            sel[fav] = max(good, key=lambda o: o["score"] * 0.6 + o["length"] / MAX_LEN + rng.random() * 0.05)
            k = max(1, min(3, math.ceil(n / 3)))
            others = [t for t in ids if t != fav]
            free = set(rng.sample(others, min(k - 1, len(others)))) if restart % 2 else set()
            hi = sel[fav]["length"] - MIN_GAP
        capped = [t for t in order if t != fav and t not in free]
        span = list(np.linspace(MIN_LEN + 2, max(MIN_LEN + 2, hi), num=max(len(capped), 2)))
        rng.shuffle(span)
        for t in order:
            if t in sel:
                continue
            good = feasible_pick(t, sel) or opts[t]
            if t in free or fav not in opts:
                tgt = rng.uniform(MIN_LEN + 5, MAX_LEN - 10) if t in free else (span.pop() if span else hi)
            else:
                good = [o for o in good if o["length"] <= hi] or good
                tgt = span.pop() if span else hi
            sel[t] = max(good, key=lambda o: o["score"] - abs(o["length"] - tgt) / 120 + rng.random() * 0.05)
        v = total(sel)
        for _ in range(4):  # improve one track at a time
            changed = False
            for t in ids:
                for o in feasible_pick(t, sel):
                    trial = dict(sel, **{t: o})
                    tv = total(trial)
                    if tv > v + 1e-9:
                        sel, v, changed = trial, tv, True
            if not changed:
                break
        if v > best_v:
            best, best_v = sel, v
    return best or {}


# ----------------------------------------------------------------- ordering
def _energy(a: dict) -> float:
    return a["lufs"] + 0.004 * a["brightness"] / 10 + 1.5 * a["onset_rate"]


def _tempo_fit(ta: float, tb: float) -> float:
    if not ta or not tb:
        return 0.6
    r = abs(math.log2(tb / ta))
    r = min(r, abs(r - 1))  # half / double time is fine
    return max(0.0, 1 - r / 0.2)


def transition(a: dict, b: dict) -> tuple[float, str]:
    k, ktext = key_relation(a["key"], b["key"])
    t = _tempo_fit(a["tempo"], b["tempo"])
    lvl = max(0.0, 1 - abs(a["end_db"] - b["start_db"]) / 12)
    return 0.45 * k + 0.35 * t + 0.2 * lvl, f"{ktext}; {round(a['tempo'])} → {round(b['tempo'])} BPM"


def _arc(p: float) -> float:
    return 0.55 + 0.45 * p / 0.7 if p <= 0.7 else 1.0 - 0.4 * (p - 0.7) / 0.3


def order_tracks(ids: list[str], an: dict[str, dict], fav: str | None) -> list[str]:
    n = len(ids)
    if n <= 2:
        return sorted(ids, key=lambda t: t != fav)
    e = np.array([_energy(an[t]) for t in ids])
    rank = {t: 0.4 + 0.6 * r / (n - 1) for t, r in zip(ids, np.argsort(np.argsort(e)))}
    tr = {(a, b): transition(an[a], an[b])[0] for a in ids for b in ids if a != b}

    def place(t, pos):
        v = -1.2 * abs(_arc(pos / (n - 1)) - rank[t])
        if t == fav:
            v += 0.8 if pos <= 2 else -1.0
        return v

    if n <= 12:  # exact: best path over subsets (position = number of tracks placed so far)
        idx = {t: i for i, t in enumerate(ids)}
        dp = {(1 << idx[t], t): (place(t, 0), [t]) for t in ids}
        for size in range(2, n + 1):
            nxt = {}
            for (mask, last), (v, path) in dp.items():
                for t in ids:
                    if mask & (1 << idx[t]):
                        continue
                    key = (mask | (1 << idx[t]), t)
                    nv = v + tr[(last, t)] + place(t, size - 1)
                    if key not in nxt or nv > nxt[key][0]:
                        nxt[key] = (nv, path + [t])
            dp = nxt
        return max(dp.values(), key=lambda x: x[0])[1]
    # many tracks: greedy, then improve by swapping pairs
    path = [max(ids, key=lambda t: place(t, 0))]
    while len(path) < n:
        path.append(max((t for t in ids if t not in path), key=lambda t: tr[(path[-1], t)] + place(t, len(path))))

    def score(p):
        return sum(place(t, i) for i, t in enumerate(p)) + sum(tr[(a, b)] for a, b in zip(p, p[1:]))
    best = score(path)
    for _ in range(3):
        for i, j in itertools.combinations(range(n), 2):
            q = path[:]
            q[i], q[j] = q[j], q[i]
            s = score(q)
            if s > best:
                path, best = q, s
    return path


def _flow_notes(d: dict, order: list[str]) -> list[dict]:
    an = {t["id"]: analyse_track(t) for t in d["tracks"]}
    out = []
    for a, b in zip(order, order[1:]):
        s, text = transition(an[a], an[b])
        out.append({"from": a, "to": b, "score": round(s, 2), "text": text})
    return out


# -------------------------------------------------------------- plan / render
def start_plan(aid: str, seed: int | None = None) -> dict:
    d = load(aid)
    if len(d["tracks"]) < 1:
        raise UserError("Add some tracks first.")
    if jobs.running(_job_key(aid), "plan") or jobs.running(_job_key(aid), "render"):
        raise UserError("The album is already being processed.")
    return jobs.submit(_job_key(aid), "plan", _plan_job, aid, seed if seed is not None else int(time.time()))


def _plan_job(progress, aid: str, seed: int) -> dict:
    d = load(aid)
    an, opts = {}, {}
    for i, t in enumerate(d["tracks"]):
        progress(0.05 + 0.8 * i / len(d["tracks"]), f"Listening to “{t['title']}” (bars, key, tempo, level)")
        an[t["id"]] = analyse_track(t)
        opts[t["id"]] = options(an[t["id"]]) if t.get("trim", True) else [asis_option(an[t["id"]])]
        if not opts[t["id"]]:
            raise jobs.JobError(f"“{t['title']}” is too short to trim to 2:40 or more. Set it to “Keep as is”, "
                                "or take it off the album.")
    progress(0.88, "Choosing lengths")
    fav = d.get("favorite")
    sel = choose_lengths(opts, fav, seed, fixed={t["id"] for t in d["tracks"] if not t.get("trim", True)})
    progress(0.94, "Ordering for flow")
    ids = [t["id"] for t in d["tracks"]]
    order = ids if d.get("keep_order") else order_tracks(ids, an, fav)

    def upd(dd):
        dd["plan"] = {"created": time.time(), "seed": seed, "order": order,
                      "tracks": {t: {"choice": sel.get(t), "options": _option_menu(opts[t], sel.get(t)),
                                     "tempo": round(an[t]["tempo"]), "key": an[t]["key"]["label"],
                                     "lufs": an[t]["lufs"]} for t in ids}}
        dd["tracks"].sort(key=lambda t: order.index(t["id"]))
        for t in dd["tracks"]:  # songs remade in the Singing Studio: the plan now uses the new mix
            if t.get("sid") and an.get(t["id"], {}).get("made"):
                t["made"] = an[t["id"]]["made"]
        dd["plan"]["flow"] = _flow_notes(dd, order)
        dd["plan"]["problems"] = rule_problems(dd)
        dd["rendered"] = None
    update(aid, upd)
    return {"ok": True}


def _option_menu(opts: list[dict], chosen: dict | None, n: int = 14) -> list[dict]:
    """The best few lengths spread over the range (plus the chosen one) for the length picker."""
    good = sorted(opts, key=lambda o: -o["score"])
    pick, seen = [], set()
    for o in good:
        if all(abs(o["length"] - s) >= 3 for s in seen):
            pick.append(o)
            seen.add(o["length"])
        if len(pick) >= n:
            break
    if chosen and chosen["length"] not in seen:
        pick.append(chosen)
    return sorted(pick, key=lambda o: o["length"])


RING_MIN = 2.5   # seconds the last hit gets to ring out
WIND_BARS = 2    # bars of winding down before it


def _ring_out(x: np.ndarray, stop: int, beat: float) -> np.ndarray:
    """A smooth ending that keeps the length: the music winds down over the last bars (a little
    quieter and darker), stops on the downbeat at ``stop``, and that hit rings out into silence."""
    n = len(x)
    out = x.copy()
    bs = int(beat * SR)
    w0 = max(0, stop - WIND_BARS * 4 * bs)
    # wind down: ease the level ~6 dB and close a low-pass towards the stop
    if stop > w0:
        ramp = np.zeros(n, np.float32)
        ramp[w0:stop] = (np.sin(np.linspace(0, np.pi / 2, stop - w0)) ** 2)
        ramp[stop:] = 1.0
        dark = dsp.lowpass(out, 1400, 2)
        out = out * (1 - 0.55 * ramp[:, None]) + dark * (0.55 * ramp[:, None])
        out = out * (10 ** (-6 * ramp / 20))[:, None]
    # the final hit: one beat of the downbeat, faded with an equal-power curve
    hold = min(bs, n - stop)
    dry = np.zeros_like(out)
    dry[:stop] = out[:stop]
    dry[stop: stop + hold] = out[stop: stop + hold] * dsp.equal_power_out(hold)[:, None]
    # its tail: a dark reverb of the last half beat into the hit, ringing to the end
    a0 = max(0, stop - bs // 2)
    src = np.zeros((n - a0, 2), np.float32)
    src[: stop + hold - a0] = out[a0: stop + hold] * np.hanning(stop + hold - a0)[:, None]
    ring_s = (n - stop) / SR
    wet = dsp.reverb(src, seconds=max(1.5, ring_s * 1.3), wet=1.0, predelay=0.01, damping=0.8)
    wet = wet - src * 0.5  # reverb() keeps half the dry signal; only the tail is wanted here
    env = np.ones(len(wet), np.float32)
    nf = int(ring_s * 0.45 * SR)
    env[-nf:] = np.cos(np.linspace(0, np.pi / 2, nf)) ** 2  # reaches silence exactly at the end
    hit = out[stop: stop + hold]
    tail_hit = wet[stop - a0: stop - a0 + hold]
    lvl = np.sqrt((hit ** 2).mean() + 1e-12) / (np.sqrt((tail_hit ** 2).mean()) + 1e-12)
    dry[a0:] += wet * env[:, None] * min(4.0, 0.6 * lvl)
    return dry.astype(np.float32)


def _bar_positions(a: dict, o: dict) -> np.ndarray:
    """Bar lines in the rendered track's timeline (seconds from its start)."""
    b = np.asarray(a["bars"], float)
    if o["kind"] == "edit":
        c0, c1 = o["cut"]
        b = np.r_[b[b < c0], b[b >= c1] - (c1 - c0)]
    return b - a["start"]


def ending_point(a: dict, o: dict, total: float) -> float | None:
    """Where the music stops and rings out (seconds into the track), or None to keep the song's own ending."""
    if o["kind"] == "asis" or (o["kind"] != "fade" and not a.get("abrupt_end")):
        return None
    bars = _bar_positions(a, o)
    ok = bars[(bars <= total - RING_MIN) & (bars > 8)]
    if len(ok):
        return float(ok[-1])
    return max(1.0, total - RING_MIN - 1.0)


def render_track(x: np.ndarray, a: dict, o: dict) -> np.ndarray:
    seg = x[int(a["start"] * SR): int(a["end"] * SR)].astype(np.float32)
    if o["kind"] == "edit":
        c0, c1 = (int((t - a["start"]) * SR) for t in o["cut"])
        h = max(64, int(a["beat"] * SR / 2))
        h = min(h, c0, len(seg) - c1)
        out_part = seg[c0 - h: c0 + h].copy()
        in_part = seg[c1 - h: c1 + h].copy()
        fo, fi = dsp.equal_power_out(2 * h), dsp.equal_power_in(2 * h)
        seg = np.concatenate([seg[: c0 - h], out_part * fo[:, None] + in_part * fi[:, None], seg[c1 + h:]])
    elif o["kind"] == "fade":
        seg = seg[: int((o["end"] - a["start"] + o["fade"]) * SR)]
    seg = seg.copy()
    nin = int(0.005 * SR)
    seg[:nin] *= np.linspace(0, 1, nin)[:, None]
    seg = np.concatenate([seg, np.zeros((int(TAIL * SR), 2), np.float32)])
    stop = ending_point(a, o, len(seg) / SR)
    if stop is not None:
        seg = _ring_out(seg, int(stop * SR), a["beat"])
    lufs = dsp.loudness(seg)
    gain = min(9.0, TARGET_LUFS - lufs) if lufs > -60 else 0.0
    seg = dsp.limiter(seg * 10 ** (gain / 20), -1.0, true_peak=True)
    return seg.astype(np.float32)


def start_render(aid: str) -> dict:
    d = load(aid)
    if not d.get("plan"):
        raise UserError("Plan the album first.")
    if rule_problems(d):
        raise UserError("Fix the length rules first: " + " ".join(rule_problems(d)))
    if jobs.running(_job_key(aid), "plan") or jobs.running(_job_key(aid), "render"):
        raise UserError("The album is already being processed.")
    return jobs.submit(_job_key(aid), "render", _render_job, aid)


def _render_job(progress, aid: str) -> dict:
    d = load(aid)
    out_dir = album_dir(aid) / "render"
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    files = []
    det = d["details"]
    for i, t in enumerate(d["tracks"]):
        progress(0.03 + 0.9 * i / len(d["tracks"]), f"Making track {i + 1}: “{t['title']}”")
        a = analyse_track(t)
        o = d["plan"]["tracks"][t["id"]]["choice"]
        y = render_track(audio_io.decode(track_file(t)), a, o)
        num = f"{i + 1:02d}"
        meta = {"title": t["title"], "artist": det["artist"], "album_artist": det["artist"], "album": det["title"],
                "track": f"{i + 1}/{len(d['tracks'])}", "date": str(det.get("year") or ""), "genre": det["genre"]}
        audio_io.encode_audio(y, out_dir / f"{num}.flac", "flac", bits=16, metadata=meta)
        audio_io.encode_mp3(y, out_dir / f"{num}.mp3", "192k")
        store.save_json(out_dir / f"{num}.json", audio_io.peaks(y, 800))
        files.append({"id": t["id"], "num": num, "length": round(len(y) / SR, 2),
                      "lufs": round(dsp.loudness(y), 1)})
    progress(0.96, "Checking the files")
    update(aid, lambda dd: dd.update(rendered={"time": time.time(), "files": files}))
    return {"files": len(files)}


# ------------------------------------------------------------------- cover
def set_cover(aid: str, src: Path) -> dict:
    p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                        "-of", "csv=p=0", str(src)], capture_output=True, text=True)
    try:
        w, h = (int(v) for v in p.stdout.strip().split(",")[:2])
    except ValueError:
        raise UserError("That file is not an image. Use a JPG or PNG.")
    out = album_dir(aid) / "cover.jpg"
    side = min(w, h)
    r = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-frames:v", "1",
                        "-vf", f"crop={side}:{side},scale={COVER_PX}:{COVER_PX}:flags=lanczos,format=yuvj444p",
                        "-q:v", "2", str(out)], capture_output=True)
    if r.returncode != 0:
        raise UserError("The image could not be read. Try saving it again as JPG or PNG.")
    return update(aid, lambda d: d.update(has_cover=True, cover_source={"width": w, "height": h}))


def remove_cover(aid: str) -> dict:
    (album_dir(aid) / "cover.jpg").unlink(missing_ok=True)
    return update(aid, lambda d: d.update(has_cover=False, cover_source=None))


# ------------------------------------------------------------------ checks
BANNED_IN_TITLES = re.compile(r"\b(feat\.?|ft\.?|featuring|remix|cover|karaoke|official|instrumental version|"
                              r"type beat|in the style of|tribute|explicit|clean version|bonus|exclusive)\b", re.I)


def release_type(n: int, minutes: float) -> str:
    if n <= 3 and minutes < 30:
        return "Single"
    if n <= 6 and minutes < 30:
        return "EP"
    return "Album"


def view(aid: str) -> dict:
    d = load(aid)
    mine = [x for x in jobs._jobs.values() if x["project_id"] == _job_key(aid)]
    if mine:
        d["job"] = jobs.public(max(mine, key=lambda x: x["created"]))
    for t in d["tracks"]:
        try:
            if t.get("sid"):
                s, _ = _song_source(t["sid"])
                t["outdated"] = s["result"]["made"] != t.get("made")
            else:
                _source(t["bid"], t["vid"])
            t["missing"] = False
        except KeyError:
            t["missing"] = True
    lens = [d["plan"]["tracks"][t["id"]]["choice"]["length"] for t in d["tracks"]
            if d.get("plan") and d["plan"]["tracks"].get(t["id"], {}).get("choice")]
    d["total"] = sum(lens)
    d["release_type"] = release_type(len(d["tracks"]), sum(lens) / 60)
    d["checks"] = checks(d)
    d["ai_note_default"] = default_ai_note(d)
    return d


def default_ai_note(d: dict) -> str:
    who = d["details"]["artist"] or "the artist"
    if any(t.get("vocals") for t in d["tracks"]):
        return (f"Instrumentals generated with ACE-Step 1.5 (open-source AI music model), then selected, edited, "
                f"arranged and sequenced by {who}. Vocals written and sung by {who} (real recordings, pitch-corrected "
                f"and mixed in software). No AI voices, no samples of other recordings.")
    return (f"Instrumentals generated with ACE-Step 1.5 (open-source AI music model), then selected, edited, "
            f"arranged and sequenced by {who}. No vocals, no samples of other recordings.")


def checks(d: dict) -> list[dict]:
    det = d["details"]
    out = []

    def add(ok, text, level="error"):
        out.append({"ok": bool(ok), "text": text, "level": "ok" if ok else level})

    n = len(d["tracks"])
    add(n >= 1, f"{n} track{'s' if n != 1 else ''} ({release_type(n, d.get('total', 0) / 60)})")
    add(not any(t.get("missing") for t in d["tracks"]), "Every track's beat still exists")
    add(det["title"].strip() and det["title"] != "Untitled album", "Album title set")
    add(det["artist"].strip(), "Artist name set (this becomes your Spotify artist profile)")
    add(det["real_name"].strip(), "Your real name for the composer / songwriter fields", "warn")
    titles = [t["title"].strip().lower() for t in d["tracks"]]
    add(len(set(titles)) == len(titles), "Track titles are all different")
    bad = [t["title"] for t in d["tracks"] if BANNED_IN_TITLES.search(t["title"])]
    add(not bad, "Titles don't use words stores reject (feat., remix, cover, type beat…)"
        + (f": fix {', '.join(bad)}" if bad else ""))
    add(d.get("plan") and not d["plan"].get("problems"), "Lengths follow your rules (all different, 2:40 to 7:00, "
        "one ~7:00 at most, favourite among the longest)")
    add(d.get("favorite"), "Favourite picked", "warn")
    r = d.get("rendered")
    add(r, "Album files made (16-bit 44.1 kHz stereo FLAC, same loudness)")
    if r:
        lu = [f["lufs"] for f in r["files"]]
        add(max(lu) - min(lu) <= 1.5, f"Loudness even across tracks ({min(lu)} to {max(lu)} LUFS)", "warn")
    add(d["has_cover"], "Cover art, 3000 × 3000")
    if d.get("cover_source"):
        cs = d["cover_source"]
        add(min(cs["width"], cs["height"]) >= COVER_PX, f"Cover made from a big enough picture "
            f"({cs['width']} × {cs['height']}; smaller ones look soft when enlarged)", "warn")
    try:
        days = (date.fromisoformat(det["release_date"]) - date.today()).days
    except ValueError:
        days = -1
    add(days >= 14, "Release date at least 2 weeks away (3–4 weeks gives time for review and pitching)",
        "warn" if days >= 3 else "error")
    return out


# ------------------------------------------------------------------- kit
def release_info(d: dict) -> str:
    det = d["details"]
    year = det.get("year") or date.today().year
    lines = [
        "RELEASE",
        f"Release title: {det['title']}",
        f"Primary artist: {det['artist']}",
        f"Release type: {release_type(len(d['tracks']), d.get('total', 0) / 60)}",
        f"Primary genre: {det['genre']}",
        f"Secondary genre: {det['genre2'] or '-'}",
        f"Release date: {det['release_date']}",
        f"Label: {det['label'] or det['artist']}",
        f"(P) line: {year} {det['label'] or det['artist']}",
        f"(C) line: {year} {det['label'] or det['artist']}",
        f"Language: {det['language']}",
        "Explicit: No",
        f"AI disclosure: {det['ai_note'] or default_ai_note(d)}",
        "",
        "TRACKS",
    ]
    files = {f["id"]: f for f in (d.get("rendered") or {}).get("files", [])}
    for i, t in enumerate(d["tracks"]):
        f = files.get(t["id"], {})
        lines += [f"{i + 1:02d}. {t['title']}  ({_mmss(f.get('length', 0))})",
                  f"    File: {i + 1:02d} - {_safe(t['title'])}.flac",
                  f"    Instrumental: {'no (vocals)' if t.get('vocals') else 'yes'} · Explicit: no · "
                  "ISRC: leave empty (RouteNote assigns one)",
                  f"    Composer / producer: {det['real_name'] or det['artist']}"]
    return "\n".join(lines) + "\n"


def _safe(s: str) -> str:
    return "".join(c if c.isalnum() or c in " -_()'&," else "_" for c in s).strip() or "track"


def kit_zip(aid: str) -> tuple[bytes, str]:
    d = view(aid)
    if not d.get("rendered"):
        raise UserError("Make the album files first.")
    folder = _safe(f"{d['details']['artist'] or 'Artist'} - {d['details']['title']}")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for i, t in enumerate(d["tracks"]):
            z.write(album_dir(aid) / "render" / f"{i + 1:02d}.flac", f"{folder}/{i + 1:02d} - {_safe(t['title'])}.flac")
        if d["has_cover"]:
            z.write(album_dir(aid) / "cover.jpg", f"{folder}/cover.jpg")
        z.writestr(f"{folder}/Release info.txt", release_info(d))
    return buf.getvalue(), folder + ".zip"


def render_file(aid: str, num: str, ext: str) -> Path:
    if not re.fullmatch(r"\d{2}", num) or ext not in ("flac", "mp3", "json"):
        raise KeyError(num)
    f = album_dir(aid) / "render" / f"{num}.{ext}"
    if not f.exists():
        raise KeyError(num)
    return f
