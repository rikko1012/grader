"""Read-only CS2 settlement evidence. Test fixtures use synthetic handles and no member or provider records."""
from datetime import datetime, timezone
import json
import sqlite3

import pytest

import picklog
from forecast_feedback import lag_summary as lag


NOW = datetime(2026, 12, 26, 6, 20, tzinfo=timezone.utc)
OLD = "2026-12-01T11:12:13Z"
NEW = "2026-12-24T12:34:56Z"
FIXTURE = "hltv-1234567"


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "picks #1.db"
    monkeypatch.setattr(picklog, "DB", path)
    monkeypatch.setattr(picklog, "_SCHEMA_OK", [False])
    monkeypatch.setattr(lag, "_LAST", {"report": None, "at": None})
    monkeypatch.delenv("CS2_LAG_SPLIT_1220", raising=False)
    monkeypatch.delenv("CS2_LAG_VIEW_1220", raising=False)
    con = picklog._db()
    con.close()
    return path


def add(path, n=1, *, nick="PlayerOne", start=NEW, stage=None, test=2, match=FIXTURE, status="open", prop="hs", scope="12"):
    payload = None if stage is None else (
        "{broken" if stage == "broken" else json.dumps(
            {"unresolved": {"reason": "private"}} if stage == "unresolved" else
            {"rule_pending": {"rule": stage, "reason": "private"}, "unresolved": {"reason": "private"}}))
    con = sqlite3.connect(path)
    try:
        con.executemany("""INSERT INTO picks(player,team,logged_at,match_slug,match_start,status,test,book,scope,prop,line,pick,result)
                           VALUES (?, 'private team', 'private timestamp', ?, ?, ?, ?, 'private book', ?, ?, 333.5, 'More', ?)""",
                        [(nick, match, start, status, test, scope, prop, payload)] * n)
        con.commit()
    finally:
        con.close()


def health(monkeypatch):
    import server
    monkeypatch.setattr(server.underdog, "board", lambda *a, **kw: {})
    monkeypatch.setattr(server.prizepicks, "board", lambda *a, **kw: {})
    return server.ops_checks(now=NOW)["checks"]["settlement_lag"]


def test_the_two_sixties_are_different_and_all_the_counts_share_one_read(db, monkeypatch):
    add(db, 48, start=OLD, stage="forfeit_in_scope", match="a")
    add(db, 12, start=OLD, stage="forfeit_outside_scope", match="b")
    add(db, 23, stage="forfeit_outside_scope", match="c")
    add(db, 48)
    add(db, 12, test=0)
    add(db, 3, test=1)
    add(db, 2, status="settled")
    add(db, 7, start="2026-12-25T22:20:00Z")
    expected = picklog.settlement_lag(NOW)
    previous = db.read_bytes()
    statements, connect = [], sqlite3.connect

    def traced(*args, **kwargs):
        con = connect(*args, **kwargs)
        con.set_trace_callback(lambda sql: statements.append(sql) if "from picks " in sql.lower() else None)
        return con

    monkeypatch.setattr(sqlite3, "connect", traced)
    row = health(monkeypatch)
    assert len(statements) == 1
    assert {k: row[k] for k in expected} == expected
    assert row["state"] == "warn" and row["split_status"] == "complete"
    assert row["rule_pending"] == 83 and row["needs_attention"] == 60
    assert (row["unresolved"], row["overdue_held"], row["overdue_unheld"]) == (60, 60, 0)
    assert (row["attention_board"], row["attention_member"]) == (48, 12)
    assert row["awaiting_source_or_identity"] == 60
    assert not any(v in json.dumps(row) for v in ("private", "PlayerOne", FIXTURE))
    assert db.read_bytes() == previous


def test_current_admin_totals_include_age_cross_tab_and_do_not_depend_on_an_unresolved_marker(db):
    add(db, 2, start=OLD)
    add(db, 3, start=OLD, stage="forfeit_in_scope")
    add(db, stage="broken")
    add(db, stage="unresolved")
    report = lag.read(db, now=NOW)
    summary = report["summary"]
    assert report["state"] == "complete" and summary["needs_attention"] == 4
    assert summary["overdue_held"] == 3 and summary["overdue_unheld"] == 2
    assert summary["unresolved_unheld"] == 1 and summary["unknown_payload"] == 1
    assert sum(g["rows"] for g in report["groups"]) == summary["total"] == 7


def test_no_racing_second_read_when_the_admin_view_already_has_the_gate(db, monkeypatch):
    add(db, stage="forfeit_in_scope")
    with lag._GATE:
        row = health(monkeypatch)
    assert row["state"] == "warn" and row["split_status"] == "in_progress"
    assert "needs_attention" not in row and "open_after_8h" not in row


def test_timeout_is_visible_without_a_second_unbounded_scan_or_a_false_all_clear(db, monkeypatch):
    add(db, 2)
    calls = []

    def slow(*args, **kwargs):
        calls.append(1)
        raise TimeoutError("private")

    monkeypatch.setattr(lag, "_rows", slow)
    monkeypatch.setattr(picklog, "settlement_lag", lambda *a: pytest.fail("unexpected second scan"))
    row = health(monkeypatch)
    assert row == {"state": "warn", "split_status": "timeout"} and calls == [1]


def test_health_contains_only_current_evidence_and_admin_fallback_is_scoped_to_its_own_database(db, monkeypatch, tmp_path):
    add(db)
    assert health(monkeypatch)["needs_attention"] == 1
    with lag._GATE:
        code, cached = lag.serve(db, now=NOW)
        assert code == 200 and cached["served"] == "last_complete" and cached["as_of"]
        assert cached["summary"]["needs_attention"] == 1
        assert lag.serve(tmp_path / "other.db", now=NOW) == (202, {"state": "pending", "why": "in_progress"})


def test_cap_never_publishes_a_partial_healthy_count(db, monkeypatch):
    add(db, 5001, stage="forfeit_in_scope")
    row = health(monkeypatch)
    assert row["state"] == "warn" and row["split_status"] == "too_many_rows"
    assert "needs_attention" not in row and lag._LAST["report"] is None


def test_healthy_split_cannot_hide_a_malformed_partition(db, monkeypatch):
    add(db)
    monkeypatch.setattr(lag, "split", lambda *a, **kw: dict(total=1, rule_pending=0, needs_attention=0,
                                                            awaiting_source_or_identity=0, unresolved_unheld=0))
    row = health(monkeypatch)
    assert row["state"] == "warn" and row["split_status"] == "inconsistent" and "needs_attention" not in row
