"""Bounded NFL final boxes for offers with no comparable fantasy or TD result.

Only columns actually recorded by ESPN (or the reconciled opportunity fields
already defined in listed_stats). These never enter history-p1, a result, a
grade, a player offer, a slip or a payout calculation.
"""
import os
from math import isfinite

FANTASY = "ud_7540d786231be34e"  # exact fantasy_points / Fantasy Points pair
DEFENSE = frozenset({"S", "SS", "FS", "SAF", "CB", "DB", "LB", "ILB", "OLB", "DE", "DT", "NT", "DL"})
FIELDS = {
    "passer": ("pass_att", "pass_yds", "pass_td", "pass_int", "rush_yds", "rush_td"),
    "runner": ("rush_att", "rush_yds", "targets", "rec", "rec_yds", "rush_rec_td"),
    "receiver": ("targets", "rec", "rec_yds", "rec_td", "rush_yds", "rush_td"),
    "defense": ("tackles", "solo_tackles", "sacks", "defensive_ints", "defensive_td"),
}


def on():
    return os.environ.get("SPORTS_LISTED_NFL_BOXES", "1").strip().lower() in ("1", "yes", "true", "on")


def kind(r):
    if r[14] or r[10] != "full_game" or not all(isinstance(x, str) and 0 < len(x) <= 90 for x in r[2:4]):
        return
    if r[8] == FANTASY and r[9] == "Fantasy Points":
        return {"QB": "passer", "RB": "runner", "FB": "runner", "TE": "receiver", "WR": "receiver"}.get(r[7])
    if r[8] == "rush_rec_td" and r[9] == "Anytime TD" and r[7] in DEFENSE:
        return "defense"


def row(view, box, raw, day, opponent):
    def value(k):
        v = raw.get("defensive.defensiveTouchdowns") if k == "defensive_td" else box.get(k)
        if type(v) in (int, float) and isfinite(v) and abs(v) <= 2000:
            if v < 0 and not k.endswith("_yds"):
                return
            if k == "sacks" and int(v*2) == v*2:
                return v
            if int(v) == v:
                return int(v)
    values = [value(k) for k in FIELDS[view]]
    if any(v is not None for v in values):
        return [day, opponent, values]
