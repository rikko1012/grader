"""Exact NBA results for supplementary research. Keep provider IDs, existing forecast routing and holds."""

import math
import os

from .listed import stat_key

# These are research facts only. Match BOTH provider strings and keep the same
# hashed market identity. A future change to the official market map must take
# precedence over this research path.
NAMES = {
    "fta": ("Free Throws Attempted", "FTA"),
    "ftm": ("Free Throws Made", "FTM"),
    "fga": ("FG Attempted", "FG Attempted"),
    "fgm": ("FG Made", "FG Made"),
    "fg3a": ("3-PT Attempted", "3PTA"),
    "fg2a": ("Two Pointers Attempted", "2-PT Att"),
    "fg2m": ("Two Pointers Made", "2-PT Made"),
    "pf": ("Personal Fouls", "Personal Fouls"),
}
KEYS = {k: stat_key("nba", raw, label, True) for k, (raw, label) in NAMES.items()}
LABELS = {key: NAMES[k][1] for k, key in KEYS.items() if key.startswith("pp_") and len(key) == 19}

# One observed full game contract only. Scoring verified 2026-12-13:
# https://help.underdogsports.com/en/articles/10361785-pick-em-scoring-nba
UD_FANTASY = stat_key("nba", "fantasy_points", "Fantasy Points", False)
if UD_FANTASY == "ud_7540d786231be34e":
    LABELS[UD_FANTASY] = "Fantasy Points"

PP_SCORE = "pp_3667b89283deb190"
DUNKS = "pp_20c1d8da86b0b36a"
OFFENSIVE = "pp_d8d652b6f9fbf9f4"
DEFENSIVE = "pp_62cc355829ccd5ae"
ADDED = {
    key: label for key, label in (
        (PP_SCORE, "Fantasy Score"), (DUNKS, "Dunks"),
        (OFFENSIVE, "Offensive Rebounds"), (DEFENSIVE, "Defensive Rebounds")
    ) if stat_key("nba", label, label, True) == key
}
LABELS.update(ADDED)


def extra_enabled():
    return os.getenv("SPORTS_NBA_EXTRA_RESULTS_1213", "1").strip().lower() in {"1", "true", "on", "yes"}


def fantasy(total):
    # Official NBA scoring table, checked December 13. No payout or settlement is inferred.
    # https://www.prizepicks.com/playbook-article/how-to-play-prizepicks-nba-fantasy-scoring-system
    tenth = 10 * (total["points"] + 3 * total["steals"] + 3 * total["blocks"] - total["turnovers"])
    return (tenth + 12 * total["rebounds"] + 15 * total["assists"]) / 10


FANTASY_PARTS = (
    "rebounds",
    "assists",
    "steals",
    "blocks",
    "turnovers",
    "offensiveRebounds",
    "defensiveRebounds",
)
FIELDS = (
    "fieldGoalsMade",
    "fieldGoalsAttempted",
    "threePointFieldGoalsMade",
    "threePointFieldGoalsAttempted",
    "freeThrowsMade",
    "freeThrowsAttempted",
    "fouls",
    "points",
)


def enabled():
    return os.getenv("SCOUT_NBA_BOX_HISTORY_1213", "1").strip().lower() in {"1", "true", "on", "yes"}


def admissible(league, row):
    return (
        league == "nba"
        and (row[10] == "full_game" or (row[8] == PP_SCORE and row[10] == "first_half"))
        and (row[8] not in ADDED or extra_enabled())
        and not row[14]
        and LABELS.get(row[8]) == row[9]
        and row[8] in LABELS
    )


def observed(facts):
    """Only complete, internally reconciled final lines from a player who played."""
    m = facts.get("minutes")
    if type(m) not in (int, float) or not math.isfinite(m) or m <= 0:
        return {}
    totals = [facts.get(k) for k in FIELDS]
    if any(type(v) not in (int, float) or not 0 <= v <= 1000 or int(v) != v for v in totals):
        return {}
    fg, fga, three, threea, ft, fta, pf, pts = map(int, totals)
    twos, twoa = fg - three, fga - threea
    if not (
        0 <= three <= threea
        and 0 <= twos <= twoa
        and ft <= fta
        and pf <= 6
        and pts == 2 * twos + 3 * three + ft
    ):
        return {}
    values = {
        "fta": fta,
        "ftm": ft,
        "fga": fga,
        "fgm": fg,
        "fg3a": threea,
        "fg2a": twoa,
        "fg2m": twos,
        "pf": pf,
    }
    obs = {KEYS[k]: v for k, v in values.items() if KEYS[k] in LABELS}
    raw = [facts.get(k) for k in FANTASY_PARTS]
    complete = all(type(v) in (int, float) and 0 <= v <= 1000 and int(v) == v for v in raw)
    if UD_FANTASY in LABELS and complete:
        reb, ast, stl, blk, tov, orb, drb = map(int, raw)
        if reb == orb + drb:
            obs[UD_FANTASY] = (10 * (pts + 3 * stl + 3 * blk - tov) + 12 * reb + 15 * ast) / 10
    if extra_enabled():
        reb = [facts.get(k) for k in ("rebounds", "offensiveRebounds", "defensiveRebounds")]
        if all(type(v) in (int, float) and 0 <= v <= 1000 and int(v) == v for v in reb) and reb[0] == sum(reb[1:]):
            if OFFENSIVE in ADDED:
                obs[OFFENSIVE] = int(reb[1])
            if DEFENSIVE in ADDED:
                obs[DEFENSIVE] = int(reb[2])
            if PP_SCORE in ADDED and complete:
                obs[PP_SCORE] = fantasy(facts)
    return obs
