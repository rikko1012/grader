"""An NBA point estimate can be refreshed only by reproducing it with new data."""
import copy
import json
import sqlite3
from types import SimpleNamespace

from sports import nba_rotation, nba_rotation_recheck, snapshots
from sports.model import fwd
from sports.tests import test_fwd1214 as fx
from sports.tests.test_fwd1214 import hist, news_nba  # noqa: F401


def test_recheck_between_nba_runs(tmp_path, monkeypatch, hist, news_nba):
    monkeypatch.setenv("SPORTS_NBA_ROTATION", "1")
    monkeypatch.setenv("SPORTS_SHADOW_NMR1", "1")
    monkeypatch.setenv("SPORTS_NBA_ROTATION_RECHECK", "1")
    monkeypatch.setattr(nba_rotation, "now_utc", lambda: "2026-03-17T20:46:00Z")
    monkeypatch.setattr(snapshots, "_rss_mb", lambda: 120)
    run = fx._world(tmp_path, monkeypatch, hist, news_nba, "nba", "recheck", "1")
    src = run["dir"] / "model" / "nba-rotation.json"
    sealed = src.read_bytes()
    data = json.loads(sealed)
    forecasts = json.loads(run["files"]["nba/forecasts.json"])["forecasts"]
    expected = {}
    for key, f in forecasts.items():
        point = f.pop("rotation", None)
        if point:
            expected[key] = f["projection_mean"]
            f["projection_mean"] = point["control"]
    assert len(expected) == 6, run["res"][1].get("rotation_errors")
    home, away = next(iter(data["rows"].values()))[9]
    event = SimpleNamespace(event_id=fx.EVN, status="scheduled", league="nba", start_utc=fx.STARTN,
                            home_team_id=home, away_team_id=away, known_at=fx.KN)
    monkeypatch.setattr(fwd, "history_path", lambda: hist)
    check = "2026-03-17T21:25:00Z"

    def replay(path, when=check, *, count=0):
        monkeypatch.setenv("SPORTS_NEWS_DB", str(path))
        rows = copy.deepcopy(forecasts)
        assert nba_rotation.attach(rows, {fx.EVN: (None, event)}, when, src=src) == count
        assert src.read_bytes() == sealed
        if not count:
            assert rows == forecasts
        return rows

    replay(news_nba)  # No current league report. Do not display a 40-minute-old point.
    fresh = "2026-03-17T21:12:00Z"
    ok = fx._news(tmp_path / "fresh.db", "nba", [], reads=(fresh,))
    rows = replay(ok, count=len(expected))
    for key, point in expected.items():
        assert rows[key]["projection_mean"] == point
        r = rows[key].pop("rotation")
        assert r["at"] == check and r["original_at"] == fx.ATN2 and r["report_at"] == fresh
        rows[key]["projection_mean"] = r["control"]
    assert forecasts == rows
    replay(fx._news(tmp_path / "future.db", "nba", [], reads=("2026-03-17T21:26:00Z",)))
    late = fx._news(tmp_path / "late.db", "nba", [], reads=("2026-03-17T22:10:00Z",))
    replay(late, "2026-03-17T22:15:01Z")
    changed = fx._news(tmp_path / "changed.db", "nba", [
        (fx.VASSELL, "injury", "league:nba", "", fresh, fx.OUT)])
    replay(changed)  # Vassell and every teammate changed. No old value can be renewed.
    event.home_team_id = away
    replay(ok)
    event.home_team_id = home
    monkeypatch.setenv("SPORTS_NBA_ROTATION_RECHECK", "0")
    replay(ok)
    monkeypatch.setenv("SPORTS_NBA_ROTATION_RECHECK", "1")
    monkeypatch.setattr(snapshots, "_rss_mb", lambda: 455)
    replay(ok)
    monkeypatch.setattr(snapshots, "_rss_mb", lambda: 100)

    def interrupted(*args):
        raise sqlite3.OperationalError("interrupted")

    with monkeypatch.context() as ctx:
        ctx.setattr(fwd, "open_history", interrupted)
        replay(ok)
    monkeypatch.setattr(nba_rotation_recheck, "BUDGET_S", 0)
    replay(ok)
