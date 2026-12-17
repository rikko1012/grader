"""Large hockey boards must not rotate the same verified sources out on each build."""
from contextlib import closing
from datetime import timedelta
import sqlite3
import time

import pytest

from sports.new_sports import nhl_sources, nhl_window, store
from sports.tests.test_nhl_window_1213 import AT, NOW, game


def _read(path, pids, at=NOW):
    with store.history_batch(reuse_nhl=True) as fetch:
        fetch.prime_nhl(path, pids, at, time.monotonic() + 5)
        return {p: fetch(path, "nhl", p, 40, as_of=at) for p in pids}


def _cold(path, ids, at=NOW):
    return {p: store.history(path, "nhl", p, 40, as_of=at) for p in ids}


def _fail(*args, **kwargs):
    pytest.fail("warm optional histories displaced players with no projection")


def test_busy_home_and_away_slate_no_repeat_seeks(tmp_path, monkeypatch):
    path = tmp_path / "nhl" / "history.db"
    required = [f"nhl:nhl:{i}" for i in range(204)]
    optional = [f"nhl:nhl:{i}" for i in range(204, 331)]
    store.append(path, [game(pid, i, i, -5) for pid in required + optional for i in range(4)])
    batches = []
    original_bulk = nhl_window._read

    def observe(connection, pids, *args):
        batches.append(len(pids))
        return original_bulk(connection, pids, *args)

    monkeypatch.setattr(nhl_window, "_read", observe)
    with store.history_batch(reuse_nhl=True) as fetch:
        fetch.prime_nhl(path, required, NOW, time.monotonic() + 5)
        assert batches == [128, 48, 28]
        for p in required + optional:
            assert len(fetch(path, "nhl", p, 40, as_of=NOW)) == 4
    assert path.with_name(".nhl-card-sources-v1.bin").stat().st_size < nhl_sources.FILE_LIMIT
    expected = _cold(path, required)
    with monkeypatch.context() as m:
        m.setattr(nhl_window, "_read", _fail)
        m.setattr(store, "history", _fail)
        original = nhl_sources.Window.single

        def warm(self, player, cutoff):
            assert self.get(player, cutoff) is not None
            return original(self, player, cutoff)

        m.setattr(nhl_sources.Window, "single", warm)
        assert _read(path, required) == expected
    store.append(path, [game(required[-1], 0, 9, -1)])
    assert _read(path, required) == _cold(path, required) != expected


@pytest.mark.parametrize("extra", ["now", "pending", "import", "past"])
def test_full_season_keeps_market_clock_and_corrections(tmp_path, extra):
    path = tmp_path / "nhl" / "history.db"
    players = [f"nhl:nhl:{i}" for i in range(25)]
    pid = players[0]
    later = (AT + timedelta(minutes=9)).isoformat()
    earlier = (AT - timedelta(minutes=4)).isoformat()
    store.append(path, [game(p, i, i, -6) for p in players for i in range(48)])
    store.append(path, [game(pid, 0, 91, 3 if extra == "pending" else -2),
                        game(pid, 22, 17, -1), game(pid, 22, 26, -1)])
    if extra == "import":
        with closing(store.open_store(path)) as db, db:
            db.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
            db.execute("INSERT INTO import_availability SELECT revision,? FROM observations WHERE player=? AND observed=?",
                       (later, pid, (AT - timedelta(minutes=2)).isoformat()))
    initial = earlier if extra == "past" else NOW
    assert _read(path, players, initial) == _cold(path, players, initial)
    for at in (later, earlier, NOW):
        warm = _read(path, players, at)
        assert warm == _cold(path, players, at)
        assert len(warm[pid]) == 40
    assert _read(path, players, later)[pid][0]["stats"]["shots_on_goal"] == 91
    assert _read(path, players, earlier)[pid][0]["stats"]["shots_on_goal"] == 0



def test_cache_upgrade_and_restore(tmp_path, monkeypatch):
    path = tmp_path / "nhl" / "history.db"
    ids = [f"nhl:nhl:{i}" for i in range(180)]
    store.append(path, [game(pid, 0) for pid in ids])
    expected = _cold(path, ids)
    monkeypatch.setenv("SPORTS_NHL_LARGE_SLATE_1217", "0")
    assert _read(path, ids) == expected
    monkeypatch.setenv("SPORTS_NHL_LARGE_SLATE_1217", "1")
    assert _read(path, ids) == expected
    with monkeypatch.context() as m:
        m.setattr(nhl_window, "_read", _fail)
        assert _read(path, ids) == expected
    monkeypatch.setenv("SPORTS_NHL_LARGE_SLATE_1217", "0")
    assert _read(path, ids) == expected


def test_interrupted_second_read_is_an_ordinary_source_miss(tmp_path, monkeypatch):
    path = tmp_path / "nhl" / "history.db"
    ids = [f"nhl:nhl:{i}" for i in range(200)]
    store.append(path, [game(pid, 0) for pid in ids])
    expected = _cold(path, ids)
    original = nhl_window._read
    calls = []

    def interrupt(connection, pids, *args):
        calls.append(len(pids))
        if len(calls) > 1:
            raise sqlite3.OperationalError("interrupted")
        return original(connection, pids, *args)

    monkeypatch.setattr(nhl_window, "_read", interrupt)
    assert _read(path, ids) == expected
    assert calls == [128, 48]
    assert _read(path, ids) == expected
    assert calls == [128, 48]
