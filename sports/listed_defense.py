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

from history_point import offer_stats
from .listed_roster import exact_name

# Equivalent depth-chart families on the two sources. Never guess a missing
# position or merge across the secondary, line and linebacker units.
ROLES = {
    "NT": "line", "DT": "line", "CB": "corner",
    "LB": "backer", "OLB": "backer", "ILB": "backer", "MLB": "backer",
}
TITLES = {
    "sacks": "Sacks", "tackles": "Tackles + Assists",
    "defensive_assists": "Assists", "solo_tackles": "Solo Tackles",
}


CORNER_TITLES = {**TITLES, "defensive_ints": "Defensive INTs"}
KICKER_TITLES = {"kicking_points": "Kicking Points", "extra_points": "XP Made", "field_goals": "FG Made"}


def on():
    return os.environ.get("SPORTS_NFL_DEFENSE_ID_1213", "1").strip().lower() in ("1", "true", "yes", "on")


def market(row):
    if row[7] == "CB":
        return (not row[14] and row[10] == "full_game"
                and ((row[8] in CORNER_TITLES and CORNER_TITLES[row[8]] == row[9])
                     or (row[8], row[9]) == ("tackles", "Tackles+Ast")))
    return (not row[14] and row[10] == "full_game" and row[7] in ROLES
            and row[8] in TITLES and TITLES[row[8]] == row[9])


def _base(name):
    parts = name.split()
    if len(parts) > 2 and parts[-1].rstrip(".") in ("jr", "sr", "ii", "iii", "iv", "v"):
        return " ".join(parts[:-1])
    return name


OFFENSE = offer_stats.OFFENSE


def moves_enabled():
    return os.environ.get("SPORTS_NFL_NEW_CLUB_HISTORY", "1").strip().lower() in ("1","true","yes","on")


def transition(row):
    if row[7] == "K":
        return (not row[14] and row[10] == "full_game"
                and row[8] in KICKER_TITLES and KICKER_TITLES[row[8]] == row[9])
    if row[8] in offer_stats.EXACT:
        return row[7] in OFFENSE and offer_stats.accepts("nfl", row)
    return (not row[14] and row[7] in OFFENSE and row[10] in ("full_game","q1","first_half","second_half")
            and row[8] in {"rush_att","rush_yds","rush_td","rush_rec_td","rush_rec_yds","rec","rec_yds",
                           "rec_td","targets","longest_reception","longest_rush","pass_att","pass_cmp","pass_td",
                           "pass_yds","pass_int","pass_rush_yds","first_td_scorer"})


def confirms_move(row,club,pid,roster):
    """Only a current active exact name, exact position and earlier ESPN id."""
    if not moves_enabled() or not transition(row):
        return False
    proof = [t for t in roster if t[3]==pid]
    role = "kicker" if row[7] == "K" else "offense:" + row[7]
    return proof == [(club, exact_name(row[4]), role, pid)]


def _fresh(body, window):
    if not window or body.get("status") != "success" or not body.get("timestamp"):
        return False
    try:
        dt=datetime.fromisoformat(str(body["timestamp"]).replace("Z","+00:00"))
        return dt.tzinfo is not None and window[0] <= dt.timestamp() <= window[1]
    except (TypeError,ValueError,OverflowError,OSError):
        return False


def _team(key, blob, *, offense_window=None, defense_window=None):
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
    corners = _fresh(body, defense_window)
    kickers = (_fresh(body, offense_window) and
               sum(g.get("position") == "specialTeam" for g in groups) == 1)
    records = []
    for group in groups:
        items = group["items"]
        if not isinstance(items, list) or len(items) > 120:
            raise ValueError("invalid roster group")
        for entry in items:
            pid, name = str(entry["id"]), exact_name(entry["displayName"])
            if not pid.isdecimal() or not name or len(name) > 160:
                raise ValueError("no exact identity")
            # Retain this ID and name in both ambiguity checks. A malformed
            # position cannot authorize a role or erase unrelated teammates.
            position = entry.get("position")
            pos = position.get("abbreviation") if isinstance(position, dict) else None
            if not isinstance(pos, str):
                pos = None
            role = ROLES.get(pos) if group.get("position") == "defense" else None
            if role == "corner":
                role = None
            corner = corners and group.get("position") == "defense" and pos == "CB"
            kicker = kickers and group.get("position") == "specialTeam" and pos == "PK"
            if corner or kicker or (offense and group.get("position") == "offense" and pos in OFFENSE):
                status=entry.get("status")
                if (entry.get("active") is not False and isinstance(status,dict) and
                    str(status.get("type","")).lower()=="active" and
                    str(status.get("name","active")).lower()=="active"):
                    if corner or kicker:
                        if len(_base(name).split()) >= 2:
                            role = "corner" if corner else "kicker"
                    else:
                        role = "offense:" + pos
            records.append((club, name, role, pid))
    if not 1 <= len(records) <= 150:
        raise ValueError("invalid roster size")
    return club, records


def read(path, at, *, publish_ttl, include_offense=False, diagnostics=None):
    """Use the existing ESPN response only while it can outlast the full cache TTL."""
    def missing(reason):
        if diagnostics is not None:
            diagnostics["roster_read"] = reason
        return ()

    if not 0 < publish_ttl < 43200 or not Path(path).is_file():
        return missing("absent")
    deadline = time.monotonic() + .65
    cpu_end = time.process_time() + .65

    def expired():
        # A cold page read or time off CPU may finish this same read.
        # No retry. Charge the wait to the worker's shared 11-second limit.
        now = time.monotonic()
        return now >= deadline and (diagnostics is None or now >= deadline + 1 or time.process_time() >= cpu_end)

    start = at - 43200 + publish_ttl
    records, clubs = [], set()
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=.03)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA cache_size=-512")
            db.set_progress_handler(lambda: int(expired()), 2000)
            for idx, (key, seen, blob) in enumerate(db.execute(
                "SELECT name,at,CASE WHEN length(data)<=524288 THEN data END FROM kv "
                "WHERE bucket='espn:roster' AND name GLOB 'nfl:[0-9]*' AND at>=? AND at<=? LIMIT 33",
                (start, at),
            )):
                if idx >= 32 or not start <= seen <= at:
                    return missing("invalid")
                if expired():
                    return missing("deadline")
                club, roster = _team(key, blob, offense_window=(start,at) if include_offense else None,
                                     defense_window=(start, at))
                if club in clubs:
                    return missing("invalid")
                clubs.add(club)
                records.extend(roster)
        if expired():
            return missing("deadline")
        # Both active and inactive duplicate identities invalidate a candidate.
        ids = Counter(r[3] for r in records)
        labels = Counter((r[0], _base(r[1])) for r in records)
        valid = tuple(sorted(r for r in records if r[2] and ids[r[3]] == labels[r[0], _base(r[1])] == 1))
        if diagnostics is not None:
            diagnostics["roster_read"] = "ok" if valid else "empty"
        return valid
    except sqlite3.Error as exc:
        code = getattr(exc, "sqlite_errorname", "") or ""
        if code == "SQLITE_INTERRUPT":
            return missing("deadline")
        return missing("busy" if code.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")) else "invalid")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, zlib.error, RecursionError, OverflowError):
        return missing("invalid")


def verifies(row, club, pid, roster):
    """An existing on-club box id, a current active role and an exact name must agree."""
    if not roster or not market(row):
        return False
    offered = exact_name(row[4])
    return any(team == club and hist == pid and group == ROLES[row[7]]
               and offered in (name, _base(name)) for team, name, group, hist in roster)
