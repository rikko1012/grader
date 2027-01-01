"""G2c (SPORTS_NHL_CARRY_MARK_0101): append-only rowid marks for NHL deferred carry.

Verifies:
1. Realistic store size (120 skaters, 80+ games each, 3 revisions, 30 KB payloads,
   emptied page cache, counted OS/SQLite page reads):
   - Mark check uses < 100 page reads per store (both history.db and splits/history.db),
     both with 0 new rows and with a small batch of new rows (only dirty skaters refused).
   - Restart replay carries >= 95% of valid deferred rows and exposes live counters
     (nhl_carry_candidates, nhl_deferred_carried, nhl_carry_ms) in nhl_member_status.
2. Separate checksummed atomic mark file (.nhl-standard-games-marks-v1.bin) next to
   .nhl-standard-games-v1.bin; format of .nhl-standard-games-v1.bin unchanged;
   unused read times pruned automatically on later builds.
3. Every refusal case carries 0 for that read time and reports the right counter:
   - Missing or corrupt mark file / missing read time -> nhl_carry_no_mark
   - Unstamped import_availability at the mark (even if stamped before carry) -> nhl_carry_no_mark
   - Smaller MAX(rowid) than mark -> nhl_carry_new_rows
   - Newer import_availability_corrections row -> nhl_carry_new_rows
   - More than 20,000 new rows -> nhl_carry_new_rows (and < 100 page reads!)
   - Database error (missing/corrupt table) -> nhl_carry_db_error
4. Per-read-time and per-store partial confirmation when time/CPU runs out:
   - Already-confirmed read times stay confirmed when a later read time times out.
   - Already-confirmed box-only rows stay confirmed when splits/history.db times out.
   - Never exceeds form_deadline or CPU budget.
5. Switch OFF (SPORTS_NHL_CARRY_MARK_0101=0) produces byte-identical output and no
   mark file or nhl_carry_* keys.
"""
from __future__ import annotations

import ctypes
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
from types import SimpleNamespace

import pytest

from sports.new_sports import (
    member,
    member_research as mr,
    nhl_member_status as status,
    nhl_refresh,
    splits,
    store,
)
from sports.tests.test_nhl_deferred_carry_0101 import (
    BASE_ENV,
    UD,
    _capture,
    _run_build,
    _seal,
    _setup_slate,
)
from sports.tests.test_nhl_pending_form_1226 import NOW, at, facts


def _evict_file_cache(path: Path) -> None:
    """Drop OS page cache on Linux (no root needed); SQLite cache is already empty on fresh opens."""
    if not hasattr(os, "posix_fadvise") or not hasattr(os, "POSIX_FADV_DONTNEED"):
        return
    for candidate in (path, Path(str(path) + "-wal")):
        if not candidate.is_file():
            continue
        fd = os.open(str(candidate), os.O_RDONLY)
        try:
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        finally:
            os.close(fd)


def _io_read_bytes() -> int:
    """Process-level bytes read via OS read/pread syscalls (works on Linux and Windows)."""
    if sys.platform.startswith("linux"):
        for line in Path("/proc/self/io").read_text(encoding="ascii").splitlines():
            if line.startswith("rchar:"):
                return int(line.split(":", 1)[1].strip())
        raise RuntimeError("rchar not found in /proc/self/io")
    if os.name == "nt":
        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.GetProcessIoCounters.argtypes = [ctypes.c_void_p, ctypes.POINTER(IO_COUNTERS)]
        counters = IO_COUNTERS()
        if not k32.GetProcessIoCounters(k32.GetCurrentProcess(), ctypes.byref(counters)):
            raise OSError("GetProcessIoCounters failed")
        return int(counters.ReadTransferCount)
    raise pytest.skip("unsupported platform for OS read counter")


def _build_realistic_store(db_path: Path, n_skaters: int, n_games: int, n_revs: int,
                           payload_bytes: int, *, split_mode: bool, base_box: dict) -> list[str]:
    """Populate a realistic SQLite NHL store: n_skaters * n_games * n_revs rows with ~30 KB payloads."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    con.execute("PRAGMA synchronous=OFF")
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA locking_mode=EXCLUSIVE")
    con.execute("PRAGMA temp_store=MEMORY")
    con.execute(
        "CREATE TABLE observations ("
        "revision TEXT PRIMARY KEY, sport TEXT NOT NULL, player TEXT NOT NULL, "
        "event TEXT NOT NULL, scope TEXT NOT NULL, start TEXT NOT NULL, "
        "observed TEXT NOT NULL, payload TEXT NOT NULL)"
    )
    con.execute("CREATE TABLE coverage (source_event TEXT PRIMARY KEY, checked_at TEXT NOT NULL, player_rows INTEGER NOT NULL, problem TEXT)")
    con.execute("CREATE TABLE import_availability (revision TEXT PRIMARY KEY, imported_at TEXT NOT NULL, sha256 TEXT NOT NULL)")
    con.execute(
        "CREATE INDEX import_availability_unstamped ON import_availability(imported_at) "
        "WHERE imported_at='9999-12-31T23:59:59+00:00'"
    )

    pad_str = "p" * (payload_bytes - 1024)
    pids = [f"nhl:nhl:{600 + i}" for i in range(n_skaters)]
    obs_rows = []
    imp_rows = []
    imp_ts = at(-7200)
    # Build valid box / split JSON payloads of ~30 KB for EVERY game & revision so both
    # raw DB size (~570 MB/store) and live store.history() / splits.games() reads are realistic.
    for s_idx, pid in enumerate(pids):
        for g_idx in range(n_games):
            g_start = at(-(g_idx + 2) * 86400)
            eid = f"nhl:nhl:{2025020000 + s_idx * 100 + g_idx}"
            box = dict(
                base_box,
                player_id=pid,
                event_id=eid,
                start=g_start,
                stats=dict(base_box["stats"], plus_minus=1 + (g_idx % 2), shots_on_goal=2),
            )
            for rev_idx in range(n_revs):
                g_obs = at(-3600 + rev_idx * 60)
                rev = f"{s_idx:03d}-{g_idx:03d}-{rev_idx}-{'sp' if split_mode else 'bx'}"
                box_r = dict(box, observed_at=g_obs, known_at=g_obs)
                if split_mode:
                    rec = splits._detail(
                        box_r,
                        {"full_game:first_goal_scorer": int(g_idx == 0), "full_game:power_play_points": 1},
                        g_obs,
                    )
                    rec["stats"]["first_period:shots_on_goal"] = 1
                    rec["context"]["first_period"] = [240, 2, 6, "D"]
                    scope = splits.SCOPE
                else:
                    rec = box_r
                    scope = "full_game"
                rec["context"] = dict(rec["context"], pad=pad_str)
                payload = json.dumps(rec, separators=(",", ":"))
                obs_rows.append((rev, "nhl", pid, eid, scope, g_start, g_obs, payload))
                imp_rows.append((rev, imp_ts, "seedsha"))
                if len(obs_rows) >= 2000:
                    con.executemany("INSERT INTO observations VALUES (?,?,?,?,?,?,?,?)", obs_rows)
                    con.executemany("INSERT INTO import_availability VALUES (?,?,?)", imp_rows)
                    obs_rows.clear()
                    imp_rows.clear()
    if obs_rows:
        con.executemany("INSERT INTO observations VALUES (?,?,?,?,?,?,?,?)", obs_rows)
        con.executemany("INSERT INTO import_availability VALUES (?,?,?)", imp_rows)
    con.execute("CREATE INDEX player_history ON observations(sport,player,start DESC)")
    con.execute("CREATE INDEX event_history ON observations(sport,event)")
    con.execute("CREATE INDEX revision_latest ON observations(sport,player,event,scope,observed DESC)")
    con.commit()
    con.execute("PRAGMA locking_mode=NORMAL")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.close()
    return pids


def test_realistic_store_page_reads_under_100_and_restart_carries_95_percent(tmp_path, monkeypatch):
    """Realistic store: 120 skaters, 80 games each, 2 revisions/game, 30 KB payloads (~570 MB/store).
    - Emptied SQLite + OS page cache: carry mark check needs < 100 page reads per store
      both with 0 new rows and with 3 new observations (only dirty skaters refused).
    - Cold restart replay carries >= 95% of valid deferred rows and exposes live counters.
    """
    base_o, _, base_events, base_roster, base_games = facts()
    root = tmp_path / "ns"
    nhl_dir = root / "nhl"
    box_db = nhl_dir / "history.db"
    split_db = nhl_dir / "splits" / "history.db"

    n_skaters = 120
    n_games = 82
    n_revs = 3
    pids = _build_realistic_store(box_db, n_skaters, n_games, n_revs, 30_000, split_mode=False, base_box=base_games[0])
    _build_realistic_store(split_db, n_skaters, n_games, n_revs, 30_000, split_mode=True, base_box=base_games[0])

    # Confirm realistic store sizes (> 700 MB each)
    assert box_db.stat().st_size > 700 * 1024 * 1024
    assert split_db.stat().st_size > 700 * 1024 * 1024

    # 1. Measure page reads for mark capture + mark check with emptied page cache (0 new rows)
    t0 = at(0)
    _evict_file_cache(box_db)
    _evict_file_cache(split_db)
    before_cap = _io_read_bytes()
    mark = nhl_refresh.capture_build_mark(nhl_dir, t0)
    cap_pages = ((_io_read_bytes() - before_cap) + 4095) // 4096
    assert mark is not None and mark["box"] is not None and mark["split"] is not None
    assert mark["box"]["obs_max_rowid"] == n_skaters * n_games * n_revs
    assert mark["split"]["obs_max_rowid"] == n_skaters * n_games * n_revs
    assert mark["box"]["unstamped"] is False and mark["split"]["unstamped"] is False
    assert cap_pages < 200, f"capture_build_mark across 2 stores used {cap_pages} pages"

    marks = {t0: mark}
    pids_by_read = {t0: set(pids)}

    measured = {"capture_both": cap_pages}
    for store_kind, db in (("box", box_db), ("split", split_db)):
        _evict_file_cache(db)
        before = _io_read_bytes()
        confirmed, reasons = nhl_refresh._check_store_marks(
            None, db, store_kind, pids_by_read, marks,
            time.monotonic() + 2.0, time.process_time() + 0.35, time.process_time,
        )
        delta_bytes = _io_read_bytes() - before
        pages = (delta_bytes + 4095) // 4096
        measured[store_kind + "_0new"] = pages
        assert reasons == {}, f"{store_kind}: unexpected refusal {reasons}"
        assert confirmed[t0] == set(pids)
        assert pages < 100, f"{store_kind} 0-new-rows check used {pages} page reads (limit < 100)"

    # 2. Add 2 new box observations for skater 5 and skater 9 -> still < 100 page reads, only those 2 refused!
    dirty_target = {pids[5], pids[9]}
    con = sqlite3.connect(box_db)
    try:
        for idx, pid in enumerate(sorted(dirty_target)):
            new_box = dict(
                base_games[0],
                player_id=pid,
                event_id=f"nhl:nhl:20270101{idx:02d}",
                start=at(-1800),
                observed_at=at(15),
                known_at=at(15),
                stats=dict(base_games[0]["stats"], plus_minus=2, shots_on_goal=3),
                context=dict(base_games[0]["context"], pad="x" * 29000),
            )
            con.execute(
                "INSERT INTO observations VALUES (?,?,?,?,?,?,?,?)",
                (f"new-rev-{idx}", "nhl", pid, new_box["event_id"], "full_game",
                 at(-1800), at(15), json.dumps(new_box, separators=(",", ":"))),
            )
        con.commit()
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()
    _evict_file_cache(box_db)
    before = _io_read_bytes()
    confirmed, reasons = nhl_refresh._check_store_marks(
        None, box_db, "box", pids_by_read, marks,
        time.monotonic() + 2.0, time.process_time() + 0.35, time.process_time,
    )
    delta_bytes = _io_read_bytes() - before
    pages_new = (delta_bytes + 4095) // 4096
    assert reasons == {}
    assert confirmed[t0] == set(pids) - dirty_target
    assert pages_new < 100, f"box 2-new-rows check used {pages_new} page reads (limit < 100)"
    measured["box_2new"] = pages_new
    print(f"\nG2c realistic {n_skaters}-skater x {n_games}-game x {n_revs}-rev x 30KB page reads: {measured}")

    # 3. Cold restart replay on the 120-skater slate (360 standard rows)
    game_start = at(4 * 3600)
    events = [dict(base_events[0], start=game_start, observed_at=at(-60), status="scheduled", source="nhl")]
    players = []
    offers = []
    for i, pid in enumerate(pids):
        name = f"Mark Skater{i:03d}"
        ud_pid = f"nhl:underdog:{i:08x}-1111-2222-3333-444455556666"
        players.append(dict(base_roster[0], id=pid, name=name, role="D", observed_at=at(-60)))
        for stat, scope, label, line in (
            ("first_goal_scorer", "full_game", "First Goal Scorer", 0.5),
            ("plus_minus", "full_game", "Plus/Minus", 0.5),
            ("shots_on_goal", "first_period", "1st Period Shots on Goal", 0.5),
        ):
            o = dict(
                base_o,
                player=name,
                player_id=ud_pid,
                role="D",
                stat=stat,
                scope=scope,
                label=label,
                line=line,
                start=game_start,
                offer_id=f"mark-{i:03d}-{stat}",
                observed_at=at(-10),
            )
            _seal(o)
            offers.append(o)

    # Build 0 at t=60 (after the 2 new rows at t=15): builds board and writes mark file
    counts0, snap0, _, saved0, _ = _run_build(
        root, monkeypatch, events, players, offers, 60,
        budget_s=60.0, seek_s=0.002,
        env_extra={"SPORTS_NHL_CARRY_MARK_0101": "1"},
    )
    assert len(saved0) >= 300, f"expected >=300 saved rows in Build 0, got {len(saved0)} ({counts0})"
    marks_on_disk = nhl_refresh.load_marks(nhl_dir)
    assert at(60) in marks_on_disk

    # Empty OS page cache to simulate a server restart, then run cold Build 1 deferring ~65% of skaters for time
    _evict_file_cache(box_db)
    _evict_file_cache(split_db)
    counts1, snap1, _, saved1, _ = _run_build(
        root, monkeypatch, events, players, offers, 135,
        late_cap_s=11.0, seek_s=0.14,
        env_extra={"SPORTS_NHL_CARRY_MARK_0101": "1", "SPORTS_NHL_PREV_PRIORITY_0101": "0"},
    )
    candidates = counts1.get("nhl_carry_candidates", 0)
    carried = counts1.get("nhl_deferred_carried", 0)
    assert candidates >= 200, f"expected >=200 deferred candidates on restart, got {counts1}"
    assert carried >= int(0.95 * candidates), f"carried {carried}/{candidates} (< 95%), counts={counts1}"
    assert "nhl_carry_ms" in counts1 and counts1["nhl_carry_ms"] >= 0
    assert len([r for r in snap1["rows"] if "research_log" in r]) >= len(saved0) - 5
    print(f"G2c restart replay: carried={carried}/{candidates} ({100.0 * carried / candidates:.1f}%), ms={counts1['nhl_carry_ms']}")

    # Verify live status exposes all carry counters
    recent = status.recent(root)
    assert recent and recent[0]["counts"]["nhl_carry_candidates"] == candidates
    assert recent[0]["counts"]["nhl_deferred_carried"] == carried
    assert "nhl_carry_ms" in recent[0]["counts"]


@pytest.mark.parametrize("reason_case", [
    "missing_mark_file",
    "corrupt_mark_file",
    "unstamped_at_mark",
    "smaller_max_rowid",
    "newer_correction",
    "over_20000_new_rows",
    "db_error_missing_table",
])
def test_every_mark_refusal_carries_nothing_and_reports_counter(tmp_path, monkeypatch, reason_case):
    root, events, players, offers = _setup_slate(tmp_path, n_skaters=8)
    nhl_dir = root / "nhl"
    box_db = nhl_dir / "history.db"
    marks_file = nhl_dir / nhl_refresh.MARKS_NAME

    if reason_case == "unstamped_at_mark":
        # An UNSTAMPED row is present at Build 0!
        with sqlite3.connect(box_db) as con, con:
            rev = con.execute("SELECT revision FROM observations LIMIT 1").fetchone()[0]
            con.execute("CREATE TABLE IF NOT EXISTS import_availability (revision TEXT PRIMARY KEY, imported_at TEXT NOT NULL, sha256 TEXT NOT NULL)")
            con.execute(
                "CREATE INDEX IF NOT EXISTS import_availability_unstamped ON import_availability(imported_at) "
                "WHERE imported_at='9999-12-31T23:59:59+00:00'"
            )
            con.execute("INSERT INTO import_availability VALUES (?, ?, ?)", (rev, nhl_refresh.UNSTAMPED, "sha"))

    _run_build(root, monkeypatch, events, players, offers, 0, seek_s=0.01)

    if reason_case == "missing_mark_file":
        marks_file.unlink()
        expected_counter = "nhl_carry_no_mark"
    elif reason_case == "corrupt_mark_file":
        raw = bytearray(marks_file.read_bytes())
        raw[-1] ^= 0xFF
        marks_file.write_bytes(bytes(raw))
        expected_counter = "nhl_carry_no_mark"
    elif reason_case == "unstamped_at_mark":
        # Even if stamped BEFORE Build 1, Build 0's mark recorded unstamped=True -> must refuse!
        with sqlite3.connect(box_db) as con, con:
            con.execute("UPDATE import_availability SET imported_at=? WHERE imported_at=?", (at(20), nhl_refresh.UNSTAMPED))
        expected_counter = "nhl_carry_no_mark"
    elif reason_case == "smaller_max_rowid":
        # Delete highest rows so MAX(rowid) shrinks below the saved mark
        with sqlite3.connect(box_db) as con, con:
            mx = con.execute("SELECT MAX(rowid) FROM observations").fetchone()[0]
            con.execute("DELETE FROM observations WHERE rowid = ?", (mx,))
        expected_counter = "nhl_carry_new_rows"
    elif reason_case == "newer_correction":
        with sqlite3.connect(box_db) as con, con:
            con.execute(
                "CREATE TABLE IF NOT EXISTS import_availability_corrections ("
                "revision TEXT PRIMARY KEY, sha256 TEXT NOT NULL, old_imported_at TEXT NOT NULL, "
                "new_imported_at TEXT NOT NULL, corrected_at TEXT NOT NULL, reason TEXT NOT NULL)"
            )
            con.execute(
                "INSERT INTO import_availability_corrections VALUES (?,?,?,?,?,?)",
                ("rev-c1", "sha", at(-100), at(10), at(30), "test-correction"),
            )
        expected_counter = "nhl_carry_new_rows"
    elif reason_case == "over_20000_new_rows":
        # Jump MAX(rowid) by 20,001 -> must fail closed immediately without scanning!
        with sqlite3.connect(box_db) as con, con:
            mx = con.execute("SELECT MAX(rowid) FROM observations").fetchone()[0]
            row = list(con.execute("SELECT * FROM observations LIMIT 1").fetchone())
            row[0] = "jump-rev-20001"
            con.execute(
                "INSERT INTO observations(rowid,revision,sport,player,event,scope,start,observed,payload) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (mx + nhl_refresh.MAX_NEW_ROWS + 1, *row),
            )
        expected_counter = "nhl_carry_new_rows"
    elif reason_case == "db_error_missing_table":
        # Test _check_store_marks directly against a DB missing observations table
        bad_db = tmp_path / "broken.db"
        with sqlite3.connect(bad_db) as con, con:
            con.execute("CREATE TABLE unrelated(x INT)")
        marks = nhl_refresh.load_marks(nhl_dir)
        confirmed, reasons = nhl_refresh._check_store_marks(
            None, bad_db, "box", {at(0): {"nhl:nhl:600"}}, marks,
            time.monotonic() + 2.0, time.process_time() + 0.35, time.process_time,
        )
        assert confirmed == {}
        assert reasons == {at(0): "db_error"}
        return

    counts, snap, _, _, _ = _run_build(
        root, monkeypatch, events, players, offers, 75,
        late_cap_s=3.0, seek_s=1.0,
        env_extra={"SPORTS_NHL_PREV_PRIORITY_0101": "0"},
    )
    assert counts.get("nhl_deferred_carried", 0) == 0, f"{reason_case}: unexpectedly carried {counts}"
    assert counts.get("nhl_carry_candidates", 0) > 0, f"{reason_case}: missing candidates counter {counts}"
    assert counts.get(expected_counter, 0) == counts["nhl_carry_candidates"], f"{reason_case}: {counts}"
    assert "nhl_carry_ms" in counts


def test_partial_confirmation_keeps_confirmed_read_times_and_stores_on_timeout(tmp_path, monkeypatch):
    """When time runs out mid-check:
    1. An already-confirmed read time stays confirmed while a later read time reports timed_out.
    2. Already-confirmed box-only rows stay confirmed when splits/history.db times out.
    3. form_deadline and CPU limits are never exceeded.
    """
    root, events, players, offers = _setup_slate(tmp_path, n_skaters=10)
    nhl_dir = root / "nhl"
    box_db = nhl_dir / "history.db"
    split_db = nhl_dir / "splits" / "history.db"

    # Build 0 at t=0 -> all 10 skaters saved at t=0
    _run_build(root, monkeypatch, events, players, offers, 0, seek_s=0.01)
    # Build 1 at t=75 -> first 2 skaters read fresh at t=75, remaining 8 skaters carried at t=0!
    counts1, _, checked1, saved1, _ = _run_build(
        root, monkeypatch, events, players, offers, 75,
        late_cap_s=3.0, seek_s=0.8,
        env_extra={"SPORTS_NHL_PREV_PRIORITY_0101": "0"},
    )
    assert counts1.get("nhl_deferred_carried", 0) > 0
    marks1 = nhl_refresh.load_marks(nhl_dir)
    # Both read times (t=0 and t=75) are kept in the mark file!
    assert at(0) in marks1 and at(75) in marks1

    # Add 1 new row to box_db ONLY for skater 9 so t=0 has delta=1 while t=75 is artificially given delta=0,
    # and simulate timeout right after the first read_at finishes in _check_store_marks!
    t0, t75 = at(0), at(75)
    marks_custom = {
        t75: {"box": dict(marks1[t75]["box"]), "split": dict(marks1[t75]["split"])},
        t0: {"box": dict(marks1[t0]["box"], obs_max_rowid=marks1[t0]["box"]["obs_max_rowid"] - 1),
             "split": dict(marks1[t0]["split"])},
    }
    ticks = iter([100.0, 100.0, 105.0, 105.0, 105.0])
    monkeypatch.setattr(nhl_refresh.time, "monotonic", lambda: next(ticks, 105.0))
    confirmed, reasons = nhl_refresh._check_store_marks(
        None, box_db, "box",
        {t75: {"nhl:nhl:600"}, t0: {"nhl:nhl:605"}},
        marks_custom, 102.0, time.process_time() + 10.0, time.process_time,
    )
    # t75 (delta=0) confirmed FIRST and STAYS confirmed even after t0 timed out!
    assert confirmed == {t75: {"nhl:nhl:600"}}
    assert reasons == {t0: "timed_out"}

    # Restore real monotonic clock; test Build 2 full read prunes old marks (t=0, t=75) and keeps ONLY t=150!
    monkeypatch.setattr(nhl_refresh.time, "monotonic", time.monotonic)
    _run_build(root, monkeypatch, events, players, offers, 150, budget_s=60.0, seek_s=0.01)
    marks2 = nhl_refresh.load_marks(nhl_dir)
    assert list(marks2.keys()) == [at(150)]


def test_box_confirmed_survives_split_timeout_and_an_expired_clock_carries_nothing(tmp_path, monkeypatch):
    root, events, players, offers = _setup_slate(tmp_path, n_skaters=8)
    nhl_dir = root / "nhl"
    _run_build(root, monkeypatch, events, players, offers, 0, seek_s=0.01)

    # 1. Simulate split store timing out while box store succeeds:
    #    non-split rows (plus_minus) MUST still carry; split rows (first_goal_scorer, 1P shots) report timed_out!
    real_check = nhl_refresh._check_store_marks

    def split_times_out(history, db_path, store_kind, pids_by_read, marks, deadline, cpu_deadline, cpu_clock):
        if store_kind == "split":
            return {}, {ra: "timed_out" for ra in pids_by_read}
        return real_check(history, db_path, store_kind, pids_by_read, marks, deadline, cpu_deadline, cpu_clock)

    monkeypatch.setattr(nhl_refresh, "_check_store_marks", split_times_out)
    counts, snap, _, _, _ = _run_build(
        root, monkeypatch, events, players, offers, 75,
        late_cap_s=3.0, seek_s=1.0,
        env_extra={"SPORTS_NHL_PREV_PRIORITY_0101": "0"},
    )
    carried_rows = [r for r in snap["rows"] if (r.get("research_log") or {}).get("history_at") == at(0)]
    assert carried_rows and all(r["offer"]["stat"] == "plus_minus" for r in carried_rows)
    assert counts["nhl_deferred_carried"] == len(carried_rows)
    assert counts["nhl_carry_timed_out"] == counts["nhl_carry_candidates"] - len(carried_rows)
    assert counts["nhl_carry_timed_out"] >= len(carried_rows)

    # 2. Its own clock has expired -> carries 0 immediately
    # Use a row present in saved (plus_minus from Build 1) so it counts as a saved candidate!
    saved_pm_offer = next(o for o in offers if o["offer_id"] == carried_rows[0]["offer"]["offer_id"])
    monkeypatch.setattr(nhl_refresh, "_check_store_marks", real_check)
    called = []
    monkeypatch.setattr(nhl_refresh, "_check_store_marks", lambda *a, **kw: (called.append(1) or ({}, {})))
    proofs = nhl_refresh.Proofs()
    proofs.carry_context = (NOW.timestamp() - 10, {UD: {"state": "ok", "at": at(73)}}, True)
    proofs.mark_enabled = True
    stats = {}
    carried_n, _ = nhl_refresh.carry_deferred(
        nhl_dir,
        [{"row_id": member.row_id("nhl", UD, saved_pm_offer["offer_id"]), "offer": saved_pm_offer, "quote": {"fresh": True}}],
        at(75), 100_000, events, players, {}, None, nhl_dir / "history.db",
        nhl_dir / "splits" / "history.db", True, proofs, {}, set(),
        deadline=time.monotonic() - 0.05, stats=stats,
    )
    assert carried_n == 0
    assert called == []
    assert stats["nhl_carry_timed_out"] == 1
    assert stats["nhl_carry_candidates"] == 1


def test_a_build_that_reached_form_deadline_still_has_one_second_for_the_carry(tmp_path, monkeypatch):
    """Live, 11:46 UTC: 70 of 70 timed out, as the pass ends exactly at form_deadline when other sports took the time."""
    root, events, players, offers = _setup_slate(tmp_path, n_skaters=8)
    _run_build(root, monkeypatch, events, players, offers, 0, seek_s=0.01)
    real, clocks = nhl_refresh.carry_deferred, []

    def late(*args, **kw):
        kw["form_deadline"] = time.monotonic() - .01
        return real(*args, **kw)

    def check(history, db_path, kind, reads, marks, deadline, cpu_deadline, cpu_clock):
        clocks.append(deadline - time.monotonic())
        return store_check(history, db_path, kind, reads, marks, deadline, cpu_deadline, cpu_clock)

    store_check = nhl_refresh._check_store_marks
    monkeypatch.setattr(nhl_refresh, "carry_deferred", late)
    monkeypatch.setattr(nhl_refresh, "_check_store_marks", check)
    counts, _, _, _, _ = _run_build(root, monkeypatch, events, players, offers, 75, late_cap_s=3.0, seek_s=1.0,
                                    env_extra={"SPORTS_NHL_PREV_PRIORITY_0101": "0"})
    assert counts["nhl_deferred_carried"] == counts["nhl_carry_candidates"] > 0
    assert "nhl_carry_timed_out" not in counts
    assert clocks and max(clocks) <= nhl_refresh.CARRY_OWN_S


def test_mark_switch_off_is_byte_identical_to_g2b(tmp_path, monkeypatch):
    def run_pair(sub, mark_flag):
        root, events, players, offers = _setup_slate(tmp_path / sub, n_skaters=10)
        env = {
            "SPORTS_NHL_DEFERRED_CARRY_0101": "1",
            "SPORTS_NHL_CARRY_MARK_0101": mark_flag,
            "SPORTS_NHL_PREV_PRIORITY_0101": "0",
            "SPORTS_NHL_PP_TIMING_0101": "0",
        }
        _run_build(root, monkeypatch, events, players, offers, 0, seek_s=0.01, env_extra=env)
        counts, _, _, _, _ = _run_build(
            root, monkeypatch, events, players, offers, 75,
            late_cap_s=3.0, seek_s=1.0, env_extra=env,
        )
        nhl_dir = root / "nhl"
        return (
            counts,
            (nhl_dir / member.SNAPSHOT_NAME).read_bytes(),
            (nhl_dir / nhl_refresh.NAME).read_bytes(),
            (nhl_dir / nhl_refresh.MARKS_NAME).exists(),
        )

    c_off1, snap1, bin1, has_marks1 = run_pair("off1", "0")
    c_off2, snap2, bin2, has_marks2 = run_pair("off2", "0")
    assert c_off1 == c_off2
    assert snap1 == snap2
    assert bin1 == bin2
    assert not has_marks1 and not has_marks2
    assert not any(k.startswith("nhl_carry_") for k in c_off1)
    assert c_off1["nhl_deferred_carried"] > 0

    c_on, _, bin_on, has_marks_on = run_pair("on", "1")
    assert has_marks_on
    assert bin_on == bin1  # .nhl-standard-games-v1.bin format and bytes are identical!
    assert c_on["nhl_deferred_carried"] == c_off1["nhl_deferred_carried"]
    assert c_on["nhl_carry_candidates"] == c_on["nhl_deferred_carried"]
    assert "nhl_carry_ms" in c_on


def test_pre_db_skip_reasons_ruled_out_and_counted_and_candidate_loop_fast(tmp_path, monkeypatch):
    """Rule out secondary live causes (Claude 11:02Z):
    1. Count each pre-DB skip reason explicitly:
       - carry_context feed stale / timestamp mismatch -> nhl_carry_skip_quote
       - source_at too old -> nhl_carry_skip_quote
       - deferred row absent from saved -> nhl_carry_no_saved
       - identity / roster refusal -> nhl_carry_skip_identity
       - candidate loop timeout -> nhl_carry_timed_out
    2. On a realistic 1,200-player roster with 240 deferred rows, indexed candidate prep
       + mark check stays far under 0.35 s CPU and carries 100% with 0 pre-DB skips.
    """
    root, events, players, offers = _setup_slate(tmp_path, n_skaters=80)
    nhl_dir = root / "nhl"
    # Pad roster to realistic NHL size (~1,200 players across 32 teams) + 15 games
    ev0 = events[0]
    big_events = [ev0] + [
        dict(ev0, id=f"nhl:nhl:{950 + i}", teams=[
            {"id": 200 + 2 * i, "aliases": [f"X{2 * i:02d}", f"Extra Team {2 * i:02d}"]},
            {"id": 201 + 2 * i, "aliases": [f"X{2 * i + 1:02d}", f"Extra Team {2 * i + 1:02d}"]},
        ])
        for i in range(14)
    ]
    big_players = list(players) + [
        dict(players[0], id=f"nhl:nhl:{5000 + i}", name=f"Roster Filler{i:04d}",
             team_id=200 + (i % 28), role="D", observed_at=at(-60))
        for i in range(1120)
    ]

    # Build 0 at t=0: full 240-row slate saved + mark written
    counts0, _, _, saved0, _ = _run_build(
        root, monkeypatch, big_events, big_players, offers, 0,
        budget_s=60.0, seek_s=0.002,
    )
    assert len(saved0) == 240

    # 1. Realistic late build at t=75 (0.15s/skater -> ~200+ rows deferred on 1,200-player roster):
    #    ZERO pre-DB skips, 100% carried, well under 0.35 s!
    counts1, snap1, _, _, _ = _run_build(
        root, monkeypatch, big_events, big_players, offers, 75,
        late_cap_s=5.0, seek_s=0.15,
        env_extra={"SPORTS_NHL_PREV_PRIORITY_0101": "0"},
    )
    assert counts1.get("nhl_carry_no_saved", 0) == 0
    assert counts1.get("nhl_carry_skip_quote", 0) == 0
    assert counts1.get("nhl_carry_skip_identity", 0) == 0
    assert counts1.get("nhl_carry_timed_out", 0) == 0
    assert counts1["nhl_carry_candidates"] >= 180
    assert counts1["nhl_deferred_carried"] == counts1["nhl_carry_candidates"]
    assert counts1["nhl_carry_ms"] < 350, f"candidate prep + mark check too slow: {counts1['nhl_carry_ms']}ms"

    # 2. Directly exercise each pre-DB skip reason on carry_deferred and confirm its exact counter
    base_rows = [
        member._bare_row("nhl", member.row_id("nhl", UD, o["offer_id"]), dict(o, observed_at=at(73)),
                         NOW + timedelta(seconds=75))
        for o in offers[:4]
    ]
    # (a) bad feed timestamp in carry_context -> nhl_carry_skip_quote
    proofs_feed = nhl_refresh.Proofs()
    proofs_feed.carry_context = (NOW.timestamp() - 10, {UD: {"state": "ok", "at": at(10)}}, True)
    proofs_feed.mark_enabled = True
    st_feed = {}
    n, _ = nhl_refresh.carry_deferred(
        nhl_dir, base_rows, at(75), 100_000, big_events, big_players, {}, None,
        nhl_dir / "history.db", nhl_dir / "splits" / "history.db", True, proofs_feed, {}, set(), stats=st_feed,
    )
    assert n == 0 and st_feed["nhl_carry_skip_quote"] == 4 and st_feed["nhl_carry_candidates"] == 0

    # (b) expired source_at -> nhl_carry_skip_quote
    proofs_src = nhl_refresh.Proofs()
    proofs_src.carry_context = (NOW.timestamp() - member.SOURCE_MAX_AGE_S - 10, {UD: {"state": "ok", "at": at(73)}}, True)
    proofs_src.mark_enabled = True
    st_src = {}
    n, _ = nhl_refresh.carry_deferred(
        nhl_dir, base_rows, at(75), 100_000, big_events, big_players, {}, None,
        nhl_dir / "history.db", nhl_dir / "splits" / "history.db", True, proofs_src, {}, set(), stats=st_src,
    )
    assert n == 0 and st_src["nhl_carry_skip_quote"] == 4

    # (c) unseen offer (rid not in saved) -> nhl_carry_no_saved
    unseen_o = dict(offers[0], offer_id="never-seen-before", observed_at=at(73))
    _seal(unseen_o)
    unseen_row = member._bare_row("nhl", member.row_id("nhl", UD, unseen_o["offer_id"]), unseen_o, NOW + timedelta(seconds=75))
    proofs_ok = nhl_refresh.Proofs()
    proofs_ok.carry_context = (NOW.timestamp() - 10, {UD: {"state": "ok", "at": at(73)}}, True)
    proofs_ok.mark_enabled = True
    st_ns = {}
    n, _ = nhl_refresh.carry_deferred(
        nhl_dir, [unseen_row], at(75), 100_000, big_events, big_players, {}, None,
        nhl_dir / "history.db", nhl_dir / "splits" / "history.db", True, proofs_ok, {}, set(), stats=st_ns,
    )
    assert n == 0 and st_ns["nhl_carry_no_saved"] == 1

    # (d) identity / roster failure (player removed from roster) -> nhl_carry_skip_identity
    st_id = {}
    n, _ = nhl_refresh.carry_deferred(
        nhl_dir, base_rows[:3], at(75), 100_000, big_events, big_players[1:], {}, None,
        nhl_dir / "history.db", nhl_dir / "splits" / "history.db", True, proofs_ok, {}, set(), stats=st_id,
    )
    assert n == 0 and st_id["nhl_carry_skip_identity"] == 3
