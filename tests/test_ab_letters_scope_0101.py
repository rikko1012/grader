"""SCOUT_AB_LETTERS_0101 is Auto-build's own rule and nobody else's (release conditions of Jan 1 2027).

(a) Prop of the Day checks its pick through workspace_api._check_one(automated=True) without `generated`: it keeps the offered-price
    decision and its _recommendation_units with the switch on and off. Only a leg the slip generator made follows the letters rule.
(b) The board funds its own stakes through grade_every._board_proof -> slip_quality.exclusion -> book_disagrees / book_floor: that
    floor, and every board row, is the same with the switch on and off.
Every helper of slip_quality / gen_sports that knows the letters rule takes it as letters=True, which Auto-build alone passes."""
import inspect
import json
import time
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

import community_slips
import every_track
import gen_sports
import grade_every as ge
import offer_sizing
import potd
import server
import slip_quality as sq
import workspace_api as api
import workspace_newsports as wn
from tests.test_gen_sports_1223 import STRONG, env, every, gen, get, ns, up  # noqa: F401
from tests.test_recommendation_offer_1226 import AT, checked, line
import workspace_listings as listings

SWITCH = "SCOUT_AB_LETTERS_0101"
PRICE = ("SCOUT_PRICE_GUARD", "SCOUT_SELECTION_PRICE", "SCOUT_GRADE_VALUE")


def test_offer_sizing_still_writes_the_sentence_the_rule_reads_and_nobody_else_knows_the_rule():
    assert f'"{sq.ALLOCATED_ZERO}"' in inspect.getsource(offer_sizing._apply)
    assert "AB_LETTERS" not in inspect.getsource(offer_sizing)
    for module in (ge, potd, community_slips, offer_sizing):             # the board, Prop of the Day, members' shared slips, the price check
        text = inspect.getsource(module)
        assert not any(word in text for word in ("letters=True", "price_zero", "letters_on", "AB_LETTERS")), module.__name__
    for f in (sq.priced, sq.book_floor, sq.book_disagrees, sq.stake_denied, sq.source_exclusion, sq.exclusion, gen_sports.letter_ok,
              api._expansion_model_hold):
        assert inspect.signature(f).parameters["letters"].default is False, f.__name__


# --------------------------------------------------------------------------------------------------------------- (a) Prop of the Day
@pytest.fixture
def daily(monkeypatch):
    """tests/test_recommendation_offer_1226's own setting."""
    for var in ("SCOUT_PRICE_GUARD", "SCOUT_GRADE_EVERY", "SCOUT_GEN_BOARD_LETTERS", "SCOUT_GEN_ALL_SPORTS", "SCOUT_SELECTION_PRICE"):
        monkeypatch.setenv(var, "1")
    monkeypatch.setattr(ge, "_OUT", {})
    monkeypatch.setattr(listings, "LIVE", {})


def research():
    return line(.65, units=0, units_model=0, validation={"kind": "research"})


@pytest.mark.parametrize("make, ok, units, state", [
    (lambda: line(.64), True, "positive", "ok"),                 # a priced pick with a stake: the daily pick, as today
    (research, True, "zero", "no"),                              # 0U: may stand as a checked line, never the daily pick
    (lambda: line(.56), False, None, "no"),                      # below the offered price: refused, as today
])
def test_prop_of_the_day_keeps_the_price_decision_with_the_switch_on_and_off(daily, monkeypatch, make, ok, units, state):
    row, seen = make(), {}
    leg = potd.leg_of(row)
    monkeypatch.setattr(api, "_own_check", lambda *a, **kw: checked(deepcopy(row)))
    for switch in ("1", "0"):
        monkeypatch.setenv(SWITCH, switch)
        one = api._check_one(None, leg, None, {}, AT, None, automated=True)           # exactly potd.verify's call
        assert one["ok"] is ok, (switch, one)
        if units == "positive":
            assert one["_recommendation_units"] > 0, (switch, one)
        elif units == "zero":
            assert one["_recommendation_units"] == 0, (switch, one)
        else:
            assert "_recommendation_units" not in one and one["problems"][0]["code"] == "not_gradable", (switch, one)
        verdict = potd.verify(None, "nba", row, AT)[0]
        assert verdict == state, (switch, verdict)
        seen[switch] = (json.dumps({k: v for k, v in one.items() if k != "_x"}, sort_keys=True, default=str), verdict)
    assert seen["1"] == seen["0"]


def test_only_a_leg_the_generator_made_follows_the_letters_rule_at_the_final_check(daily, monkeypatch):
    monkeypatch.setenv("SCOUT_GEN_BOARD_LETTERS", "0")
    monkeypatch.setattr(every_track, "picked", lambda *a: None)
    row = line(.56)                                                       # the sport's own letter, under the offered price
    monkeypatch.setattr(api, "_own_check", lambda *a, **kw: checked(deepcopy(row)))
    call = lambda **kw: api._check_one(None, potd.leg_of(row), None, {}, AT, None, automated=True, **kw)      # noqa: E731
    monkeypatch.setenv(SWITCH, "1")
    assert call(generated=True)["ok"] and not call()["ok"]
    monkeypatch.setenv(SWITCH, "0")
    assert not call(generated=True)["ok"] and not call()["ok"]
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "0")                      # no price rules at all: nothing for the switch to set aside
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")
    for switch in ("1", "0"):
        monkeypatch.setenv(SWITCH, switch)
        assert call(generated=True)["ok"] and call()["ok"]


# --------------------------------------------------------------------------------------------------------------- (b) the board
def between(rec):
    """The books give Grader's side 48% of decided results: above the 47% floor of the letters rule, under today's 50%."""
    side = rec["scout"]["side"]
    return dict(rec, market_chance={"p_" + side: .48, "p_" + ("under" if side == "over" else "over"): .52, "sources": 3})


def test_the_books_floor_moves_for_auto_build_only(monkeypatch):
    for k in PRICE + ("SLIP_QUALITY_V2",):
        monkeypatch.setenv(k, "1")
    monkeypatch.delenv("SLIP_BOOK_CHECK", raising=False)
    start = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    rec = between(dict(sport="nfl", state=dict(kind="ok"), pick_ok=True, result_ok=True,
                       scout=dict(side="over", grade="B", units=1., units_model=1., p_side=.6, p_over=.6, p_under=.4, projection=60.,
                                  validation=dict(kind="research")),
                       offer=dict(platform="prizepicks", offer_id="o1", line=50.5, revision="r", over=dict(offered=True), under=dict(offered=True)),
                       event=dict(id="e1", start_utc=start), market=dict(stat="rec_yds", period="game", line_type="standard"),
                       player=dict(name="A Player", key="a-player", team="AAA")))
    now = datetime.now(timezone.utc)
    monkeypatch.setenv(SWITCH, "1")
    assert sq.exclusion(dict(rec, market_chance=None), now, None, True) is None               # the record itself is a leg
    assert sq.book_disagrees(rec) and sq.exclusion(rec, now, None, True) == "sharp_disagree"   # the board, POTD, a member: today's 50%
    assert not sq.book_disagrees(rec, letters=True) and sq.exclusion(rec, now, None, True, letters=True) is None
    assert sq.book_floor("nfl", "prizepicks") == .5 and sq.book_floor("nfl", "prizepicks", letters=True) == sq.SHARP_DISAGREE_FAIR_P
    monkeypatch.setenv(SWITCH, "0")
    for kw in ({}, {"letters": True}):
        assert sq.book_disagrees(rec, **kw) and sq.exclusion(rec, now, None, True, **kw) == "sharp_disagree"
        assert sq.book_floor("nfl", "prizepicks", **kw) == .5


SHOWN = ("grade", "side", "p_side", "p_over", "p_under", "p_push", "units", "units_model", "no_stake", "stake_basis", "stake_reason", "hold",
         "letter_held", "chance_withheld", "source_hold", "reliability", "std", "ap", "ga", "featured")


@pytest.mark.parametrize("sport", ["nhl", "cfb", "cbb"])
def test_no_board_row_changes_with_the_switch(gen, monkeypatch, sport):  # noqa: F811
    """Made-up boards of three sports, every second line with the books between the two floors. The board's own funding proof is watched:
    it is reached, it never asks for the letters rule, and every row is the same bytes with the switch on and off."""
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    monkeypatch.delenv("SLIP_BOOK_CHECK", raising=False)
    up(gen, monkeypatch, sport, p_over=STRONG.get(sport, .7))
    st, doc = get(gen, f"board?sport={sport}")
    assert st == 200 and doc["records"], doc
    ids = sorted(r["offer"]["offer_id"] for r in doc["records"])
    mid, calls, real = set(ids[::2]), [], sq.exclusion

    def watched(rec, *a, **kw):
        if (rec.get("offer") or {}).get("offer_id") in mid and (rec.get("scout") or {}).get("side") in ("over", "under"):
            rec = between(rec)
        out = real(rec, *a, **kw)
        calls.append(((rec.get("offer") or {}).get("offer_id"), bool(kw.get("letters")), out))
        return out

    monkeypatch.setattr(sq, "exclusion", watched)
    snap, at, reached = wn._SNAP[sport], time.time(), []
    sets = (PRICE[1:2], PRICE)                                            # the selection price alone, and all three as live

    def price(names):
        for k in PRICE:
            monkeypatch.delenv(k, raising=False)
        for k in names:
            monkeypatch.setenv(k, "1")

    for names in sets:                                                    # the rows as the board's own view makes them, one clock
        price(names)
        seen = {}
        for switch in ("1", "0", "1"):
            monkeypatch.setenv(SWITCH, switch)
            ge.reset()                                                    # no kept answer of the other setting
            del calls[:]
            rows = {f"{k[0]}|{k[1]}": ge.view(x["rec"], None, at) for k, x in sorted(snap["index"].items(), key=lambda kv: kv[0])}
            assert not any(letters for _, letters, _ in calls), (names, switch)
            reached += calls
            text = json.dumps(rows, sort_keys=True, default=str)
            assert seen.setdefault("rows", text) == text, (names, switch)
    for names in sets:                                                    # and the board members read: letters, chances, stakes, holds
        price(names)
        seen = {}
        for switch in ("1", "0", "1"):
            monkeypatch.setenv(SWITCH, switch)
            api.reset()
            server._RESULTS.clear()
            ge.reset()
            st, doc = get(gen, f"board?sport={sport}")
            assert st == 200 and doc["records"], doc
            page = {r["offer"]["offer_id"]: [{k: r["scout"].get(k) for k in SHOWN}, r.get("slip_ok"), r.get("research_only"), r.get("state")]
                    for r in doc["records"]}
            text = json.dumps(page, sort_keys=True, default=str)
            assert seen.setdefault("page", text) == text, (names, switch)
    # not an empty proof: the board's funding check ran, passed the plain lines and refused the ones between the floors at today's 50%
    assert any(out is None for i, _, out in reached if i not in mid), reached[:12]
    assert any(out == "sharp_disagree" for i, _, out in reached if i in mid), reached[:12]
