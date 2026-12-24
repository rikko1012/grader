"""ledger-incr-1211: the results ledger (<league>/results.json) rebuilt incrementally, bounded by a time budget.

Live 2026-12-11: the results-ledger job hit its 1,500 s kill (RSS 205 MB, not OOM) - the NBA league alone took 1,492.8 s
of a full-season rebuild that could not resume, so NFL got ~7 s and no run completed. Now (sports/ledger_incr.py):
  * one cached row list per event, keyed by the event's settlement + forecast signature (count, newest rid, rid sum per
    kind - the store is append-only, so a correction / void / late result / new forecast is a new row and a deleted
    row changes the count): a changed event is re-read whole and REPLACES its rows (never double-counted);
  * each run works through the changed events inside --budget-s, both leagues interleaved by time spent, commits per
    event and resumes; a league is published only when none of its events is pending (never a mixed file);
  * the file is assembled by the SAME code as the full rebuild (snapshots.write_results_from_rows) from the cached rows;
  * a missing / corrupt / other-version / other-config checkpoint is wiped and refilled (bounded, the same budget);
  * `results-ledger --full` keeps the old unbounded full rebuild (manual / admin).
Every sequence must end with results.json byte-identical to one full rebuild of the same store."""
import argparse
import json
import sqlite3
import time
from dataclasses import replace

import pytest

from sports import config, event_marks, scheduler, snapshots, store, worker
from sports.tests import season_world

NOW = "2026-11-08T21:00:00Z"
LEAGUES = ("nba", "nfl")


class Clock:
    """A fake time.time() that only moves when the test says work was done (clock.t += seconds)."""

    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def world(tmp_path, monkeypatch):
    def make(events=5, nba_events=None, nfl_events=None, name="w"):
        d = tmp_path / name
        d.mkdir()
        monkeypatch.setattr(config, "DATA_DIR", d)
        monkeypatch.setenv("SPORTS_INGEST", "1")
        monkeypatch.setattr(snapshots, "now_utc", lambda: NOW)
        with store.opened() as con:
            if nba_events is None and nfl_events is None:
                season_world.build(con, events=events, players=3, stats=2, revisions=2, extra_settled=3)
            else:
                season_world.build(con, leagues=("nba",), events=nba_events, players=3, stats=2, revisions=2,
                                   extra_settled=3)
                season_world.build(con, leagues=("nfl",), events=nfl_events, players=3, stats=2, revisions=2,
                                   extra_settled=3, seed=12)
        return d
    return make


def _full(con, tmp_path, tag):
    """The reference: the full rebuild (snapshots.write_results) of every league into its own folder -> bytes."""
    base = tmp_path / f"full-{tag}"
    out = {}
    for lg in LEAGUES:
        snapshots.write_results(con, lg, base=base)
        out[lg] = (base / lg / "results.json").read_bytes()
    return out


def _li():
    """The new module (imported per test, so the old code's failures show per test, not as one import error)."""
    from sports import ledger_incr
    return ledger_incr


def _live():
    return {lg: (snapshots.snap_root() / lg / "results.json").read_bytes() for lg in LEAGUES}


def _ns(**kw):
    return argparse.Namespace(**{"leagues": list(LEAGUES), "budget_s": None, "full": False, **kw})


def _stages():
    return json.loads((config.DATA_DIR / "results_ledger_stages.json").read_text())


# ------------------------------------------------------------------------------------------------ store mutations
def _hold_event_settlements(con, ev):
    """Take an event's settlements out of the store (they arrive 'late' via _release)."""
    con.execute("CREATE TABLE IF NOT EXISTS held AS SELECT * FROM records WHERE 0")
    con.execute("INSERT INTO held SELECT * FROM records WHERE kind='settlement' AND event_id=?", (ev,))
    con.execute("DELETE FROM records WHERE kind='settlement' AND event_id=?", (ev,))
    con.commit()


def _release(con):
    """The held settlements stored again as NEW rows (new rids: a late settlement)."""
    cols = [r[1] for r in con.execute("PRAGMA table_info(records)") if r[1] != "rid"]
    con.execute(f"INSERT INTO records ({','.join(cols)}) SELECT {','.join(cols)} FROM held ORDER BY rid")
    con.execute("DELETE FROM held")
    con.commit()


def _setts(con, ev):
    return [s for _, s in store.settlements(con) if s.event_id == ev]


def _correct(con, ev):
    """A provider correction: the CURRENT revision of one decided pick'em side + 1, another box-score value."""
    cur = {}
    for s in _setts(con, ev):
        if s.platform == "prizepicks" and s.status in ("win", "loss", "push"):
            k = (s.offer_id, s.side)
            if k not in cur or s.revision > cur[k].revision:
                cur[k] = s
    s = cur[sorted(cur)[0]]
    v = (s.source_value or 0) + 7
    outcome = "over" if v > s.line else ("under" if v < s.line else "push")
    store.put(con, replace(s, settlement_id=f"{s.settlement_id}-c{s.revision + 1}", revision=s.revision + 1,
                           supersedes=s.settlement_id, source_value=v, outcome=outcome,
                           status="push" if outcome == "push" else ("win" if outcome == s.side else "loss"),
                           known_at="2026-11-01T00:00:00Z", observed_at="2026-11-01T00:00:00Z"))
    return s


def _void(con, ev):
    """Both sides of one decided offer re-settled void (did not play): revision +1."""
    s0 = next(s for s in _setts(con, ev) if s.status in ("win", "loss") and s.platform == "underdog")
    for s in _setts(con, ev):
        if (s.platform, s.offer_id) == (s0.platform, s0.offer_id):
            store.put(con, replace(s, settlement_id=s.settlement_id + "-v", revision=s.revision + 5,
                                   supersedes=s.settlement_id, status="void", outcome=None, source_value=None,
                                   known_at="2026-11-02T00:00:00Z", observed_at="2026-11-02T00:00:00Z"))


def _delete_newest_revision(con, ev):
    """The newest (superseding) settlement revision of the event deleted from the store: the one before is current."""
    rid = con.execute("SELECT MAX(rid) FROM records WHERE kind='settlement' AND event_id=? AND revision > 1",
                      (ev,)).fetchone()[0]
    assert rid is not None
    con.execute("DELETE FROM records WHERE rid=?", (rid,))
    con.commit()


def _events(con, lg):
    return sorted({r[0] for r in con.execute("SELECT DISTINCT event_id FROM records WHERE kind='settlement' AND "
                                             "event_id LIKE ?", (f"{lg}:%",))})


# ---------------------------------------------------------------------------------------------------- identity
def test_incremental_equals_full_rebuild_through_corrections_voids_late_and_deleted(world, tmp_path):
    world(events=5)
    with store.opened() as con:
        late_ev = _events(con, "nba")[-1]
        _hold_event_settlements(con, late_ev)
        out = worker.cmd_results_ledger(_ns(), con)
        assert _live() == _full(con, tmp_path, "0")
        assert all(out["ledger"][lg]["complete"] for lg in LEAGUES)
        first = {lg: out["ledger"][lg]["processed"] for lg in LEAGUES}
        assert first == {"nba": 4, "nfl": 5}

        # nothing changed: nothing re-read, the same file
        out = worker.cmd_results_ledger(_ns(), con)
        assert {lg: out["ledger"][lg]["processed"] for lg in LEAGUES} == {"nba": 0, "nfl": 0}
        assert _live() == _full(con, tmp_path, "1")

        nba, nfl = _events(con, "nba"), _events(con, "nfl")
        _correct(con, nba[0])                           # correction
        _void(con, nba[1])                              # void
        _release(con)                                   # late settlement: a whole event arrives
        _correct(con, nfl[2])
        out = worker.cmd_results_ledger(_ns(), con)
        assert {lg: out["ledger"][lg]["processed"] for lg in LEAGUES} == {"nba": 3, "nfl": 1}
        assert _live() == _full(con, tmp_path, "2")

        # a correction of the correction, a deleted (superseding) revision, a late forecast on a scored event
        _correct(con, nba[0])
        _delete_newest_revision(con, nfl[2])
        rid = con.execute("SELECT record_id FROM records WHERE kind='offer' AND platform='prizepicks' AND event_id=? "
                          "ORDER BY rid DESC LIMIT 1", (nfl[0],)).fetchone()[0]
        o = store.get(con, rid)
        from sports.tests import helpers as h
        store.put(con, h.forecast(forecast_at="2026-10-30T20:00:00Z", league=o.league, event_id=o.event_id,
                                  player_id=o.player_id, player_key=o.player_key, stat=o.stat, line=o.line,
                                  offer_snapshot_ids=(rid,),
                                  input_snapshot_ids=(rid, "late"), model_version="sm-1", projection_mean=o.line + 2,
                                  p_over=0.6, p_under=0.4, p_push=0.0, p_over_given_no_push=0.6,
                                  p_under_given_no_push=0.4, sides_available=tuple(o.offered_sides()),
                                  chosen_side=o.offered_sides()[0]))
        out = worker.cmd_results_ledger(_ns(), con)
        assert {lg: out["ledger"][lg]["processed"] for lg in LEAGUES} == {"nba": 1, "nfl": 2}
        assert _live() == _full(con, tmp_path, "3")


def test_an_event_that_loses_every_settlement_leaves_the_ledger(world, tmp_path):
    world(events=4)
    with store.opened() as con:
        worker.cmd_results_ledger(_ns(), con)
        gone = _events(con, "nfl")[1]
        con.execute("DELETE FROM records WHERE kind='settlement' AND event_id=?", (gone,))
        con.commit()
        # no job deletes a settlement: em-1's kept counts see such a hand edit at their next full count (24 h at most)
        event_marks.path().unlink()
        out = worker.cmd_results_ledger(_ns(), con)
        assert out["ledger"]["nfl"]["removed"] == 1 and out["ledger"]["nfl"]["processed"] == 0
        assert _live() == _full(con, tmp_path, "x")


def test_discovery_finds_exactly_the_full_rebuilds_events(world):
    """event_sigs (index seeks) == snapshots.results_events (the full rebuild's set), odd rows included: a settled event
    with no forecast, a forecast stored under another league than its event id, a settlement-only league prefix."""
    world(events=4)
    with store.opened() as con:
        cols = [r[1] for r in con.execute("PRAGMA table_info(records)") if r[1] not in ("rid",)]
        sel = ",".join(c if c not in ("event_id", "record_id", "source_key", "league") else
                       {"event_id": "?", "record_id": "record_id || ?", "source_key": "source_key || ?",
                        "league": "?"}[c] for c in cols)

        def clone(kind, ev_from, ev_to, league, tag):
            con.execute(f"INSERT INTO records ({','.join(cols)}) SELECT {sel} FROM records WHERE kind=? AND event_id=? "
                        f"LIMIT 3", [x for c in cols for x in ((ev_to,) if c == "event_id" else (tag,) if c in
                         ("record_id", "source_key") else (league,) if c == "league" else ())] + [kind, ev_from])
        nba0 = _events(con, "nba")[0]
        clone("settlement", nba0, "nba:espn:777", "nba", "-a")          # settled, no forecast
        clone("settlement", nba0, "nba:espn:888", "nba", "-b")          # settled, forecast filed under nfl
        clone("forecast", nba0, "nba:espn:888", "nfl", "-b")
        clone("forecast", nba0, "nfl:espn:999", "nba", "-c")            # nba forecast on an nfl event, no settlement
        con.commit()
        for lg in LEAGUES:
            assert sorted(_li().event_sigs(con, lg)) == snapshots.results_events(con, lg)
        assert "nba:espn:777" not in _li().event_sigs(con, "nba")


def test_full_rebuild_does_not_depend_on_its_event_chunk(world, tmp_path, monkeypatch):
    """The incremental ledger reads ONE event at a time; the full rebuild reads 4 per pass. The rows of an event do not
    depend on its neighbours (a forecast belongs to one event), so the file is the same at any chunk size."""
    world(events=6)
    with store.opened() as con:
        outs = []
        for k in (1, 4, 7):
            monkeypatch.setattr(snapshots, "RESULTS_EVENTS_PER_PASS", k)
            outs.append(_full(con, tmp_path, f"chunk{k}"))
    assert outs[0] == outs[1] == outs[2]


# ---------------------------------------------------------------------------------------- budget / kill / resume
def _slow_events(monkeypatch, clock, per_event_s):
    """Every event read 'costs' per_event_s on the fake clock (old and new code both read events through
    snapshots._event_settlements). -> list of events read."""
    seen = []
    real = snapshots._event_settlements

    def slow(con, event_ids):
        seen.extend(event_ids)
        clock.t += per_event_s * len(event_ids)
        return real(con, event_ids)
    monkeypatch.setattr(snapshots, "_event_settlements", slow)
    monkeypatch.setattr(time, "time", clock)
    return seen


def test_budget_stops_cleanly_then_resumes_to_the_full_rebuild(world, tmp_path, monkeypatch):
    world(events=6)
    clock = Clock()
    with store.opened() as con:
        ref = _full(con, tmp_path, "ref")
        seen = _slow_events(monkeypatch, clock, 10.0)
        t0 = clock.t
        out = worker.cmd_results_ledger(_ns(budget_s=35.0), con)
        # bounded: the run ends within its budget plus at most one event
        assert clock.t - t0 <= 35.0 + 10.0
        assert len(seen) <= 4
        assert not any(out["ledger"][lg]["complete"] for lg in LEAGUES)
        assert sum(out["ledger"][lg]["pending_left"] for lg in LEAGUES) == 12 - len(seen)
        for lg in LEAGUES:                              # never a partial file
            assert not (snapshots.snap_root() / lg / "results.json").exists()
        st = _stages()
        assert st["finished"] and st["stage_s"] == [] and st["ledger"]["nba"]["pending_left"] > 0
        runs = 1
        while not all(out["ledger"][lg]["complete"] for lg in LEAGUES):
            out = worker.cmd_results_ledger(_ns(budget_s=35.0), con)
            runs += 1
            assert runs < 10
        assert len(seen) == 12                          # every event read exactly once over all runs
    assert _live() == ref
    assert _stages()["finished"]


class Killed(BaseException):
    """A SIGKILL / timeout stand-in: not an Exception, nothing catches it."""


def test_killed_mid_run_resumes_without_rereading_and_ends_identical(world, tmp_path, monkeypatch):
    world(events=5)
    with store.opened() as con:
        ref = _full(con, tmp_path, "ref")
        real = snapshots._event_settlements
        n = []

        def dying(con_, ids):
            n.extend(ids)
            if len(n) == 4:
                raise Killed()
            return real(con_, ids)
        monkeypatch.setattr(snapshots, "_event_settlements", dying)
        with pytest.raises(Killed):
            worker.cmd_results_ledger(_ns(), con)
        st = _stages()
        assert not st["finished"]                       # the stages file says how far the killed run got
        assert sum(v["processed"] for v in st["ledger"].values()) == 3
        monkeypatch.setattr(snapshots, "_event_settlements", real)
        reads = []
        monkeypatch.setattr(snapshots, "_event_settlements", lambda c, ids: reads.extend(ids) or real(c, ids))
        out = worker.cmd_results_ledger(_ns(), con)
        assert len(reads) == 10 - 3                     # the 3 committed events are not read again
        assert all(out["ledger"][lg]["complete"] for lg in LEAGUES)
    assert _live() == ref


def test_a_small_budget_never_stalls_the_cold_fill(world, tmp_path, monkeypatch):
    """2x-season rehearsal 2026-12-11 (budget 150 s): once the reserve held back for not-yet-measured assemblies grew past
    the budget, every later run read 0 events - the fill stalled for good. A league's assembly is only held back when
    the league can finish its reads in this run, the per-event time comes from the checkpoint's history, and a run
    always reads at least one event while time is left."""
    world(events=6)
    clock = Clock()
    li = _li()
    monkeypatch.setattr(li, "UNMEASURED_S_PER_ROW", 0.5)      # reserves far over the budget, like the rehearsal's
    with store.opened() as con:
        ref = _full(con, tmp_path, "ref")
        seen = _slow_events(monkeypatch, clock, 10.0)
        out, runs = None, 0
        while out is None or not all(out["ledger"][lg]["complete"] for lg in LEAGUES):
            before = len(seen)
            t0 = clock.t
            out = worker.cmd_results_ledger(_ns(budget_s=60.0), con)
            runs += 1
            assert clock.t - t0 <= 60.0 + 10.0                 # still bounded
            pending = sum(out["ledger"][lg]["pending_left"] for lg in LEAGUES)
            assert len(seen) > before or pending == 0          # every run moves while events are pending
            assert runs < 20
        assert len(seen) == 12
    assert _live() == ref


def test_one_huge_league_does_not_starve_the_other(world, tmp_path, monkeypatch):
    world(nba_events=12, nfl_events=3)
    clock = Clock()
    with store.opened() as con:
        ref = _full(con, tmp_path, "ref")
        seen = _slow_events(monkeypatch, clock, 10.0)
        out = worker.cmd_results_ledger(_ns(budget_s=75.0), con)
        nfl_read = [e for e in seen if e.startswith("nfl:")]
        assert len(seen) <= 8                           # bounded
        assert len(nfl_read) == 3 and out["ledger"]["nfl"]["complete"]      # NFL done in the first run ...
        assert not out["ledger"]["nba"]["complete"] and out["ledger"]["nba"]["processed"] >= 3   # ... NBA moved too
        assert (snapshots.snap_root() / "nfl" / "results.json").read_bytes() == ref["nfl"]
        while not out["ledger"]["nba"]["complete"]:
            out = worker.cmd_results_ledger(_ns(budget_s=75.0), con)
    assert _live() == ref


def test_a_league_whose_event_read_fails_never_stops_the_other(world, tmp_path, monkeypatch):
    world(events=3)
    with store.opened() as con:
        ref = _full(con, tmp_path, "ref")
        real = snapshots._event_settlements

        def broken(con_, ids):
            if ids[0].startswith("nba:"):
                raise sqlite3.OperationalError("disk I/O error")
            return real(con_, ids)
        monkeypatch.setattr(snapshots, "_event_settlements", broken)
        out = worker.cmd_results_ledger(_ns(), con)
        assert "disk I/O error" in out["ledger"]["nba"]["error"] and not out["ledger"]["nba"]["complete"]
        assert out["ledger"]["nfl"]["complete"] and _stages()["finished"]
        assert not (snapshots.snap_root() / "nba" / "results.json").exists()
        monkeypatch.setattr(snapshots, "_event_settlements", real)
        out = worker.cmd_results_ledger(_ns(), con)
        assert out["ledger"]["nba"]["processed"] == 3 and out["ledger"]["nfl"]["processed"] == 0
    assert _live() == ref


# ---------------------------------------------------------------------------------------- invalid checkpoints
def test_corrupt_checkpoint_falls_back_to_a_full_rebuild(world, tmp_path):
    world(events=3)
    with store.opened() as con:
        worker.cmd_results_ledger(_ns(), con)
        _li().cache_path("nba").write_bytes(b"this is not a sqlite file" * 100)
        out = worker.cmd_results_ledger(_ns(), con)
        assert out["ledger"]["nba"]["reset"] == "corrupt" and out["ledger"]["nba"]["processed"] == 3
        assert out["ledger"]["nfl"]["reset"] is None and out["ledger"]["nfl"]["processed"] == 0
        assert _live() == _full(con, tmp_path, "a")


def test_stale_checkpoint_version_or_rules_fall_back_to_a_full_rebuild(world, tmp_path, monkeypatch):
    world(events=3)
    with store.opened() as con:
        worker.cmd_results_ledger(_ns(), con)
        c = sqlite3.connect(_li().cache_path("nfl"))
        c.execute("UPDATE meta SET v='li-0' WHERE k='version'")
        c.commit()
        c.close()
        out = worker.cmd_results_ledger(_ns(), con)
        assert out["ledger"]["nfl"]["reset"] == "version" and out["ledger"]["nfl"]["processed"] == 3
        assert out["ledger"]["nba"]["processed"] == 0
        assert _live() == _full(con, tmp_path, "b")
        # a rule the rows depend on changes (os-2 PrizePicks one-sided drop): every league re-reads
        monkeypatch.setenv("SPORTS_PP_ONESIDED", "1")
        monkeypatch.setenv("SPORTS_PP_ONESIDED_FROM", "2026-10-01T00:00:00Z")
        out = worker.cmd_results_ledger(_ns(), con)
        assert {lg: out["ledger"][lg]["reset"] for lg in LEAGUES} == {"nba": "config", "nfl": "config"}
        assert _live() == _full(con, tmp_path, "c")


def test_an_unreadable_cached_event_is_re_read_not_published(world, tmp_path):
    world(events=3)
    with store.opened() as con:
        worker.cmd_results_ledger(_ns(), con)
        ev = _events(con, "nba")[1]
        c = sqlite3.connect(_li().cache_path("nba"))
        c.execute("UPDATE ev SET rows = X'00ff00' WHERE ev = ?", (ev,))
        c.commit()
        c.close()
        before = (snapshots.snap_root() / "nba" / "results.json").stat().st_mtime_ns
        out = worker.cmd_results_ledger(_ns(), con)
        assert out["ledger"]["nba"]["bad_events"] == 1 and not out["ledger"]["nba"]["complete"]
        assert (snapshots.snap_root() / "nba" / "results.json").stat().st_mtime_ns == before   # old file kept
        out = worker.cmd_results_ledger(_ns(), con)
        assert out["ledger"]["nba"]["processed"] == 1 and out["ledger"]["nba"]["complete"]
        assert _live() == _full(con, tmp_path, "d")


# ---------------------------------------------------------------------------------------- manual full + job table
def test_full_flag_keeps_the_old_unbounded_rebuild(world, tmp_path):
    world(events=3)
    with store.opened() as con:
        out = worker.cmd_results_ledger(_ns(full=True, budget_s=1.0), con)
        assert out["results"] == {lg: snapshots.write_results(con, lg, base=tmp_path / "f") for lg in LEAGUES}
        assert not _li().cache_path("nba").exists()
    assert _stages()["mode"] == "full"


def test_cli_and_job_table(monkeypatch):
    with pytest.raises(SystemExit):
        worker.main(["results-ledger", "--help"])
    monkeypatch.setenv("SPORTS_CHILD_BUDGET_MB", "600")
    for mem in ("2048", "1024"):                        # Standard and Starter plans
        monkeypatch.setenv("SPORTS_MEMORY_MB", mem)
        rl = scheduler.default_jobs()["results-ledger"]
        argv = rl["argv"]
        assert argv[2:4] == ["sports.worker", "results-ledger"] and "--full" not in argv
        budget = float(argv[argv.index("--budget-s") + 1])
        # the budget covers the event reads AND the assembly; the rest of the timeout is the margin for one event,
        # the stage writes and process start / store open
        assert budget + _li().MARGIN_S <= rl["timeout_s"]
