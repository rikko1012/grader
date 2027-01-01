"""G5b part 2 (SPORTS_ARCHIVE_BATCH_0101): batched multi-part archive commits in one
BEGIN IMMEDIATE transaction (keeping each .jsonl.xz file <= PART_ROWS, same verified-
archive-before-delete protocol, no VACUUM) and scheduler continuation while more_pending."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import pytest

from sports import archive, config, scheduler as sched, store
from sports.contracts import SideQuote
from sports.tests import helpers as h, sched_sim as sim


def _seed_cold_offers(con, count, *, league="nba", source="fanduel", old_hours=120):
    t = (datetime.now(timezone.utc) - timedelta(hours=old_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    sides = (SideQuote("over", True, "american", price=-110),
             SideQuote("under", True, "american", price=-110))
    recs = []
    for i in range(count):
        ev = f"{league}:espn:{i // 20}"
        pl = f"{league}:player:espn:{i % 40}"
        recs.append(h.offer(
            platform=source,
            oid=f"k-{i:05d}",
            league=league,
            event_id=ev,
            player_id=pl,
            line=20.5 + (i % 5),
            sides=sides,
            observed_at=t,
        ))
    store.put_many(con, recs)


def test_archive_batch_commits_multiple_verified_files_in_one_lock_and_verifies_clean(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(archive, "PART_ROWS", 25)
    monkeypatch.setattr(archive, "ROOM_EMIT_ROWS", 200)
    monkeypatch.setenv("SPORTS_CANONICAL_ROOM_1222", "1")
    monkeypatch.setenv("SPORTS_DISK_ROOM_0101", "1")
    monkeypatch.setenv("SPORTS_ARCHIVE_BATCH_0101", "1")
    monkeypatch.setenv("SPORTS_ARCHIVE_BATCH_PARTS", "4")

    con = store.connect()
    try:
        _seed_cold_offers(con, 100, league="nba", source="fanduel")
        before_all = {
            r["rid"]: (r["record_id"], r["content_hash"], store.unpack_payload(r["payload"]) if hasattr(store, "unpack_payload") else (r["payload"] if isinstance(r["payload"], str) else __import__("zlib").decompress(r["payload"]).decode("utf-8")))
            for r in con.execute("SELECT rid, record_id, content_hash, payload FROM records WHERE kind='offer'")
        }
        assert len(before_all) == 100

        begins = []
        orig_batch = archive._archive_parts_batch

        def spy_batch(c, specs, *a, **k):
            begins.append(len(specs))
            return orig_batch(c, specs, *a, **k)

        monkeypatch.setattr(archive, "_archive_parts_batch", spy_batch)
        res = archive.run_pass(con, time_budget_s=120)
        assert res["error"] is None, res
        assert res["rows"] == 100
        assert len(res["parts"]) == 4  # 4 separate <= PART_ROWS files (LRU stays small)
        assert begins == [4]           # ONE combined BEGIN IMMEDIATE for all 4 verified files!
        assert con.execute("SELECT COUNT(*) FROM records WHERE kind='offer'").fetchone()[0] == 0
        v = archive.verify(con)
        assert v["files"] == 4 and v["rows"] == 100 and v["bad"] == []

        # Transparent read-back through records_all matches every original row verbatim
        archive.install(con)
        after_all = {
            r["rid"]: (r["record_id"], r["content_hash"], r["payload"] if isinstance(r["payload"], str) else __import__("zlib").decompress(r["payload"]).decode("utf-8"))
            for r in con.execute("SELECT rid, record_id, content_hash, payload FROM records_all WHERE kind='offer'")
        }
        assert after_all == before_all
    finally:
        con.close()


def test_archive_batch_rollback_switch_and_mutation_abort_removes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(archive, "PART_ROWS", 20)
    monkeypatch.setattr(archive, "ROOM_EMIT_ROWS", 100)
    monkeypatch.setenv("SPORTS_CANONICAL_ROOM_1222", "1")
    monkeypatch.setenv("SPORTS_DISK_ROOM_0101", "1")

    con = store.connect()
    try:
        _seed_cold_offers(con, 60, league="nba", source="fanduel")
        # 1. Switch OFF uses single-part path (0 calls to _archive_parts_batch)
        monkeypatch.setenv("SPORTS_ARCHIVE_BATCH_0101", "0")
        orig_batch = archive._archive_parts_batch
        batch_calls = []
        monkeypatch.setattr(archive, "_archive_parts_batch", lambda *a, **k: batch_calls.append(1))
        res = archive.run_pass(con, max_parts=1, time_budget_s=60)
        assert res["error"] is None and res["rows"] == 20 and batch_calls == []
        monkeypatch.setattr(archive, "_archive_parts_batch", orig_batch)
    finally:
        con.close()

    # 2. Switch ON: if a row changes before BEGIN IMMEDIATE, transaction rolls back and 0 rows are deleted
    monkeypatch.setenv("SPORTS_ARCHIVE_BATCH_0101", "1")
    con2 = store.connect()
    con2.isolation_level = None
    try:
        archive.ensure_schema(con2)
        archive.install(con2)
        rids = [r[0] for r in con2.execute("SELECT rid FROM records WHERE kind='offer' ORDER BY rid")]
        assert len(rids) == 40
        mutated = [False]

        def hook(stage, **kw):
            if stage == "renamed" and not mutated[0]:
                mutated[0] = True
                w = store.connect()
                try:
                    w.execute("UPDATE records SET seen_count = COALESCE(seen_count, 0) + 1 WHERE rid = ?", (rids[0],))
                    w.commit()
                finally:
                    w.close()

        monkeypatch.setattr(archive, "_STEP_HOOK", hook)
        with pytest.raises(RuntimeError, match="changed during the archive"):
            archive._archive_parts_batch(
                con2, [("nba", "2026-12-27", rids[:20]), ("nba", "2026-12-27", rids[20:])],
                datetime.now(timezone.utc).strftime(archive.TS))
        # Nothing deleted; orphan files cleaned on next pass
        assert con2.execute("SELECT COUNT(*) FROM records WHERE kind='offer'").fetchone()[0] == 40
        assert archive.verify(con2)["bad"] == []
    finally:
        con2.close()


def test_scheduler_continues_archive_sooner_while_more_pending_and_respects_rollback(tmp_path, monkeypatch):
    monkeypatch.setattr(sched, "_service_draining", lambda: False)
    monkeypatch.setattr(sched, "cpu_s", lambda pid: None)
    clock = [sim.T0]
    runs_path = tmp_path / "scheduler_runs.json"
    lp_dir = tmp_path / "archive" / "records"
    lp_dir.mkdir(parents=True)
    lp_path = lp_dir / "last_pass.json"

    def finish_with(doc, flag="1"):
        monkeypatch.setenv("SPORTS_ARCHIVE_BATCH_0101", flag)
        lp_path.write_text(json.dumps(doc), encoding="utf-8")
        s = sched.Scheduler(jobs=sched.default_jobs(), now=lambda: clock[0], runs_path=runs_path)
        sched.JOBS["archive"]["last_start"] = clock[0] - 500.0
        s._finish("archive", 0, 500.0)
        return sched.JOBS["archive"]["next_start"] - clock[0]

    # 1. more_pending=True + rows_moved>0 -> continues at ARCHIVE_CONTINUE_S (<= 1800s, not 6h!)
    w_cont = finish_with({"finished": True, "more_pending": True, "rows_moved": 80000, "written_at": clock[0] - 1}, "1")
    assert w_cont <= sched.ARCHIVE_CONTINUE_S + 1.0

    # 2. more_pending=False -> returns to normal ~6h cadence
    w_done = finish_with({"finished": True, "more_pending": False, "rows_moved": 80000, "written_at": clock[0] - 1}, "1")
    assert w_done > 15000.0

    # 3. rows_moved=0 -> does NOT busy-loop; stays on ~6h cadence
    w_zero = finish_with({"finished": True, "more_pending": True, "rows_moved": 0, "written_at": clock[0] - 1}, "1")
    assert w_zero > 15000.0

    # 4. Rollback switch OFF -> stays on exact ~6h cadence
    w_off = finish_with({"finished": True, "more_pending": True, "rows_moved": 80000, "written_at": clock[0] - 1}, "0")
    assert w_off > 15000.0

    # 5. End-to-end: real archive.run_pass() writing last_pass.json with more_pending=True -> scheduler continues
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(archive, "PART_ROWS", 20)
    monkeypatch.setattr(archive, "ROOM_EMIT_ROWS", 100)
    monkeypatch.setenv("SPORTS_CANONICAL_ROOM_1222", "1")
    monkeypatch.setenv("SPORTS_DISK_ROOM_0101", "1")
    monkeypatch.setenv("SPORTS_ARCHIVE_BATCH_0101", "1")
    con = store.connect()
    try:
        _seed_cold_offers(con, 80, league="nba", source="fanduel")
        res = archive.run_pass(con, max_parts=2, time_budget_s=60)
        assert res["error"] is None and res["rows"] == 40 and res["more_pending"] is True
    finally:
        con.close()
    lp = archive.last_pass()
    assert lp is not None and lp.get("finished") is True and lp.get("more_pending") is True
    s_real = sched.Scheduler(jobs=sched.default_jobs(), now=lambda: float(lp["written_at"]) + 1.0, runs_path=runs_path)
    sched.JOBS["archive"]["last_start"] = float(lp["started_at"])
    s_real._finish("archive", 0, 5.0)
    assert sched.JOBS["archive"]["next_start"] - (float(lp["written_at"]) + 1.0) <= sched.ARCHIVE_CONTINUE_S + 1.0


def test_one_small_part_per_commit_unless_asked(monkeypatch):
    """Live, 5,000 rows held the write lock 39 s; the other writers of this store give up after 30 s."""
    monkeypatch.delenv("SPORTS_ARCHIVE_BATCH_PARTS", raising=False)
    assert archive._batch_parts() == 1
    monkeypatch.setenv("SPORTS_ARCHIVE_BATCH_PARTS", "x")
    assert archive._batch_parts() == 1
    assert archive.PART_ROWS <= 2500


def test_a_restart_does_not_keep_the_old_six_hour_wait(tmp_path, monkeypatch):
    monkeypatch.setattr(sched, "_service_draining", lambda: False)
    clock = [sim.T0]
    runs_path = tmp_path / "scheduler_runs.json"
    records = tmp_path / "archive" / "records"
    records.mkdir(parents=True)

    def boot(more, flag, ok_ago, kept_in):
        monkeypatch.setenv("SPORTS_ARCHIVE_BATCH_0101", flag)
        ok = clock[0] - ok_ago
        (records / "last_pass.json").write_text(json.dumps(
            {"finished": True, "more_pending": more, "rows_moved": 41547, "written_at": ok}), encoding="utf-8")
        real = sched.Scheduler._load_table

        def table(self):                # what the version before left behind: the last good pass and its next start
            real(self)
            sched.JOBS["archive"].update(last_ok_at=ok, next_start=clock[0] + kept_in, next_carry=clock[0] + kept_in)
        with monkeypatch.context() as m:
            m.setattr(sched.Scheduler, "_load_table", table)
            sched.Scheduler(jobs=sched.default_jobs(), now=lambda: clock[0], runs_path=runs_path)
        return sched.JOBS["archive"]["next_start"] - clock[0]

    monkeypatch.setenv("SPORTS_INGEST", "1")
    assert boot(True, "1", 6000, 13000) == 120                  # overdue: soon after the boot
    assert boot(True, "1", 600, 20000) == sched.ARCHIVE_CONTINUE_S - 600
    assert boot(True, "1", 600, 300) == 300                     # never later than the kept start
    assert boot(False, "1", 6000, 13000) == 13000               # nothing left to move
    assert boot(True, "0", 6000, 13000) == 13000                # switch off: as before
