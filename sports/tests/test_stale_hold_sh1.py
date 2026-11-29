"""sh-1 (SPORTS_FORECAST_STALE_HOLD, default OFF; audit 2026-11-28): board letters had no age limit - when model-forward
stalled (Nov 16: 40 h with no run) every letter stayed on old inputs. With the switch on, a league whose last FINISHED
forward forecast (fo-1 stamp) is older than SPORTS_FORECAST_STALE_H (default 2 h) attaches no forecast (no chance, side
or letter) and gives no member slip leg. The age is the run's, never the forecast's own forecast_at (an unchanged sm-1
keeps its first one). A missing / unreadable stamp never hides anything. Every value is a TEST FIXTURE."""
import json
from datetime import datetime, timezone

import pytest

from sports import snapshots, store
from sports.model import fwd
from sports.slips import pool
from sports.tests import slip_world as sw

NOW = "2026-10-23T20:05:00Z"


def _stamp(ok_at):
    p = fwd.league_stamps_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"nba": {"ok_at": ok_at, "attempted_at": ok_at}}), encoding="utf-8")


@pytest.fixture
def world(monkeypatch):
    for k in ("SPORTS_FORECAST_STALE_HOLD", "SPORTS_FORECAST_STALE_H"):
        monkeypatch.delenv(k, raising=False)
    con = store.connect()
    store.put(con, sw.ev(1))
    o = sw.offer("1", "A1", 1, platform="prizepicks")
    rid = store.put(con, o)["record_id"]
    # the forecast itself is 3 days old (unchanged inputs keep the first forecast_at) - never the measure
    f = sw.forecast(rid, o, model="sm-1", research_only=True, forecast_at="2026-10-20T20:00:00Z")
    store.put(con, f, known_at="2026-10-20T20:00:00Z")
    yield con, rid, f
    con.close()


def _board_f(con, base):
    out = snapshots.build(con, "nba", now=NOW, base=base, history=False)
    q = {}
    for n in ("board.json", "board_more.json"):
        p = base / "nba" / n
        if p.exists():
            for row in json.loads(p.read_text(encoding="utf-8"))["markets"]:
                for x in row["q"]:
                    q[x["r"]] = x.get("f")
    man = json.loads((base / "nba" / "manifest.json").read_text(encoding="utf-8"))
    return q, man, out


def test_off_an_old_run_changes_nothing(world, tmp_path):
    con, rid, f = world
    _stamp("2026-10-22T20:00:00Z")                                   # a day without a finished run
    q, man, _ = _board_f(con, tmp_path / "s")
    assert q[rid] == f.forecast_id and "forecast_hold" not in man


def test_on_a_run_older_than_the_limit_attaches_nothing(world, tmp_path, monkeypatch):
    con, rid, f = world
    monkeypatch.setenv("SPORTS_FORECAST_STALE_HOLD", "1")
    _stamp("2026-10-23T17:30:00Z")                                   # 2.6 h > 2 h
    q, man, _ = _board_f(con, tmp_path / "s")
    assert q[rid] is None and man["forecast_hold"]["age_h"] == pytest.approx(2.58, abs=0.01)
    pl = pool.build(con, "nba", "prizepicks", now=datetime(2026, 10, 23, 20, 5, tzinfo=timezone.utc), policy="member")
    st = pool.offer_state(pl, "pr:1:points:20.5")
    assert st is not None and not st[3] and st[4] == "no forecast for this exact line"     # no member leg either
    monkeypatch.delenv("SPORTS_FORECAST_STALE_HOLD")
    pl = pool.build(con, "nba", "prizepicks", now=datetime(2026, 10, 23, 20, 5, tzinfo=timezone.utc), policy="member")
    assert pool.offer_state(pl, "pr:1:points:20.5")[4] != "no forecast for this exact line"     # off: as before


def test_on_a_recent_run_keeps_an_old_but_unchanged_forecast(world, tmp_path, monkeypatch):
    con, rid, f = world
    monkeypatch.setenv("SPORTS_FORECAST_STALE_HOLD", "1")
    _stamp("2026-10-23T19:40:00Z")
    q, man, _ = _board_f(con, tmp_path / "s")
    assert q[rid] == f.forecast_id and "forecast_hold" not in man


def test_on_no_stamp_or_a_bad_stamp_never_hides(world, tmp_path, monkeypatch):
    con, rid, f = world
    monkeypatch.setenv("SPORTS_FORECAST_STALE_HOLD", "1")
    assert fwd.league_stale("nba", NOW) is None                      # no stamp file yet (first run after deploy)
    fwd.league_stamps_path().parent.mkdir(parents=True, exist_ok=True)
    fwd.league_stamps_path().write_text("{not json", encoding="utf-8")
    assert fwd.league_stale("nba", NOW) is None
    _stamp("garbage")
    assert fwd.league_stale("nba", NOW) is None
    q, _, _ = _board_f(con, tmp_path / "s")
    assert q[rid] == f.forecast_id
    monkeypatch.setenv("SPORTS_FORECAST_STALE_H", "4")
    _stamp("2026-10-23T17:30:00Z")
    assert fwd.league_stale("nba", NOW) is None                      # the limit is configurable


def test_on_a_real_sm1_forecast_and_its_line_read_are_both_held(tmp_path, monkeypatch):
    """With a real sm-1 forecast (saved PMF) a second line of the same market gets a line read; the hold must take
    both: no forecast, no line read, no letter, and the shown reason states the fact."""
    from dataclasses import replace
    from sports.tests.test_line_correctness_model import _fit, _hist, _store_world
    from sports.model import datasets, forward
    for k in ("SPORTS_FORECAST_STALE_HOLD", "SPORTS_FORECAST_STALE_H"):
        monkeypatch.delenv(k, raising=False)
    hcon = _hist(tmp_path)
    monkeypatch.setattr(datasets, "db_path", lambda: tmp_path / "history.db")
    art = tmp_path / "artifacts"
    art.mkdir()
    monkeypatch.setattr(forward, "ART_DIR", art)
    _fit(hcon, art)
    con = store.connect()
    rid1 = _store_world(con)
    forward.forecast_league(con, hcon, "nba", "2026-01-31T21:00:00Z", log=lambda *x: None)
    a = store.get(con, rid1)
    rid2 = store.put(con, replace(a, platform="underdog", offer_id="ud:x", line=19.5,
                                  sides=tuple(replace(s, price_format="payout_multiplier", multiplier=1.0)
                                              for s in a.sides),
                                  variant="balanced", observed_at="2026-01-31T21:10:00Z",
                                  known_at="2026-01-31T21:10:00Z"))["record_id"]
    now = "2026-01-31T21:30:00Z"

    def quotes(base):
        snapshots.build(con, "nba", now=now, base=base, history=False)
        qs = {}
        for n in ("board.json", "board_more.json"):
            p = base / "nba" / n
            if p.exists():
                for row in json.loads(p.read_text(encoding="utf-8"))["markets"]:
                    for q in row["q"]:
                        qs[q["r"]] = q
        return qs
    _stamp("2026-01-31T21:00:00Z")
    off = quotes(tmp_path / "off")
    assert off[rid1].get("f") and off[rid2].get("lr") and off[rid1].get("x") and off[rid2].get("x")
    monkeypatch.setenv("SPORTS_FORECAST_STALE_HOLD", "1")
    _stamp("2026-01-31T19:00:00Z")                                    # 2.5 h before the build
    on = quotes(tmp_path / "on")
    for rid in (rid1, rid2):
        assert not on[rid].get("f") and not on[rid].get("lr") and not on[rid].get("x"), on[rid]
    card = json.loads((tmp_path / "on" / "nba" / "players" / f"{snapshots.safe_name(a.player_id)}.json").read_text(
        encoding="utf-8"))
    reasons = {q["record_id"]: q.get("no_fc") for r in card["markets"] for q in r["quotes"]}
    assert reasons[rid1] == "No Grader forecast in the last 2 h"
    con.close()
    hcon.close()
