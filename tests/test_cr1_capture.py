"""cr-1 capture (cr1_capture.py, flag CS2_CR1_CAPTURE, default off): a shadow logger of the cr-1 candidate's inputs.
Checks: flag off adds nothing and creates no file; on, the live pick / forecast rows are byte-identical to off; the rank
read runs outside the pick-log lock; an unchanged forecast writes no capture; member rows are never captured; a failing
rank read or store never breaks a write; the rank rule is 'latest snapshot strictly before the match day'; bounded
storage that never deletes (skip-and-count at the cap) and paging; only perf-2-route rows; the rank read runs on its own
thread and never holds the pick-log writer (even a read that never returns); a failed or slow rank read is never retried
per row (cooldown), a busy HLTV pool is never waited for, and 700 members logging at once while the rank read fails slowly
are not held up by it. Nothing here touches a grade."""
import copy
import datetime as dt
import sqlite3
import threading
import time

import pytest

import cr1_capture
import picklog
from tests import test_forecast_record as tfr

_real_pool_busy = getattr(cr1_capture, "_pool_busy", None)         # the store fixture stubs it; the busy-pool test puts it back
NOW = dt.datetime.now(dt.timezone.utc)
START = (NOW + dt.timedelta(hours=6)).isoformat(timespec="seconds")
RETRIEVED = NOW.isoformat(timespec="seconds")     # one fixed odds time for every mode (the fixture stamps the wall clock)
PERF = {"version": "perf-2", "lambda": 9.1, "lambda_kills": 16.2, "hs_per_kill": 0.56, "spread_c_kills": 1.442,
        "round_share": {"team": 0.51, "team_id": 4608, "opp": 0.49, "opp_id": 9565}, "hltv_opp_team": 9565}
VOLATILE = {"logged_at", "first_logged_at", "updated_at", "last_seen", "seen_at", "graded_at"}   # wall-clock stamps only


def _res():
    res = tfr.mk_res(copy.deepcopy(tfr.tp_answer(retrieved_at=RETRIEVED)), nm_over={"slug": "hltv-2400124", "start": START})
    res["grader_inputs"]["perf"] = copy.deepcopy(PERF)
    res["grader_inputs"]["bo"] = 3
    res["grade"]["projection_source"] = "perf-2"
    return res


def _reset(monkeypatch):
    keys = getattr(cr1_capture, "COUNT_KEYS", ())
    for name, val in (("_INIT", [None]), ("_ROWS", [None]), ("_CACHE", {}), ("_COOL", [0.0]),
                      ("_COUNTS", dict.fromkeys(keys, 0)), ("_PENDING", dict.fromkeys(keys, 0)), ("_pool_busy", lambda: False)):
        monkeypatch.setattr(cr1_capture, name, val, raising=False)


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setattr(picklog, "DB", tmp_path / "picks.db")
    monkeypatch.setattr(picklog, "_SCHEMA_OK", [False])
    monkeypatch.setattr(picklog, "data_revision", lambda: "matches=1")
    _reset(monkeypatch)
    reads = []
    monkeypatch.setattr(cr1_capture, "_read_ranks",
                        lambda day, *ids: (reads.append((day, picklog._LOCK.locked(), threading.current_thread().name)),
                                           (dt.date(2026, 12, 1), {4608: 12, 9565: 3, 77: 1}))[1])
    yield tmp_path, reads
    assert not hasattr(cr1_capture, "wait_idle") or cr1_capture.wait_idle(10)     # no read left running past the test


def _warm(cin):
    """Start the day's background read and wait for it (the rows logged after it use the cached day)."""
    first = cr1_capture.prefetch(cin)
    assert cr1_capture.wait_idle(10)
    return first


def _write(res, test=2):
    return picklog.write_row(picklog.pick_row(res, tfr.verdict(res["grade"]), test=test))


def _live(db, pid):
    """Whole pick and forecast rows (every column but the wall-clock stamps in VOLATILE), plus every other table's rows."""
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    try:
        keep = lambda r: tuple((k, r[k]) for k in r.keys() if k not in VOLATILE)
        f = [keep(r) for r in con.execute("SELECT * FROM forecasts WHERE pick_id = ? ORDER BY id", (pid,))]
        p = [keep(r) for r in con.execute("SELECT * FROM picks WHERE id = ?", (pid,))]
        tables = sorted(r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'"))
        other = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables if t not in ("picks", "forecasts")}
        return f, p, tables, other
    finally:
        con.close()


def test_flag_off_adds_nothing_and_on_leaves_every_live_row_identical(store, monkeypatch):
    tmp, reads = store
    out = {}
    for mode in ("off", "on", "read_fails", "save_fails"):
        (tmp / mode).mkdir()
        monkeypatch.setattr(picklog, "DB", tmp / mode / "picks.db")      # each mode its own folder (capture file sits beside it)
        monkeypatch.setattr(picklog, "_SCHEMA_OK", [False])
        _reset(monkeypatch)
        with monkeypatch.context() as m:
            if mode == "off":
                m.delenv(cr1_capture.FLAG, raising=False)
            else:
                m.setenv(cr1_capture.FLAG, "1")
            if mode == "read_fails":
                m.setattr(cr1_capture, "_read_ranks", lambda day, *ids: 1 / 0)
            if mode == "save_fails":
                m.setattr(cr1_capture, "_connect", lambda: 1 / 0)
            res = _res()
            if mode in ("on", "read_fails"):
                _warm({"match_start": START, "team_id": 1, "opp_id": 2})       # the day's read, off the writer thread
            row = picklog.pick_row(res, tfr.verdict(res["grade"]), test=2)
            assert ("_cr1" in row) == (mode != "off")
            pid = picklog.write_row(row)
        out[mode] = _live(picklog.DB, pid)
        cap = cr1_capture.db_path()
        if mode in ("off", "save_fails"):
            assert not cap.exists()
        else:
            con = sqlite3.connect(cap)
            rows = con.execute("SELECT forecast_id, pick_id, own_rank, opp_rank, snap_date, reason, team_id, opp_id, bo, prop, scope "
                               "FROM cr1_capture").fetchall()
            fid = sqlite3.connect(picklog.DB).execute("SELECT id FROM forecasts WHERE pick_id = ?", (pid,)).fetchone()[0]
            con.close()
            assert len(rows) == 1 and rows[0][0] == fid and rows[0][1] == pid
            if mode == "on":
                assert rows[0][2:5] == (12, 3, "2026-12-01") and rows[0][5] is None
                assert rows[0][6:] == (4608, 9565, 3, "kills", "12")
            else:
                assert rows[0][2] is None and rows[0][5].startswith("rank read skipped (cooldown")
    # every column of the pick and its forecast (wall-clock stamps aside) and every other table are identical with the
    # capture off, on, or failing
    assert all(v == out["off"] for v in out.values()), {k: v for k, v in out.items() if v != out["off"]}
    assert reads and not any(r[1] for r in reads)            # the rank read happened outside the pick-log lock
    assert all(r[2] == "cr1-rank-read" for r in reads)        # ... and on its own thread, never the pick-log writer


def test_unchanged_forecast_writes_no_capture_and_members_never_captured(store, monkeypatch):
    tmp, reads = store
    monkeypatch.setenv(cr1_capture.FLAG, "1")
    res = _res()
    pid = _write(res)
    pid2 = _write(_res())                                  # same line / side / grade: the pick log appends no forecast
    assert pid == pid2
    con = sqlite3.connect(cr1_capture.db_path())
    assert con.execute("SELECT count(*) FROM cr1_capture").fetchone()[0] == 1
    con.close()
    member = _res()
    row = picklog.pick_row(member, tfr.verdict(member["grade"]), test=False)
    assert "_cr1" not in row


def test_rank_rule_is_strictly_before_the_match_day(monkeypatch):
    calls = []

    class Cur:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def execute(self, sql, params=None):
            calls.append((sql, params))

        def fetchone(self):
            return (dt.date(2026, 12, 2),)

        def fetchall(self):
            return [(4608, 12)]

    class Con:
        def cursor(self):
            return Cur()

        def close(self):
            pass

    import hltv
    monkeypatch.setattr(hltv, "_connect", lambda: Con())
    snap, ranks = cr1_capture._read_ranks(dt.date(2026, 12, 3))
    assert snap == dt.date(2026, 12, 2) and ranks == {4608: 12}          # 9565 absent from the snapshot = unranked
    sql = " ".join(c[0] for c in calls)
    assert "date < %s" in sql and calls[1][1] == (dt.date(2026, 12, 3),)
    assert "WHERE date = %s LIMIT %s" in calls[2][0] and calls[2][1] == (dt.date(2026, 12, 2), cr1_capture.SNAP_MAX)
    for col in ("date", "rank", "teamid"):                              # team_rankings(date, rank, teamid, points)
        assert col in sql


def test_prefetch_never_raises_and_records_why():
    assert cr1_capture.prefetch(None) is None
    assert cr1_capture.prefetch({"match_start": None})["reason"] == "no match start"
    assert cr1_capture.prefetch({"match_start": START, "team_id": 1})["reason"] == "team or opponent not identified in HLTV"
    assert cr1_capture.inputs_of(None, None, None, 2) is None


def _pre(i=0):
    return {"in": {"prop": "kills", "scope": "1", "team_id": 1, "opp_id": 2, "source": "perf-2"}, "read_at": NOW.isoformat(),
            "own_rank": 1, "opp_rank": 2}


def test_storage_never_deletes_and_skips_at_the_cap(store, monkeypatch):
    monkeypatch.setattr(cr1_capture, "MAX_ROWS", 5)
    old = (NOW - dt.timedelta(days=400)).isoformat(timespec="seconds")     # far older than any retention window
    wrote = [cr1_capture.save(100 + i, 7, old if i < 3 else NOW.isoformat(timespec="seconds"), _pre()) for i in range(8)]
    assert wrote == [True] * 5 + [False] * 3
    assert not cr1_capture.save(100, 7, NOW.isoformat(), _pre())            # same forecast id again: never duplicated
    con = sqlite3.connect(cr1_capture.db_path())
    ids = [r[0] for r in con.execute("SELECT forecast_id FROM cr1_capture ORDER BY id")]
    stored = dict(con.execute("SELECT name, n FROM cr1_counts"))
    con.close()
    assert ids == [100, 101, 102, 103, 104]                                # the OLDEST rows are kept: nothing is deleted
    assert stored["saved"] == 5 and stored["skipped_at_cap"] == 4          # the repeat id is also refused at the cap
    assert not hasattr(cr1_capture, "prune")
    src = open(cr1_capture.__file__, encoding="utf-8").read().upper()
    assert "DELETE FROM CR1_CAPTURE" not in src
    p = cr1_capture.page(after_id=0, limit=2)
    assert len(p["rows"]) == 2 and not p["done"] and p["counts"]["stored"]["skipped_at_cap"] == 4
    seen = [r["forecast_id"] for r in p["rows"]]
    while not p["done"]:
        p = cr1_capture.page(after_id=p["next_after"], limit=2)
        seen += [r["forecast_id"] for r in p["rows"]]
    assert seen == ids
    assert len(cr1_capture.page(after_id=0, limit=10 ** 9)["rows"]) <= cr1_capture.PAGE_MAX


def test_the_cap_counts_rows_written_by_another_process(store, monkeypatch):
    monkeypatch.setattr(cr1_capture, "MAX_ROWS", 3)
    assert cr1_capture.save(1, 1, NOW.isoformat(), _pre())
    con = sqlite3.connect(cr1_capture.db_path())                           # a second writer process adds two rows
    con.executemany("INSERT INTO cr1_capture (forecast_id, pick_id) VALUES (?, ?)", [(50, 1), (51, 1)])
    con.commit()
    con.close()
    assert not cr1_capture.save(2, 1, NOW.isoformat(), _pre())             # the store already holds MAX_ROWS rows
    assert cr1_capture.counts()["since_start"]["skipped_at_cap"] == 1


def test_counters_survive_a_restart_and_failures_are_counted(store, monkeypatch):
    assert cr1_capture.save(1, 1, NOW.isoformat(), _pre())
    _reset(monkeypatch)                                                    # a restart: memory counters back to 0
    assert cr1_capture.save(2, 1, NOW.isoformat(), _pre())
    with monkeypatch.context() as m:
        m.setattr(cr1_capture, "_connect", lambda: 1 / 0)
        assert not cr1_capture.save(3, 1, NOW.isoformat(), _pre())
    c = cr1_capture.counts()
    assert c["stored"]["saved"] == 2 and c["since_start"]["saved"] == 1 and c["since_start"]["save_failed"] == 1


def test_only_perf2_route_rows_are_captured(store, monkeypatch):
    monkeypatch.setenv(cr1_capture.FLAG, "1")
    for src, want in (("perf-2", True), ("perf-cm2", False), ("perf-2-bo3", False), ("legacy", False), (None, False)):
        res = _res()
        res["grade"]["projection_source"] = src
        assert (cr1_capture.inputs_of(res, res["grade"], res["grader_inputs"], 2) is not None) is want, src
    assert cr1_capture.counts()["since_start"]["not_perf2_route"] == 4


def _cin(day_offset=0, team=4608, opp=9565):
    st = (NOW + dt.timedelta(days=day_offset, hours=6)).isoformat(timespec="seconds")
    return {"match_start": st, "team_id": team, "opp_id": opp, "prop": "kills", "scope": "1", "source": "perf-2"}


def test_a_failed_or_slow_read_is_not_retried_per_row(store, monkeypatch):
    reads = []

    def failing(day, *ids):
        reads.append(day)
        time.sleep(0.05)
        raise TimeoutError("statement timeout")
    monkeypatch.setattr(cr1_capture, "_read_ranks", failing)
    first = _warm(_cin(0))
    out = [cr1_capture.prefetch(_cin(i % 3, 4608 + i, 9565)) for i in range(12)]   # 3 match days, 12 team pairs
    assert len(reads) == 1                                                 # one read, then the cooldown skips every row
    assert first["reason"].startswith("rank read pending")
    assert all(o["reason"].startswith("rank read skipped (cooldown") for o in out)
    c = cr1_capture.counts()["since_start"]
    assert c["rank_read_failed"] == 1 and c["rank_read_skipped_cooldown"] == 12
    # a SLOW success also starts the cooldown (the value is still used and cached)
    _reset(monkeypatch)
    monkeypatch.setattr(cr1_capture, "SLOW_S", 0.01)
    monkeypatch.setattr(cr1_capture, "_read_ranks", lambda day, *ids: (time.sleep(0.05), (dt.date(2026, 12, 1), {4608: 5}))[1])
    _warm(_cin(0))
    a = cr1_capture.prefetch(_cin(0))
    b = cr1_capture.prefetch(_cin(1))                                      # another match day: skipped, cooling down
    c2 = cr1_capture.prefetch(_cin(0, 4608, 77))                           # the cached day: served from the cache
    assert a["own_rank"] == 5 and b["reason"].startswith("rank read skipped (cooldown") and c2["own_rank"] == 5


def test_one_snapshot_read_per_match_day_serves_every_team(store):
    tmp, reads = store
    _warm(_cin(0))
    _warm(_cin(1))
    out = [cr1_capture.prefetch(_cin(0, t, 9565)) for t in (4608, 77, 5, 6)] + [cr1_capture.prefetch(_cin(1))]
    assert [r[0] for r in reads] == [(NOW + dt.timedelta(hours=6)).date(), (NOW + dt.timedelta(days=1, hours=6)).date()]
    assert [o.get("own_rank") for o in out] == [12, 1, None, None, 12] and all(o["opp_rank"] == 3 for o in out)


def test_a_busy_hltv_pool_or_breaker_is_never_waited_for(store, monkeypatch):
    import hltv
    calls = []
    monkeypatch.setattr(cr1_capture, "_read_ranks", lambda day, *ids: calls.append(day))
    monkeypatch.setattr(cr1_capture, "_pool_busy", _real_pool_busy)
    monkeypatch.setattr(hltv._CONNS, "stats", lambda: {"open": hltv.POOL_MAX, "idle": 0, "max": hltv.POOL_MAX})
    t0 = time.time()
    r = cr1_capture.prefetch(_cin(0))
    assert time.time() - t0 < 1 and r["reason"] == "rank read skipped (HLTV pool busy or breaker on)" and not calls
    monkeypatch.setattr(hltv._CONNS, "stats", lambda: {"open": 3, "idle": 1, "max": hltv.POOL_MAX})
    monkeypatch.setattr(hltv, "_DOWN_UNTIL", [time.time() + 60])
    assert cr1_capture.prefetch(_cin(0))["reason"] == "rank read skipped (HLTV pool busy or breaker on)" and not calls
    assert cr1_capture.counts()["since_start"]["rank_read_skipped_busy"] == 2


def test_700_members_log_at_once_while_the_rank_read_fails_slowly(store, monkeypatch):
    """The pick-log writer is shared with members' pick logging. With the flag ON and every rank read failing after 0.5 s,
    700 members logging at the same moment as 60 board rows (12 match days) are all written, the read is tried ONCE, and
    the queue drains in about the time it takes with the flag OFF."""
    tmp, _ = store
    reads = []

    def slow_fail(day, *ids):
        reads.append(day)
        time.sleep(0.5)
        raise TimeoutError("statement timeout")

    def run(flag):
        folder = tmp / f"load_{flag}"
        folder.mkdir()
        monkeypatch.setattr(picklog, "DB", folder / "picks.db")
        monkeypatch.setattr(picklog, "_SCHEMA_OK", [False])
        _reset(monkeypatch)
        monkeypatch.setattr(cr1_capture, "_read_ranks", slow_fail)
        if flag:
            monkeypatch.setenv(cr1_capture.FLAG, "1")
        else:
            monkeypatch.delenv(cr1_capture.FLAG, raising=False)
        picklog.write_row(picklog.pick_row(_res(), tfr.verdict(_res()["grade"]), test=False))   # schema + writer warm-up
        members = []
        for i in range(700):
            r = _res()
            r["player_block"]["player"] = {"nick": f"m{i}", "slug": f"m{i}", "id": 10 ** 6 + i}
            members.append(r)
        board = []
        for i in range(60):
            r = _res()
            r["player_block"]["player"] = {"nick": f"b{i}", "slug": f"b{i}", "id": 2 * 10 ** 6 + i}
            r["next_match"]["start"] = (NOW + dt.timedelta(days=i % 12, hours=6)).isoformat(timespec="seconds")
            r["next_match"]["slug"] = f"hltv-{3000000 + i}"
            board.append(r)
        gate = threading.Barrier(700 + 1)

        def member(r):
            gate.wait()
            picklog.log_async(r, tfr.verdict(r["grade"]), test=False)
        threads = [threading.Thread(target=member, args=(r,)) for r in members]
        for t in threads:
            t.start()
        t0 = time.time()
        for i, r in enumerate(board[:30]):                                 # board rows queued just before and among them
            picklog.log_async(r, tfr.verdict(r["grade"]), test=2)
        gate.wait()
        for r in board[30:]:
            picklog.log_async(r, tfr.verdict(r["grade"]), test=2)
        for t in threads:
            t.join()
        deadline = time.time() + 300
        while time.time() < deadline:
            con = sqlite3.connect(picklog.DB)
            n = con.execute("SELECT count(*) FROM picks").fetchone()[0]
            con.close()
            if n >= 1 + 700 + 60:
                break
            time.sleep(0.05)
        return n, time.time() - t0

    n_off, t_off = run(False)
    assert n_off == 761 and reads == []
    n_on, t_on = run(True)
    assert n_on == 761                                                     # every member row written
    assert cr1_capture.wait_idle(10)
    assert len(reads) == 1                                                 # one failed read, then the cooldown: no per-row retry
    print(f"cr1 load700: drain flag off {t_off:.2f} s, flag on with a failing 0.5 s read {t_on:.2f} s")
    assert t_on < t_off + 3.0, (t_on, t_off)                               # the read never runs on the writer: noise only
    c = cr1_capture.counts()["since_start"]
    assert c["rank_read_failed"] == 1 and c["rank_read_pending"] == 1 and c["saved"] == 60
    assert c["rank_read_skipped_inflight"] + c["rank_read_skipped_cooldown"] == 59


def test_a_rank_read_that_never_returns_does_not_hold_the_pick_log_writer(store, monkeypatch):
    """Review finding 4 (Dec 3): the read ran on the single pick-log writer (shared with members' pick logging), so a slow
    read held it (up to ~26 s per read in the real worst case). Now the writer only starts the read; the read runs on its
    own thread, and member rows logged meanwhile are written at once."""
    monkeypatch.setenv(cr1_capture.FLAG, "1")
    release = threading.Event()
    where = []

    def stuck(day, *ids):
        where.append(threading.current_thread().name)
        release.wait(30)
        return dt.date(2026, 12, 1), {4608: 12, 9565: 3}
    monkeypatch.setattr(cr1_capture, "_read_ranks", stuck)
    try:
        t0 = time.time()
        pid = _write(_res())                                               # a board row: its day is not cached yet
        member = _res()
        member["player_block"]["player"] = {"nick": "m1", "slug": "m1", "id": 10 ** 6}
        mid = picklog.write_row(picklog.pick_row(member, tfr.verdict(member["grade"]), test=False))
        took = time.time() - t0
        assert pid and mid and took < 1.0, took                            # neither write waited for the stuck read
        assert where and where[0] == "cr1-rank-read" and where[0] != threading.current_thread().name
        con = sqlite3.connect(cr1_capture.db_path())
        reason = con.execute("SELECT reason FROM cr1_capture").fetchone()[0]
        con.close()
        assert reason.startswith("rank read pending")
        assert cr1_capture.prefetch(_cin(0))["reason"].startswith("rank read skipped (another read in flight")
    finally:
        release.set()
    assert cr1_capture.wait_idle(10)
    assert cr1_capture.prefetch(_cin(0))["own_rank"] == 12                 # later rows use the day the read cached
