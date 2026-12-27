"""Reproduce the 632-row slate with a slow but productive disk, no real waits."""
from types import SimpleNamespace
from copy import deepcopy

import pytest

from sports.new_sports import member_research as mr, store
from sports.tests.test_nhl_research_1213 import EVENT, OFFER
from sports.tests.test_nhl_window_1213 import NOW, game


@pytest.mark.parametrize("finished,wall,cpu,deadline,seconds,yes", [
    (98,17.01,2.1,42,60,True),
    (94,19.4,2.7,42,60,True),
    (93,19.4,2.7,42,60,False),
    (101,17.1,11,42,60,False),
    (101,17.1,2.1,17,60,False),
    (101,19.0,2.1,42,19,False),
    (101,23.0,2.1,42,60,False),
    (101,17.1,2.1,None,60,False),
])
def test_slow_middle_slate_keeps_sibling_and_cpu_reserves(tmp_path,monkeypatch,finished,wall,cpu,deadline,seconds,yes):
    player = dict(sport="nhl", id="nhl:nhl:300", team_id=14, name="Test Skater", observed_at=NOW)
    folder = tmp_path/"nhl"
    store.append(folder/"history.db", [game(player["id"], i) for i in range(4)])
    monkeypatch.setattr(mr.discover,"load",lambda *a:([dict(EVENT,observed_at=NOW)],[player]))
    monkeypatch.setenv("SPORTS_NHL_SHARED_PAGES_1226","1")
    rows = [dict(offer=dict(OFFER,player=player["name"],player_id="nhl:underdog:300",offer_id=str(n),
                            stat="shots_on_goal",scope="full_game",line=1.5)) for n in range(632)]
    for row in rows[282:]:
        row["forecast"] = {"original":True}
    saved = deepcopy(rows[282:])
    original = mr.identity.resolve
    clock = SimpleNamespace(ticks=0,t=0.,cpu=0.)
    def measure(*a,**kw):
        got = original(*a,**kw)
        clock.ticks += 1
        if clock.ticks == finished:
            clock.t,clock.cpu = wall,cpu
        return got
    monkeypatch.setattr(mr.identity,"resolve",measure)
    monkeypatch.setattr(mr,"time",SimpleNamespace(monotonic=lambda:clock.t))
    monkeypatch.setattr(mr,"process_time",lambda:clock.cpu)
    metrics = {}
    count = mr.attach(folder,"nhl",rows,NOW,5000000,seconds,metrics=metrics,form_deadline=deadline)
    assert count == (282 if yes else finished)
    assert metrics.get("nhl_finish_checked",0) == (282-finished if yes else 0)
    assert metrics.get("history_time_deferred",0) == 282-count
    assert metrics["meetings_deferred"] == 350 and rows[282:] == saved


def test_only_verified_period_skaters_extend_the_primary_read_hint(tmp_path,monkeypatch):
    folder = tmp_path/"nhl"
    players = [dict(sport="nhl",id=f"nhl:nhl:{1000+i}",name=f"Test Player {i}",team_id=14,
                    observed_at=NOW,role="D") for i in range(32)]
    players.append(dict(players[30],id="nhl:nhl:9999"))
    for path in (folder/"history.db",folder/"splits"/"history.db"):
        store.append(path,[game(p["id"],0) for p in players])
    monkeypatch.setattr(mr.discover,"load",lambda *a:([dict(EVENT,observed_at=NOW)],players))
    monkeypatch.setenv("SPORTS_NHL_SHARED_PAGES_1226","1")
    rows = [dict(offer=dict(OFFER,player=p["name"],player_id=f"nhl:underdog:{2000+i}",offer_id=str(i),
                            stat="shots_on_goal",scope="first_period",line=.5,role="D")) for i,p in enumerate(players[:-1])]
    # Full-game links often resolve the event alone. Reject a conflicting ID.
    rows[0]["link"] = {"event_id": EVENT["id"]}
    rows[1]["link"] = {"event_id": "nhl:nhl:99999999"}
    rows[31]["offer"]["opponent"] = "NYI"
    rows[31]["offer"]["teams"] = ["TB","NYI"]
    rows += [dict(offer=rows[0]["offer"],forecast={"original":True}) for i in range(600)]
    primed = {}
    class Reader:
        def prime_nhl(self,path,ids,*_):
            primed[path.parent.name] = list(dict.fromkeys(ids))
        def __call__(self,*args,**kwargs):
            return []
    metrics = {}
    mr._attach(folder,"nhl",rows,NOW,5000000,50,Reader(),metrics=metrics,form_deadline=1e12)
    for name in ("nhl","splits"):
        assert set(primed[name]) == {p["id"] for p in players[:30] if p != players[1]}
    # An ID used to order disk reads is never sufficient to attach a history.
    assert not any("research_log" in row or "identity" in row for row in rows)
    assert all("player_id" not in row.get("link", {}) for row in rows)
    assert metrics["nhl_period_hints"] == 29
