"""End-to-end pipeline runs with fixtures, a fake voice and no network."""
import json

import pytest

from src import main as m

from .conftest import FIX, FRESH_NOW, ToneTTS


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path / "out"))
    monkeypatch.setenv("LEDGER_PATH", str(tmp_path / "episodes.json"))
    for k in ("PUBLISH_YOUTUBE", "GEMINI_API_KEY", "YOUTUBE_REFRESH_TOKEN", "TTS_PROVIDER"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr("src.data.validation.now_utc", lambda: FRESH_NOW)
    monkeypatch.setattr("src.audio.narration.make_provider", lambda name, s, u=None: ToneTTS(wps=3))
    return tmp_path


def run(*extra):
    return m.main(["run", "--date", "2026-11-15", "--data-dir", str(FIX), "--video-seconds", "2", *extra])


def test_full_run_then_no_duplicate(env):
    assert run() == 0
    out = env / "out" / "market-brief-daily-2026-11-15"
    for f in ("episode.json", "script.md", "timeline.json", "narration_master.wav",
              "market-brief-daily-2026-11-15.mp3", "market-brief-daily-2026-11-15.mp4",
              "market-brief-daily-2026-11-15.srt", "thumbnail.jpg", "cover.jpg",
              "youtube_metadata.json", "podcast/episode.mp3", "podcast/UPLOAD_TO_SPOTIFY.md", "run_report.json"):
        assert (out / f).exists(), f
    rep = json.loads((out / "run_report.json").read_text())
    assert rep["status"] == "ok" and rep["youtube"]["status"].startswith("disabled")
    ledger = json.loads((env / "episodes.json").read_text())
    assert ledger["episodes"]["market-brief-daily-2026-11-15"]["status"] == "produced"
    # flagged (template) episode: the next trigger retries it
    (out / "run_report.json").unlink()
    assert run() == 0
    assert (out / "run_report.json").exists()
    # a clean episode is final: the next trigger does nothing
    led = json.loads((env / "episodes.json").read_text())
    led["episodes"]["market-brief-daily-2026-11-15"]["flags"] = []
    (env / "episodes.json").write_text(json.dumps(led))
    (out / "run_report.json").unlink()
    assert run() == 0
    assert not (out / "run_report.json").exists()


def test_flagged_or_partial_episode_is_never_uploaded(env, monkeypatch):
    monkeypatch.setenv("PUBLISH_YOUTUBE", "true")
    called = []
    monkeypatch.setattr("src.publishing.youtube.publish", lambda *a, **k: called.append(1))
    assert run("--force") == 3          # template script => flagged (held back -> retry exit code)
    rep = json.loads((env / "out" / "market-brief-daily-2026-11-15" / "run_report.json").read_text())
    assert rep["youtube"]["status"] == "skipped" and not called


def test_failure_reports_the_stage(env, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("disk on fire")
    monkeypatch.setattr("src.audio.narration.voice_segments", broken)
    assert run("--force") == 1
    rep = json.loads((env / "out" / "market-brief-daily-2026-11-15" / "run_report.json").read_text())
    assert rep["status"] == "failed" and rep["failed_stage"] == "narration"
    ledger = json.loads((env / "episodes.json").read_text())
    assert ledger["episodes"]["market-brief-daily-2026-11-15"]["status"] == "failed"


def test_episode_complete_requires_every_destination(settings, tmp_path):
    from src.state import Ledger
    settings.set_path("publishing.youtube.enabled", True)
    settings.set_path("publishing.spotify.enabled", True)
    led = Ledger(tmp_path / "l.json")
    led.update("e", status="published", published_to=["spotify"])
    assert not m.episode_complete(led, "e", settings)          # YouTube still missing -> retry
    led.update("e", published_to=["spotify", "youtube"])
    assert m.episode_complete(led, "e", settings)
    assert not m.episode_complete(led, "other", settings)


def test_market_brief_readiness(settings, monkeypatch):
    from datetime import date
    monkeypatch.setattr("src.util.http_get_json", lambda *a, **k: {"generated_at": "2026-12-01T05:01:10Z"})
    assert m.market_brief_ready(settings, date(2026, 11, 30))[0]        # built after Mon close
    assert not m.market_brief_ready(settings, date(2026, 12, 1))[0]     # Tue close not covered yet


def test_scheduled_run_skips_sunday(env, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    sun = datetime(2026, 11, 15, 9, 0, tzinfo=ZoneInfo("Europe/Madrid"))
    monkeypatch.setattr(m, "local_now", lambda tz: sun)
    assert m.main(["run", "--scheduled"]) == 0
    assert not (env / "episodes.json").exists()


def test_monday_skips_session_already_covered_on_saturday(env, monkeypatch):
    from datetime import date, datetime
    from zoneinfo import ZoneInfo
    (env / "episodes.json").write_text(json.dumps({"episodes": {
        "market-brief-daily-2026-11-13": {"date": "2026-11-13", "status": "published"}}}))
    mon = datetime(2026, 11, 16, 9, 0, tzinfo=ZoneInfo("Europe/Madrid"))
    monkeypatch.setattr(m, "local_now", lambda tz: mon)
    monkeypatch.setattr("src.data.market_close.latest_session", lambda *a, **k: ({}, date(2026, 11, 13)))
    assert m.main(["run", "--scheduled"]) == 0
    assert not (env / "out").exists()


def test_publish_failure_keeps_episode_produced(env, monkeypatch):
    monkeypatch.setenv("PUBLISH_YOUTUBE", "true")

    def boom(*a, **k):
        from src.publishing.youtube import YouTubeError
        raise YouTubeError("missing GitHub secret(s): YOUTUBE_REFRESH_TOKEN")
    monkeypatch.setattr("src.publishing.youtube.publish", boom)
    # full render needed for publishing; use the cheap fake voice and allow the template flag
    rc = m.main(["run", "--date", "2026-11-15", "--data-dir", str(FIX), "--force", "--allow-flagged"])
    assert rc == 1
    out = env / "out" / "market-brief-daily-2026-11-15"
    rep = json.loads((out / "run_report.json").read_text())
    assert rep["status"] == "produced_publish_failed" and rep["youtube"]["status"] == "failed"
    ledger = json.loads((env / "episodes.json").read_text())
    assert ledger["episodes"]["market-brief-daily-2026-11-15"]["status"] == "produced"


def test_quota_estimate(settings):
    from src.quota import estimate
    e = estimate(settings)
    assert e["per_month_30d"]["videos"] == 30 and 250 <= e["per_month_30d"]["narration_minutes"] <= 330
    assert any(v.startswith("OK") for v in e["verdict"])


def test_held_back_episode_exits_3_and_fallback_voice_allowed_last(env, monkeypatch):
    monkeypatch.setenv("PUBLISH_YOUTUBE", "true")
    called = []
    monkeypatch.setattr("src.publishing.youtube.publish",
                        lambda *a, **k: called.append(1) or {"status": "uploaded", "video_id": "x"})
    # the template script makes the episode flagged; a full (not partial) render is needed to publish
    rc = m.main(["run", "--date", "2026-11-15", "--data-dir", str(FIX), "--force", "--template"])
    assert rc == 3 and not called
