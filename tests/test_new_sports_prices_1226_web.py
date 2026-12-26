"""Member rendering, cache, action and stale offer guards for optional quotes."""
import copy
import time

import pytest

from offer_contracts import new_sports_prices as prices
import workspace_newsports as web
from tests.test_workspace_all_sports import env  # noqa: F401
from tests.test_workspace_newsports_1211 import API, SW, board, call, ns, wire  # noqa: F401


PP = prices.PP


def fixture(monkeypatch):
    monkeypatch.setenv(SW["nhl"], "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_PP_LADDERS", "1")
    now = int(time.time())
    seen, start = prices.iso(now-15), prices.iso(now+7200)
    primary = dict(event_id="nhl:prizepicks:A", player_id="nhl:prizepicks:123",
                   player="First Player", team="SJ", opponent="LA", teams=["LA","SJ"],
                   role="F", match="LA @ SJ", platform=PP, sport="nhl", offer_id="primary",
                   scope="full_game", stat="shots_on_goal", label="Shots On Goal", start=start,
                   revision="1"*64, observed_at=seen, variant="standard", line=2.5,
                   sides={"over":{"multiplier":None}, "under":{"multiplier":None}})
    other = dict(primary, offer_id="other", player="Other Player", player_id="nhl:prizepicks:234",
                 line=3.5, variant="demon", revision="2"*64, sides={"over":{"multiplier":None}})
    choices = [["goblin",1.5,3],["demon",3.5,1]]
    rid = prices.rid(primary)
    compact, lock = prices.pack(other), prices.iso(now+40)
    log = dict(event_id="nhl:nhl:one",player_id="nhl:nhl:2",stat=other["stat"],scope=other["scope"],
               games=[[f"nhl:nhl:{i}",prices.iso(now-i*86400),"LA",i+1] for i in range(1,6)])
    analysis = [prices.digest(["nhl",seen,compact,seen,lock,log]),seen,lock,log]
    extra = [compact,[prices.seal(other,choices),choices],analysis]
    block = dict(platform=PP,sport="nhl",seen=seen,main={rid:[prices.seal(primary,choices),choices]},other=[extra])
    row = dict(offer=primary,row_id=rid,quote=dict(fresh=True,observed_at=seen,evaluated_at=seen,
                                                 expires_at=prices.iso(now+200)),no_forecast="no_forecast")
    doc = dict(schema=web.SCHEMA,built_at=seen,sport="nhl",rows=[row],research_prices={PP:block},
               feeds={PP:{"state":"ok", "at":seen}})
    monkeypatch.setattr(web.remote, "call", lambda *a, **kw: (copy.deepcopy(doc), None))
    return doc, rid, prices.rid(other), now


def get(fx, rid):
    return call(fx, "GET", API + f"line?sport=nhl&book=prizepicks&id={rid}")


def test_exact_member_board_and_card_cannot_begraded_or_entered(ns,monkeypatch):
    doc, rid, other, now = fixture(monkeypatch)
    st, data = board(ns,"nhl")
    assert st == 200 and len(data["records"]) == 2
    primary, rec = data["records"]
    assert not primary.get("price_ladder_only") and primary["offer"]["offer_id"] == rid
    assert rec["price_ladder_only"] and rec["ladder_size"] == 2
    assert rec["market"]["line_type"] == "demon" and rec["offer"]["offer_id"] == other
    assert rec["research_only"] and rec["view_only"] and not rec["slip_ok"] and not rec.get("manual_track")
    assert rec["scout"]["grade"] is None and rec["scout"]["units"] == 0
    assert rec["offer"]["over"]["offered"] and not rec["offer"]["under"]["offered"]
    assert not primary["history"]["l10"] and rec["history"]["l10"]
    for key, expected in [(rid,0),(other,5)]:
        status, card = get(ns,key)
        assert status == 200 and len(card["history"]["series"]) == expected
        assert len(card["price_ladder"]) == 2 and card["forecast"] is None
        assert all(set(o) == {"platform","line_type","line","over","under","seen_at","expires_at"}
                   for o in card["price_ladder"])
        assert card["price_ladder"][0]["under"] and not card["price_ladder"][1]["under"]
        assert card["price_ladder"][0]["expires_at"] == prices.iso(now + (40 if key == other else 200))
    snap = web._SNAP["nhl"]
    assert len(snap["props"]) == 1 and (PP,other) not in next(iter(snap["props"].values()))
    monkeypatch.setattr(web,"snapshot",lambda *args:snap)
    assert not web.check_leg(None,wire(rec,"over"),"nhl",None)["ok"]


def test_expiry_and_rollback_remove_a_cached_card_and_its_choices(ns, monkeypatch):
    _, rid, other, now = fixture(monkeypatch)
    assert board(ns,"nhl")[0] == 200
    assert get(ns,other)[0] == 200 and get(ns,rid)[1]["price_ladder"]
    snap = web._SNAP["nhl"]
    state = web.price_state(snap,PP,other)
    monkeypatch.setenv("SCOUT_PP_LADDERS","0")
    assert web.price_state(snap,PP,other) != state
    assert get(ns,other)[0] == 404 and "price_ladder" not in get(ns,rid)[1]
    monkeypatch.setenv("SCOUT_PP_LADDERS","1")
    monkeypatch.setattr(web,"snapshot",lambda *args:snap)
    monkeypatch.setattr(web,"time",type("Clock",(),{"time":lambda: now+40}))
    assert get(ns,other)[0] == 404 and get(ns,rid)[0] == 200


@pytest.mark.parametrize("change",["player", "scope", "bad_link", "timestamp", "feed","id","tamper"])
def test_corrupt_or_cross_market_metadata_never_replaces_primary(ns,monkeypatch,change):
    doc, rid, _, now = fixture(monkeypatch)
    block = doc["research_prices"][PP]
    entry = block["other"][0]
    if change=="player":
        entry[0][1] = "nhl:prizepicks:123"
    elif change=="scope":
        entry[0][prices.OFFER.index("scope")] = "first_period"
    elif change=="bad_link":
        entry[2][3]["player_id"] = "cfb:espn:987"
    elif change=="timestamp":
        block["seen"] = prices.iso(now+1)
    elif change=="feed":
        doc["feeds"][PP]["state"]="failed"
    elif change=="id":
        entry[0][prices.OFFER.index("offer_id")] = "primary"
    else:
        entry[1][1][0][1]=999
    st, data = board(ns,"nhl")
    assert st == 200 and len(data["records"]) == 1
    assert data["records"][0]["offer"]["offer_id"] == rid
