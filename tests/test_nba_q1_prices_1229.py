"""Current two-sided FanDuel evidence on exact NBA inventory, never funded."""
import copy
import json

import pytest

import grade_every as g
import nfl_listing_prices as exact
import supplemental_books as sb
import workspace_listings as wl
from tests.test_comparison_prices_1221 import seed, T, K


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_ONE_ANSWER", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_PRICE_COMPARISON", "1")
    monkeypatch.setenv("SCOUT_SUPPLEMENTAL_BOOKS", "1")
    monkeypatch.setenv("SCOUT_ALL_PROPS", "1")
    monkeypatch.setenv("SCOUT_NBA_LISTING_PRICES", "1")
    monkeypatch.setenv("SCOUT_BOOK_FANDUEL", "1")
    monkeypatch.setattr(sb, "_PANEL", {})
    monkeypatch.setattr(sb, "_NEXT", {})
    monkeypatch.setattr(wl, "LIVE", {})
    monkeypatch.setattr(g, "_OUT", {})
    monkeypatch.setattr(g, "_CARDS", type(g._CARDS)())
    monkeypatch.setattr(g.time, "time", lambda: T)


def data():
    _, _, anchor = seed("nba")
    anchor["scout"] = dict(side="over", p_side=.54, p_over=.54, p_under=.46, p_push=0, grade="B",
                           forecast_at=anchor["offer"]["seen_at"], projection=23., model_version="sm-1")
    anchor["offer"].update(line=22.5, revision_kind="exact")
    anchor["key"]=anchor["key"].replace("5.5","22.5")
    rec = copy.deepcopy(anchor)
    rec.update(research_only=True, inventory_only=True, inventory_until=T+800, slip_ok=False, view_only=False,
               market=dict(stat="points", stat_label="Points", line_type="standard",
                           period="q1", period_label="First quarter"),
               point_estimate=dict(projection=4.1, n=20, through="2026-12-20", model="history-p1"),
               history=dict(avg=4.1, scope="q1", scope_label="First quarter", l20={"n":20, "over":10, "under":10, "push":0}),
               scout={"hold":{"short":"Research"}, "read_rev":"line-only", "validation":{"kind":"no_forecast"}})
    rec["offer"].update(offer_id="i-a", line=4.5, revision_kind="exact")
    rec["key"]="nba|points|4.5"
    q = dict(sport="nba", book="fanduel", kind="decimal", player=rec["player"]["name"], team="BOS",
             teams=["BOS", "NYK"], start=K, stat="points", period="q1", source_id="fd.1",
             line=4.5, over=1.6, under=2.25, seen=T-10, expires=T+200)
    return anchor, rec, q


def publish(*qs, stamp=T):
    sb._PANEL["nba"] = sb._rows("nba", stamp, qs)


def body(*rows):
    return json.dumps({"sport":"nba","records":rows},separators=(",", ":")).encode()


def show(raw):
    return json.loads(g.board_body("nba",raw,wait=True))["records"]


def card(raw):
    return json.loads(g.card_body("nba","underdog","i-a",raw))["record"]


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
    assert sx["listing_price"]=="fanduel" and sx["ap"]=="books" and sx["p_side"]!=before["scout"]["p_side"]
    assert sx["p_side"]==y["scout"]["p_side"]==card(c)["scout"]["p_side"]
    for z in (x, y, card(c),g.member_row("nba",r)):
        s=z["scout"]
        assert z["research_only"] and not z["slip_ok"]
        assert s["units"]==s["units_model"]==0 and s["no_stake"]=="unmatched_forecast"
        assert s["donor_until"]==T+200
    assert g.shown_row("nba","underdog","i-a")[1]==sx["p_side"]
    assert g.mark("nba")
    assert g.cache_limits("nba",g._OUT["nba",None]["body"])[1]==T+200
    monkeypatch.setattr(g.time,"time",lambda:T+200)
    assert not g.mark("nba")
    assert not g.shown_row("nba","underdog","i-a")
    assert card(c)["scout"]["ap"]=="form"
    assert show(raw)[1]["scout"]["ap"]=="form"


@pytest.mark.parametrize("bad", [
    dict(sport="nfl"), dict(book="betrivers"), dict(stat="assists"), dict(period="full_game"),
    dict(period="first_half"), dict(line=5.5), dict(under=None), dict(over=None), dict(over=1.9,under=1.9),
    dict(player="Wrong Player"), dict(team="NYK"), dict(teams=["DAL","NYK"]), dict(start=K-1),
    dict(seen=T+1), dict(expires=T), dict(seen=T-1201), dict(over=float('nan')), dict(over=1.1,under=1.1),
    dict(suspended=True), dict(closed=True), dict(live=True), dict(promo=True), dict(locked=True),
])
def test_quarter_quote_must_be_an_exact_current_independent_pair(bad):
    a,r,q=data()
    q.update(bad)
    publish(q)
    assert show(body(a,r))[1]["scout"]["ap"]=="form"


@pytest.mark.parametrize("parent,mapping,edit", [
    (True,"scout",dict(hold={"short":"Previously held"})),
    (True,"scout",dict(source_hold=True)), (True,"scout",dict(model_version="ap-3")),
    (True,"scout",dict(no_stake="price_pending")), (True,"scout",dict(no_stake="model_zero")),
    (True,"scout",dict(projection=4.)), (True,"scout",dict(forecast_at=None)),
    (True,"scout",dict(forecast_at="2026-12-21T03:03:00Z")),
    (True,"event",dict(id="nba:espn:333")), (True,"event",dict(lock_utc="2026-12-21T03:03:00Z")),
    (True,"player",dict(id="nba:player:espn:332")), (True,"player",dict(key="other")),
    (True,"offer",dict(stale=True)), (True,"offer",dict(revision_kind="earlier")),
    (True,"market",dict(stat="rebounds")), (True,"market",dict(period="first_half")),
    (False,"market",dict(period_label="First half")), (False,"market",dict(line_type="goblin")),
    (False,"history",dict(scope="full_game")), (False,"history",dict(l20=dict(n=20,over=11,under=10,push=0))),
    (False,"point_estimate",dict(through="2026-12-22")), (False,"point_estimate",dict(n=19)),
    (False,"scout",dict(period_forecast=True)), (False,"scout",dict(source_hold=True)),
    (False,"offer",dict(revision_kind="earlier")), (False,"offer",dict(locked=True)),
])
def test_quarter_and_full_game_are_separate_scopes(parent,mapping,edit):
    a,r,q=data()
    (a if parent else r)[mapping].update(edit)
    publish(q)
    assert all(not v["scout"].get("listing_price") for v in show(body(a,r)))


@pytest.mark.parametrize("conflict",["other line","other price","one way","first half","another parent","native q1"])
def test_mixed_scope_or_nonunique_evidence_abstains(conflict):
    a,r,q=data()
    sibling=copy.deepcopy(a if conflict=="another parent" else r)
    sibling["offer"].update(offer_id="sibling",platform="prizepicks")
    if conflict=="other line":
        sibling["offer"]["line"]=5.5
    elif conflict=="first half":
        sibling["market"]["period"]="first_half"
    elif conflict=="another parent":
        sibling["scout"]["projection"]=22.
    elif conflict=="native q1":
        sibling["inventory_only"]=False
        sibling["scout"]=a["scout"]
    if conflict in ("one way", "other price"):
        publish(q, dict(q, source_id="fd.2",under=None if conflict=="one way" else 2.3))
        raw=body(a,r)
    else:
        publish(q)
        raw=body(a,r,sibling)
    assert all(not v["scout"].get("listing_price") for v in show(raw))


def test_fanduel_revision_withdrawal_and_switch(monkeypatch):
    a,r,q=data()
    raw=body(a,r)
    publish(q)
    before=show(raw)[1]["scout"]
    assert before["listing_price"]=="fanduel"
    publish(dict(q,over=2.25,under=1.6))
    assert before["p_over"]!=show(raw)[1]["scout"]["p_over"]
    monkeypatch.setenv("SCOUT_NBA_LISTING_PRICES","0")
    assert show(raw)[1]["scout"]["ap"]=="form"
    monkeypatch.setenv("SCOUT_NBA_LISTING_PRICES","1")
    assert show(raw)[1]["scout"]["ap"]=="books"
    sb._PANEL.clear()
    assert show(raw)[1]["scout"]["ap"]=="form"


def test_repeated_source_stamp_is_never_a_quote_clock(monkeypatch):
    a,r,q=data()
    publish(q)
    raw=body(a,r)
    before=show(raw)[1]["scout"]
    sb._NEXT["nba"]={"busy":True}
    publish(q,stamp=T)
    assert show(raw)[1]["scout"]==before
    monkeypatch.setattr(g.time,"time",lambda:T+201)
    publish(q,stamp=T+201)
    assert show(raw)[1]["scout"]["ap"]=="form"
