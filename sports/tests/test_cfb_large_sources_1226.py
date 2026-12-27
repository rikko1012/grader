"""College source compression changes storage density only, never player scope or import clocks."""
from contextlib import closing
from datetime import timedelta
import json
import sqlite3
import time

import pytest

from sports.new_sports import cfb_window, nhl_sources as ns, source_archive, store
from sports.tests.test_cfb_sources_1213 import NOW, PID, iso, make


def visit(path, players, at=NOW):
    before = ns.start(path, sport="cfb")
    with source_archive.history_snapshot(path) as conn:
        w = ns.open_window(path, before, conn)
        values = [store._unpack(w.single(pid, iso(at))) for pid in players]
    w.flush()
    assert w.path.stat().st_size <= ns.FILE_LIMIT
    return values, w.reused, len(w.players)


@pytest.mark.parametrize("split", [False, True])
def test_repeated_large_slate_keeps_identical_reads_and_bulk_bound(tmp_path, split, monkeypatch):
    root = tmp_path / "cfb"
    path = (root / "splits" if split else root) / "history.db"
    ids = [f"cfb:espn:{i}" for i in range(476)]
    store.append(path, [make(str(pid), n, pid+n) for pid in range(len(ids)) for n in range(3)])
    assert cfb_window.prime(path, ids, iso(NOW), time.monotonic()+10) == ns.CFB_PLAYERS == 256
    expected, initial, slots = visit(path, ids)
    assert initial == 256 and slots == len(ids)
    assert [h[0]["stats"]["rec_yds"] for h in expected] == list(range(476))
    assert visit(path, ids) == (expected, 476, 476)
    # Rollback may read the source again, but cannot return a different log.
    monkeypatch.setenv("SPORTS_CFB_LARGE_SLATE_1226", "0")
    after, _, count = visit(path, ids)
    assert after == expected and count == 256
    monkeypatch.delenv("SPORTS_CFB_LARGE_SLATE_1226")
    assert visit(path, ids)[0] == expected
    assert visit(path, ids) == (expected, 476, 476)


def test_overflow_keeps_some_proven_rows_and_yields_to_primary_batch(tmp_path, monkeypatch):
    path = tmp_path / "cfb" / "history.db"
    ids = [f"cfb:espn:{i}" for i in range(90)]
    store.append(path, [make(str(i), 0, i) for i in range(90)])
    monkeypatch.setattr(ns, "CFB_SLOTS", 50)
    monkeypatch.setattr(ns, "FILE_LIMIT", 20500)
    expected, first, slots = visit(path, ids)
    assert first == 0 and 0 < slots < ns.CFB_SLOTS
    # A second sequential sweep over a larger set should keep the same hits.
    assert visit(path, ids) == (expected, slots, slots)
    assert cfb_window.prime(path, ids[-24:], iso(NOW), time.monotonic()+5) > 0
    assert visit(path, ids[-24:])[1] > 0
    assert visit(path, ids)[0] == expected


def test_full_legacy_file_shrinks_in_place_without_renewing_evidence(tmp_path, monkeypatch):
    path = tmp_path / "cfb" / "history.db"
    ids = [f"cfb:espn:{i}" for i in range(45)]
    store.append(path, [make(str(i), 0, i) for i in range(45)])
    monkeypatch.setattr(ns, "CFB_PLAYERS", 28)
    monkeypatch.setattr(ns, "CFB_SLOTS", 50)
    monkeypatch.setenv("SPORTS_CFB_LARGE_SLATE_1226", "0")
    expected, _, _ = visit(path, ids)
    file = path.with_name(".cfb-card-sources-v1.bin")
    old = json.loads(file.read_bytes()[32:])
    monkeypatch.setattr(ns, "FILE_LIMIT", file.stat().st_size + 100)
    monkeypatch.delenv("SPORTS_CFB_LARGE_SLATE_1226")
    assert visit(path, ids)[0] == expected
    new = json.loads(file.read_bytes()[32:])
    assert old["created"] == new["created"] and old["id"] == new["id"]
    assert set(old["players"]) <= set(new["players"])
    assert all(p.startswith("w") for p in new["players"].values())
    assert visit(path, ids)[0] == expected


def test_late_import_stamp_and_db_change_still_authoritative_after_40_games(tmp_path):
    path = tmp_path / "cfb" / "history.db"
    store.append(path, [make("0", i, i) for i in range(55)] +
                 [make("0", 0, 77, observed_at=iso(NOW), known_at=iso(NOW))])
    later = NOW + timedelta(minutes=5)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
        db.execute("INSERT INTO import_availability SELECT revision,? FROM observations WHERE observed=?",
                   (iso(later), iso(NOW)))
    for at in (NOW, later, NOW, NOW-timedelta(days=8)):
        histories, _, _ = visit(path, [PID], at)
        assert len(histories[0]) == 40
        assert histories[0] == store.history(path, "cfb", PID, 40, as_of=iso(at))
    with closing(sqlite3.connect(path)) as keep:
        keep.execute("SELECT 1 FROM observations LIMIT 1").fetchone()
        store.append(path, [make("0", 0, 96, observed_at=iso(NOW), known_at=iso(NOW))])
        fresh, reused, _ = visit(path, [PID])
        assert not reused and fresh[0][0]["stats"]["rec_yds"] == 96
