"""Model bands describe probability only, across the actual member snapshot and HTTP card."""
import pytest

from gradecore import policy, new_sports_protocol as protocol
from tests.test_workspace_newsports_1211 import member
from tests.test_workspace_all_sports import API, env  # noqa: F401
from tests.test_workspace_api import call
from tests.test_workspace_newsports_1211 import _job, fresh, ns, offer, recs, recheck, wire, codes  # noqa: F401


def candidate(sport, stat, scope, p_over=.54, p_under=.36, p_push=.10):
    return {"policy": {"policy": "ns-gp-1", "letters": False, "stake_units": 0, "slip_ok": False,
                       "chances": {"over": p_over / (1-p_push), "under": p_under / (1-p_push)}},
            "offer": {"sport": sport, "platform": "prizepicks", "sides": {"over": {}, "under": {}},
                      "variant": "standard", "stat": stat, "scope": scope},
            "forecast": {"version": protocol.MODEL_VERSION, "artifact_sha256": protocol.MODEL_ARTIFACT_SHA256,
                         "sample": 10, "projection": 12.3, "p_over": p_over, "p_under": p_under, "p_push": p_push}}


@pytest.mark.parametrize("sport,stat,scope", [
    ("wnba", "points", "full_game"), ("cbb", "rebounds", "full_game"), ("cfb", "pass_att", "full_game"),
    ("nhl", "shots_on_goal", "full_game"), ("mlb", "hits", "full_game"),
    ("valorant", "kills", "maps1_2"), ("cod", "kills", "map1")])
def test_bands_use_conditional_forecast_and_keep_cutoffs(sport, stat, scope):
    row = candidate(sport, stat, scope)
    assert member._model_band(sport, row) == policy.letter_for(.60) == "B+"
    for p in (.52, .55, .58499, .585, .62, .66, .72):
        assert member._model_band(sport, candidate(sport, stat, scope, 1-p, p, 0)) == policy.letter_for(p)
    row["offer"]["sides"].pop("over")
    assert member._model_band(sport, row) is None


@pytest.mark.parametrize("section,key,value", [
    ("policy", "hold", True), ("forecast", "chance_withheld", True), ("policy", "reliability", "hold"),
    ("policy", "letters", True), ("policy", "stake_units", 1), ("policy", "chances", {"over": .99}),
    ("offer", "stat", "fantasy_score"), ("offer", "scope", "map1"), ("offer", "variant", "goblin"),
    ("forecast", "p_over", float("nan")), ("forecast", "p_under", .31), ("forecast", "sample", 0),
    ("forecast", "version", "wrong"), ("forecast", "artifact_sha256", "wrong"), ("forecast", "shown_model", "wrong")])
def test_no_band_for_malformed_or_ineligible_data(section, key, value):
    row = candidate("cbb", "points", "full_game")
    row[section][key] = value
    assert member._model_band("cbb", row) is None


def test_mw_uses_current_chance_and_excludes_uncertain_roster():
    row = candidate("mlb", "hits", "full_game")
    row["forecast"].update(shown_model="mw-1", base={"p_over": .82})
    assert member._model_band("mlb", row) == "B+"
    assert member._model_band("mlb", dict(row, inferred_roster=True)) is None
    assert member._model_band("mlb", candidate("mlb", "hits", "full_game", .5, .5, 0)) is None


def test_board_card_rollback_and_no_slip(ns, monkeypatch):
    monkeypatch.setenv("SCOUT_MODEL_BANDS", "1")
    joined = offer("wnba", "joined")
    missing = offer("wnba", "missing", stat="rebounds")
    _job(ns, monkeypatch, "wnba", [joined, missing], [(joined, .65)])
    rows = {r["market"]["stat"]: r for r in recs(ns, "wnba").values()}
    assert "model_grade" not in rows["rebounds"]["scout"]
    rec = rows["points"]
    sc = rec["scout"]
    assert sc["model_grade"] == "A-" and sc["grade"] is None and sc["units"] is None
    assert sc["hold"]["short"] == "Model estimate" and not rec["slip_ok"]
    rid = rec["offer"]["offer_id"]
    status, card = call(ns, "GET", API + f"line?sport=wnba&book=prizepicks&id={rid}")
    assert status == 200 and card["record"]["scout"]["model_grade"] == "A-"
    assert card["forecast"]["grade"] is None
    leg = wire(rec, "over")
    status, check = recheck(ns, [leg])
    assert status == 200 and "no_forecast" in codes(check, leg)
    monkeypatch.setenv("SCOUT_MODEL_BANDS", "0")
    fresh()
    assert recs(ns, "wnba")[rid]["scout"] == {k: v for k, v in sc.items() if k != "model_grade"}



def test_description_only_uses_checked_finite_chances_and_preserves_policy_cuts():
    from gradecore import new_sports_policy as gate
    for invalid in (None, True, '0.61', 0.0, 0.5, float('nan'), float('inf'), 1.0, 1.12, 10**400):
        assert gate.estimate_band(invalid) is None
    for p in (0.5000001, 0.55, 0.61, 0.67, 0.71, 0.79, 0.89, 0.999):
        assert gate.estimate_band(p) == policy.letter_for(p)


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) letters the cohorts these bands describe (letter + chance at 0U, never a leg). These tests pin
    the rollback GRADE_ALL_OPEN=0 = the bands exactly as shipped; tests/test_grade_all_1221.py covers bands + ga-1 together."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
