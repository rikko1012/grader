"""Underdog standard props observed 2026-12-12. Keep periods in offer identity.

A book offering a stat does not mean we can project or settle it. The model
independently checks MARKETS and positions(), as does the member snapshot.
"""
import re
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

# Source display terms from the December 26 physical boards. These checks can
# only refuse a conflict, never identify a market from its display text.
_TITLES = {
    "cfb": {**markets.PP["football"], "Anytime TD":"rush_rec_td", "First TD Scorer":"first_td_scorer",
            "Receiving TDs":"rec_td", "Rush TDs":"rush_td", "Longest Rush":"longest_rush",
            "Longest Reception":"longest_reception", "Longest Completion":"longest_completion",
            "Completions":"pass_cmp", "INTs Thrown":"pass_int", "Kicking Points":"kicking_points",
            "XP Made":"extra_points", "FG Made":"field_goals"},
    "nhl": {"Anytime Goalscorer":"goals","First Goalscorer":"first_goal_scorer","Points":"points",
            "Assists":"assists","Plus Minus":"plus_minus","Shots on Goal":"shots_on_goal",
            "Power Play Points":"power_play_points","Blocked Shots":"blocked_shots"},
    "cbb": markets.PP["basketball"], "wnba": markets.PP["basketball"],
}
_PERIOD = re.compile(r"^([1-9][QH]|[1-9](?:st|nd|rd|th) (?:Period|Quarter|Half))\s+(.+)$",re.I)


def consistent(sport, source, label, stat, scope):
    """Compare the provider's text and token without inventing aliases."""
    if sport not in _TITLES or label == source:
        return True
    if not isinstance(label,str) or not label.strip():
        return False
    title = label.strip()
    prefix = _PERIOD.fullmatch(title)
    if prefix:
        expected = {"1q":"q1","1st quarter":"q1","1h":"first_half","1st half":"first_half",
                    "1st period":"first_period"}.get(prefix[1].lower())
        if expected != scope:
            return False
        title = prefix[2]
    elif scope != "full_game":
        return False
    return _TITLES[sport].get(title,stat) == stat


def resolve(sport, key):
    if not isinstance(key, str):
        return None, None
    if sport == "nhl":
        if key == "period_1_shots":
            return "shots_on_goal", "first_period"
        return HOCKEY.get(key), "full_game"
    if sport == "cfb":
        for prefix, period in (("period_1_2_", "first_half"), ("period_1_", "q1")):
            if key.startswith(prefix):
                raw = key[len(prefix):]
                return (FOOTBALL[raw] if raw in SEGMENTS else None), period
        return FOOTBALL.get(key), "full_game"
    return None, None
