"""storage-1220: lossless rowid-preserving repack of the soccer / tennis stores + the soccer write stops."""
import json
import sqlite3
import sys
import time
from collections import namedtuple
from contextlib import closing

import pytest

from sports import expansion_archive as xa
from sports import expansion_forecasts as fc
from sports import expansion_learning as learn
from sports import expansion_repack as rp
from sports import expansion_settle as settle
from sports import storage_room

NOW = "2026-12-20T12:00:00Z"
MIB = 1024**2
USAGE = namedtuple("usage", "total used free")


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("SPORTS_REPACK_1220", raising=False)
    return tmp_path


def _forecast(i, start, archived):
    body = {"id": f"f{i:06d}", "identity": {"player_id": f"p{i}", "event_id": f"e{i // 20}", "competition": "eng.1"},
            "stat": "shots", "line": 1.5, "side": "over", "start": start, "sport": "soccer",
            "grade_reason": ["x" * 40] * 3, "inputs": "y" * (60 if archived else 3000)}
    if archived:
        body["archived"] = "forecasts-000001.jsonl.xz"
    return body


def build_forecasts(sport="soccer", n=600, fresh=40, stale=(100, 101), starts=None):
    """n rows: archived stubs, two never-checked stale rows, `fresh` newest rows not archived yet. Rows are first written
    full, then slimmed in place, as the archive does, so the pages are left sparse."""
    with closing(fc.connect(sport)) as c:
        for i in range(n):
            start = "2026-11-20T12:00:00Z" if i < n - fresh else "2026-12-20T18:00:00Z"
            f = _forecast(i, start, False)
            c.execute("INSERT INTO forecasts VALUES (?,?,?,?,?,?)",
                      (f["id"], f"k{i}", "eng.1", f["identity"]["event_id"], start, json.dumps(f)))
            if i % 3 == 0:
                c.execute("INSERT INTO reviews VALUES (?,?,?,?)", (f"r{i}", f["id"], NOW, json.dumps({"actual": i % 4})))
        c.commit()
        for rid, payload in c.execute("SELECT rowid,payload FROM forecasts ORDER BY rowid").fetchall():
            i = rid - 1
            if i >= n - fresh or i in stale:
                continue
            f = json.loads(payload)
            f.update(inputs="y" * 60, archived="forecasts-000001.jsonl.xz")
            c.execute("UPDATE forecasts SET payload=? WHERE rowid=?", (json.dumps(f), rid))
        c.commit()
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def snapshot(path):
    with closing(sqlite3.connect(path)) as c:
        return {t: c.execute(f"SELECT rowid,* FROM {t} ORDER BY rowid").fetchall()
                for t in ("forecasts", "reviews") if c.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()}


def pairs(sport="soccer"):
    out, after = [], 0
    through = None
    while True:
        page = settle.export(sport, after=after, limit=400, paired=True, through=through)
        through = page["through"]
        out += [(r["pos"], r["id"], r["payload_sha256"]) for r in page["rows"]]
        if page["next"] is None:
            return through, out
        after = page["next"]


def test_repack_keeps_every_row_and_rowid_and_frees_pages(root):
    build_forecasts()
    path = root / "soccer" / "forecasts.db"
    before, export_before, live_before = snapshot(path), pairs(), xa.live_bytes(path)
    rep = rp.repack_table(path, NOW, time.monotonic() + 30, batch=100)
    assert snapshot(path) == before                          # ids, rowids, every column byte-identical
    assert pairs() == export_before                          # paired export: same positions, ids, payload hashes, through
    assert rep["rows"] == 600 - 40 - 2 and rep["stepped"] == 2 and rep["state"] == "caught_up"
    assert rep["after_bytes"] < live_before and xa.live_bytes(path) < live_before
    with closing(sqlite3.connect(path)) as c:
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        # stops at the first fresh (unarchived, recent) row: never the hot tail
        assert c.execute("SELECT through FROM repack_progress WHERE tbl='forecasts'").fetchone()[0] == 600 - 40
    again = rp.repack_table(path, NOW, time.monotonic() + 30, batch=100)
    assert again["rows"] == 0 and again["state"] == "caught_up" and snapshot(path) == before


def test_stale_unarchived_rows_are_stepped_over_not_rewritten(root):
    build_forecasts(n=60, fresh=5, stale=(0, 1))
    path = root / "soccer" / "forecasts.db"
    before = snapshot(path)
    old = "2026-11-25T00:00:00Z"                             # stale only once the rows are 8+ days past their start
    assert rp.repack_table(path, old, time.monotonic() + 30)["rows"] == 0
    rep = rp.repack_table(path, NOW, time.monotonic() + 30, batch=10)
    assert rep["stepped"] == 2 and rep["rows"] == 60 - 5 - 2 and snapshot(path) == before


def test_plan_never_takes_the_newest_row():
    rows = [(1, 1, "a"), (2, 1, "a"), (3, 1, "a")]
    assert rp._plan(rows, "z", newest=3) == (True, 2)
    assert rp._plan(rows, "0", newest=1) == (False, None)
    assert rp._plan([(1, 0, "2026-12-19"), (2, 1, "a")], "2026-12-12", newest=9) == (False, None)
    assert rp._plan([(1, 0, "2026-12-01"), (2, 1, "a")], "2026-12-12", newest=9) == (False, 1)


def test_a_failure_inside_a_batch_leaves_the_store_untouched(root, monkeypatch):
    build_forecasts(n=120, fresh=10)
    path = root / "soccer" / "forecasts.db"
    before = snapshot(path)

    def boom(*a):
        raise RuntimeError("crash between rewrite and commit")
    monkeypatch.setattr(rp, "_save", boom)
    with pytest.raises(RuntimeError):
        rp.repack_table(path, NOW, time.monotonic() + 30, batch=50)
    assert snapshot(path) == before
    with closing(sqlite3.connect(path)) as c:
        assert not c.execute("SELECT 1 FROM sqlite_master WHERE name='repack_progress'").fetchone()   # rolled back too
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert rp.run("soccer", now=NOW, budget=5)["forecasts"]["error"].startswith("RuntimeError")


def test_a_verification_mismatch_rolls_back(root, monkeypatch):
    build_forecasts(n=50, fresh=5)
    path = root / "soccer" / "forecasts.db"
    before = snapshot(path)
    real = sqlite3.connect

    class Rows(list):
        def fetchall(self):
            return list(self)

    class Conn:                                             # the re-read after the rewrite sees one changed value
        def __init__(self, *a, **k):
            self._c, self._reads = real(*a, **k), 0

        def execute(self, sql, *a):
            cur = self._c.execute(sql, *a)
            if sql.startswith("SELECT rowid,") and "ORDER BY rowid" in sql and "LIMIT" not in sql:
                self._reads += 1
                if self._reads % 2 == 0:
                    rows = cur.fetchall()
                    return Rows([rows[0][:-1] + ("changed",)] + rows[1:] if rows else rows)
            return cur

        def __getattr__(self, name):
            return getattr(self._c, name)

    monkeypatch.setattr(rp.sqlite3, "connect", Conn)
    with pytest.raises(RuntimeError, match="verification"):
        rp.repack_table(path, NOW, time.monotonic() + 30)
    monkeypatch.setattr(rp.sqlite3, "connect", real)
    assert snapshot(path) == before


def test_a_store_held_by_another_writer_is_busy_not_an_error(root):
    build_forecasts(n=50, fresh=5)
    path = root / "soccer" / "forecasts.db"
    before = snapshot(path)
    with closing(sqlite3.connect(path, isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")
        rep = rp.repack_table(path, NOW, time.monotonic() + 5)
        other.execute("ROLLBACK")
    assert rep["state"] == "busy" and rep["rows"] == 0 and "error" not in rep
    assert snapshot(path) == before


def test_learning_predictions_wait_for_the_second_slimming(root):
    with closing(learn.connect("soccer")) as c:
        for i in range(30):
            payload = {"model_version": "m", "x": "y" * 2000}
            c.execute("INSERT INTO predictions VALUES (?,?,?,?,?,?,?,?,?)",
                      (f"p{i}", "eng.1", f"e{i}", f"pl{i}", "shots", "regulation", "2026-12-19T00:00:00Z", NOW,
                       json.dumps(payload)))
        c.commit()
        for i in range(30):
            v2 = i < 10 or i > 20
            slim = {"model_version": "m", "archived": "learning-000001.jsonl.xz", **({"storage_version": 2} if v2 else {})}
            c.execute("UPDATE predictions SET payload=? WHERE id=?", (json.dumps(slim), f"p{i}"))
        c.commit()
    path = root / "soccer" / "learning.db"
    with closing(sqlite3.connect(path)) as c:
        before = c.execute("SELECT rowid,* FROM predictions ORDER BY rowid").fetchall()
    rep = rp.repack_table(path, NOW, time.monotonic() + 30)
    with closing(sqlite3.connect(path)) as c:
        assert c.execute("SELECT rowid,* FROM predictions ORDER BY rowid").fetchall() == before
        assert c.execute("SELECT through FROM repack_progress WHERE tbl='predictions'").fetchone()[0] == 10
    assert rep["rows"] == 10


def test_switch_off_is_a_no_op(root, monkeypatch):
    build_forecasts(n=40, fresh=4)
    path = root / "soccer" / "forecasts.db"
    before = snapshot(path)
    monkeypatch.setenv("SPORTS_REPACK_1220", "0")
    result = {"upkeep": {}, "storage": {"x": 1}}
    assert rp.after_cycle("soccer", result) is result and result == {"upkeep": {}, "storage": {"x": 1}}
    assert rp.run("soccer") == {"state": "off"}
    assert snapshot(path) == before and not (root / "soccer" / "learning-status.json").exists()


def test_after_cycle_reports_and_refreshes_storage(root):
    build_forecasts(n=200, fresh=20)
    result = {"sport": "soccer", "upkeep": {"forecasts": {}}, "storage": {}}
    out = rp.after_cycle("soccer", result, now=NOW, budget=10)
    rep = out["upkeep"]["repack"]
    assert rep["forecasts"]["rows"] == 200 - 20 - 2 and "error" not in rep
    assert rep["forecasts"]["after_bytes"] < rep["forecasts"]["before_bytes"]
    assert out["storage"]["forecasts"]["live_mb"] is not None
    saved = json.loads((root / "soccer" / "learning-status.json").read_text(encoding="utf-8"))
    assert saved["upkeep"]["repack"]["forecasts"]["rows"] == rep["forecasts"]["rows"]
    assert len(json.dumps(rep)) < 1500                      # side_store_status ignores a status file over 64 KB


def test_learning_job_runs_it_after_the_cycle_inside_the_kill_window(root, limits, monkeypatch):
    order = []
    monkeypatch.setattr(learn.boards, "enabled", lambda s: True)
    monkeypatch.setattr(learn, "cycle", lambda s: order.append("cycle") or {"upkeep": {}})
    monkeypatch.setattr(rp, "after_cycle", lambda s, r, budget=None: order.append(("repack", budget)) or r)
    monkeypatch.setattr(sys, "argv", ["x", "soccer"])
    learn.main()
    assert order[0] == "cycle" and order[1][0] == "repack" and 0 < order[1][1] <= rp.BUDGET_S
    monkeypatch.setenv("SPORTS_REPACK_1220", "0")
    order.clear()
    learn.main()
    assert order == ["cycle"]


@pytest.fixture
def limits(monkeypatch):
    monkeypatch.setattr(fc, "HARD_BYTES", fc.HARD_BYTES)
    monkeypatch.setattr(learn, "MAX_BYTES", learn.MAX_BYTES)
    from sports import pregame_calibration as pg
    monkeypatch.setattr(pg, "CAP", pg.CAP)
    monkeypatch.setattr(storage_room.shutil, "disk_usage", lambda p: USAGE(100 * 1024**3, 0, 50 * 1024**3))


def test_soccer_write_stops_are_raised_tennis_unchanged(limits, monkeypatch, tmp_path):
    assert storage_room.apply(tmp_path, "tennis") and fc.HARD_BYTES == 512 * MIB and learn.MAX_BYTES == 200 * MIB
    assert storage_room.apply(tmp_path, "soccer") and fc.HARD_BYTES == 1024 * MIB and learn.MAX_BYTES == 512 * MIB
    assert fc.MAX_BYTES == 128 * MIB and learn.TARGET_BYTES == 100 * MIB          # cleanup targets unchanged


def test_soccer_write_stops_env_switch_and_bounds(limits, monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_SOCCER_FORECASTS_HARD_MB", "768")
    monkeypatch.setenv("SPORTS_SOCCER_LEARNING_HARD_MB", "not-a-number")
    storage_room.apply(tmp_path, "soccer")
    assert fc.HARD_BYTES == 768 * MIB and learn.MAX_BYTES == 512 * MIB
    monkeypatch.setenv("SPORTS_SOCCER_FORECASTS_HARD_MB", "99999")              # out of bounds -> default, never more
    storage_room.apply(tmp_path, "soccer")
    assert fc.HARD_BYTES == 1024 * MIB


def test_soccer_write_stops_off_with_switch(limits, monkeypatch, tmp_path):
    monkeypatch.setenv("SPORTS_EXPANSION_ROOM", "0")
    assert storage_room.apply(tmp_path, "soccer") is False
    assert fc.HARD_BYTES == 256 * MIB and learn.MAX_BYTES == 200 * MIB


@pytest.mark.filterwarnings("ignore::RuntimeWarning")      # runpy: the module is also in sys.modules, as under -m
def test_dash_m_copy_of_the_learning_job_gets_the_soccer_learning_limit(root, limits, monkeypatch):
    """review: the scheduler runs `python -m sports.expansion_learning`, a second copy of the module (__main__) next to the
    sports.expansion_learning that storage_room raises. capture() / storage() of the running copy must see the raise."""
    import runpy
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setenv("SPORTS_REPACK_1220", "0")
    g = runpy.run_module("sports.expansion_learning", run_name="as_dash_m")      # not __main__: main() not run yet
    seen = {}
    g["cycle"] = lambda s: seen.update(limit=g["MAX_BYTES"], full=g["storage"](s)["hard_mb"]) or {}
    monkeypatch.setattr(sys, "argv", ["x", "soccer"])
    g["main"]()
    assert seen == {"limit": 512 * MIB, "full": 512} and learn.MAX_BYTES == 512 * MIB
    monkeypatch.setattr(learn, "MAX_BYTES", 200 * MIB)    # one sport per job process
    monkeypatch.setattr(sys, "argv", ["x", "tennis"])
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    g = runpy.run_module("sports.expansion_learning", run_name="as_dash_m")
    g["cycle"] = lambda s: seen.update(tennis=g["MAX_BYTES"]) or {}
    g["main"]()
    assert seen["tennis"] == 200 * MIB


def test_a_bad_learning_archive_is_recorded_and_never_fails_the_job(root, limits, monkeypatch):
    import lzma
    with closing(learn.connect("soccer")):
        pass

    def corrupt(*a, **k):
        raise lzma.LZMAError("Corrupt input data")
    monkeypatch.setattr(learn, "compact_archived", corrupt)
    out = rp.after_cycle("soccer", {"upkeep": {}}, now=NOW, budget=1)
    assert out["upkeep"]["repack"]["learning_runtime"]["error"].startswith("LZMAError")
    assert "learning_runtime: LZMAError" in out["upkeep"]["repack"]["error"]

    def eof(*a, **k):
        raise EOFError("Compressed file ended before the end-of-stream marker was reached")
    monkeypatch.setattr(learn, "compact_archived", eof)
    assert rp.after_cycle("soccer", {"upkeep": {}}, now=NOW, budget=1)["upkeep"]["repack"]["learning_runtime"][
        "error"].startswith("EOFError")
    # and anything that still escapes after_cycle leaves the job's exit code and the cycle's result alone
    monkeypatch.setattr(learn.boards, "enabled", lambda s: True)
    monkeypatch.setattr(learn, "cycle", lambda s: {"upkeep": {}, "published_model": "ok"})

    def boom(*a, **k):
        raise MemoryError("x")
    monkeypatch.setattr(rp, "after_cycle", boom)
    monkeypatch.setattr(sys, "argv", ["x", "soccer"])
    learn.main()
