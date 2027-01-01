"""verify-resume-0101: the daily archive check of soccer / tennis stops between two files and the next run goes on there."""
import hashlib
import json
import lzma
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from sports import archive, expansion_archive as xa, expansion_compact as xc
from sports.tests import test_expansion_storage_1119 as st1119

NOW = datetime.now(timezone.utc)


def side(folder, n):
    """A learning archive of n files, one row each."""
    (folder / "archive" / "learning").mkdir(parents=True)
    with closing(sqlite3.connect(folder / "learning.db")) as con:
        xa.ensure(con)
        for i in range(n):
            raw = b'{"id":"%d"}\n' % i
            name = f"learning-{i:08d}.jsonl.xz"
            (folder / "archive" / "learning" / name).write_bytes(lzma.compress(raw, preset=0))
            con.execute("INSERT INTO exp_archive(file,tbl,rows,sha256,bytes,created_at) VALUES(?,'predictions',1,?,1,?)",
                        (name, hashlib.sha256(raw).hexdigest(), xa.now_s()))
        con.commit()


@pytest.fixture
def slow(monkeypatch):
    """Every archive file takes 3 s to read. -> [clock, the files read]"""
    state = [1000., []]
    monkeypatch.setattr(xc.time, "monotonic", lambda: state[0])

    def timed(real):
        def read(path, *a, **k):
            state[0] += 3
            state[1].append(path.name)
            return real(path, *a, **k)
        return read
    monkeypatch.setattr(xa, "_read", timed(xa._read))
    monkeypatch.setattr(archive, "_read_file", timed(archive._read_file))
    return state


def saved(folder):
    return json.loads((folder / xc.VERIFY_FILE).read_text(encoding="utf-8"))


def test_a_check_longer_than_one_run_is_finished_by_the_next_ones(tmp_path, slow):
    side(tmp_path, 7)
    began = NOW.strftime(xc.TS)
    for run, (files, pending) in enumerate([(2, 1), (4, 1), (6, 1)]):
        t = slow[0]
        r = xc.verify_round(tmp_path, 5, now=NOW + timedelta(minutes=5 * run))
        assert slow[0] - t == 6                         # one file past its time at most
        assert r["verified"] == [] and r["pending"] == pending
        assert saved(tmp_path)["parts"]["side:learning"]["files"] == files
        assert "side:learning" not in saved(tmp_path)["stores"]           # not verified yet
    r = xc.verify_round(tmp_path, 5, now=NOW + timedelta(minutes=15))
    assert r["verified"] == ["side:learning"] and r["pending"] == 0
    done = saved(tmp_path)
    assert "parts" not in done and done["stores"]["side:learning"]["files"] == 7
    assert done["stores"]["side:learning"]["rows"] == 7 and done["stores"]["side:learning"]["runs"] == 4
    assert done["oldest_at"] == began                   # as old as its first file's check
    assert len(slow[1]) == len(set(slow[1])) == 7       # no file twice
    assert xc.verify_round(tmp_path, 5, now=NOW + timedelta(hours=1))["verified"] == []


def test_a_damaged_file_pages_at_once_and_the_check_still_ends(tmp_path, slow):
    side(tmp_path, 5)
    (tmp_path / "archive" / "learning" / "learning-00000000.jsonl.xz").write_bytes(lzma.compress(b"other\n"))
    assert xc.verify_round(tmp_path, 5, now=NOW)["n_bad"] == 1
    assert "side:learning" in xc.verify_status(tmp_path)["bad"]
    for _ in range(2):
        r = xc.verify_round(tmp_path, 5, now=NOW)
    assert r["verified"] == ["side:learning"] and r["n_bad"] == 1 and len(slow[1]) == 5


def test_a_competition_archive_goes_on_too_and_stamps_only_what_it_read(tmp_path, slow):
    path = tmp_path / "eng.1" / "canonical.db"
    st1119._expansion_store(path)
    assert xc.compact(path, 1e6, now=st1119.NOW, part_rows=2)["rows"] > 0
    with closing(sqlite3.connect(path)) as con:
        n = con.execute("SELECT COUNT(*) FROM archive_files").fetchone()[0]
        con.execute("UPDATE archive_files SET verified_at = NULL")
        con.commit()
    assert n >= 3
    slow[1].clear()
    xc.verify_round(tmp_path, 5, now=NOW)
    with closing(sqlite3.connect(path)) as con:
        assert con.execute("SELECT COUNT(*) FROM archive_files WHERE verified_at IS NOT NULL").fetchone()[0] == 2
    for _ in range(n):
        xc.verify_round(tmp_path, 5, now=NOW)
    store = saved(tmp_path)["stores"]["eng.1"]
    assert store["files"] == n == len(slow[1]) and store["n_bad"] == 0
    with closing(sqlite3.connect(path)) as con:
        assert not con.execute("SELECT COUNT(*) FROM archive_files WHERE verified_at IS NULL").fetchone()[0]


def test_switched_off_a_store_is_read_whole_as_before(tmp_path, slow, monkeypatch):
    monkeypatch.setenv("SPORTS_VERIFY_RESUME_0101", "0")
    side(tmp_path, 7)
    t = slow[0]
    assert xc.verify_round(tmp_path, 5, now=NOW)["verified"] == ["side:learning"]
    assert slow[0] - t == 21                            # live 2027-01-01: past the job's time limit, and nothing saved
    assert set(saved(tmp_path)["stores"]["side:learning"]) == {"at", "files", "rows", "bad", "n_bad", "seconds", "expected"}
    assert "parts" not in saved(tmp_path)
