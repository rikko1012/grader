"""Warm cards remain identical to a new source read through corrections and imports."""
from contextlib import closing
from datetime import timedelta
import os
import sqlite3
import time

import pytest

from sports.new_sports import store, source_archive, nhl_sources, nhl_window
from sports.tests.test_nhl_window_1213 import AT, NOW, IDS, game


def source(tmp_path, *, split=False):
    folder = tmp_path / "nhl"
    path = (folder / "splits" if split else folder)/"history.db"
    store.append(path, [game(p,i,i,-3) for p in IDS for i in range(5)])
    return path


def read_slate(path, when=NOW, ids=IDS, *, batch=True):
    with store.history_batch(reuse_nhl=True) as read:
        if batch:
            read.prime_nhl(path, ids, when, time.monotonic()+5)
        return {p:read(path,"nhl",p,40,as_of=when) for p in ids}


def cold(path, when=NOW, ids=IDS):
    return {p:store.history(path,"nhl",p,40,as_of=when) for p in ids}


def miss(*a, **kw):
    pytest.fail("a confirmed hot window should have no source payload seeks")


@pytest.mark.parametrize("split",[True,False])
def test_uses_source_only_and_reranks_as_time_moves(tmp_path,monkeypatch,split):
    path=source(tmp_path,split=split)
    store.append(path,[game(IDS[0],0,75,2),game(IDS[1],1,84,-2),game(IDS[1],1,85,-2)])
    future=(AT+timedelta(minutes=4)).isoformat()
    with closing(sqlite3.connect(path)) as db,db:
        db.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
        db.execute("INSERT INTO import_availability SELECT revision,? FROM observations WHERE player=? AND observed=?",
                   (future,IDS[1],(AT-timedelta(minutes=2)).isoformat()))
    expected=cold(path)
    tomorrow=cold(path,future)
    assert read_slate(path)==expected
    assert path.with_name(".nhl-card-sources-v1.bin").stat().st_size < nhl_sources.FILE_LIMIT
    monkeypatch.setattr(nhl_window,"_read",miss)
    monkeypatch.setattr(store,"history",miss)
    monkeypatch.setattr(nhl_sources.Window,"single",miss)
    assert read_slate(path,future)==tomorrow
    assert read_slate(path)==expected
    assert expected[IDS[0]][0]["stats"]["shots_on_goal"]==0
    assert tomorrow[IDS[0]][0]["stats"]["shots_on_goal"]==75
    assert tomorrow[IDS[1]][1]["stats"]["shots_on_goal"]==85


def test_partial_fill_progresses_on_an_interrupted_bulk_read(tmp_path,monkeypatch):
    path=source(tmp_path)
    monkeypatch.setattr(nhl_window,"prime",lambda *a: {})
    assert read_slate(path,ids=IDS[:5])==cold(path,ids=IDS[:5])
    assert read_slate(path)==cold(path)
    # A new process can fill other missing players and keep the first five.
    monkeypatch.undo()
    expected=cold(path)
    monkeypatch.setattr(nhl_window,"_read",miss)
    monkeypatch.setattr(nhl_sources.Window,"single",miss)
    assert read_slate(path)==expected


def test_wal_and_live_import_change_invalidate_and_one_build_uses_one_view(tmp_path):
    path=source(tmp_path)
    with closing(store.open_store(path)) as writer:
        with writer:
            writer.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT)")
            writer.execute("INSERT INTO import_availability SELECT revision,? FROM observations WHERE player=?",
                           (NOW,IDS[0]))
        first=read_slate(path)
        assert first==cold(path)
        with store.history_batch(reuse_nhl=True) as read:
            read.prime_nhl(path,IDS,NOW,time.monotonic()+5)
            # No checkpoint. The live SQLite file can remain unchanged.
            future=(AT+timedelta(hours=4)).isoformat()
            with writer:
                writer.execute("UPDATE import_availability SET imported_at=?",(future,))
            assert read(path,"nhl",IDS[0],40,as_of=NOW)==first[IDS[0]]
        after=read_slate(path)
        assert after==cold(path) and after[IDS[0]]==[]
        store.append(path,[game(IDS[3],0,97,0)])
        assert read_slate(path)[IDS[3]][0]["stats"]["shots_on_goal"]==97


@pytest.mark.parametrize("case",["truncated","corrupt","full","legacy","opt_out","disabled","expired","unstable","oversize"])
def test_no_stale_or_incomplete_source_after_cache_or_permission_failure(tmp_path,monkeypatch,case):
    path=source(tmp_path)
    before=read_slate(path)
    file=path.with_name(".nhl-card-sources-v1.bin")
    assert file.exists()
    if case=="truncated":
        file.write_bytes(file.read_bytes()[:500])
    elif case=="corrupt":
        file.write_bytes(b"x"+file.read_bytes()[1:])
    elif case=="oversize":
        monkeypatch.setattr(nhl_sources,"FILE_LIMIT",60)
    elif case=="opt_out":
        monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE","0")
    elif case=="legacy":
        monkeypatch.setattr(source_archive,"FORCE_COPY",True)
    elif case=="disabled":
        monkeypatch.setattr(nhl_sources,"start",lambda *a,**kw:None)
    elif case=="unstable":
        state=iter([["first"], ["second"]])
        monkeypatch.setattr(nhl_sources,"_stamp",lambda p:next(state))
    elif case=="expired":
        monkeypatch.setattr(nhl_sources,"MAX_SECONDS",0)
    else:
        def full(*a,**kw):
            raise OSError("no cache writes")
        monkeypatch.setattr(nhl_sources.tempfile,"NamedTemporaryFile",full)
    store.append(path,[game(IDS[2],0,89,-1)])
    assert read_slate(path)==cold(path)!=before


def test_interrupted_snapshot_does_not_cache_another_generation(tmp_path, monkeypatch):
    path = source(tmp_path)
    def ended(con, *args):
        con.rollback()
        return {}
    monkeypatch.setattr(nhl_window, "prime", ended)
    monkeypatch.setattr(nhl_sources.Window, "single", miss)
    assert read_slate(path) == cold(path)
    assert not path.with_name(".nhl-card-sources-v1.bin").exists()


def test_grading_and_other_sports_do_not_use_cache(tmp_path,monkeypatch):
    path=source(tmp_path)
    assert read_slate(path)==cold(path)
    monkeypatch.setattr(nhl_sources,"open_window",miss)
    with store.history_batch() as read:
        assert read(path,"nhl",IDS[0],40,as_of=NOW)==cold(path)[IDS[0]]
    assert nhl_sources.start(tmp_path/"cfb"/"history.db") is None
    with pytest.raises(ValueError, match="wrong sport"):
        store.history(path, "cfb", IDS[0], 40, as_of=NOW)


def test_segment_rotation_and_compaction_invalidate_warm_copy(tmp_path,monkeypatch):
    path=source(tmp_path)
    expected=read_slate(path)
    assert source_archive.rotate(path.parent,"history",now=AT+timedelta(days=480),max_rows=40)["status"]=="archived"
    monkeypatch.setattr(nhl_sources.Window,"get",miss)
    assert read_slate(path)==expected
    store.append(path,[game(IDS[1],0,67,-1)])
    assert read_slate(path)==cold(path)!=expected
