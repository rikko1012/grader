"""Current two-sided BetRivers evidence on exact NFL inventory, never funded."""
import copy
import json

import pytest

import grade_every as g
import nfl_listing_prices as exact
import supplemental_books as sb
import workspace_listings as wl
import workspace_ready as wr
from tests.test_comparison_prices_1221 import seed, T, K


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_ONE_ANSWER", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_PRICE_COMPARISON", "1")
    monkeypatch.setenv("SCOUT_SUPPLEMENTAL_BOOKS", "1")
    monkeypatch.setenv("SCOUT_ALL_PROPS", "1")
    monkeypatch.setenv("SCOUT_NFL_LISTING_PRICES", "1")
    monkeypatch.setenv("SCOUT_BOOK_BETRIVERS", "1")
    monkeypatch.setattr(sb, "_PANEL", {})
    monkeypatch.setattr(sb, "_NEXT", {})
    monkeypatch.setattr(wl, "LIVE", {})
    monkeypatch.setattr(g, "_OUT", {})
    monkeypatch.setattr(g, "_CARDS", type(g._CARDS)())
    monkeypatch.setattr(g.time, "time", lambda: T)


def data():
    _, _, anchor = seed("nfl")
    anchor["scout"] = {}
    rec = copy.deepcopy(anchor)
    rec.update(research_only=True, inventory_only=True, inventory_until=T+800, slip_ok=False, view_only=False,
               market=dict(stat="longest_reception", stat_label="Longest Rec", line_type="standard",
                           period="full_game", period_label="Full game"),
               point_estimate=dict(projection=20., n=14, model="history-p1"),
               history=dict(avg=20., l20={"n":14, "over":7, "under":7}),
               scout={"hold":{"short":"Research"}, "read_rev":"line-only", "validation":{"kind":"no_forecast"}})
    rec["offer"].update(offer_id="i-a", line=18.5, revision_kind="exact")
    rec["key"]="nfl|longest_reception|18.5"
    q = dict(sport="nfl", book="betrivers", kind="decimal", player=rec["player"]["name"], team="BUF",
             teams=["BUF", "KC"], start=K, stat="longest_reception", period="full_game", source_id="br.1",
             line=18.5, over=1.6, under=2.25, seen=T-10, expires=T+200)
    return anchor, rec, q


def publish(*qs, stamp=T):
    sb._PANEL["nfl"] = sb._rows("nfl", stamp, qs)


def body(*rows):
    return json.dumps({"sport":"nfl","records":rows},separators=(",", ":")).encode()


def show(raw):
    return json.loads(g.board_body("nfl",raw,wait=True))["records"]


def card(raw):
    return json.loads(g.card_body("nfl","underdog","i-a",raw))["record"]


@pytest.mark.parametrize("units",["0","1"])
def test_raw_exact_once_and_deadline(monkeypatch,units):
    monkeypatch.setenv("SCOUT_UNITS_ALL",units)
    a,r,q=data()
    alt=copy.deepcopy(r)
    alt["offer"].update(platform="prizepicks",offer_id="i-b")
    raw=body(a,r,alt)
    c=json.dumps({"record":r}).encode()
    before=show(raw)[1]
    assert before["scout"]["ap"]=="form"
    publish(q)
    x,y=show(raw)[1:]
    sx=x["scout"]
    assert sx["listing_price"]=="betrivers" and sx["ap"]=="books" and sx["p_side"]!=before["scout"]["p_side"]
    assert sx["p_side"]==y["scout"]["p_side"]==card(c)["scout"]["p_side"]
    for z in (x, y, card(c),g.member_row("nfl",r)):
        s=z["scout"]
        assert z["research_only"] and not z["slip_ok"]
        assert s["units"]==s["units_model"]==0 and s["no_stake"]=="unmatched_forecast"
        assert s["donor_until"]==T+200
    assert g.shown_row("nfl","underdog","i-a")[1]==sx["p_side"]
    assert g.mark("nfl")
    assert g.cache_limits("nfl",g._OUT["nfl",None]["body"])[1]==T+200
    monkeypatch.setattr(g.time,"time",lambda:T+200)
    assert not g.mark("nfl")
    assert not g.shown_row("nfl","underdog","i-a")
    assert card(c)["scout"]["ap"]=="form"
    assert show(raw)[1]["scout"]["ap"]=="form"


@pytest.mark.parametrize("patch",[
    dict(book="unibet_au"),dict(under=None),dict(over=None),dict(over=1.1,under=1.1),dict(sport="nba"),
    dict(period="q1"),dict(line=19.5),dict(stat="longest_rush"),dict(player="Wrong Player"),dict(team="KC"),
    dict(teams=["DAL","KC"]),dict(start=K-1),dict(seen=T+1),dict(expires=T),dict(seen=T-1201),
    dict(over=float("nan")),dict(under=float("inf")),dict(suspended=True),dict(status="closed"),dict(live=True),
    dict(kind="ask"),dict(source_id=""),dict(promo=True),dict(line=18),dict(stale=True)])
def test_wrong_source(patch):
    a,r,q=data()
    publish(dict(q,**patch))
    assert show(body(a,r))[1]["scout"].get("listing_price") is None


@pytest.mark.parametrize("field,patch",[
    ("player",dict(id="nfl:player:espn:23",key="nflplayerespn23")),("player",dict(key="bad")),
    ("player",dict(team="KC")),("event",dict(id="nfl:espn:12")),("event",dict(id_kind="source")),
    ("event",dict(status="suspended")),("event",dict(locked=True)),("market",dict(period="q1")),
    ("market",dict(line_type="alternate")),("market",dict(stat="longest_rush")),
    ("market",dict(stat_label="Longest Rush")),("offer",dict(revision_kind="fuzzy")),("offer",dict(revision=None)),
    ("offer",dict(over={"offered":False})),("offer",dict(pending=True)),("state",dict(kind="pending")),
    ("scout",dict(source_hold="chance_withheld")),("scout",dict(hold={"code":"model_zero","short":"Research"})),
    ("scout",dict(ap="form")),("scout",dict(units_model=0)),("scout",dict(forecast_at="2026-12-20T00:00:00Z")),
    (None,dict(inventory_until=T)),(None,dict(view_only=True)),(None,dict(price_ladder_only=True)),
    (None,dict(stale=True)),(None,dict(slip_ok=True)),(None,dict(research_only=False))])
def test_bad_recipient(field,patch):
    a,r,q=data()
    publish(q)
    (r[field] if field else r).update(patch)
    assert all("listing_price" not in u["scout"] for u in show(body(a,r)))


def test_prior_replay_cannot_mint_or_propagate_pricing():
    a,r,q=data()
    other=copy.deepcopy(r)
    other["offer"].update(offer_id="i-x",line=21.5)
    other["offer"]["under"]={"offered":False}
    raw=body(a,r,other)
    old=show(raw)
    publish(q)
    cur=show(raw)
    assert old == cur
    cur=show(body(a,r))
    assert cur[1]["scout"].get("listing_price")
    for x in (dict(revision="rev2"), dict(line=21.5),dict(under={"offered":True,"payout":.6})):
        changed=dict(r,offer=dict(r["offer"],**x))
        assert not g.member_row("nfl",changed)["scout"].get("listing_price")
    assert not g.member_row("nfl",old[1])["scout"].get("listing_price")
    assert not g.member_row("nfl",cur[1])["scout"].get("p_side")
    assert not show(body(a,other))[1]["scout"].get("listing_price")


def test_need_anchor_and_one_price_per_family():
    a,r,q=data()
    publish(q)
    assert show(body(r))[0]["scout"]["ap"]=="form"
    primary=show(body(a,r))[1]["scout"]
    assert primary.get("listing_price")
    publish(q,dict(q,book="unibet_au",source_id="au",over=2.3,under=1.5))
    assert show(body(a,r))[1]["scout"]==primary
    for dup in (dict(q,source_id="other"),dict(q,source_id="other",over=None)):
        publish(q,dup)
        assert show(body(a,r))[1]["scout"]["ap"]=="form"
    publish(q)
    a2=dict(a,player=dict(a["player"],id="nfl:player:espn:22",key="nflplayerespn22"))
    assert show(body(a,r,a2))[1]["scout"]["ap"]=="form"


def test_newer_or_incomplete_publication_withdraws_pending(monkeypatch):
    a,r,q=data()
    raw=body(a,r)
    c=json.dumps({"record":r}).encode()
    publish(q)
    src=wr._sources("nfl",T)
    first=show(raw)[1]["scout"]
    assert first["side"]=="over" and first["ap"]=="books"
    sb._NEXT["nfl"]=[T+1,True]
    prior=g.mark("nfl")
    assert wr._sources("nfl",T)[0]==src[0]
    assert prior and card(c)["scout"]["ap"]=="books" and show(raw)[1]["scout"]["ap"]=="books"
    sb._NEXT["nfl"]=[T+1,False]
    publish(q,stamp=T-2)
    assert wr._sources("nfl",T)[0]==src[0]
    assert g.mark("nfl")==prior and show(raw)[1]["scout"]==first
    publish(dict(q,pending=True))
    assert not g.mark("nfl") and wr._sources("nfl",T)[0]!=src[0]
    assert card(c)["scout"]["ap"]=="form" and show(raw)[1]["scout"]["ap"]=="form"
    publish(dict(q,over=2.25,under=1.6))
    assert show(raw)[1]["scout"]["side"]=="under"
    assert card(c)["scout"]["side"]=="under"
    publish()
    assert show(raw)[1]["scout"]["ap"]=="form" and card(c)["scout"]["ap"]=="form"
    publish(dict(q,seen=T-305),stamp=T-300)
    assert show(raw)[1]["scout"]["ap"]=="form"
    publish(q)
    monkeypatch.setenv("SCOUT_SUPPLEMENTAL_BOOKS","0")
    assert show(raw)[1]["scout"]["ap"]=="form"


def test_publication_owns_derived_view_not_the_reverse():
    import gc
    import weakref

    class Unrelated(dict):
        pass

    a,r,q=data()
    unrelated=Unrelated(dict(q, source_id="ignored",stat="rec"))
    reference=weakref.ref(unrelated)
    sb._PANEL["nfl"]=sb._Publication((T,(q,unrelated)))
    del unrelated
    assert show(body(a,r))[1]["scout"]["ap"]=="books"
    assert reference() is not None
    sb._PANEL.clear()
    gc.collect()
    assert reference() is None and not g.mark("nfl")


def test_replace_during_first_row_cannot_mix_generations(monkeypatch):
    a,r,q=data()
    sibling=dict(r,offer=dict(r["offer"],platform="prizepicks",offer_id="i-b"))
    publish(q)
    raw=body(a,r,sibling)
    real=g.view
    changed=[]

    def change(*args,**kwargs):
        output=real(*args,**kwargs)
        if output.get("scout",{}).get("listing_price") and not changed:
            changed.append(True)
            publish(dict(q,over=2.25,under=1.6))
        return output
    monkeypatch.setattr(g,"view",change)
    assert [row["scout"]["ap"] for row in show(raw)[1:]]==["form","form"]
    assert changed and not g.mark("nfl")
    assert [row["scout"]["side"] for row in show(raw)[1:]]==["under","under"]


def test_identical_refresh_cannot_extend_original_expiry(monkeypatch):
    a,r,q=data()
    raw=body(a,r)
    q.update(seen=T-250,expires=T+400)
    publish(q,stamp=T-240)
    first=show(raw)[1]
    assert first["scout"]["donor_until"]==T+60
    previous=g.mark("nfl")
    publish(q)
    assert g.mark("nfl")==previous and show(raw)[1]==first
    monkeypatch.setattr(g.time,"time",lambda:T+60)
    assert g.mark("nfl") is None


def test_listing_card_uses_published_revision(monkeypatch):
    a,r,q=data()
    raw=body(a,r)
    publish(q)
    index={("underdog","i-a"):(json.dumps(r),)}
    wl.LIVE["nfl"]={"cards":index,"at":T,"stop":T+500}
    assert show(raw)[1]["scout"]["ap"]=="books"
    assert g.member_row("nfl",r)["scout"]["ap"]=="books"
    index.clear()
    assert g.member_row("nfl",r)["scout"]["ap"]=="form"


@pytest.mark.parametrize("state", [{"pending": True}, {"ok": False}, {"status": "expired"},
                                  {"state": "stale"}, {"blocked": True}, {"withdrawn": True}])
def test_real_publication_status_is_distinct_from_polling(monkeypatch, state):
    import workspace_sports
    a,r,q = data()
    raw=body(a,r)
    publish(q)
    assert show(raw)[1]["scout"]["ap"]=="books"
    doc={"sport":"nfl", "supplemental_books":dict(at=T, offers=[q], **state)}
    monkeypatch.setattr(workspace_sports,"call",lambda *_:(doc,None))
    sb.refresh(None,"nfl",wait=True)
    assert not g.mark("nfl")
    assert show(raw)[1]["scout"]["ap"]=="form"


def test_reference_only_sources_excluded(monkeypatch):
    import book_providers
    a,r,q=data()
    publish(q)
    raw=body(a,r)
    assert show(raw)[1]["scout"]["ap"]=="books"
    original=book_providers.providers()
    forbidden=dict(original, betrivers=dict(original["betrivers"],price_comparable=False))
    monkeypatch.setattr(book_providers,"providers",lambda:forbidden)
    assert not g.mark("nfl")
    assert show(raw)[1]["scout"]["ap"]=="form"
