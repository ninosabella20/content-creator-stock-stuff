"""Editor: add instrument parts on top of an existing beat.

The instruments are synthesised in the browser (Web Audio), so what is heard while editing and what is
exported are made by the same code: the browser renders the finished mix offline and sends it here,
where it is saved and converted to MP3 / WAV / FLAC. The server keeps the beat, works out its grid
(tempo, where bar 1 starts, key) and stores the arrangement.

Each session lives in data/editor/<id>/:
  session.json          name, grid, tracks and notes, the parts of the beat that are cut out
  beat.flac             the beat, 16-bit (what the browser plays and mixes; FLAC has no start delay)
  beat.json             waveform peaks
  mix.flac|mp3          the last export
"""
from __future__ import annotations

import re
import shutil
import time
import uuid
from pathlib import Path

import numpy as np

from . import audio_io, store
from .service import UserError

MAX_UPLOAD_MB = 1024
MAX_SECONDS = 20 * 60
MAX_TRACKS = 24
MAX_NOTES = 20000
MAX_SAMPLES = 40
MAX_SAMPLE_SECONDS = 12
PITCHES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def root() -> Path:
    return store.ROOT / "editor"


def sdir(eid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{12}", eid or ""):
        raise KeyError(eid)
    return root() / eid


def load(eid: str) -> dict:
    d = store.read_json(sdir(eid) / "session.json")
    if d is None:
        raise KeyError(eid)
    return d


def _save(d: dict) -> None:
    d["updated"] = time.time()
    store.save_json(sdir(d["id"]) / "session.json", d)


# ------------------------------------------------------------------- grid
def find_grid(x: np.ndarray, bpm_hint: float | None = None) -> dict:
    """Tempo, where the first bar starts (seconds) and the key of a beat.

    Beats come from librosa's tracker; a straight line through them gives a steady tempo and the
    phase (a produced beat keeps time exactly). The bar starts on the beat of the four with the
    strongest low end (where the kick lands most)."""
    import librosa
    from .analysis import estimate_key
    y = librosa.resample(audio_io.to_mono(x[: int(audio_io.SR * 240)]), orig_sr=audio_io.SR, target_sr=22050)
    sr, hop = 22050, 512
    onset = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
    kw = {"bpm": float(bpm_hint)} if bpm_hint else {}
    tempo, frames = librosa.beat.beat_track(onset_envelope=onset, sr=sr, hop_length=hop, tightness=400, **kw)
    bt = librosa.frames_to_time(frames, sr=sr, hop_length=hop)
    bpm = float(np.atleast_1d(tempo)[0]) if np.size(tempo) else 0.0
    if bpm_hint:
        bpm = float(bpm_hint)
    if len(bt) >= 8:
        k = np.arange(len(bt))
        if bpm_hint:
            period = 60.0 / bpm
            phase = float(np.median(bt - k * period))
        else:
            period, phase = np.polyfit(k, bt, 1)
            bpm = 60.0 / period
            if bpm < 75:  # felt in half time (trap at 70 is written at 140)
                bpm, period = bpm * 2, period / 2
        period = 60.0 / bpm
        # the beat tracker lags the hits a little: line the grid up with the actual hits (2.9 ms steps)
        fine_hop = 64
        fine = librosa.onset.onset_strength(y=y, sr=sr, hop_length=fine_hop)
        nb = int((len(y) / sr - phase) / period)
        best, best_s = 0.0, -1.0
        for sh in np.arange(-0.06, 0.0201, fine_hop / sr):
            tt = phase + sh + np.arange(max(nb, 1)) * period
            fr = np.round(tt * sr / fine_hop).astype(int)
            fr = fr[(fr >= 0) & (fr < len(fine))]
            sc = float(fine[fr].sum()) if len(fr) else 0.0
            if sc > best_s:
                best, best_s = sh, sc
        phase = phase + best - 0.003  # the hit's attack starts just before its onset peak
        k = np.arange(max(nb, 1))
        # which of the four beats is "1": the one with the most low end on it
        low = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop, fmax=200, n_mels=8)
        tt = phase + k * period
        fr = np.clip(librosa.time_to_frames(tt, sr=sr, hop_length=hop), 0, len(low) - 1)
        strength = np.array([float(low[fr[j::4]].mean()) if len(fr[j::4]) else 0.0 for j in range(4)])
        # and where the harmony changes (chords move on the bar): chroma just after vs just before
        chroma = librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=hop)
        span = max(1, int(period * sr / hop))
        change = np.zeros(4)
        for j in range(4):
            vals = []
            for f in fr[j::4]:
                if f - span >= 0 and f + span <= chroma.shape[1]:
                    a, b = chroma[:, f - span:f].mean(1), chroma[:, f:f + span].mean(1)
                    vals.append(1 - float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9)))
            change[j] = float(np.mean(vals)) if vals else 0.0
        z = lambda v: (v - v.mean()) / (v.std() + 1e-9) if v.std() > 1e-6 * (abs(v.mean()) + 1e-9) else v * 0  # noqa: E731
        first = phase + int(np.argmax(z(strength) + z(change))) * period
        bar = 4 * period
        offset = first - np.floor((first + 0.02) / bar) * bar  # the earliest bar start (a hair early is 0)
        offset = max(0.0, offset)
    else:
        bpm = bpm or 120.0
        offset = 0.0
    if not 40 <= bpm <= 220:
        bpm = 120.0
    chroma = librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=2048)
    key = estimate_key(chroma.mean(axis=1))
    return {"bpm": round(float(bpm), 2), "offset": round(float(offset), 4),
            "key": {"tonic": key["tonic"], "mode": key["mode"], "label": key["label"]}}


# --------------------------------------------------------------- sessions
def _new(name: str, x: np.ndarray, bpm_hint: float | None = None, source: dict | None = None) -> dict:
    if len(x) > MAX_SECONDS * audio_io.SR:
        raise UserError(f"Beats up to {MAX_SECONDS // 60} minutes can be edited.")
    eid = uuid.uuid4().hex[:12]
    p = sdir(eid)
    p.mkdir(parents=True, exist_ok=True)
    audio_io.encode_audio(x, p / "beat.flac", "flac", bits=16)
    store.save_json(p / "beat.json", audio_io.peaks(x, 2400))
    g = find_grid(x, bpm_hint)
    d = {"id": eid, "name": (name or "Untitled").strip()[:120], "created": time.time(), "source": source or {},
         "duration": round(len(x) / audio_io.SR, 3), "bpm": g["bpm"], "offset": g["offset"],
         "detected": g, "beats_per_bar": 4, "key": g["key"], "beat_gain": 1.0, "tracks": [],
         "cuts": [], "mixed": None}
    _save(d)
    return d


def from_upload(filename: str, tmp: Path) -> dict:
    if tmp.stat().st_size > MAX_UPLOAD_MB * 1024 * 1024:
        raise UserError(f"{filename}: larger than {MAX_UPLOAD_MB} MB.")
    try:
        x = audio_io.decode(tmp)
    except audio_io.AudioError as e:
        raise UserError(f"{filename}: {e}") from e
    return _new(Path(filename).stem, x, source={"kind": "upload", "filename": filename})


def from_beat(bid: str, vid: str) -> dict:
    from . import beats
    d = beats.load(bid)
    v = next((v for v in d["versions"] if v["id"] == vid), None)
    if v is None:
        raise KeyError(vid)
    x = audio_io.decode(beats.version_file(bid, vid, "beat.flac"))
    return _new(f"{d['name']} v{v.get('number', 1)}", x, v.get("bpm"),
                source={"kind": "beat", "beat_id": bid, "version_id": vid})


def _num(v, lo, hi, default):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return default if f != f else min(hi, max(lo, f))


def _clean_tracks(tracks) -> list[dict]:
    """The tracks as the browser sent them, kept to sane sizes (the browser owns their meaning)."""
    if not isinstance(tracks, list):
        raise UserError("Tracks must be a list.")
    if len(tracks) > MAX_TRACKS:
        raise UserError(f"Up to {MAX_TRACKS} tracks.")
    out, total = [], 0
    for t in tracks:
        if not isinstance(t, dict):
            continue
        notes = []
        for n in t.get("notes") or []:
            if not isinstance(n, dict):
                continue
            notes.append({"id": str(n.get("id", ""))[:24], "t": _num(n.get("t"), 0, 100000, 0),
                          "d": _num(n.get("d"), 1 / 64, 4096, 1), "p": int(_num(n.get("p"), 0, 127, 60)),
                          "v": _num(n.get("v"), 0.05, 1, 0.8)})
        total += len(notes)
        if total > MAX_NOTES:
            raise UserError(f"Up to {MAX_NOTES} notes in a session.")
        tt = {k: v for k, v in t.items() if k != "notes"}
        tt["notes"] = notes
        out.append(tt)
    return out


def clean_cuts(cuts) -> list[list[float]]:
    """The stretches of the beat that are left out ([from, to) in beats from bar 1), sorted and merged."""
    if not isinstance(cuts, list):
        raise UserError("Cuts must be a list.")
    out = []
    for c in cuts[:400]:
        if not isinstance(c, (list, tuple)) or len(c) != 2:
            continue
        a, b = _num(c[0], -64, 100000, None), _num(c[1], -64, 100000, None)
        if a is None or b is None or b - a < 1 / 64:
            continue
        out.append([round(a, 4), round(b, 4)])
    out.sort()
    merged: list[list[float]] = []
    for a, b in out:
        if merged and a <= merged[-1][1] + 1e-6:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return merged


def patch(eid: str, body: dict) -> dict:
    with store.lock("editor-" + eid):
        d = load(eid)
        if "name" in body and str(body["name"]).strip():
            d["name"] = str(body["name"]).strip()[:120]
        if "bpm" in body:
            d["bpm"] = round(_num(body["bpm"], 40, 220, d["bpm"]), 3)
        if "offset" in body:
            d["offset"] = round(_num(body["offset"], -4, 60, d["offset"]), 4)
        if "beats_per_bar" in body:
            d["beats_per_bar"] = int(_num(body["beats_per_bar"], 2, 7, 4))
        if "beat_gain" in body:
            d["beat_gain"] = round(_num(body["beat_gain"], 0, 2, 1), 3)
        if "key" in body and isinstance(body["key"], dict):
            k = body["key"]
            tonic = None if k.get("tonic") is None else int(_num(k.get("tonic"), 0, 11, 0))
            mode = k.get("mode") if k.get("mode") in ("major", "minor") else None
            d["key"] = {"tonic": tonic, "mode": mode,
                        "label": f"{PITCHES[tonic]} {mode}" if tonic is not None and mode else "None"}
        if "tracks" in body:
            d["tracks"] = _clean_tracks(body["tracks"])
        if "cuts" in body:
            d["cuts"] = clean_cuts(body["cuts"])
        if "samples" in body and isinstance(body["samples"], list):
            changes = {str(x.get("id")): x for x in body["samples"] if isinstance(x, dict)}
            for smp in d.get("samples", []):
                c = changes.get(smp["id"])
                if not c:
                    continue
                if str(c.get("name", "")).strip():
                    smp["name"] = str(c["name"]).strip()[:60]
                if "root" in c:
                    smp["root"] = int(_num(c["root"], 0, 127, smp["root"]))
        if "settings" in body and isinstance(body["settings"], dict):
            d["settings"] = {k: v for k, v in body["settings"].items() if isinstance(k, str)}
        _save(d)
        return d


def list_sessions() -> list[dict]:
    out = []
    if root().exists():
        for p in root().iterdir():
            d = store.read_json(p / "session.json")
            if d:
                out.append({"id": d["id"], "name": d["name"], "created": d["created"], "updated": d.get("updated"),
                            "duration": d["duration"], "bpm": d["bpm"], "key": d["key"],
                            "tracks": len(d["tracks"]), "notes": sum(len(t["notes"]) for t in d["tracks"]),
                            "mixed": d.get("mixed")})
    out.sort(key=lambda x: -(x.get("updated") or 0))
    return out


def delete(eid: str) -> None:
    shutil.rmtree(sdir(eid), ignore_errors=True)


def duplicate(eid: str) -> dict:
    d = load(eid)
    nid = uuid.uuid4().hex[:12]
    shutil.copytree(sdir(eid), sdir(nid), ignore=shutil.ignore_patterns("mix.*", "exports"))
    d.update(id=nid, name=(d["name"] + " (copy)")[:120], created=time.time(), mixed=None)
    _save(d)
    return d


# ------------------------------------------------------------------- mix
def save_mix(eid: str, tmp: Path) -> dict:
    """The finished mix the browser rendered (WAV): kept as FLAC and MP3."""
    load(eid)
    p = sdir(eid)
    try:
        x = audio_io.decode(tmp)
    except audio_io.AudioError as e:
        raise UserError(f"The mix could not be read: {e}") from e
    peak = float(np.abs(x).max()) if len(x) else 0.0
    note = None
    if peak > 0.999:  # never clip: the whole mix down a little instead
        x = x * (0.999 / peak)
        note = f"Turned down {20 * np.log10(peak / 0.999):.1f} dB so nothing clips."
    audio_io.encode_audio(x, p / "mix.flac", "flac")
    audio_io.encode_mp3(x, p / "mix.mp3", "320k")
    shutil.rmtree(p / "exports", ignore_errors=True)
    with store.lock("editor-" + eid):
        d = load(eid)
        d["mixed"] = {"at": time.time(), "duration": round(len(x) / audio_io.SR, 2), "note": note}
        _save(d)
    return d


# ------------------------------------------------------------------- parts
def find_parts(eid: str, bpm: float, offset: float, beats_per_bar: int = 4) -> list[dict]:
    """The beat's parts (intro, verse, hook...) on bar lines: where the sound changes for a while.

    Each bar gets a fingerprint (timbre, harmony, loudness, how busy it is); a part ends where the
    bars before stop looking like the bars after (checkerboard novelty over the bars). Parts are at
    least 4 bars and start on a 4-bar phrase when one is close. Parts that sound alike share a letter
    (A, B, A again...)."""
    import librosa
    x = audio_io.decode(sdir(eid) / "beat.flac")
    sr, hop = 22050, 512
    y = librosa.resample(audio_io.to_mono(x), orig_sr=audio_io.SR, target_sr=sr)
    dur = len(y) / sr
    spb = 60.0 / bpm
    bar = spb * beats_per_bar
    b0 = -int(np.ceil(offset / bar - 1e-6))  # a pickup before bar 1 counts as bar(s) of its own
    nb = int(np.ceil((dur - offset) / bar - 1e-6))
    bars = list(range(b0, nb))
    if len(bars) < 2:
        return [{"a": float(b0 * beats_per_bar), "b": float(nb * beats_per_bar), "label": "A"}]
    S = np.abs(librosa.stft(y, n_fft=2048, hop_length=hop)) ** 2
    mel = librosa.feature.melspectrogram(S=S, sr=sr, n_mels=64)
    mf = librosa.feature.mfcc(S=librosa.power_to_db(mel), n_mfcc=14)[1:]
    ch = librosa.feature.chroma_stft(S=S, sr=sr)
    rms = librosa.power_to_db(mel.sum(0) + 1e-10)
    ons = librosa.onset.onset_strength(S=librosa.power_to_db(mel), sr=sr)
    n = min(mf.shape[1], ch.shape[1], len(rms), len(ons))
    feats = []
    for k in bars:
        fa = int(max(0.0, offset + k * bar) * sr / hop)
        fb = int(min(dur, offset + (k + 1) * bar) * sr / hop)
        fa, fb = min(fa, n - 1), max(min(fb, n), min(fa, n - 1) + 1)
        c = ch[:, fa:fb].mean(1)
        feats.append(np.r_[mf[:, fa:fb].mean(1), 3 * c / (np.linalg.norm(c) + 1e-9),
                           rms[fa:fb].mean(), ons[fa:fb].mean()])
    F = np.array(feats)
    # robust scaling: a silent pickup or tail bar would otherwise squash every other difference
    med = np.median(F, 0)
    mad = 1.4826 * np.median(np.abs(F - med), 0)
    F = np.clip((F - med) / (np.maximum(mad, 0.1 * F.std(0)) + 1e-6), -4, 4)
    # a new part nearly always changes how loud and how busy the beat is, right on its first bar;
    # the chords can stay the same for a bar or two
    F[:, -2:] *= 3.0
    F /= np.linalg.norm(F, axis=1, keepdims=True) + 1e-9
    ssm = F @ F.T
    nbar = len(bars)
    L = 4 if nbar >= 16 else 2
    pad = np.pad(ssm, L, mode="edge")
    K = np.ones((2 * L, 2 * L))
    K[:L, L:] = K[L:, :L] = -1
    nov = np.array([(pad[i:i + 2 * L, i:i + 2 * L] * K).sum() for i in range(nbar)])
    nov = np.maximum(nov, 0) / (nov.max() + 1e-9)
    # phrase starts (every 4 bars from bar 1) are where parts usually change
    bonus = np.array([0.15 if (k % 4 == 0) else 0.0 for k in bars])
    score = nov + bonus * (nov > 0.2)
    cuts: list[int] = []
    for i in np.argsort(-score):
        if score[i] < 0.35 or i < 4 or i > nbar - 4:
            continue
        if all(abs(i - c) >= 4 for c in cuts):
            cuts.append(int(i))
    edges = [0, *sorted(cuts), nbar]
    parts = []
    for i, j in zip(edges[:-1], edges[1:]):
        parts.append({"i": i, "j": j, "v": F[i:j].mean(0)})
    loud, busy = np.array(feats)[:, -2], np.array(feats)[:, -1]
    for pt in parts:
        pt["db"] = float(np.median(loud[pt["i"]:pt["j"]]))
        pt["busy"] = float(np.median(busy[pt["i"]:pt["j"]]))
    labels: list[str] = []
    for k, pt in enumerate(parts):
        for q in range(k):
            a, b = pt["v"], parts[q]["v"]
            if float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9)) > 0.85:
                labels.append(labels[q])
                break
        else:
            labels.append(chr(ord("A") + len(set(labels))) if len(set(labels)) < 26 else "?")
    # a quieter or sparser first / last part is the intro / outro
    if len(parts) >= 3:
        db = float(np.median([pt["db"] for pt in parts]))
        bz = float(np.median([pt["busy"] for pt in parts]))
        calm = lambda pt: pt["db"] < db - 2 or pt["busy"] < 0.6 * bz  # noqa: E731
        if calm(parts[0]):
            labels[0] = "Intro"
        if calm(parts[-1]):
            labels[-1] = "Outro"
    # letters in order of first appearance, after the intro / outro
    rename: dict[str, str] = {}
    for k, lab in enumerate(labels):
        if lab in ("Intro", "Outro"):
            continue
        if lab not in rename:
            rename[lab] = chr(ord("A") + len(rename)) if len(rename) < 26 else "?"
        labels[k] = rename[lab]
    return [{"a": float(bars[pt["i"]] * beats_per_bar), "b": float((bars[pt["j"] - 1] + 1) * beats_per_bar),
             "label": lab} for pt, lab in zip(parts, labels)]


def find_harmony(eid: str, bpm: float, offset: float, beats_per_bar: int = 4, key: dict | None = None) -> dict:
    """The chord of every bar plus how loud and busy each bar is, for parts written to fit the song.

    Chords: the bar's pitch content (harmonic part only, so drums don't smear it) matched against the 24
    major and minor triads, with the bass note voting for the root and chords in the song's key preferred;
    a smoothing pass (Viterbi) keeps chords from flickering between bars. Bars with almost no pitched
    sound get no chord."""
    import librosa
    x = audio_io.decode(sdir(eid) / "beat.flac")
    sr, hop = 22050, 512
    y = librosa.resample(audio_io.to_mono(x), orig_sr=audio_io.SR, target_sr=sr)
    dur = len(y) / sr
    bar = 60.0 / bpm * beats_per_bar
    b0 = -int(np.ceil(offset / bar - 1e-6))
    nb = int(np.ceil((dur - offset) / bar - 1e-6))
    S = np.abs(librosa.stft(y, n_fft=4096, hop_length=hop))
    H, _ = librosa.decompose.hpss(S, kernel_size=31)
    freqs = librosa.fft_frequencies(sr=sr, n_fft=4096)
    ch = librosa.feature.chroma_stft(S=H ** 2, sr=sr, n_fft=4096, tuning=0.0)
    low = (freqs >= 35) & (freqs < 260)
    midi = np.round(librosa.hz_to_midi(np.maximum(freqs[low], 1))).astype(int) % 12
    bass_frames = np.zeros((12, H.shape[1]))
    for pc in range(12):
        bass_frames[pc] = (H[low][midi == pc] ** 2).sum(0)
    mel = librosa.feature.melspectrogram(S=S ** 2, sr=sr, n_mels=64)
    loud = librosa.power_to_db(mel.sum(0) + 1e-10)
    ons = librosa.onset.onset_strength(S=librosa.power_to_db(mel), sr=sr)
    harm_e = (H ** 2).sum(0)
    n = min(ch.shape[1], len(loud), len(ons))
    tonic = (key or {}).get("tonic")
    mode = (key or {}).get("mode")
    if tonic is not None:
        steps = [0, 2, 3, 5, 7, 8, 10] if mode == "minor" else [0, 2, 4, 5, 7, 9, 11]
        scale = {(tonic + s_) % 12 for s_ in steps}
    else:
        scale = None
    cands = [(r, q) for r in range(12) for q in ("maj", "min")]
    T = np.zeros((24, 12))
    for i, (r, q) in enumerate(cands):
        T[i, r], T[i, (r + (3 if q == "min" else 4)) % 12], T[i, (r + 7) % 12] = 1.0, 0.8, 0.8
    T /= np.linalg.norm(T, axis=1, keepdims=True)
    prior = np.zeros(24)
    if scale:
        for i, (r, q) in enumerate(cands):
            tones = {r, (r + (3 if q == "min" else 4)) % 12, (r + 7) % 12}
            prior[i] = 0.08 if tones <= scale else -0.05
    rows, obs, energy, busy, voiced = [], [], [], [], []
    for k in range(b0, nb):
        fa = int(max(0.0, offset + k * bar) * sr / hop)
        fb = int(min(dur, offset + (k + 1) * bar) * sr / hop)
        fa, fb = min(fa, n - 1), max(min(fb, n), min(fa, n - 1) + 1)
        c = ch[:, fa:fb].mean(1)
        c = c / (np.linalg.norm(c) + 1e-9)
        bs = bass_frames[:, fa:fb].sum(1)
        bs = bs / (bs.max() + 1e-12)
        o = T @ c + prior + 0.12 * np.array([bs[r] for r, _ in cands])
        obs.append(o)
        energy.append(float(loud[fa:fb].mean()))
        busy.append(float(ons[fa:fb].mean()))
        voiced.append(float(harm_e[fa:fb].mean()))
        rows.append(k)
    O = np.array(obs)
    # Viterbi: staying on a chord is free, changing costs a little
    stay = 0.06
    score = O[0].copy()
    back = np.zeros(O.shape, dtype=int)
    for t in range(1, len(O)):
        best_prev = int(np.argmax(score))
        move = score[best_prev] - stay
        back[t] = np.where(score >= move, np.arange(24), best_prev)
        score = np.maximum(score, move) + O[t]
    path = [int(np.argmax(score))]
    for t in range(len(O) - 1, 0, -1):
        path.append(int(back[t][path[-1]]))
    path.reverse()
    v = np.array(voiced)
    quiet = v < 0.05 * (np.percentile(v, 90) + 1e-12)
    def norm(a):
        a = np.array(a)
        lo, hi = np.percentile(a, 10), np.percentile(a, 90)
        return np.clip((a - lo) / (hi - lo + 1e-9), 0, 1)
    en, bz = norm(energy), norm(busy)
    out = []
    for i, k in enumerate(rows):
        r, q = cands[path[i]]
        out.append({"bar": k, "root": None if quiet[i] else r, "minor": q == "min",
                    "energy": round(float(en[i]), 3), "busy": round(float(bz[i]), 3)})
    return {"bars": out, "beats_per_bar": beats_per_bar}


# --------------------------------------------------------------- your own sounds
def _trim(x: np.ndarray) -> np.ndarray:
    """Cuts the silence before and after the sound, and levels it to just under full scale."""
    m = np.abs(audio_io.to_mono(x)) if x.ndim == 2 else np.abs(x)
    peak = float(m.max()) if len(m) else 0.0
    if peak < 1e-4:
        raise UserError("That sound is silent.")
    loud = np.flatnonzero(m > peak * 10 ** (-45 / 20))
    sr = audio_io.SR
    a = max(0, int(loud[0]) - int(0.004 * sr))
    b = min(len(m), int(loud[-1]) + int(0.06 * sr))
    y = x[a:b][: MAX_SAMPLE_SECONDS * sr].astype(np.float32)
    fade = min(len(y), int(0.01 * sr))  # no click where it was cut
    if fade:
        y[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)[:, None] if y.ndim == 2 else np.linspace(1, 0, fade, dtype=np.float32)
    return y * (0.89 / peak)


def sample_pitch(y: np.ndarray) -> tuple[int, bool]:
    """The note a sound rings at (MIDI), and whether it has a clear pitch at all (a tap on a glass does; a
    clap does not). Unpitched sounds are treated as middle C, so C4 plays them as recorded."""
    import librosa
    m = audio_io.to_mono(y) if y.ndim == 2 else y
    seg = m[: int(1.5 * audio_io.SR)]
    if len(seg) < 2048:
        seg = np.pad(seg, (0, 2048 - len(seg)))
    f0, voiced, prob = librosa.pyin(seg, fmin=40, fmax=2100, sr=audio_io.SR, frame_length=2048, hop_length=256)
    ok = voiced & (prob > 0.5)
    if ok.sum() >= 3 and ok.mean() > 0.25:
        return int(round(float(np.median(librosa.hz_to_midi(f0[ok]))))), True
    # short rings (cups, bells): the strongest spectral peak of the start, if it stands well out
    spec = np.abs(np.fft.rfft(seg[: 8192] * np.hanning(min(8192, len(seg)))))
    freqs = np.fft.rfftfreq(min(8192, len(seg)), 1 / audio_io.SR)
    band = (freqs > 60) & (freqs < 5000)
    if band.any():
        k = int(np.argmax(np.where(band, spec, 0)))
        if spec[k] > 12 * np.median(spec[band]):
            return int(round(float(librosa.hz_to_midi(freqs[k])))), True
    return 60, False


def add_sample(eid: str, filename: str, tmp: Path) -> dict:
    load(eid)
    if tmp.stat().st_size > 60 * 1024 * 1024:
        raise UserError("Sounds up to 60 MB.")
    try:
        x = audio_io.decode(tmp, min_seconds=0.02)
    except audio_io.AudioError as e:
        raise UserError(f"{filename}: {e}") from e
    y = _trim(x)
    root, pitched = sample_pitch(y)
    sid = uuid.uuid4().hex[:10]
    audio_io.encode_audio(y, sdir(eid) / "samples" / f"{sid}.flac", "flac", bits=16)
    with store.lock("editor-" + eid):
        d = load(eid)
        smp = d.setdefault("samples", [])
        if len(smp) >= MAX_SAMPLES:
            (sdir(eid) / "samples" / f"{sid}.flac").unlink(missing_ok=True)
            raise UserError(f"Up to {MAX_SAMPLES} sounds per session.")
        name = re.sub(r"\s+", " ", Path(filename).stem).strip()[:60] or "Sound"
        smp.append({"id": sid, "n": max([s["n"] for s in smp], default=-1) + 1, "name": name,
                    "duration": round(len(y) / audio_io.SR, 3), "root": root, "pitched": pitched})
        _save(d)
        return d


def remove_sample(eid: str, sid: str) -> dict:
    with store.lock("editor-" + eid):
        d = load(eid)
        d["samples"] = [s for s in d.get("samples", []) if s["id"] != sid]
        _save(d)
    if re.fullmatch(r"[0-9a-f]{10}", sid):
        (sdir(eid) / "samples" / f"{sid}.flac").unlink(missing_ok=True)
    return d


def sample_file(eid: str, sid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{10}", sid):
        raise KeyError(sid)
    f = sdir(eid) / "samples" / f"{sid}.flac"
    if not f.exists():
        raise KeyError(sid)
    return f


def file(eid: str, name: str) -> Path:
    if name not in ("beat.flac", "beat.json", "mix.mp3"):
        raise KeyError(name)
    f = sdir(eid) / name
    if not f.exists():
        raise KeyError(name)
    return f


def export(eid: str, fmt: str) -> tuple[Path, str]:
    d = load(eid)
    p = sdir(eid)
    if not (p / "mix.flac").exists():
        raise KeyError("mix")
    safe = re.sub(r'[\\/:*?"<>|]+', "_", d["name"]).strip() or "Edit"
    if fmt == "mp3":
        return p / "mix.mp3", f"{safe} (Edit).mp3"
    if fmt == "flac":
        return p / "mix.flac", f"{safe} (Edit).flac"
    out = p / "exports" / "mix.wav"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        audio_io.encode_audio(audio_io.decode(p / "mix.flac"), out, "wav")
    return out, f"{safe} (Edit).wav"
