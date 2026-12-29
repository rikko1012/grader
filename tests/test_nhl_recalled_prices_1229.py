"""Prior games on PP full-game ladders are conditional, never a roster or a bet."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as px
import workspace_newsports as web
import workspace_nhl_return as recent

PP, UD, NOW = px.PP, px.UD, 1798521720
SOG = "shots_on_goal"


def sample(stat="points"):
    seen = {PP: px.iso(NOW-33), UD: px.iso(NOW-121)}
    feeds = {k: dict(state="ok", at=t) for k, t in seen.items()}
    def row(app, market, label):
        pp = app == PP
        pid = "272111" if pp else "5cd55d41-b6a1-4f0b-bca0-242a06378fff"
        o = dict(sport="nhl", player="Test Forward", platform=app, player_id=f"nhl:{app}:{pid}",
                 event_id=f"nhl:{app}:1234", team="TB", team_name="Lightning" if pp else "Tampa Bay Lightning",
                 teams=["NSH", "TB"], opponent="NSH", opponent_name="Nashville Predators", match="NSH @ TB",
                 role="F" if pp else "C", stat=market, scope="full_game", label=label, observed_at=seen[app],
                 offer_id=app+market, revision="1"*64, variant="standard", line=1.5, start=px.iso(NOW+5000),
                 sides={"over":{"multiplier":None}, "under":{"multiplier":None}})
        games = [[f"nhl:nhl:{2026020600-i}",px.iso(NOW-i*86400),12,i%3-(market=="plus_minus")]
                 for i in range(1,21)]
        log = dict(scope=o["scope"], stat=market, player_id="nhl:nhl:8480001",
                   event_id="nhl:nhl:2026020628", games=games, prior_only=True)
        return dict(offer=o, row_id=px.rid(o), no_forecast="no_forecast", link={"event_id":log["event_id"]},
                    research_log=log, quote=dict(observed_at=seen[app], evaluated_at=px.iso(NOW-1), fresh=True,
                                                 expires_at=px.iso(NOW+(220 if pp else 90))))
    names = {"points": ("Points", "Points"), "goals": ("Goals", "Anytime Goalscorer"),
             "plus_minus": ("Plus/Minus", "Plus Minus")}
    rows = [row(PP, SOG, "Shots On Goal"), row(UD, SOG, "Shots on Goal"), row(UD, stat, names[stat][1])]
    target = dict(rows[0]["offer"], label=names[stat][0], stat=stat, offer_id="price", revision="2"*64,
                  variant="demon", line=.5, sides={"over":{"multiplier":None}})
    options = [["demon",.5,1],["demon",1.5,1]]
    data = [px.pack(target),[px.seal(target, options),options],None]
    block = dict(platform=PP,sport="nhl",seen=seen[PP],main={},other=[data])
    doc = dict(schema=web.SCHEMA,sport="nhl",analysis_at=px.iso(NOW-65),built_at=px.iso(NOW-12),
               rows=rows, feeds=feeds, counts={"nhl_recent_form":3}, research_prices={PP:block})
    return doc, target


def from_doc(doc):
    index = {(r["offer"]["platform"],r["row_id"]): {"row":r} for r in doc["rows"]}
    sources = recent.prepare(doc,index,NOW)
    block = doc["research_prices"][PP]
    bare, _ = px.extra("nhl", block["seen"], block["other"][0], NOW)
    return bare, sources


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    for key in ("SCOUT_RESEARCH_1220","SCOUT_PP_LADDERS","SCOUT_NHL_RETURN_FORM_1229"):
        monkeypatch.setenv(key,"1")


@pytest.mark.parametrize("stat",["goals","points","plus_minus"])
def test_actual_board_and_pinned_card_only_lose_history_at_first_expiry(monkeypatch,stat):
    doc, offer = sample(stat)
    clock = SimpleNamespace(time=lambda:NOW)
    monkeypatch.setattr(web,"time",clock)
    monkeypatch.setattr(web,"_SNAP",{})
    monkeypatch.setattr(web.remote,"call",lambda *_a,**_k:(deepcopy(doc),"abc"))
    monkeypatch.setattr(web,"_swap_shared",lambda *_:None)
    key = PP, px.rid(offer)
    monkeypatch.setenv("SCOUT_NHL_RETURN_FORM_1229","0")
    assert web._build(None,"nhl")[0] == 200
    baseline = web._SNAP["nhl"]["index"][key]["rec"]
    assert not baseline["history"]["l10"]
    monkeypatch.setenv("SCOUT_NHL_RETURN_FORM_1229","1")
    assert web._build(None,"nhl")[0] == 200
    snap = web._SNAP["nhl"]
    assert len(snap["index"]) == 4
    r = snap["index"][key]["rec"]
    assert r["history"]["l10"]["n"] == 10 and r["history"]["prior_only"]
    assert r["history_until"] == snap["history_until"] == NOW+90
    assert r["view_only"] and r["research_only"] and not r["slip_ok"]
    assert r["scout"]["units"] == 0 and not r["scout"]["grade"] and "point_estimate" not in r
    for field in ("offer","player","event","market","key"):
        assert r[field] == baseline[field]
    assert "link" not in snap["index"][key]["row"]
    state = web.price_state(snap,*key)
    code, card = web.line_doc(None,"nhl",*key,snap=snap)
    assert code == 200 and card["record"]["history"] == r["history"]
    assert len(card["history"]["series"]) == 20 and not card["forecast"]
    clock.time = lambda:NOW+90
    assert web.price_state(snap,*key) != state
    code, past = web.line_doc(None,"nhl",*key,snap=snap)
    assert code == 200 and not (past["history"] or {}).get("series") and past["price_ladder"] == card["price_ladder"]
    next_snap = web._retire_periods(None)
    assert next_snap["index"][key]["rec"] == baseline
    assert next_snap["coverage"]["with_history"] == snap["coverage"]["with_history"]-1


@pytest.mark.parametrize("change",[
    lambda d,p,u,x:d["feeds"][UD].update(state="stale"),
    lambda d,p,u,x:d["feeds"][PP].update(at=px.iso(NOW)),
    lambda d,p,u,x:d.update(analysis_at=px.iso(NOW-px.ANALYSIS_LIFE)),
    lambda d,p,u,x:d["counts"].update(nhl_recent_form=5000),
    lambda d,p,u,x:d["rows"].pop(1),
    lambda d,p,u,x:d["rows"].append(dict(x,row_id="duplicate")),
    lambda d,p,u,x:p["offer"].update(player_id="nhl:prizepicks:300"),
    lambda d,p,u,x:p["offer"].update(team_name="Other"),
    lambda d,p,u,x:u["offer"].update(role="G"),
    lambda d,p,u,x:u["research_log"]["games"][0].__setitem__(3,5),
    lambda d,p,u,x:x["offer"].update(event_id="nhl:underdog:1235"),
    lambda d,p,u,x:x["offer"].update(opponent="DAL"),
    lambda d,p,u,x:x["offer"].update(start=px.iso(NOW+99)),
    lambda d,p,u,x:x["offer"].update(label="First goal"),
    lambda d,p,u,x:x["offer"].update(variant="goblin"),
    lambda d,p,u,x:x.update(forecast={}),
    lambda d,p,u,x:x["quote"].update(fresh=False),
    lambda d,p,u,x:x["quote"].update(evaluated_at=px.iso(NOW-2)),
    lambda d,p,u,x:x["quote"].update(expires_at=px.iso(NOW)),
    lambda d,p,u,x:x["research_log"].update(player_id="nhl:nhl:8480002"),
    lambda d,p,u,x:x["research_log"].update(prior_only=1),
    lambda d,p,u,x:x["research_log"].update(stat="goals"),
    lambda d,p,u,x:x["research_log"].update(scope="first_period"),
    lambda d,p,u,x:x["research_log"]["games"].pop(),
    lambda d,p,u,x:x["research_log"]["games"][0].__setitem__(0,"nhl:nhl:2026020598"),
    lambda d,p,u,x:x["research_log"]["games"][0].__setitem__(1,px.iso(NOW)),
    lambda d,p,u,x:x["research_log"]["games"][0].__setitem__(2,19),
    *[lambda d,p,u,x,v=v:x["research_log"]["games"][0].__setitem__(3,v) for v in [None,True,-1,.5,float("inf")]],
])
def test_incomplete_or_inconsistent_proof_keeps_price_only(change):
    doc, _ = sample()
    change(doc,*doc["rows"])
    bare, sources = from_doc(doc)
    assert recent.attach(bare,sources,doc["feeds"],NOW) is bare


@pytest.mark.parametrize("field,value",[("scope","first_period"),("player_id","nhl:prizepicks:777"),
                                        ("label","First Goalscorer"),("variant","standard"),("role","C")])
def test_other_identity_or_market_is_never_inferred(field,value):
    doc, _ = sample()
    bare,sources = from_doc(doc)
    assert sources
    bare["offer"][field] = value
    assert recent.attach(bare,sources,doc["feeds"],NOW) is bare


def test_existing_proof_wins_and_analysis_clock_never_rolls():
    doc, _ = sample()
    doc["analysis_at"] = px.iso(NOW-179)
    bare,sources = from_doc(doc)
    old = dict(bare,research_log={"other":"proof"})
    assert recent.attach(old,sources,doc["feeds"],NOW) is old
    assert recent.attach(bare,sources,doc["feeds"],NOW)["period_until"] == NOW+1
    assert recent.attach(bare,sources,doc["feeds"],NOW+1) is bare
