import json
from datetime import datetime, timezone
import sqlite3
import pytest
import picklog
from forecast_feedback import lag_summary


def test_lag_count_matches_health_and_has_no_member_data(monkeypatch, tmp_path):
    path = tmp_path / "test #1.db"
    monkeypatch.setattr(picklog, "DB", path)
    monkeypatch.setattr(picklog, "_SCHEMA_OK", [False])
    now = datetime(2026, 12, 15, 1, tzinfo=timezone.utc)
    con = picklog._db()
    try:
        for i, (test, status, match, raw) in enumerate(
            [
                (0, "open", "m1", None),
                (2, "open", "m1", '{"unresolved":{}}'),
                (2, "open", "m2", '{"rule_pending":{"rule":"forfeit_in_scope","reason":"private"}}'),
                (2, "open", "m2", '{"rule_pending":{"rule":"forfeit_outside_scope"}}'),
                (1, "open", "skip-test", None),
                (2, "closed", "skip-closed", None),
                (0, "open", "skip-young", None),
            ]
        ):
            start = "2026-12-14T17:00:00Z" if match == "skip-young" else "2026-12-14T16:59:59Z"
            con.execute(
                "INSERT INTO picks (key,logged_at,player,prop,line,status,test,match_start,match_slug,result)"
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (f"p{i}", "2026-12-13T09:00:00Z", "private", "kills", 11, status, test, start, match, raw),
            )
        con.commit()
    finally:
        con.close()
    previous = path.read_bytes()
    out = lag_summary.read(path, now=now)
    assert out["state"] == "complete"
    assert out["open_after_8h"] == picklog.settlement_lag(now)["open_after_8h"] == 4
    assert not any(k in json.dumps(out) for k in ("private", "skip-"))
    assert {r["stage"] for r in out["groups"]} == {
        "unresolved",
        "forfeit_in_scope",
        "forfeit_outside_scope",
        "awaiting_source_or_identity",
    }
    assert path.read_bytes() == previous
    with pytest.raises((TimeoutError, sqlite3.OperationalError)):
        lag_summary.read(path, now=now, budget=0)
