"""Distribution: album lengths under the release rules, bar-aligned cuts, flow order, files and the upload kit."""
import io
import json
import subprocess
import time
import zipfile

import numpy as np
import pytest

import make_test_beats as mtb
from composer import album, audio_io, beats, dsp

SONGS = [("house", 300, 1, 0), ("boombap", 240, 2, -2), ("trap", 420, 3, 5), ("house", 200, 4, 2),
         ("boombap", 360, 5, 3)]


@pytest.fixture(scope="module")
def analysed():
    out = {}
    for i, (kind, sec, seed, shift) in enumerate(SONGS):
        x, bpm = mtb.song(kind, sec, seed, shift)
        out[f"t{i}"] = (x, bpm, album.analyse_audio(x, bpm))
    return out


def test_cuts_land_on_bar_lines_and_keep_the_real_ending(analysed):
    x, bpm, a = analysed["t0"]  # house, bars start at 0
    bar = 4 * 60 / bpm
    assert abs(a["tempo"] - bpm) < 0.5
    edits = [o for o in album.options(a) if o["kind"] == "edit"]
    assert len(edits) > 8
    for o in edits:
        for t in o["cut"]:
            assert min(t % bar, bar - t % bar) < 0.06, (t, bar)
        assert 16 <= o["cut"][0] and o["cut"][1] <= a["end"] - 16  # intro and outro stay
    best = max(edits, key=lambda o: o["score"])
    assert (best["cut"][1] - best["cut"][0]) / bar % 4 < 0.1  # whole phrases come out
    y = album.render_track(x, a, best)
    assert abs(len(y) / audio_io.SR - (a["end"] - a["start"] - (best["cut"][1] - best["cut"][0]) + album.TAIL)) < 0.02
    assert abs(dsp.loudness(y) - album.TARGET_LUFS) < 0.3
    assert np.abs(y).max() <= 10 ** (-0.9 / 20)
    # the outro survives the edit: the seconds before the ending (winding down / ringing out if the
    # song stopped abruptly) match the original's
    SR, n = audio_io.SR, int(3 * audio_io.SR)
    stop = album.ending_point(a, best, len(y) / SR)
    upto = (stop - album.WIND_BARS * bar) if stop is not None else len(y) / SR - album.TAIL - 2
    src_t = upto + a["start"] + (best["cut"][1] - best["cut"][0])
    ref = x[int(src_t * SR) - n: int(src_t * SR), 0]
    got = y[int(upto * SR) - n: int(upto * SR), 0]
    assert np.corrcoef(ref, got)[0, 1] > 0.99


def test_lengths_follow_the_rules(analysed):
    opts = {t: album.options(a) for t, (_, _, a) in analysed.items()}
    for seed in range(4):
        sel = album.choose_lengths(opts, "t1", seed)
        lens = {t: o["length"] for t, o in sel.items()}
        assert album._check(lens, "t1") == [], lens
        vals = sorted(lens.values())
        assert 160 <= vals[0] and vals[-1] <= 420 and sum(v >= 415 for v in vals) <= 1
        assert min(b - a for a, b in zip(vals, vals[1:])) >= 3
        assert lens["t1"] == vals[-1]  # the favourite gets the longest slot
    assert len({tuple(sorted(album.choose_lengths(opts, None, s)[t]["length"] for t in opts)) for s in range(6)}) > 1


@pytest.mark.parametrize("lens,fav,problem", [
    ({"a": 421, "b": 250}, None, "longer than 7:00"),
    ({"a": 159, "b": 250}, None, "shorter than 2:40"),
    ({"a": 418, "b": 416, "c": 250}, None, "6:55 or longer"),
    ({"a": 250, "b": 251, "c": 300}, None, "every length should be different"),
    ({"a": 200, "b": 250, "c": 300}, "a", "favourite"),
])
def test_rule_check_catches(lens, fav, problem):
    assert any(problem in p for p in album._check(lens, fav))


def test_kept_as_is_tracks_are_outside_the_length_rules(analysed):
    # songs kept as they are may be any length; only the trimmed ones follow 2:40-7:00 and one-at-7:00
    assert album._check({"a": 130, "b": 450, "c": 300}, None, {"a", "b"}) == []
    assert album._check({"a": 450, "b": 418, "c": 417}, None, {"a"})  # two trimmed ones at 7:00
    assert album._check({"a": 300, "b": 300}, None, {"a", "b"}) == []  # both yours: your call
    assert album._check({"a": 300, "b": 301}, None, {"a"})  # a trimmed one still has to differ
    opts = {t: album.options(a) for t, (_, _, a) in analysed.items()}
    opts["song"] = [album.asis_option({"start": 0.0, "end": 130.0})]
    opts["long"] = [album.asis_option({"start": 0.0, "end": 455.0})]
    fixed = {"song", "long"}
    for seed in range(3):
        sel = album.choose_lengths(opts, "t1", seed, fixed=fixed)
        lens = {t: o["length"] for t, o in sel.items()}
        assert sel["song"]["kind"] == "asis" and lens["song"] == 130 and lens["long"] == 455
        assert album._check(lens, "t1", fixed) == [], lens
        assert all(abs(lens[t] - lens[f]) >= 3 for t in lens for f in fixed if t != f)


def test_order_puts_the_favourite_early_and_flows(analysed):
    an = {t: a for t, (_, _, a) in analysed.items()}
    order = album.order_tracks(list(an), an, "t3")
    assert sorted(order) == sorted(an) and order.index("t3") <= 2
    assert album.order_tracks(list(an), an, "t0").index("t0") <= 2
    s, text = album.transition(an["t0"], an["t3"])
    assert 0 <= s <= 1 and "BPM" in text


def _beat_with_versions(name, songs, tmp):
    b = beats.create(name)
    for i, (kind, sec, seed, shift) in enumerate(songs):
        x, bpm = mtb.song(kind, sec, seed, shift)
        dl = tmp / f"{b['id']}_{i}"
        dl.mkdir()
        audio_io.encode_audio(x, dl / "v.flac", "flac")
        beats._import_versions(b["id"], {"job_id": f"j{i}", "caption": "c", "bpm": bpm},
                               {"beats": [{"file": "v.flac", "bpm": bpm}]}, dl)
    return beats.load(b["id"])


def _wait(c, aid, kind, timeout=240):
    t = time.time()
    while time.time() - t < timeout:
        d = c.get(f"/api/albums/{aid}").json()
        j = d.get("job") or {}
        if j.get("type") == kind and j.get("status") in ("done", "error"):
            assert j["status"] == "done", j
            return d
        time.sleep(0.1)
    raise AssertionError(f"{kind} did not finish")


def test_album_flow_to_upload_kit(data_dir, tmp_path):
    from fastapi.testclient import TestClient
    from composer.api import app
    c = TestClient(app)
    b1 = _beat_with_versions("Night Drive", SONGS[:3], tmp_path)
    b2 = _beat_with_versions("Sunrise", SONGS[3:], tmp_path)
    src = c.get("/api/albums/sources").json()
    assert {s["name"] for s in src} == {"Night Drive", "Sunrise"} and len(src[0]["versions"]) >= 2

    aid = c.post("/api/albums", json={"title": "First Light"}).json()["id"]
    items = [{"bid": b["id"], "vid": v["id"]} for b in (b1, b2) for v in b["versions"]]
    d = c.post(f"/api/albums/{aid}/tracks", json={"items": items + items[:1]}).json()
    assert len(d["tracks"]) == 5 and d["release_type"] == "EP"
    fav = d["tracks"][3]["id"]
    titles = {t["id"]: f"Track {i}" for i, t in enumerate(d["tracks"])}
    titles[d["tracks"][0]["id"]] = "Night Drive (feat. Someone)"
    c.patch(f"/api/albums/{aid}", json={"favorite": fav, "titles": titles,
                                       "details": {"artist": "Nino Beats", "real_name": "N. Example"}})
    assert c.post(f"/api/albums/{aid}/render").status_code == 400  # plan first

    c.post(f"/api/albums/{aid}/plan", json={"seed": 3})
    d = _wait(c, aid, "plan")
    plan = d["plan"]
    assert plan["problems"] == [] and sorted(plan["order"]) == sorted(t["id"] for t in d["tracks"])
    assert [t["id"] for t in d["tracks"]] == plan["order"] and plan["order"].index(fav) <= 2
    lens = {t: p["choice"]["length"] for t, p in plan["tracks"].items()}
    assert lens[fav] == max(lens.values()) and len(plan["flow"]) == 4
    checks = {x["text"].split(" (")[0]: x for x in d["checks"]}
    assert not next(v for k, v in checks.items() if k.startswith("Titles don't use"))["ok"]

    # picking a length that breaks a rule shows the problem and blocks making the files
    bad = next({t: o["length"]} for t in lens for o in plan["tracks"][t]["options"]
               if album._check(dict(lens, **{t: o["length"]}), fav))
    d = c.patch(f"/api/albums/{aid}", json={"length": bad}).json()
    assert d["plan"]["problems"] == album._check(dict(lens, **bad), fav) != []
    assert c.post(f"/api/albums/{aid}/render").status_code == 400
    t = next(iter(bad))
    c.patch(f"/api/albums/{aid}", json={"length": {t: lens[t]}})

    titles = {k: ("Night Drive" if "feat." in v else v) for k, v in titles.items()}
    c.patch(f"/api/albums/{aid}", json={"titles": {k: v for k, v in titles.items()}})
    c.post(f"/api/albums/{aid}/render")
    d = _wait(c, aid, "render")
    files = d["rendered"]["files"]
    for f, t in zip(files, d["tracks"]):
        assert abs(f["length"] - plan["tracks"][t["id"]]["choice"]["length"]) < 0.6
        assert abs(f["lufs"] - album.TARGET_LUFS) < 0.5
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=sample_rate,channels,sample_fmt,"
                        "bits_per_raw_sample:format_tags=title,artist,album,track", "-of", "json",
                        str(album.render_file(aid, "01", "flac"))], capture_output=True, text=True).stdout
    info = json.loads(p)
    st = info["streams"][0]
    assert st["sample_rate"] == "44100" and st["channels"] == 2 and st["sample_fmt"] == "s16"
    tags = {k.lower(): v for k, v in info["format"]["tags"].items()}
    assert tags["artist"] == "Nino Beats" and tags["album"] == "First Light" and tags["track"] == "1/5"
    assert c.get(f"/api/albums/{aid}/files/01.mp3").status_code == 200

    # cover: a small, non-square picture becomes 3000 x 3000 with a warning
    img = tmp_path / "c.png"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue:s=1200x900",
                    "-frames:v", "1", str(img)], check=True)
    with open(img, "rb") as f:
        d = c.post(f"/api/albums/{aid}/cover", files={"file": ("c.png", f, "image/png")}).json()
    wh = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0",
                         str(album.album_dir(aid) / "cover.jpg")], capture_output=True, text=True).stdout.strip()
    assert wh == "3000,3000"
    levels = {x["text"].split(" (")[0]: x["level"] for x in d["checks"]}
    assert levels["Cover art, 3000 × 3000"] == "ok" and levels["Cover made from a big enough picture"] == "warn"
    assert all(x["ok"] or x["level"] == "warn" for x in d["checks"]), [x for x in d["checks"] if not x["ok"]]

    info = c.get(f"/api/albums/{aid}/release-info.txt").text
    assert "Primary artist: Nino Beats" in info and "Release type: EP" in info and "ACE-Step" in info
    z = zipfile.ZipFile(io.BytesIO(c.get(f"/api/albums/{aid}/kit.zip").content))
    names = sorted(z.namelist())
    first = d["tracks"][0]["title"]
    assert names[0] == f"Nino Beats - First Light/01 - {first}.flac" and len(names) == 7
    assert "Nino Beats - First Light/cover.jpg" in names and "Nino Beats - First Light/Release info.txt" in names

    # reordering by hand keeps the lengths and asks for the files to be made again
    new = list(reversed(d["plan"]["order"]))
    d = c.patch(f"/api/albums/{aid}", json={"order": new}).json()
    assert [t["id"] for t in d["tracks"]] == new and d["rendered"] is None and d["plan"]["problems"] == []
    assert c.delete(f"/api/albums/{aid}").json()["ok"]


def _tail_db(y, sec=4.0):
    t = y[-int(sec * audio_io.SR):].mean(axis=1)
    w = int(0.1 * audio_io.SR)
    return 20 * np.log10(np.sqrt((t[: len(t) // w * w].reshape(-1, w) ** 2).mean(axis=1)) + 1e-9)


@pytest.mark.parametrize("case", ["early", "abrupt"])
def test_endings_wind_down_and_ring_out(case):
    x, bpm = mtb.song("trap", 240, 3)
    if case == "abrupt":
        x = x[: int(200.3 * audio_io.SR)]  # the source stops dead in the middle of a bar
    a = album.analyse_audio(x, bpm)
    kinds = [o for o in album.options(a) if o["kind"] == ("fade" if case == "early" else "full")]
    o = kinds[len(kinds) // 2]
    assert case == "early" or (a["abrupt_end"] and "ring-out" in o["why"])
    y = album.render_track(x, a, o)
    assert abs(len(y) / audio_io.SR - o["length"]) < 0.6
    stop = album.ending_point(a, o, len(y) / audio_io.SR)
    bar = 4 * 60 / bpm
    assert min(abs(stop - b) for b in album._bar_positions(a, o)) < 0.01  # it stops on a bar line
    assert len(y) / audio_io.SR - stop >= album.RING_MIN  # and rings for at least 2.5 s
    db = _tail_db(y)
    loud = db > -60
    steps = np.diff(db)[loud[1:]]
    assert steps.min() > -8, np.round(db)  # no sudden drop anywhere in the ending
    assert db[-1] < -80 and np.abs(y[-50:]).max() < 1e-4  # it reaches silence by the last sample
    assert db[:10].mean() - db[-15:-5].mean() > 20  # and really fades: no hard stop, no endless tail
    assert bar > 0
