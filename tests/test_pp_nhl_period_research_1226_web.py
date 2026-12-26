"""Local HTTP coverage of the NHL first-period ladder with a real store read."""
from datetime import datetime

import pytest

from offer_contracts import new_sports_prices as prices, nhl_period
from sports.tests.test_pp_nhl_period_research_1226 import attach, offer, setup
from sports.new_sports import member_research
from tests.test_new_sports_prices_1226_web import fixture, get
from tests.test_workspace_all_sports import env  # noqa: F401
from tests.test_workspace_newsports_1211 import board, ns, wire  # noqa: F401
import workspace_newsports as web


@pytest.mark.parametrize("wide", ["0", "1"])
def test_verified_shots_and_scoring_reach_http_cards_with_no_entry_rights(ns, tmp_path, monkeypatch, wide):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", wide)
    monkeypatch.setenv("SCOUT_UNITS_ALL", wide)
    monkeypatch.setenv("SCOUT_PP_PERIOD_PRICES","1")
    doc, rid, other, now = fixture(monkeypatch)
    block = doc["research_prices"][prices.PP]
    current = datetime.fromisoformat(prices.iso(now-1))
    seen = block["seen"]
    start = prices.iso(now+3000)
    setup(tmp_path,monkeypatch)
    events, players = member_research.discover.load()
    events[0].update(observed_at=seen, start=start)
    players[0]["observed_at"] = seen
    quotes = [offer(stat, start=start, observed_at=seen) for stat in nhl_period.LABELS]
    extra = attach(tmp_path, quotes, now=current)
    block["other"].extend(extra["research_prices"][prices.PP]["other"])
    doc["pp_period_prices"] = dict(received=8, prices=8, groups=4, rejected=0, unavailable=0, capacity=0, sent=8, seen=seen)
    status, body = board(ns,"nhl")
    assert status == 200 and body["coverage"]["period_prices"]["shown"] == 8
    assert {r["offer"]["offer_id"] for r in body["records"]} == {rid, other, *map(prices.rid, quotes)}
    records = [r for r in body["records"] if r["market"]["period"] == "first_period"]
    assert len(records) == 4
    for r in records:
        stat = r["market"]["stat"]
        hit = int(stat != "assists")
        assert r["history"]["l10"] == dict(n=1, over=hit, under=1-hit, push=0)
        assert r["research_only"] and r["view_only"] and not r.get("manual_track") and not r["slip_ok"]
        assert r["scout"]["grade"] is None and r["scout"]["units"] == 0
        assert r["scout"]["projection"] is None and r["scout"]["p_side"] is None
        assert r["player"]["id"] == "nhl:nhl:4" and r["event"]["id"] == "nhl:nhl:900"
        status, card = get(ns,r["offer"]["offer_id"])
        assert status == 200 and card["forecast"] is None and len(card["price_ladder"]) == 2
        assert all(c["over"] and not c["under"] for c in card["price_ladder"])
        assert card["history"]["scope"] == "first_period" and card["history"]["series"][0]["value"] == hit
        desc, = [x["value"] for x in card["context"]["rows"] if x["label"]=="NHL scoring log"]
        assert "first-period ice" in desc and "power play" not in desc
        assert not web.check_leg(None,wire(r,"over"),"nhl",None)["ok"]
    # Pinned cards outlive the period log by up to two minutes. Never
    # promote an old series across that boundary or drop a valid quote.
    snap = web._SNAP["nhl"]
    rid = records[0]["offer"]["offer_id"]
    key = web.price_state(snap, prices.PP, rid)
    until = prices.ts(current.isoformat()) + prices.ANALYSIS_LIFE
    assert snap["good_until"] <= until
    with monkeypatch.context() as mp:
        mp.setattr(web.time,"time",lambda:until)
        assert key != web.price_state(snap, prices.PP, rid)
        status, late = web.line_doc(None, "nhl", prices.PP, rid, snap=snap)
        assert status == 200 and len(late["price_ladder"]) == 2 and not late["history"]["series"]
        assert not late["record"]["history"]["l10"] and not late["record"]["slip_ok"]
    assert web.line_doc(None,"nhl",prices.PP,rid,snap=snap)[1]["history"]["series"]
    monkeypatch.setenv("SCOUT_PP_PERIOD_PRICES", "0")
    assert web.line_doc(None,"nhl",prices.PP,records[0]["offer"]["offer_id"])[0] == 404
