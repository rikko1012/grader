"""PG-07. Indexed, bounded access to saved nba8 forecasts for owner research.

The file, model, table and columns are fixed. No model execution, re-scoring
or canonical database lookup. Omit player names, joins to members and PMFs.
"""

from __future__ import annotations
import json
import re
import sqlite3
import time
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

VERSION = "nba8-1"
SCHEMA = "pg07.1"
LIMIT = 400
MAX_BYTES = 480_000
TIMEOUT = 1.15

FIELDS = (
    "shadow_id",
    "artifact_sha",
    "stat",
    "event_id",
    "player_id",
    "offer_record_id",
    "platform",
    "line",
    "forecast_at",
    "event_start",
    "projection_mean",
    "p_over",
    "p_under",
    "p_push",
    "sides",
    "chosen_side",
    "p_side",
    "band",
)
CONTEXT = ("variant", "in_pop", "prior_n", "ew_min", "l10_min", "pos_g")
SCORE = ("status", "value", "settled_at", "settlement_id")
COLUMNS = FIELDS + CONTEXT + SCORE + ("problem",)
ORDER = "forecast_at,event_start,platform,shadow_id"
SOURCE = "shadow_forecasts INDEXED BY shadow_model_progress"
SELECT = "SELECT " + ",".join(FIELDS) + ",league,substr(factors_json,1,2049) AS info FROM " + SOURCE
FIRST = SELECT + " WHERE model_version=? AND forecast_at>=? AND forecast_at<? ORDER BY " + ORDER + " LIMIT ?"
MORE = (
    SELECT
    + " WHERE model_version=? AND ("
    + ORDER
    + ") > (?,?,?,?) AND forecast_at<? ORDER BY "
    + ORDER
    + " LIMIT ?"
)
SCORING = """SELECT model_version,league,stat,event_id,line,side,p_side,p_push,status,value,settled_at,settlement_id
             FROM shadow_scorecard WHERE shadow_id=? AND superseded=0 LIMIT 2"""


def _detail(db, r):
    if r["league"] != "nba":
        raise ValueError("league")
    fields = tuple(r[k] for k in FIELDS)
    data = json.loads(r["info"])
    ctx = tuple(data[k] for k in CONTEXT)
    if any(not isinstance(x, (str, int, float, type(None))) for x in fields + ctx):
        raise ValueError("unexpected nested data")
    settlements = db.execute(SCORING, (r["shadow_id"],)).fetchall()
    blank = (None,) * len(SCORE)
    if not settlements:
        return fields + ctx + blank + ("pending",)
    if len(settlements) != 1:
        return fields + ctx + blank + ("competing_settlements",)
    s = settlements[0]
    if (
        s["model_version"] != VERSION
        or s["side"] != r["chosen_side"]
        or any(s[k] != r[k] for k in ("league", "stat", "event_id", "line", "p_side", "p_push"))
    ):
        return fields + ctx + blank + ("settlement_mismatch",)
    return fields + ctx + tuple(s[k] for k in SCORE) + (None,)


def page(root, query):
    """Keyset on original indexed columns. Deleted keys require a new day read."""
    if not isinstance(query, dict) or set(query) - {"day", "after"}:
        raise ValueError("parameters")
    day = query.get("day")
    after = query.get("after")
    if not isinstance(day, str) or not re.fullmatch(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}", day):
        raise ValueError("day")
    end = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    if after is not None and (not isinstance(after, str) or not re.fullmatch("[a-f0-9]{24}", after)):
        raise ValueError("cursor")
    path = Path(root) / "model" / "shadow.db"
    until = time.monotonic() + TIMEOUT
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.12)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA cache_size=-1024")
        db.set_progress_handler(lambda: int(time.monotonic() > until), 1000)
        db.execute("BEGIN")
        if after is not None:
            last = db.execute(
                "SELECT " + ORDER + " FROM shadow_forecasts WHERE shadow_id=? AND model_version=?",
                (after, VERSION),
            ).fetchone()
            if not last or not day <= last[0] < end:
                raise ValueError("unknown day key")
            c = db.execute(MORE, (VERSION, *last, end, LIMIT + 1))
        else:
            c = db.execute(FIRST, (VERSION, day, end, LIMIT + 1))
        size = 0
        rows = []
        cursor = None
        bad = 0
        n = 0
        for r in c:
            if n == LIMIT or time.monotonic() > until:
                if not n:
                    raise TimeoutError("page budget")
                break
            sid = r["shadow_id"]
            if not isinstance(sid, str) or not re.fullmatch("[a-f0-9]{24}", sid):
                raise sqlite3.DataError("unusable cursor")
            try:
                row = _detail(db, r)
                width = len(json.dumps(row, allow_nan=False)) + 2
                if width > 4096:
                    raise ValueError("oversize row")
                if size + width > MAX_BYTES:
                    break
                size += width
                rows.append(row)
            except (TypeError, KeyError, ValueError, RecursionError, OverflowError):
                bad += 1
            cursor = sid
            n += 1
        else:
            cursor = None
        return dict(
            schema=SCHEMA,
            model=VERSION,
            day=day,
            after=after,
            next_after=cursor,
            scanned=n,
            malformed=bad,
            columns=COLUMNS,
            rows=rows,
        )


def admin(req, root):
    if req.role != "admin":
        return 403, dict(error="admin_only")
    try:
        return 200, page(root, req.query or {})
    except ValueError:
        return 400, dict(error="invalid_component_query")
    except (sqlite3.Error, OSError, TimeoutError):
        return 503, dict(error="component_results_unavailable")
