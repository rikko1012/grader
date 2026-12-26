"""A damaged pending note is still open and requires review."""
from datetime import datetime, timezone
import json
import sqlite3

import pytest

from forecast_feedback import lag_summary as lag


@pytest.mark.parametrize("note", [
    {}, {"rule": None}, {"rule": ""}, {"rule": " "}, {"rule": ["forfeit_in_scope"]},
    {"rule": "unreadable_pending_note"}, {"rule": "unrecognized_rule"}, "damaged",
])
def test_a_broken_hold_does_not_clear_an_unresolved_member_pick(note, tmp_path):
    db = tmp_path / "picks.db"
    raw = json.dumps({"rule_pending": note, "unresolved": {"reason": "private"}})
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE picks(match_slug,match_start,book,scope,test,result,status)")
        con.execute("INSERT INTO picks VALUES('hltv-1','2026-12-01T09:00:00Z','prizepicks','12',0,?,'open')", (raw,))
    con.close()
    now = datetime(2026,12,26,tzinfo=timezone.utc)
    report = lag.read(db, now=now)
    assert report["groups"][0]["stage"] == "unknown_payload"
    counts = lag.split(db, now=now)
    assert counts["unknown_payload"] == counts["needs_attention"] == 1
    assert counts["rule_pending"] == 0
    assert "private" not in json.dumps(report)


@pytest.mark.parametrize("rule", ["forfeit_in_scope", "forfeit_outside_scope", "player_missed_map_in_scope",
                                  "rename-lineup", "reschedule"])
def test_supported_holds_remain_separate_from_missing_data(rule):
    raw = json.dumps({"rule_pending": {"rule": rule}, "unresolved": {}})
    assert lag.classify(raw) in lag.RULE_PENDING
