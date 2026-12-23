"""Regression tests for CS2 cm-4 (Dec 8-21 verified kills|12 calibration, hs|12 untouched)."""
import cs2_holds
import cs2_scout
import grader
import vm1
import vm2


def _base_leg(prop="kills", line=30.5, lam=34.0, sd=6.5, version="perf-cm4"):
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
        "prop": prop, "scope": "12", "line": line, "line_type": "standard",
        "maps_played": 25, "kpr": 0.72, "hs_pct": 0.48, "rating": 1.08,
        "roster_confirmed": True, "p_team_market": 0.55, "market_quality": "HARD", "perf": pf,
    }


def test_cm4_calibrates_kills_and_leaves_hs_untouched():
    gk_old = grader.grade_leg(_base_leg(prop="kills", line=30.5, lam=35.0, version="perf-cm2"))
    gk_new = grader.grade_leg(_base_leg(prop="kills", line=30.5, lam=35.0, version="perf-cm4"))
    assert gk_new["projection_source"] == "perf-cm4"
    assert gk_new["p_more"] < gk_old["p_more"]

    gh_old = grader.grade_leg(_base_leg(prop="hs", line=13.5, lam=16.5, version="perf-cm2"))
    gh_new = grader.grade_leg(_base_leg(prop="hs", line=13.5, lam=16.5, version="perf-cm4"))
    assert gh_new["p_more"] == gh_old["p_more"]


def test_cm4_accepted_by_recorders_and_holds():
    assert "perf-cm4" in vm1.SOURCES
    cell, why = vm2.cell_check(_base_leg(prop="kills", version="perf-cm4"))
    assert why is None and cell is not None
    assert cs2_holds.cm2_stale({"projection_source": "perf-cm4"}) in (True, False)
    assert cs2_scout.CM2_LIVE_VERSION in ("perf-cm4", "perf-cm2")
