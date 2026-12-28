"""Numerical invariants, recorded receipts, and fail-closed model controls."""
from copy import deepcopy
from itertools import combinations
import json
import math
from pathlib import Path
import random
import statistics

import pytest

from sports.model import correlation as c


@pytest.fixture(autouse=True)
def opt_in(monkeypatch):
    monkeypatch.setenv("SPORTS_CORRELATION_ENGINE","1")


def saved(team):
    path = Path(__file__).parent / "fixtures" / f"phase4_{team}_1228.json"
    data = json.loads(path.read_bytes())
    return data.pop("targets"), data


def research_only(result):
    assert result["research_only"] is True
    assert all(result[k] is False for k in ("display_gradable", "autobuild_eligible", "stake_allowed"))
    assert not set(result).intersection({"grade", "units", "stake", "expected_return", "payout"})


@pytest.mark.parametrize("switch",[None, "0", "false", "unexpected"])
def test_off_even_with_complete_inputs(monkeypatch,switch):
    legs, kw = saved("bkn")
    means = kw.pop("component_means")
    if switch is None:
        monkeypatch.delenv("SPORTS_CORRELATION_ENGINE")
    else:
        monkeypatch.setenv("SPORTS_CORRELATION_ENGINE",switch)
    for result in (c.correlated_slip_prob(legs, **kw),
                   c.combo_joint_projection("nba","pra",means,31.5,target=legs[0],**kw)):
        assert result["reason"] == "disabled"
        assert not result["available"] and not result["model_available"]
        assert result["p_correlated"] is result["p_over"] is result["has_negative_trap"] is None
        research_only(result)


def test_archived_bkn_same_game_reverse_side_and_trap():
    legs, kw = saved("bkn")
    kw.pop("component_means")
    baseline = deepcopy((legs,kw))
    a = c.correlated_slip_prob(legs, **kw)
    assert a["model_available"] and a["n_games"] == 11 and a["all_hit_games"] == 4
    assert a["has_negative_trap"] is False
    assert a["p_independent"] == pytest.approx(.264918902193)
    assert a["p_correlated"] == pytest.approx(.30972726323567273, abs=1e-12)
    pair, = a["pair_correlations"]
    assert pair["phi"] == pytest.approx(.06900655593423544)
    assert pair["rho"] == pytest.approx(.27831508289054463)
    assert pair["p_joint"] == a["p_correlated"]
    assert pair["pair_ratio"] == pytest.approx(1 + a["lift_pct"]/100)
    rev = c.correlated_slip_prob(legs[::-1], observations=kw["observations"][::-1], as_of=kw["as_of"])
    assert rev["p_correlated"] == a["p_correlated"]
    assert rev["pair_correlations"] == a["pair_correlations"]
    assert rev["leg_hits"] == a["leg_hits"][::-1]
    b = c.correlated_slip_prob([legs[0],dict(legs[1],side="under",p_win=1-legs[1]["p_win"])],**kw)
    assert b["has_negative_trap"] and b["pair_correlations"][0]["negative_trap"]
    assert b["lift_pct"] < 0 and b["pair_correlations"][0]["rho"] == -pair["rho"]
    assert a["p_correlated"] + b["p_correlated"] == pytest.approx(legs[0]["p_win"], abs=1e-12)
    assert (legs,kw) == baseline
    for x in (a,b,rev):
        research_only(x)


def test_real_nba_variance_and_whole_line_partition():
    legs, kw = saved("bkn")
    means = kw.pop("component_means")
    def run(line, vals=None):
        return c.combo_joint_projection("nba", "pra", means, line, vals, target=dict(legs[0],line=line), **kw)
    a = run(31.5)
    assert a["model_available"] and a["n_games"] == 15 and a["projection_mean"] == pytest.approx(33.8)
    assert a["independent_variance"] == pytest.approx(37.47619047619)
    assert a["joint_variance"] == pytest.approx(23.742857142857)
    assert a["p_push"] == 0 and a["p_over"] + a["p_under"] == pytest.approx(1)
    whole = run(32)
    assert whole["p_over"] == run(32.5)["p_over"] and whole["p_under"] == a["p_under"]
    assert whole["p_push"] > 0
    assert sum(whole[k] for k in ("p_over","p_under","p_push")) == pytest.approx(1)
    assert run(0)["p_under"] == 0
    stats = [p["stats"] for g in kw["observations"] for p in g["players"] if p["player_id"] == legs[0]["player_id"]]
    doubled = run(31.5,{k: 4*statistics.variance(s[k] for s in stats) for k in means})
    assert doubled["observed_joint_variance"] == a["joint_variance"]
    assert doubled["joint_variance"] == pytest.approx(4*a["joint_variance"])
    assert doubled["p_over"] < a["p_over"]
    research_only(doubled)


@pytest.mark.parametrize("idx,n,expected", [(0,4,2252.25),(1,6,2928.8)])
def test_archived_car_both_nfl_combo_variances(idx,n,expected):
    legs, kw = saved("car")
    t = legs[idx]
    stats = [p["stats"] for g in kw["observations"] for p in g["players"] if p["player_id"] == t["player_id"]]
    means = {k: statistics.mean(s[k] for s in stats) for k in stats[0]}
    a = c.combo_joint_projection("nfl", t["stat"], means, t["line"], target=t, **kw)
    assert a["model_available"] and a["n_games"] == n
    assert a["joint_variance"] == expected == statistics.variance(sum(s.values()) for s in stats)
    assert a["joint_variance"] == pytest.approx(a["independent_variance"]+2*a["covariance"][0]["value"])
    assert a["p_push"] == 0 and 0 < a["p_over"] < 1
    research_only(a)


@pytest.mark.parametrize("change", [
    {"p_win":None}, {"p_win":False}, {"p_win":float("nan")}, {"p_win":1.0}, {"p_win":0},
    {"p_basis":"conditional"}, {"p_push":.1}, {"line":21,"p_push":.7}, {"p_push":True},
    {"p_push":-1}, {"p_win":"0.56"}
])
def test_invalid_marginals_never_manufacture_independence_or_trap(change):
    legs, kw = saved("bkn")
    kw.pop("component_means")
    legs[0].update(change)
    a = c.correlated_slip_prob(legs,**kw)
    assert a["available"] and not a["model_available"]
    assert a["p_correlated"] is a["p_independent"] is a["has_negative_trap"] is None
    research_only(a)


def test_whole_line_unconditional_win_includes_push_in_denominator():
    legs, kw = saved("bkn")
    kw.pop("component_means")
    legs[0].update(line=32,p_win=.45,p_push=.1)
    a = c.correlated_slip_prob(legs,**kw)
    assert a["p_independent"] == pytest.approx(.45*legs[1]["p_win"])
    assert 0 < a["p_correlated"] <= .45
    research_only(a)


@pytest.mark.parametrize("var", [False,0,-1,None,float("inf"),float("nan"),"3"])
def test_bad_input_variance_has_no_scenario(var):
    legs, kw = saved("bkn")
    means = kw.pop("component_means")
    a = c.combo_joint_projection("nba","pra",means,31.5,
                                 dict(points=var,assists=2,rebounds=3),target=legs[0],**kw)
    assert a["available"] and not a["model_available"]
    assert a["projection_mean"] is a["p_under"] is a["p_over"] is None


def equicorr(n,rho):
    return [[1 if i==j else rho for j in range(n)] for i in range(n)]


@pytest.mark.parametrize("n",range(2,7))
def test_gaussian_equicorrelation_and_independence(n):
    # At rho=.5 P(all below zero) is E[Phi(Z)^n], Z standard normal.
    assert c._gaussian_joint([.5]*n,equicorr(n,.5)) == pytest.approx(1/(n+1),abs=1e-12)
    assert c._gaussian_joint([.46]*n,equicorr(n,0)) == pytest.approx(.46**n,abs=1e-12)


def test_pair_limits():
    assert c._gaussian_joint([.7,.5],equicorr(2,1)) == .5
    assert c._gaussian_joint([.7,.5],equicorr(2,-1)) == pytest.approx(.2)
    assert c._gaussian_joint([.5,.5],equicorr(2,-.5)) == pytest.approx(1/6)


def test_former_six_leg_counterexample_keeps_subset_bounds():
    # Regression matrix from the discarded fixed table, never production inputs.
    r = [[1 if i==j else .34 if i//3==j//3 else .38 for j in range(6)] for i in range(6)]
    p = [c._gaussian_joint([.56]*n,[row[:n] for row in r[:n]]) for n in range(2,7)]
    assert p == sorted(p, reverse=True)
    assert p[-1] == pytest.approx(.13802731238241056,abs=1e-10)


def test_signed_six_leg_against_independent_one_factor_integral():
    p = [.37,.43,.55,.87,.33,.72]
    beta = [.51,.6,-.34,.21,.43,.69]
    r = [[1 if i==j else a*b for j,b in enumerate(beta)] for i,a in enumerate(beta)]
    # X_i = beta_i Z + sqrt(1-beta_i**2) epsilon_i. Independently integrate
    # the product of conditional marginal CDFs against standard normal Z.
    normal = statistics.NormalDist()
    terms = [(normal.inv_cdf(p_i),b,math.sqrt(1-b*b)) for p_i,b in zip(p,beta)]
    def density(z):
        return normal.pdf(z) * math.prod(normal.cdf((x-b*z)/s) for x,b,s in terms)
    integral = math.fsum(density(i/100) for i in range(-900,901))/100
    assert c._gaussian_joint(p,r) == pytest.approx(integral,abs=1e-11)


@pytest.mark.parametrize("r", [
    [[1,2],[2,1]], [[1,0],[.1,1]], [[1,.2],[.2,.9]], [[1,float("nan")],[float("nan"),1]],
    equicorr(3,-.9), equicorr(3,1), [[1,1],[1,1],[1,1]], equicorr(7,.2), equicorr(1,0)
])
def test_bad_correlation_matrix_is_never_projected_or_substituted(r):
    with pytest.raises(ValueError):
        c._gaussian_joint([.53]*len(r),r)


def test_full_six_leg_api_determinism_monotonicity_and_rank_failure():
    rng = random.Random(107)
    legs, kw = saved("bkn")
    kw.pop("component_means")
    legs = [dict(legs[0], player_id=f"id{i}",stat="points",p_win=.45+.03*i,side="over" if i%2 else "under")
            for i in range(6)]
    for g in kw["observations"]:
        g["players"] = [dict(player_id=l["player_id"], team_id="BKN", played=True,
                             stats={"points":rng.randrange(12,40)}) for l in legs]
    a = c.correlated_slip_prob(legs,**kw)
    assert a["model_available"] and len(a["pair_correlations"]) == 15
    assert a["p_correlated"] == c.correlated_slip_prob(legs[::-1],**kw)["p_correlated"]
    assert a["has_negative_trap"]
    for n in range(2,6):
        for subset in combinations(legs,n):
            assert 0 <= a["p_correlated"] <= c.correlated_slip_prob(subset,**kw)["p_correlated"]
    for g in kw["observations"]:
        g["players"][1]["stats"] = g["players"][0]["stats"].copy()
    bad = c.correlated_slip_prob(legs,**kw)
    assert bad["model_reason"] == "singular_or_non_psd_matrix"
    assert bad["p_correlated"] is bad["has_negative_trap"] is None
    for g in kw["observations"]:
        g["players"][1]["stats"]["points"] = 4
    assert c.correlated_slip_prob(legs,**kw)["model_reason"] == "constant_outcome"
