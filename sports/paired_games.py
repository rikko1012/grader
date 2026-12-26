"""Small, optional cache of actual appearances for same-game NBA and NFL combined lines."""

from collections import defaultdict
import hashlib
import json
import sqlite3
import time

from history_point import paired, paired_games as contract
from . import listed, listed_stats


def token(rows, at, league="nba", people=()):
    if not paired.active():
        return b""
    try:
        keys = sorted({contract.key(r, league) for r in rows if contract.parse(league, r, at)})
        if keys and league == "nfl":
            native = sorted({tuple(r[1:8]) for r in rows if not r[14] and r[10] == "full_game"})
            return b"nfl-pair-games-1|" + hashlib.sha256(json.dumps([keys, people, native]).encode()).digest()
        if keys:
            return b"paired-games-1|" + hashlib.sha256("".join(keys).encode()).digest()
    except (TypeError, ValueError, KeyError, IndexError):
        pass
    return b""


SQL = """SELECT g.event_id,g.start,g.ended_at,g.fetched_at,g.home_id,g.away_id,g.home_abbr,g.away_abbr,
                p.athlete_id,p.team_id,p.opp_id,p.stats
       FROM sports_game_players p INDEXED BY sports_game_players_ath
       CROSS JOIN sports_game_games g ON g.league=p.league AND p.event_id=g.event_id
       WHERE p.league=? AND p.athlete_id IN ({}) AND p.played=1
         AND g.completed=1 AND g.state='post' AND g.season_type IN (2,3) AND g.box_source='full'
         AND g.start>=? AND g.start<? AND g.fetched_at<=?
       ORDER BY g.start DESC LIMIT 16001"""


def _resolve(db, requests, at, deadline, team):
    """Only two-sided matches with prior same-club punting and a unique exact native name."""
    from . import names

    missing = {name for _, slots, persons in requests.values()
               for (name, _), (_, pid) in zip(slots, persons) if pid is None}
    if not missing or len(missing) > 64:
        return {}
    # The native reference did not carry an offered side. Resolve it as
    # an identity only, never by constructing a playable single.
    sql = """SELECT DISTINCT p.athlete_id, p.player, p.player_key FROM sports_game_players p
             INDEXED BY sports_game_players_key JOIN sports_game_games g USING(league,event_id)
             WHERE p.league='nfl' AND p.player_key IN ({}) AND p.played=1
             AND g.completed=1 AND g.state='post' AND g.season_type IN (2,3) AND g.box_source='full'
             AND g.start>=? AND g.start<? AND g.fetched_at<=? LIMIT 257"""
    hits = defaultdict(set)
    for i, row in enumerate(db.execute(sql.format(",".join("?" for _ in missing)),
            [*(names.key(n) for n in missing), listed.iso(at - contract.LOOKBACK), listed.iso(at), listed.iso(at)])):
        if i >= 256 or time.monotonic() >= deadline:
            return {}
        hits[row["player_key"]].add((row["player"], str(row["athlete_id"])))
    return {n: pid for n in missing if len(hits[names.key(n)]) == 1
            for name, pid in hits[names.key(n)] if name == n and contract._id(pid)}


def _nfl(facts, stat, plays):
    if stat in contract.YARDS:
        return facts.get(listed_stats.NFL_FIELDS[stat])
    if stat.startswith("punt"):
        n = facts.get("punting.punts")
        if not paired.number(n) or n != int(n) or n <= 0:
            return
        if stat == "punts":
            return n
        backs = facts.get("punting.touchbacks")
        if paired.number(backs) and 0 <= backs <= n:
            return backs
        return
    made, attempts, xp, xp_att, points = (facts.get(listed_stats.NFL_FIELDS[k]) for k in (
        "field_goals", "fg_att", "extra_points", "xp_att", "kicking_points"))
    if not (all(paired.number(v) and 0 <= v == int(v) for v in (made, attempts, xp, xp_att, points))
            and attempts + xp_att > 0 and made <= attempts and xp <= xp_att and points == xp + 3 * made):
        return
    if stat == "field_goals":
        return made
    if stat == "kicking_points":
        return points
    longest = facts.get("kicking.longFieldGoalMade")
    if stat == "fg_long":
        return longest if made else None
    if not plays:
        return
    distances, halves, overtime = plays
    if stat in ("first_half", "second_half"):
        if stat == "second_half" and overtime:
            return
        return halves[stat == "second_half"]
    if (stat in ("fg_yards", "fg_short") and made and len(distances) == made and max(distances) == longest
            and all(contract.valid_value("nfl", "fg_long", v) for v in distances)):
        return sum(distances) if stat == "fg_yards" else min(distances)


def _read(db, wanted, at, deadline, team, league="nba", kicks=None):
    if not wanted or len(wanted) > (128 if league == "nfl" else 80):
        return {}
    sql = SQL.format(",".join("?" for _ in wanted))
    logs = defaultdict(dict)
    before = listed.iso(at)
    seen = set()
    for i, r in enumerate(db.execute(sql, [league, *wanted, listed.iso(at - contract.LOOKBACK), before, before])):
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
        club, other = team(league, clubs[r["team_id"]]), team(league, clubs[r["opp_id"]])
        if club == other:
            continue
        try:
            facts = json.loads(r["stats"])
        except (TypeError, ValueError):
            continue
        if not isinstance(facts, dict) or (league == "nba" and not (
                paired.number(facts.get("minutes")) and facts["minutes"] > 0)):
            continue
        for side, stat in wanted[pid]:
            if side != club:
                continue
            if league == "nfl":
                if not r["ended_at"]:
                    continue
                v = _nfl(facts, stat, (kicks or {}).get((pid, eid)))
            else:
                v = facts.get(listed_stats.NBA_FIELDS[stat])
            if paired.number(v) and int(v) == v and contract.valid_value(league, stat, int(v)):
                logs[pid, side, stat][eid] = [eid, start, known, club, other, int(v)]
    return logs


def extension(db, rows, series, at, deadline, team, league="nba", kicks=None, people=()):
    """One indexed batch. Omit optional work before it can displace regular stats."""
    if not rows or time.monotonic() >= deadline - .08:
        return b""
    try:
        deadline = min(deadline - .05, time.monotonic() + .20)
        requests = contract.requests(rows, series, at, league, people)
        if league == "nfl":
            resolved = _resolve(db, requests, at, deadline, team)
            targets = {contract.key(r, league): r[10] for r in rows if contract.parse(league, r, at)}
            verified = {}
            for k, (stat, slots, persons) in requests.items():
                ids = [(aid, pid or resolved.get(name)) for (name, _), (aid, pid) in zip(slots, persons)]
                if ids[0][1] and ids[1][1] and ids[0][1] != ids[1][1]:
                    verified[k] = stat if targets[k] == "full_game" else targets[k], slots, ids
            requests = verified
        wanted = defaultdict(set)
        for stat, slots, people in requests.values():
            for (_, pid), (_, club) in zip(people, slots):
                wanted[pid].add((team(league, club), stat))
        if not wanted or time.monotonic() >= deadline:
            return b""
        logs = _read(db, wanted, at, deadline, team, league, kicks)
        pairs = {}
        for k, (stat, slots, people) in requests.items():
            if time.monotonic() >= deadline:
                return b""
            sides = [logs.get((pid, team(league, club), stat)) for (_, pid), (_, club) in zip(people, slots)]
            if not all(sides):
                continue
            # Retrieve earlier common appearances even when one player has
            # logged many more recent games than the other.
            common = [eid for eid in sides[0] if eid in sides[1]][:contract.MEETINGS]
            games = [[g for i, (eid, g) in enumerate(side.items()) if i < contract.RECENT or eid in common]
                     for side in sides]
            pairs[k] = contract.pack(k, at, people, games)
            if league == "nfl":
                pairs[k].append(people)
        if pairs:
            raw = b',"pair_games":' + json.dumps(pairs, separators=(",", ":"), allow_nan=False).encode() + b"}"
            if len(raw) <= contract.MAX_BYTES and time.monotonic() < deadline:
                return raw
    except (sqlite3.Error, TypeError, AttributeError, KeyError, ValueError, IndexError, OverflowError, OSError):
        pass
    return b""
