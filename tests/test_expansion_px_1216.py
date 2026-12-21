"""px-1 (offer_contracts/expansion_px.py): corrected tennis / soccer estimates in the member app."""
import copy

import pytest

from offer_contracts import expansion_px as px, expansion_reliability as rel


def _f(p=0.63, stat="games_won", scope="set1", sport="tennis", side="over", **k):
    po = p if side == "over" else 1 - p
    return {"id": "x", "sport": sport, "stat": stat, "scope": scope, "line": 4.5, "side": side, "platform": "prizepicks", "p_over": po,
            "p_under": 1 - po, "p_push": 0.0, "p_side": p, "projection": 6.5 if side == "over" else 2.5, "range80": [3, 7], "sample": 9,
            "grade": "A-", "units": 0.0, "model_version": rel.COUNT, **k}


@pytest.mark.parametrize("key", sorted(px.WV))
@pytest.mark.parametrize("side", ["over", "under"])
def test_the_side_stays_and_the_numbers_move_toward_the_line(key, side):
    f = _f(0.6, key[1], key[2], key[0], side)
    keep = copy.deepcopy(f)
    g = px.correct(f, lambda p: "B")
    assert f == keep and g["side"] == side and 0.5 < g["p_side"] < 0.6 and g["p_over"] + g["p_under"] == pytest.approx(1)
    assert (g["projection"] > 4.5) == (side == "over") and abs(g["projection"] - 4.5) < 2 and g["px"] == "px-1"
    assert g["grade"] == ("Lean" if px.WV[key][1] <= px.NO_SIGNAL else "B")


def test_a_letter_never_rises():
    assert px.correct(_f(grade="Lean"), lambda p: "A+")["grade"] == "Lean"
    assert px.correct(_f(), lambda p: None)["grade"] == "Lean"


def test_what_is_left_alone(monkeypatch):
    for f in (_f(stat="aces"), _f(letter_basis="chance_payout_unknown"), _f(model_version="expansion-components-v1"), _f(0.9)):
        assert px.correct(f, lambda p: "B") is f                      # 0.9: the reliability hold reads the raw chance
    g = px.correct(_f(), lambda p: "B")
    assert px.correct(g, lambda p: "B") is g                          # never twice
    monkeypatch.setenv("EXPANSION_PX1", "0")
    f = _f()
    assert px.correct(f, lambda p: "B") is f


def test_the_letter_rule_is_the_stored_one():
    import workspace_expansion as we
    o = {"platform": "prizepicks", "variant": "standard", "sides": {"over": {}, "under": {}}}
    assert we._letter_at(0.58, o, "over") == "B" and we._letter_at(0.56, o, "over") == "Lean"   # PrizePicks break-even 57.7%


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
