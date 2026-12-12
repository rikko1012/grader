"""Underdog standard props observed 2026-12-12. Keep periods in offer identity.

A book offering a stat does not mean we can project or settle it. The model
independently checks MARKETS and positions(), as does the member snapshot.
"""
from .. import markets

# Scorer markets are never interchangeable with total TDs or goals.
FOOTBALL = {
    **markets.UD["football"], "passing_long": "longest_completion",
    "rushing_long": "longest_rush", "receiving_long": "longest_reception",
    "rushing_tds": "rush_td", "receiving_tds": "rec_td",
    "field_goals_made": "field_goals", "extra_points_made": "extra_points",
    "kicking_points": "kicking_points", "rush_rec_tds": "rush_rec_td",
    "period_first_touchdown_scored": "first_td_scorer",
}
HOCKEY = {"power_play_points": "power_play_points", "blocked_shots": "blocked_shots",
          "period_first_goal_scorer": "first_goal_scorer"}
SEGMENTS = {"passing_yds", "passing_tds", "rushing_yds", "rushing_tds",
            "receiving_rec", "receiving_tds", "receiving_yds"}


def resolve(sport, key):
    if not isinstance(key, str):
        return None, None
    if sport == "nhl":
        return HOCKEY.get(key), "full_game"
    if sport == "cfb":
        for prefix, period in (("period_1_2_", "first_half"), ("period_1_", "q1")):
            if key.startswith(prefix):
                raw = key[len(prefix):]
                return (FOOTBALL[raw] if raw in SEGMENTS else None), period
        return FOOTBALL.get(key), "full_game"
    return None, None
