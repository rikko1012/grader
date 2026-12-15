"""audit-1215 sportsmodel cluster: forward saved inputs, per-league isolation, quote sighting time, snapshot current
offers. No network; test fixtures only."""
import gc
import sqlite3

import pytest

from sports import config, store
from sports.model import forward
from sports.tests.test_fwd_league_order import harness  # noqa: F401 - fixture
from sports.tests.test_fwd_speed_1212 import AT, _run, world  # noqa: F401 - fixture


class Killed(BaseException):
    """Stands in for the scheduler's SIGKILL at the 900 s timeout."""


def _inputs():
    con = sqlite3.connect(config.DATA_DIR / "model" / "forecasts.db")
    try:
        return {r[0]: tuple(r)[1:-1] for r in con.execute("SELECT * FROM inputs ORDER BY forecast_id")}   # - wall clock
    finally:
        con.close()


def _forecasts(scon):
    return {fc.forecast_id: fc.forecast_at for _, fc in store.forecasts(scon)}


# ------------------------------------------------------------------------------------------ #0 saved inputs heal
def test_0_a_lost_inputs_row_is_written_again_with_the_stored_forecast_time(world, tmp_path, monkeypatch):
    hcon, make = world
    monkeypatch.setenv("SPORTS_AUDIT1215_INPUTS_HEAL", "1")
    scon = make(tmp_path / "canonical.db")
    _run(scon, hcon, monkeypatch)
    want = _inputs()
    fcs = _forecasts(scon)
    assert want and set(want) == set(fcs)
    lost = sorted(want)[::3]
    con = sqlite3.connect(config.DATA_DIR / "model" / "forecasts.db")
    con.executemany("DELETE FROM inputs WHERE forecast_id = ?", [(f,) for f in lost])
    con.commit()
    con.close()
    res = _run(scon, hcon, monkeypatch, "2026-01-31T21:05:00Z")      # same inputs: every forecast 'unchanged'
    assert sum(res["unchanged"].values()) == len(fcs) and not sum(res["written"].values())
    got = _inputs()
    assert got == want                                               # each row back, stored forecast_at, same bytes
    assert all(got[f][5] == fcs[f] == AT for f in lost)
    assert _forecasts(scon) == fcs                                   # no forecast written or changed


def _killed_mid_market(world, tmp_path, monkeypatch):
    """Batch size 3, the 8th forecast put killed (two batch commits inside the first market) -> (scon, stored, want)."""
    hcon, make = world
    clean = make(tmp_path / "clean.db")
    _run(clean, hcon, monkeypatch)
    want = _inputs()
    clean.close()
    (config.DATA_DIR / "model" / "forecasts.db").unlink()
    for x in ("-wal", "-shm"):
        p = config.DATA_DIR / "model" / ("forecasts.db" + x)
        if p.exists():
            p.unlink()
    monkeypatch.setenv("SPORTS_FORECAST_PUT_BATCH", "3")
    scon = make(tmp_path / "canonical.db")
    real, n = store.put, {"puts": 0}

    def put(con, rec, known_at=None, commit=True):
        if rec.KIND == "forecast":
            n["puts"] += 1
            if n["puts"] == 8:                                       # after two batch commits, inside the market
                raise Killed()
        return real(con, rec, known_at=known_at, commit=commit)
    monkeypatch.setattr(store, "put", put)
    with pytest.raises(Killed):
        _run(scon, hcon, monkeypatch)
    scon.rollback()                                                  # the kill drops the open batch ...
    gc.collect()                                                     # ... and the inputs connection's open writes
    stored = _forecasts(scon)
    assert len(stored) == 6
    monkeypatch.setattr(store, "put", real)
    return scon, stored, want


def test_0_flag_off_a_run_killed_mid_market_keeps_mains_per_market_inputs_commit(world, tmp_path, monkeypatch):
    monkeypatch.delenv("SPORTS_AUDIT1215_INPUTS_HEAL", raising=False)
    scon, stored, want = _killed_mid_market(world, tmp_path, monkeypatch)
    assert not set(stored) & set(_inputs())              # main: inputs only with the market's own commit - none survive
    scon.close()


def test_0_a_run_killed_mid_market_leaves_no_forecast_without_inputs_after_the_next_run(world, tmp_path, monkeypatch):
    hcon, make = world
    monkeypatch.setenv("SPORTS_AUDIT1215_INPUTS_HEAL", "1")
    scon, stored, want = _killed_mid_market(world, tmp_path, monkeypatch)
    assert set(stored) <= set(_inputs())                 # flag on: inputs committed with each batch, the trigger's own too
    _run(scon, hcon, monkeypatch, "2026-01-31T21:05:00Z")
    got = _inputs()
    assert set(got) == set(_forecasts(scon))                          # every stored forecast has its saved inputs
    assert {k: v for k, v in got.items() if k in want} == {k: v for k, v in want.items() if k in got}


# ------------------------------------------------------------------------------------- #21 one league's exception
def test_21_an_exception_in_one_league_still_forecasts_the_other_and_publishes(harness, monkeypatch):
    from sports.model import fwd, pipeline
    calls, _ = harness
    snaps = []
    monkeypatch.setattr(pipeline, "write_snapshot", lambda **k: snaps.append(k) or {"leagues": {}})
    real = forward.forecast_league

    def league(scon, hcon, lg, forecast_at=None, log=None):
        if lg == "nba":
            calls.append("forecast nba")
            scon.execute("CREATE TABLE IF NOT EXISTS half (x)")
            scon.execute("BEGIN")
            scon.execute("INSERT INTO half VALUES (1)")              # an open batch when it raises
            raise sqlite3.OperationalError("database is locked")
        return real(scon, hcon, lg, forecast_at=forecast_at, log=log)
    monkeypatch.setattr(forward, "forecast_league", league)
    for _ in range(2):                                   # main: NBA first (raises, NFL never runs), then NFL first
        calls.clear()                                    # but NBA last raises before the snapshot - never published
        with pytest.raises(sqlite3.OperationalError):
            fwd.run(["nba", "nfl"], log=lambda *x: None)
        assert "forecast nfl" in calls and "forecast nba" in calls
    assert len(snaps) == 2                               # published on every run
    st = fwd.league_stamps()
    assert st["nfl"]["ok_at"] and "ok_at" not in st["nba"] and "database is locked" in st["nba"]["error"]
    assert st["_run"]["complete"] is False                # follow-up: a league that raised = the run is not complete
    import json
    rec = json.loads(fwd.run_record_path().read_text(encoding="utf-8"))
    assert "database is locked" in rec["leagues"]["nba"]["error"] and rec["leagues"]["nfl"]["error"] is None


def test_21_a_failed_league_keeps_the_last_good_runs_forecast_time_and_reasons(harness, monkeypatch):
    import json

    from sports import snapshots
    from sports.model import fwd, pipeline
    calls, _ = harness
    monkeypatch.setattr(pipeline, "write_snapshot", lambda **k: {"leagues": {}})
    state = {"fail": set(), "n": 0}

    def league(scon, hcon, lg, forecast_at=None, log=None):
        calls.append(f"forecast {lg}")
        if lg in state["fail"]:
            raise RuntimeError("one odd offer")
        state["n"] += 1
        return {"league": lg, "forecast_at": f"2026-12-15T0{state['n']}:00:00Z", "written": {},
                "why_none": {f"{lg}:e|{lg}:p|points": "no played games in the player history"}}
    monkeypatch.setattr(forward, "forecast_league", league)
    fwd.run(["nba", "nfl"], log=lambda *x: None)
    good = {lg: snapshots.forward_run(lg) for lg in ("nba", "nfl")}
    assert good["nba"]["forecast_at"] and good["nba"]["why_none"]
    assert fwd.league_stamps()["_run"]["complete"] is True
    state["fail"] = {"nba"}
    for _ in range(2):                                   # a failed run, then a second one (a carry of a carry)
        with pytest.raises(RuntimeError):
            fwd.run(["nba", "nfl"], log=lambda *x: None)
        run = snapshots.forward_run("nba")
        assert run["forecast_at"] == good["nba"]["forecast_at"] and run["why_none"] == good["nba"]["why_none"]
        assert snapshots.forward_run("nfl")["forecast_at"] > good["nfl"]["forecast_at"]    # the other league moved on
        rec = json.loads(fwd.run_record_path().read_text(encoding="utf-8"))
        assert "one odd offer" in rec["leagues"]["nba"]["error"]
        assert fwd.league_stamps()["_run"]["complete"] is False
    row = {"event_id": "nba:e", "player_id": "nba:p", "stat": "points", "capability": "supported"}
    assert snapshots.no_forecast_reason(row, {"gradable": True}, snapshots.forward_run("nba")) == \
        "No Grader forecast: no played games in the player history"       # base: 'No forecast run yet'


def test_21_a_first_ever_run_with_a_failed_league_has_no_previous_record_to_carry(harness, monkeypatch):
    from sports import snapshots
    from sports.model import fwd
    real = forward.forecast_league

    def league(scon, hcon, lg, forecast_at=None, log=None):
        if lg == "nba":
            raise RuntimeError("one odd offer")
        return real(scon, hcon, lg, forecast_at=forecast_at, log=log)
    monkeypatch.setattr(forward, "forecast_league", league)
    assert fwd.last_run() is None
    with pytest.raises(RuntimeError):
        fwd.run(["nba", "nfl"], log=lambda *x: None)
    run = snapshots.forward_run("nba")
    assert run["forecast_at"] is None and run["why_none"] == {}             # nothing earlier to keep
    assert snapshots.forward_run("nfl")["forecast_at"]


# ------------------------------------------------------------------------------- #45 re-sighted after forecast time
def _fd(observed_at):
    from sports.contracts import SideQuote
    from sports.tests import helpers as h
    return h.offer(platform="fanduel", oid="fd:1", line=24.5, observed_at=observed_at,
                   sides=(SideQuote("over", True, "decimal", price=1.9), SideQuote("under", True, "decimal", price=1.9)))


def test_45_a_quote_re_sighted_after_the_forecast_time_is_judged_by_its_first_sighting_only_with_the_flag(monkeypatch):
    from sports.model import market
    from sports.tests import helpers as h
    ev = h.event(start="2026-10-23T23:00:00Z")
    fat = "2026-10-23T12:00:00Z"
    q = _fd("2026-10-23T11:58:00Z")                                     # known 2 min before the forecast
    monkeypatch.delenv("SPORTS_AUDIT1215_QUOTE_SEEN", raising=False)
    assert market.quote_prob(q, ev, fat, "2026-10-23T12:00:25Z") == (None, "quote observed after forecast time")
    monkeypatch.setenv("SPORTS_AUDIT1215_QUOTE_SEEN", "1")
    p, why = market.quote_prob(q, ev, fat, "2026-10-23T12:00:25Z")
    assert why is None and abs(p - 0.5) < 1e-9
    assert market.quote_prob(_fd("2026-10-23T12:00:10Z"), ev, fat, "2026-10-23T12:00:25Z") == \
        (None, "quote observed after forecast time")                    # first seen after: still refused
    old = _fd("2026-10-23T11:30:00Z")                                   # first sighting 30 min old: no later one used
    assert market.quote_prob(old, ev, fat, "2026-10-23T12:00:25Z")[1] == "older than 15 min"


def test_45_flag_off_answers_are_identical(monkeypatch):
    from sports.model import market
    from sports.tests import helpers as h
    ev = h.event(start="2026-10-23T23:00:00Z")
    fat = "2026-10-23T12:00:00Z"
    cases = [(_fd(o), s) for o in ("2026-10-23T11:30:00Z", "2026-10-23T11:58:00Z", "2026-10-23T12:00:10Z")
             for s in (None, "2026-10-23T11:59:00Z", "2026-10-23T12:00:25Z", "2026-10-23T23:30:00Z")]
    monkeypatch.delenv("SPORTS_AUDIT1215_QUOTE_SEEN", raising=False)
    unset = [market.quote_prob(q, ev, fat, s) for q, s in cases]
    for v in ("0", "", "off"):
        monkeypatch.setenv("SPORTS_AUDIT1215_QUOTE_SEEN", v)
        assert [market.quote_prob(q, ev, fat, s) for q, s in cases] == unset
    monkeypatch.setenv("SPORTS_AUDIT1215_QUOTE_SEEN", "1")
    on = [market.quote_prob(q, ev, fat, s) for q, s in cases]
    # only quotes known before the forecast and re-sighted after it change; the two now priced were first seen 2 min
    # before it (the later sighting - after the forecast, even after the start - is not known at forecast time)
    assert [i for i, (a, b) in enumerate(zip(unset, on)) if a != b] == [2, 3, 6, 7]
    assert [i for i, (a, b) in enumerate(zip(unset, on)) if a[0] != b[0]] == [6, 7]
    assert all(a == b for a, b in zip(unset, on) if a[0] is not None)


# ------------------------------------------------------------------------- #58 current offers of the published snapshot
@pytest.mark.parametrize("fast", ["1", "0"])
def test_58_an_offer_whose_newest_revision_moved_event_is_not_current_on_its_old_event(fast, monkeypatch):
    from contextlib import closing
    from dataclasses import replace

    from sports.model import pipeline
    from sports.tests import helpers as h
    from sports.tests.test_line_correctness import at
    if fast == "0":
        monkeypatch.setenv("SPORTS_FORWARD_READ_1213", "0")
    else:
        monkeypatch.delenv("SPORTS_FORWARD_READ_1213", raising=False)
    with closing(store.connect()) as c:
        base = h.offer()
        e1, e2 = base.event_id, "nba:espn:2"
        stay = store.put(c, at(replace(base, offer_id="stay"), 0))["record_id"]
        store.put(c, at(replace(base, offer_id="moving"), 0))
        moved = store.put(c, at(replace(base, offer_id="moving", event_id=e2), 2))["record_id"]
        store.put(c, at(replace(base, offer_id="back"), 0))
        store.put(c, at(replace(base, offer_id="back", event_id=e2), 3))
        back = store.put(c, at(replace(base, offer_id="back", line=6), 4))["record_id"]     # on e1 again
        assert pipeline.current_offer_ids(c, "nba", [e1]) == {stay, back}     # main: + the old 'moving' revision
        assert pipeline.current_offer_ids(c, "nba", [e2]) == {moved}          # main: + the old 'back' revision
        assert pipeline.current_offer_ids(c, "nba", [e1, e2]) == {stay, back, moved}
        assert pipeline.current_offer_ids(c, "nba", [e1] + ["nba:espn:miss"] * 399 + [e2]) == {stay, back, moved}


def test_21_a_failed_real_league_releases_its_inputs_write_lock_before_the_next_league(world, tmp_path, monkeypatch):
    from sports.model import fwd
    hcon, make = world
    monkeypatch.setenv("SPORTS_AUDIT1215_INPUTS_HEAL", "1")      # the last assert: inputs of the rolled-back batch
    monkeypatch.setenv("SPORTS_FORECAST_PUT_BATCH", "3")
    monkeypatch.setattr(store, "now_utc", lambda: AT)
    scon = make(tmp_path / "canonical.db")
    real, n = store.put, {"puts": 0}

    def put(con, rec, known_at=None, commit=True):
        if rec.KIND == "forecast":
            n["puts"] += 1
            if n["puts"] == 8:                                       # inputs of forecasts 6-7 pending on forecasts.db
                raise RuntimeError("one odd offer")
        return real(con, rec, known_at=known_at, commit=commit)
    monkeypatch.setattr(store, "put", put)
    failed = []
    r = fwd._forecast_league(forward, scon, hcon, "nba", AT, lambda *x: None, failed)
    assert r == {"error": "RuntimeError: one odd offer"} and len(failed) == 1 and not scon.in_transaction
    other = sqlite3.connect(config.DATA_DIR / "model" / "forecasts.db", timeout=0.5)
    other.execute("BEGIN IMMEDIATE")                                 # the next league can write its saved inputs
    other.rollback()
    other.close()
    monkeypatch.setattr(store, "put", real)
    assert "error" not in fwd._forecast_league(forward, scon, hcon, "nba", "2026-01-31T21:05:00Z", lambda *x: None, [])
    assert set(_inputs()) == set(_forecasts(scon))                   # every stored forecast has its saved inputs
    scon.close()


@pytest.mark.parametrize("val", [None, "0", "", "off"])
def test_0_flag_off_no_lost_inputs_row_is_written_again(world, tmp_path, monkeypatch, val):
    hcon, make = world
    if val is None:
        monkeypatch.delenv("SPORTS_AUDIT1215_INPUTS_HEAL", raising=False)
    else:
        monkeypatch.setenv("SPORTS_AUDIT1215_INPUTS_HEAL", val)
    scon = make(tmp_path / "canonical.db")
    _run(scon, hcon, monkeypatch)
    want = _inputs()
    fcs = _forecasts(scon)
    lost = sorted(want)[::3]
    con = sqlite3.connect(config.DATA_DIR / "model" / "forecasts.db")
    con.executemany("DELETE FROM inputs WHERE forecast_id = ?", [(f,) for f in lost])
    con.commit()
    con.close()
    import sys
    reads = []
    real_get = store.get

    def get(*a, **k):
        if sys._getframe(1).f_code.co_name == "_missing_inputs_at":          # the heal's read of the stored forecast
            reads.append(a[1])
        return real_get(*a, **k)
    monkeypatch.setattr(store, "get", get)
    res = _run(scon, hcon, monkeypatch, "2026-01-31T21:05:00Z")
    healed_reads = list(reads)
    monkeypatch.setattr(store, "get", real_get)
    assert sum(res["unchanged"].values()) == len(fcs) and not sum(res["written"].values())
    assert _inputs() == {k: v for k, v in want.items() if k not in lost}    # base: the lost rows stay lost
    assert _forecasts(scon) == fcs and not healed_reads                     # no heal read either


def _nba8_world(tmp_path, monkeypatch):
    from sports import capabilities
    from sports.tests.test_nba_stats8 import _pra_offer
    from sports.tests.test_nba_stats8 import _world as world8
    from sports.tests.test_model import _store_world
    monkeypatch.setenv("NBA_STATS8", "1")
    monkeypatch.setattr(capabilities, "NBA_STATS8_PASSED", frozenset({"pra"}))
    hcon = world8(tmp_path, monkeypatch)
    scon = store.connect(tmp_path / "canonical.db")
    _store_world(scon)
    _pra_offer(scon)
    return hcon, scon


@pytest.mark.parametrize("heal", ["1", None])
def test_0_nba8_lost_inputs_row_is_healed_only_with_the_flag(tmp_path, monkeypatch, heal):
    if heal:
        monkeypatch.setenv("SPORTS_AUDIT1215_INPUTS_HEAL", heal)
    else:
        monkeypatch.delenv("SPORTS_AUDIT1215_INPUTS_HEAL", raising=False)
    hcon, scon = _nba8_world(tmp_path, monkeypatch)
    _run(scon, hcon, monkeypatch)
    fc = [f for _, f in store.forecasts(scon, model_version="nba8-1")]
    assert len(fc) == 1
    fid = fc[0].forecast_id
    want = _inputs()
    assert fid in want and want[fid][0] == "nba8-1"
    con = sqlite3.connect(config.DATA_DIR / "model" / "forecasts.db")
    con.execute("DELETE FROM inputs WHERE forecast_id = ?", (fid,))
    con.commit()
    con.close()
    res = _run(scon, hcon, monkeypatch, "2026-01-31T21:05:00Z")
    assert res["unchanged"].get("nba8-1") == 1 and not res["written"].get("nba8-1")
    got = _inputs()
    if heal:
        assert got == want and got[fid][5] == fc[0].forecast_at == AT     # back with the stored forecast time
    else:
        assert fid not in got and got == {k: v for k, v in want.items() if k != fid}
    scon.close()
