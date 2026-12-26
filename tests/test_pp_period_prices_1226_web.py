"""Period alternatives use their own allowance and never inherit entry or grading rights."""
import json

import pytest

import workspace_ladders
import workspace_newsports as web
from offer_contracts import new_sports_prices as wire
from tests.test_new_sports_prices_1226_web import fixture


def board():
    status, body = web._build(None, "nhl")
    return status, json.loads(body)


def sample(monkeypatch):
    import workspace_api
    monkeypatch.setattr(workspace_api,"pools_due",lambda:None)
    monkeypatch.setattr(web,"_SNAP",{})
    monkeypatch.setenv("SCOUT_PP_PERIOD_PRICES","1")
    monkeypatch.setattr(wire,"MAX_GROUPS",1)
    monkeypatch.setattr(wire,"MAX_PERIOD_GROUPS",2)
    doc, _, _, now = fixture(monkeypatch)
    block = doc["research_prices"][wire.PP]
    base = wire.unpack("nhl", block["seen"], block["other"][0][0])
    for i in range(2):
        o = dict(base, offer_id="period"+str(i),player_id="nhl:prizepicks:period"+str(i),
                 line=1.5, scope="first_period", variant="demon")
        choices = [["goblin",0.5,1],["demon",1.5,1]]
        block["other"].append([wire.pack(o),[wire.seal(o,choices),choices],None])
    doc["pp_period_prices"] = dict(received=5, prices=4,groups=2,capacity=1,rejected=0,unavailable=0,
                                   seen=block["seen"],sent=4,raw="unsanitized")
    return doc, now


def test_member_price_cards_across_legacy_boundary(monkeypatch):
    sample(monkeypatch)
    status,body = board()
    assert status == 200 and len(body["records"]) == 4
    assert "unsanitized" not in json.dumps(body)
    report = body["coverage"]["period_prices"]
    assert report == dict(received=5,prices=4,groups=2,capacity=1,rejected=0,unavailable=0,
                          sent=4,shown=4,held=0)
    assert body["records"][1]["history"]["l10"]
    for rec in body["records"][2:]:
        assert rec["market"]["period"] == "first_period" and rec["ladder_size"] == 2
        assert rec["research_only"] and rec["view_only"] and not rec["slip_ok"] and not rec.get("manual_track")
        assert rec["scout"]["units"] == 0 and rec["scout"]["grade"] is None
        assert rec["offer"]["over"]["offered"] and not rec["offer"]["under"]["offered"]
        status, card = web.line_doc(None,"nhl",wire.PP,rec["offer"]["offer_id"])
        assert status == 200 and card["forecast"] is None and not card["history"]["series"]
        assert all(choice["over"] and not choice["under"] for choice in card["price_ladder"])
    monkeypatch.setenv("SCOUT_PP_PERIOD_PRICES","0")
    assert web.line_doc(None,"nhl",wire.PP,rec["offer"]["offer_id"])[0] == 404


@pytest.mark.parametrize("reason",["row_limit","bytes","partial_wire","stale","rollback"])
def test_member_coverage_counts_exact_holds_only(monkeypatch,reason):
    doc, now = sample(monkeypatch)
    block = doc["research_prices"][wire.PP]
    if reason == "row_limit":
        monkeypatch.setattr(web,"MAX_ROWS",3)
    if reason == "bytes":
        monkeypatch.setattr(workspace_ladders,"MAX_BOARD",0)
    if reason == "partial_wire":
        block["other"].pop()
        doc["pp_period_prices"]["sent"] = 2
    if reason == "stale":
        doc["pp_period_prices"]["seen"] = block["seen"] = doc["feeds"][wire.PP]["at"] = wire.iso(now-wire.LIFE)
    if reason == "rollback":
        monkeypatch.setenv("SCOUT_PP_PERIOD_PRICES","0")
    status,body = board()
    assert status == 200 and not body["records"][0].get("price_ladder_only")
    if reason in ("rollback","stale"):
        assert "period_prices" not in body["coverage"]
        assert not any(row["market"]["period"]=="first_period" for row in body["records"])
    else:
        report = body["coverage"]["period_prices"]
        assert report["held"] == (4 if reason=="bytes" else 2)
        assert report["shown"] + report["held"] == 4
        assert web._SNAP["nhl"]["left"]["period_prices_held"] == report["held"]


def test_earlier_lock_and_no_unproved_nhl_period_history(monkeypatch):
    doc,now = sample(monkeypatch)
    block = doc["research_prices"][wire.PP]
    compact,prices,_ = block["other"][-1]
    seen = block["seen"]
    def item(lock,log):
        data = [seen,lock,log]
        return [compact,prices,[wire.digest(["nhl",seen,compact,*data]),*data]]
    until = wire.iso(now+1)
    assert wire.extra("nhl",seen,item(until,None),now)
    assert not wire.extra("nhl",seen,item(until,None),now+1)
    log = block["other"][0][2][3]
    for scope in ("full_game","first_period"):
        assert not wire.extra("nhl",seen,item(until,dict(log,scope=scope)),now)
