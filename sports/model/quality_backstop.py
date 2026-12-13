"""Recover missing sm-1 monitoring reports without forcing a second daily fit.

Only run on an idle already-completed game day. This reader does not import the
training or verdict writers. Event receipt time bounds the settled scan. An
offline snapshot missing from both the hot store and the verified quote cache
is counted as rejected, never filled from current prices or current policy.
"""
from collections import Counter
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import math
import os
import time

from forecast_feedback import quality, quality_sources


def _time(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _check(end):
    if time.monotonic() >= end:
        raise quality.Bound


def _read(stack, path, end):
    from ..paired_cache import _source
    if not path.is_file():
        raise FileNotFoundError("missing source")
    con = _source(stack, path)
    con.set_progress_handler(lambda: int(time.monotonic() >= end), 4000)
    return con


def _point(x):
    try:
        pmf = json.loads(x["pmf_json"])
        if type(x["pmf_lo"]) is int and isinstance(pmf, list) and len(pmf) <= 10000:
            if abs(sum(pmf)-1) < .0001 and all(quality.chance(p) for p in pmf):
                return math.fsum((x["pmf_lo"] + i)*p for i, p in enumerate(pmf))
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def _last(learn, inputs, sport, now, end, counts):
    """Same sm-1 offer unit as gradecheck. Never pick an earlier revision for better coverage."""
    from .cal import _offer_id

    latest = {}
    # No status-based selection. Retain pushes, voids and missing outcomes.
    # A result cannot legitimately arrive before its event. Include an extra
    # UTC date on either edge and enforce the exact start window in the reader.
    after = _time(now - 15 * quality.DAY)
    sql = ("SELECT rowid AS seq,forecast_id AS fid,league,stat,event_id AS event,platform,line,side AS chosen,"
           "p_over AS po,p_under AS pu,p_push AS pp,status,outcome,value,forecast_at,settled_at "
           "FROM scorecard WHERE rowid>? AND superseded=0 AND model_version='sm-1' AND league=? AND "
           "platform IN ('prizepicks','underdog') AND p_over IS NOT NULL AND p_under IS NOT NULL "
           "AND (settled_at IS NULL OR settled_at>=?) ORDER BY rowid LIMIT 512")
    cursor = 0
    while True:
        _check(end)
        # Finish each statement before reading another database. Long-lived
        # cursors would pin the learning WAL while fetching all the revisions.
        records = learn.execute(sql, (cursor, sport, after)).fetchall()
        if not records:
            break
        cursor = records[-1]["seq"]
        counts["revisions"] += len(records)
        if counts["revisions"] > 120000:
            raise quality.Bound
        params = [rec["fid"] for rec in records]
        ids = dict(inputs.execute(
            "SELECT forecast_id,offer_record_id FROM inputs WHERE league=? "
            "AND model_version='sm-1' AND forecast_id IN (" + ",".join("?" * len(params)) + ")",
            [sport] + params))
        for record in records:
            r = dict(record)
            rid = r["rid"] = ids.get(r["fid"])
            key = (r["event"], r["platform"], _offer_id(rid, r["platform"]) if rid else r["fid"],
                   r["stat"], r["line"])
            if key not in latest or r["forecast_at"] > latest[key]["forecast_at"]:
                latest[key] = r
                if len(latest) > 30000:
                    raise quality.Bound
    counts["last_revision"] = len(latest)
    return sorted(latest.values(), key=lambda r: r["forecast_at"])


def _enrich(r, inputs, main, cache, now, counts):
    from ..capabilities import variant_of
    from ..paired_evidence import _quote

    if not r["rid"]:
        return "missing_input"
    x = inputs.execute("SELECT row_json, pmf_lo, pmf_json, artifact_sha, forecast_at FROM inputs "
                       "WHERE forecast_id=? AND offer_record_id=? AND length(row_json)<262144 "
                       "AND COALESCE(length(pmf_json),0)<131072", (r["fid"], r["rid"])).fetchone()
    if not x or x["forecast_at"] != r["forecast_at"]:
        return "input_clock"
    raw = json.loads(x["row_json"])
    r["start_utc"] = raw.get("start_utc")
    start = quality.stamp(r["start_utc"])
    if start <= now - 14 * quality.DAY:
        return "prior"
    if not r.get("settled_at") or not start <= quality.stamp(r["settled_at"]) <= now:
        return "outcome_clock"
    # A void settlement has a null outcome, even at an adjusted line.
    if r["status"] == "void":
        r["outcome"] = "void"
    elif r["status"] == "unresolved":
        r["outcome"] = None
    elif r["status"] == "push":
        if r["outcome"] != "push" or r["value"] != r["line"]:
            return "outcome_mismatch"
    elif (r["status"] not in ("win", "loss") or r["outcome"] not in ("over", "under")
          or r["chosen"] not in ("over", "under")
          or (r["chosen"] == r["outcome"]) != (r["status"] == "win")):
        return "outcome_mismatch"
    r.update(sha=x["artifact_sha"], mean=_point(x))
    if r["outcome"] in ("over", "under"):
        # raw.player_id is the feature provider ID (GSIS for NFL), while
        # the canonical offer is normally ESPN. Bind via the exact forecast,
        # offer record AND display receipt, not a provider ID string equality.
        o = _quote(main, r["rid"], cache)
        if (not o or any(o.get(n) != r[n] for n in ("league", "line", "platform", "stat"))
                or o.get("event_id") != r["event"] or not o.get("scope")
                or not raw.get("player_id") or not o.get("player_id")):
            return "missing_exact_offer"
        r.update(offer_scope=o["scope"], variant=variant_of(o))
        counts["exact_offer"] += 1
    return "usable"


def _items(paths, sport, now, end, counts):
    from ..paired_cache import path as cache_path
    from .shown import as_shown_many, path as shown_path
    if not shown_path().is_file():
        raise FileNotFoundError('missing display receipts')

    with ExitStack() as stack:
        learn, inputs, main = (_read(stack, paths[k], end) for k in ("learning", "inputs", "store"))
        extra = cache_path(paths["store"].parent)
        cache = _read(stack, extra, end) if extra.is_file() else None
        # An append or correction during the scan invalidates this attempt,
        # instead of joining half of each view.
        generation = learn.execute("PRAGMA data_version").fetchone()[0]
        rows = _last(learn, inputs, sport, now, end, counts)
        for i in range(0, len(rows), 256):
            _check(end)
            batch = rows[i:i + 256]
            valid = []
            for r in batch:
                try:
                    tag = _enrich(r, inputs, main, cache, now, counts)
                except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
                    tag = "unreadable"
                counts[tag] += 1
                if tag == "usable":
                    valid.append(r)
                elif tag != "prior":
                    yield None
            ids = {r["fid"]: r["platform"] for r in valid}
            snaps = as_shown_many(list(ids), ids)
            for r in valid:
                try:
                    item = quality_sources._sm(r, snaps.get(r["fid"]))
                    if item.get("result") in ("win", "loss"):
                        counts["eligible"] += 1
                    yield item
                except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
                    counts["unverified_display"] += 1
                    yield None
        _check(end)
        if learn.execute("PRAGMA data_version").fetchone()[0] != generation:
            raise quality.Bound
        if counts["last_revision"] > counts["prior"] and counts["usable"] == 0:
            raise ValueError("no usable evidence")
        if counts["exact_offer"] > 0 and not counts["eligible"]:
            raise ValueError("no display proof")


def recover(paths, *, at=None, budget=90.):
    """No modification of current reports, canonical records, grades, fits or receipts."""
    now = time.time() if at is None else at
    end = time.monotonic() + min(budget, 90.)
    root = paths["learning"].parent
    status = {}
    for sport in ("nba", "nfl"):
        doc = quality.read(root, sport, now=now)
        if doc.get("state") == "off":
            return {"state": "off"}
        if doc.get("state") == "ready" and doc["as_of"] // quality.DAY == now // quality.DAY:
            status[sport] = dict(state="current")
            continue
        counts = Counter()
        result = quality.write(root, sport, lambda: _items(paths, sport, now, end, counts),
                               now=now, budget=min(50., end - time.monotonic()),
                               provenance=lambda: dict(route='sm-1-receipts-1', counts=dict(counts)))
        status[sport] = dict(result, cohort="sm-1-receipts-1", counts=dict(counts))
    return status


def skipped(report, paths, enabled):
    """Only after a successful game-day run, never when waiting on data or a model."""
    if (not enabled or report.get("ran") is not False
            or not str(report.get("why")).startswith("already ran for game-day ")
            or os.getenv("SPORTS_DAILY_BACKFILL_1213", "1") != "1"
            or os.getenv("SCOUT_QUALITY_1213", "1") == "0"):
        return
    try:
        return recover(paths)
    except Exception as exc:
        return dict(state="error", reason=type(exc).__name__)
