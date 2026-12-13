"""Regression checks for shared research reads and snapshot-local identity indexes."""
from contextlib import closing
from datetime import timedelta
import sqlite3

import pytest

from sports.new_sports import identity, source_archive, store, member_research
from sports.tests.test_new_sports_shadow_1211 import game, NOW, START, iso, offer
from sports.tests.test_cod_matchups_1212 import fixture, NOW as COD_NOW


def test_one_handle_per_player_group_preserves_as_of_and_releases(tmp_path,monkeypatch):
    p = tmp_path / "history.db"
    extra = tmp_path / "splits" / "history.db"
    players = ["p"+str(i) for i in range(20)]
    for path in (p,extra):
        store.append(path,[game(pid,i,pts=3*i) for i in range(5) for pid in players])
    with closing(sqlite3.connect(p)) as con, con:
        con.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY,imported_at TEXT)")
        con.execute("INSERT INTO import_availability SELECT revision,? FROM observations WHERE rowid%4=1",(iso(START),))
    def past(read,path,pid):
        return read(path,"wnba","wnba:espn:"+pid,40,as_of=iso(NOW))
    expected = {(path,pid):past(store.history,path,pid) for path in (p,extra) for pid in players}
    handles, op = [], source_archive.ra._ro
    def counted(path):
        con = op(path)
        handles.append(con)
        return con
    monkeypatch.setattr(source_archive.ra,"_ro",counted)
    with store.history_batch() as read:
        assert {(path,pid):past(read,path,pid) for pid in players for path in (p,extra)} == expected
        assert len(handles) == 2
        with pytest.raises(ValueError):
            read(p,"mlb","wnba:espn:p1")
        store.append(p,[dict(game("p1",1,pts=999),known_at=iso(NOW),observed_at=iso(NOW))])
        assert past(read,p,"p1") == expected[p,"p1"]
    for con in handles:
        with pytest.raises(sqlite3.ProgrammingError):
            con.execute("SELECT 1")
    with store.history_batch() as read:
        assert any(g["stats"]["pts"]==999 for g in past(read,p,"p1"))
        assert read(tmp_path/"missing.db","wnba","wnba:espn:p1") == []
        assert not (tmp_path/"missing.db").exists()


@pytest.mark.parametrize("force_copy", [True,False])
def test_batch_never_skips_the_archive_union(tmp_path,monkeypatch,force_copy):
    p = tmp_path / "history.db"
    store.append(p,[game("p1",0)])
    monkeypatch.setattr(source_archive,"FORCE_COPY",force_copy)
    if not force_copy:
        monkeypatch.setattr(source_archive,"_entries",lambda *_:[{"sealed":True}])
        def corrupt(*a):
            raise source_archive.ArchiveCorrupt("broken archive")
        monkeypatch.setattr(source_archive,"_open_segment",corrupt)
    else:
        def corrupt(*a):
            raise source_archive.ArchiveCorrupt("broken archive")
        monkeypatch.setattr(source_archive,"_union",corrupt)
    with store.history_batch() as read,pytest.raises(source_archive.ArchiveCorrupt):
        read(p,"wnba","wnba:espn:p1")


def test_cost_of_identity_proof_per_snapshot_and_different_times(monkeypatch):
    events = [dict(id=f"cbb:espn:e{i}",sport="cbb",source="espn",start=iso(START),
                   observed_at=iso(NOW),status="scheduled",teams=[
                       dict(id=f"a{i}",aliases=[f"A{i}",f"Full {i}"]),
                       dict(id=f"b{i}",aliases=[f"B{i}",f"Other {i}"])]) for i in range(80)]
    players = [dict(id=f"cbb:espn:p{i}",name=f"Player {i}",sport="cbb",
                    observed_at=iso(NOW),team_id=f"a{i}") for i in range(80)]
    offers = [dict(offer(sport="cbb"),player=f"Player {i}",team=f"A{i}",opponent=f"Unlisted {i}",
                   teams=[f"A{i}",f"Unlisted {i}"],opponent_name=f"Other {i}",
                   player_id=f"P{i}",team_name=f"Full {i}") for i in range(80)]
    offers += [dict(offers[-1],opponent="B2",teams=["A79","B2"])]
    def proofs(memo):
        return [identity.resolve(o,events,players,now=iso(NOW),memo=memo) for o in offers]
    expected = proofs(None)
    assert all(p["resolved"] for p in expected[:-1]) and not expected[-1]["resolved"]
    calls,raw = [],identity.team_keys
    def counter(e,t):
        calls.append(t["id"])
        return raw(e,t)
    monkeypatch.setattr(identity,"team_keys",counter)
    memo={}
    assert proofs(memo)==expected
    assert len(calls)<=2*len(events)
    stale = iso(NOW+timedelta(seconds=65))
    assert not identity.resolve(offers[0],events,players,now=stale,max_age_s=60,memo=memo)["resolved"]
    duplicate = [*players,dict(players[0],id="cbb:espn:second")]
    assert identity.resolve(offers[0],events,duplicate,now=iso(NOW),memo=memo)["reason"]=="ambiguous_identity"


def test_paired_cod_proof_preserves_event_sport_and_roster():
    o,e,ps = fixture()
    for events in ([e],[e,dict(e,id="cod:breakingpoint:71")]):
        for players in (ps,ps[:-1],ps+[dict(p,event_id="cod:breakingpoint:71") for p in ps]):
            assert identity.resolve(o,events,players,now=COD_NOW,memo={})==identity.resolve(o,events,players,now=COD_NOW)


def test_member_attach_uses_bounded_time_allowance(tmp_path,monkeypatch):
    store.append(tmp_path/"history.db",[game("p1",i) for i in range(8)])
    event = dict(id="wnba:espn:X",sport="wnba",source="espn",start=iso(START),observed_at=iso(NOW),
                 status="scheduled",teams=[dict(id="a",aliases=["AAA"]),dict(id="b",aliases=["BBB"])])
    player = dict(id="wnba:espn:p1",sport="wnba",team_id="a",name="Pat One",observed_at=iso(NOW))
    monkeypatch.setattr(member_research.discover,"load",lambda *a:([event],[player]))
    from types import SimpleNamespace
    for elapsed,seconds,expected in [(3,6,1),(3,2,0),(8,60,0)]:
        clock=iter([0,elapsed])
        monkeypatch.setattr(member_research,"time",SimpleNamespace(monotonic=lambda:next(clock)))
        row={"offer":offer()}
        assert member_research.attach(tmp_path,"wnba",[row],iso(NOW),30000,seconds)==expected
        assert ("research_log" in row) == bool(expected)
        assert "forecast" not in row
