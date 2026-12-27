"""Reuse only immutable prior facts during one NHL board build."""
from contextlib import closing
from datetime import timedelta
import sqlite3
import time

import pytest

from sports.new_sports import nhl_sources, nhl_window, store
from sports.tests.test_nhl_window_1213 import AT, NOW, IDS, game


def _prime(directory, *, both=True):
    pages = {}
    db = directory / "nhl" / "history.db"
    split = db.parent / "splits" / "history.db"
    paths = [db, split] if both else [db]
    for j, path in enumerate(paths, 1):
        store.append(path, [game(p, 0, j, offset=-5) for p in IDS])
    with store.history_batch(reuse_nhl=True) as read:
        for path in paths:
            read.prime_nhl(path, IDS, NOW, time.monotonic() + 5)
            rows = read(path, "nhl", IDS[0], 40, as_of=NOW)
            rows[0]["stats"]["shots_on_goal"] = 999
        read.bind_nhl(pages, NOW, False)
    return pages, db, split


def test_two_stages_move_only_packed_rows_once_with_no_aliasing(tmp_path, monkeypatch):
    pages, db, split = _prime(tmp_path)
    assert set(pages) == {db, split}
    metrics = {}
    with store.history_batch(reuse_nhl=True) as read:
        read.bind_nhl(pages, NOW, True, metrics)
        assert not pages
        for i, path in enumerate((db, split), 1):
            expected = store.history(path, "nhl", IDS[0], 40, as_of=NOW)
            assert expected[0]["stats"]["shots_on_goal"] == i
            result = read(path, "nhl", IDS[0], 40, as_of=NOW)
            assert result == expected
            result.clear()
            assert read(path, "nhl", IDS[0], 40, as_of=NOW) == expected
    assert metrics == {"nhl_reused_box": 2, "nhl_reused_detail": 2}
    metrics.clear()
    with store.history_batch(reuse_nhl=True) as read:
        read.bind_nhl(pages, NOW, True, metrics)
        assert read(db, "nhl", IDS[0], 40, as_of=NOW)
    assert metrics == {}


@pytest.mark.parametrize("change", ["import", "correction", "source", "clock", "caller_clock", "limit", "disabled"])
def test_mismatch_and_archive_fall_through_to_authoritative_reader(tmp_path, monkeypatch, change):
    pages, db, split = _prime(tmp_path, both=False)
    assert len(pages[db][2]) <= nhl_window.MAX_PLAYERS
    at, sample, bound = NOW, 40, NOW
    with closing(sqlite3.connect(db)) as con, con:
        # Keep the old connection open. A committed WAL is sufficient to invalidate a page.
        con.execute("SELECT 1 FROM observations").fetchall()
        if change == "import":
            con.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
            con.execute("INSERT INTO import_availability SELECT revision, ? FROM observations",
                        ((AT + timedelta(days=1)).isoformat(),))
            con.commit()
        elif change == "correction":
            store.append(db, [game(IDS[0], 0, value=8, offset=-2)])
        elif change == "source":
            db = tmp_path / "different" / "nhl" / "history.db"
            store.append(db, [game(IDS[0], 0, value=16)])
        elif change == "clock":
            at = (AT - timedelta(days=1)).isoformat()
        elif change == "caller_clock":
            bound = (AT - timedelta(minutes=1)).isoformat()
        elif change == "limit":
            sample = 39
        else:
            monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE", "0")
        metrics = {}
        with store.history_batch(reuse_nhl=True) as read:
            read.bind_nhl(pages, bound, True, metrics)
            actual = read(db, "nhl", IDS[0], sample, as_of=at)
        assert not pages and not metrics
        assert actual == store.history(db, "nhl", IDS[0], sample, as_of=at)
        if change in ("import", "clock"):
            assert not actual
        elif change in ("correction", "source"):
            assert actual[0]["stats"]["shots_on_goal"] == (8 if change == "correction" else 16)


def test_stamp_unavailable_and_other_sports_do_not_produce_relay(tmp_path, monkeypatch):
    monkeypatch.setattr(nhl_sources, "start", lambda *a, **kw: None)
    pages, _, _ = _prime(tmp_path)
    assert not pages
    for opts in ({}, {"reuse_cfb": True}, {"reuse_vlr": True}):
        with store.history_batch(**opts) as read:
            assert not hasattr(read, "bind_nhl")
