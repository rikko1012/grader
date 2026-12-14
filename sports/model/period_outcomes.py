"""Review dated short-period outcomes. These measurements are not book settlements."""

from __future__ import annotations

import json
import time
import zlib

from forecast_feedback import opportunity as op
from .. import listed_research as research, listed_stats as stats
from ..games import store as games


def _final(source, sport, number, at):
    game = source.execute(
        "SELECT * FROM sports_game_games WHERE league=? AND event_id=?", (sport, number)
    ).fetchone()
    if not game or not (
        game["completed"] == 1
        and game["season_type"] in (2, 3)
        and game["state"] == "post"
        and game["box_source"] == "full"
        and game["pbp_source"] == "full"
        and game["participants"] == 1
        and 0 < (game["n_plays"] or 0) <= 1800
        and op.ts(game["start"]) < op.ts(game["ended_at"]) <= op.ts(game["fetched_at"]) <= at
    ):
        return
    teams = {
        game["home_id"]: research.team(sport, game["home_abbr"]),
        game["away_id"]: research.team(sport, game["away_abbr"]),
    }
    if len(teams) != 2 or len(set(teams.values())) != 2 or not all(teams.values()):
        return
    roster = {}
    boxes = {}
    starters = set()
    for row in source.execute(
        """SELECT athlete_id, team_id, opp_id, stats, played, starter FROM sports_game_players
               WHERE league=? AND event_id=? AND played=1 LIMIT 201""",
        (sport, number),
    ):
        pid = str(row["athlete_id"])
        if (
            len(roster) >= 200
            or not pid.isdigit()
            or pid in roster
            or set(teams) != {row["team_id"], row["opp_id"]}
        ):
            return
        raw = json.loads(row["stats"] or "{}")
        if not isinstance(raw, dict):
            return
        if sport == "nba" and (not op.number(raw.get("minutes")) or raw["minutes"] <= 0):
            continue
        roster[pid] = row
        boxes[pid] = stats.box(sport, raw)
        if row["starter"] == 1:
            starters.add(pid)
    if not roster:
        return
    plays = games.plays(research._DB(source), sport, number)
    if not stats.valid_plays(plays, game["n_plays"]):
        return
    if sport == "nfl":
        clubs = {}
        for team, opp, payload in source.execute(
            "SELECT team_id,opp_id,stats FROM sports_game_teams WHERE league=? AND event_id=?", (sport, number)
        ):
            facts = json.loads(payload or "{}")
            if {team, opp} != set(teams) or team in clubs or not isinstance(facts, dict):
                return
            clubs[team] = {"opp": opp, "stats": facts}
        if set(clubs) != set(teams):
            return
        stats.reconcile(boxes, roster, clubs)
        splits = stats.football(plays, boxes)
    else:
        splits = stats.basketball(plays, boxes, starters)
    verified = {
        pid: (teams[r["team_id"]], teams[r["opp_id"]], splits.get(pid, {})) for pid, r in roster.items()
    }
    return dict(event=f"{sport}:espn:{number}", known=game["fetched_at"], start=game["start"], rows=verified)


def outcome(receipt, final, facts):
    from .fwdrec import _timing

    q = receipt["quote"]
    if not final or facts["status"] != "final" or q["event"] != final["event"]:
        return {"state": "final_not_reconciled"}
    if (
        not facts.get("start_utc")
        or op.ts(final["start"]) != op.ts(q["start"])
        or op.ts(facts["start_utc"]) != op.ts(q["start"])
    ):
        return {"state": "schedule_changed"}
    if op.ts(receipt["sealed"]) >= min(op.ts(q["start"]), op.ts(q["native_lock"])):
        return {"state": "after_lock"}
    _, missing, why = _timing(facts, receipt["issued"], receipt["sealed"])
    if missing:
        return {"state": why or "unconfirmed_clock"}
    row = final["rows"].get(q["player"])
    if not row:
        return {"state": "no_verified_appearance"}
    if tuple(row[:2]) != (q["team"], q["opponent"]):
        return {"state": "assignment_changed"}
    actual = row[2].get(q["period"], {}).get(q["stat"])
    if not op.number(actual):
        return {"state": "no_reconciled_period"}
    return {"state": "observed", "actual": actual, "known": final["known"]}


def review(db, canonical, source, sport, at, deadline, unpack):
    """Resume checks in oldest-visited order. Never overwrite a prior result."""
    from .fwdrec import _event_facts

    due = list(
        db.execute(
            """SELECT p.event FROM pregame p LEFT JOIN reviewed r ON r.event=p.event
                    WHERE p.started<? AND coalesce(r.stamp,0)<? GROUP BY p.event
                    ORDER BY coalesce(r.stamp,0),p.started LIMIT 3""",
            (at - 1800, at - 7200),
        )
    )
    saved = 0
    for (eid,) in due:
        if time.monotonic() >= deadline:
            break
        facts = _event_facts(canonical, eid)
        if (
            facts["status"] == "final"
            or db.execute(
                "SELECT 1 FROM pregame p JOIN outcomes o USING(k) WHERE p.event=? LIMIT 1", (eid,)
            ).fetchone()
        ):
            try:
                with source:
                    source.execute("BEGIN")
                    final = (
                        _final(source, sport, eid.rsplit(":", 1)[-1], at)
                        if facts["status"] == "final"
                        else None
                    )
            except (ValueError, TypeError, OverflowError, AttributeError, IndexError, KeyError, zlib.error):
                final = None
            changes = []
            for k, raw, dig, prev in db.execute(
                """SELECT k,body,digest,
                    (SELECT revision FROM outcomes o WHERE o.k=p.k ORDER BY seq DESC LIMIT 1)
                    FROM pregame p WHERE event=?""",
                (eid,),
            ):
                if time.monotonic() >= deadline:
                    return saved
                receipt = unpack(raw, dig, k)
                result = outcome(receipt, final, facts)
                revision = op.digest({key: v for key, v in result.items() if key != "known"})
                if prev != revision:
                    changes.append((k, at, revision, op.encode(result)))
            if changes:
                with db:
                    db.executemany("INSERT INTO outcomes(k,logged,revision,result) VALUES(?,?,?,?)", changes)
                saved += len(changes)
        with db:
            db.execute("INSERT OR REPLACE INTO reviewed VALUES(?,?)", (eid, at))
    return saved
