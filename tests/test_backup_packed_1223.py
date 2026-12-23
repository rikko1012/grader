"""start-1223: the lol.db / Dota backup written straight into compressed pieces: the same bytes as the database of one moment, no second
full copy on the disk, the last good one kept until the new one has passed."""
import os
import random
import shutil
import sqlite3
import sys
import threading
import time
from collections import namedtuple
from pathlib import Path

import pytest

from tests.test_esports_gaps_1211 import _wait_job, bk, sqlite_uri  # noqa: F401


def _db(path, rows=6000, pad=300):
    con = sqlite3.connect(str(path), isolation_level=None)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE a(id INTEGER PRIMARY KEY, v INTEGER, body TEXT)")
    con.execute("CREATE INDEX a_v ON a(v)")
    con.execute("BEGIN")
    con.executemany("INSERT INTO a(v, body) VALUES (?, ?)", [(100, f"{i} " + "lol " * (pad // 4)) for i in range(rows)])
    con.execute("COMMIT")
    return con


def _take(eb, tmp_path, name="lol/lol.db"):
    st, _ = eb.start({"name": name})
    assert st == 202
    j = _wait_job(eb)
    assert j["state"] == "ready", j
    out = tmp_path / f"raw_{j['id']}.db"
    eb.unpack_to(out)
    return j, out


def test_a_half_copied_log_gives_exactly_the_database_of_that_moment(bk, tmp_path):  # noqa: F811
    eb, data = bk
    src = eb.target_path("lol/lol.db")
    con = _db(src)
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.execute("UPDATE a SET v = v + 1 WHERE id % 7 = 0")
    old = sqlite3.connect(str(src), isolation_level=None)
    old.execute("BEGIN")
    old.execute("SELECT count(*) FROM a").fetchone()                         # a reader of the past: the checkpoint stops at its mark
    con.execute("UPDATE a SET body = body || 'x' WHERE id % 5 = 0")
    con.execute("INSERT INTO a(v, body) SELECT v, body FROM a LIMIT 500")
    con.execute("DELETE FROM a WHERE id % 11 = 0")
    con.execute("PRAGMA wal_checkpoint(PASSIVE)")
    j, raw = _take(eb, tmp_path)
    assert j["wal_pages"] > 100 and j["quick_check"] == "ok"
    assert j["stored_bytes"] < j["bytes"] / 3 and eb.snapshot_path().stat().st_size == j["stored_bytes"]
    old.close()
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.close()
    assert raw.read_bytes() == src.read_bytes()                              # byte for byte what SQLite itself puts together
    # and once more with an empty log
    j, raw = _take(eb, tmp_path)
    assert j["wal_pages"] == 0 and raw.read_bytes() == src.read_bytes()


def test_a_database_without_a_log_is_copied_too(bk, tmp_path):  # noqa: F811
    eb, data = bk
    src = eb.target_path("dota/lines.db")
    con = sqlite3.connect(str(src))
    con.execute("CREATE TABLE t(x)")
    con.executemany("INSERT INTO t VALUES (?)", [("y" * 900,) for _ in range(2000)])
    con.commit()
    con.close()
    j, raw = _take(eb, tmp_path, "dota/lines.db")
    assert raw.read_bytes() == src.read_bytes() and j["tables"] == {"t": 2000}


def test_one_moment_while_writers_and_checkpoints_never_stop(bk, monkeypatch, tmp_path):  # noqa: F811
    """Every commit moves value between two rows, so the sum is the same at every moment and at no mixture of two."""
    eb, data = bk
    src = eb.target_path("lol/lol.db")
    _db(src, rows=60000, pad=400).close()                                    # about 30 MB: four pieces
    monkeypatch.setattr(eb, "RATE_MB_S", 25.0)
    stop, commits = threading.Event(), [0]

    def write(seed):
        rnd = random.Random(seed)
        w = sqlite3.connect(str(src), timeout=30, isolation_level=None)
        w.execute(f"PRAGMA wal_autocheckpoint={rnd.choice((20, 200))}")
        while not stop.is_set():
            a, b, n = rnd.randint(1, 60000), rnd.randint(1, 60000), rnd.randint(1, 50)
            w.execute("BEGIN IMMEDIATE")
            w.execute("UPDATE a SET v = v - ? WHERE id = ?", (n, a))
            w.execute("UPDATE a SET v = v + ?, body = ? WHERE id = ?", (n, "z" * rnd.randint(1, 1500), b))
            w.execute("COMMIT")
            commits[0] += 1
            time.sleep(.001)
        w.close()
    ts = [threading.Thread(target=write, args=(i,)) for i in range(2)]
    [t.start() for t in ts]
    try:
        for _ in range(3):
            before = commits[0]
            j, raw = _take(eb, tmp_path)
            assert commits[0] - before > 20
            con = sqlite3.connect(sqlite_uri(raw), uri=True)
            assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert con.execute("SELECT count(*), sum(v) FROM a").fetchone() == (60000, 6000000)
            con.close()
            raw.unlink()
            if sys.platform == "linux":
                assert j["peak_mb"] < 80, j["peak_mb"]                       # one piece at a time, whatever the size of the file
            eb.release({"id": j["id"]})
    finally:
        stop.set()
        [t.join() for t in ts]


def test_the_last_good_one_stays_until_the_new_one_has_passed(bk, monkeypatch, tmp_path):  # noqa: F811
    eb, data = bk
    _db(eb.target_path("lol/lol.db"), rows=500).close()
    first, _ = _take(eb, tmp_path)
    old = eb.snapshot_path()
    real, gate = eb._snap_packed, threading.Event()

    def broken(*a):
        assert gate.wait(20)
        raise OSError("disk trouble")
    monkeypatch.setattr(eb, "_snap_packed", broken)
    assert eb.start({"name": "lol/lol.db"})[0] == 202
    assert eb.read_range({"id": first["id"], "offset": 0, "length": 100})[0] == 200
    gate.set()
    assert _wait_job(eb)["state"] == "failed"
    st, part, h = eb.read_range({"id": first["id"], "offset": 4096, "length": 5000})
    assert st == 200 and len(part) == 5000 and old.exists() and eb.status()["previous"]["id"] == first["id"]
    monkeypatch.setattr(eb, "_snap_packed", real)
    second, _ = _take(eb, tmp_path)
    assert second["id"] != first["id"] and not old.exists() and eb.status()["previous"] is None
    assert eb.read_range({"id": first["id"], "offset": 0, "length": 100})[0] == 409
    assert [p.name for p in (data / eb.SNAP_SUB).iterdir() if p.name != eb.RATIOS] == [eb.snapshot_path().name]


def test_it_needs_room_for_the_packed_copy_only_and_never_goes_under_the_margin(bk, monkeypatch, tmp_path):  # noqa: F811
    eb, data = bk
    src = eb.target_path("lol/lol.db")
    _db(src).close()
    size = src.stat().st_size
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(eb.shutil, "disk_usage", lambda p: usage(0, 0, size // 2))      # a full copy does not fit
    j, _ = _take(eb, tmp_path)
    assert eb.ratio("lol/lol.db") == round(j["stored_bytes"] / j["bytes"], 4) < 1 / 3
    monkeypatch.setenv("ESPORTS_BACKUP_PACKED", "0")
    assert eb.start({"name": "lol/lol.db"})[0] == 507                                   # as it was
    monkeypatch.undo()
    part = tmp_path / "x.part"
    with pytest.raises(OSError, match="not enough free disk"):
        eb._pack("jsonl", _file(tmp_path), str(part), 60, 0, shutil.disk_usage(tmp_path).free + 10 ** 12)


def _file(tmp_path):
    p = tmp_path / "f.jsonl"
    p.write_bytes(b'{"a": 1}\n' * 50)
    return str(p)


def test_a_piece_that_changed_on_disk_is_never_sent(bk, tmp_path):  # noqa: F811
    eb, data = bk
    _db(eb.target_path("lol/lol.db"), rows=500).close()
    j, _ = _take(eb, tmp_path)
    p = eb.snapshot_path()
    raw = bytearray(p.read_bytes())
    raw[len(raw) // 2] ^= 255
    p.write_bytes(raw)
    assert eb.read_range({"id": j["id"], "offset": 0, "length": 100})[0] == 409


def test_the_runway_counts_the_packed_size(tmp_path, monkeypatch):
    import esports_backup as eb
    import storage_runway as web
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(20000 * 1048576, 12000 * 1048576, 8000 * 1048576))
    lol = tmp_path / "lol"
    lol.mkdir()
    (lol / "lol.db").write_bytes(b"x" * 10 * 1048576)
    limit = lambda: web.website(tmp_path, lol, tmp_path / "dota", 1.8e9)[0]["backup_room"]["limit_mb"]     # noqa: E731
    top = 20000 - eb.FREE_MARGIN / 1048576
    monkeypatch.setattr(eb, "ratio", lambda name: None)
    assert limit() == top - 10
    monkeypatch.setattr(eb, "ratio", lambda name: 0.3)
    assert limit() == pytest.approx(top - 3.3)
    monkeypatch.setenv("ESPORTS_BACKUP_PACKED", "0")
    assert limit() == top - 10


def test_the_child_needs_nothing_but_the_standard_library():
    src = Path(__file__).resolve().parents[1].joinpath("esports_backup.py").read_text(encoding="utf-8")
    top = [ln for ln in src.splitlines() if ln.startswith(("import ", "from "))]
    assert all(ln.split()[1].split(".")[0] in sys.stdlib_module_names for ln in top) and os.path.exists(sys.executable)
