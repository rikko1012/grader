"""PG-05B. Bounded owner-only NFL pregame evidence. This never grades an offer.

The requested kick is an audit boundary, not evidence of a fixture's start.
The caller must join it back to the original schedule and forecast clock.
Use observation timestamps, never vendor post times, for pregame availability.
"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
import re
import sqlite3
import time

from . import availability, paired_evidence as pe

SCHEMA = "nfl-pregame-changes-1"
LIMIT = 24
FIELDS = {
    "injury": ("team", "position", "status", "fantasy_status", "return_date"),
    "depth": ("team", "pos", "depth", "role"),
    "game_injury": ("team", "status"),
    "lineup": ("team", "active", "starter", "did_not_play"),
}


def raw_event(event):
    """The collector keys the game on the ESPN number, not the Grader ID."""
    m = re.fullmatch(r"(?:nfl:espn:)?([1-9][0-9]{0,11})", str(event))
    return m[1] if m else None


def _utc(value):
    if not isinstance(value, str) or len(value) != 20:
        raise ValueError()
    stamp = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if stamp.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise ValueError()
    return stamp


def _reported(value):
    if not isinstance(value, str) or len(value) > 35:
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return value if stamp.tzinfo is not None else None
    except ValueError:
        return None


def _changes(db, subject, game, start, since):
    def empty(state):
        return dict(subject=subject, state=state, changes=[])

    # Return the last pre-window state for each scope, followed by changes.
    # Preserve removals and insertion order on timestamp ties. Never infer
    # health from a missing row or substitute current.last_seen_at for history.
    changes = []
    seed = set()
    for i, r in enumerate(db.execute(
        """SELECT kind,scope,event,observed_at,start_at,
                  CASE WHEN length(payload)<=4096 THEN payload END AS data
             FROM news INDEXED BY news_subject
            WHERE sport='sports' AND subject=? AND league='nfl' AND event IN ('',?)
              AND observed_at < ? ORDER BY observed_at DESC,id DESC LIMIT 129""",
        (subject, game, start),
    )):
        if i >= 128:
            return empty("truncated")
        kind, scope, at = r["kind"], r["scope"], r["observed_at"]
        if kind not in FIELDS:
            continue
        if (kind,scope) in seed:
            continue
        try:
            _utc(at)
        except ValueError:
            return empty("incomplete")
        if at < since:
            seed.add((kind, scope))
        if kind in ("lineup", "game_injury"):
            if r["event"] != game or scope != "event:nfl:" + game or r["start_at"] != start:
                return empty("schedule_mismatch")
        elif (r["event"] or (kind=="injury" and scope != "league:nfl")
              or (kind=="depth" and not re.fullmatch(r"team:nfl:[A-Za-z0-9?]{1,6}",scope))):
            return empty("incomplete")
        payload = pe._safe_json(r["data"])
        if not payload or type(payload.get("absent", False)) is not bool:
            return empty("incomplete")
        change = dict(kind=kind, scope=scope, at=at, removed=payload.get("absent", False))
        if not change["removed"]:
            for field in FIELDS[kind]:
                value = payload.get(field)
                if type(value) in (str, int, bool) and len(str(value)) <= 64:
                    change[field] = value
            reported = _reported(payload.get("espn_date"))
            if reported:
                change["reported_at"] = reported
        changes.append(change)
        if len(changes) > 48:
            return empty("truncated")
    if not changes:
        return empty("no_observation")
    return dict(subject=subject, state="recorded", changes=changes[::-1])


def audit(req):
    if req.role != "admin":
        return 403, {"error":"admin_only"}
    if any(os.environ.get(k, "1") != "1" for k in ("SPORTS_ROLE_REPLAY_1213", "SPORTS_ROLE_CLOCK_1214")):
        return 404, {"error":"off"}
    q = req.query or {}
    try:
        if set(q) != {"players", "game", "start"} or any(type(v) is not str for v in q.values()):
            raise ValueError()
        game, start = q["game"], q["start"]
        clock = _utc(start)
        if (clock > datetime.now(timezone.utc) or clock.year < 2023 or raw_event(game) != game
                or len(q["players"]) > LIMIT * 13):
            raise ValueError()
        players = q["players"].split(",")
        if not (1 <= len(players) == len(set(players)) <= LIMIT
                and all(re.fullmatch("[1-9][0-9]{0,11}", v) for v in players)):
            raise ValueError()
        since = (clock - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return 400, {"error":"bad_history_boundary"}
    try:
        end = time.monotonic() + 0.8
        con = availability._news_con()
        if con is None:
            raise FileNotFoundError()
        with closing(con):
            con.execute("PRAGMA busy_timeout=60")
            con.set_progress_handler(lambda: int(time.monotonic() >= end), 2000)
            pe._cut(con)
            rows = []
            for player in players:
                if time.monotonic() >= end:
                    raise TimeoutError()
                rows.append(_changes(con, "nfl:player:espn:" + player, game, start, since))
            if len(json.dumps(rows, allow_nan=False)) > 128 * 1024:
                return 413, {"error":"reduce_subjects"}
            return 200, dict(schema=SCHEMA, release_allowed=False, game=game, requested_start=start,
                             window_start=since, rows=rows)
    except (OSError, sqlite3.Error, TimeoutError):
        return 503, {"error":"pregame_archive_unavailable"}
