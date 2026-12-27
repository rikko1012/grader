"""A board can arrive after the edge request began. Keep the source's own deadline."""
import json
import time

import pytest

import card_books
import workspace_books as wb
import workspace_listings as listing
import workspace_live_prices as live
import workspace_market_edge as edge
import workspace_sports as ws
from tests.book_rules_fixture import like_the_app
from tests.test_page_restart_1223 import HUB, NODE, ROOT, UP, cut, run
from tests.test_research_prices_1220 import NOW, offer, snapshot


def slow_board(monkeypatch, sport, app, case):
    like_the_app(monkeypatch)
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setattr(listing, "enabled", lambda: False)
    monkeypatch.setattr(live, "active", lambda *_: {})
    monkeypatch.setattr(card_books, "on", lambda: False)
    monkeypatch.setattr(edge, "_extra_records", lambda *_: [])
    r = offer(sport, app)
    o = r["offer"]
    offsets = {"fresh": 2, "stale": 1 - ws.STALE_S, "boundary": 4 - ws.STALE_S,
               "seven_left": 11 - ws.STALE_S, "future": 5}
    if case in offsets:
        o["seen_at"] = wb._iso(NOW + offsets[case])
    elif case == "invalid":
        o["seen_at"] = "invalid"
    elif case == "expired":
        o["expires_at"] = wb._iso(NOW + 1)
    elif case == "locked":
        r["event"]["lock_utc"] = wb._iso(NOW + 1)
    snap = snapshot(r)
    clock = [NOW]
    monkeypatch.setattr(time, "time", lambda: clock[0])

    def read(_, league):
        assert league == sport
        clock[0] = NOW + 4
        return [r], snap

    monkeypatch.setattr(wb, "records", read)
    status, doc = edge.build(None, sport)
    assert status == 200
    return r, doc, doc["rows"].get(app + "|row", {})


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("app", ["prizepicks", "underdog"])
@pytest.mark.parametrize("case", ["fresh", "stale", "boundary", "seven_left", "invalid", "future", "expired", "locked"])
def test_age_when_the_board_arrives(monkeypatch, sport, app, case):
    _, _, row = slow_board(monkeypatch, sport, app, case)
    if case in ("fresh", "seven_left"):
        assert row["fav"] and row["evidence"]["until"] > (NOW + 4) * 1000
        if case == "seven_left":
            assert row["evidence"]["until"] <= (NOW + 11) * 1000
    else:
        assert not {"fav", "scout", "evidence"}.intersection(row), row


@pytest.mark.skipif(NODE is None, reason="node is needed")
def test_board_and_form_expire_the_same_offer_at_the_deadline(monkeypatch, tmp_path):
    r, doc, row = slow_board(monkeypatch, "nba", "underdog", "seven_left")
    run("const [r,d,row,base]= " + json.dumps([r, doc, row, NOW * 1000]) + ";\n"
        + "const form=require(" + json.dumps(str(ROOT / "web/v3/research-prices.js")) + ");\n"
        + cut(UP, "const locks = new WeakMap()", "const startWord =")
        + cut(HUB, "function expiredOffer(r)", "function expirePrices()")
        + cut(HUB, "function unpricedPP(r)", "/* the server sends ev")
        + cut(HUB, "const mxEditions=", "const mxValue =") + """
let now=base+4000;
const serverNow=()=>now, C={serverNow,started}, MX=true, H={mx:{}}, noteDeadline=()=>{};
const R={boards:{nba:{recs:new Map([['underdog|row',r]])}}};
assert(keepPrices('nba',d,mxEdition('nba')));
assert(mxRow(r)?.fav);
assert.equal(form.book(r,'over',row,now),row.evidence.over);
now=base+11000;
assert(!mxRow(r)?.fav);
assert.equal(form.book(r,'over',row,now),null);
""", tmp_path)


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("app", ["underdog", "prizepicks"])
@pytest.mark.parametrize("case", ["fresh", "stale", "future", "invalid", "boundary", "seven_left", "expired", "locked"])
def test_best_line_keeps_independent_quotes_without_extending_the_app(monkeypatch, sport, app, case):
    r, doc, _ = slow_board(monkeypatch, sport, app, case)
    prop = doc["props"].get(edge.prop_key(r)) or {}
    quotes = {x[2]: x for x in prop.get("bk", ())}
    if case in ("expired", "locked"):
        assert app not in quotes
        return
    assert {"fanduel", "betrivers"} <= quotes.keys()
    if case in ("fresh", "seven_left"):
        assert app in quotes
        if case == "seven_left":
            assert quotes[app][5]["expires_at"] == prop["expires_at"] == wb._iso(NOW + 11)
    else:
        assert app not in quotes and all(prop[side]["book"] != app for side in ("over", "under"))


@pytest.mark.parametrize("field", ["inventory_until", "expires_at", "start_utc", "lock_utc"])
def test_app_deadline_uses_first_boundary_even_for_a_single_price(monkeypatch, field):
    r = offer()
    t = NOW + 3
    where = r if field == "inventory_until" else r["offer"] if field == "expires_at" else r["event"]
    where[field] = t if field == "inventory_until" else wb._iso(t)
    assert wb._app_deadline(r, NOW) == t
    assert wb._app_deadline(r, t) == 0
    for invalid in ("bad", False, float("inf"), float("nan")):
        where[field] = invalid
        assert wb._app_deadline(r, NOW) == 0


@pytest.mark.skipif(NODE is None, reason="node is needed")
def test_an_answer_of_this_very_second_is_taken_at_once(monkeypatch, tmp_path):
    """The page's clock is the Date header's: whole seconds, so up to one behind. An answer stamped with a fraction is of its future, is
    refused and asked for again 5 s later: the server writes whole seconds, and so does the board tests' own answer (red now and then, Dec 27)."""
    from tests import test_cards_1223_browser as cards
    monkeypatch.setattr(time, "time", lambda: NOW + .93)
    monkeypatch.setattr(wb, "records", lambda *_: ([], {}))
    for part in ("best_lines", "edges"):
        monkeypatch.setattr(edge, part, lambda *_, **__: {})
    monkeypatch.setattr(card_books, "on", lambda: False)
    real = edge.build(None, "nba")[1]

    class Clock(cards.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(NOW + .93, tz)
    monkeypatch.setattr(cards, "datetime", Clock)
    stub = cards.market()
    run("const [real,stub,second]= " + json.dumps([real, stub, int(NOW) * 1000]) + ";\n" + cut(HUB, "const mxEditions=", "function mxDoc(r)") + """
const H={mx:{}}, R={boards:{nba:{recs:new Map()}}}, C={serverNow:()=>second};
for(const d of [real,stub]){delete H.mx.nba;assert.equal(keepPrices('nba',d,mxEdition('nba')),true,d.as_of);}
""", tmp_path)
