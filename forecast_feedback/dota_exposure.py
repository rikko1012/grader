"""Dota Maps 1 and 2. Worker-only use of verified history, never target draft observations."""

from __future__ import annotations

import time

import dota_history
import dota_opponent_review as native
from dota_projection_candidate import stat_key

from . import moba_exposure as trial
from . import opportunity as op
from .moba_exposure import Game, Index, Missing, Target, count, require, stamp

VERSION = trial.version("dota", __file__, native.__file__)
ROLES = {1, 2, 3, 4, 5}


def _index(maps, docs):
    """The DLTV collector, not a reconstructed result time, must attest each complete map."""
    index = Index()
    clubs = {str(t) for doc in docs for _, t in doc.get("lineup", ())}
    players = {str(doc["dltv"]["player_id"]) for doc in docs if doc.get("dltv")}
    for g in maps:
        try:
            if g.get("number") not in (1, 2) or g.get("timing_verified") is not True:
                continue
            people = g["players"]
            if not any(str(p["team_id"]) in clubs or str(p["player_id"]) in players for p in people):
                continue
            teams = {str(p["team_id"]) for p in people}
            require(g.get("series_id") and native._complete_map(g, teams), "incomplete_map")
            start, end, seen = (stamp(g[key]) for key in ("started_at", "ended_at", "observed_at"))
            sec = g.get("duration_seconds")
            require(op.number(sec) and 0 < sec <= end - start and end <= seen, "invalid_duration_clock")
            winner = str(g.get("winner_team_id"))
            require(winner in teams, "unknown_winner")
            rosters = {team: [p for p in people if str(p["team_id"]) == team] for team in teams}
            require(
                all(count(p.get(k)) for p in people for k in ("kills", "deaths")), "invalid_team_events"
            )
            kills = {team: sum(p["kills"] for p in five) for team, five in rosters.items()}
            deaths = {team: sum(p["deaths"] for p in five) for team, five in rosters.items()}
            for team, five in rosters.items():
                opponent = next(t for t in teams if t != team)
                game = Game(
                    str(g["map_id"]),
                    str(g["series_id"]),
                    int(g["number"]),
                    team,
                    opponent,
                    start,
                    seen,
                    sec / 60,
                    int(winner == team),
                    kills[team],
                    kills[opponent],
                    deaths[team],
                    deaths[opponent],
                )
                if team in clubs:
                    index.teams[team].append(game)
                for p in five:
                    if str(p["player_id"]) in players and type(p.get("role")) is int and p["role"] in ROLES:
                        index.add_player(game, p["player_id"], str(p["role"]), p.get("hero_id"), p)
        except Missing as exc:
            index.issues[str(exc)] += 1
        except (KeyError, TypeError, ValueError, OverflowError):
            index.issues["unreadable_map"] += 1
    return index


def target(doc):
    d = doc["dltv"]
    opponent = native._opponent(doc)
    pid, team = str(d["player_id"]), str(d["team_id"])
    roster = doc["roles"]
    for club in (team, opponent):
        roles = [roster.get(str(p)) for p, t in doc["lineup"] if str(t) == club]
        require(all(type(r) is int for r in roles) and set(roles) == ROLES, "unverified_lineup")
    made = stamp(doc["made_at"])
    prov = doc["provenance"]
    history = stamp((prov.get("player_history") or {}).get("source_read_at"))
    fixture = prov.get("roster") or {}
    require(
        prov.get("all_inputs_before_made_at") is True
        and history <= made
        and stamp(fixture.get("available_at")) <= stamp(fixture.get("source_read_at")) <= made,
        "future_roster_or_history",
    )
    return Target(
        "dota",
        str(d["series_id"]),
        team,
        opponent,
        pid,
        str(roster[pid]),
        stat_key(doc["identity"]["stat"]),
        "12",
        2,
        made,
        history,
    )


def observe(folder, maps, docs, *, clock=time.time, budget=0.6):
    index = None

    def build(con, doc, now):
        nonlocal index
        if sorted(doc.get("offered_sides") or ()) != ["over", "under"]:
            return None
        ref = op.digest(["dota", doc["id"]])
        pair = trial.lookup(con, "dota", ref, doc["made_at"], now)
        if not pair:
            return None
        row, receipt = pair
        d, i = doc["dltv"], doc["identity"]
        own = tuple(
            str(x)
            for x in (
                d["series_id"],
                d["player_id"],
                stat_key(i["stat"]),
                "maps1_2",
                i["platform"],
                i["offer_id"],
                i["revision"],
            )
        )
        start = min(
            stamp(doc["start_utc"]),
            stamp(d["series_start"]),
            stamp(doc.get("verified_start") or doc["start_utc"]),
        )
        require(
            own == tuple(row[k] for k in op.IDENTITY[1:])
            and dota_history.scope_numbers(i["scope"]) == [1, 2]
            and row["line"] == i["line"]
            and row["baseline"] == doc["projection"]
            and row["version"] == f"{i['model_version']}@{i['artifact_id']}"
            and stamp(row["quote_at"]) == stamp(doc["provenance"]["offer"]["listed_at"])
            and row["locator"] == [doc["id"], native._opponent(doc)]
            and stamp(row["start"]) == start,
            "different_target",
        )
        if index is None:
            index = _index(maps, docs)
        return trial.comparison(row, receipt, VERSION, doc, lambda: trial.project(index, target(doc)))

    result = trial.run(folder, "dota", docs, build, clock=clock, budget=budget)
    if index is not None:
        result["history_exclusions"] = dict(index.issues)
    return result
