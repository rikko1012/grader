"""fix-cs2-1220 D3 (settlement_lag warns only on rows that are not deliberate rule_pending holds) and DEF-4 (the admin lag
view serves its last complete report or a 202 pending with the reason, never a bare 503). Fixture rows are labelled test data."""
from datetime import datetime, timezone
import sqlite3
import threading

import pytest

from tests.test_audit13_site import site  # noqa: F401  (the shared live-server fixture)

import picklog
from forecast_feedback import lag_summary

NOW = datetime(2026, 12, 15, 1, tzinfo=timezone.utc)
HELD = ['{"rule_pending":{"rule":"forfeit_in_scope"}}', '{"rule_pending":{"rule":"forfeit_outside_scope"}}',
        '{"rule_pending":{"rule":"rename-lineup"},"unresolved":{"since":"x"}}']


def _db(monkeypatch, tmp_path, results):
    path = tmp_path / "picks.db"
    monkeypatch.setattr(picklog, "DB", path)
    monkeypatch.setattr(picklog, "_SCHEMA_OK", [False])
    con = picklog._db()
    try:
        for i, raw in enumerate(results):
            con.execute("INSERT INTO picks (key,logged_at,player,prop,line,status,test,match_start,match_slug,result)"
                        "VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (f"p{i}", "2026-12-13T09:00:00Z", "fixture", "kills", 11, "open", 2, "2026-12-14T10:00:00Z", "m", raw))
        con.commit()
    finally:
        con.close()
    return path


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    monkeypatch.setattr(lag_summary, "_LAST", {"report": None, "at": None})
    monkeypatch.delenv("CS2_LAG_VIEW_1220", raising=False)
    monkeypatch.delenv("CS2_LAG_SPLIT_1220", raising=False)


def test_classify_is_shared_and_rule_pending_wins_over_unresolved():
    assert lag_summary.classify(HELD[2]) == "other_rule_pending"
    assert lag_summary.classify('{"unresolved":{}}') == "unresolved"
    assert lag_summary.classify(None) == "awaiting_source_or_identity"
    assert lag_summary.classify("not json") == "unknown_payload"


def test_split_counts_the_same_rows_as_health(monkeypatch, tmp_path):
    path = _db(monkeypatch, tmp_path, HELD + [None, '{"unresolved":{}}', "[1]"])
    sp = lag_summary.split(path, now=NOW)
    assert sp["total"] == picklog.settlement_lag(NOW)["open_after_8h"] == 6
    assert sp["rule_pending"] == 3 and sp["needs_attention"] == 3
    assert sp["awaiting_source_or_identity"] == 1 and sp["unresolved_unheld"] == 1 and sp["unknown_payload"] == 1


def _health(monkeypatch):
    import server
    return lambda: server.ops_checks(now=NOW)["checks"]["settlement_lag"]


def test_health_ok_when_only_deliberate_holds_are_open(monkeypatch, tmp_path):
    _db(monkeypatch, tmp_path, HELD)
    lag = _health(monkeypatch)()
    assert lag["state"] == "ok" and lag["open_after_8h"] == 3 and lag["rule_pending"] == 3 and lag["needs_attention"] == 0


def test_health_warns_on_a_row_with_no_hold(monkeypatch, tmp_path):
    _db(monkeypatch, tmp_path, HELD + [None])
    lag = _health(monkeypatch)()
    assert lag["state"] == "warn" and lag["open_after_8h"] == 4 and lag["needs_attention"] == 1


def test_health_keeps_previous_rule_when_split_fails_or_disagrees(monkeypatch, tmp_path):
    _db(monkeypatch, tmp_path, HELD)
    health = _health(monkeypatch)

    def boom(*a, **kw):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(lag_summary, "split", boom)
    assert health()["state"] == "warn"
    monkeypatch.setattr(lag_summary, "split", lambda *a, **kw: {"total": 99, "rule_pending": 99, "needs_attention": 0})
    assert health()["state"] == "warn"


def test_health_rollback_flag(monkeypatch, tmp_path):
    _db(monkeypatch, tmp_path, HELD)
    monkeypatch.setenv("CS2_LAG_SPLIT_1220", "0")
    lag = _health(monkeypatch)()
    assert lag["state"] == "warn" and "needs_attention" not in lag


def test_view_complete_then_last_complete_on_failure(monkeypatch, tmp_path):
    path = _db(monkeypatch, tmp_path, HELD + [None])
    code, body = lag_summary.serve(path, now=NOW)
    assert code == 200 and body["state"] == "complete" and body["open_after_8h"] == 4

    def locked(*a, **kw):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(lag_summary, "read", locked)
    code, body = lag_summary.serve(path, now=NOW)
    assert code == 200 and body["state"] == "complete" and body["served"] == "last_complete"
    assert body["why"] == "OperationalError" and body["as_of"] and body["open_after_8h"] == 4


def test_view_pending_with_reason_when_nothing_complete_yet(monkeypatch, tmp_path):
    path = _db(monkeypatch, tmp_path, HELD)

    def slow(*a, **kw):
        raise TimeoutError("lag summary")

    monkeypatch.setattr(lag_summary, "read", slow)
    assert lag_summary.serve(path, now=NOW) == (202, {"state": "pending", "why": "TimeoutError"})


def test_view_never_stacks_reads(monkeypatch, tmp_path):
    path = _db(monkeypatch, tmp_path, HELD)
    assert lag_summary._GATE.acquire(blocking=False)
    try:
        assert lag_summary.serve(path, now=NOW) == (202, {"state": "pending", "why": "in_progress"})
    finally:
        lag_summary._GATE.release()


def test_view_does_not_cache_capped_states(monkeypatch, tmp_path):
    path = _db(monkeypatch, tmp_path, HELD)
    monkeypatch.setattr(lag_summary, "read", lambda *a, **kw: {"state": "too_many_rows"})
    assert lag_summary.serve(path, now=NOW) == (200, {"state": "too_many_rows"})
    assert lag_summary._LAST["report"] is None


def test_view_uses_longer_lock_wait_and_budget(monkeypatch, tmp_path):
    path = _db(monkeypatch, tmp_path, HELD)
    seen = {}
    real = lag_summary._rows

    def spy(p, now, budget, timeout):
        seen.update(budget=budget, timeout=timeout)
        return real(p, now, budget, timeout)

    monkeypatch.setattr(lag_summary, "_rows", spy)
    assert lag_summary.serve(path, now=NOW)[0] == 200
    assert seen == {"budget": lag_summary.VIEW_BUDGET_S, "timeout": lag_summary.VIEW_TIMEOUT_S}
    assert lag_summary.VIEW_TIMEOUT_S >= 1.0 and lag_summary.VIEW_BUDGET_S >= 3.0


def test_view_rollback_flag_restores_503(monkeypatch, tmp_path):
    path = _db(monkeypatch, tmp_path, HELD)
    monkeypatch.setenv("CS2_LAG_VIEW_1220", "0")
    monkeypatch.setattr(lag_summary, "read", lambda *a, **kw: (_ for _ in ()).throw(TimeoutError("x")))
    assert lag_summary.serve(path, now=NOW) == (503, {"state": "unavailable"})


def test_view_under_concurrent_admin_calls(monkeypatch, tmp_path):
    path = _db(monkeypatch, tmp_path, HELD + [None])
    out = []
    threads = [threading.Thread(target=lambda: out.append(lag_summary.serve(path, now=NOW)[0])) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(out) == 20 and set(out) <= {200, 202} and 503 not in out


def test_route_answers_202_pending_not_503_then_last_complete(site, monkeypatch, tmp_path):  # noqa: F811
    import server
    from tests.test_audit13_site import get
    monkeypatch.setattr(server, "ADMIN_TOKEN", "tok123")
    _db(monkeypatch, tmp_path, HELD + [None])
    real = lag_summary.read

    def locked(*a, **kw):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(lag_summary, "read", locked)
    h = get("/admin/unresolved.json?view=lag", headers={"X-Admin-Token": "tok123"})
    assert h.code == 202 and h.body() == {"state": "pending", "why": "OperationalError"}
    monkeypatch.setattr(lag_summary, "read", lambda *a, **kw: real(*a, **dict(kw, now=NOW)))
    h = get("/admin/unresolved.json?view=lag", headers={"X-Admin-Token": "tok123"})
    assert h.code == 200 and h.body()["state"] == "complete" and h.body()["open_after_8h"] == 4
    monkeypatch.setattr(lag_summary, "read", locked)
    h = get("/admin/unresolved.json?view=lag", headers={"X-Admin-Token": "tok123"})
    assert h.code == 200 and h.body()["served"] == "last_complete" and h.body()["why"] == "OperationalError"
    assert get("/admin/unresolved.json?view=lag").code == 404
