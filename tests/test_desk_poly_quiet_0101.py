"""Unconfirmed or quiet sports have bounded, reversible admission, never stale prices."""
import collections

import pytest

import workspace_desk_poly as poly
from tests.test_desk_live_budget_0101 import KEY, T, Traffic, clock, peak  # noqa: F401
from tests.test_desk_poly_pressure_0101 import reader
from tests.test_desk_poly_group_0101 import Tape


@pytest.mark.parametrize("active_count,grouped",[(1,False),(3,False),(5,True),(8,True)])
def test_proven_inactive_leagues_give_back_only_a_bounded_share(clock,active_count,grouped):
    active=poly.SUPPORTED[:active_count]
    history={s:[] for s in poly.SUPPORTED}
    if grouped:
        class Many(Tape):
            def listing(self,s,t):
                history[s].append(t)
                return super().listing(s,t) if s in active else []
        tape=Many()
        gamma,books=tape.gamma,tape.books
    else:
        tape=Traffic(clock)
        live_listing=tape.listing

        def by_sport(s,offset):
            history[s].append(clock())
            return live_listing(s,offset) if s in active else []

        tape.listing=by_sport
        gamma,books=tape.sends["gamma"],tape.sends["books"]
    source=reader(tape,clock)
    retry,until,shown=collections.Counter(),collections.Counter(),collections.Counter()
    for second in range(3600):
        clock.t=T+second
        for s in poly.SUPPORTED:
            if second>=retry[s]:
                answer=source.read((s,0,0))
                assert answer["state"]!="failed"
                if s not in active:
                    assert not answer["games"]
                retry[s]=max(second+1,(answer["retry"]+999)//1000-T)
                until[s]=max((m["until"] for g in answer["games"] for m in g["markets"]),default=0)
            shown[s]+=int(until[s]>clock()*1000)
    assert peak(gamma,3600)<=210 and peak(gamma+books,60)<=40
    assert len(poly._GAMES)<=12 and len(source.recent)<=16
    assert min(shown[s] for s in active)>=.85*3600
    assert min(map(len,history.values()))>=6
    assert max(max(b-a for a,b in zip(times,times[1:])) for times in history.values())<=720


@pytest.mark.parametrize("mode", ("empty","final","missing-id","closed","bad-clock","timeout","unknown-tag","stale"))
def test_only_a_real_empty_listing_donates_capacity(clock,mode):
    tape=Traffic(clock)
    live_listing=tape.listing

    def response(sport,offset):
        if mode=="empty":
            return []
        if mode=="timeout":
            raise TimeoutError()
        rows=live_listing(sport,offset)
        rows[0].update({"final":{"ended":True},"missing-id":{"id":""},
            "closed":{"closed":True},"bad-clock":{"updatedAt":"future"},
            "unknown-tag":{"tags":[]},"stale":{"updatedAt":"2020-12-01T00:00:00Z"}}[mode])
        return rows

    tape.listing=response
    source=reader(tape,clock)
    assert not source.read(KEY)["games"]
    assert ("nba" in source.schedule.empty)==(mode=="empty")
    clock.t=T+42
    tape.listing=live_listing
    assert source.read(KEY)["games"]
    assert "nba" not in source.schedule.empty


def test_empty_league_rejoins_when_games_start(clock):
    tape=Traffic(clock)
    start=T+240
    live_listing=tape.listing
    tape.listing=lambda s,o: [] if s=="nba" and clock()<start else live_listing(s,o)
    source=reader(tape,clock)
    returned=False
    for second in range(640):
        clock.t=T+second
        for s in poly.SUPPORTED[:6]:
            ans=source.read((s,0,0))
            if s=="nba" and ans["games"]:
                assert clock()>=start
                assert "nba" not in source.schedule.empty
                returned=True
    assert returned



class FirstPage(Tape):
    """A primary listing with exactly six games and another possible page."""
    def listing(self,sport,t):
        index=poly.SUPPORTED.index(sport)
        return [self.receipt(index+100*j,t) for j in range(6 if index==0 else 1)]

    def receipt(self,index,t):
        row=super().receipt(index%100,t)
        if index>=100:
            row.update(id=str(1000+index),gameId=5000+index,slug="fixture-"+str(index))
            row["markets"][0].update(id=str(2000+index),gameId=row["gameId"],slug=row["slug"],
                conditionId=f"0x{index+1:064x}",clobTokenIds=[str(2*index+1),str(2*index+2)])
        return row


@pytest.mark.parametrize("focus",["nba","nfl"])
@pytest.mark.parametrize("withdraw",[False,True])
def test_status_renewal_preserves_only_original_verified_cursor(clock,focus,withdraw):
    tape=FirstPage()
    source=reader(tape,clock)
    for second in (0,32):
        for i,s in enumerate(poly.SUPPORTED[:6]):
            clock.t=T+second+3*i
            row=source.read((s,0,0))
            assert row["after"]==(6 if s=="nba" else None)
    clock.t=T+57
    if withdraw:
        tape.modify=lambda events:[g for g in events if g["id"]!="1300"]
    source.read((focus,0,0))
    assert len(tape.renewals)==1
    row=source.read(KEY)
    if withdraw:
        assert not row["games"] and row["after"] is None
    else:
        assert len(row["games"])==6 and row["after"]==6
        assert {r["id"] for r in row["games"]}=={str(i) for i in range(1000,1600,100)}
    assert source.read(("nfl",0,0))["after"] is None
    source.read(("nba",6,0))
    assert "nba" not in source.schedule.groups


def test_cross_batch_uncertainty_reopens_primary_discovery(clock):
    tape=Traffic(clock)
    source=reader(tape,clock)
    tape.empty=True
    assert not source.read(KEY)["games"] and "nba" in source.schedule.empty
    clock.t=T+36
    tape.empty=False
    source.read(("nba",0,1))
    assert "nba" not in source.schedule.empty
    clock.t+=2
    assert source.read(KEY)["games"][0]["markets"]
