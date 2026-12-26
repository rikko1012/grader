"""One bounded Underdog Dota receipt shared by the existing web and worker readers.

No new provider calls. Raw public options are parsed again by the member
adapter, including suspensions, adjusted prices and unsupported scoring.
"""
import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing
from datetime import datetime

MAX_BYTES = 4_000_000


def enabled():
    return (os.getenv("SCOUT_DOTA_RESTART_WARM", "1") != "0" and os.getenv("SCOUT_DOTA_ENABLED") == "1"
            and os.getenv("SCOUT_DOTA_FORECAST_JOB") == "1" and os.getenv("SCOUT_DOTA_UD", "1") != "0")


def _file():
    from dota_capture import journal_dir
    return journal_dir() / "ud-member-cache.db"


def _time(value):
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return t.timestamp() if t.tzinfo is not None else 0
    except (AttributeError, TypeError, ValueError, OverflowError, OSError):
        return 0


def save(body, seen):
    """One row, newest observation wins even when the two processes overlap."""
    if not enabled():
        return
    try:
        at = _time(seen)
        if not 0 < at <= time.time():
            return
        # An empty or suspect read cannot leave the preceding price available.
        fields = ("games", "players", "appearances", "over_under_lines")
        receipt = {k: body.get(k) for k in fields} if body else {}
        data = json.dumps([seen, receipt], separators=(",", ":"), allow_nan=False).encode()
        if len(data) > MAX_BYTES:
            data = b""
        path = _file()
        path.parent.mkdir(parents=True, exist_ok=True)
        # Both clocks have second resolution. Conflicting reads in one
        # second invalidate the receipt until a strictly newer success.
        with closing(sqlite3.connect(path, timeout=.2)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS latest(id INTEGER PRIMARY KEY, at REAL, sha BLOB, body BLOB)")
            db.execute("INSERT INTO latest VALUES(1,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                       "body=CASE WHEN excluded.at=latest.at AND excluded.sha<>latest.sha "
                       "THEN x'' WHEN excluded.at=latest.at THEN latest.body ELSE excluded.body END,sha=excluded.sha,at=excluded.at "
                       "WHERE excluded.at>=latest.at",
                       (at, hashlib.sha256(data).digest(), data))
    except Exception:
        pass  # Optional cache failures never change a live read or a forecast journal.


def _receipt(now, age_limit):
    path = _file().resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(path, uri=True, timeout=.1)) as db:
        found = db.execute("SELECT at,sha,body FROM latest WHERE id=1 AND at<=? AND at>? "
                           "AND length(body) BETWEEN 1 AND ?", (now, now-age_limit, MAX_BYTES)).fetchone()
    if not found:
        return
    at, sha, data = found
    if hashlib.sha256(data).digest() != sha:
        return
    seen, body = json.loads(data)
    if at != _time(seen) or not body or not all(isinstance(v, list) for v in body.values()):
        return
    if not body["games"] or not body["over_under_lines"] or any(g.get("sport_id") != "DOTA" for g in body["games"]):
        return
    # A duplicated source ID must not turn one copy into the other's quote.
    for rows in body.values():
        ids = {str(row["id"]) for row in rows if row.get("id")}
        if len(ids) != len(rows):
            return
    # Keep each lock independent. A game close to kickoff must not drop a
    # second game, or let a later lock extend an earlier option deadline.
    games = {g["id"]: _time(g["scheduled_at"]) for g in body["games"]}
    apps = {a["id"]: games.get(a.get("match_id"), 0) for a in body["appearances"]}
    locks = []
    for line in body["over_under_lines"]:
        prop = line.get("over_under") or {}
        stat = prop.get("appearance_stat") or {}
        active = [o for o in line.get("options") or [] if o.get("status") in (None, "active")]
        if (any(o.get("over_under_line_id") not in (None, line["id"]) for o in active)
                or line.get("over_under_id") not in (None, prop.get("id"))):
            locks.append(0)
            continue
        locks.append(min([apps.get(stat.get("appearance_id"), 0)] +
                         [_time(o["expires_at"]) for o in (line, prop, *active) if o.get("expires_at") is not None]))
    return at, seen, body, locks


def warm():
    """On the background poller only. True ends bounded startup retries."""
    if not enabled():
        return True
    import dota_underdog as ud
    import dota_estimates
    import workspace_dota as board
    if not dota_estimates.ready():
        dota_estimates.current()  # Same asynchronous, single-flight local index.
    with ud._LOCK:
        if ud._B["tried"] or ud._B["busy"] or (ud._B["at"] and not ud._B.get("warm")):
            return True
        gen = ud._B["gen"]
    now = time.time()
    keep = ud.STALE_MIN * 60 - board.SNAP_MAX_AGE_S
    try:
        value = _receipt(now, keep)
        if value:
            at, seen, body, locks = value
            until = [min(at + keep, lock - board.SNAP_MAX_AGE_S) for lock in locks]
            present = current({"at": at, "body": body, "warm": until}, now)
            if not present or not ud.parse(present, now):
                value = None
    except Exception:
        value = None
    with ud._LOCK:
        if gen != ud._B["gen"] or ud._B["tried"] or ud._B["busy"]:
            return True
        if value:
            ud._B.update(at=at, seen=seen, body=body, warm=until)
        elif ud._B.get("warm"):
            ud._B.update(at=0.0, seen=None, body=None, warm=None)
    return False


def current(state, now):
    """Pure memory only on member requests. Normal live reads bypass this."""
    body = state["body"]
    if enabled() and state["at"] <= now:
        lines = [line for line, lock in zip(body["over_under_lines"], state["warm"]) if now < lock]
        if lines:
            return dict(body, over_under_lines=lines)
    return None
