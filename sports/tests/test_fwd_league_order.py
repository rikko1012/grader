"""fo-1 (audit 2026-11-28): one model-forward child forecasts NBA then NFL under one 900 s kill. A kill during the second
league must not starve it on every later run: each finished league is stamped at once and the next run starts with the
league whose last finished forecast is oldest. Healthy runs keep the requested order. No network, test fixtures only."""
import contextlib
import sqlite3

import pytest

from sports import service, store
from sports.model import forward, fwd, pipeline


class Killed(BaseException):
    """Stands in for the scheduler's SIGKILL at the 900 s timeout (not an Exception: nothing may swallow it)."""


@pytest.fixture
def harness(monkeypatch):
    calls = []
    monkeypatch.setenv("SPORTS_FORECAST", "1")
    monkeypatch.setattr(fwd, "verify_artifacts", lambda: {"state": "ok"})
    monkeypatch.setattr(fwd, "install_history", lambda: {"state": "present"})
    monkeypatch.setattr(fwd, "refresh_nba", lambda now: calls.append("refresh nba") or {"state": "ok"})
    monkeypatch.setattr(fwd, "refresh_nfl", lambda now: calls.append("refresh nfl") or {"state": "failed"})
    monkeypatch.setattr(fwd, "open_history", lambda: sqlite3.connect(":memory:"))
    monkeypatch.setattr(fwd, "_trim", lambda: None)

    @contextlib.contextmanager
    def opened():
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE forecast_keys (x)")
        yield con
        con.close()
    monkeypatch.setattr(store, "opened", opened)
    monkeypatch.setattr(pipeline, "write_snapshot", lambda **k: {})
    monkeypatch.setattr(pipeline, "publish_run", lambda s: None)
    state = {"kill": None}

    def league(scon, hcon, lg, forecast_at=None, log=None):
        calls.append(f"forecast {lg}")
        if state["kill"] == lg:
            raise Killed()
        return {"league": lg, "forecast_at": "2026-11-28T00:00:00Z", "written": {}}
    monkeypatch.setattr(forward, "forecast_league", league)
    return calls, state


def test_a_kill_during_nfl_puts_nfl_first_on_the_next_run(harness):
    calls, state = harness
    state["kill"] = "nfl"
    with pytest.raises(Killed):
        fwd.run(["nba", "nfl"], log=lambda *x: None)
    assert calls == ["refresh nba", "refresh nfl", "forecast nba", "forecast nfl"]
    st = fwd.league_stamps()
    assert st["nba"]["ok_at"] and "nfl" not in st                       # NBA's finished work is on record at once
    calls.clear()
    state["kill"] = None
    fwd.run(["nba", "nfl"], log=lambda *x: None)
    assert calls == ["refresh nfl", "refresh nba", "forecast nfl", "forecast nba"]     # the starved league first
    st = fwd.league_stamps()
    assert st["nfl"]["refresh"] == "failed" and st["nfl"]["ok_at"] and st["nba"]["ok_at"]


def test_a_league_that_dies_first_goes_last_so_the_other_still_runs(harness):
    calls, state = harness
    state["kill"] = "nba"                                # NBA alone outlasts the kill (or its memory cap)
    with pytest.raises(Killed):
        fwd.run(["nba", "nfl"], log=lambda *x: None)
    assert fwd.league_stamps()["_run"]["complete"] is False
    calls.clear()
    with pytest.raises(Killed):
        fwd.run(["nba", "nfl"], log=lambda *x: None)
    assert calls == ["refresh nfl", "refresh nba", "forecast nfl", "forecast nba"]
    assert fwd.league_stamps()["nfl"]["ok_at"]                         # NFL forecast despite NBA dying again
    for _ in range(4):                                   # while NBA keeps dying, NFL still forecasts every other run
        calls.clear()
        with pytest.raises(Killed):
            fwd.run(["nba", "nfl"], log=lambda *x: None)
        nfl_ran = "forecast nfl" in calls
        calls.clear()
        with pytest.raises(Killed):
            fwd.run(["nba", "nfl"], log=lambda *x: None)
        assert nfl_ran or "forecast nfl" in calls
    calls.clear()
    state["kill"] = None
    fwd.run(["nba", "nfl"], log=lambda *x: None)
    assert fwd.league_stamps()["_run"]["complete"] is True and fwd.league_stamps()["nba"]["ok_at"]


def test_healthy_runs_keep_the_requested_order():
    assert fwd.league_order(["nba", "nfl"], {}) == ["nba", "nfl"]
    same = {"nba": {"ok_at": "2026-11-28T00:00:00Z"}, "nfl": {"ok_at": "2026-11-28T00:00:00Z"}}
    assert fwd.league_order(["nba", "nfl"], same) == ["nba", "nfl"]
    nba_older = {"nba": {"ok_at": "2026-11-28T00:00:01Z"}, "nfl": {"ok_at": "2026-11-28T00:05:00Z"}}
    assert fwd.league_order(["nba", "nfl"], nba_older) == ["nba", "nfl"]
    assert fwd.league_order(["nfl"], nba_older) == ["nfl"]
    done = dict(nba_older, _run={"order": ["nba", "nfl"], "started_at": "2026-11-28T00:00:00Z", "complete": True})
    assert fwd.league_order(["nba", "nfl"], done) == ["nba", "nfl"]


def test_a_failed_league_stays_first_and_ops_warns(harness):
    calls, state = harness
    fwd.run(["nba", "nfl"], log=lambda *x: None)
    st = fwd.league_stamps()
    jobs = {"model-forward": {"enabled": True, "every_s": 1800}}
    from sports.contracts import parse_utc
    now = parse_utc(st["nba"]["ok_at"]).timestamp() + 60
    codes = [(a["code"], a["detail"]["league"]) for a in service.forward_alerts({"forward_leagues": st}, jobs, now)]
    assert codes == [("forward_history_refresh_failed", "nfl")]
    late = now + 3 * 1800 + 5
    codes = {(a["code"], a["detail"]["league"]) for a in service.forward_alerts({"forward_leagues": st}, jobs, late)}
    assert ("forward_league_stale", "nba") in codes and ("forward_league_stale", "nfl") in codes
    assert service.forward_alerts({"forward_leagues": None}, jobs) == []                # no stamps yet: no alert
    assert service.forward_alerts({"forward_leagues": st}, {"model-forward": {"enabled": False}}, late) == []
