"""audit-1215 (lolcenter cluster): LoL data center settlement / build fixes. Every team, player and number is a TEST FIXTURE
(no network)."""
import json

import pytest

from lol.center import build, forecast, settle, store
from lol.tests.test_center import game_rows, load_world, put
from lol.tests.test_consolidation import le_copy_of_m1


@pytest.fixture
def con(tmp_path, monkeypatch):
    monkeypatch.setenv("LOL_CENTER_DB", str(tmp_path / "center.db"))
    c = store.connect()
    yield c
    c.close()


def _forecast(con, sid, pid, tid, line=6.5, platform="prizepicks", key="mk1"):
    con.execute("INSERT INTO lol_forecasts (forecast_at, platform, market_key, stat, scope, line, sid, pid, tid, series_start) "
                "VALUES (?, ?, ?, 'kills', '12', ?, ?, ?, ?, ?)",
                ("2026-10-10T08:00:00Z", platform, key, line, sid, pid, tid, "2026-10-10T09:00:00Z"))
    con.commit()


# ---------------------------------------------------------------- #7: a forecast on an LE series that later drops out
def test_7_forecast_on_a_dropped_lolesports_series_settles_on_the_leaguepedia_copy(con):
    le_copy_of_m1(con)
    build.build(con)
    le_sid = store.find_entity(con, "series", "lolesports:match", "X1")
    assert con.execute("SELECT 1 FROM c_series WHERE sid = ?", (le_sid,)).fetchone()
    pid = store.find_entity(con, "player", "lolesports:player", "LA2")
    tid = store.find_entity(con, "team", "lolesports:team", "LA")
    _forecast(con, le_sid, pid, tid)
    load_world(con)                                    # Leaguepedia now holds the same series: the LE copy is left out
    build.build(con)
    assert not con.execute("SELECT 1 FROM c_series WHERE sid = ?", (le_sid,)).fetchone()
    lp_sid = con.execute("SELECT sid FROM c_series WHERE source = 'leaguepedia'").fetchone()[0]
    out = forecast.settle_all(con)
    assert out == {"graded": 1}
    s = con.execute("SELECT sid, status, actual, over_hit FROM lol_settlements").fetchone()
    assert tuple(s) == (lp_sid, "graded", 7, 1)          # AlphMid: 3 + 4 kills on maps 1-2
    con.execute("DELETE FROM meta WHERE k = 'settle_pass'")
    con.commit()
    assert forecast.settle_all(con) == {"graded": 1}   # a full pass again: the same version, nothing new
    assert con.execute("SELECT COUNT(*) FROM lol_settlements").fetchone()[0] == 1


def test_7_forecast_on_a_series_gone_without_a_known_successor_is_reported(con):
    load_world(con)
    build.build(con)
    pid = store.find_entity(con, "player", "leaguepedia:page", "AlphMid")
    _forecast(con, "lol:series:999999", pid, None)
    assert forecast.settle_all(con) == {"orphaned_sid": 1}
    assert not con.execute("SELECT COUNT(*) FROM lol_settlements").fetchone()[0]


def test_7_pointer_path_never_records_a_dnp(con):
    le_copy_of_m1(con)
    build.build(con)
    le_sid = store.find_entity(con, "series", "lolesports:match", "X1")
    ghost = store.entity(con, "player", "leaguepedia:page", "Nobody")
    _forecast(con, le_sid, ghost, None)
    load_world(con)
    build.build(con)
    out = forecast.settle_all(con)
    assert out == {"orphaned_sid_pending": 1}           # missing data on a remapped series: left unresolved, never void
    assert not con.execute("SELECT COUNT(*) FROM lol_settlements").fetchone()[0]


def test_7_a_settled_unit_whose_series_later_drops_out_is_left_alone(con):
    load_world(con)
    build.build(con)
    pid = store.find_entity(con, "player", "leaguepedia:page", "AlphMid")
    _forecast(con, "lol:series:999999", pid, None)
    con.execute("INSERT INTO lol_settlements (unit_key, version, settled_at, platform, status, fingerprint) "
                "VALUES ('prizepicks|mk1|6.5', 1, 'x', 'prizepicks', 'graded', 'f')")
    con.commit()
    assert forecast.settle_all(con) == {}
