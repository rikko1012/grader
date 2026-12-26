"""Small, optional cache of actual appearances for same-game NBA combined lines."""

from collections import defaultdict
import hashlib
import json
import sqlite3
import time

from history_point import paired, paired_games as contract
from . import listed, listed_stats


def token(rows, at):
    if not paired.active():
        return b""
    try:
        keys = sorted({contract.key(r) for r in rows if paired.parse("nba", r, at)})
        if keys:
            return b"paired-games-1|" + hashlib.sha256("".join(keys).encode()).digest()
    except (TypeError, ValueError, KeyError, IndexError):
        pass
    return b""


SQL = """SELECT g.event_id,g.start,g.ended_at,g.fetched_at,g.home_id,g.away_id,g.home_abbr,g.away_abbr,
                p.athlete_id,p.team_id,p.opp_id,p.stats
       FROM sports_game_players p INDEXED BY sports_game_players_ath
       CROSS JOIN sports_game_games g ON g.league=p.league AND p.event_id=g.event_id
       WHERE p.league='nba' AND p.athlete_id IN ({}) AND p.played=1
         AND g.completed=1 AND g.state='post' AND g.season_type IN (2,3) AND g.box_source='full'
         AND g.start>=? AND g.start<? AND g.fetched_at<=?
       ORDER BY g.start DESC LIMIT 16001"""


def _read(db, wanted, at, deadline, team):
    if not wanted or len(wanted) > 80:
        return {}
    sql = SQL.format(",".join("?" for _ in wanted))
    logs = defaultdict(dict)
    before = listed.iso(at)
    seen = set()
    for i, r in enumerate(db.execute(sql, [*wanted, listed.iso(at - contract.LOOKBACK), before, before])):
        if i >= 16000 or time.monotonic() >= deadline:
            return {}
        pid, eid = str(r["athlete_id"]), str(r["event_id"])
        if (pid, eid) in seen:
            return {}
        seen.add((pid, eid))
        if not eid.isascii() or not eid.isdigit():
            continue
        start, known = listed.timestamp(r["start"]), listed.timestamp(r["fetched_at"])
        # A full, final box can exist without a play log. A recorded final
        # fetch before the board cutoff proves availability even in that case.
        if not (start and known and at - contract.LOOKBACK <= start < known <= at):
            continue
        if r["ended_at"] is not None and not (start < (listed.timestamp(r["ended_at"]) or 0) <= known):
            continue
        clubs = {r["home_id"]: r["home_abbr"], r["away_id"]: r["away_abbr"]}
        if (len(clubs) != 2 or not all(clubs) or not all(clubs.values())
                or {r["team_id"], r["opp_id"]} != set(clubs)):
            continue
        club, other = team("nba", clubs[r["team_id"]]), team("nba", clubs[r["opp_id"]])
        if club == other:
            continue
        try:
            facts = json.loads(r["stats"])
        except (TypeError, ValueError):
            continue
        if not (isinstance(facts, dict) and paired.number(facts.get("minutes")) and facts["minutes"] > 0):
            continue
        for side, stat in wanted[pid]:
            if side != club:
                continue
            v = facts.get(listed_stats.NBA_FIELDS[stat])
            if paired.number(v) and 0 <= v <= 200 and int(v) == v:
                logs[pid, side, stat][eid] = [eid, start, known, club, other, int(v)]
    return logs


def extension(db, rows, series, at, deadline, team):
    """One indexed batch. Omit optional work before it can displace regular stats."""
    if not rows or time.monotonic() >= deadline - .08:
        return b""
    try:
        deadline = min(deadline - .05, time.monotonic() + .20)
        requests = contract.requests(rows, series, at)
        wanted = defaultdict(set)
        for stat, slots, people in requests.values():
            for (_, pid), (_, club) in zip(people, slots):
                wanted[pid].add((team("nba", club), stat))
        if not wanted or time.monotonic() >= deadline:
            return b""
        logs = _read(db, wanted, at, deadline, team)
        pairs = {}
        for k, (stat, slots, people) in requests.items():
            if time.monotonic() >= deadline:
                return b""
            sides = [logs.get((pid, team("nba", club), stat)) for (_, pid), (_, club) in zip(people, slots)]
            if not all(sides):
                continue
            # Retrieve earlier common appearances even when one player has
            # logged many more recent games than the other.
            common = [eid for eid in sides[0] if eid in sides[1]][:contract.MEETINGS]
            games = [[g for i, (eid, g) in enumerate(side.items()) if i < contract.RECENT or eid in common]
                     for side in sides]
            pairs[k] = contract.pack(k, at, people, games)
        if pairs:
            raw = b',"pair_games":' + json.dumps(pairs, separators=(",", ":"), allow_nan=False).encode() + b"}"
            if len(raw) <= contract.MAX_BYTES and time.monotonic() < deadline:
                return raw
    except (sqlite3.Error, TypeError, AttributeError, KeyError, ValueError, IndexError, OverflowError, OSError):
        pass
    return b""
