"""Exercise the no-delta pass that previously stranded current NBA offer controls."""

from contextlib import closing
from types import SimpleNamespace
import sqlite3

from sports import store
from sports.model import forward, fwdrec, n8r1, nba8
from sports.tests.test_n8r1_1214 import AT, PLAYER, EVENT, START, _controls, _context
from forecast_feedback import opportunity as op, workload_evidence as evidence
from scripts import opportunity_report


def scan(ctx, monkeypatch, timestamp="2026-12-15T18:03:00Z"):
    parent, upcoming, path, offers = ctx
    parent.forecast_at = timestamp
    monkeypatch.setattr(fwdrec, "_now", lambda: timestamp)
    pending = []
    counts = forward._nba8_shadow(
        None,
        None,
        timestamp,
        {(EVENT, PLAYER): PLAYER},
        {EVENT: SimpleNamespace(start_utc=START)},
        path=path,
        rechecked=pending,
    )
    assert counts["written"] == 0 and counts["already_recorded"] == 8
    return pending


def test_unchanged_controls_get_one_new_comparison_no_rewriting_old_rows(tmp_path, monkeypatch):
    ctx = _controls(tmp_path, monkeypatch)
    parent, upcoming, path, _ = ctx
    with closing(sqlite3.connect(path)) as con:
        before = con.execute("SELECT * FROM shadow_forecasts ORDER BY shadow_id").fetchall()
    todo = scan(ctx, monkeypatch)
    # No current insert and no fresh proof must still mean no capture.
    assert not n8r1.run(parent, upcoming, path=path)["written"]
    assert len(todo) == 8
    stats = n8r1.run(parent, upcoming, path=path, rechecked=todo)
    assert stats["written"] == 8 and stats["recomputed"] == 8
    assert stats["rechecks"] == 8 and stats["recheck_deferred"] == 0
    code, page = evidence.response(tmp_path, "nba", {"basis": "history"})
    assert code == 200 and len(page["rows"]) == 8
    report = opportunity_report.evaluate([page], now=op.ts(START))
    assert report["selected"] == 8
    for f in page["rows"]:
        r = f["row"]
        assert r["baseline_at"] == r["issued"] == parent.forecast_at
        assert r["stored_control_at"] == AT
        assert r["baseline_forecast_id"] in {x[0] for x in before}
        assert r["first_observation"] and r["control"] == "research"
    todo = scan(ctx, monkeypatch, "2026-12-15T18:04:00Z")
    assert n8r1.run(parent, upcoming, path=path, rechecked=todo)["unchanged"] == 8
    parent._core[(EVENT, PLAYER)] = _context(m=18)
    todo = scan(ctx, monkeypatch, "2026-12-15T18:05:00Z")
    assert n8r1.run(parent, upcoming, path=path, rechecked=todo)["written"] == 8
    with closing(sqlite3.connect(path)) as con:
        assert before == con.execute("SELECT * FROM shadow_forecasts ORDER BY shadow_id").fetchall()
        assert con.execute("SELECT count(*) FROM n8r1_rows").fetchone()[0] == 16
    page = evidence.response(tmp_path, "nba", {"basis": "history"})[1]
    after = opportunity_report.evaluate([page], now=op.ts(START))
    assert after["selected"] == 8 and after["excluded"] == {"later_revision": 8}


def test_abstain_on_changed_role_identity_start_and_timestamps(tmp_path, monkeypatch):
    ctx = _controls(tmp_path, monkeypatch)
    parent, upcoming, path, offers = ctx
    pending = scan(ctx, monkeypatch)
    offers["pra"].line = 44.5
    offers["pa"].event_id = "changed"
    offers["pr"].promotional = True
    offers["stocks"].player_id = "other"
    offers["ra"].scope = "q1"
    monkeypatch.setattr(
        store,
        "row_meta",
        lambda _, rid: dict(
            observed_at=AT, revision=2, last_seen_at="2026-12-15T16:00:00Z" if rid == "steals" else AT
        ),
    )
    with closing(sqlite3.connect(path)) as con:
        con.execute("UPDATE shadow_forecasts SET projection_mean=99 WHERE stat='turnovers'")
        con.commit()
    result = n8r1.run(parent, upcoming, path=path, rechecked=pending)
    assert result["written"] == 1
    # An inspected control can be ineligible without still awaiting inspection.
    assert result["rechecks"] == 8 and result["recheck_deferred"] == 0
    rows = evidence.response(tmp_path, "nba", {"basis": "history"})[1]["rows"]
    assert rows[0]["row"]["stat"] == "blocks"
    parent.forecast_at = "2026-12-15T18:05:00Z"
    assert not n8r1.run(parent, upcoming, path=path, rechecked=pending)["written"]


def test_late_receipt_future_and_stale_evidence(tmp_path, monkeypatch):
    ctx = _controls(tmp_path, monkeypatch)
    parent, upcoming, path, _ = ctx
    todo = scan(ctx, monkeypatch)
    for stamp in ("2026-12-15T18:03:21Z", "2026-12-15T17:46:50Z", "unverified"):
        monkeypatch.setattr(
            store, "row_meta", lambda _, rid: dict(observed_at=AT, last_seen_at=stamp, revision=2)
        )
        assert not n8r1.run(parent, upcoming, path=path, rechecked=todo)["written"]
    monkeypatch.setattr(store, "row_meta", lambda _, rid: dict(observed_at=AT, last_seen_at=AT, revision=2))
    monkeypatch.setattr(fwdrec, "_now", lambda: START)
    assert not n8r1.run(parent, upcoming, path=path, rechecked=todo)["written"]


def test_recheck_cycles_all_eight_when_limited(tmp_path, monkeypatch):
    ctx = _controls(tmp_path, monkeypatch)
    parent, upcoming, path, _ = ctx
    monkeypatch.setattr(n8r1, "MAX_RECORDS", 3)
    for minute in range(3, 7):
        pending = scan(ctx, monkeypatch, "2026-12-15T18:0%d:00Z" % minute)
        result = n8r1.run(parent, upcoming, path=path, rechecked=pending)
        assert result["rechecks"] == 8 and result["recomputed"] == 3
        assert result["recheck_deferred"] == 5
    page = evidence.response(tmp_path, "nba", {"basis": "history"})[1]
    assert {r["row"]["stat"] for r in page["rows"]} == set(nba8.MARKETS)
    assert len(page["rows"]) == 8


def test_unvisited_rechecks_are_counted_once_when_budget_expires(tmp_path, monkeypatch):
    ctx = _controls(tmp_path, monkeypatch)
    parent, upcoming, path, _ = ctx
    pending = scan(ctx, monkeypatch)
    timeout = n8r1.run(parent, upcoming, path=path, rechecked=pending, budget=0)
    assert timeout["rechecks"] == timeout["recheck_deferred"] == 8
    assert timeout["written"] == timeout["recomputed"] == 0
    resumed = n8r1.run(parent, upcoming, path=path, rechecked=pending)
    assert resumed["written"] == resumed["recomputed"] == 8
    assert resumed["recheck_deferred"] == 0


def test_timings_have_only_bounded_counters():
    from sports.model import fwd

    counters = fwd._workload_counts(
        dict(
            phase_seconds={"books": 0.21, "player": "name", "distribution": float("nan")},
            shadow_n8r1=dict(recomputed=32, stale_control=2, skipped_limit=0, errors="private", unchanged=-1),
            written={"sm-1": 6, "other": 2},
            unknown={"abc": 456},
        )
    )
    assert counters == {
        "phase_seconds": {"books": 0.21},
        "shadow_n8r1": {"recomputed": 32, "stale_control": 2, "skipped_limit": 0},
        "written": {"sm-1": 6},
    }


def test_control_already_compared_is_not_recounted_on_reconfirmation(tmp_path, monkeypatch):
    ctx = _controls(tmp_path, monkeypatch)
    parent, upcoming, path, _ = ctx
    assert n8r1.run(parent, upcoming, path=path)["written"] == 8
    todo = scan(ctx, monkeypatch)
    assert n8r1.run(parent, upcoming, path=path, rechecked=todo)["unchanged"] == 8
    with closing(sqlite3.connect(path)) as con:
        assert con.execute("SELECT count(*) FROM n8r1_rows").fetchone()[0] == 8


def test_no_rechecks_when_disabled(tmp_path, monkeypatch):
    ctx = _controls(tmp_path, monkeypatch)
    monkeypatch.setenv("SPORTS_NBA8_RECHECK", "0")
    assert scan(ctx, monkeypatch) == []
