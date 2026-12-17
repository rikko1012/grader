"""Bounded daily fits on verified settled pregame rows, never in a member request.

A fit is a disposable derivative of immutable receipts. Files contain no raw
stat lines or player IDs. The control workers own capture and settlement.
Eligibility, training day, cohorts and fitted rows are checked independently.
"""

from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time

from gradecore import conditional_counts as counts, line_feedback as lf
from . import event_clock, opportunity as op, tail_probability as tail

NATIVE = {"nba": "nmr1", "nfl": "rvs2"}
CACHE_LIMIT = 1024 * 1024
# Cap daily shared reads as well as fitting. Never use a timed-out partial fit.
SOURCE_WINDOW = 8192
VERSION = op.version("line-feedback-1", __file__, lf.__file__, event_clock.__file__)
START = op.ts(lf.REGISTERED)
COUNT_START = op.ts(counts.REGISTERED)
COUNT_VERSION = op.version("conditional-counts-1", __file__, counts.__file__, lf.__file__, event_clock.__file__)


def count_enabled(sport):
    return (os.getenv("SCOUT_COUNT_DISTRIBUTION", "1") == "1" and
            os.getenv("SCOUT_COUNT_DISTRIBUTION_" + sport.upper(), "1") == "1")


def enabled():
    return op.on() and bool(os.getenv("RENDER_SERVICE_ID")) and os.getenv("SCOUT_LINE_FEEDBACK", "1") == "1"


def regular(r):
    if (
        r["protocol"] != op.PROTOCOL
        or r["environment"] != "production"
        or not r.get("first_observation", True)
        or r.get("variant") not in ("standard", "balanced")
        or r.get("promotional")
        or sorted(r.get("sides_offered", ())) != ["over", "under"]
        or r["version"].startswith("research:")
        or set(r.get("flags", ())) & {"nonstandard_offer", "non_production", "one_sided_offer"}
    ):
        return False
    if r["sport"] not in NATIVE and r.get("tail_protocol") != tail.PROTOCOL:
        return False
    return (
        all(str(r.get(k) or "").strip() for k in op.IDENTITY + op.GROUP)
        and op.number(r.get("baseline"))
        and r["baseline"] >= 0
        and op.number(r.get("line"))
        and r["line"] >= 0
        and START <= op.ts(r["baseline_at"]) <= op.ts(r["issued"]) < op._deadline(r)
        and op.ts(r["known"]) <= op.ts(r["issued"])
    )


def cohort(row):
    quote = row.get("quote") or {}
    multipliers = sorted((s["side"], s.get("multiplier")) for s in quote.get("sides", []) if s.get("offered"))
    settlement = (row.get("rivals") or {}).get("settlement") or "unreported"
    return op.digest(
        [VERSION, *[row[k] for k in op.GROUP], row["variant"], settlement, row.get("tail_method"), multipliers]
    )


def make(row, actual, settled):
    return lf.Example(
        cohort(row),
        row["event"],
        row["player"],
        op.identity(row).hex(),
        op.ts(row["issued"]),
        op.ts(row["start"]),
        settled,
        row["line"],
        row["baseline"],
        row.get("raw_baseline_over"),
        actual,
    )


def _training(row, value, observed, pooled):
    sample = make(row, value, observed)
    if pooled is not None:
        group = counts.route(row)
        if group:
            # Strip the conditional probability. Only the physical result,
            # line and exact-version statistical forecast can cross apps.
            pooled[group].append(replace(sample, cohort=group, over=None))
    return sample


def _observations(con, sport, day, pooled=None):
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='audit_clock'").fetchone():
        return
    # Latest revision at the cutoff. Do not train on a subsequently retracted
    # result seen before that cutoff. A void must supersede an older win/loss.
    rows = con.execute(
        """
       SELECT p.k,p.body,p.receipt,p.sealed,x.ref,x.actual,x.available,x.observed
       FROM results x CROSS JOIN pairs p INDEXED BY by_ref ON p.ref=x.ref
       WHERE x.observed<? AND x.status='played' AND x.id=(
          SELECT max(z.id) FROM results z WHERE z.ref=x.ref AND z.observed<?)
          AND p.sport=? AND p.start>=? AND p.start<?
       ORDER BY x.id DESC,p.k DESC LIMIT ?""",
        (day, day, sport, day - lf.MAX_AGE, day, SOURCE_WINDOW),
    )
    for k, body, receipt, seal, ref, value, avail, observed in rows:
        batch = op.verified(body, receipt)
        (row,) = batch["forecasts"]
        if (
            row["sport"] != sport
            or op.identity(row) != k
            or row["ref"] != ref
            or batch["sealed"] != op.iso(seal)
        ):
            raise ValueError("changed receipt identity")
        if not regular(row) or not op.ts(row["start"]) < avail <= observed < day:
            continue
        outcome = dict(
            observed=op.iso(observed),
            available=op.iso(avail),
            timing=event_clock.find(con, sport, row["event"], observed),
        )
        if event_clock.confirmed(dict(row=row, sealed=batch["sealed"]), outcome):
            yield _training(row, value, observed, pooled)


def _native(con, sport, day, pooled=None):
    from gradecore import stat_revisions as settled_stats
    resolve = settled_stats.review(con, before=op.iso(day))
    prefix = NATIVE[sport]
    if not con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (prefix + "_rows",)
    ).fetchone():
        return
    # Only completely checked signed batches may enter a fit. Cache their IDs
    # for this read, not their contents. All result joins include the exact row.
    verified = set()
    sql = f"""SELECT p.row_json,t.result_json,t.settled_at,p.batch_id,s.registered,s.sealed,s.digest,s.n
          FROM fwd_results AS t INDEXED BY fwd_results_settled
          JOIN {prefix}_rows AS p ON p.row_id=t.row_id
          JOIN {prefix}_seals AS s ON s.batch_id=p.batch_id
          WHERE t.cohort=? AND t.settled_at<? AND t.settled_at>=? AND t.status='played'
             AND t.timing_unresolved=0
          ORDER BY t.settled_at DESC,t.rowid DESC LIMIT ?"""
    for raw, out, received, bid, reg, sealed, digest, n in con.execute(
        sql, (prefix, op.iso(day), op.iso(day - lf.MAX_AGE), SOURCE_WINDOW)
    ):
        r = json.loads(raw)
        if r["sport"] != sport or not regular(r) or r.get("first_observation") is not True:
            continue
        if bid not in verified:
            if not 1 <= n <= 3000 or reg != op.REGISTERED:
                raise ValueError("unknown native receipt")
            records = con.execute(
                f"SELECT seq,row_json FROM {prefix}_rows WHERE batch_id=? ORDER BY seq", (bid,)
            )
            rows = []
            for seq, doc in records:
                if seq != len(rows) or seq >= n:
                    raise ValueError("invalid native sequence")
                rows.append(json.loads(doc))
            if len(rows) != n or op.digest(dict(registered=reg, sealed=sealed, forecasts=rows)) != digest:
                raise ValueError("native seal mismatch")
            verified.add(bid)
        v, received = resolve(json.loads(out), received)
        if not (
            v["status"] == "played"
            and v["timing_unresolved"] is False
            and v["scheduled_start_changed"] is False
            and v["scheduled_start"] == r["start"]
            and v["sealed"] == sealed
            and all(
                r[k] == v[k]
                for k in op.IDENTITY
                + ("version", "line", "protocol", "issued", "baseline_forecast_id", "candidate_version")
            )
            and op.ts(r["issued"])
            <= op.ts(sealed)
            < op.ts(r["start"])
            < op.ts(v["available"])
            <= op.ts(received)
            < day
            and op.ts(sealed) <= op.ts(v["actual_start"]["not_started_seen_at"]) < op.ts(v["available"])
        ):
            continue
        yield _training(r, v["actual"], op.ts(received), pooled)


def train(path, sport, day, deadline, *, counts_only=False, include_counts=True):
    groups = defaultdict(list)
    pooled = defaultdict(list) if include_counts and count_enabled(sport) else None
    reader = _native if sport in NATIVE else _observations
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.015)) as con:
        con.execute("PRAGMA query_only=ON")
        con.execute("PRAGMA cache_size=-768")
        con.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
        con.execute("BEGIN")
        for row in reader(con, sport, day, pooled):
            if time.monotonic() > deadline:
                raise TimeoutError
            if not counts_only:
                groups[row.cohort].append(row)
    fitted = {}
    for key, records in groups.items():
        if time.monotonic() > deadline:
            raise TimeoutError
        fitted[key] = lf.fit(records, key, day)
    result = dict(sport=sport, version=VERSION, day=day, groups=fitted, rows=sum(map(len, groups.values())))
    if time.monotonic() > deadline:
        raise TimeoutError("daily refit budget")
    if pooled is not None:
        laws = {}
        for group, records in pooled.items():
            if time.monotonic() > deadline:
                # A timed-out secondary fit must not discard the first one.
                result["counts_deferred"] = True
                return result
            try:
                laws[group] = counts.fit(records, group, day)
            except (ValueError, ArithmeticError, ImportError, RuntimeError):
                laws[group] = dict(reason="fit_error")
        if time.monotonic() > deadline:
            return dict(result, counts_deferred=True)
        result.update(counts=laws, counts_version=COUNT_VERSION, counts_at=day)
    return result


def _read(cache, sport, day):
    if not cache.is_file() or cache.stat().st_size > CACHE_LIMIT:
        return None
    obj = json.loads(cache.read_bytes())
    data = obj["body"]
    if obj["digest"] != op.digest(data) or (data["sport"], data["version"], data["day"]) != (
        sport,
        VERSION,
        day,
    ):
        return None
    return data


def _replace(cache, data):
    js = op.encode(dict(digest=op.digest(data), body=data))
    if len(js) > CACHE_LIMIT or shutil.disk_usage(cache.parent).free < op.MIN_FREE:
        return
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=cache.parent, prefix="." + cache.name, delete=False) as f:
            tmp = Path(f.name)
            f.write(js)
        os.replace(tmp, cache)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def prepare(path, sport, now, budget=2.5):
    """Existing worker only. Read before opening any forecast write transaction."""
    if (
        sport not in op.SPORTS
        and sport not in NATIVE
        or not enabled()
        or not op.on(sport)
        or not path.is_file()
        or now < START
    ):
        return None
    day = int(now // lf.DAY) * lf.DAY
    cache = path.parent / ("line-feedback-" + sport + ".json")
    try:
        model = _read(cache, sport, day)
    except (ValueError, KeyError, TypeError, OSError):
        model = None
    deadline = time.monotonic() + budget
    boundary = int(now // counts.WINDOW) * counts.WINDOW
    if model is None:
        model = train(path, sport, day, deadline, include_counts=(boundary == day))
        _replace(cache, model)
        if model.get("counts_deferred") or time.monotonic() > deadline:
            return model
    # Keep the original experiment on its registered midnight vintage.
    # Games commonly settle just after midnight UTC. The separate count
    # model can learn from them in time for the next slate.
    if count_enabled(sport) and now >= COUNT_START and (
            model.get("counts_at") != boundary or model.get("counts_version") != COUNT_VERSION):
        try:
            fresh = train(path, sport, boundary, deadline, counts_only=True)
            if time.monotonic() > deadline or "counts" not in fresh:
                return dict(model, counts_deferred=True)
            model.update(counts=fresh["counts"], counts_at=boundary, counts_version=COUNT_VERSION)
            model.pop("counts_deferred", None)
            _replace(cache, model)
        except Exception:
            return dict(model, counts_deferred=True)
    return model


def match(model, row):
    if not model or model["sport"] != row["sport"] or not regular(row):
        return None
    t = op.ts(row["issued"])
    if not model["day"] <= op.ts(row["baseline_at"]) <= t < model["day"] + lf.DAY:
        return None
    key = cohort(row)
    m = model["groups"].get(key)
    result = (
        lf.estimate(
            m,
            cohort=key,
            event=row["event"],
            issued=t,
            line=row["line"],
            point=row["baseline"],
            over=row.get("raw_baseline_over"),
            cap=row["sport"] == "cs2" and row["stat"] == "kills",
        )
        if m
        else dict(reason="no_settled_cohort")
    )
    return dict(result, day=model["day"], version=VERSION, protocol=lf.PROTOCOL, cohort=key)


def annotate(model, row):
    """No changes on missing, bad or unsupported input. Never mutate the baseline."""
    try:
        trial = match(model, row)
        if trial and len(op.encode(trial)) < 620:
            row = dict(row, line_feedback=trial)
    except Exception:
        # Contain a failing experiment, including malformed historical inputs.
        return dict(row, line_feedback_error="trial_inputs")
    if (not trial or not count_enabled(row["sport"]) or
            model.get("counts_version") != COUNT_VERSION or model.get("counts_deferred") or
            not max(COUNT_START, model["counts_at"]) <= op.ts(row["baseline_at"]) <= op.ts(row["issued"])
            < model["counts_at"] + counts.WINDOW):
        return row
    try:
        group = counts.route(row)
        if group:
            law = model["counts"].get(group, {})
            estimate = counts.predict(law, group, row["event"], op.ts(row["issued"]),
                                      row["line"], row["baseline"],
                                      cap=row["sport"] == "cs2" and row["stat"] == "kills")
            if not lf.finite(row.get("raw_baseline_over")):
                estimate.pop("over", None)
                estimate.pop("push", None)
            estimate.update(version=COUNT_VERSION, day=model["counts_at"],
                            n=law.get("n", 0), events=law.get("events", 0))
            row = dict(row, count_distribution=estimate)
    except Exception:
        return dict(row, count_distribution_error="trial_inputs")
    return row
