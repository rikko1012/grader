"""px-2 (offer_contracts/expansion_px.py): outfield fantasy score and shots assisted on PrizePicks, 0.44 of the log-odds."""
import copy
import math

import pytest

import workspace_expansion as wx
from offer_contracts import expansion_px as px, expansion_reliability as rel
from tests.test_expansion_main_board import forecast_key, source
from tests.test_expansion_reliability import case

LETTER = lambda p: "B" if p >= .577 else None
STATS = ["fantasy_outfield", "shots_assisted"]


def _f(p=.70, side="over", **k):
    po = p if side == "over" else 1 - p
    return {"id": "x", "sport": "soccer", "stat": "fantasy_outfield", "scope": "full_game", "line": 4.5, "side": side, "platform": "prizepicks",
            "p_over": po, "p_under": 1 - po, "p_push": 0.0, "p_side": p, "projection": 6.53, "range80": [3, 9], "sample": 9, "grade": "A",
            "units": 0.0, "model_version": rel.COMPONENTS, **k}


@pytest.mark.parametrize("stat", STATS)
@pytest.mark.parametrize("side", ["over", "under"])
def test_the_chance_is_drawn_in_and_nothing_else_moves(stat, side):
    f = _f(side=side, stat=stat)
    keep = copy.deepcopy(f)
    o = px.correct(f, LETTER, "standard", True)
    assert f == keep and o["px"] == "px-2" and o["side"] == side
    assert o["p_side"] == pytest.approx(.592138, abs=1e-6) == pytest.approx(1 / (1 + math.exp(-.44 * math.log(.7 / .3))), abs=1e-6)
    assert (o["projection"], o["range80"], o["grade"]) == (6.53, [3, 9], "B")
    assert px.correct(o, LETTER, "standard", True) is o                    # never twice
    assert px.correct(_f(.60, side, stat=stat), LETTER, "standard", True)["grade"] == "Lean"       # 54.5%: under PrizePicks' break-even
    assert px.correct(_f(.70, side, stat=stat, grade="Lean"), lambda p: "A+", "standard", True)["grade"] == "Lean"


def test_what_is_left_alone(monkeypatch):
    for f, kind, both in ((_f(platform="underdog"), "standard", True), (_f(), "goblin", True), (_f(), None, True), (_f(), "standard", False),
                          (_f(scope="first_half"), "standard", True), (_f(.85), "standard", True), (_f(.93, "under"), "standard", True),
                          (_f(letter_basis="chance_payout_unknown"), "standard", True), (_f(model_version=rel.COUNT), "standard", True),
                          *((_f(stat=s), "standard", True) for s in ("shots", "shots_on_target", "clearances", "crosses", "goals_assists"))):
        assert px.correct(f, LETTER, kind, both) is f, (f["stat"], f["platform"], kind, both, f["p_side"])
    for name in ("EXPANSION_PX2", "EXPANSION_PX1"):
        monkeypatch.setenv(name, "0")
        f = _f()
        assert px.correct(f, LETTER, "standard", True) is f
        monkeypatch.delenv(name)
    count = _f(.6, stat="tackles", model_version=rel.COUNT)                # px-1's own groups stay as they are, with px-2 off too
    monkeypatch.setenv("EXPANSION_PX2", "0")
    assert px.correct(count, LETTER)["px"] == "px-1"


@pytest.mark.parametrize("stat", STATS)
def test_the_member_row_carries_it_and_the_extreme_hold_stays(stat):
    def rec(p, **k):
        doc = source("soccer")
        o, facts, f = case("soccer", doc, p, app="prizepicks", **k)
        o["stat"] = f["stat"] = stat
        o["variant"] = "standard"
        f.update(platform="prizepicks", model_version=rel.COMPONENTS, projection=2.31)
        doc["forecasts"] = {forecast_key(o): f}
        m = wx._forecast(o, facts, doc["forecasts"])
        return f, m, wx._record(o, facts, m)["scout"]
    f, m, s = rec(.70)
    assert m["px"] == "px-2" and s["p_side"] == pytest.approx(.592138, abs=1e-6) and s["side"] == "over" and s["projection"] == 2.31
    assert f["p_side"] == .70 and m["id"] == f["id"]                       # the stored forecast stays raw
    f, m, s = rec(.88)
    assert "px" not in m and s["p_side"] is None and s["grade"] == "Lean"  # 85% and more: no chance shown, as before
    f, m, s = rec(.70, single=True)
    assert "px" not in m and m["p_side"] == .70


def test_the_card_never_says_the_projection_was_moved():
    assert px.VERSION_PARTS != px.VERSION                                  # workspace_expansion.line_doc writes that sentence for px-1 only
