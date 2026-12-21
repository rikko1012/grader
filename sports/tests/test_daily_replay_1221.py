"""Same-process gradecheck reuse must never replace a fresh read of changed sources."""

import json
import shutil
import sqlite3
from contextlib import closing

import pytest

from sports.model import cal, daily
from sports.tests.test_grades_daily_mem_1211 import _daily_files, build


def test_replay_matches_fresh_reads_byte_for_byte(tmp_path, monkeypatch):
    build(tmp_path / "source" / "model", keys=400, days=9, mkts=2)
    work = tmp_path / "data"  # the daily report records its source paths
    read = cal.rows_from_learning
    calls = []

    def trace(lcon, icon=None, league=None):
        calls.append(league)
        return read(lcon, icon, league=league)

    monkeypatch.setattr(cal, "rows_from_learning", trace)
    shutil.copytree(tmp_path / "source", work)
    with monkeypatch.context() as mp:
        mp.setattr(daily._Replay, "current", lambda self: False)
        expected = _daily_files(work, old=False)
    assert calls == [None, "nba", "nfl"]
    work.rename(tmp_path / "original")
    calls.clear()
    shutil.copytree(tmp_path / "source", work)
    actual = _daily_files(work, old=False)
    assert calls == [None]
    assert actual == expected
    report = json.loads(actual[1]["model/gradecheck.json"])
    for league in ("nba", "nfl"):
        replay = report["leagues"][league]["cal_mi"]["walk_forward_a8a"]
        assert replay and "error" not in replay


@pytest.mark.parametrize("changed", [0, 1])
def test_uncheckpointed_commit_invalidates_reuse(tmp_path, changed):
    paths = [tmp_path / f"{i}.db" for i in range(2)]
    for path in paths:
        with closing(sqlite3.connect(path)) as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("CREATE TABLE data(x)")
    with closing(daily._Replay()) as replay:
        replay.watch(*paths)
        replay.reports["nba"] = {"before": 1}
        assert replay.get("nba") == {"before": 1}
        assert all(not c.in_transaction for c, _ in replay.watchers.values())
        with closing(sqlite3.connect(paths[changed])) as con:
            con.execute("INSERT INTO data VALUES (1)")
            con.commit()
            assert replay.get("nba") is None
    assert not replay.watchers


def test_invalidating_after_fit_rereads_each_league(tmp_path, monkeypatch):
    work = tmp_path / "data"
    build(work / "model", keys=170, days=8, mkts=2)
    read = cal.rows_from_learning
    prepare = daily._Replay.prepare
    calls = []

    def change(self):
        prepare(self)
        assert self.get("nba") and self.get("nfl")
        with closing(sqlite3.connect(work / "model" / "learning.db")) as con:
            con.execute("CREATE TABLE intervening_write(x)")

    def trace(lcon, icon=None, league=None):
        calls.append(league)
        return read(lcon, icon, league=league)

    monkeypatch.setattr(daily._Replay, "prepare", change)
    monkeypatch.setattr(cal, "rows_from_learning", trace)
    result, _ = _daily_files(work, old=False)
    assert result["ran"] and not result.get("error")
    assert calls == [None, "nba", "nfl"]


def test_missing_watcher_releases_all_handles(tmp_path):
    lp = tmp_path / "learning.db"
    with closing(sqlite3.connect(lp)) as con:
        con.execute("CREATE TABLE data(x)")
    with closing(daily._Replay()) as replay:
        replay.watch(lp, tmp_path / "absent.db")
        assert not replay.current() and not replay.watchers
        assert not (tmp_path / "absent.db").exists()
