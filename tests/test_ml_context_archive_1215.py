"""Aged match context moves only to the existing verified, searchable archive."""

import sqlite3
from collections import Counter
from datetime import timedelta

import ml_eval
import ml_store
import moneyline
from tests import test_ml_store as fixtures
from tests.test_ml_store import NOW, all_rows, built, iso

store = fixtures.store


def evaluated(path):
    exclusions = Counter()
    rows, err = ml_eval.forward_rows(str(path), exclusions)
    assert not err
    return rows, exclusions, ml_eval.asks_at_cutoff(str(path))


def test_context_moves_again_after_the_settled_window_with_every_row_restorable(store, monkeypatch):
    db, count = built(store)
    before = all_rows(db)
    old = NOW + timedelta(days=17)
    ev0 = evaluated(db)
    # First run under the old rule, as on the existing disk.
    monkeypatch.setenv("ML_COLD_CONTEXT", "0")
    first = ml_store.archive_pass(now=old, max_days=100)
    assert not first["error"] and first["rows"] and evaluated(db) == ev0
    hot = all_rows(db)
    assert len(hot) > 4000
    monkeypatch.delenv("ML_COLD_CONTEXT")
    second = ml_store.archive_pass(now=old, max_days=100)
    assert not second["error"] and second["rows"] > len(hot) * 0.8, second
    assert second["context_days"] == 14 and second["cold_days"] > 0
    assert set(first["days"]) & set(second["days"])
    assert evaluated(db) == ev0
    assert not ml_store.verify_archive()
    assert count == len(all_rows(db)) + sum(1 for _ in ml_store.iter_archived())
    assert ml_store.restore_db(store / "archive-1215.db") == count
    assert all_rows(store / "archive-1215.db") == before
    assert not ml_store.archive_pass(now=old, max_days=100)["rows"]
    assert not ml_store.verify_archive()


def test_no_change_to_recent_context_or_possible_reschedule_and_exact_cutoff_ties(store, monkeypatch):
    db, _ = built(store)
    with sqlite3.connect(db) as con:
        # Equal ask prices must retain the same platform even when the last quote order flips.
        con.execute("DROP TRIGGER ml_quotes_no_update")
        con.execute("UPDATE ml_quotes SET ask=0.50, usable=1 WHERE team_side IN ('a','b')")
        con.execute(
            "UPDATE ml_quotes SET start=? WHERE rowid IN "
            "(SELECT max(rowid) FROM ml_quotes WHERE match_id='hltv:2380000')",
            (iso(NOW + timedelta(days=1)),),
        )
    ev0 = evaluated(db)
    monkeypatch.setenv("ML_COLD_CONTEXT", "0")
    first = ml_store.archive_pass(now=NOW, max_days=100)
    assert not first["error"]
    assert evaluated(db) == ev0
    hot = all_rows(db)
    monkeypatch.delenv("ML_COLD_CONTEXT")
    second = ml_store.archive_pass(now=NOW, max_days=100)
    assert not second["error"] and second["rows"]
    assert evaluated(db) == ev0
    later = all_rows(db)
    for mid in ("hltv:2380000", "hltv:2380019", "hltv:2380023"):
        assert [r for r in hot if r[5] == mid] == [r for r in later if r[5] == mid] != []
    # Age is relative to BOTH the event and the receipt, not a date-string approximation.
    cutoff = iso(NOW - timedelta(days=14))
    assert [r for r in hot if r[4] >= cutoff] == [r for r in later if r[4] >= cutoff]


def test_does_not_skip_verification_to_reclaim_space(store, monkeypatch):
    db, _ = built(store)
    monkeypatch.setenv("ML_COLD_CONTEXT", "0")
    old = NOW + timedelta(days=17)
    assert ml_store.archive_pass(now=old, max_days=100)["rows"]
    live = all_rows(db)
    old_manifest = ml_store.manifest()
    monkeypatch.setenv("ML_COLD_CONTEXT", "1")
    monkeypatch.setattr(ml_store, "_read_file_rowids", lambda path: (0, "fail", []))
    result = ml_store.archive_pass(now=old, max_days=1)
    assert result["error"] and result["rows"] == 0
    assert ml_store.manifest() == old_manifest and all_rows(db) == live


def test_backlog_does_not_block_the_active_quote_window(store, monkeypatch):
    db, _ = built(store)
    monkeypatch.setattr(moneyline, "SNAPSHOT_MAX_MB", 0.1)
    monkeypatch.setenv("ML_COLD_CONTEXT", "1")
    ev0 = evaluated(db)
    result = ml_store.archive_pass(now=NOW, max_days=4)
    assert not result["error"] and result["pending_days"] > 4
    days = result["days"]
    assert len(days) == 4 and min(days) < "2026-10-09" and max(days) >= "2026-10-15"
    assert evaluated(db) == ev0 and ml_store.verify_archive() == {}
