"""Worker-only settlement for proved first-half and fantasy components.

PrizePicks published the goalkeeper weights in its World Cup soccer scoring
guide and the tennis weights in the Faria vs Alcaraz US Open preview.
Underdog partial-game stats exclude extra time and require a soccer start.
See docs/period-inventory.md for the source links.
"""
import math
import re

from .contracts import parse_utc
from .expansion_final_stats import FIRST, CONCEDED
from offer_contracts.expansion_results import PP_GOALIE, PP_TENNIS


def _score(values, weights):
    return sum(values[k] * w for k, w in weights.items())


def _tennis(proof, by_key, one):
    pid, best = proof["player_id"], proof["best_of"]
    players = {p for p, stat, scope in by_key if stat == "games_won"}
    if pid not in players or len(players) != 2:
        raise ValueError("unmatched singles opponents")
    (other,) = players - {pid}
    if not re.fullmatch(pid.split(":")[0] + r":player:espn:[0-9]+", other):
        raise ValueError("wrong tour")
    n = one(pid, "sets_played")
    target = best // 2 + 1
    if not target <= n <= best:
        raise ValueError("unfinished or wrong format")
    scopes = {"full_game", *(f"set{i}" for i in range(1, n + 1))}
    if any(stat == "games_won" and scope not in scopes for _, stat, scope in by_key):
        raise ValueError("inconsistent set count")
    won = lost = games = against = 0
    for i in range(1, n + 1):
        a, b = (one(p, "games_won", f"set{i}") for p in (pid, other))
        hi, lo = max(a, b), min(a, b)
        if max(won, lost) >= target or not ((hi == 6 and lo <= 4) or (hi == 7 and lo in (5, 6))):
            raise ValueError("invalid set or match tiebreak")
        won += a > b
        lost += b > a
        games += a
        against += b
    if max(won, lost) != target or one(other, "sets_played") != n:
        raise ValueError("unfinished match")
    for player, sets, total in ((pid, won, games), (other, lost, against)):
        if (one(player, "games_won") != total or one(player, "sets_won") != sets
                or one(player, "games_played") != games + against):
            raise ValueError("match totals disagree")
    return _score(dict(played=1, games_won=games, games_lost=against, sets_won=won, sets_lost=lost,
                       aces=one(pid, "aces", source="thescore"),
                       double_faults=one(pid, "double_faults", source="thescore")), PP_TENNIS)


def actual(proof, by_key, now):
    eid, pid = proof["event_id"], proof["player_id"]
    league, _, _, game, contest = eid.split(":")
    used, source_ids = [], {"espn": game if league == "soccer" else contest}
    seen_at = {}

    def one(player, stat, scope="full_game", source="espn"):
        # The sports store already keeps the latest correction per source.
        # A duplicate, even on a different feed, is ambiguous here.
        ((row, obs),) = by_key[player, stat, scope]
        value = obs.value
        # Unchanged values keep their original known_at after a correction.
        # last_seen_at proves they were confirmed in the same box as each
        # changed input. Never use a confirmation from after this review.
        seen = (row["last_seen_at"] if "last_seen_at" in row.keys() else None) or obs.observed_at
        if (obs.event_id != eid or obs.league != league or obs.participant_type != "player"
                or (obs.participant_id, obs.stat, obs.scope) != (player, stat, scope)
                or obs.source != source or not obs.source_ref
                or source_ids.setdefault(source, obs.source_ref) != obs.source_ref
                or obs.includes_overtime != "no" or obs.unit != "count"
                or obs.participation != "played" or obs.final is not True
                or type(value) not in (float, int) or not math.isfinite(value) or value < 0 or int(value) != value
                or not parse_utc(proof["start"]) < parse_utc(obs.observed_at) <= parse_utc(obs.known_at) <= parse_utc(now)
                or not parse_utc(obs.observed_at) <= parse_utc(seen) <= parse_utc(now)
                or seen_at.setdefault(source, seen) != seen
                or (obs.source_updated_at and parse_utc(obs.source_updated_at) > parse_utc(obs.known_at))):
            raise ValueError("unproved value")
        used.append((row, obs))
        return int(value)

    try:
        if proof["rule"] == "fantasy_tennis":
            value = _tennis(proof, by_key, one)
        elif proof["rule"] == "fantasy_goalie":
            saves = one(pid, "saves", "regulation")
            against = one(pid, CONCEDED, "regulation")
            value = _score(dict(start=1, saves=saves, goals_conceded=against, clean_sheet=int(against == 0)), PP_GOALIE)
        elif proof["rule"] == "first_half_goals":
            value = one(pid, FIRST, "first_half")
            if value > one(pid, "goals", "regulation"):
                raise ValueError("goal totals disagree")
        else:
            return None, []
        if len({row["record_id"] for row, _ in used}) != len(used):
            return None, []
        return value, used
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return None, []
