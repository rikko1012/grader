"""Bind secondary Sleeper offers to a single scheduled, canonical fixture.

The line feed has either a date with both clubs, or an opaque identifier.
The game clock always comes from the independently verified member fixture.
Opaque groups need both opponents, corroborating players on each side and
a unique pairing on both feeds. No name-only match or inferred date.
"""
from collections import defaultdict
from datetime import datetime, timezone
import re
from zoneinfo import ZoneInfo

from quote_identity import club, numeric, person

DATED = frozenset(("nhl", "cbb"))
OPAQUE = frozenset(("nba", "nfl", "cfb"))
_DAY = re.compile(r"([0-9]{8})_([A-Z0-9-]{2,12})_([A-Z0-9-]{2,12})")
_CODE = re.compile(r"[A-Z0-9][A-Z0-9-]{1,11}")
_BAD = (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError)


def _pair(sport, row):
    game, teams = row["game_id"], row["teams"]
    if (not isinstance(game, str) or not isinstance(teams, (list, tuple))
            or not 1 <= len(teams) <= 2 or not all(_CODE.fullmatch(t) for t in teams)
            or len(set(teams)) != len(teams) or row["team"] not in teams):
        return None
    listed = {club(sport, x) for x in teams}
    if len(listed) != len(teams):
        return None
    if sport in DATED:
        parts = _DAY.fullmatch(game)
        if not parts:
            return None
        day, a, b = parts.groups()
        pair = frozenset((club(sport, a), club(sport, b)))
        if len(pair) != 2 or not listed <= pair:
            return None
    elif sport in OPAQUE and len(listed) == 2 and re.fullmatch(r"[1-9][0-9]{7,21}", game):
        day, pair = None, frozenset(listed)
    else:
        return None
    return pair, day


def _by_game(games, sport, now):
    """A rematch cannot be disambiguated using a player's name."""
    matches = defaultdict(list)
    for eid, (teams, start) in games.games.items():
        dt = datetime.fromtimestamp(start, timezone.utc).astimezone(ZoneInfo("America/New_York"))
        # League seasons start in the autumn and can end the following year.
        season = str(dt.year - int(dt.month < 7))
        day = dt.strftime("%Y%m%d") if sport in DATED else None
        matches[teams, day, season].append((eid, start))
    return {key: values[0] for key, values in matches.items() if len(values) == 1
            and now < values[0][1] <= now + 14 * 86400}


def _identity(games, sport, eid, row):
    sid = row["subject_id"]
    if not isinstance(sid, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", sid):
        return None
    name, team = person(sport, row["player"]), club(sport, row["team"])
    pids = games.names.get((eid, name), set())
    if len(pids) != 1:
        return None
    pid, = pids
    if games.players[eid, pid] != {(name, team)}:
        return None
    # An NHL athlete has a league ID, never compare it to an ESPN ID.
    ext = row.get("espn_id")
    if sport != "nhl" and ext is not None and (not re.fullmatch(r"[1-9][0-9]*", str(ext))
                                              or pid.split(":")[-1] != str(ext)):
        return None
    return team, pid, sid


def link(sport, games, candidates, now):
    """Return only quotes that can also go through the ordinary matcher."""
    if sport not in DATED | OPAQUE or games.sport != sport or not candidates:
        return []
    events = _by_game(games, sport, now)
    pair_ids, id_pairs = defaultdict(set), defaultdict(set)
    by_source, by_player = defaultdict(set), defaultdict(set)
    matched, invalid = [], set()
    for row in candidates:
        game = row.get("game_id") if isinstance(row, dict) else None
        if not isinstance(game, str):
            continue
        try:
            if (row["sport"] != sport or row["book"] != "sleeper" or row["kind"] != "multiplier"
                    or row["period"] != "full_game" or not numeric(row["seen"]) or not numeric(row["expires"])
                    or not row["seen"] <= now < row["expires"] <= row["seen"] + 900
                    or not any(row.get(k) is not None for k in ("over", "under"))
                    or any(not numeric(row[k]) or row[k] <= 1 for k in ("over", "under") if row.get(k) is not None)):
                continue
            grouping = _pair(sport, row)
            if not grouping:
                invalid.add(game)
                continue
            pair, day = grouping
            season = row["season"]
            slot = pair, day, season
            pair_ids[slot].add(game)
            id_pairs[game].add(slot)
            if slot not in events:
                continue
            eid, start = events[slot]
            who = _identity(games, sport, eid, row)
            if not who:
                continue
            team, pid, sid = who
            # Fail closed if two provider IDs on one fixture claim the
            # same canonical athlete, or one ID switches athlete.
            by_source[game, sid].add(pid)
            by_player[game, pid].add(sid)
            matched.append((game, slot, who, dict(row, teams=sorted(pair), start=start,
                                                   expires=min(start, row["expires"]))))
        except _BAD:
            invalid.add(game)
    sides, resolved = defaultdict(set), []
    for game, slot, (team, pid, sid), row in matched:
        if (game in invalid or len(pair_ids[slot]) != 1 or len(id_pairs[game]) != 1
                or len(by_source[game, sid]) != 1 or len(by_player[game, pid]) != 1):
            continue
        sides[game].add(team)
        resolved.append((game, slot[0], row))
    return [q for game, pair, q in resolved if sport in DATED or sides[game] == pair]
