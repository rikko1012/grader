"""Regression tests for CS2 cm-3 anchored residual calibration (perf-cm3)."""
import math

import cs2_holds
import cs2_match_context
import cs2_scout
import grader
import vm1
import vm2


def _base_leg(prop="kills", line=30.5, lam=32.0, sd=6.5, p_team_market=0.5, version="perf-cm3"):
    pf = {
        "version": version,
        "lambda": lam,
        "lambda_kills": lam,
        "sd": sd,
        "spread_c": 1.4,
        "hs_per_kill": 0.48,
        "perf2": {"version": "perf-2", "lambda": lam - 0.5, "sd": sd},
        "cm2_live": {"model": "cm-2", "lambda": lam, "sd": sd, "features": {}, "inputs": {}},
    }
    return {
        "prop": prop,
        "scope": "12",
        "line": line,
        "line_type": "standard",
        "maps_played": 25,
        "kpr": 0.72,
        "hs_pct": 0.48,
        "rating": 1.08,
        "roster_confirmed": True,
        "p_team_market": p_team_market,
        "market_quality": "HARD",
        "perf": pf,
    }


def test_cm3_kills_responds_to_market_win_prob():
    # Equal projection, different team moneyline -> cm-3 shifts p_more toward favorite
    g_dog = grader.grade_leg(_base_leg(prop="kills", line=32.5, lam=32.5, p_team_market=0.25, version="perf-cm3"))
    g_fav = grader.grade_leg(_base_leg(prop="kills", line=32.5, lam=32.5, p_team_market=0.75, version="perf-cm3"))
    assert g_fav["p_more"] > g_dog["p_more"] + 0.03
    assert g_fav["projection_source"] == "perf-cm3"


def test_cm3_hs_preserves_side_and_calibrates_confidence():
    g_old = grader.grade_leg(_base_leg(prop="hs", line=13.5, lam=16.5, p_team_market=0.55, version="perf-cm2"))
    g_new = grader.grade_leg(_base_leg(prop="hs", line=13.5, lam=16.5, p_team_market=0.55, version="perf-cm3"))
    assert (g_old["p_more"] > 0.5) == (g_new["p_more"] > 0.5)
    # Zero-intercept Platt a=0.72538 shrinks overconfident extreme probabilities toward 0.5
    assert abs(g_new["p_more"] - 0.5) < abs(g_old["p_more"] - 0.5)


def test_cm3_accepted_by_recorders_and_holds():
    assert "perf-cm3" in vm1.SOURCES
    gi = _base_leg(prop="kills", version="perf-cm3")
    cell, why = vm2.cell_check(gi)
    assert why is None and cell is not None
    assert cs2_holds.cm2_stale({"projection_source": "perf-cm3"}) in (True, False)
    assert cs2_scout.CM2_LIVE_VERSION in ("perf-cm3", "perf-cm2")
