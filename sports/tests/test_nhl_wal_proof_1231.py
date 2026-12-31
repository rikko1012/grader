"""A retained NHL box WAL can change ctime when SQLite opens it read-only."""
from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3

import pytest

from sports.new_sports import nhl_sources as ns, store, source_archive
from sports.tests.test_nhl_sources_1213 import cold, read_slate, source
from sports.tests.test_nhl_window_1213 import IDS, game


@pytest.fixture(params=[False, True], ids=["boxes", "splits"])
def live(tmp_path, monkeypatch, request):
    monkeypatch.setenv("SPORTS_NHL_WAL_PROOF_1231", "1")
    path = source(tmp_path, split=request.param)
    with closing(store.open_store(path)) as writer:
        writer.execute("INSERT INTO coverage VALUES('test','1',15,NULL)")
        writer.commit()
        wal = Path(str(path) + "-wal")
        assert 32 < wal.stat().st_size <= ns.WAL_PROOF_BYTES
        yield path, wal


def test_read_only_open_keeps_only_the_exact_same_data(live, monkeypatch):
    path, wal = live
    first = ns.start(path)
    assert first[-2] == "wal1:" + hashlib.sha256(wal.read_bytes()).hexdigest()
    assert first[5] == path.stat().st_ctime_ns
    want = cold(path)
    for _ in range(3):
        with source_archive.history_snapshot(path) as con:
            assert ns.open_window(path, first, con).stamp == first
        assert ns.start(path) == first
        assert read_slate(path) == want
    monkeypatch.setenv("SPORTS_NHL_WAL_PROOF_1231", "0")
    classic = ns.start(path)
    assert classic != first and type(classic[-2]) is int
    with source_archive.history_snapshot(path) as con:
        assert ns.open_window(path, first, con) is None
    assert read_slate(path) == want


def test_real_correction_between_pins_still_invalidates_every_copy(live):
    path, _ = live
    prior = read_slate(path)
    before = ns.start(path)
    store.append(path, [game(IDS[0], 0, 95, -1)])
    with source_archive.history_snapshot(path) as con:
        assert ns.open_window(path, before, con) is None
    assert ns.start(path) != before
    assert read_slate(path) == cold(path) != prior
    assert read_slate(path)[IDS[0]][0]["stats"]["shots_on_goal"] == 95


def test_real_commit_reusing_the_same_wal_bytes_at_the_same_length(live):
    path, wal = live
    with closing(sqlite3.connect(path)) as w:
        assert w.execute("PRAGMA wal_checkpoint(RESTART)").fetchone()[0] == 0
        before = ns.start(path)
        size = wal.stat().st_size
        assert before and before[-2].startswith("wal1:")
        w.execute("UPDATE coverage SET player_rows=19 WHERE source_event='test'")
        w.commit()
        assert wal.stat().st_size == size
        with source_archive.history_snapshot(path) as con:
            assert con.execute("SELECT player_rows FROM coverage").fetchone() == (19,)
            assert ns.open_window(path, before, con) is None
        assert ns.start(path)[-2] != before[-2]


@pytest.mark.parametrize("folder", ["nhl", "nhl/splits", "cfb", "cfb/splits", "valorant", "cbb",
                                    "cbb/splits", "valorant/splits", "other", "other/splits"])
def test_only_active_history_readers_use_the_new_proof(tmp_path, monkeypatch, folder):
    key = "SPORTS_" + folder.split("/")[0].upper() + "_WAL_PROOF_1231"
    monkeypatch.setenv(key, "1")
    path = tmp_path / folder / "history.db"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"d"*100)
    wal = Path(str(path) + "-wal")
    wal.write_bytes(b"w"*64)
    assert isinstance(ns._stamp(path)[-2], str) == (folder in ("nhl", "nhl/splits", "cfb", "cfb/splits", "cbb", "valorant"))
    monkeypatch.setenv(key, "0")
    assert ns._stamp(path)[-2] == wal.stat().st_ctime_ns
    monkeypatch.setenv(key, "1")
    monkeypatch.setattr(ns, "WAL_PROOF_BYTES", 63)
    assert ns._stamp(path)[-2] == wal.stat().st_ctime_ns
    wal.write_bytes(b"x"*31)
    assert ns.start(path, sport=folder.split("/")[0]) is None
    wal.write_bytes(b"")
    assert len(ns._stamp(path)) == 7


def test_same_header_length_inode_and_clock_cannot_hide_a_changed_byte(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_WAL_PROOF_1231", "1")
    path = tmp_path / "nhl" / "history.db"
    path.parent.mkdir()
    path.write_bytes(b"x"*100)
    wal = Path(str(path) + "-wal")
    wal.write_bytes(b"w"*ns.WAL_PROOF_BYTES)
    first = ns._stamp(path)
    with wal.open("r+b") as f:
        f.seek(-1, 2)
        f.write(b"x")
    os.utime(wal, ns=(wal.stat().st_atime_ns, first[-3]))
    second = ns._stamp(path)
    assert first[:-2] == second[:-2] and first[-1] == second[-1]
    assert first[-2] != second[-2]


@pytest.mark.parametrize("damage", ["short", "growth", "different", "disappeared", "read_error"])
def test_file_change_during_validation_is_a_miss(tmp_path, monkeypatch, damage):
    monkeypatch.setenv("SPORTS_NHL_WAL_PROOF_1231", "1")
    path = tmp_path / "nhl" / "history.db"
    path.parent.mkdir()
    path.write_bytes(b"d"*100)
    wal = Path(str(path) + "-wal")
    wal.write_bytes(b"w"*160)
    original = ns._wal_proof
    class Partial:
        def __init__(self, f):
            self.f = f
        def fileno(self):
            return self.f.fileno()
        def read(self, size):
            if damage == "read_error":
                raise OSError("read failure")
            return b"" if damage == "short" else self.f.read(size) or b"+"
    def changed(where, reader, before, header):
        if damage == "different":
            return original(path, reader, before, header)
        if damage == "disappeared":
            return original(tmp_path / "gone", reader, before, header)
        return original(where, Partial(reader), before, header)
    monkeypatch.setattr(ns, "_wal_proof", changed)
    assert ns.start(path) is None
