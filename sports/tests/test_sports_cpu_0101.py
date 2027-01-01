"""G5c (SPORTS_CPU_TRIM_0101): cut repeated CPU work on books resolver builds, soccer fit()
JSON loops, and results-public new_sports hash invalidation, plus guarantee archive gets a
turn at least every 6 h even under heavy 'held' pressure."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import pytest

from sports import config, contracts, expansion_board as eb, identity, results_public as rp, scheduler as sched, store, worker
from sports.tests import sched_sim as sim


def test_books_resolver_cache_skips_redundant_put_many_and_rebuilds_on_any_espn_change(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("SPORTS_CPU_TRIM_0101", "1")
    today = datetime.now(timezone.utc).date()
    start_iso = (datetime.now(timezone.utc) + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")

    raw_teams = [
        {"id": "1", "abbr": "KC", "name": "Kansas City Chiefs"},
        {"id": "2", "abbr": "BUF", "name": "Buffalo Bills"},
    ]
    sb_body = {
        "events": [{
            "id": "4019991",
            "date": start_iso,
            "competitions": [{
                "date": start_iso,
                "status": {"type": {"name": "STATUS_SCHEDULED", "completed": False}},
                "competitors": [
                    {"homeAway": "home", "team": {"id": "1", "abbreviation": "KC", "displayName": "Kansas City Chiefs"}},
                    {"homeAway": "away", "team": {"id": "2", "abbreviation": "BUF", "displayName": "Buffalo Bills"}},
                ],
            }],
        }]
    }
    rosters_by_id = {
        "1": {"athletes": [{"items": [{"id": "101", "displayName": "Patrick Mahomes", "position": {"abbreviation": "QB"}}]}]},
        "2": {"athletes": [{"items": [{"id": "202", "displayName": "Josh Allen", "position": {"abbreviation": "QB"}}]}]},
    }
    monkeypatch.setattr(worker, "_espn_teams", lambda lg: raw_teams)
    from sports import espn
    monkeypatch.setattr(espn, "scoreboard_raw", lambda lg, day: sb_body if day == today else {"events": []})
    monkeypatch.setattr(worker, "_espn_roster", lambda lg, tid: rosters_by_id[str(tid)])

    put_calls = []
    orig_put = store.put_many

    def spy_put(con, recs, *a, **k):
        put_calls.append(len(list(recs)))
        return orig_put(con, recs, *a, **k)

    monkeypatch.setattr(store, "put_many", spy_put)
    con = store.connect()
    try:
        lg = config.league("nfl")
        # 1. Cold build runs full build_resolver and populates canonical.db + cache
        out1 = {}
        r1 = worker.build_resolver(con, lg, worker.now_utc(), out1, books_fast=True)
        assert len(put_calls) == 2
        ev1, ev1_err = r1.event(today.isoformat(), "BUF", "KC")
        assert ev1_err is None and ev1 is not None
        pid1, err1 = r1.player("Patrick Mahomes", "KC", ev1, today.isoformat())
        assert err1 is None and pid1 == "nfl:player:espn:101"

        # 2. Immediate second books pass with identical ESPN bodies hits cache -> ZERO store.put_many calls!
        put_calls.clear()
        out2 = {}
        r2 = worker.build_resolver(con, lg, worker.now_utc(), out2, books_fast=True)
        assert put_calls == []
        assert out2["espn_events"].get("cached") is True
        ev2, ev2_err = r2.event(today.isoformat(), "BUF", "KC")
        assert ev2_err is None and ev2 == ev1
        pid2, err2 = r2.player("Patrick Mahomes", "KC", ev2, today.isoformat())
        assert err2 is None and pid2 == pid1

        # 3. Any ESPN roster change invalidates SHA-256 and rebuilds immediately!
        rosters_by_id["1"] = {"athletes": [{"items": [
            {"id": "101", "displayName": "Patrick Mahomes", "position": {"abbreviation": "QB"}},
            {"id": "103", "displayName": "Travis Kelce", "position": {"abbreviation": "TE"}},
        ]}]}
        out3 = {}
        r3 = worker.build_resolver(con, lg, worker.now_utc(), out3, books_fast=True)
        assert len(put_calls) == 2
        pid3, err3 = r3.player("Travis Kelce", "KC", ev1, today.isoformat())
        assert err3 is None and pid3 == "nfl:player:espn:103"

        # 4. Rollback switch OFF always runs full build_resolver
        put_calls.clear()
        monkeypatch.setenv("SPORTS_CPU_TRIM_0101", "0")
        out4 = {}
        worker.build_resolver(con, lg, worker.now_utc(), out4, books_fast=True)
        assert len(put_calls) == 2 and not out4["espn_events"].get("cached")
    finally:
        con.close()


def test_soccer_fit_and_state_fit_fast_path_match_exact_results(monkeypatch):
    rows = [{"platform": "prizepicks", "variant": "standard", "offer_id": f"o{i}", "start": "2027-01-02T00:00:00Z"}
            for i in range(100)]
    per = {"82": {"rows": list(rows)}}
    monkeypatch.setenv("SPORTS_CPU_TRIM_0101", "0")
    off_fit = eb.fit(rows, limit=1_000_000)
    off_state = eb._state_fit({"82": {"rows": list(rows)}})
    monkeypatch.setenv("SPORTS_CPU_TRIM_0101", "1")
    on_fit = eb.fit(rows, limit=1_000_000)
    on_state = eb._state_fit(per)
    assert on_fit == off_fit and on_state == off_state == 0


def test_archive_gets_guaranteed_turn_inside_6h_even_under_held_pressure(tmp_path, monkeypatch):
    monkeypatch.setattr(sched, "_service_draining", lambda: False)
    monkeypatch.setattr(sched, "cpu_s", lambda pid: None)
    clock = [sim.T0]
    env = sim.prod_env(sim.NIGHT_1223_ENV)
    with sim._Patched(sched, env, 101, {"gameday:nba": 180., "gameday:nfl": 300., "kalshi": 3600., "books": 60.}):
        for flag, expect_started in (("0", False), ("1", True)):
            monkeypatch.setenv("SPORTS_CPU_TRIM_0101", flag)
            s = sched.Scheduler(jobs=sched.default_jobs(), budget=1200, now=lambda: clock[0],
                                runs_path=tmp_path / f"runs_{flag}.json")
            for n, st in sched.JOBS.items():
                st["next_start"] = clock[0] + 9e5
                st["last_ok_at"] = clock[0] - 300
            # Urgent board build waits on its own slot/budget (sets `held`!), while archive fits beside running job!
            s.running["ui-snapshots-nfl"] = (sim.FakeChild(clock, 120), clock[0] - 30)  # 540 MB (no canonical lock!)
            sched.JOBS["ui-snapshots-nba"].update(next_start=clock[0] - 500, last_ok_at=clock[0] - 600)
            s.specs["ui-snapshots-nba"]["cap_mb"] = 700  # 540 + 700 > 1200 -> urgent nba sets `held`!
            # Archive has gone > 5 h without running, fits cleanly (540 + 200 <= 1200, no lock conflict with ui-snapshots-nfl)
            sched.JOBS["archive"].update(next_start=clock[0] - 1200, last_ok_at=clock[0] - sched.ARCHIVE_TURN_S - 60)
            monkeypatch.setattr(sched, "spawn", lambda spec: sim.FakeChild(clock, 50))
            s.tick()
            assert ("archive" in s.running) is expect_started


def test_books_resolver_holds_one_espn_page_at_a_time(tmp_path, monkeypatch):
    """Live 2027-01-01 18:36Z: every team's roster page in memory at once took the books job over its 108 MB cap."""
    import weakref
    from sports import espn

    class Page(dict):                       # a dict that can be watched
        __hash__ = object.__hash__

    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("SPORTS_CPU_TRIM_0101", "1")
    now = datetime.now(timezone.utc)
    start = (now + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    clubs = [{"id": str(i), "abbr": f"T{i}", "name": f"Team {i}"} for i in range(1, 17)]
    alive, most = weakref.WeakSet(), [0]

    def page(doc):
        p = Page(doc)
        alive.add(p)
        most[0] = max(most[0], len(alive))
        return p

    def side(i, where):
        return {"homeAway": where, "team": {"id": str(i), "abbreviation": f"T{i}", "displayName": f"Team {i}"}}

    def games(lg, day):
        return page({"events": [{"id": f"77{i}", "date": start, "competitions": [{
            "date": start, "status": {"type": {"name": "STATUS_SCHEDULED", "completed": False}},
            "competitors": [side(i, "home"), side(i + 1, "away")]}]} for i in range(1, 17, 2)]
            if day == now.date() else []})

    monkeypatch.setattr(worker, "_espn_teams", lambda lg: clubs)
    monkeypatch.setattr(espn, "scoreboard_raw", games)
    monkeypatch.setattr(worker, "_espn_roster", lambda lg, tid: page({"athletes": [{"items": [
        {"id": f"{tid}01", "displayName": f"Player {tid}", "position": {"abbreviation": "QB"}}]}]}))
    con = store.connect()
    try:
        for again in (False, True):
            out = {}
            worker.build_resolver(con, config.league("nfl"), worker.now_utc(), out, books_fast=True)
            assert bool(out["espn_events"].get("cached")) is again and out["espn_rosters"]["teams"] == 16
            assert most[0] <= 2, most
    finally:
        con.close()


def test_cleanup_is_short_and_comes_back_soon_while_rows_are_left(tmp_path, monkeypatch):
    """Live 2027-01-01 19:20Z: one 600 s pass made the NBA read 631 s old and the NFL read 806 s old."""
    argv = sched.default_jobs()["archive"]["argv"]
    assert argv[argv.index("--time-budget-s") + 1] == "300"
    assert sched.ARCHIVE_CONTINUE_S == 900
    monkeypatch.setattr(sched, "_service_draining", lambda: False)
    clock = [sim.T0]
    with sim._Patched(sched, sim.prod_env(sim.NIGHT_1223_ENV), 101, {"gameday:nba": 180., "gameday:nfl": 300., "kalshi": 3600., "books": 60.}):
        s = sched.Scheduler(jobs=sched.default_jobs(), budget=1200, now=lambda: clock[0], runs_path=tmp_path / "runs.json")
        s.core_first = False

        def turn(left, ago, waiting=("archive",)):
            s._archive_left = left
            sched.JOBS["archive"]["last_ok_at"] = clock[0] - ago
            return s._archive_turn(set(waiting), clock[0])

        assert turn(True, 2701) and not turn(True, 2600)            # rows left: its turn after 45 min
        assert not turn(False, 2701) and turn(False, sched.ARCHIVE_TURN_S + 1)      # none left: after 5 h as before
        assert not turn(True, 2701, ("archive", "settle"))          # results first
        monkeypatch.setattr(sched, "ARCHIVE_SHORT", False)
        assert not turn(True, 2701)                                 # switch off: as before
