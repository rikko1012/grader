"""Board, manual receipt and Auto-build agree on the absence of a stake."""
import json
from copy import deepcopy

import pytest

import grade_every as ge
from tests.test_grade_every_1223 import on, body, row, hist, NOW


@pytest.mark.parametrize("units", ["0", "1"])
@pytest.mark.parametrize("sport", ["nba", "nfl", "soccer", "cfb"])
@pytest.mark.parametrize("native", [True, False])
def test_zero_lean_never_becomes_a_recommendation(units, sport, native, monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", units)
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")
    sc = dict(p_side=.519, p_over=.519, p_under=.481, side="over", grade="Lean",
              hold=None, units=0., forecast_at="2026-12-01T09:00:00Z", model_version="test")
    rec = row(sport=sport, app="prizepicks", scout=sc if native else None, history=hist(11,9,11.))
    before = deepcopy(rec)
    b = json.loads(ge.board_body(sport, body(rec, sport=sport)))["records"][0]
    if not native:
        assert b["scout"]["ap"] == "form"
    for out in (b, ge.member_row(sport, rec), ge.for_slips(sport, [b])[0], ge.view(b)):
        s = out["scout"]
        assert s["units"] == 0 and s["grade"] == "Lean" and s["side"] == "over"
        assert not s.get("featured") and "0U" in s["stake_reason"]
    receipt = ge.receipt(sport, dict(on_side=True, scout_side="over", units=.5,
                         grade="Lean", units_model=0.), rec)
    assert receipt["units"] == 0.
    assert before == rec


def test_cached_floors_never_cross_a_selection_policy_change(monkeypatch):
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "0")
    raw = body(row(history=hist(11,9,11.)))
    def units():
        return json.loads(ge.board_body("nba", raw))["records"][0]["scout"]["units"]
    assert units() == .5
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")
    assert units() == 0


def test_lean_keeps_positive_native_amount_and_only_proven_board_budget(monkeypatch):
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")
    rec = row(scout=dict(side="over", p_over=.52, p_under=.48, p_side=.52,
                         grade="Lean", units=.25, hold=None))
    assert ge.view(rec, now=NOW)["scout"]["units"] == .25
    raw = dict(rec, scout=dict(rec["scout"], units=0., no_stake="grade_only"))
    board = dict(rec, scout=dict(rec["scout"], stake_basis="board", units_model=0.))
    assert ge._lean_budget(board, raw)["scout"]["units"] == 0
    improved = dict(board, scout=dict(board["scout"], p_side=.59, p_over=.59, p_under=.41))
    assert ge._lean_budget(improved, raw)["scout"]["units"] == .25



def test_revisited_legacy_default_loses_pick_even_without_a_warm_board(monkeypatch):
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")
    rec = row(app="prizepicks", line=1.5, stat="blocks",
              scout=dict(ap="usual", ga="ga-1", p_side=.5075, p_over=.4925,
                         p_under=.5075, side="under", grade="Lean",
                         units=.5, units_model=0., projection=1.5, hold=None))
    for out in (ge.member_row("nba", rec), ge.for_slips("nba",[rec])[0]):
        sc = out["scout"]
        assert sc["side"] is sc["p_side"] is sc["grade"] is None
        assert sc["units"] == 0 and sc["projection"] == 1.5


def test_nested_card_stake_is_bound_to_that_quote_only(monkeypatch):
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")
    rec = row(app="prizepicks", scout=dict(grade="Lean", side="over", p_over=.51,
              p_under=.49, p_side=.51, units=.5, units_model=0., hold=None))
    rec["offer"]["revision"] = "r1"
    quote = dict(platform="prizepicks", row_id="o1", grade="Lean", units=.5, revision="r1")
    doc = dict(record=rec, forecast=dict(grade="Lean", units=.5, stake_reason="0.5U"),
               books=[quote, dict(quote, revision="r2")])
    out = json.loads(ge._card("nba", json.dumps(doc).encode()))
    assert out["record"]["scout"]["units"] == out["forecast"]["units"] == out["books"][0]["units"] == 0
    assert "0U" in out["forecast"]["stake_reason"]
    assert out["books"][1]["units"] == .5
