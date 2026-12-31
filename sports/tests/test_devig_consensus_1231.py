"""Acceptance tests for Phase 5 Multi-Book Devigging Consensus & DFS +EV Engine
(sports/model/devig_consensus.py).
"""
from __future__ import annotations

import pytest

from sports.model import devig_consensus as dc


def test_all_four_devig_methods_strip_vig_and_sum_to_one():
    qo = dc.american_to_implied(-145)
    qu = dc.american_to_implied(115)
    for method in ("multiplicative", "additive", "power", "shin"):
        res = dc.devig_two_way(qo, qu, method=method)
        assert abs((res["p_over"] + res["p_under"]) - 1.0) < 1e-5
        assert res["vig_pct"] > 4.0
        assert 0.54 < res["p_over"] < 0.60

    # Power & Shin penalize longshot more than multiplicative (favorite-longshot bias)
    mult = dc.devig_two_way(dc.american_to_implied(-250), dc.american_to_implied(190), method="multiplicative")
    pwr = dc.devig_two_way(dc.american_to_implied(-250), dc.american_to_implied(190), method="power")
    assert pwr["p_over"] > mult["p_over"]


def test_sharp_consensus_weights_sharp_books_and_trims_stale_outlier():
    quotes = [
        {"book": "pinnacle", "line": 6.5, "over_odds": -145, "under_odds": 115},
        {"book": "kalshi", "line": 6.5, "p_over": 0.585},
        {"book": "fanduel", "line": 6.5, "over_odds": -140, "under_odds": 110},
        {"book": "hardrock", "line": 6.5, "over_odds": 150, "under_odds": -200},   # broken stale outlier
        {"book": "draftkings", "line": 7.5, "over_odds": -110, "under_odds": -110},  # different line -> skipped
    ]
    cons = dc.sharp_consensus(quotes, target_line=6.5, method="power")
    assert cons["available"] is True
    assert cons["books_used"] == 3
    assert "hardrock" in cons["trimmed_books"]
    assert 0.565 <= cons["fair_p_over"] <= 0.595
    # Book strip ordered by sharp weight (pinnacle first)
    assert cons["book_strip"][0]["book"] == "pinnacle"


def test_dfs_pickem_exact_breakeven_and_plus_ev_math():
    # Known mathematical break-even thresholds
    be_pp_5f = dc.breakeven_prob("prizepicks", "5_flex")
    be_pp_6f = dc.breakeven_prob("prizepicks", "6_flex")
    be_pp_2p = dc.breakeven_prob("prizepicks", "2_power")
    be_ud_3s = dc.breakeven_prob("underdog", "3_standard")

    assert abs(be_pp_5f - 0.5425) < 0.002
    assert abs(be_pp_6f - 0.5421) < 0.002
    assert abs(be_pp_2p - 0.5774) < 0.001
    assert abs(be_ud_3s - 0.5503) < 0.001

    # 58.5% leg on PrizePicks 5-Pick Flex is strongly +EV
    ev = dc.dfs_pickem_ev(0.585, platform="prizepicks", slip_type="5_flex")
    assert ev["is_plus_ev"] is True
    assert ev["ev_pct"] > 15.0
    assert ev["edge_vs_breakeven_pct"] > 4.0
    assert ev["quarter_kelly_units"] > 0.0

    # 51% coin flip is strictly -EV
    neg = dc.dfs_pickem_ev(0.51, platform="prizepicks", slip_type="5_flex")
    assert neg["is_plus_ev"] is False
    assert neg["ev_pct"] < 0.0
    assert neg["quarter_kelly_units"] == 0.0


def test_double_confirmed_edge_requires_both_sharp_ev_and_model_agreement():
    quotes = [
        {"book": "pinnacle", "line": 22.5, "over_odds": -145, "under_odds": 115},
        {"book": "kalshi", "line": 22.5, "p_over": 0.58},
        {"book": "fanduel", "line": 22.5, "over_odds": -138, "under_odds": 108},
    ]
    # Sharp consensus says Over ~57.5% (+EV on 5_flex), bottom-up model says Over 59% -> Double Confirmed
    confirmed = dc.evaluate_dfs_ev_prop(
        dfs_line=22.5, quotes=quotes, platform="prizepicks", slip_type="5_flex", model_p_over=0.59
    )
    assert confirmed["available"] is True
    assert confirmed["best_side"] == "over"
    assert confirmed["ev"]["is_plus_ev"] is True
    assert confirmed["double_confirmed"] is True

    # If bottom-up model disagrees (Over only 48%), NOT double confirmed
    disagree = dc.evaluate_dfs_ev_prop(
        dfs_line=22.5, quotes=quotes, platform="prizepicks", slip_type="5_flex", model_p_over=0.48
    )
    assert disagree["ev"]["is_plus_ev"] is True
    assert disagree["double_confirmed"] is False
