"""A shared probability is not a transferable payout or a funded recommendation."""
from copy import deepcopy
import json

import pytest

import grade_every as ge
import offer_sizing as sz
from tests.test_explicit_allocation_1227 import opened_index, quote
from tests.test_grade_every_1223 import NOW, body, on, hist, row  # noqa: F401


@pytest.fixture(autouse=True)
def value_mode(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_VALUE", "1")
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")


def surfaces(r):
    sp, o = r["sport"], r["offer"]
    board = json.loads(ge.board_body(sp, body(r, sport=sp), wait=True))["records"][0]
    card = json.loads(ge.card_body(sp, o["platform"], o["offer_id"], json.dumps({"record":r}).encode()))["record"]
    return [board, card, ge.member_row(sp, r), ge.view(r, now=NOW)]


@pytest.mark.parametrize("units_all", ["0", "1"])
@pytest.mark.parametrize("grade", ["A", "B", "C", "D", "Lean"])
def test_current_own_price_not_letter_decides_allocation(grade, units_all, monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", units_all)
    r = quote(app="prizepicks", grade=grade, p=.570722)
    before = deepcopy(r)
    for obj in surfaces(r) + [sz.for_selection(r)]:
        s = obj["scout"]
        assert s["units"] == 0 and s["no_stake"] == "entry_price"
        assert "57.74%" in s["stake_reason"] and "57.07%" in s["stake_reason"]
        assert "featured" not in s and "sizes_pct" not in obj["parity"]
        assert s["p_side"] == .570722 and s["projection"] == 11.9
    receipt = ge.receipt(r["sport"], dict(on_side=True, scout_side="over", units=.5, grade=grade), r)
    assert receipt["units"] == 0
    assert r == before


def test_same_probability_price_matters_on_either_app_and_cache_toggle(monkeypatch):
    r = quote(app="prizepicks", p=.56)
    other = quote(app="underdog", p=.56)
    assert all(x["scout"]["units"] == .5 for x in surfaces(other))
    monkeypatch.setenv("SCOUT_GRADE_VALUE", "0")
    assert all(x["scout"]["units"] == .5 for x in surfaces(r))
    monkeypatch.setenv("SCOUT_GRADE_VALUE", "1")
    assert all(x["scout"]["units"] == 0 for x in surfaces(r))
    monkeypatch.setenv("SCOUT_GRADE_VALUE", "0")
    assert all(x["scout"]["units"] == .5 for x in surfaces(r))


@pytest.mark.parametrize("book", ["prizepicks","underdog"])
@pytest.mark.parametrize("case", ["partial", "odds", "ask", "bad_side", "standardized"])
def test_cost_or_authority_cannot_be_inferred(book, case):
    r = quote(app=book, p=.67)
    for side in ("over", "under"):
        r["offer"][side]["payout"]=1.
    if case == "partial": r["offer"]["under"].pop("payout")
    if case == "odds": r["offer"]["under"]["price"]=1.76
    if case == "ask": r["offer"]["over"]["ask"]=.54
    if case == "bad_side": r["scout"]["side"]=None
    if case == "standardized": r["scout"]["std"]="comparison"
    assert sz.funded(r, r)["scout"]["units"] == 0


def test_native_cs2_pickem_reference_uses_the_verified_pair_beside_decimal_quotes():
    r = quote(sport="cs2",app="underdog",p=.615)
    for side in ("over","under"):
        r["offer"][side].update(payout=1.,price=1.9)
    r["payout"] = dict(basis="ud_std2",modifier="standard",multiplier=dict(over=1.,under=1.),
                       break_even=dict(over=.5345,under=.5345))
    assert sz.grade_reference(r)["be"] == pytest.approx(3.5**-.5)
    assert sz.funded(r,r)["scout"]["units"] == .5
    r["payout"]["multiplier"]["under"] = 1.18
    assert sz.grade_reference(r) is None
    assert sz.funded(r,r)["scout"]["units"] == 0


@pytest.mark.parametrize("why", ["negative", "unknown", "assumed", "sibling", "missing_pair", "zero", "modified", "not_offered", "conflict"])
def test_independent_board_funding_also_requires_exact_terms(why, monkeypatch):
    r, cache, _ = opened_index(monkeypatch)
    if why == "negative":
        r["scout"].update(p_side=.53, p_over=.53, p_under=.47)
    elif why == "unknown":
        r["offer"]["over"]["payout"] = None
    elif why == "assumed":
        r["payout"] = {"assumed": True}
    elif why == "sibling":
        r["offer"]["under"]["payout"] = 1.3
    elif why == "missing_pair":
        r["offer"]["under"].pop("payout", None)
    elif why == "zero":
        r["scout"]["no_stake"] = "model_zero"
    elif why == "modified":
        r["payout"] = {"basis":"ud_mod2"}
    elif why == "not_offered":
        r["offer"]["over"]["offered"] = False
    else:
        r["payout"] = {"break_even":{"over":.42}}
    for item in surfaces(r):
        sc = item["scout"]
        assert not sc.get("units") and not sc.get("featured")
        assert not sc.get("stake_basis") and not sc.get("stake_until")


def test_positive_separate_board_budget_still_expires(monkeypatch):
    r, cache, _ = opened_index(monkeypatch)
    for item in surfaces(r):
        sc = item["scout"]
        assert sc["units"] == .5 and sc["stake_basis"] == "board" and sc["units_model"] == 0
    cache["index"] = {}
    assert all(not x["scout"].get("units") for x in surfaces(r))


def test_native_cost_cannot_be_overridden_by_other_apps_read():
    original = quote(app="prizepicks", p=.57)
    shared = quote(app="prizepicks", p=.72)
    for method in (sz.funded, sz.for_selection):
        held = method(shared, original)["scout"]
        assert not held["units"] and held["no_stake"] == "entry_price"
        assert held["p_side"] == .72
        assert method(shared, shared)["scout"]["units"] == .5


def test_no_double_counting_push_mass_and_no_raise():
    r = quote(app="prizepicks", p=.54)
    r["scout"].update(p_under=.36, p_push=.1)
    for method in (sz.funded, sz.for_selection):
        assert method(r, r)["scout"]["units"] == .5
        assert method(dict(r, scout=dict(r["scout"], units=0)), r)["scout"]["units"] == 0
        assert method(dict(r, scout=dict(r["scout"], units=1)), r)["scout"]["units"] == .5
    r["scout"].update(p_over=.56, p_under=.44, p_side=.56)
    assert sz.funded(r,r)["scout"]["units"] == 0


def test_market_only_and_unpriced_shares_never_get_a_stake():
    r = row(history=hist(9,1,16))
    for item in surfaces(r):
        s = item["scout"]
        assert s.get("ap") and s["p_side"] > .5 and s["grade"] and s["units"] == 0
    r = quote(app="betrivers", p=.493131, grade="D")
    r["offer"]["over"].update(price=1.79)
    r["offer"]["under"].update(offered=False,price=None)
    r["payout"] = {"basis":"price","break_even":{"over":.5587}}
    r["scout"].update(ap="books", units_model=0, units=.1)
    assert sz.funded(r,r)["scout"]["no_stake"] == "entry_price"
    r["offer"]["over"].update(price=2.3)
    r["payout"]["break_even"]["over"] = 1/2.3
    assert sz.funded(r,r)["scout"]["no_stake"] == "comparison"

@pytest.mark.parametrize("p", [.570722, .64])
def test_quote_specific_explanation_and_secondary_stakes(p,monkeypatch):
    r = quote(app="prizepicks", p=p)
    r["offer"]["seen_at"] = NOW-2
    o = r["offer"]
    main = {"platform":o["platform"], "row_id":o["offer_id"], "line":o["line"], "revision":o["revision"],
            "grade":"B","side":"over","units":.5,"featured":True}
    doc = {"record":r,"forecast":deepcopy(r["scout"]),"books":[main,dict(main,line=1000,revision="x")]}
    wire = json.dumps(doc).encode()
    read = lambda: json.loads(ge.card_body("nba", "prizepicks", o["offer_id"], wire))
    check = read()
    ref = check["grade_reference"]
    assert ref["reference"] and ref["side"] == "over" and ref["decided"] == p
    assert ref["be"] == pytest.approx(3**-.5) and ref["revision"]==o["revision"]
    if p < 3**-.5:
        for item in (check["forecast"],check["record"]["scout"],check["books"][0]):
            assert not item["units"] and not item.get("featured")
    else:
        assert check["record"]["scout"]["units"]==.5
    assert check["books"][1]["units"]==.5
    monkeypatch.setenv("SCOUT_GRADE_VALUE","0")
    assert "grade_reference" not in read()

@pytest.mark.parametrize("kind", ["assumed", "expired", "offer", "withheld", "promo", "closed"])
def test_no_card_reference_for_unknown_or_expired_prices(kind):
    r = quote(app="prizepicks", p=.66)
    r["offer"]["seen_at"] = NOW-15
    if kind=="assumed": r["payout"] = {"assumed":True}
    elif kind=="expired": r["offer"]["expires_at"]= NOW
    elif kind=="offer": r["offer"]["over"]["offered"] = False
    elif kind=="withheld": r["scout"]["chance_withheld"]=True
    elif kind=="promo": r["offer"]["promotional"]=True
    else: r["event"]["status"]="closed"
    doc = json.loads(ge.card_body("nba","prizepicks","o2",json.dumps({"record":r}).encode()))
    assert "grade_reference" not in doc
