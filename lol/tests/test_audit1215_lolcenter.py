"""audit-1215 (lolcenter cluster): LoL data center settlement / build fixes. Every team, player and number is a TEST FIXTURE
(no network)."""
import json
from datetime import datetime, timedelta, timezone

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


def test_7_a_unit_settled_on_its_lolesports_series_is_never_resettled_on_the_copy(con):
    le_copy_of_m1(con)
    build.build(con)
    le_sid = store.find_entity(con, "series", "lolesports:match", "X1")
    pid = store.find_entity(con, "player", "lolesports:player", "LA2")
    _forecast(con, le_sid, pid, None)
    assert forecast.settle_all(con) == {"graded": 1}               # settled on the LE series while it was the data
    load_world(con)
    build.build(con)                                                # the LE copy left out, pointer to the LP series
    con.execute("DELETE FROM meta WHERE k = 'settle_pass'")
    con.commit()
    assert forecast.settle_all(con) == {}                           # a full pass: left alone
    rows = con.execute("SELECT version, sid FROM lol_settlements").fetchall()
    assert [tuple(r) for r in rows] == [(1, le_sid)]


def test_7_a_settled_unit_whose_series_later_drops_out_is_left_alone(con):
    load_world(con)
    build.build(con)
    pid = store.find_entity(con, "player", "leaguepedia:page", "AlphMid")
    _forecast(con, "lol:series:999999", pid, None)
    con.execute("INSERT INTO lol_settlements (unit_key, version, settled_at, platform, status, fingerprint) "
                "VALUES ('prizepicks|mk1|6.5', 1, 'x', 'prizepicks', 'graded', 'f')")
    con.commit()
    assert forecast.settle_all(con) == {}


# ---------------------------------------------------------------- #26: duplicate game numbers are never settled on
def _restart_copy_of_game_1(kills1=(0, 0, 1, 0, 0)):
    """An aborted game 1 with its own scoreboard (no remake flag): a second non-remake game numbered 1."""
    sg, sp = game_rows("M1", 1, "Alpha Esports", "Beta Gaming", "2026-10-10 08:20:00", kills1=kills1)
    sg = dict(sg, GameId="M1_1r")
    sp = [dict(r, GameId="M1_1r", UniqueLine=r["UniqueLine"].replace("M1_1", "M1_1r")) for r in sp]
    return sg, sp


def test_26_series_with_duplicate_game_numbers_stays_pending(con):
    load_world(con, extra_games=[_restart_copy_of_game_1()])
    build.build(con)
    s = con.execute("SELECT sid, flags FROM c_series").fetchone()
    assert "game_order_invalid" in s["flags"]
    pid = store.find_entity(con, "player", "leaguepedia:page", "AlphMid")
    for platform in ("underdog", "prizepicks"):
        r = settle.settle(con, platform, "kills", "maps_1_2", pid, s["sid"], 5.5)
        assert r["status"] == "pending" and "game order" in r["reasons"][0]


def test_26_clean_series_settles_as_before(con):
    load_world(con)
    build.build(con)
    s = con.execute("SELECT sid, flags FROM c_series").fetchone()
    pid = store.find_entity(con, "player", "leaguepedia:page", "AlphMid")
    r = settle.settle(con, "underdog", "kills", "maps_1_2", pid, s["sid"], 5.5)
    assert r["status"] == "graded" and r["actual"] == 7


def _copy_game(con, n, **kw):
    """A copy of game n's c_games row under a new gid, with `kw` changed (no player rows: never in scope here)."""
    g = dict(con.execute("SELECT * FROM c_games WHERE game_n = ?", (n,)).fetchone())
    g.update(gid=g["gid"] + "_x", **kw)
    con.execute(f"INSERT INTO c_games ({', '.join(g)}) VALUES ({', '.join('?' * len(g))})", tuple(g.values()))
    con.commit()


def test_26_maps_1_2_settle_when_an_out_of_scope_game_has_no_number(con):
    load_world(con, score=(2, 1))
    build.build(con)
    s = con.execute("SELECT sid FROM c_series").fetchone()
    _copy_game(con, 2, game_n=None)                                   # game 3 arrived without its number
    con.execute("UPDATE c_series SET flags = 'game_order_invalid' WHERE sid = ?", (s["sid"],))   # series-wide flag: no block
    con.commit()
    pid = store.find_entity(con, "player", "leaguepedia:page", "AlphMid")
    r = settle.settle(con, "underdog", "kills", "maps_1_2", pid, s["sid"], 5.5)
    assert r["status"] == "graded" and r["actual"] == 7 and r["game_numbers"] == [1, 2]


def test_26_pending_when_a_wanted_game_is_missing_and_a_game_has_no_number(con):
    load_world(con)
    build.build(con)
    s = con.execute("SELECT sid FROM c_series").fetchone()
    con.execute("UPDATE c_games SET game_n = NULL WHERE game_n = 2")  # game 2 is there, but unnumbered
    con.commit()
    pid = store.find_entity(con, "player", "leaguepedia:page", "AlphMid")
    r = settle.settle(con, "underdog", "kills", "maps_1_2", pid, s["sid"], 5.5)
    assert r["status"] == "pending" and "without a game number" in r["reasons"][0]


def test_26_pending_on_an_in_scope_duplicate_without_the_series_flag(con):
    load_world(con)
    build.build(con)
    s = con.execute("SELECT sid FROM c_series").fetchone()
    _copy_game(con, 2)                                                # two non-remake games numbered 2
    con.execute("UPDATE c_series SET flags = '' WHERE sid = ?", (s["sid"],))
    con.commit()
    pid = store.find_entity(con, "player", "leaguepedia:page", "AlphMid")
    r = settle.settle(con, "underdog", "kills", "maps_1_2", pid, s["sid"], 5.5)
    assert r["status"] == "pending" and "two games with one game number" in r["reasons"][0]
    assert settle.settle(con, "underdog", "kills", "maps_1", pid, s["sid"], 5.5)["status"] != "pending"   # game 1 only


# ---------------------------------------------------------------- #71: ids linked in the second build pass ask for one more build
def test_71_second_pass_links_mark_the_store_dirty_bounded(con, monkeypatch):
    """Control flow (a real pass-2-only overlap needs a 20-60 min game-time gap plus a new roster): link_overlaps still links in
    the second pass -> the store stays dirty so the next build window rebuilds; at most build.RELINK_MAX times in a row."""
    load_world(con)
    real = build.link_overlaps
    calls = []

    def linking(con_, overlaps, at):
        calls.append(1)
        real(con_, overlaps, at)
        return 1                                         # every pass "links" something (the worst case: never converges)
    monkeypatch.setattr(build, "link_overlaps", linking)
    for i in range(build.RELINK_MAX):
        build.build(con)
        assert store.get_meta(con, "dirty"), i           # the ids written before the second pass's links: rebuild again
    build.build(con)
    assert not store.get_meta(con, "dirty")              # bounded: no endless full rebuilds
    monkeypatch.setattr(build, "link_overlaps", lambda con_, overlaps, at: 0)
    build.build(con)                                     # a build that links nothing resets the bound
    assert store.get_meta(con, build.RELINK_META) is None and not store.get_meta(con, "dirty")


def test_71_a_build_that_links_nothing_leaves_dirty_clear(con):
    load_world(con)
    out = build.build(con)
    assert not out.get("cross_source_links") and store.get_meta(con, "dirty") is None


# ---------------------------------------------------------------- #72: rows committed by a unit that then fails mark the store dirty
def test_72_rows_committed_before_a_failed_unit_mark_the_store_dirty(con, monkeypatch):
    from lol.center import cargo as lp, ingest
    page = [{"GameId": f"G{i}", "DateTime_UTC": "2026-10-02 00:00:00"} for i in range(lp.PAGE)]

    def first_page_then_fail(tables, fields, order, where=None, join_on=None, offset=0, **k):
        if offset:
            raise lp.RateLimited("x")
        return page, b"{}", {"offset": offset}
    monkeypatch.setattr(lp, "cargo", first_page_then_fail)
    unit = ("window", ("ScoreboardGames", "2026-10-01 00:00:00", "2026-10-15 00:00:00"))
    ok, _ = ingest.run_unit(con, unit)
    assert not ok and con.execute("SELECT COUNT(*) FROM lp_current").fetchone()[0] == lp.PAGE     # page 1 was committed
    assert store.get_meta(con, "dirty")                                  # ... and asks for a build in the same commit


def test_72_a_sweep_with_only_unchanged_rows_does_not_mark_dirty(con, monkeypatch):
    from lol.center import cargo as lp, ingest
    rows = [{"GameId": "G1", "DateTime_UTC": "2026-10-02 00:00:00"}]
    monkeypatch.setattr(lp, "cargo", lambda *a, offset=0, **k: (rows, b"{}", {"offset": offset}))
    ingest.sweep(con, "ScoreboardGames", "2026-10-01 00:00:00", "2026-10-15 00:00:00")
    store.set_meta(con, "dirty", None)
    con.commit()
    ingest.sweep(con, "ScoreboardGames", "2026-10-01 00:00:00", "2026-10-15 00:00:00")
    assert store.get_meta(con, "dirty") is None


# ---------------------------------------------------------------- #73: an upcoming match listed on both sides of 00:00 UTC
def _upcoming_pair(con, lp_when="2026-12-14 00:00:00", le_start="2026-12-13T23:00:00Z", le_names=("Alpha Esports", "Beta Gaming")):
    load_world(con)
    put(con, "MatchSchedule", [{"MatchId": "M9", "OverviewPage": "Test League 2026", "Team1": "Alpha Esports", "Team2": "Beta Gaming",
                                "BestOf": "3", "DateTime_UTC": lp_when}], at="2026-12-01T00:00:00Z")
    teams = [{"id": "LA", "name": le_names[0], "code": "ALP", "game_wins": 0}, {"id": "LB", "name": le_names[1], "code": "BET", "game_wins": 0}]
    store.put_rows(con, "LE:Match", [{"match_id": "X9", "league_slug": "tl", "league": "Test League", "start": le_start, "best_of": 3,
                                      "teams": teams, "games": [{"number": 1, "id": "u1", "state": "unstarted", "sides": {}}]}],
                   lambda r: r["match_id"], lambda r: le_start[:19].replace("T", " "), None, "2026-12-01T00:00:00Z")
    con.commit()


def _series_dump(con):
    return [tuple(r) for r in con.execute("SELECT * FROM c_series ORDER BY sid")]


@pytest.mark.parametrize("off", ["0", "false", "off"])
def test_73_rollback_keeps_both_copies_as_before(con, monkeypatch, off):
    monkeypatch.setenv("SCOUT_AUDIT1215_LOLDAY", off)
    _upcoming_pair(con)
    out = build.build(con)
    assert con.execute("SELECT COUNT(*) FROM c_series WHERE scheduled_utc LIKE '2026-12-1%'").fetchone()[0] == 2   # the defect
    assert "left_out_adjacent_day_scheduled" not in out["lolesports"]


def test_73_on_by_default_leaves_the_lolesports_copy_out_across_midnight(con, monkeypatch):
    """unpark-1220 (owner: "No more shadow tests"): the adjacent-day link is live with no env set."""
    monkeypatch.delenv("SCOUT_AUDIT1215_LOLDAY", raising=False)
    assert build.adjacent_day_on()
    _upcoming_pair(con)
    out = build.build(con)
    rows = con.execute("SELECT source FROM c_series WHERE scheduled_utc LIKE '2026-12-1%'").fetchall()
    assert [r[0] for r in rows] == ["leaguepedia"] and out["lolesports"]["left_out_adjacent_day_scheduled"] == 1


def test_73_flag_on_leaves_the_lolesports_copy_out_across_midnight(con, monkeypatch):
    monkeypatch.setenv("SCOUT_AUDIT1215_LOLDAY", "1")
    _upcoming_pair(con)
    out = build.build(con)
    rows = con.execute("SELECT source FROM c_series WHERE scheduled_utc LIKE '2026-12-1%'").fetchall()
    assert [r[0] for r in rows] == ["leaguepedia"] and out["lolesports"]["left_out_adjacent_day_scheduled"] == 1


def test_73_flag_on_needs_the_start_within_3_hours(con, monkeypatch):
    monkeypatch.setenv("SCOUT_AUDIT1215_LOLDAY", "1")
    _upcoming_pair(con, le_start="2026-12-13T20:30:00Z")             # 3.5 h apart: not taken as the same series
    build.build(con)
    assert con.execute("SELECT COUNT(*) FROM c_series WHERE scheduled_utc LIKE '2026-12-1%'").fetchone()[0] == 2


def test_73_flag_off_and_on_build_the_same_tables_without_a_midnight_pair(tmp_path, monkeypatch):
    dumps = []
    for i, flag in enumerate(("0", "1")):
        monkeypatch.setenv("LOL_CENTER_DB", str(tmp_path / f"c{i}.db"))
        monkeypatch.setenv("SCOUT_AUDIT1215_LOLDAY", flag)
        c = store.connect()
        try:
            _upcoming_pair(c, lp_when="2026-12-14 09:00:00", le_start="2026-12-14T09:00:00Z")   # the same-day rule already holds
            build.build(c, at="2026-12-01T00:00:00Z")
            dumps.append(_series_dump(c))
        finally:
            c.close()
    assert dumps[0] == dumps[1] and len(dumps[0]) == 2


# ---------------------------------------------------------------- #55: a forecast no cycle re-confirms stops being shown (flag)
def _board_rows(con, now=None):
    b = forecast.board(con, now=now)
    return [(r["market_key"], r["grade"], r["stake"], (r["forecast"] or {}).get("id")) for r in b["rows"]]


def test_55_a_persistently_skipped_offer_keeps_its_letter_with_the_flag_off(con, tmp_path, monkeypatch):
    from lol import model
    from lol.tests.test_consolidation import _future_world
    monkeypatch.delenv("SCOUT_AUDIT1215_LOLCONFIRM", raising=False)
    db, start, raw = _future_world(con, tmp_path, monkeypatch)
    assert forecast.run(con, db)["saved"] == 1
    monkeypatch.setattr(model, "FIT", None)                    # every later cycle skips the offer (nothing re-confirms it)
    assert forecast.run(con, db).get("skip: no fitted model (lol/model_fit.json missing)") == 1
    later = datetime.now(timezone.utc) + timedelta(hours=1)
    (key, grade, stake, fid), = _board_rows(con, now=later)
    assert grade and fid                                        # the defect as live: still lettered an hour on
    assert store.get_meta(con, forecast.CONFIRM_META) is None   # flag off: nothing new is written


def test_55_flag_on_hides_a_forecast_no_cycle_has_confirmed_within_the_limit(con, tmp_path, monkeypatch):
    from lol import model
    from lol.tests.test_consolidation import _future_world
    monkeypatch.setenv("SCOUT_AUDIT1215_LOLCONFIRM", "1")
    db, start, raw = _future_world(con, tmp_path, monkeypatch)
    assert forecast.run(con, db)["saved"] == 1
    soon = datetime.now(timezone.utc) + timedelta(minutes=5)
    (key, grade, stake, fid), = _board_rows(con, now=soon)
    assert grade and fid                                        # confirmed this cycle: shown
    assert forecast.run(con, db).get("unchanged") == 1         # an unchanged re-check confirms it again
    fit = model.FIT
    monkeypatch.setattr(model, "FIT", None)
    forecast.run(con, db)                                       # skipped: not confirmed
    later = datetime.now(timezone.utc) + timedelta(seconds=forecast.CONFIRM_MAX_AGE_S + 60)
    (key, grade, stake, fid), = _board_rows(con, now=later)
    assert grade is None and stake is None and fid is None      # hidden, no label
    monkeypatch.setattr(model, "FIT", fit)
    forecast.run(con, db)                                       # confirmed again
    (key, grade, stake, fid), = _board_rows(con, now=soon)
    assert grade and fid


def test_55_flag_on_missing_confirmation_keeps_showing(con, tmp_path, monkeypatch):
    from lol.tests.test_consolidation import _future_world
    monkeypatch.delenv("SCOUT_AUDIT1215_LOLCONFIRM", raising=False)
    db, start, raw = _future_world(con, tmp_path, monkeypatch)
    forecast.run(con, db)                                       # saved while the flag was off: no confirmation recorded
    off = _board_rows(con)
    monkeypatch.setenv("SCOUT_AUDIT1215_LOLCONFIRM", "1")
    assert _board_rows(con) == off and off[0][1]


def test_55_flag_off_board_is_identical(con, tmp_path, monkeypatch):
    from lol.tests.test_consolidation import _future_world
    monkeypatch.setenv("SCOUT_AUDIT1215_LOLCONFIRM", "1")
    db, start, raw = _future_world(con, tmp_path, monkeypatch)
    forecast.run(con, db)
    now = datetime.now(timezone.utc)
    on = forecast.board(con, now=now)
    monkeypatch.delenv("SCOUT_AUDIT1215_LOLCONFIRM")
    off = forecast.board(con, now=now)
    on.pop("at"), off.pop("at")
    assert json.dumps(on, sort_keys=True, default=str) == json.dumps(off, sort_keys=True, default=str)


def test_55_flag_on_an_offer_skipping_from_the_start_hides_after_the_grace_and_leaves_slips(con, tmp_path, monkeypatch):
    from lol import model
    from lol.center import slips
    from lol.tests.test_consolidation import _future_world
    monkeypatch.delenv("SCOUT_AUDIT1215_LOLCONFIRM", raising=False)
    db, start, raw = _future_world(con, tmp_path, monkeypatch)
    forecast.run(con, db)                                       # saved while the flag was off
    monkeypatch.setenv("SCOUT_AUDIT1215_LOLCONFIRM", "1")
    monkeypatch.setattr(model, "FIT", None)
    forecast.run(con, db)                                       # first flag-on cycle already skips it: the grace starts now
    soon = datetime.now(timezone.utc) + timedelta(minutes=5)
    assert _board_rows(con, now=soon)[0][1]
    later = datetime.now(timezone.utc) + timedelta(seconds=forecast.CONFIRM_MAX_AGE_S + 60)
    assert _board_rows(con, now=later)[0][1] is None
    legs, left = slips.candidates(con, "underdog", preview=True, now=later)
    assert not legs and any("re-confirmed" in x for why in left.values() for x in why)
    monkeypatch.delenv("SCOUT_AUDIT1215_LOLCONFIRM")
    legs_off, left_off = slips.candidates(con, "underdog", preview=True, now=later)
    assert not any("re-confirmed" in x for why in left_off.values() for x in why)      # flag off: as today
