"""Acceptance tests for Phase 4 Book-Beating Edge Engine:
  - sports/model/edge_signals.py (stale steam, injury cascade, blowout/script, coin-flip filter, leak guard)
  - sports/model/correlation.py (combo joint covariance, same-game correlated slip lift & negative trap)
  - sports/model/universal_projector.py (100% canonical prop coverage + GEMINI.md safety boundary)
"""
from __future__ import annotations

import pytest

from sports.model import correlation, edge_signals, prop_unlock, universal_projector


# ---------------------------------------------------------------------------
# Edge Signals
# ---------------------------------------------------------------------------

def test_stale_steam_detects_lagging_dfs_line():
    # Sharp book moved Over to -165 / +130 while DFS sits flat at 21.5
    res = edge_signals.stale_steam_edge(
        dfs_line=21.5, sharp_line=22.5, sharp_over_odds=-165, sharp_under_odds=130
    )
    assert res["stale_steam"] is True
    assert res["side"] == "over"
    assert res["line_diff"] == 1.0
    assert res["flex_ev_edge"] > 0.04

    # Efficient -110/-110 at same line is NOT stale steam
    flat = edge_signals.stale_steam_edge(
        dfs_line=21.5, sharp_line=21.5, sharp_over_odds=-110, sharp_under_odds=-110
    )
    assert flat["stale_steam"] is False


def test_injury_cascade_boosts_only_when_pregame_confirmed():
    unconfirmed = edge_signals.injury_cascade_adjustment(
        base_mean=6.0, teammate_absent_usage=0.12, teammate_absence_confirmed=False, projected_minutes_delta=5.0
    )
    assert unconfirmed["applied"] is False
    assert unconfirmed["adjusted_mean"] == 6.0

    confirmed = edge_signals.injury_cascade_adjustment(
        base_mean=6.0, teammate_absent_usage=0.12, teammate_absence_confirmed=True, projected_minutes_delta=5.0
    )
    assert confirmed["applied"] is True
    assert confirmed["adjusted_mean"] > 7.0
    assert confirmed["multiplier"] <= 1.35


def test_game_script_blowout_clips_nba_starters_and_shifts_nfl():
    nba_blowout = edge_signals.game_script_adjustment(
        sport="nba", stat="points", base_mean=28.0, spread=-14.0, is_starter=True, is_b2b=True
    )
    assert nba_blowout["applied"] is True
    assert nba_blowout["adjusted_mean"] < 25.0

    nfl_fav_rb = edge_signals.game_script_adjustment(sport="nfl", stat="rush_att", base_mean=16.0, spread=-10.0)
    nfl_fav_qb = edge_signals.game_script_adjustment(sport="nfl", stat="pass_yds", base_mean=250.0, spread=-10.0)
    assert nfl_fav_rb["adjusted_mean"] > 17.0
    assert nfl_fav_qb["adjusted_mean"] < 240.0


def test_coin_flip_filter_and_post_event_leak_guard():
    # 51% with no structural edge is flagged as coin_flip -> Pass
    cf = edge_signals.evaluate_edge(
        sport="nba", stat="points", line=22.5, base_mean=22.7, calibrated_p_best=0.51, best_side="over"
    )
    assert cf["coin_flip"] is True
    assert cf["recommended_tier"] == "Pass"

    # Strong steam + 63% gets A+
    strong = edge_signals.evaluate_edge(
        sport="nba", stat="assists", line=6.5, base_mean=7.9, calibrated_p_best=0.63, best_side="over",
        context={"sharp_line": 7.5, "sharp_over_odds": -155, "sharp_under_odds": 120},
    )
    assert strong["coin_flip"] is False
    assert strong["recommended_tier"] == "A+"
    assert "stale_steam" in strong["edge_tags"]

    # Post-event leakage raises EdgeLeakError
    with pytest.raises(edge_signals.EdgeLeakError):
        edge_signals.evaluate_edge(
            sport="nba", stat="points", line=22.5, base_mean=24.0, calibrated_p_best=0.60, best_side="over",
            context={"actual_minutes": 36.0},
        )


# ---------------------------------------------------------------------------
# Correlation Engine (Combos + Same-Game Stacking)
# ---------------------------------------------------------------------------

def test_combo_joint_covariance_widens_pra_variance_vs_independent_sum():
    res = correlation.combo_joint_projection(
        sport="nba",
        combo_stat="pra",
        component_means={"points": 24.0, "rebounds": 7.5, "assists": 6.5},
        line=36.5,
    )
    assert res["projection_mean"] == 38.0
    # Positive within-player correlations widen joint variance over naive independent sum
    assert res["joint_variance"] > res["independent_variance"]
    assert abs((res["p_over"] + res["p_under"] + res["p_push"]) - 1.0) < 1e-5
    assert res["p_over"] > 0.50


def test_same_game_correlated_slip_shows_positive_lift_and_detects_negative_trap():
    # Positive stack: QB Pass Yds Over + WR1 Rec Yds Over (same team, same game)
    pos_legs = [
        {"event_id": "nfl:g1", "sport": "nfl", "team": "KC", "stat": "pass_yds", "side": "over", "p_win": 0.56},
        {"event_id": "nfl:g1", "sport": "nfl", "team": "KC", "stat": "rec_yds", "side": "over", "p_win": 0.56},
    ]
    pos = correlation.correlated_slip_prob(pos_legs)
    assert pos["p_correlated"] > pos["p_independent"]
    assert pos["lift_pct"] > 15.0
    assert pos["has_negative_trap"] is False

    # Negative trap: Two NBA teammates both on Rebounds Over (cannibalization)
    neg_legs = [
        {"event_id": "nba:g1", "sport": "nba", "team": "BOS", "stat": "rebounds", "side": "over", "p_win": 0.56},
        {"event_id": "nba:g1", "sport": "nba", "team": "BOS", "stat": "rebounds", "side": "over", "p_win": 0.56},
    ]
    neg = correlation.correlated_slip_prob(neg_legs)
    assert neg["p_correlated"] < neg["p_independent"]
    assert neg["lift_pct"] < 0.0
    assert neg["has_negative_trap"] is True


# ---------------------------------------------------------------------------
# Universal Projector (Zero Dead Props + GEMINI.md Safety)
# ---------------------------------------------------------------------------

def test_universal_projector_covers_100_percent_of_canonical_props_and_enforces_safety(monkeypatch):
    monkeypatch.setenv("SPORTS_UNLOCK_ALL_PROPS", "1")
    all_props = prop_unlock.all_canonical_props()
    count = 0
    for league, stats in all_props.items():
        for stat in stats:
            out = universal_projector.project_prop(
                sport=league, stat=stat, line=5.5, base_mean=6.8
            )
            assert out["display_gradable"] is True
            assert out["projection_mean"] > 0
            assert 0.15 <= out["best_chance"] <= 0.85
            assert abs((out["p_over"] + out["p_under"] + out["p_push"]) - 1.0) < 1e-4
            assert out["why"]
            # Unvalidated research_only stats NEVER enter automated recommendations (GEMINI.md)
            if out["research_only"]:
                assert out["autobuild_eligible"] is False
                assert out["stake_allowed"] is False
            count += 1
    assert count >= 35
