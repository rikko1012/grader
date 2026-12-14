"""Compact, owner-only reporting on the separate NFL touchdown cohort."""

from collections import Counter, defaultdict
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
import time
import zlib

from forecast_feedback import opportunity as op
from . import td_split as td


def metrics(entries):
    observed = []
    states = Counter()
    for row, r in entries:
        state = r.get("state", "unresolved")
        states[state] += 1
        if state != "observed":
            continue
        q = row["quote"]
        if (
            r["event"] != q["event"]
            or r["period"] != q["period"]
            or r["player"] != q["player"]
            or not td.whole(r["actual"])
            or r["over"] is not (r["actual"] > q["line"])
            or r.get("unresolved")
            or op.ts(r["start_proof"]["not_started_seen_at"]) < op.ts(row["sealed"])
            or op.ts(r["known"]) <= op.ts(q["start"])
        ):
            raise ValueError("unconfirmed touchdown outcome")
        observed.append((q, row["forecast"], r))
    group = dict(
        captured=len(entries),
        status=dict(states),
        observed=len(observed),
        events=len({q["event"] for q, f, r in observed}),
    )
    if not observed:
        return group

    def avg(fn):
        return sum(fn(q, f, r) for q, f, r in observed) / len(observed)

    group["mae"] = {
        key: avg(lambda q, f, r: abs(fn(q, f) - r["actual"]))
        for key, fn in (
            ("line", lambda q, f: q["line"]),
            ("history_p1", lambda q, f: q["control"]["projection"]),
            ("usage", lambda q, f: f["unadjusted"]),
            ("opponent", lambda q, f: f["mean"]),
        )
    }
    group["occurrence"] = {}
    for field in ("history_over", "base_over", "over"):
        vals = [(f[field], int(r["over"])) for q, f, r in observed]
        if not all(op.number(p) and 0 <= p <= 1 for p, _ in vals):
            raise ValueError("invalid TD chance")
        n = len(vals)
        predicted = sum(p for p, y in vals) / n
        rate = sum(y for p, y in vals) / n
        group["occurrence"][field] = dict(
            predicted=predicted,
            actual=rate,
            bias=predicted - rate,
            brier=sum((p - y) ** 2 for p, y in vals) / n,
            log_loss=-sum(math.log(max(1e-12, p if y else 1 - p)) for p, y in vals) / n,
        )
    return group


def report(con):
    groups = defaultdict(list)
    ignored = 0
    for k, blob, checksum, raw, revision in con.execute("""SELECT t.k,t.body,t.checksum,r.result,r.revision
         FROM td t LEFT JOIN outcomes r ON r.seq=(SELECT seq FROM outcomes WHERE k=t.k ORDER BY seq DESC LIMIT 1)
         ORDER BY t.sealed DESC LIMIT 5001"""):
        row = td.decode(blob, checksum, k)
        if not row["production"]:
            ignored += 1
            continue
        q = row["quote"]
        result = json.loads(raw) if raw else {}
        if raw and op.digest({a: v for a, v in result.items() if a != "known"}) != revision:
            raise ValueError("changed outcome")
        key = (row["version"], q["stat"], q["role"], q["period"], tuple(q["sides"]))
        groups[key].append((row, result))
    total = sum(map(len, groups.values()))
    if total + ignored > 5000:
        return 409, {"status": "review_size_limit"}
    worker = None
    if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='worker_info'").fetchone():
        status = con.execute("SELECT value FROM worker_info WHERE id=1").fetchone()
        if status:
            worker = json.loads(status[0])
            age = int(time.time() - worker["observed"])
            worker.update(age_seconds=age, stale=age < 0 or age > 1200)
    return 200, dict(
        sport="nfl",
        roster_protocol=td.roles.PROTOCOL,
        roster_enabled=td.on() and td.roles.on(),
        worker=worker,
        study=td.PROTOCOL,
        status="ok" if total else "no_capture",
        rows=total,
        non_production=ignored,
        activated=td.on(),
        automatic_release=False,
        inventory=con.execute("SELECT COUNT(*) FROM samples").fetchone()[0],
        last_seal=max((r["sealed"] for rows in groups.values() for r, _ in rows), default=None),
        comparable="observed official offensive counts only",
        payouts=None,
        groups=[
            dict(version=v, stat=s, role=role, period=p, sides=sides, **metrics(entries))
            for (v, s, role, p, sides), entries in sorted(groups.items())
        ],
    )


def admin(req, base):
    if req.role != "admin":
        return 403, {"error": "admin_only"}
    if any((req.query or {}).get(k) for k in ("cursor", "player", "event")):
        return 400, {"error": "aggregate_only"}
    path = Path(base) / "new_sports" / td.FOLDER / td.FILE
    if not path.is_file():
        return 200, dict(status="no_capture", rows=0, activated=td.on(), automatic_release=False)
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.04)) as con:
            due = time.monotonic() + 0.4
            con.set_progress_handler(lambda: int(time.monotonic() > due), 400)
            con.execute("PRAGMA query_only=ON")
            con.execute("BEGIN")
            return report(con)
    except sqlite3.OperationalError:
        return 503, {"error": "study_busy"}
    except (sqlite3.DatabaseError, TypeError, ValueError, KeyError, OverflowError, zlib.error):
        return 409, {"error": "invalid_touchdown_study"}
