"""Exact soccer result observations kept outside every projection input.

Only collect extra rows for players with a saved forecast of that market.
The event index keeps this bounded even with a full season of forecasts.
"""
from contextlib import closing
import math
import sqlite3

from .contracts import StatObservation

FIRST = "starter_goals_first_half"
CONCEDED = "full_match_keeper_conceded"
_BAD = (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError)


def _targets(root, match):
    db = root / "forecasts.db"
    if not db.is_file():
        return set()
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.05)) as c:
        if c.execute("SELECT sport FROM owner").fetchall() != [("soccer",)]:
            return set()
        rows = c.execute(
            """SELECT DISTINCT json_extract(payload,'$.component_model'), json_extract(payload,'$.identity.player_id')
               FROM forecasts WHERE competition=? AND event_id=?
               AND json_extract(payload,'$.component_model') IN ('fantasy_goalie','first_half_goals')
               LIMIT 65""", (match["competition"], match["event_id"])
        ).fetchall()
    return set(rows) if len(rows) <= 64 else set()


def _keeper(row):
    pos = row.get("position") or {}
    return any(str(pos.get(k)).casefold() in ("goalkeeper", "gk", "g") for k in ("name", "displayName", "abbreviation"))


def _conceded(summary, match):
    # With only the team score, it is unsafe to assign a replacement's
    # concessions or a clean sheet to another player.
    (game,) = summary["header"]["competitions"]
    goals = {}
    for team in game["competitors"]:
        tid, value = str(team["id"]), str(team["score"])
        if (tid in goals or not value.isascii() or not value.isdigit()
                or match["scores"]["soccer:team:espn:" + tid] != int(value)):
            return {}
        goals[tid] = int(value)
    if len(goals) != 2 or len(summary["rosters"]) != 2:
        return {}
    out = {}
    for roster in summary["rosters"]:
        tid = str(roster["team"]["id"])
        rows = roster["roster"]
        keepers = [r for r in rows if _keeper(r) and (r.get("starter") is True or r.get("subbedIn") is True)]
        if (len(keepers) != 1 or tid not in goals or sum(r.get("starter") is True for r in rows) != 11):
            continue
        r = keepers[0]
        if r.get("starter") is not True or r.get("subbedIn") is not False or r.get("subbedOut") is not False:
            continue
        values = {}
        for stat in r["stats"]:
            k, v = stat["name"], stat["value"]
            if k not in ("appearances", "saves", "redCards", "yellowCards"):
                continue
            if k in values or type(v) not in (int, float) or not math.isfinite(v) or v < 0 or int(v) != v:
                raise ValueError("ambiguous goalkeeper box")
            values[k] = v
        if (values.get("appearances") != 1 or values.get("redCards") != 0
                or values.get("yellowCards") not in (0, 1) or "saves" not in values):
            continue
        (opponent,) = goals.keys() - {tid}
        out["soccer:player:espn:" + str(r["athlete"]["id"])] = goals[opponent]
    return out


def additional(root, summary, match, known):
    """Called only after soccer_final.inspect. Invalid extra evidence cannot
    interfere with ingestion of the independent ordinary box.
    """
    try:
        targets = _targets(root, match)
        if not targets:
            return []
        # This pure parser verifies both lineups, team scores by half, own
        # goals and individual totals. No private journal or outcomes are read.
        from .soccer_period_results import first_half
        first = first_half(summary, match)
        goals = _conceded(summary, match) if any(m == "fantasy_goalie" for m, _ in targets) else {}
        eid = match["event_id"]
        out = []
        for model, pid in sorted(targets):
            if model == "first_half_goals":
                stat, scope, facts = FIRST, "first_half", first
            else:
                stat, scope, facts = CONCEDED, "regulation", goals
            if pid in facts:
                out.append(StatObservation(eid, "soccer", pid, "player", scope, "no", stat, "count",
                                           facts[pid], "played", "espn", eid.split(":")[-2], True, known, known))
        return out
    except _BAD + (OSError, sqlite3.Error):
        return []
