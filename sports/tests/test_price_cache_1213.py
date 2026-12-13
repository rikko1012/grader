"""PG-05B. Age a real scored offer out of the hot table. Prove the *same* evidence survives."""

from contextlib import closing
import hashlib
import sqlite3
import pytest
from sports import config, store, archive, scheduler
from sports.tests.test_paired_evidence import ledger, request


def _cold(separate=False):
    ledger(3)
    before = request(pmf="1")[1]
    with closing(store.connect()) as db:
        db.isolation_level = None
        ids = [r[0] for r in db.execute("SELECT rid FROM records WHERE kind='offer' ORDER BY rid")]
        paths = []
        for i, batch in enumerate([[k] for k in ids] if separate else [ids]):
            part = archive._archive_part(db, "nba", "2026-10-23", batch, "2026-11-15T10:00:00Z")
            paths.append(archive.archive_dir() / part["file"])
    assert request()[1]["counts"] == {"no_online_offer": 3}
    return before, paths


def _hashes(extras):
    root = config.DATA_DIR
    return {
        str(f): hashlib.sha256(f.read_bytes()).hexdigest()
        for f in extras
        + [root / n for n in ["canonical.db", "model/learning.db", "model/shown.db", "model/forecasts.db"]]
    }


def test_ledger_matches_hot_fields_including_book_identity(monkeypatch):
    before, parts = _cold()
    originals = _hashes(parts)
    assert request(archive="1", role="member")[0] == 403
    assert request(archive="../")[0] == 400
    from sports import paired_cache as pc

    assert request(archive="1")[1]["recovery"]["state"] == "waiting"
    info = pc.run(config.DATA_DIR)
    assert info["state"] == "complete" and info["quotes"] == 2 and info["pending"] == 0
    assert request()[1]["counts"] == {"no_online_offer": 3}  # original endpoint stays hot-only
    code, panel = request(pmf="1", archive="1")
    assert code == 200 and panel["counts"] == {"paired": 3}
    assert panel["rows"] == before["rows"]
    assert panel["recovery"]["through"] == 3
    monkeypatch.setattr(pc, "_read_part", lambda *a, **k: pytest.fail("re-decode"))
    assert pc.run(config.DATA_DIR)["quotes"] == 2
    assert request(pmf="1", archive="1")[1]["rows"] == before["rows"]
    assert _hashes(parts) == originals


def test_resume_after_interruption_and_cache_boundaries(monkeypatch):
    before, parts = _cold(separate=True)
    from sports import paired_cache as pc

    root = config.DATA_DIR
    assert pc.run(root, budget=0)["state"] == "paused"
    info = pc.run(root, max_parts=1)
    assert info["state"] == "partial" and info["pending"] == 1
    assert pc.run(root)["state"] == "complete"
    assert request(pmf="1", archive="1")[1]["rows"] == before["rows"]
    with closing(sqlite3.connect(pc.path(root))) as cache:
        cache.execute("UPDATE quotes SET body=x'0123'")
        cache.commit()
    assert request(archive="1")[1]["counts"] == {"no_online_offer": 3}


def test_corrupt_archive_never_substitutes_a_current_price():
    _, parts = _cold(separate=True)
    from sports import paired_cache as pc

    first = parts[0].read_bytes()
    parts[0].write_bytes(parts[1].read_bytes())
    report = pc.run(config.DATA_DIR)
    assert report["state"] == "degraded" and report["bad_parts"] == 1
    assert report["quotes"] == 1 and report["pending"] == 1
    assert request(archive="1")[1]["counts"] == {"no_online_offer": 3}
    parts[0].write_bytes(first)
    assert pc.run(config.DATA_DIR)["state"] == "complete"
    assert request(archive="1")[1]["counts"] == {"paired": 3}


def test_respects_space_floor_and_rollback(monkeypatch):
    ledger()
    from sports import paired_cache as pc

    root = config.DATA_DIR
    monkeypatch.setattr(pc, "MIN_FREE", 10**22)
    assert pc.run(root)["state"] == "reserve"
    assert not pc.path(root).exists()
    monkeypatch.setenv("SPORTS_PAIR_RECOVERY_1213", "0")
    assert pc.run(root)["state"] == "disabled"
    assert "paired-prices" not in scheduler.default_jobs()
    assert request(archive="1")[1]["recovery"]["state"] == "disabled"
    assert request()[1]["counts"] == {"paired": 3}
    monkeypatch.setenv("SPORTS_PAIR_RECOVERY_1213", "1")
    monkeypatch.setattr(scheduler, "standard", lambda *a: True)
    assert "paired-prices" not in scheduler.default_jobs()  # no extra slot, even enabled


def test_settle_post_only_uses_spare_time(monkeypatch):
    from sports import paired_cache as pc, worker

    calls = []
    monkeypatch.setenv("SPORTS_PAIR_RECOVERY_1213", "1")
    monkeypatch.setenv("SPORTS_FORECAST", "1")
    monkeypatch.delenv("SPORTS_JOB_SETTLE_POST_CAP_MB", raising=False)
    monkeypatch.setattr(scheduler, "standard", lambda: True)
    monkeypatch.setattr(worker, "rss_mb", lambda: 110)
    monkeypatch.setattr(pc, "run", lambda root, budget: calls.append(budget) or {"state": "partial"})
    now = worker.time.time()
    for why in ("partial", "error", "interrupted"):
        assert worker._price_evidence(now + 600, {why: 1})["state"] == "waiting_for_scorecard"
        assert worker._price_evidence(now + 600, {"shadow": {why: 1}})["state"] == "waiting_for_shadow"
    assert worker._price_evidence(now + 5, {})["state"] == "no_spare_time"
    assert worker._price_evidence(None, {}) is None
    assert not calls
    assert worker._price_evidence(now + 600, {})["state"] == "partial" and calls == [18]
    assert worker._price_evidence(now + 13, {})["state"] == "partial" and 2 <= calls[1] <= 8
    monkeypatch.setattr(worker, "rss_mb", lambda: 200)
    assert worker._price_evidence(now + 600, {})["state"] == "memory_reserve"
    monkeypatch.setenv("SPORTS_PAIR_RECOVERY_1213", "0")
    assert worker._price_evidence(now + 600, {}) is None
    assert len(calls) == 2


def test_evidence_does_not_block_settlement(monkeypatch):
    from sports import paired_cache as pc, worker

    monkeypatch.setattr(scheduler, "standard", lambda: True)
    monkeypatch.setattr(worker, "rss_mb", lambda: 105)
    monkeypatch.setenv("SPORTS_JOB_SETTLE_POST_CAP_MB", "270")
    monkeypatch.setenv("SPORTS_PAIR_RECOVERY_1213", "1")
    monkeypatch.setenv("SPORTS_FORECAST", "1")

    def issue(root, budget):
        raise sqlite3.OperationalError("private filename")

    monkeypatch.setattr(pc, "run", issue)
    assert worker._price_evidence(worker.time.time() + 600, {}) == {
        "state": "error",
        "type": "OperationalError",
    }


def test_hot_capture_incremental_and_untouched_receipts():
    ledger()
    from sports import paired_cache as pc

    root = config.DATA_DIR
    accepted = request(pmf="1")[1]["rows"]
    info = pc.run(root)
    assert info["state"] == "complete" and info["quotes"] == 2
    assert request(archive="1", pmf="1")[1]["rows"] == accepted
    with closing(sqlite3.connect(root / "model" / "learning.db")) as db:
        db.execute("UPDATE scorecard SET superseded=1 WHERE rowid=2")
        db.commit()
    assert [r["seq"] for r in request(archive="1")[1]["rows"]] == [3, 1]


def test_bounded_multi_pass_roll_forward(monkeypatch):
    ledger(5)
    from sports import paired_cache as pc

    monkeypatch.setattr(pc, "STEP", 2)
    monkeypatch.setattr(pc, "MAX_SCORE_ROWS", 2)
    root = config.DATA_DIR
    first = pc.run(root)
    assert first["through"] == 5 and first["before"] == 3
    # A new settlement arrives while the first watermark is still being walked.
    with closing(sqlite3.connect(root / "model" / "learning.db")) as db:
        columns = [r[1] for r in db.execute("pragma table_info(scorecard)")]
        names = ["forecast_id || '-new'" if x == "forecast_id" else x for x in columns]
        db.execute("insert into scorecard select " + ", ".join(names) + " from scorecard where rowid=1")
        db.commit()
    assert pc.run(root)["before"] == 1
    assert pc.run(root)["state"] == "partial"
    last = pc.run(root)
    assert last["through"] == 6 and last["state"] == "complete" and last["quotes"] == 2


def test_only_spare_part_time_goes_to_hot_cursor(monkeypatch):
    from sports import paired_cache as pc

    _cold()
    real_collect = pc._collect
    times = []

    def sliced(db, main, scores, inputs, until, start, tip):
        times.append((start, tip, until, pc._state(db, "before")))
        if len(times) == 1:
            with db:
                pc._mark(db, "before", tip - 1)
                pc._mark(db, "high", tip)
            return
        real_collect(db, main, scores, inputs, until, start, tip)

    monkeypatch.setattr(pc, "_collect", sliced)
    pc.run(config.DATA_DIR, budget=18)
    # Resume at the durable cursor, but keep the original cap anchor.
    assert [item[:2] for item in times] == [(3, 3), (3, 3)]
    assert [item[3] for item in times] == [0, 2]
    assert 6 <= times[1][2] - times[0][2] < 9


def test_pending_cold_part_keeps_its_full_time_slice(monkeypatch):
    from sports import paired_cache as pc

    _cold()
    calls = []

    def sliced(db, main, scores, inputs, until, start, tip):
        calls.append(until)
        with db:
            pc._mark(db, "before", tip - 1)
            pc._mark(db, "high", tip)
            db.execute("INSERT OR IGNORE INTO pending VALUES(?,?,?,?,?)", (b"abc", 1, 1, 1, 1))

    monkeypatch.setattr(pc, "_collect", sliced)
    pc.run(config.DATA_DIR, budget=18, max_parts=0)
    assert len(calls) == 1
