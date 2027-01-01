"""Offline, fixed identities with independent league, event and book clocks."""
from collections import Counter
from contextlib import nullcontext

import pytest

import workspace_desk_poly as poly
from tests import test_desk_live_0101 as p
from tests.test_desk_live_budget_0101 import KEY, T, clock, peak  # noqa: F401
from tests.test_desk_poly_pressure_0101 import reader


class Tape:
    def __init__(self):
        self.full=Counter()
        self.gamma=[]
        self.books=[]
        self.renewals=[]
        self.modify=lambda rows:rows
        self.change_quotes=lambda rows:rows

    def receipt(self,i,t):
        sport=poly.SUPPORTED[i]
        teams=[{"id":str(500+2*i+j),"name":name+sport} for j,name in enumerate(("Away","Home"))]
        names=[team["name"] for team in teams]
        event=p.event(sport,id=str(1000+i),gameId=5000+i,slug="match-"+sport,
                      startTime=p.iso(T-600),updatedAt=p.iso(t-1),title=" vs ".join(names),teams=teams)
        m,=event["markets"]
        m.update(id=str(2000+i),gameId=event["gameId"],gameStartTime=event["startTime"],
                 slug=event["slug"],conditionId=f"0x{i+1:064x}",clobTokenIds=[str(2*i+1),str(2*i+2)],
                 outcomes=names,question=event["title"])
        return event

    def listing(self,sport,t):
        return [self.receipt(poly.SUPPORTED.index(sport),t)]

    def poly(self,sport,*,offset,page,now):
        def send(url,**kwargs):
            assert kwargs["allow_redirects"] is False
            if url==poly._EVENTS:
                self.gamma.append(now())
                params=kwargs["params"]
                if "id" in params:
                    ids=params["id"]
                    assert len(ids)==len(set(ids))==params["limit"]<=12
                    assert all(type(x) is int for x in ids) and params["offset"]==0
                    assert params["start_date_max"]==p.iso(now()-now()%30)
                    assert not {"live","closed","tag_id","series_id"}.intersection(params)
                    self.renewals.append(ids)
                    rows=self.modify([self.receipt(eid-1000,now()) for eid in reversed(ids)])
                else:
                    self.full[sport]+=1
                    rows=self.listing(sport,now())
            else:
                assert url==poly._BOOKS
                self.books.append(now())
                tokens=[item["token_id"] for item in kwargs["json"]]
                assert 0<len(set(tokens))==len(tokens)<=2*poly.MAX_MARKETS
                rows=[]
                for token in reversed(tokens):
                    row=p.book(token,int(now()*1000)-100,.51,.49,5)
                    row["market"]=f"0x{(int(token)+1)//2:064x}"
                    rows.append(row)
                rows=self.change_quotes(rows)
            return nullcontext(p.Reply(rows,now()))
        return poly.fetch(sport,offset=offset,page=page,now=now,get=send,post=send)


def simulation(clock,n,duration,tape=None):
    tape=tape or Tape()
    source=reader(tape,clock)
    selected=poly.SUPPORTED[:n]
    retry,until=Counter(),Counter()
    seconds={s:[0]*(duration//600) for s in selected}
    for second in range(duration):
        clock.t=T+second
        for i,s in enumerate(selected):
            if second>=retry[s]:
                row=source.read((s,0,0))
                assert row["state"]!="failed"
                retry[s]=max(second+1,(row["retry"]+999)//1000-T)
                until[s]=0
                for game in row["games"]:
                    assert game["id"]==str(1000+i)
                    assert clock()*1000<game["until"]<=game["stamp"]+poly.STATUS_MS
                    for q in game["markets"]:
                        assert q["sides"][0]["label"]=="Away"+s
                        assert clock()*1000<q["until"]<=min(game["until"],q["seen"]+poly.PRICE_MS)
                        until[s]=max(until[s],q["until"])
            seconds[s][second//600]+=int(clock()*1000<until[s])
    blocks=[sum(b)/(n*600) for b in zip(*seconds.values())]
    print(n,"leagues",len(tape.gamma),"Gamma",len(tape.renewals),"batches",len(tape.books),
          "books",min(tape.full.values()),max(tape.full.values()),"discoveries per league",
          "visible % by 10 min",[round(100*b,2) for b in blocks],
          "min sport",round(100*min(sum(bucket) for bucket in seconds.values())/duration,2),
          "peak",peak(tape.gamma,3600),peak(tape.gamma+tape.books,60))
    assert len(poly._GAMES)<=12 and len(source.recent)<=16
    assert peak(tape.gamma,3600)<=210 and peak(tape.gamma+tape.books,60)<=40
    assert min(b-a for a,b in zip(tape.gamma,tape.gamma[1:]))>=2
    assert set(tape.full)==set(selected)
    return tape,seconds,blocks


@pytest.mark.parametrize("n",range(6,15))
def test_saturated_market(clock,n):
    tape,seconds,blocks=simulation(clock,n,7200 if n==14 else 1200)
    assert tape.renewals
    assert min(blocks)>.8
    assert max(tape.full.values())-min(tape.full.values())<=1
    assert all(min(b)>0 for b in seconds.values())


def test_same_tape_without_id_grouping_is_the_original_rotation(clock,monkeypatch):
    monkeypatch.setattr(poly,"_groups",lambda known:{})
    tape,seconds,blocks=simulation(clock,14,7200)
    assert not tape.renewals and set(tape.full.values())=={30}
    assert min(blocks)>.30 and max(blocks)<.40


def test_mixed_pool_never_packs_an_ambiguous_identity(clock):
    class Mixed(Tape):
        def receipt(self,i,t):
            event=super().receipt(i,t)
            if i>=8:
                event["teams"][1]["name"]=event["teams"][0]["name"]
            return event
    tape,seconds,blocks=simulation(clock,14,1800,Mixed())
    assert tape.renewals and max(max(ids) for ids in tape.renewals)<1008
    assert all(min(b)>0 for b in seconds.values())
    assert min(blocks)>.5


def test_five_active_leagues_keep_fast_discovery_until_another_joins(clock):
    tape=Tape()
    source=reader(tape,clock)
    for second in (0,20,40):
        for i,s in enumerate(poly.SUPPORTED[:5]):
            clock.t=T+second+3*i
            source.read((s,0,0))
    assert not tape.renewals and not source.schedule.groups
    clock.t=T+55
    assert source.read(("wnba",0,0))["games"]
    assert len(source.schedule.groups)==6
    clock.t=T+58
    assert source.read(KEY)["games"][0]["markets"]
    assert len(tape.renewals)==1 and len(tape.renewals[0])==6


def test_more_than_one_page_of_combined_markets_never_expands_books_limit(clock):
    class Deeper(Tape):
        def receipt(self,i,t):
            event=super().receipt(i,t)
            winner,=event["markets"]
            for j in range(17):
                m=100+17*i+j
                event["markets"].append(dict(winner,id=str(3000+m),sportsMarketType="spreads",
                    conditionId=f"0x{m+1:064x}",clobTokenIds=[str(2*m+1),str(2*m+2)]))
            return event
    tape=Deeper()
    source=reader(tape,clock)
    for second in (0,32,60,80):
        for i,s in enumerate(poly.SUPPORTED[:6]):
            clock.t=T+second+3*i
            games=source.read((s,0,0))["games"]
            assert games and len(games[0]["markets"])==18
    assert tape.renewals and peak(tape.gamma+tape.books,60)<=40


def test_partial_multi_event_sport_is_withdrawn_and_cannot_leak_into_peer(clock):
    class Double(Tape):
        def listing(self,sport,t):
            i=poly.SUPPORTED.index(sport)
            return [self.receipt(i,t),self.receipt(i+100,t)]

        def receipt(self,i,t):
            row=super().receipt(i%100,t)
            if i>=100:
                row.update(id=str(1000+i),gameId=5000+i,slug=row["slug"]+"-2")
                row["markets"][0].update(id=str(2000+i),gameId=5000+i,slug=row["slug"],
                        conditionId=f"0x{i+1:064x}",clobTokenIds=[str(2*i+1),str(2*i+2)])
            return row
    tape=Double()
    source=reader(tape,clock)
    for second in (0,32):
        for i,s in enumerate(poly.SUPPORTED[:6]):
            clock.t=T+second+3*i
            assert len(source.read((s,0,0))["games"])==2
    clock.t=T+53
    tape.modify=lambda rows:[row for row in rows if row["id"]!="1101"]
    assert {g["id"] for g in source.read(KEY)["games"]}=={"1000","1100"}
    assert len(tape.renewals[-1])==12
    assert not source.read(("nfl",0,0))["games"]


def ready(clock):
    tape=Tape()
    source=reader(tape,clock)
    for second in (0,32):
        for i,s in enumerate(poly.SUPPORTED[:6]):
            clock.t=T+second+3*i
            row=source.read((s,0,0))
            assert row["games"][0]["markets"]
    assert len(tape.gamma)==6 and not tape.renewals
    clock.t=T+53
    assert source.recent[KEY]["games"][0]["markets"][0]["until"]>clock()*1000
    return tape,source


def test_rotate_discovery_and_drop_idle_leagues(clock):
    tape,source=ready(clock)
    row=source.read(KEY)
    assert len(tape.renewals)==1 and len(tape.renewals[0])==6
    assert row["games"][0]["stamp"]==(T+52)*1000
    assert len(source.recent)==6
    for i,s in enumerate(poly.SUPPORTED[:6]):
        single=source.read((s,0,0))
        assert single["games"][0]["id"]==str(1000+i)
        assert single["games"][0]["markets"][0]["seen"]==(T+53)*1000-100
    for second in (68,84,104):
        clock.t=T+second
        source.read(KEY)
    assert not source.schedule.groups and len(tape.renewals)==1
    assert tape.full["nba"]==2
    # A tab returning after the others have left can use its remaining
    # authorized time but cannot re-open a mixed turn without active demand.
    clock.t=T+143
    assert source.read(("wnba",0,0))["games"][0]["markets"]
    assert len(tape.renewals)==1 and tape.full["wnba"]==2


@pytest.mark.parametrize("case",["withdraw","game","slug","start","teams","labels","league",
        "ambiguous","series","score","regress","future","old","scheduled","terminal","closed",
        "expired","condition","incomplete","token","duplicate","markets","size","outside","empty","old_start"])
def test_reject_conflicting_or_empty_updates_before_reissuing_prices(clock,case):
    tape,source=ready(clock)
    def changed(rows):
        target=next(row for row in rows if row["id"]=="1000")
        other=next(row for row in rows if row["id"]=="1001")
        market,=target["markets"]
        if case=="withdraw":
            rows.remove(target)
        elif case=="game":
            target["gameId"]=market["gameId"]=7000
        elif case=="slug":
            target["slug"]=market["slug"]="nba-other"
        elif case=="start":
            target["startTime"]=market["gameStartTime"]=p.iso(T-601)
        elif case=="teams":
            target["teams"][0]["id"]="9000"
        elif case=="labels":
            market["outcomes"].reverse()
        elif case=="league":
            target["tags"]=other["tags"]
        elif case=="ambiguous":
            target["tags"].append({"id":poly.TAGS["nfl"]})
        elif case=="series":
            target["series"]=[{"id":"10311"}]
        elif case=="score":
            target.update(updatedAt=p.iso(T-1),score="75-73")
        elif case=="regress":
            target["updatedAt"]=p.iso(T-10)
        elif case=="future":
            target["updatedAt"]=p.iso(clock()+4)
        elif case=="old":
            target["updatedAt"]=p.iso(clock()-90)
        elif case=="scheduled":
            target["startTime"]=market["gameStartTime"]=p.iso(clock()+1)
        elif case=="old_start":
            target["startTime"]=market["gameStartTime"]=p.iso(clock()-12*3600)
        elif case=="terminal":
            target["ended"]=True
        elif case=="closed":
            market["closed"]=True
        elif case=="expired":
            market["expiration"]=p.iso(clock())
        elif case=="condition":
            market["conditionId"]="0x"+"f"*64
        elif case=="incomplete":
            target["markets"]=[]
        elif case=="token":
            market["clobTokenIds"][0]=other["markets"][0]["clobTokenIds"][0]
        elif case=="duplicate":
            rows[rows.index(other)]=target
        elif case=="markets":
            market["id"]=other["markets"][0]["id"]
        elif case=="size":
            return b" "*((6<<20)+1)
        elif case=="outside":
            target["id"]="9999"
        elif case=="empty":
            return []
        return rows
    tape.modify=changed
    row=source.read(KEY)
    assert len(tape.renewals)==1 and not row["games"]
    assert "nba" not in source.schedule.known
    assert not source.read(KEY)["games"]
    peer=source.read(("nfl",0,0))
    if case in ("token","duplicate","markets","size","outside","empty"):
        assert not peer["games"] and not source.schedule.known
    else:
        assert peer["games"][0]["markets"][0]["sides"][0]["label"]=="Awaynfl"


@pytest.mark.parametrize("case",["empty","old","duplicate","condition","missing"])
def test_book_proof_never_inferred_from_gamma_or_previous_quotes(clock,case):
    tape,source=ready(clock)
    def changed(rows):
        one=next(q for q in rows if q["asset_id"]=="1")
        if case=="empty":
            return []
        if case=="old":
            one["timestamp"]=str(int(clock()*1000)-poly.PRICE_MS)
        if case=="duplicate":
            rows.append(one)
        if case=="condition":
            one["market"]="0x"+"a"*64
        if case=="missing":
            rows.remove(one)
        return rows
    tape.change_quotes=changed
    row=source.read(KEY)
    assert row["games"][0]["stamp"]==(T+52)*1000 and not row["games"][0]["markets"]
    peer=source.read(("nfl",0,0))
    assert bool(peer["games"][0]["markets"])==(case!="empty")


def test_repeated_score_never_refreshes_expiry(clock):
    tape,source=ready(clock)
    def changed(rows):
        for row in rows:
            if row["id"]=="1000":
                row.update(updatedAt=p.iso(T-1))
        return rows
    tape.modify=changed
    row=source.read(KEY)
    assert row["games"][0]["until"]==(T+89)*1000
    clock.t=T+74
    assert source.read(KEY)["games"][0]["markets"][0]["until"]==(T+89)*1000
    clock.t=T+89
    assert not source.read(KEY)["games"]
