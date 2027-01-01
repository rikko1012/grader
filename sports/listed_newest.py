"""The same finished games under every app's row of one prop (truth-1231).

A PrizePicks or Underdog list row (id i-) reads its results from games.db, a board row (id s-) from the canonical history. games.db keeps
the FIRST final answer of a game (worker._game_store_final), and a final box names no player who had no touch: a game stored before its box
was whole, or an NFL game without a target, was missing from the list row for good, while the board row beside it had it.

merge() completes a list row's full-game series with the history file the board rows were made of (snapshots/<league>/history). Both name
a game by its ESPN id. Nothing is estimated: a game enters only as a played final with its own value for this very stat. An NFL 0 is the
history's own rule (markets.defaults_for: he played and has no such line). No request, no write.

SCOUT_LISTED_NEWEST_1231 (default on; "0" = off): the completed series is added to the file under "newest". The first series stays as it was:
grades, chances and projections read that one until SCOUT_LISTED_NEWEST_GRADES_1231 is "1".
"""
import json
import os
from pathlib import Path
import time

from history_point import estimate
from . import listed, listed_stats as scores, markets

GAMES = 20
MAX_FILE = 4_000_000
AHEAD_S = 900                           # the snapshot job may write the file while this pass runs; every game is checked on its own
SPARE_S = 2.0                           # a pass that used its whole budget still gets this much for the history files
FAMILY = {"nba": "basketball", "nfl": "football"}
OVER_S = {"nba": 5 * 3600, "nfl": 6 * 3600}     # after its start a game is certainly over
REREAD_S = 3 * 3600                             # snapshots.GAMELOG_CURRENT_TTL_S: an open game's row was read again by then


def on():
    return os.environ.get("SCOUT_LISTED_NEWEST_1231", "1").strip().lower() not in ("0", "false", "off", "no")


def grades_on():
    return on() and os.environ.get("SCOUT_LISTED_NEWEST_GRADES_1231", "0").strip() == "1"


def covers(lg, stat):
    return stat in markets.MARKETS[FAMILY[lg]]


def _over(g, lg, as_of):
    """The writer marks every game-log row as final, also one of a game still going on. Over is: the settled box, a row read long enough
    after the start, or a file made after such a row had to be read again."""
    if "espn" in (g.get("source") or []):
        return True
    start = listed.timestamp(g["start_utc"])
    if not start:
        return False
    return (listed.timestamp(g.get("observed_at")) or 0) >= start + OVER_S[lg] or as_of >= start + OVER_S[lg] + REREAD_S


def games_of(folder, lg, pid, at):
    """The player's finished games as the board has them, or ()."""
    path = Path(folder) / f"{lg}_player_espn_{pid}.json"
    try:
        if not pid.isdigit() or not 0 < path.stat().st_size <= MAX_FILE:
            return ()
        doc = json.loads(path.read_bytes())
        as_of = listed.timestamp(doc["as_of"])
        if doc["league"] != lg or doc["player_id"] != f"{lg}:player:espn:{pid}" or not as_of or as_of > at + AHEAD_S:
            return ()
        return [g for g in doc["games"] if g["participation"] == "played" and g.get("season_type") != "preseason"
                and g["event_id"].startswith(lg + ":espn:") and (listed.timestamp(g["start_utc"]) or at) < at and _over(g, lg, as_of)]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ()


def _whole(v):
    return int(v) if isinstance(v, float) and v.is_integer() else v


def merge(base, games, stat):
    """[(event, start, value, opponent)] newest first: `base` completed with `games`, or None when nothing is missing or it cannot be shown."""
    have = {str(e): (str(e), start, v, opp) for e, start, v, opp in base}
    out = dict(have)
    for g in games:
        v = (g.get("values") or {}).get(stat)
        if not scores.number(v):
            continue
        eid = g["event_id"].rsplit(":", 1)[-1]
        old = have.get(eid)
        out[eid] = (eid, old[1] if old else g["start_utc"], _whole(v), old[3] if old else (g.get("opponent") or {}).get("abbr"))
    rows = sorted(out.values(), key=lambda x: listed.timestamp(x[1]) or 0, reverse=True)[:GAMES]
    if rows == list(have.values()) or not all(isinstance(x[3], str) and x[3] for x in rows):
        return None
    return rows


def _day(days, g):
    """The game under its UTC day with its own clubs and tip-off, as listed_research._day_of writes it."""
    own, opp = (g.get("team") or {}).get("abbr"), (g.get("opponent") or {}).get("abbr")
    if own and opp and g.get("home") in (True, False):
        away, home = (opp, own) if g["home"] else (own, opp)
        days[g["start_utc"][:10]].add(f'{away}@{home} {g["start_utc"][11:16]}')


def pack(folder, lg, log, at, deadline, days=None):
    """extension() as the tail of the research file, or b"". It never costs the file itself."""
    try:
        got = extension(folder, lg, log, at, max(deadline, time.monotonic() + SPARE_S), days)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError):
        return b""
    return b',"newest":' + json.dumps(got, separators=(",", ":"), allow_nan=False).encode() + b"}" if got else b""


def extension(folder, lg, log, at, deadline, days=None):
    """{binding: [series, point]} of the rows whose history was not whole. log = {binding: (athlete, stat, upcoming event, its start, base)}.
    Out of time = nothing: half the rows must not read another history than the other half."""
    out, files, used = {}, {}, {}
    for key, (pid, stat, event, start, base) in log.items():
        if time.monotonic() >= deadline:
            return {}
        if pid not in files:
            files[pid] = games_of(folder, lg, pid, at)
        rows = merge(base, files[pid], stat) if files[pid] else None
        if not rows:
            continue
        point = estimate([x[:3] for x in rows], "upcoming:" + str(event), before=listed.iso(min(at, start)))
        out[key] = [[[x[1][:10], x[3], x[2]] for x in rows], point]
        known = {str(x[0]) for x in base}
        used.setdefault(pid, set()).update(x[0] for x in rows if x[0] not in known)
    if days is not None:
        for pid, ids in used.items():
            for g in files[pid]:
                if g["event_id"].rsplit(":", 1)[-1] in ids:
                    _day(days, g)
    return out
