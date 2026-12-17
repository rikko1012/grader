"""Private, paginated, read-only export for opportunity-1214.

No fits, scans of member tables, or scoring in HTTP workers. SQLite gives
the first page one snapshot. Subsequent pages keep the same forecast, result and optional recheck limits.
The receiver verifies complete sealed batches before using any results.
"""
from __future__ import annotations

import base64
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time
import zlib

from . import opportunity as op, single_offer, period_receipts, published_offer, cfb_receipts, nhl_receipts

LIMIT = 48
NATIVE = {"nba": "nmr1", "nfl": "rvs2"}
RESEARCH = {"cfb", "nhl", "nba"}
# A private NBA comparison against the existing joint research baseline.
# Its receipt and result tables never mix with live sm-1 controls.
SUPPLEMENT = {"nba": ("n8r1", "2026-12-14T16:33:12Z",
                      "01f659397b27b0eb05cda8fa177f734a53032d94ad41efea093a3470090e4bbd")}


def study(sport, basis):
    if basis == "line" and sport == "nfl":
        return ("nop1", "2026-12-14T16:39:49Z",
                "b4a7023ce7e4a25bcd931f022b255f5835e47410fd793f4ac932495d05c664e7")
    if basis == "history" and sport in SUPPLEMENT:
        return SUPPLEMENT[sport]
    return NATIVE.get(sport), op.REGISTERED, op.PROTOCOL


def _uint(n):
    return type(n) is int and 0 <= n < (1 << 63)


def _position(sport, pos):
    if sport in NATIVE:
        return _uint(pos)
    return (isinstance(pos, list) and len(pos) == 2 and op.number(pos[0])
            and 0 <= pos[0] < 1e11 and isinstance(pos[1], str)
            and len(pos[1]) == 40 and bytes.fromhex(pos[1]).hex() == pos[1])


def _cursor(sport, basis, token):
    if not token:
        return None
    try:
        if not isinstance(token, str) or len(token) > 512:
            raise ValueError
        s, b, end, rid, after, *extra = json.loads(base64.b64decode(token, altchars=b"-_", validate=True))
        if extra:
            if len(extra) > 2 or not all(_uint(x) for x in extra):
                raise ValueError
            # The joint NBA history reader also freezes late stat corrections.
            # It has no price recheck stream, so that slot must remain zero.
            native = sport in NATIVE and basis == "production"
            history = (sport in SUPPLEMENT and basis == "history" and len(extra) == 2
                       and extra[0] == 0 and extra[1] > 0)
            if not (native or history):
                raise ValueError
        if (s == sport and b == basis and _uint(rid) and _position(s, end)
                and _position(s, after) and after < end):
            return (end, rid, after, *extra)
    except (ValueError, TypeError, OverflowError, RecursionError):
        pass
    raise ValueError("invalid page cursor")


def _next(key):
    return base64.urlsafe_b64encode(op.encode(key)).decode("ascii")


def _offer_rows(con, sport, bounds):
    if bounds is None:
        newest = con.execute(
            "SELECT sealed,k FROM pairs WHERE sport=? ORDER BY sealed DESC,k DESC LIMIT 1", (sport,)).fetchone()
        if not newest:
            return [], None
        end = [newest[0], newest[1].hex()]
        rid = con.execute("SELECT coalesce(max(id),0) FROM results").fetchone()[0]
        after = [0.0, '0'*40]
    else:
        end, rid, after = bounds
    page = con.execute("""
        SELECT p.sealed,p.k,p.ref,p.body,p.receipt,x.status,x.actual,x.available,x.observed,x.id
        FROM pairs p LEFT JOIN results x ON x.id=(
            SELECT id FROM results WHERE ref=p.ref AND id<=? ORDER BY id DESC LIMIT 1)
        WHERE p.sport=? AND (p.sealed,p.k)>(?,?) AND (p.sealed,p.k)<=(?,?)
        ORDER BY p.sealed,p.k LIMIT ?
    """, (rid, sport, after[0], bytes.fromhex(after[1]), end[0], bytes.fromhex(end[1]), LIMIT+1)).fetchall()
    rows = []
    clocks = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='audit_clock'").fetchone()
    from . import event_clock
    for stamp, k, ref, body, dg, status, actual, avail, observed, idx in page[:LIMIT]:
        batch = op.verified(body, dg)
        row, = batch["forecasts"]
        if (op.identity(row) != k or row["sport"] != sport or row["ref"] != ref
                or batch["sealed"] != op.iso(stamp)):
            raise ValueError("mismatched receipt")
        result = None
        if status:
            result = dict(ref=ref, status=status, actual=actual, available=op.iso(avail),
                          observed=op.iso(observed), result_id=idx)
            if clocks:
                proof = event_clock.find(con, sport, row["event"], observed)
                if proof:
                    result["timing"] = proof
        rows.append(dict(batch=k.hex(), digest=dg, seq=0, count=1, registered=batch["registered"],
                         sealed=batch["sealed"], row=row, result=result))
    return rows, (end, rid, [page[LIMIT-1][0], page[LIMIT-1][1].hex()]) if len(page) > LIMIT else None


def _native_rows(con, sport, bounds, basis):
    prefix = study(sport, basis)[0]  # fixed table names only
    line_only = prefix == "nop1"
    results = "nop1_results" if line_only else "fwd_results"
    clause = "" if line_only else "x.cohort=? AND "
    params = () if line_only else (prefix,)
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                       (prefix+"_rows",)).fetchone():
        return [], None
    if bounds is None:
        end = con.execute(f"SELECT coalesce(max(rowid),0) FROM {prefix}_rows").fetchone()[0]
        rid = con.execute(f"SELECT coalesce(max(rowid),0) FROM {results}").fetchone()[0]
        after = 0
    else:
        end, rid, after = bounds[:3]
    ceiling = 0
    if basis == "production" and con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fwd_market_retry'").fetchone():
        # Keep old three-position cursors valid and never add new receipts during pagination.
        ceiling = (con.execute("SELECT coalesce(max(rowid),0) FROM fwd_market_retry").fetchone()[0]
                   if bounds is None else bounds[3] if len(bounds) >= 4 else 0)
    # The correction ceiling, like the other three watermarks, is frozen on page one.
    from gradecore import stat_revisions as settled_stats
    high = (settled_stats.ceiling(con) if bounds is None else bounds[4] if len(bounds) == 5 else 0) if not line_only else 0
    resolve = settled_stats.review(con, through=high)
    page = con.execute(f"""
        SELECT r.rowid, r.row_json,r.batch_id,s.registered,s.sealed,s.digest,s.n,r.seq,r.row_id,
               x.result_json,x.settled_at
        FROM {prefix}_rows r
        LEFT JOIN {prefix}_seals s ON s.batch_id=r.batch_id
        LEFT JOIN {results} x ON {clause}x.row_id=r.row_id AND x.rowid<=?
        WHERE r.rowid>? AND r.rowid<=? ORDER BY r.rowid LIMIT ?
    """, (*params, rid, after, end, LIMIT+1)).fetchall()
    rows = []
    has_wait = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trial_wait'").fetchone()
    for _, raw, key, reg, stamp, digest, count, seq, row_id, result, observed in page[:LIMIT]:
        row = json.loads(raw)
        if not digest or row["sport"] != sport:
            raise ValueError("unsealed forecast")
        evidence, observed = resolve(json.loads(result), observed) if result else (None, observed)
        rows.append(dict(batch=key, digest=digest, seq=seq, count=count, registered=reg,
                         sealed=stamp, row=row, result=evidence, settled_at=observed))
        if ceiling:
            extra = con.execute("""SELECT receipt FROM fwd_market_retry
                                   WHERE cohort=? AND row_id=? AND rowid<=?""",
                                (prefix, row_id, ceiling)).fetchone()
            if extra:
                rows[-1]["later_market"] = json.loads(extra[0])
        if has_wait and not result:
            waiting = con.execute("""SELECT reason,last_check,next_check,attempts,aged FROM trial_wait
                                     WHERE cohort=? AND row_id=?""", (prefix,row_id)).fetchone()
            if waiting:
                rows[-1]["follow_up"] = dict(zip(("reason","checked","next","checks","daily"), waiting))
    resume = (end, rid, page[LIMIT-1][0]) if len(page) > LIMIT else None
    if resume and high:
        return rows, (*resume, ceiling, high)
    return rows, (*resume, ceiling) if resume and ceiling else resume


def response(folder, sport, query):
    from . import esports_single
    singles = esports_single if sport in esports_single.SPORTS else single_offer
    basis = query.get("basis", "production")
    if (sport not in op.SPORTS and sport not in NATIVE) or (
            basis != "production" and not (basis == "history" and sport in RESEARCH)
            and not (basis == "single" and sport in singles.SPORTS)
            and not (basis == "period" and sport in period_receipts.SPORTS)
            and not (basis == cfb_receipts.BASIS and sport == "cfb")
            and not (basis == nhl_receipts.BASIS and sport == "nhl")
            and not (basis in published_offer.STORES and sport in published_offer.SPORTS)
            and not (basis == "line" and sport == "nfl")):
        return 400, {"error": "invalid_workload_source"}
    try:
        bounds = _cursor(sport, basis, query.get("cursor"))
    except ValueError:
        return 400, {"error": "invalid_cursor"}
    file = Path(folder) / ("shadow.db" if sport in NATIVE else op.FILE)
    data = dict(sport=sport, basis=basis, rows=[], next=None, protocol=study(sport,basis)[2])
    if basis in published_offer.STORES:
        file = Path(folder) / published_offer.STORES[basis] / op.FILE
        data["published_protocol"] = published_offer.PROTOCOL
        if basis == "published_side":
            data["single_protocol"] = single_offer.PROTOCOL
    if basis == "single":
        file = Path(folder) / singles.STORE / op.FILE
        data["single_protocol"] = singles.PROTOCOL
    if basis == "period":
        file = Path(folder) / period_receipts.STORE / op.FILE
        data["period_protocol"] = period_receipts.PROTOCOL
    if basis == cfb_receipts.BASIS:
        file = Path(folder) / cfb_receipts.STORE / op.FILE
        data["receiving_protocol"] = cfb_receipts.PROTOCOL
    if basis == nhl_receipts.BASIS:
        file = Path(folder) / nhl_receipts.STORE / op.FILE
        data["power_play_protocol"] = nhl_receipts.PROTOCOL
    if not file.is_file():
        if bounds:
            return 409, {"error": "snapshot_changed"}
        return 200, dict(data, status="no_capture")
    try:
        with closing(sqlite3.connect(file.resolve().as_uri()+"?mode=ro", uri=True, timeout=.06)) as con:
            deadline = time.monotonic()+.35
            con.set_progress_handler(lambda: int(time.monotonic() > deadline), 2000)
            con.execute("PRAGMA query_only=ON")
            con.execute("BEGIN")
            if sport in NATIVE:
                rows, resume = _native_rows(con, sport, bounds, basis)
            else:
                rows, resume = _offer_rows(con, sport, bounds)
                if basis == cfb_receipts.BASIS and any(not cfb_receipts.valid(r["row"]) for r in rows):
                    raise ValueError("mismatched receiving receipt")
                if basis == nhl_receipts.BASIS and any(not nhl_receipts.valid(r["row"]) for r in rows):
                    raise ValueError("mismatched power-play receipt")
    except sqlite3.OperationalError:
        return 503, {"error": "workload_store_busy_or_unavailable"}
    except (KeyError, TypeError, ValueError, sqlite3.DatabaseError, OverflowError, zlib.error):
        return 409, {"error": "invalid_workload_receipt"}
    if bounds and not rows:
        return 409, {"error": "snapshot_changed"}
    data.update(rows=rows, status="ok" if rows else "no_capture",
                next=_next([sport, basis, *resume]) if resume else None)
    return 200, data


def sports(req, base):
    if req.role != "admin":
        return 403, {"error": "admin_only"}
    q = req.query or {}
    sport = q.get("sport")
    if sport in ("soccer", "tennis"):
        from sports.expansion_board import root
        folder = root(sport)
    elif sport in NATIVE:
        folder = Path(base) / "model"
    elif sport in op.SPORTS - {"dota", "lol", "cs2"}:
        folder = Path(base) / "new_sports"
        if q.get("basis") in ("history", "period", cfb_receipts.BASIS, nhl_receipts.BASIS) and sport in RESEARCH:
            folder = folder / sport
    else:
        return 400, {"error": "unknown_sport"}
    return response(folder, sport, q)
