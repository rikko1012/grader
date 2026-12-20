"""Synthetic CS2 fixtures. No live odds, provider calls or forecast writes."""
from copy import deepcopy
import json
import math
from types import SimpleNamespace

import pytest

import cm2
import cs2_match_context as context
import cs2_scout
import grader
from tests.test_audit13_grader import _base


@pytest.fixture(autouse=True)
def defaults(monkeypatch):
    monkeypatch.delenv("CS2_MATCH_CONTEXT", raising=False)


def sample(prop="kills", penalty=-.125):
    fit = cm2.FIT
    features = list(fit["mean"])
    # Both opponent terms matter. Together their log effect is the given penalty.
    for i, weight in ((2, .2), (13, .8)):
        features[i] += weight * penalty * fit["std"][i] / fit["coef"][i]
    base = cm2.forecast(features, 25.5)
    kills = base["lambda"]
    share = .5 if prop == "hs" else 1.
    d = _base(prop=prop, scope="12", line=13.5 if prop == "hs" else 25.5,
              p_team_market=.5, market_quality="HARD",
              odds_provenance={"selected": "thunderpick", "quote_age_s": 20, "p_team": .5})
    d["perf"].update({"version": "perf-cm2", "lambda_kills": kills, "lambda": share * kills,
                      "sd": base["sd"] * math.sqrt(share), "hs_per_kill": share,
                      "spread_c_kills": fit["spread_c"], "cm2_live": {
                          "model": "cm-2", "lambda": kills, "features": features}})
    return d


@pytest.mark.parametrize("prop", ["kills", "hs"])
def test_live_inputs_adjust_only_the_new_forecast(monkeypatch, prop):
    prior = sample(prop)
    original = deepcopy(prior)
    pb = dict(overall={"maps_played": 60, "kpr": .70, "hs_pct": 50., "rating": 1.05},
              per_map=[], teammate_ratings={}, is_igl=False, sniping_equiv=0,
              days_since_last_map=3, is_standin=False, roster_confirmed=True, on_listed_team=True)
    args = SimpleNamespace(web=True, prop=prop, scope="12", line=prior["line"], line_type="standard")
    odds = dict(found=True, book="thunderpick", team_ml=-110, opp_ml=-110,
                team_prob=.5, provenance=prior["odds_provenance"])
    monkeypatch.setattr(cs2_scout, "_perf_input", lambda *_: prior["perf"])
    monkeypatch.setattr(cs2_scout, "hltv_first_gates", lambda *_: None)
    monkeypatch.setattr(cs2_scout, "_mapping_rev", lambda: "fixture")
    d = cs2_scout.grader_inputs(pb, args, odds)
    pf = d["perf"]
    assert pf["lambda_kills"] == pytest.approx(prior["perf"]["lambda_kills"] * 1.05)
    assert pf["lambda"] == pytest.approx(prior["perf"]["lambda"] * 1.05)
    assert pf["sd"] == pytest.approx(prior["perf"]["sd"] * math.sqrt(1.05))
    assert pf["cm2_live"] == prior["perf"]["cm2_live"]
    assert prior == original
    old = grader.grade_leg(dict(d, perf=prior["perf"]))
    new = grader.grade_leg(d)
    assert new["p_more"] > old["p_more"]
    assert new["lambda_final"] > old["lambda_final"]
    assert new["detail"]["market_effect"]["projection"]
    assert new["detail"]["market_in_projection"] and not old["detail"]["market_in_projection"]
    assert not old["detail"]["market_effect"]["projection"]
    if prop == "hs":
        assert new["dist"]["lam_kills"] == pf["lambda_kills"]
    else:
        assert new["dist"]["lam"] == pytest.approx(pf["lambda"], abs=.0001)
    # Re-reading a saved forecast never compounds the adjustment.
    restored = json.loads(json.dumps(d))
    before = deepcopy(restored)
    context.apply(restored)
    assert restored == before
    assert grader.grade_leg(restored)["p_more"] == new["p_more"]
    monkeypatch.setenv("CS2_MATCH_CONTEXT", "0")
    assert cs2_scout.grader_inputs(pb, args, odds)["perf"] == prior["perf"]
    assert grader.grade_leg(restored)["p_more"] == new["p_more"]


@pytest.mark.parametrize("field,value", [
    ("scope", "1"), ("scope", "123"), ("prop", "assists"), ("market_quality", "NONE"),
    ("p_team_market", None), ("p_team_market", "0.5"), ("p_team_market", math.nan),
    ("p_team_market", .30), ("p_team_market", .70), ("hltv_transient", True),
    ("odds_provenance", None), ("odds_provenance.selected", "manual"),
    ("odds_provenance.blip", True), ("odds_provenance.quote_age_s", None),
    ("odds_provenance.quote_age_s", -1), ("odds_provenance.quote_age_s", 901),
    ("perf.version", "perf-2"), ("perf.cm2_live", {}), ("perf.lambda_kills", 10),
    ("perf.error", "unavailable"), ("perf.cm2_live.features", [0.] * 13),
])
def test_ineligible_inputs_keep_original_forecast(field, value):
    d = sample()
    *parents, key = field.split(".")
    obj = d
    for name in parents:
        obj = obj[name]
    obj[key] = value
    original = deepcopy(d)
    context.apply(d)
    assert d == original


def test_adjustment_uses_match_competitiveness_without_chasing_player_line():
    estimates = []
    for p, line in ((.5, 10.5), (.5, 40.5), (.4, 25.5), (.6, 25.5)):
        d = sample()
        d.update(p_team_market=p, line=line)
        d["odds_provenance"]["p_team"] = p
        original = d["perf"]["lambda"]
        context.apply(d)
        estimates.append(d["perf"]["lambda"] - original)
    assert estimates[0] == estimates[1]
    assert estimates[2:] == pytest.approx([estimates[0] / 2] * 2)
    d = sample(penalty=-.4)
    original = d["perf"]["lambda"]
    context.apply(d)
    assert d["perf"]["lambda"] - original == pytest.approx(2.)
    for penalty in (-.02, 0., .1):
        d = sample(penalty=penalty)
        original = deepcopy(d)
        context.apply(d)
        assert d == original


@pytest.mark.parametrize("field,val", [("result", "kept"), ("result", "failed"), ("quote_age_s", 901),
                                        ("blip", True), ("found_sig", "other"), ("transient", True),
                                        ("used_selected", "other")])
def test_live_price_recheck(field, val):
    d = sample()
    d["odds_provenance"].update(sig="one", quote_age_s=1000)
    good = dict(found_selected="thunderpick", used_selected="thunderpick", result="confirmed",
                found_sig="one", used_sig="one", quote_age_s=8)
    context.apply(d, {**good, field: val})
    assert "match_context" not in d["perf"]
    context.apply(d, good)
    assert d["perf"]["match_context"]["age_s"] == 8
