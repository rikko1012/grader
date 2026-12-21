"""Bind secondary Sleeper offers to a single scheduled, canonical fixture.

The line feed has either a date with both clubs, or an opaque identifier.
The game clock always comes from the independently verified member fixture.
Opaque groups need both opponents, corroborating players on each side and
a unique pairing on both feeds. No inferred date: an opaque group is never
bound while the board shows (or recently showed) another meeting of the pair,
in any state, near it. A row without an ESPN cross-check also needs a known,
agreeing position (a same-named teammate may have no line on the board).
"""
from collections import defaultdict
from datetime import datetime, timezone
import re
from zoneinfo import ZoneInfo

from quote_identity import _timestamp, club, numeric, person

DATED = frozenset(("nhl", "cbb"))
OPAQUE = frozenset(("nba", "nfl", "cfb"))
_DAY = re.compile(r"([0-9]{8})_([A-Z0-9-]{2,12})_([A-Z0-9-]{2,12})")
_CODE = re.compile(r"[A-Z0-9][A-Z0-9-]{1,11}")
_BAD = (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError)
AHEAD_S = 14 * 86400                # the board window an opaque group can bind in
SAME_MEETING_S = 6 * 3600           # starts closer than this are one meeting (sources disagree on the clock)
REMATCH_BACK_S = 12 * 3600          # a meeting that started less than this ago still blocks the pair (late pre_game rows)
COLD_HOLD_S = 3600                  # a started game leaves the board, so after a restart nothing opaque binds until this
                                    # process has watched boards this long (late pre_game rows are gone by then)
MAX_SEEN = 4096
_SEEN = {}                          # sport -> {pair: {event id: start}}: meetings seen on recent boards, any state
_SINCE = {}                         # sport -> first board this process watched
# Coarse position groups where the board and Sleeper spell positions differently.
_GROUPS = {
    "nhl": {"C": "F", "LW": "F", "RW": "F", "L": "F", "R": "F", "W": "F", "F": "F", "D": "D", "G": "G"},
    "cbb": {"G": "G", "PG": "G", "SG": "G", "F": "F", "SF": "F", "PF": "F", "C": "C"},
    "cfb": {x: x for x in ("QB", "RB", "WR", "TE", "K", "P")},
    "nba": {"G": "G", "PG": "G", "SG": "G", "F": "F", "SF": "F", "PF": "F", "C": "C"},
    "nfl": {x: x for x in ("QB", "RB", "WR", "TE", "K", "P")} | {"FB": "RB", "HB": "RB"},
}


def watch(sport, records):
    """Pass every board record through unchanged; for opaque-id leagues note each meeting (pair, start) in ANY state -
    locked, started, view-only - which the fixture index (open fixtures only) drops. -> (records, meetings or None)."""
    if sport not in OPAQUE:
        return records, None
    found, clock = defaultdict(dict), {}

    def tap():
        for item in records:
            try:
                row = item[0]
                e = row["event"]
                teams = e["teams"]
                if row.get("sport") == sport and isinstance(teams, list) and len(teams) == 2:
                    pair = frozenset(club(sport, x) for x in teams)
                    raw = e.get("start_utc")
                    if raw not in clock:
                        try:
                            clock[raw] = _timestamp(raw)
                        except Exception:
                            clock[raw] = None       # unreadable start: the pair is ambiguous
                    found[pair][str(e.get("id"))] = clock[raw]
            except Exception:
                pass
            yield item
    return tap(), found


def _meetings(sport, games, meetings, now):
    """Current board meetings plus those seen on recent boards (a started game leaves the board at its start)."""
    seen = _SEEN.setdefault(sport, {})
    _SINCE.setdefault(sport, now)
    current = defaultdict(dict)
    for pair, ids in meetings.items():
        current[pair].update(ids)
    for eid, (teams, start) in games.games.items():
        current[teams].setdefault(eid, start)
    for pair, ids in current.items():
        for eid, start in ids.items():
            if start is not None:
                seen.setdefault(pair, {})[eid] = start
    # over the bound, the farthest-ahead meetings go first (the recent past is what blocks a late row)
    flat = sorted(((start, pair, eid) for pair, ids in seen.items() for eid, start in ids.items()), key=lambda x: x[0])
    for start, pair, eid in flat[MAX_SEEN:] + [x for x in flat if x[0] < now - REMATCH_BACK_S]:
        seen.get(pair, {}).pop(eid, None)
    for pair in [p for p, ids in seen.items() if not ids]:
        del seen[pair]
    known = {pair: dict(ids) for pair, ids in seen.items()}
    for pair, ids in current.items():
        known.setdefault(pair, {}).update(ids)
    return known


def _alone(known, teams, start, now):
    for other in known.get(teams, {}).values():
        if other is None:
            return False
        if abs(other - start) > SAME_MEETING_S and now - REMATCH_BACK_S <= other <= now + AHEAD_S:
            return False
    return True


def _group(sport, v):
    return _GROUPS.get(sport, {}).get(v.strip().upper()) if isinstance(v, str) else None


def _position(sport, board, sleeper):
    """Every non-empty board role of the player maps to one group, and it is Sleeper's."""
    listed = {_group(sport, r) for r in board if isinstance(r, str) and r.strip()}
    return len(listed) == 1 and None not in listed and listed == {_group(sport, sleeper)}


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


def _by_game(games, sport, now, meetings=None):
    """A rematch cannot be disambiguated using a player's name."""
    known = _meetings(sport, games, meetings, now) if sport in OPAQUE else None
    matches = defaultdict(list)
    for eid, (teams, start) in games.games.items():
        dt = datetime.fromtimestamp(start, timezone.utc).astimezone(ZoneInfo("America/New_York"))
        # League seasons start in the autumn and can end the following year.
        season = str(dt.year - int(dt.month < 7))
        day = dt.strftime("%Y%m%d") if sport in DATED else None
        matches[teams, day, season].append((eid, start))
    if known is not None and now - _SINCE[sport] < COLD_HOLD_S:
        return {}
    return {key: values[0] for key, values in matches.items() if len(values) == 1
            and now < values[0][1] <= now + AHEAD_S
            and (known is None or _alone(known, key[0], values[0][1], now))}


def _roles(games):
    out = defaultdict(set)
    for (eid, pid, _, _), r in games.rows.items():
        try:
            out[eid, pid].add(r["player"].get("role"))
        except _BAD:
            out[eid, pid].add(None)
    return out


def _identity(games, sport, eid, row, roles):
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
    if sport != "nhl" and ext is not None:
        if not re.fullmatch(r"[1-9][0-9]*", str(ext)) or pid.split(":")[-1] != str(ext):
            return None
    else:
        # Name + team only: the board's listed position must agree (an unlisted namesake on the
        # same team has another position, or the row is not bound).
        if not _position(sport, roles(eid, pid), row.get("position")):
            return None
    return team, pid, sid


def link(sport, games, candidates, now, meetings=None):
    """Return only quotes that can also go through the ordinary matcher. Opaque-id leagues need `meetings` from watch()
    (every board meeting in any state); without it nothing is bound."""
    if (sport not in DATED | OPAQUE or games.sport != sport or not candidates
            or (sport in OPAQUE and meetings is None)):
        return []
    events = _by_game(games, sport, now, meetings)
    held = {}

    def roles(eid, pid):                    # every board role of the player in this fixture, built once per call
        if not held:
            held.update(_roles(games))
        return held.get((eid, pid), ())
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
            who = _identity(games, sport, eid, row, roles)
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
