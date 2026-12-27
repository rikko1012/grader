"""Do not turn an unavailable soccer forecast into an offered-side recommendation."""
import copy
import json

import pytest
import grade_every as ge
from tests.test_expansion_guard_1226 import fixture, adapters, encode


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    ge.reset()
    for name in ("SCOUT_GRADE_EVERY", "SCOUT_STD_LINE", "SCOUT_ONE_CHANCE", "SCOUT_SIDE_FACTS",
                 "SCOUT_ONESIDED_STAKE_RULE", "GRADE_ALL_OPEN", "EXPANSION_OPEN", "EXPANSION_RELIABILITY"):
        monkeypatch.setenv(name, "1")
    yield
    ge.reset()


@pytest.mark.parametrize("price_guard", ["0", "1"])
@pytest.mark.parametrize("p", [.04, .37])
@pytest.mark.parametrize("letter", ["D", None])
def test_real_offer_proof_is_preserved_across_board_card_and_reprocessing(monkeypatch, p, price_guard, letter):
    monkeypatch.setenv("SCOUT_PRICE_GUARD", price_guard)
    monkeypatch.setenv("SCOUT_ONE_SIDED_LETTER", "1" if letter else "0")
    r, _ = fixture("soccer", p, "underdog", one=True)
    other, _ = fixture("soccer", .60)
    saved = copy.deepcopy(r)
    raw, fact = r["scout"], r["scout"]["offer_fact"]
    assert fact["actionable"] is False and fact["kind"] == "model_side_not_offered"
    for i, v in enumerate(adapters(r, other)):
        if i == 0:  # as_one cannot replace this native information
            assert v == saved
            continue
        s = v["scout"]
        assert v["offer"] == r["offer"] and v["history"] == r["history"]
        assert not v["slip_ok"] and s["offer_fact"] == fact
        # os-l1: the letter of the only side offered, and none where the other app's published pick on this very line is that side
        assert s["grade"] in (None, letter) and s["units"] == s["units_model"] == 0
        assert s["p_side"] == s["p_over"] == raw["p_over"]
        if p == .04:
            assert s["p_under"] is None and "model_p" not in fact
            assert "%" not in str(fact)
        else:
            assert s["p_under"] == fact["model_p"] and fact["model_side"] == "under"
        assert ge.view(v) == v or letter and not s["grade"]
    ge.reset()
    chosen = ge.for_slips("soccer", [r])[0]
    assert not chosen["slip_ok"] and not chosen["scout"]["units"] and chosen["scout"]["grade"] == letter
    payload = dict(on_side=True, scout_side="over", units=.1, grade="D", forecast_grade="Lean", forecast_p=p)
    receipt = ge.receipt("soccer", payload, r)
    assert receipt["grade"] == letter and receipt["units"] == receipt["units_model"] == 0.
    assert receipt["forecast_grade"] == "Lean" and receipt["displayed_p"] == raw["p_over"]
    assert ge.receipt("soccer", receipt, r) == receipt and payload["grade"] == "D"
    assert r == saved


@pytest.mark.parametrize("reason", ["No stake at this payout", None])
@pytest.mark.parametrize("price_guard", ["0", "1"])
def test_one_sided_zero_is_never_raised_by_another_app_or_a_second_read(monkeypatch, reason, price_guard):
    monkeypatch.setenv("SCOUT_PRICE_GUARD", price_guard)
    r, _ = fixture("soccer", .58, "underdog", one=True, grade="B")
    other, _ = fixture("soccer", .64, grade="A")
    s = r["scout"]
    s.update(units=0., units_model=0., stake_reason="Native 0U")
    s["offer_fact"] = dict(kind="one_sided", actionable=True, text="Only Over offered")
    if reason:
        s["offer_fact"]["stake"] = reason
    original = copy.deepcopy(r)
    for v in list(adapters(r, other))[1:]:
        sc = v["scout"]
        assert sc["grade"] == s["grade"] and sc["p_side"] == s["p_side"]
        assert sc["offer_fact"] == s["offer_fact"] and sc["units"] == sc["units_model"] == 0.
        assert sc["stake_reason"] == (reason or "Native 0U")
        assert v["slip_ok"] == r["slip_ok"]
        assert ge.view(v) == v
    assert not ge.for_slips("soccer", [r])[0]["slip_ok"]
    assert ge.receipt("soccer", dict(on_side=True, scout_side="over", grade="B", units=.5), r)["units"] == 0.
    assert r == original


@pytest.mark.parametrize("case", ["price", "pair", "held"])
def test_protected_single_sides_retain_source_points_only(case):
    r, _ = fixture("soccer", .4, "underdog", one=True)
    s = r["scout"]
    if case == "price":
        r["price_pending"] = True
        s.update(offer_fact=None, read_rev="price-check-old", hold={"short":"Checking price"})
    elif case == "pair":
        r["market"]["stat"] = "goalie_saves_combo"
        r["offer"]["platform"] = "prizepicks"
        s.update(read_rev="history-only", forecast_at=None, offer_fact=None, hold={"short":"No forecast"})
    else:
        s["chance_withheld"] = True
    r["point_estimate"] = dict(projection=1.9)
    original = copy.deepcopy(r)
    doc = encode(dict(record=r, forecast=dict(p_side=.4, grade="B", units=.1),
                      books=[dict(platform=r["offer"]["platform"], row_id=r["offer"]["offer_id"],
                                  p_side=.4, grade="B", units=.1)]))
    card = json.loads(ge.card_body("soccer", r["offer"]["platform"], r["offer"]["offer_id"], doc))
    for row in (card["forecast"], card["record"]["scout"], card["books"][0]):
        assert row["p_side"] is row["grade"] is None and row["units"] == 0.
    for v in (ge.view(r), ge.member_row("soccer", r), card["record"]):
        sc = v["scout"]
        assert sc["grade"] is None and sc["units"] == 0. and not v["slip_ok"]
        assert all(sc[k] is None for k in ("p_side", "p_over", "p_under", "p_push"))
        assert "model_p" not in (sc.get("offer_fact") or {}) and "%" not in str(sc["validation"])
        assert v["point_estimate"] == r["point_estimate"] and sc["projection"] == s["projection"]
        assert ge.view(v) == v
    assert r == original


def test_other_sports_both_sides_and_ladders_are_out_of_scope():
    r, _ = fixture("soccer", .4, "underdog", one=True)
    assert not ge._soccer_decision(dict(r, sport="tennis"))
    assert not ge._soccer_decision(dict(r, price_ladder_only=True))
    assert not ge._soccer_decision(dict(r, offer=dict(r["offer"], under={"offered": True})))
    r["market"]["stat"] = "goalie_saves_combo"
    r["scout"].update(offer_fact=None, grade="B")
    assert not ge._soccer_decision(r)
