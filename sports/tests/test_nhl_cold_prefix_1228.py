"""A slow full primary roster may keep only fully read NHL history on its own snapshot."""
import sqlite3
import time
from contextlib import closing
from datetime import timedelta

import pytest

from sports.new_sports import nhl_sources, nhl_window as nw, source_archive, store
from sports.tests.test_nhl_window_1213 import AT, NOW, game


def slate(tmp_path, monkeypatch, split=False):
    monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE", "1")
    monkeypatch.setenv("SPORTS_NHL_LARGE_SLATE_1217", "1")
    monkeypatch.setenv("SPORTS_NHL_COLD_BATCH_1228", "1")
    path = tmp_path / "nhl" / ("splits" if split else "") / "history.db"
    players = [f"nhl:nhl:{i}" for i in range(128)]
    store.append(path, [game(pid, i, i, -5) for pid in players for i in range(2)])
    return path, players


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("failure", ["deadline", "ranking", "interrupt", "rollback", "rows", "bytes"])
def test_cold_primary_one_clock_one_allowance_and_no_partial_group(tmp_path, monkeypatch, split, failure):
    path, players = slate(tmp_path, monkeypatch, split)
    with source_archive.history_snapshot(path) as con:
        w = nhl_sources.Window(path, None, con)
        if failure == "rows":
            monkeypatch.setattr(nw, "MAX_OBSERVATIONS", 127)
        if failure == "bytes":
            size = con.execute("SELECT SUM(length(payload)) FROM observations WHERE rowid<=128").fetchone()[0]
            monkeypatch.setattr(nw, "MAX_TEXT", size - 1)
        deadline = time.monotonic() + 3
        original = nw._read
        def slow(db, group, cutoff, until, *args, **kw):
            assert db is con and cutoff == NOW and until == deadline
            if group[0] == players[32]:
                assert kw["room"][0] == nw.MAX_OBSERVATIONS + 1 - 64
                assert 0 < kw["room"][1] < nw.MAX_TEXT
                if failure == "deadline":
                    from types import SimpleNamespace
                    monkeypatch.setattr(nw, "time", SimpleNamespace(monotonic=lambda: deadline))
                if failure == "ranking":
                    from types import SimpleNamespace
                    select = nw.select
                    def expire(*a, **k):
                        monkeypatch.setattr(nw, "time", SimpleNamespace(monotonic=lambda: deadline))
                        return select(*a, **k)
                    monkeypatch.setattr(nw, "select", expire)
                if failure == "interrupt":
                    db.set_progress_handler(lambda: 1, 1)
                if failure == "rollback":
                    db.rollback()
                    return {}
            return original(db, group, cutoff, until, *args, **kw)
        monkeypatch.setattr(nw, "_read", slow)
        ready = nw.prime(con, players, NOW, deadline, w, primary=True)
        assert list(ready) == ([] if failure == "rollback" else players[:32])
        assert all(len(rows) == 2 for rows in ready.values())
        assert not set(w.players).intersection(players[32:])
        assert con.execute("SELECT 1").fetchone()[0] == 1


@pytest.mark.parametrize("primary,enabled,expected", [(True, 1, [32]*4), (False, 1, [128]), (True, 0, [128])])
def test_only_cold_primary_keeps_original_ranking_and_snapshot(tmp_path, monkeypatch, primary, enabled, expected):
    path, players = slate(tmp_path, monkeypatch)
    monkeypatch.setenv("SPORTS_NHL_COLD_BATCH_1228", str(enabled))
    targets = [players[0], players[32], players[-1]]
    store.append(path, [game(p, i, i, -5) for p in targets for i in range(2, 61)])
    store.append(path, [game(p, 0, 85, -2) for p in targets] + [game(p, 0, 99, 1) for p in targets])
    later = (AT + timedelta(minutes=3)).isoformat()
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
        con.execute("INSERT INTO import_availability SELECT revision,? FROM observations WHERE observed=?",
                    (later, (AT - timedelta(minutes=2)).isoformat()))
    truth = {p: store.history(path, "nhl", p, 40, as_of=NOW) for p in targets}
    original, groups = nw._read, []
    def observe(con, group, *args, **kw):
        groups.append(list(group))
        out = original(con, group, *args, **kw)
        if len(groups) == 1:
            store.append(path, [game(players[-1], 1, 97, -1)])
        return out
    monkeypatch.setattr(nw, "_read", observe)
    with store.history_batch(reuse_nhl=True) as read:
        if primary:
            read.collect_nhl_splits(path.parent / "splits" / "history.db", NOW)
        read.prime_nhl(path, players, NOW, time.monotonic()+3)
        assert [len(g) for g in groups] == expected
        assert [pid for g in groups for pid in g] == players
        assert all(read(path, "nhl", pid, 40, as_of=NOW) == truth[pid] for pid in targets)
        assert all(len(truth[pid]) == 40 and truth[pid][0]["stats"]["shots_on_goal"] == 0 for pid in targets)
    assert store.history(path, "nhl", players[-1], 40, as_of=NOW) != truth[players[-1]]
