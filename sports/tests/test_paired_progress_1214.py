"""Regression for a nonempty archive queue repeatedly stalling the direct book cursor."""
from contextlib import closing
import sqlite3

import pytest

from sports import archive, config, paired_cache as pc, store
from sports.tests.test_direct_price_1213 import _quotes
from sports.tests.test_paired_evidence import request


def _archived():
    _quotes()
    with closing(store.connect()) as main:
        main.isolation_level = None
        ids = [i[0] for i in main.execute("SELECT rid FROM records WHERE kind='offer' ORDER BY rid")]
        assert len(ids) == 4
        for rid in ids:
            archive._archive_part(main, "nba", "2026-10-23", [rid], "2026-11-15T10:00:00Z")
    root = config.DATA_DIR
    initial = pc.run(root, max_parts=0)
    assert initial["pending"] == 2 and not initial["direct_through"]
    return root


def test_direct_scanner_advances_with_pending_control_even_when_no_decoder_slack(monkeypatch):
    root = _archived()
    calls = []
    real = pc._parts

    def limited(*args):
        calls.append(args[-1])
        return real(*args)

    monkeypatch.setattr(pc, "_parts", limited)
    info = pc.run(root, max_parts=1)
    assert calls == [1]
    assert info["through"] == info["direct_through"] == 3
    assert info["pending"] == 3 and info["quotes"] == 1
    assert info["direct_state"] == "partial" and info["state"] == "partial"
    for pending in (2, 1, 0):
        report = pc.run(root, max_parts=1)
        assert report["pending"] == pending
    assert report["state"] == report["direct_state"] == "complete"
    assert report["quotes"] == 4 and report["direct_missing"] == report["missing"] == 0
    assert "direct_through" not in request(archive="1")[1]["recovery"]


def test_direct_cannot_suppress_control_when_unavailable(monkeypatch):
    root = _archived()

    def fail(*args):
        raise sqlite3.OperationalError("locked")
    with monkeypatch.context() as m:
        m.setattr(pc.direct_proof, "targets", fail)
        data = pc.run(root, max_parts=1)
    assert (data["through"], data["pending"], data["quotes"]) == (3, 1, 1)
    assert data["direct_state"] == "degraded" and data["direct_through"] == 0
    assert pc.run(root)["quotes"] == 4


def test_opt_out_keeps_the_previous_recovery_order(monkeypatch):
    root = _archived()
    monkeypatch.setenv("SPORTS_PAIRED_FAIR_1214", "0")
    info = pc.run(root, max_parts=1)
    assert info["direct_through"] == 0 and info["quotes"] == 1 and info["pending"] == 1


@pytest.mark.parametrize("direct", ["0", "1"])
def test_no_changes_to_reserves_or_disabled_scan(monkeypatch, direct):
    root = _archived()
    monkeypatch.setenv("SPORTS_DIRECT_PROOF_1213", direct)
    assert pc.run(root, budget=0)["state"] == "paused"
    info = pc.run(root, max_parts=1)
    assert ("direct_through" in info) == (direct == "1")
    if direct == "0":
        assert info["quotes"] == info["pending"] == 1


def test_oldest_archive_file_gets_a_turn_across_restarts():
    root = _archived()
    # Simulate 3 consecutive successful reads under continuous primary load.
    with closing(sqlite3.connect(pc.path(root))) as db, db:
        rows = [row[0] for row in db.execute("SELECT file FROM pending ORDER BY file")]
        assert len(set(rows)) == 2
        pc._mark(db, "part_turn", 3)
        db.execute("UPDATE pending SET priority = 2 WHERE file=?", (rows[0],))
    info = pc.run(root, max_parts=1)
    assert info["quotes"] == 1
    with closing(sqlite3.connect(pc.path(root))) as db:
        assert pc._state(db, "part_turn") == 0
        assert db.execute("SELECT 1 FROM pending WHERE file=?", (rows[0],)).fetchone() is None
        assert db.execute("SELECT 1 FROM pending WHERE file=?", (rows[1],)).fetchone() is not None


def test_timeout_cannot_inflate_missing_counts_on_partial_pages(monkeypatch):
    _quotes()
    with closing(sqlite3.connect(":memory:")) as db, closing(store.connect()) as main, closing(
        sqlite3.connect(config.DATA_DIR / "model" / "learning.db")
    ) as scores:
        pc._init(db)
        def scan():
            pc._collect_window(db, main, scores, None, 10., 3, 3, "direct_",
                               lambda *a: {str(i): 2 for i in range(41)}, 64)
        ticks = iter((0., 0., 10.))
        with monkeypatch.context() as m:
            m.setattr(pc.time, "monotonic", lambda: next(ticks))
            m.setattr(pc, "_schedule", lambda db, main, part: len(part))
            scan()
            assert pc._state(db, "direct_missing") == pc._state(db, "direct_high") == 0
            m.setattr(pc.time, "monotonic", lambda: 0.)
            scan()
        assert pc._state(db, "direct_missing") == 41 and pc._state(db, "direct_high") == 3
        assert pc._state(db, "missing") == pc._state(db, "high") == 0
