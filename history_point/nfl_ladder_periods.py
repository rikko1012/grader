"""Observed NFL period counts for exact, alternate-only PrizePicks lines."""
import hashlib
import json
import os
from datetime import datetime, timezone

FIELD = "nfl_ladder_periods"
LIMIT = 48
GAMES = 10
AGE = 2400
MARKETS = (
    ("QB", "pass_att", "Pass Attempts", "q1"),
    ("QB", "pass_int", "INT", "q1"),
    ("K", "field_goals", "FG Made", "first_half"),
)


def enabled():
    return os.environ.get("SPORTS_NFL_LADDER_PERIODS_1226", "1") == "1"


def _id(s):
    return isinstance(s, str) and 0 < len(s) <= 18 and s.isascii() and s.isdigit()


def _stamp(fields):
    return hashlib.sha256(json.dumps(fields, separators=(",", ":"), allow_nan=False).encode()).hexdigest()[:32]


def accepts(r):
    return (isinstance(r, list) and len(r) == 15 and r[14] == 0 and tuple(r[7:11]) in MARKETS
            and _id(r[2]) and _id(r[3]) and r[5] != r[6] and (r[12] is True or r[13] is True))


def _slot(t, period):
    # The app assigns different IDs for full-game, half and quarter listings.
    return (t[1], t[2]), (t[1], period, t[3], t[4])


def conflicts(rows, groups=()):
    """Reject both a reused native ID and competing IDs for one player at that fixture."""
    claims = {}
    bad = set()
    try:
        def add(identity, period):
            for key in _slot(identity, period):
                if claims.setdefault(key, identity) != identity:
                    bad.add(key)
        for r in rows:
            if not r[14]:
                add(tuple(r[1:8]), r[10])
        for ident, _ in groups:
            if not ident[10]:
                add(tuple(ident[:7]), ident[9])
        return bad
    except (TypeError, ValueError, IndexError, KeyError):
        return None


def unique(r, bad):
    return bad is not None and not bad.intersection(_slot(r[1:8], r[10]))


def key(r):
    # No price, wager direction or neighboring full-game key is transferable.
    return _stamp(["nfl-period-1", "prizepicks", *r[1:11], r[14]])


def pack(k, at, pid, games):
    return [_stamp([k, at, pid, games]), pid, games]


def lookup(r, proof, now, event, team):
    """Return only observed games. Never issue a point or fill an unplayed period with zero."""
    try:
        if (not enabled() or not accepts(r) or proof.get("league") != "nfl"
                or proof.get("v") != 1 or not now < r[1]):
            return
        bag = proof.get(FIELD)
        at = proof.get("at")
        if (not isinstance(bag, dict) or len(bag) > LIMIT or type(at) is not int
                or not 0 <= now - at < AGE):
            return
        k = key(r)
        stamp, pid, games = bag[k]
        if (not _id(pid) or not isinstance(games, list) or not 0 < len(games) <= GAMES
                or stamp != _stamp([k, at, pid, games])):
            return
        seen = {(event or {}).get("id", "").removeprefix("nfl:espn:")}
        club = team("nfl", r[5])
        previous, values = at, []
        for eid, start, known, own, opp, count in games:
            if (not _id(eid) or eid in seen or type(start) is not int or type(known) is not int
                    or not at - 550 * 86400 <= start < previous or not start < known <= at
                    or team("nfl", own) != club or not isinstance(opp, str) or not 2 <= len(opp) <= 4
                    or not opp.isascii() or not opp.isalpha() or not opp.isupper() or team("nfl", opp) == club
                    or type(count) is not int or not 0 <= count <= 100):
                return
            seen.add(eid)
            previous = start
            values.append([datetime.fromtimestamp(start, timezone.utc).date().isoformat(), opp, count])
        return [pid, values, None]
    except (TypeError, ValueError, KeyError, AttributeError, IndexError, OSError, OverflowError):
        return
