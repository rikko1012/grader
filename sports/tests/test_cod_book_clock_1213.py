"""Moved map starts cannot turn past player lines into new predictions."""
from copy import deepcopy
import sqlite3
from contextlib import closing

import pytest

from sports.new_sports import cod_pregame, facts, identity, member, period_model
from sports.tests.test_cod_pregame_1213 import fixture, prior, AT, LOCK, PRE, SEEN, save


def slate(directory, book="prizepicks", mutate=None):
    d, (events, players) = fixture()
    rows=[]
    e=events[0]
    for i,r in enumerate(d["rows"]):
        o=dict(r["offer"], start=LOCK, observed_at=SEEN, scope="map4", platform=book,
               offer_id=str(1000+i),sides={"over":{},"under":{}},revision=1)
        if book=="underdog":
            for k in ("event_id","player_id"):
                o[k]=o[k].replace(":prizepicks:",":underdog:")
            o["teams"]=[o["opponent"],o["team"]]
            o["player"]=o["player"].upper()
        rows.append(member._bare_row("cod",member.row_id("cod",book,o["offer_id"]),o,identity.instant(AT)))
    if mutate:
        mutate(e,players,rows)
    facts.append(directory,"cod","event",e["id"],e,PRE)
    facts.append(directory,"cod","roster",e["id"],players,PRE)
    return rows


def apply(directory, rows, budget=3):
    def checked(path,sport,pid,n,as_of):
        assert identity.instant(as_of)==identity.instant(PRE)
        return prior(path,sport,pid,n,PRE)
    return cod_pregame.attach(directory,rows,AT,1000000,budget,history=checked)


@pytest.mark.parametrize("book", ["prizepicks","underdog"])
@pytest.mark.parametrize("scope,stat,value",[
    ("map1","kills",4),("map2","kills",8),("maps1_2","kills",12),
    ("map3","kd_ratio",6),("map4","kills",16),("map5","kills",20)])
def test_clock_shift_uses_only_existing_history(tmp_path,book,scope,stat,value):
    rows=slate(tmp_path,book)
    for r in rows:
        r["offer"].update(scope=scope,stat=stat)
    old=deepcopy(rows)
    assert apply(tmp_path,rows)==8
    assert not cod_pregame.load(tmp_path)
    for row,original in zip(rows,old):
        assert {k:row[k] for k in original}==original
        assert not set(row)&{"forecast","policy","identity","join"}
        log=row["research_log"]
        assert log["event_id"]=="cod:breakingpoint:100"
        assert {g[3] for g in log["games"]}=={value} and len(log["games"])==4
        assert len(row["map_mix"])==(2 if scope=="maps1_2" else 1)
        assert log["point"]["projection"]==value
        assert "withheld" in member._validate_bare(row,{"line":12.5,"rev":1},"over",identity.instant(AT))["problems"]
        with pytest.raises(period_model.Skip):
            period_model.eligible("cod",row,AT,identity.instant(AT))


@pytest.mark.parametrize("change",[
    lambda e,p,r:r.pop(),
    lambda e,p,r:p.pop(),
    lambda e,p,r:p[1].update(id=p[0]["id"]),
    lambda e,p,r:p[0].update(event_id="cod:breakingpoint:99"),
    lambda e,p,r:p[0].update(roster_basis=["guess"]),
    lambda e,p,r:p[0].update(team_id=p[4]["team_id"]),
    lambda e,p,r:p[3].update(aliases=[p[0]["name"]]),
    lambda e,p,r:e.update(status="finished"),
    lambda e,p,r:e["context"].update(title_id=None),
    lambda e,p,r:e.update(start=PRE),
    lambda e,p,r:e.update(start=LOCK),
    lambda e,p,r:r[0].update(source_lock=AT),
    lambda e,p,r:r[0].update(inferred_roster=True),
    lambda e,p,r:r[0].update(link={"player_id":"cod:breakingpoint:88"}),
    lambda e,p,r:r[0]["offer"].update(player_id=r[1]["offer"]["player_id"]),
    lambda e,p,r:r[0]["offer"].update(team="anotherteam"),
    lambda e,p,r:r[0]["offer"].update(opponent_name="anotherteam"),
    lambda e,p,r:r[0]["offer"].update(teams=["team1","team1"]),
    lambda e,p,r:r[0]["offer"].update(observed_at=PRE),
    lambda e,p,r:r[0]["offer"].update(start="2026-12-14T18:30:00Z"),
    lambda e,p,r:r[0]["quote"].update(expires_at=AT),
    lambda e,p,r:r[0]["quote"].update(fresh=False),
])
def test_refuse_the_whole_fixture_on_conflict(tmp_path,change):
    rows=slate(tmp_path,mutate=change)
    assert not apply(tmp_path,rows)
    assert all("research_log" not in row for row in rows)


@pytest.mark.parametrize("case",["duplicate","sub","later_update","corrupt","expired","disabled","two_book_ids"])
def test_cannot_manufacture_pregame_facts(tmp_path,monkeypatch,case):
    rows=slate(tmp_path)
    _, (events,players) = fixture()
    eid=events[0]["id"]
    if case=="duplicate":
        e=dict(events[0],id="cod:breakingpoint:999")
        facts.append(tmp_path,"cod","event",e["id"],e,PRE)
    if case=="two_book_ids":
        other=deepcopy(rows)
        for r in other:
            r["offer"]["event_id"]="cod:prizepicks:777"
        rows+=other
    if case=="sub":
        players[1].update(id="cod:breakingpoint:999")
        facts.append(tmp_path,"cod","roster",eid,players,SEEN)
    if case=="later_update":
        e=events[0]
        e["context"].update(draft=[dict(position=4,mode="unknown",name="LIVE")])
        facts.append(tmp_path,"cod","event",eid,e,SEEN)
    if case=="corrupt":
        with closing(sqlite3.connect(tmp_path/"pregame.db")) as db, db:
            db.execute("UPDATE facts SET digest='bad'")
    if case=="expired":
        assert not apply(tmp_path,rows,budget=0)
        return
    if case=="disabled":
        monkeypatch.setenv("SPORTS_COD_BOOK_CLOCK","0")
    assert not apply(tmp_path,rows)


@pytest.mark.parametrize("case", ["new_roster", "new_clock", "ambiguous", "bad_envelope"])
def test_authoritative_conflict_cancels_a_saved_prizepicks_anchor(tmp_path, case):
    rows=slate(tmp_path)
    save(tmp_path)
    _, (events,players) = fixture()
    eid=events[0]["id"]
    if case=="new_roster":
        players[0]["name"]="Reserve"
        facts.append(tmp_path,"cod","roster",eid,players,SEEN)
    elif case=="new_clock":
        facts.append(tmp_path,"cod","event",eid,dict(events[0],start=LOCK),SEEN)
    elif case=="ambiguous":
        other=dict(events[0],id="cod:breakingpoint:888")
        facts.append(tmp_path,"cod","event",other["id"],other,PRE)
    else:
        rows[3]["offer"]["opponent_name"]="Wrong opponent"
    assert not apply(tmp_path,rows)
