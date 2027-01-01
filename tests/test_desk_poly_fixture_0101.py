"""Strict fixture identity when Gamma catalog size exceeds one CLOB page."""
from copy import deepcopy
import json

import pytest

import workspace_desk_poly as poly
from tests import test_desk_live_0101 as p
from tests.test_desk_live_budget_0101 import clock, T  # noqa: F401


def primary(sport="nba",count=1):
    labels=["Away College","Home College"] if sport=="cfb" else ["Away Club","Home Club"]
    teams=[dict(id=17+i,providerId=203+i,league=sport,ordering=role,
                name=("Lions","Hawks")[i] if sport=="cfb" else labels[i],
                alias=labels[i] if sport=="cfb" else "Club "+str(i)) for i,role in enumerate(("away","home"))]
    event=p.event(sport,id="7111",gameId=721,slug=sport+"-fixture",teams=teams,title=" vs. ".join(labels),
                  updatedAt=p.iso(T-1),startTime=p.iso(T-500),seriesSlug=sport+"-season",
                  series=[{"id":"55","slug":sport+"-season"}])
    winner,=event["markets"]
    winner.pop("gameId")
    winner.update(gameStartTime=event["startTime"],slug=event["slug"],question=event["title"],outcomes=labels)
    for i in range(count-1):
        n=i+120
        event["markets"].append(dict(winner,id=str(n),sportsMarketType="spreads",
                    question="Spread "+str(n),slug=event["slug"]+"-spread-"+str(n),
                    clobTokenIds=[str(2*n),str(2*n+1)],conditionId=f"0x{n:064x}"))
    return event


def companion(event):
    child=deepcopy(event)
    child.update(id="7112",slug=event["slug"]+"-exact-margin",updatedAt=p.iso(T-7),
                 title=event["title"]+" - Exact Margin")
    child["markets"]=[dict(child["markets"][0],id="9000",slug=child["slug"]+"-away-1-5",
                     conditionId="0x"+"1"*64,clobTokenIds=["90000","90001"],outcomes=["Yes","No"],
                     question="Exact Margin: Away Club by 1-5",sportsMarketType="exact_margin")]
    return child


def proof(rows,sport="nba",prior=None):
    groups=poly.select(rows,sport,T*1000)
    return poly._snapshot(rows,groups,sport,T,len(json.dumps(rows)),prior)


def test_official_home_away_alias_matches_original_ids_and_order():
    event=primary("cfb")
    initial=proof([event],"cfb")
    assert initial and initial.ids==("7111",) and initial.games==("721",)
    # Array order is irrelevant, explicit team roles and outcomes are not.
    event["teams"].reverse()
    assert proof([event],"cfb",initial)
    event["markets"][0]["outcomes"].reverse()
    assert not proof([event],"cfb")


@pytest.mark.parametrize("field,value",[
    ("id",18),("ordering","home"),("ordering",None),("providerId",204),("league","nba"),
    ("league",None),("name","Hawks"),("alias","Away"),("alias",""),("alias","Home College")])
def test_wrong_or_ambiguous_alias_metadata_never_qualifies(field,value):
    event=primary("cfb")
    event["teams"][0][field]=value
    assert not proof([event],"cfb")


@pytest.mark.parametrize("field,value",[("id",30),("providerId",900),("name","Wildcats")])
def test_matching_alias_is_not_permission_to_replace_team(field,value):
    event=primary("cfb")
    before=proof([event],"cfb")
    event["teams"][0][field]=value
    assert before and not proof([event],"cfb",before)


def test_multi_page_liquidity_reranking_does_not_change_identity():
    event=primary(count=111)
    before=proof([event])
    groups=poly.select([event],"nba",T*1000)
    last=next(m for m in groups[0][1] if m["page"]==1)
    raw=next(m for m in event["markets"] if m["id"]==last["id"])
    raw.update(bestAsk=.51,bestBid=.49)
    event["markets"].reverse()
    groups=poly.select([event],"nba",T*1000)
    assert next(m for m in groups[0][1] if m["id"]==last["id"])["page"]==0
    assert before and proof([event],prior=before)


@pytest.mark.parametrize("case",["changed","missing","inactive","reversed","condition","parent","team"])
def test_hidden_page_still_requires_same_contract(case):
    event=primary(count=111)
    before=proof([event])
    raw=event["markets"][-1]
    if case=="changed":
        raw["clobTokenIds"][0]="500000"
    elif case=="missing":
        event["markets"].pop()
    elif case=="inactive":
        raw["acceptingOrders"]=False
    elif case=="reversed":
        raw["clobTokenIds"].reverse()
    elif case=="condition":
        raw["conditionId"]="0x"+"7"*64
    elif case=="parent":
        raw["slug"]="other-fixture-spread"
    else:
        event["teams"][0]["id"]=600
    assert before and not proof([event],prior=before)


def refresh(clock,mutate):
    event=primary(count=96)
    child=companion(event)
    saved=proof([child,event])
    assert saved and saved.ids==("7111","7112") and saved.games==("721",)
    clock.t+=35
    event.update(updatedAt=p.iso(T+34),score="20-22")
    child.update(updatedAt=p.iso(T+25),score="20-22")
    rows=mutate(event,child)
    calls=[]
    turn=poly._Turn("nba",{"nba":saved},True)
    turn.withdraw=lambda _:None
    with poly.listing_window(0,turn):
        games,after=poly._renew(turn,clock(),clock,p.responder(p.Reply(rows,clock()),calls))
    assert calls[0][1]["params"]["id"]==[7111,7112]
    assert after is None
    return games,turn.changes["nba"]


def test_repeated_companion_uses_earlier_receipt_and_preserves_all_pages(clock):
    games,renewal=refresh(clock,lambda event,child:[child,event])
    (game,markets),=games
    assert renewal and renewal.ids==("7111","7112") and renewal.games==("721",)
    assert game["id"]=="7111" and game["until"]==(T+25)*1000+poly.STATUS_MS
    assert len(markets)==97 and {m["page"] for m in markets}=={0,1}


@pytest.mark.parametrize("case",["ended","status","absent","primary","slug","title","clock","series",
        "fixture","wrong_kind","team","start","stale","token","outcome","score","condition","empty"])
def test_never_reconstruct_a_partial_or_changed_companion(clock,case):
    def changed(event,child):
        m=child["markets"][0]
        if case=="ended":
            child["ended"]=True
        elif case=="status":
            child["period"]="Final"
        elif case=="absent":
            return [event]
        elif case=="primary":
            return [child]
        elif case=="slug":
            child["slug"]=m["slug"]="nba-other-exact-margin"
        elif case=="title":
            child["title"]=event["title"]+" - Another Market"
        elif case=="clock":
            child["elapsed"]="00:03"
        elif case=="series":
            child["series"][0]["id"]="100"
        elif case=="fixture":
            child["gameId"]=500
        elif case=="wrong_kind":
            m["sportsMarketType"]="moneyline"
        elif case=="team":
            child["teams"][0]["providerId"]=599
        elif case=="start":
            child["startTime"]=m["gameStartTime"]=p.iso(T-505)
        elif case=="stale":
            child["updatedAt"]=p.iso(clock()-90)
        elif case=="token":
            m["clobTokenIds"][0]="800"
        elif case=="outcome":
            m["outcomes"].reverse()
        elif case=="score":
            child["score"]="24-23"
        elif case=="condition":
            m["conditionId"]="0x"+"d"*64
        elif case=="empty":
            child["markets"]=[]
        return [event,child]
    assert refresh(clock,changed)==([],None)



def test_missing_team_identity_keeps_ordinary_listing_out_of_group():
    event=primary()
    event.pop('teams')
    event['title']='New York vs. Boston'
    event['markets'][0].update(question=event['title'],outcomes=['New York','York'])
    # A substring is not proof of which team owns either outcome.
    assert poly.select([event],"nba",T*1000)
    assert proof([event]) is None


@pytest.mark.parametrize("conflict",["event","game",None])
def test_ordinary_listing_crosses_deadline_before_peer_packing(monkeypatch,conflict):
    from collections import OrderedDict
    from tests.test_desk_poly_group_0101 import Tape
    monkeypatch.setattr(poly,"_GAMES",OrderedDict())
    first,second=poly.SUPPORTED[:2]
    primary=Tape().receipt(0,T)
    peer=Tape().receipt(1,T)
    before=proof([primary],first)
    other=proof([peer],second)
    assert before and other
    turn=poly._Turn(first,{first:before,second:other},False)
    # A refresh came due after a books-only turn had been planned. The
    # ordinary response now names the peer's event or game. Contracts,
    # market IDs and tokens still differ so checking those cannot catch it.
    if conflict=="event":
        primary["id"]=peer["id"]
    if conflict=="game":
        primary["gameId"]=peer["gameId"]
        primary["markets"][0]["gameId"]=peer["gameId"]
    current=proof([primary],first)
    assert current
    turn.changes[first]=current
    dropped=[]
    turn.withdraw=lambda batch:dropped.extend(batch)
    home=poly.select([primary],first,T*1000)
    away=poly.select([peer],second,T*1000)
    poly._store((first,0),current.refreshed,(home,None))
    poly._store((second,0),other.refreshed,(away,None))
    if not conflict:
        joined,owners=poly._pack(turn,home,T*1000)
        assert len(joined)==2 and list(owners)==[second] and not dropped
        return
    with pytest.raises(ValueError,match="Overlapping"):
        poly._pack(turn,home,T*1000)
    assert set(dropped)=={first,second}
    assert not poly._GAMES and turn.changes=={first:None,second:None}
