"""An unrelated journal write must not clear every verified Underdog player."""
from contextlib import closing
import threading
import time

import pytest

import dota_history as history
import dota_identity as ids
import workspace_dota as app
from tests.test_workspace_dota_ud import join_ud_threads


@pytest.fixture
def journal(tmp_path,monkeypatch):
    root=tmp_path/"identity # checks"
    monkeypatch.setenv("DOTA_FORECAST_DIR",str(root))
    monkeypatch.setenv("SCOUT_DOTA_CARD_DATA","1")
    app.reset()
    with closing(ids.aliases_db()) as db:
        db.execute("PRAGMA journal_mode=WAL")
        for pid,src in (("a",77),("b",88)):
            ids.add_event(db,"underdog","player",pid,src,"proven",{})
        yield db
        join_ud_threads()
    app.reset()


def binding(name):
    return history.alias_key(("underdog",name))


def initial(db):
    rows=[{"player":{"name":pid,"id":"ud-"+pid}} for pid in ("a","b")]
    names=frozenset((pid,"ud-"+pid) for pid in ("a","b"))
    source={binding("a"):{"id":77},binding("b"):{"id":88},"a":{"id":777}}
    app._UD_HIST.update(key=("day",names),saved=source,at=time.time(),alias_stamp=history.alias_stamp())
    return rows,source


def test_unrelated_writes_and_revocations_resolve_individually(journal,monkeypatch):
    rows,source=initial(journal)
    calls=[]
    monkeypatch.setattr(history,"read",lambda *a:calls.append(a) or {"a":{"id":777},binding("b"):{"id":88}})
    ids.add_event(journal,"underdog","player","other",20,"proven",{})
    app._ud_preflight()
    join_ud_threads()
    first,busy=app._ud_saved(rows,"day",time.time())
    assert not busy and first==source and calls==[]
    ids.add_event(journal,"underdog","player","a",77,"revoked",{})
    app._ud_preflight()
    join_ud_threads()
    assert not calls
    now,busy=app._ud_saved(rows,"day",time.time())
    assert busy and history.entry_for(rows[0],now) is None
    assert history.entry_for(rows[1],now)["id"]==88
    join_ud_threads()
    after,busy=app._ud_saved(rows,"day",time.time())
    assert not busy and len(calls)==1
    assert history.entry_for(rows[0],after) is None
    assert history.entry_for(rows[1],after)["id"]==88
    assert source[binding("a")]["id"]==77


def test_racing_change_and_back_to_back_call_never_reuse_revoked_player(journal,monkeypatch):
    rows,source=initial(journal)
    ids.add_event(journal,"underdog","player","other",20,"proven",{})
    gate,entered=threading.Event(),threading.Event()
    original=history.verified_aliases
    calls=[]
    def blocked(keys):
        calls.append(1)
        match=original(keys)
        entered.set()
        gate.wait(3)
        return match
    monkeypatch.setattr(history,"verified_aliases",blocked)
    try:
        app._ud_preflight()
        assert entered.wait(2)
        ids.add_event(journal,"underdog","player","a",77,"revoked",{})
        app._ud_preflight()
        rec,busy=app._ud_saved(rows,"day",time.time())
        assert busy and history.entry_for(rows[0],rec) is None and len(calls)==1
    finally:
        gate.set()
        join_ud_threads()
    assert app._UD_HIST["alias_stamp"]!=history.alias_stamp()
    assert history.entry_for(rows[0],source)["id"]==77


def test_read_only_empty_wal_does_not_invalidate_verified_players(tmp_path,monkeypatch):
    monkeypatch.setenv("DOTA_FORECAST_DIR",str(tmp_path))
    monkeypatch.setenv("SCOUT_DOTA_CARD_DATA","1")
    p=tmp_path/"aliases.db-wal"
    before=history.alias_stamp()
    p.touch()
    assert history.alias_stamp()==before
    p.write_bytes(b"change")
    assert history.alias_stamp()!=before
