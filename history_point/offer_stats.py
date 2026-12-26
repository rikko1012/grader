"""Exact provider contracts shared by the listing worker and the member API."""

import hashlib
import json
from typing import NamedTuple

# Keep the original provider identifiers. In particular, Underdog uses the
# same stat + display name for basketball and football, with different rules.
UD_POINTS = "ud_7540d786231be34e"
PP_NBA = "pp_3667b89283deb190"
PP_NFL = "pp_fantasy"
FIRST_RUSH = "pp_d30803821ebe7e6b"
PASS_20 = "pp_c1fdb11a7d180612"
PASS_30 = "pp_2164293d53705602"
FANTASY = frozenset((UD_POINTS, PP_NBA, PP_NFL))
OFFENSE = frozenset(("QB", "RB", "FB", "WR", "TE"))
FULL = ("full_game",)
_RULES = {
    ("nba", UD_POINTS): ("underdog", "Fantasy Points", FULL),
    ("nba", PP_NBA): ("prizepicks", "Fantasy Score", ("full_game", "first_half")),
    ("nfl", UD_POINTS): ("underdog", "Fantasy Points", FULL),
    ("nfl", PP_NFL): ("prizepicks", "Fantasy Score", ("full_game", "first_half", "q1")),
    ("nfl", FIRST_RUSH): ("prizepicks", "Yards on 1st Rush", FULL),
    ("nfl", PASS_20): ("prizepicks", "Qtrs w/20+ Pass Yds", FULL),
    ("nfl", PASS_30): ("prizepicks", "Qtrs w/ 30+ Pass Yds", FULL),
}
EXACT = frozenset(stat for _, stat in _RULES)


class ArchivedAthlete(NamedTuple):
    """Price-free refresh requests carry a fingerprint, never a native player ID."""

    tag: str


def athlete_tag(athlete):
    if isinstance(athlete, ArchivedAthlete):
        return athlete.tag
    if isinstance(athlete, str) and 0 < len(athlete) <= 90:
        return hashlib.sha256(athlete.encode()).hexdigest()[:24]


def can_settle(league, book, stat, period):
    """Use the receipt's own provider and exact scope, including for a DNP."""
    if stat not in EXACT:
        return True
    rule = _RULES.get((league, stat))
    return bool(rule and book == rule[0] and period in rule[2])


def contract(league, book, stat, period, label, role):
    if stat not in EXACT:
        return True
    if not can_settle(league, book, stat, period) or label != _RULES[league, stat][1]:
        return False
    if league == "nfl":
        if stat == UD_POINTS:
            return role in ("QB", "RB", "WR", "TE")
        if stat == PP_NFL and role == "K":
            return True
        if stat in (PASS_20, PASS_30):
            return role == "QB"
        return role in OFFENSE
    return True


def accepts(league, row, book=None):
    """Unknown labels, mixed books and unsupported periods get no historical score."""
    stat = row[8]
    if stat not in EXACT:
        return True
    rule = _RULES.get((league, stat))
    if not rule or row[14] or not isinstance(row[2], str) or not 0 < len(row[2]) <= 90:
        return False
    if not athlete_tag(row[3]) or (book is not None and isinstance(row[3], ArchivedAthlete)):
        return False
    return contract(league, rule[0] if book is None else book, stat, row[10], row[9], row[7])


def binding(league, row):
    fields = [league, row[1], row[4], row[5], row[6], row[7], row[8], row[10]]
    if row[8] in EXACT:
        # Require the same native game, athlete and label on a fresh read.
        fields.extend((row[2], athlete_tag(row[3]), row[9]))
    return hashlib.sha256(json.dumps(fields, separators=(",", ":"), allow_nan=False).encode()).hexdigest()[:24]
