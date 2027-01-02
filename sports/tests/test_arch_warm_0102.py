"""arch-warm-0102 (SPORTS_ARCHIVE_WARM2_0102): the archive index's own pages are read before the write lock, as those of `records`.
Live on Jan 2 2027 a part of 2,500 rows held the lock 17 s at under 2 s of processor time. Advice only: every row, file and index entry
is what it was without it."""
import pytest

from sports import archive, store
from sports.tests.test_canonical_room_1222 import NOW, _drain, _fill, _rows, small  # noqa: F401 - small is a fixture

FLAG = "SPORTS_ARCHIVE_WARM2_0102"
TABLES = ("arch_segs", "arch_revs", "arch_text", "archive_dims")


def _index(con):
    return {t: [tuple(r) for r in con.execute(f"SELECT * FROM {t} ORDER BY 1")] for t in TABLES}


def test_every_place_is_sought_through_its_own_index(small):
    con = store.connect()
    plans = [" | ".join(r[3] for r in con.execute("EXPLAIN QUERY PLAN " + q, (1,) * q.count("?"))) for q in archive.WARM2_SQL]
    assert all("SCAN" not in p for p in plans) and "INTEGER PRIMARY KEY" in plans[0]
    have = {r[1] for r in con.execute("PRAGMA index_list(arch_segs)")}
    assert have == {n for n in have if any(f"INDEX {n} (" in p for p in plans)}    # a new index of arch_segs must be added there
    con.close()


def test_the_read_ahead_runs_before_the_lock_and_asks_for_every_row(small, monkeypatch):
    con = store.connect()
    _fill(con)
    want, seen, real = _rows(con), [], archive._warm2_chunk

    def chunk(path, keys, until):
        seen.append((con.in_transaction, keys))
        return real(path, keys, until)
    monkeypatch.setattr(archive, "_warm2_chunk", chunk)
    _drain(con)
    assert seen and not any(locked for locked, _ in seen)
    asked = {k[0] for _, keys in seen for n, k in keys if n == 0}
    assert asked == {r[0] for r in con.execute("SELECT rid FROM arch_revs")} and _rows(con) == want
    assert any(n == 1 for _, keys in seen for n, _ in keys)       # a later part finds the keys of an earlier one
    con.close()


def test_the_archive_is_the_same_with_and_without_it_and_when_it_fails(small, monkeypatch, tmp_path):
    got = {}
    for mode in ("0", "1", "broken"):
        monkeypatch.setattr(store.config, "DATA_DIR", tmp_path / mode)
        (tmp_path / mode).mkdir()
        monkeypatch.setenv(FLAG, "0" if mode == "0" else "1")
        if mode == "broken":
            monkeypatch.setattr(archive, "_warm2_chunk", lambda *a: (_ for _ in ()).throw(OSError("disk")))
        con = store.connect()
        _fill(con)
        want = _rows(con)
        _drain(con)
        assert _rows(con) == want
        got[mode] = _index(con)
        con.close()
    assert got["0"]["arch_revs"] and got["0"] == got["1"] == got["broken"]


def test_the_seconds_inside_the_lock_are_told_apart(small, monkeypatch):
    con = store.connect()
    _fill(con)
    assert archive.run_pass(con, now=NOW)["error"] is None
    s = archive.last_pass()["part_split_s"]
    steps = [s["lock_" + k] for k in ("recheck", "index", "delete", "commit")]
    assert abs(sum(steps) - s["lock"]) < .2 and s["ahead"] >= 0 and {"lock_cpu", "lock_cpu_wait", "lock_read_mb"} <= set(s)
    con.close()
