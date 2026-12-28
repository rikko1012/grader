"""No partial history pages or extra budgets on a quiet NHL slate."""
import sqlite3
import time
from datetime import timedelta
from contextlib import closing

import pytest

from sports.new_sports import nhl_sources, nhl_window as nw, source_archive, store
from sports.tests.test_nhl_window_1213 import AT, NOW, game


def slate(tmp_path, monkeypatch, count=60, split=False):
    monkeypatch.setenv("SPORTS_NHL_LARGE_SLATE_1217", "1")
    monkeypatch.setenv("SPORTS_NHL_QUIET_BATCH_1228", "1")
    path = tmp_path/"nhl"/("splits" if split else "")/"history.db"
    players = [f"nhl:nhl:{i}" for i in range(count)]
    store.append(path, [game(p, i) for p in players for i in range(5)])
    return path, players


@pytest.mark.parametrize("count,enabled,groups", [(47,1,1),(48,1,2),(59,1,2),(64,1,2),(65,1,1),(60,0,1)])
def test_order_and_read_snapshot(tmp_path, monkeypatch, count, enabled, groups):
    path, players = slate(tmp_path, monkeypatch, count)
    monkeypatch.setenv("SPORTS_NHL_QUIET_BATCH_1228", str(enabled))
    last = players[-1]
    expected = store.history(path,"nhl",last,40,as_of=NOW)
    original, seen = nw._read, []

    def observe(db, group, at, deadline, *a, **kw):
        result = original(db, group, at, deadline, *a, **kw)
        if not seen:
            store.append(path, [game(last,0,99,0)])
        seen.append((group, deadline, db))
        return result

    monkeypatch.setattr(nw, "_read", observe)
    with source_archive.history_snapshot(path) as con:
        w = nhl_sources.Window(path,None,con)
        end = time.monotonic()+5
        out = nw.prime(con,players,NOW,end,w)
        assert len(seen) == groups and all(t == end and db is con for _,t,db in seen)
        assert [p for g,_,_ in seen for p in g] == players == list(out)
        assert w.priority == set(players)
        assert store._unpack(out[last]) == expected
    assert store.history(path,"nhl",last,40,as_of=NOW) != expected


@pytest.mark.parametrize("split", [False,True])
@pytest.mark.parametrize("mode", ["rows","bytes","deadline","interrupt","rollback"])
def test_first_half_only_with_one_budget(tmp_path, monkeypatch, split, mode):
    path, players = slate(tmp_path,monkeypatch,split=split)
    with source_archive.history_snapshot(path) as con:
        w = nhl_sources.Window(path,None,con)
        size = con.execute("SELECT sum(length(payload)) FROM observations").fetchone()[0]
        if mode == "rows":
            monkeypatch.setattr(nw,"MAX_OBSERVATIONS",299)
        if mode == "bytes":
            monkeypatch.setattr(nw,"MAX_TEXT",size-1)
        original = nw._read

        def stop(db, group, *a, **kw):
            if group[0] == players[30]:
                assert kw["room"][0] == nw.MAX_OBSERVATIONS - 150
                assert 0 < kw["room"][1] < nw.MAX_TEXT
                if mode == "deadline":
                    from types import SimpleNamespace
                    monkeypatch.setattr(nw, "time", SimpleNamespace(monotonic=lambda: end))
                if mode == "interrupt":
                    db.set_progress_handler(lambda: 1,1)
                if mode == "rollback":
                    db.rollback()
                    return {}
            return original(db, group, *a, **kw)

        monkeypatch.setattr(nw, "_read", stop)
        end = time.monotonic()+5
        out = nw.prime(con,players,NOW,end,w)
        assert list(out) == ([] if mode == "rollback" else players[:30])
        assert not set(w.players).intersection(players[30:])
        assert all(len(items) == 5 for items in out.values())
        assert con.execute("SELECT 1").fetchone()[0] == 1


def test_corrections_and_imports_both_halves(tmp_path,monkeypatch):
    path, players = slate(tmp_path,monkeypatch)
    targets = [players[0], players[30], players[-1]]
    store.append(path,[game(p,0,88,-1) for p in targets] + [game(p,0,99,1) for p in targets])
    later = (AT+timedelta(minutes=2)).isoformat()
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
        con.execute("INSERT INTO import_availability SELECT revision,? FROM observations WHERE payload LIKE '%88%'",(later,))
    expected = {(p,t):store.history(path,"nhl",p,40,as_of=t) for p in targets for t in (NOW,later)}
    with source_archive.history_snapshot(path) as con:
        w = nhl_sources.Window(path,None,con)
        out = nw.prime(con,players,NOW,time.monotonic()+5,w)
        for p in targets:
            assert store._unpack(out[p]) == expected[p,NOW]
            assert store._unpack(w.get(p,later)) == expected[p,later]
