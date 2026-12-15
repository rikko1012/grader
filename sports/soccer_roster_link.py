"""Exact provider links for historical Saudi league appearances.

Al Ahli #6, born 2005-08-25. Checked against the ESPN squad and FotMob
player page and matched lineups 401900860/1000021488, 401900869/1000021477
and 401900876/1000021468. Never match a partial name or transfer the link
to another club, team or tournament.
"""

import os
import re

from . import soccer_pass_recovery as proof

PLAYER = "soccer:player:espn:359165"
CLUB = "soccer:team:espn:8346"
SOURCE = "1439625"
DISPLAY = "Valentin Atangana"
FULL = "Valentin Atangana Edoa"


def applies(m):
    return (
        m.get("competition") == "ksa.1"
        and os.getenv("SOCCER_FM_ROSTER_1215", "1") == "1"
        and bool(re.fullmatch(r"soccer:espn:ksa\.1:[0-9]+:[0-9]+", m.get("event_id") or ""))
        and any(p.get("id") == PLAYER and p.get("team_id") == CLUB and p.get("name") == DISPLAY
                for p in m.get("players", ()))
    )


def identify(m, general, header, row_id, player, team, exact, providers):
    """The normal match, score, roster and minutes checks must also pass."""
    if not (str(row_id) == SOURCE or str(player.get("id")) == SOURCE
            or any(p["id"] == PLAYER for p in exact)):
        return exact
    from .expansion_history import normalized
    teams = header["teams"]
    same = sum(str(p.get("id")) == SOURCE or
               (str(p.get("teamId")) == "2530" and normalized(p.get("name")) == normalized(FULL))
               for p in providers.values())
    if not (
        str(row_id) == SOURCE == str(player.get("id"))
        and player.get("name") == FULL
        and str(player.get("shirtNumber")) == "6"
        and str(player.get("teamId")) == "2530"
        and team == CLUB
        and not exact and same == 1
        and proof.same_time(header["status"]["utcTime"], m["start"])
        and proof.detail_matches(general, teams, m)
        and all(str(t["id"]).isdigit() for t in teams)
        and len({str(t["id"]) for t in teams}) == 2
        and any(t["id"] == 2530 and t["name"] == "Al Ahli" for t in teams)
        and any(p["id"] == CLUB and p["name"] == "Al Ahli" for p in m["participants"])
    ):
        return []
    matches = [p for p in m["players"] if p["id"] == PLAYER or
               (p["team_id"] == CLUB and p["name"] == DISPLAY)]
    # applies() already verified the expected pair. A duplicate invalidates it.
    return matches if len(matches) == 1 else []
