"""A large first hockey batch must not throw away all players at the text cap."""
from contextlib import closing
from datetime import timedelta
import sqlite3
import time

import pytest

from sports.new_sports import nhl_sources, nhl_window, source_archive, store
from sports.tests.test_nhl_window_1213 import AT, NOW, game

PLAYERS = [f"nhl:nhl:{n}" for n in range(75)]


def slate(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_LARGE_SLATE_1217", "1")
    monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE", "1")
    path = tmp_path / "nhl" / "history.db"
    a, b = PLAYERS[:2]
    store.append(path, [game(pid, i, i, -5) for pid in PLAYERS
                        for i in range(75 if pid in (a, b) else 1)])
    store.append(path, [game(a, 0, 88, -3), game(a, 0, 91, -3), game(a, 1, 85, -2, "period1"),
                        game(b, 0, 99, -2), game(b, 1, 97, 2)])
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY,imported_at TEXT)")
        con.execute("""INSERT INTO import_availability SELECT revision,?
                       FROM observations WHERE player=? AND observed=?""",
                    ((AT+timedelta(minutes=2)).isoformat(), b, (AT-timedelta(minutes=2)).isoformat()))
        count = con.execute("SELECT sum(length(payload)) FROM observations").fetchone()[0]
        # Every old box cannot fit. The selected boxes and ALL pending versions can.
        monkeypatch.setattr(nhl_window, "MAX_TEXT", count-500)
    return path


def test_first_batch_fits_mixed_clocks_without_repeated_queries(tmp_path, monkeypatch):
    path = slate(tmp_path, monkeypatch)
    a, b = PLAYERS[:2]
    before = (AT-timedelta(minutes=4)).isoformat()
    later = (AT+timedelta(minutes=3)).isoformat()
    expected = {(p, stamp):store.history(path, "nhl", p, 40, as_of=stamp)
                for p in (a, b, PLAYERS[-1]) for stamp in (before, NOW, later)}
    with source_archive.history_snapshot(path) as con:
        window = nhl_sources.Window(path, None, con)
        got = nhl_window.prime(con, PLAYERS, NOW, time.monotonic()+4, window)
        assert set(got) == set(PLAYERS) == set(window.players)
        assert window.get(a, before) is None
        assert store._unpack(window.get(b, before)) == expected[b, before]
        for p in (a, b, PLAYERS[-1]):
            assert store._unpack(got[p]) == expected[p, NOW]
            assert store._unpack(window.get(p, later)) == expected[p, later]
        assert expected[a,NOW][0]["stats"]["shots_on_goal"] == 91
        assert expected[b,NOW][0]["stats"]["shots_on_goal"] == 0
        assert expected[b,later][0]["stats"]["shots_on_goal"] == 99


@pytest.mark.parametrize("mode", ["partial", "capped", "deadline", "metadata", "revision_cap"])
def test_no_incomplete_window_and_hard_caps(tmp_path, monkeypatch, mode):
    path = slate(tmp_path, monkeypatch)
    with source_archive.history_snapshot(path) as con:
        window = nhl_sources.Window(path, None, con)
        end = time.monotonic()+4
        if mode == "capped":
            monkeypatch.setattr(nhl_window, "MAX_TEXT", 1)
        if mode == "deadline":
            end -= 8
        if mode == "metadata":
            monkeypatch.setattr(nhl_window, "MAX_OBSERVATIONS", 32)
        if mode == "partial":
            con.set_authorizer(lambda a,b,c,*rest: sqlite3.SQLITE_DENY
                               if a==sqlite3.SQLITE_READ and c=="payload" else sqlite3.SQLITE_OK)
        if mode == "revision_cap":
            monkeypatch.setattr(nhl_sources, "MAX_REVISIONS", 50)
        got = nhl_window.prime(con, PLAYERS, NOW, end, window)
        if mode == "revision_cap":
            assert store._unpack(got[PLAYERS[0]]) == store.history(path,"nhl",PLAYERS[0],40,as_of=NOW)
            assert PLAYERS[0] not in window.players and PLAYERS[1] not in window.players
        else:
            assert not got and not window.players


def test_same_snapshot_after_corrected_box(tmp_path, monkeypatch):
    path = slate(tmp_path, monkeypatch)
    first = PLAYERS[0]
    expected = store.history(path, "nhl", first, 40, as_of=NOW)
    original = nhl_window._ranked
    def changed(*args):
        store.append(path, [game(first, 0, 93, -1)])
        return original(*args)
    monkeypatch.setattr(nhl_window, "_ranked", changed)
    with store.history_batch(reuse_nhl=True) as read:
        read.prime_nhl(path, PLAYERS, NOW, time.monotonic()+4)
        assert read(path, "nhl", first, 40, as_of=NOW) == expected
    assert store.history(path, "nhl", first, 40, as_of=NOW)[0]["stats"]["shots_on_goal"] == 93
