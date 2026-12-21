"""The member correction cannot restore a side scrubbed by the raw reliability check."""
from copy import deepcopy

import pytest

import workspace_expansion as wx
from offer_contracts import expansion_px as px, expansion_reliability as rel
from tests.test_expansion_main_board import forecast_key, source
from tests.test_expansion_reliability import case


def fixture(sport, probability, side, *, single=True):
    doc = source(sport)
    o, facts, f = case(sport, doc, probability, side=side, single=single, push=.2)
    o["stat"] = f["stat"] = "saves" if sport == "soccer" else "sets_won"
    assert (sport, f["stat"], f["scope"]) in px.WV
    f["grade"] = "Lean"
    return o, facts, f, doc


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
@pytest.mark.parametrize("side", ["over", "under"])
@pytest.mark.parametrize("published", [False, True])
def test_original_inverse_remains_withheld_on_raw_and_publication_paths(sport, side, published, monkeypatch):
    monkeypatch.setenv("EXPANSION_RELIABILITY", "1")
    monkeypatch.setenv("EXPANSION_PX1", "1")
    o, facts, f, doc = fixture(sport, .04, side)
    original = deepcopy(f)
    opposite = "under" if side == "over" else "over"
    forecasts = (rel.publication(doc) if published else doc)["forecasts"]
    issued = forecasts[forecast_key(o)]
    if published:
        assert "p_" + opposite not in issued
        assert not wx._forecast(dict(o, sides={"over": {}, "under": {}}), facts, forecasts)
    member = wx._forecast(o, facts, forecasts)
    assert member["px"] == px.VERSION and .15 < member["p_side"] < .5
    assert member["p_push"] == f["p_push"] and member["id"] == original["id"]
    record = wx._record(o, facts, member)
    s = record["scout"]
    assert s["p_" + opposite] is None
    assert s["p_" + side] == pytest.approx(member["p_side"])
    assert not s["offer_fact"]["actionable"] and s["offer_fact"]["chance_withheld"]
    assert "model_p" not in s["offer_fact"] and "%" not in s["offer_fact"]["label"]
    assert f == original
    assert px.correct(member, lambda p: "A") is member


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_valid_both_sides_and_raw_extreme_holds_are_unchanged(sport, monkeypatch):
    monkeypatch.setenv("EXPANSION_RELIABILITY", "1")
    monkeypatch.setenv("EXPANSION_PX1", "1")
    for chance in (.60, .96):
        o, facts, f, doc = fixture(sport, chance, "over", single=False)
        for path in (doc, rel.publication(doc)):
            member = wx._forecast(o, facts, path["forecasts"])
            s = wx._record(o, facts, member)["scout"]
            if chance < .65:
                assert .5 < s["p_over"] < chance
                assert s["p_under"] == pytest.approx(1 - s["p_over"])
                assert not rel.inverse(member)
            else:
                assert s["p_over"] is None and s["p_under"] is None and s["p_side"] is None
                assert s["units"] == 0 and s["grade"] == "Lean"
                assert s["projection"] == f["projection"]


def test_raw_hold_stays_on_with_display_rollback_or_already_redacted_input(monkeypatch):
    monkeypatch.setenv("EXPANSION_RELIABILITY", "1")
    o, facts, f, doc = fixture("soccer", .04, "over")
    public = rel.publication(doc)
    for correction, reliability in (("0", "1"), ("1", "0")):
        monkeypatch.setenv("EXPANSION_PX1", correction)
        monkeypatch.setenv("EXPANSION_RELIABILITY", reliability)
        member = wx._forecast(o, facts, public["forecasts"])
        assert wx._record(o, facts, member)["scout"]["p_under"] is None
    monkeypatch.setenv("EXPANSION_PX1", "0")
    assert not rel.inverse(f)


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
