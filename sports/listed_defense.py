"""Roster evidence for defensive names and newly signed offensive players."""

from datetime import datetime

from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import time
import zlib

from .listed_roster import exact_name

# Equivalent depth-chart families on the two sources. Never guess a missing
# position or merge across the secondary, line and linebacker units.
ROLES = {
    "NT": "line", "DT": "line",
    "LB": "backer", "OLB": "backer", "ILB": "backer", "MLB": "backer",
}
TITLES = {
    "sacks": "Sacks", "tackles": "Tackles + Assists",
    "defensive_assists": "Assists", "solo_tackles": "Solo Tackles",
}


def on():
    return os.environ.get("SPORTS_NFL_DEFENSE_ID_1213", "1").strip().lower() in ("1", "true", "yes", "on")


def market(row):
    return (not row[14] and row[10] == "full_game" and row[7] in ROLES
            and row[8] in TITLES and TITLES[row[8]] == row[9])


def _base(name):
    parts = name.split()
    if len(parts) > 2 and parts[-1].rstrip(".") in ("jr", "sr", "ii", "iii", "iv", "v"):
        return " ".join(parts[:-1])
    return name


OFFENSE = frozenset(("QB", "RB", "FB", "WR", "TE"))


def moves_enabled():
    return os.environ.get("SPORTS_NFL_NEW_CLUB_HISTORY", "1").strip().lower() in ("1","true","yes","on")


def transition(row):
    return (not row[14] and row[7] in OFFENSE and row[10] in ("full_game","q1","first_half","second_half")
            and row[8] in {"rush_att","rush_yds","rush_td","rush_rec_td","rush_rec_yds","rec","rec_yds",
                           "rec_td","targets","longest_reception","longest_rush","pass_att","pass_cmp","pass_td",
                           "pass_yds","pass_int","pass_rush_yds","first_td_scorer"})


def suffix_on():
    """SPORTS_NFL_SUFFIX_1223=0: the app's name must carry the roster's Jr. / Sr. / II / III, as before."""
    return os.environ.get("SPORTS_NFL_SUFFIX_1223", "1").strip().lower() in ("1","true","yes","on")


def same_name(offered, name):
    """The app's exact name, or the roster's without its generational suffix (Underdog leaves it off: "Marvin Harrison"). read() has
    already refused a club with two players of that name, active or not."""
    return offered == name or suffix_on() and offered == _base(name)


def confirms_move(row,club,pid,roster):
    """Only a current active exact name, exact position and earlier ESPN id."""
    if not moves_enabled() or not transition(row):
        return False
    proof = [t for t in roster if t[3]==pid]
    return (len(proof) == 1 and proof[0][0] == club and same_name(exact_name(row[4]), proof[0][1])
            and proof[0][2] == "offense:"+row[7])


def _fresh(body, window):
    if not window or body.get("status") != "success" or not body.get("timestamp"):
        return False
    try:
        dt=datetime.fromisoformat(str(body["timestamp"]).replace("Z","+00:00"))
        return dt.tzinfo is not None and window[0] <= dt.timestamp() <= window[1]
    except (TypeError,ValueError,OverflowError,OSError):
        return False


def _team(key, blob, *, offense_window=None):
    z = zlib.decompressobj()
    raw = z.decompress(blob, 2_000_001)
    if not z.eof or z.unused_data or len(raw) > 2_000_000:
        raise ValueError("invalid roster")
    body = json.loads(raw)
    club = body["team"]["abbreviation"]
    if (not isinstance(club, str) or not club.isalpha() or not 2 <= len(club) <= 4
            or key != "nfl:" + str(body["team"]["id"])):
        raise ValueError("wrong team")
    groups = body["athletes"]
    if (not isinstance(groups, list) or not 1 <= len(groups) <= 12
            or sum(g.get("position") == "defense" for g in groups) != 1):
        raise ValueError("no distinct defense")
    offense = (_fresh(body, offense_window) and
               sum(g.get("position")=="offense" for g in groups)==1)
    records = []
    for group in groups:
        items = group["items"]
        if not isinstance(items, list) or len(items) > 120:
            raise ValueError("invalid roster group")
        for entry in items:
            pid, name = str(entry["id"]), exact_name(entry["displayName"])
            if not pid.isdecimal() or not name or len(name) > 160:
                raise ValueError("no exact identity")
            pos = (entry.get("position") or {}).get("abbreviation")
            role = ROLES.get(pos) if group.get("position") == "defense" else None
            if offense and group.get("position")=="offense" and pos in OFFENSE:
                status=entry.get("status")
                if (entry.get("active") is not False and isinstance(status,dict) and
                    str(status.get("type","")).lower()=="active" and
                    str(status.get("name","active")).lower()=="active"):
                    role="offense:"+pos
            records.append((club, name, role, pid))
    if not 1 <= len(records) <= 150:
        raise ValueError("invalid roster size")
    return club, records


def read(path, at, *, publish_ttl, include_offense=False):
    """Use the existing ESPN response only while it can outlast the full cache TTL."""
    if not 0 < publish_ttl < 43200 or not Path(path).is_file():
        return ()
    deadline = time.monotonic() + .65
    start = at - 43200 + publish_ttl
    records, clubs = [], set()
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=.03)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA cache_size=-512")
            db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 2000)
            for idx, (key, seen, blob) in enumerate(db.execute(
                "SELECT name,at,CASE WHEN length(data)<=524288 THEN data END FROM kv "
                "WHERE bucket='espn:roster' AND name GLOB 'nfl:[0-9]*' AND at>=? AND at<=? LIMIT 33",
                (start, at),
            )):
                if idx >= 32 or time.monotonic() >= deadline or not start <= seen <= at:
                    return ()
                club, roster = _team(key, blob, offense_window=(start,at) if include_offense else None)
                if club in clubs:
                    return ()
                clubs.add(club)
                records.extend(roster)
        if time.monotonic() >= deadline:
            return ()
        # Both active and inactive duplicate identities invalidate a candidate.
        ids = Counter(r[3] for r in records)
        labels = Counter((r[0], _base(r[1])) for r in records)
        return tuple(sorted(r for r in records if r[2] and ids[r[3]] == labels[r[0], _base(r[1])] == 1))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, zlib.error, RecursionError,
            sqlite3.Error, OverflowError):
        return ()


def verifies(row, club, pid, roster):
    """An existing on-club box id, a current active role and an exact name must agree."""
    if not roster or not market(row):
        return False
    offered = exact_name(row[4])
    return any(team == club and hist == pid and group == ROLES[row[7]]
               and offered in (name, _base(name)) for team, name, group, hist in roster)
