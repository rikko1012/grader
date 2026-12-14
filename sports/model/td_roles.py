"""Current pregame offense cohorts. No historical position backfills."""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
import zlib

from forecast_feedback import opportunity as op
from . import slate_scope
from .. import listed_research as research, listed_stats

REGISTERED = "2026-12-14T20:55:36Z"
PROTOCOL = "8aaed47ca633134413dcd7291fc35fff603193c96ac60b42a5799ba11f8c00e9"
PATH = Path(__file__).resolve().parents[2] / "gradecore" / "NFL_TD_ROSTER_1214.json"
ROLES = ("RB", "FB", "WR", "TE", "QB")
TTL = 12 * 3600
MODEL = op.version(
    "ntd-roster-1",
    __file__,
    Path(__file__).with_name("td_split.py"),
    listed_stats.__file__,
    research.__file__,
    slate_scope.__file__,
)


def on():
    return (
        os.getenv("SPORTS_NFL_TD_ROSTER", "1") != "0"
        and PATH.is_file()
        and hashlib.sha256(PATH.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == PROTOCOL
    )


def _team(name, blob, at=None):
    dec = zlib.decompressobj()
    raw = dec.decompress(blob, 2000001)
    if len(raw) > 2000000 or not dec.eof or dec.unused_data:
        raise ValueError("incomplete team roster")
    data = json.loads(raw)
    if data.get("status", "success") != "success" or (
        at is not None and data.get("timestamp") is not None and not 0 <= at - op.ts(data["timestamp"]) < TTL
    ):
        raise ValueError("stale or incomplete roster source")
    team = data["team"]
    club = team["abbreviation"]
    code = str(team["id"])
    if (
        not isinstance(club, str)
        or not club.isalpha()
        or not 2 <= len(club) <= 4
        or not code.isdigit()
        or name != "nfl:" + code
    ):
        raise ValueError("unverified club")
    parts = data["athletes"]
    if (
        not isinstance(parts, list)
        or not 1 <= len(parts) <= 12
        or sum(group.get("position") == "offense" for group in parts) != 1
    ):
        raise ValueError("offense identity")
    players = []
    for group in parts:
        if not isinstance(group["items"], list) or len(group["items"]) > 120:
            raise ValueError("roster size")
        for player in group["items"]:
            pid = str(player["id"])
            if not pid.isdigit() or len(pid) > 18:
                raise ValueError("roster player")
            pos = (player.get("position") or {}).get("abbreviation")
            status = player.get("status") or {}
            labels = [str(status.get(k)).strip().lower() for k in ("type", "name") if status.get(k)]
            ok = (
                group["position"] == "offense"
                and pos in ROLES
                and player.get("active") is not False
                and (not labels or all(x in ("active", "act") for x in labels))
            )
            players.append((pid, pos if ok else None))
    if not 1 <= len(players) <= 150:
        raise ValueError("incomplete team roster")
    return research.team("nfl", club), players, op.ts(data["timestamp"]) if data.get("timestamp") else None


def read(path, at, deadline, report=None):
    """Only the normal, timestamped roster cache. Never fetch on a member request."""

    def unavailable(reason):
        if report is not None:
            report["roster_state"] = reason
        return {}

    if not path.is_file():
        return unavailable("absent")
    if deadline <= time.monotonic():
        return unavailable("budget")
    seen = set()
    clubs = set()
    found = {}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.04)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA cache_size=-512")
            db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 2000)
            for name, stamp, raw in db.execute(
                "SELECT name,at,CASE WHEN length(data)<=524288 THEN data END FROM kv "
                "WHERE bucket='espn:roster' AND name GLOB 'nfl:[0-9]*' AND at>? LIMIT 33",
                (at - TTL,),
            ):
                if (
                    not op.number(stamp)
                    or not 0 <= at - stamp < TTL
                    or time.monotonic() >= deadline
                    or len(clubs) >= 32
                ):
                    return unavailable("budget" if time.monotonic() >= deadline else "count_or_clock")
                team, rows, issued = _team(name, raw, at)
                if team in clubs:
                    return unavailable("duplicate_club")
                clubs.add(team)
                for pid, pos in rows:
                    if pid in seen:
                        found.pop(pid, None)
                    elif pos:
                        found[pid] = (team, pos, stamp, min(issued, stamp) if issued is not None else stamp)
                    seen.add(pid)
        if time.monotonic() >= deadline:
            return unavailable("budget")
        if not clubs:
            return unavailable("no_fresh_clubs")
        if report is not None:
            report["roster_clubs"] = len(clubs)
        return found
    except (
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        OverflowError,
        sqlite3.DatabaseError,
        zlib.error,
        OSError,
    ) as exc:
        return unavailable(type(exc).__name__)


def prepare(history, found):
    """Today's roster defines the cohort. Exclude appearances at any other club."""
    games = []
    for game in history:
        players = []
        for pid, role, club, opp, data in (*game["players"], *game.get("unassigned", ())):
            proof = found.get(pid)
            if proof and proof[0] == club and role in (None, proof[1]):
                players.append((pid, proof[1], club, opp, data))
        games.append(dict(game, players=players))
    times = [v[2] for v in found.values()]
    if not times:
        return [], None
    return games, dict(
        digest=op.digest(found), earliest=op.iso(min(v[3] for v in found.values())), latest=op.iso(max(times))
    )


def for_offer(q, found, proof):
    pid = q["player"]
    source = found.get(pid)
    if not proof or not source or source[:2] != (q["team"], q["role"]):
        return None
    r = dict(proof, player=pid, team=source[0], position=source[1], seen=op.iso(source[2]))
    return dict(q, role_source=r)


def matches(q, at):
    proof = q["role_source"]
    return (
        isinstance(proof, dict)
        and proof["player"] == q["player"]
        and proof["team"] == q["team"]
        and proof["position"] == q["role"]
        and q["role"] in ROLES
        and len(proof["digest"]) == 64
        and at - TTL < op.ts(proof["earliest"]) <= op.ts(proof["seen"]) <= op.ts(proof["latest"]) <= at
    )


def confirmed(q, game):
    people = [x for x in (*game["players"], *game.get("unassigned", ())) if x[0] == q["player"]]
    if len(people) != 1:
        return []
    row = people[0]
    if row[1] not in (None, q["role"]) or tuple(row[2:4]) != (q["team"], q["opponent"]):
        return []
    return people
