"""One later, pregame market observation for a previously unpriced native control.

No model imports, edits of a forecast or result, or writes to the member store.
The optional observation exists outside the parent's original signed batch.
"""

import hashlib
import json
import os
import shutil
import time
from collections import Counter
from pathlib import Path
from statistics import median

from gradecore import book_rules, market_input, market_rivals as mr

from . import opportunity as op

REGISTERED = "2026-12-15T01:11:37Z"
PROTOCOL = "2e17f94f4897baaa56391a011714a300c41d7aaa8e32bb555edab525255e74c1"
FILE = Path(mr.__file__).with_name("market_recheck_1214.json")
LIMIT = 12000
BYTES = 1900
PREFIX = {"nba": "nmr1", "nfl": "rvs2"}
ALLOWED = {"no_verified_prices", "one_independent_price", "prices_disagree"}


def _require(ok, why):
    if not ok:
        raise ValueError(why)


def _check_protocol():
    data = FILE.read_bytes().replace(b"\r\n", b"\n")
    _require(
        hashlib.sha256(data).hexdigest() == PROTOCOL and json.loads(data)["parent"] == mr.PROTOCOL,
        "registration_mismatch",
    )


def eligible(row):
    rv = row.get("rivals")
    return (
        isinstance(rv, dict)
        and rv.get("version") == mr.VERSION
        and rv.get("protocol") == mr.PROTOCOL
        and rv.get("model") == "sm-1"
        and rv.get("reason") in ALLOWED
        and rv.get("estimates", {}).get("market") is None
        and row.get("first_observation") is True
        and row.get("environment") == "production"
        and row.get("protocol") == op.PROTOCOL
        and row.get("sport") in PREFIX
        and row.get("period") == "full_game"
        and row.get("platform") in ("prizepicks", "underdog")
        and row.get("promotional") is False
        and (
            row.get("variant") == "standard"
            or (row.get("platform") == "underdog" and row.get("variant") == "balanced")
        )
        and sorted(row.get("sides_offered", ())) == ["over", "under"]
        and not set(row.get("flags", ())) & {"non_production", "one_sided_offer", "nonstandard_offer"}
        and str(row.get("version")).startswith("sm-1:")
        and op.number(row.get("raw_baseline_over"))
        and 0 <= row["raw_baseline_over"] <= 1
        and rv["estimates"].get("statistical") == row["raw_baseline_over"]
        and rv.get("signature") == op.digest({k: v for k, v in rv.items() if k != "signature"})
    )


def _valid_data(row, data, seal, digest, now):
    rv = row["rivals"]
    at, stamped = data["cut"], data["sealed"]
    limit = min(op.ts(row["start"]), op.ts(row["lock"]), rv["start"])
    _require(
        data["protocol"] == PROTOCOL
        and data["parent"] == op.digest(row)
        and data["batch_digest"] == digest
        and data["original_sealed"] == seal,
        "parent_mismatch",
    )
    _require(
        all(op.number(data[n]) for n in ("cut", "sealed", "seen", "checked", "known", "until", "over")),
        "invalid_clock",
    )
    _require(
        op.ts(row["issued"]) <= op.ts(seal) < data["seen"] <= data["known"] <= at <= stamped <= now
        and op.ts(REGISTERED) <= at
        and 0 < data["checked"] <= data["seen"]
        and stamped < data["until"] <= min(limit, data["checked"] + 1800),
        "outside_window",
    )
    families = set()
    ps = []
    for family, book, p, checked, known, expires in data["prices"]:
        rule = market_input.rule_matches(book, row["sport"], row["line"])
        _require(
            family == book_rules.family_of(book)
            and family not in (book_rules.UNLISTED, book_rules.family_of(row["platform"]))
            and family not in families
            and book not in book_rules.NEVER_A_SOURCE
            and book not in ("thunderpick", "kalshi", "polymarket")
            and rule
            and rule <= known
            and all(op.number(n) for n in (checked, known, expires, p))
            and 0 < checked <= known <= at
            and data["until"] <= expires <= checked + 1800
            and 0 < p < 1,
            "invalid_constituent",
        )
        families.add(family)
        ps.append(p)
    _require(
        len(ps) >= 2
        and max(ps) - min(ps) < 0.08 - 1e-12
        and median(ps) == data["over"]
        and len(bytes.fromhex(data["source_hash"])) == 32,
        "invalid_consensus",
    )


def verify(f, now):
    data = f["later_market"]
    row = f["row"]
    _require(
        eligible(row)
        and data.get("signature") == op.digest({k: v for k, v in data.items() if k != "signature"}),
        "invalid_market_recheck",
    )
    _valid_data(row, data, f["sealed"], f["digest"], now)


def _matching(row, rid, o, event, cutoff):
    rv = row["rivals"]
    a = (
        o.league,
        o.event_id,
        o.player_id,
        o.stat,
        o.scope,
        o.platform,
        str(o.offer_id),
        o.variant,
        o.line,
        rid,
        o.rule_version,
    )
    b = tuple(
        row[n]
        for n in (
            "sport",
            "event",
            "player",
            "stat",
            "period",
            "platform",
            "offer",
            "variant",
            "line",
            "offer_record_id",
        )
    )
    _require(
        a == (*b, rv["settlement"]) and mr._ordinary(o) and mr._at(o.known_at) == rv["target_known"],
        "changed_target",
    )
    target = row["quote"]
    sides = [
        dict(
            side=s.side,
            offered=s.offered,
            price=s.price,
            price_format=s.price_format,
            multiplier=getattr(s, "multiplier", None),
        )
        for s in o.sides
    ]
    _require(
        target["sides"] == sides
        and target["source_stat"] == getattr(o, "source_stat", None)
        and target["line"] == o.line
        and target["source_updated_at"] == o.source_updated_at,
        "changed_quote",
    )
    _require(
        event
        and event.league == o.league
        and event.event_id == o.event_id
        and event.status == "scheduled"
        and mr._at(event.known_at) <= cutoff
        and mr._at(event.start_utc) == op.ts(row["start"]),
        "event_unverified",
    )


def _candidate(row, seal, digest, rid, o, times, event, raw, cutoff, counts):
    if not eligible(row):
        counts["outside_population"] += 1
        return
    _matching(row, rid, o, event, cutoff)
    start = min(op.ts(row["start"]), op.ts(row["lock"]), row["rivals"]["start"])
    if o.listed_time_kind == "start":
        start = min(start, mr._at(o.listed_start_utc))
    obs, provider = times[rid]
    current = mr._terms(o, obs, provider)
    seen = mr._at(obs)
    stamp = mr._at(current["source_updated_at"]) if current["source_updated_at"] is not None else seen
    _require(
        op.ts(seal) < seen == current["observed_at"] <= current["known_at"] <= cutoff and stamp <= seen,
        "target_not_seen_again",
    )
    _require(cutoff < min(stamp + 1800, start), "expired_target")
    deadlines = {}
    for qid, q, last, src in raw:
        if q.scope != o.scope or q.line != o.line:
            continue
        _require(qid in times and times[qid] == (last, src), "mixed_windows")
        if q.listed_time_kind == "start":
            book = book_rules.base_book(q.platform)
            deadlines[book] = min(deadlines.get(book, start), mr._at(q.listed_start_utc))
    ref, source, _ = mr.quote_bundle(o, raw, cutoff, start)
    if ref.reason:
        counts[ref.reason] += 1
        return
    until = min(start, stamp + 1800, *(min(p[-1], deadlines.get(p[1], start)) for p in ref.prices))
    return dict(
        protocol=PROTOCOL,
        parent=op.digest(row),
        batch_digest=digest,
        original_sealed=seal,
        cut=cutoff,
        seen=seen,
        known=current["known_at"],
        checked=stamp,
        until=until,
        source_hash=source,
        prices=list(ref.prices),
        over=ref.p,
    )


def _setup(con, prefix):
    _require(prefix in PREFIX.values(), "unknown_cohort")
    # The native records are append-only. SQLite appends rowid to this
    # index, so the first receipt is one seek per current offer revision.
    con.execute(f"CREATE INDEX IF NOT EXISTS {prefix}_market_offer ON {prefix}_rows(offer_record_id)")
    con.execute("""CREATE TABLE IF NOT EXISTS fwd_market_retry(
       cohort TEXT NOT NULL, row_id TEXT NOT NULL, receipt TEXT NOT NULL, PRIMARY KEY(cohort,row_id))""")
    for action in ("UPDATE", "DELETE"):
        con.execute(f"""CREATE TRIGGER IF NOT EXISTS market_retry_no_{action} BEFORE {action}
                     ON fwd_market_retry BEGIN SELECT RAISE(ABORT,'market observations are immutable'); END""")


def _read(con, prefix, keys):
    # A model-only refresh replaces *_last.row_id but does not replace the
    # offer revision. Only the first sealed row has the signed rival terms.
    # Never substitute a different revision, or a later eligible forecast.
    for i in range(0, len(keys), 128):
        part = keys[i : i + 128]
        yield from con.execute(
            f"""SELECT l.offer_record_id,r.row_id,r.row_json,s.sealed,s.digest
            FROM {prefix}_last l JOIN {prefix}_rows r ON r.rowid=(
                SELECT f.rowid FROM {prefix}_rows f INDEXED BY {prefix}_market_offer
                WHERE f.offer_record_id=l.offer_record_id ORDER BY f.rowid LIMIT 1)
            JOIN {prefix}_seals s ON s.batch_id=r.batch_id
            WHERE l.offer_record_id IN ({",".join("?" for _ in part)})
            AND EXISTS (SELECT 1 FROM {prefix}_rows h WHERE h.row_id=l.row_id
                        AND h.offer_record_id=l.offer_record_id)
            AND NOT EXISTS (SELECT 1 FROM fwd_market_retry m WHERE m.cohort=? AND m.row_id=r.row_id)
            ORDER BY l.offer_record_id""",
            (*part, prefix),
        )


def capture(rec, window, events, *, clock=time.time, budget=1.0):
    """Read the same bounded source window as the native worker. No re-fetches."""
    if (
        os.getenv("SPORTS_MARKET_RECHECK", "1") != "1"
        or not os.getenv("RENDER_SERVICE_ID")
        or not op.on(rec.SPORT)
        or not getattr(rec, "rivals", None)
    ):
        return {"off": 1}
    con, prefix = rec.con, rec.PREFIX
    cutoff = mr._at(rec.forecast_at)
    if (
        not window
        or not window.stamp
        or window.league != rec.SPORT
        or PREFIX.get(rec.SPORT) != prefix
        or con is None
        or con.in_transaction
        or cutoff < op.ts(REGISTERED)
    ):
        return {"no_window": 1}
    _check_protocol()
    file = con.execute("PRAGMA database_list").fetchone()[2]
    if file and shutil.disk_usage(file).free < op.MIN_FREE:
        return {"disk_floor": 1}
    deadline = time.monotonic() + budget
    stats = Counter()
    targets = {}
    for rid, o in window.rows:
        if o.platform in ("prizepicks", "underdog") and o.scope == "full_game" and o.league == rec.SPORT:
            sources = rec.rivals.quotes.get((o.event_id, o.player_id, o.stat), ())
            if len({q.platform for _, q, _, _ in sources if q.line == o.line and q.scope == o.scope}) >= 2:
                targets[rid] = (o, sources)
    stats["screen"] = len(targets)
    if not targets:
        return dict(stats)
    _setup(con, prefix)
    if con.execute("SELECT count(*) FROM fwd_market_retry").fetchone()[0] >= LIMIT:
        return dict(stats, cap=1)
    planned = []
    for rid, key, raw, seal, digest in _read(con, prefix, sorted(targets)):
        if time.monotonic() >= deadline or len(planned) >= 500:
            stats["budget"] += 1
            break
        try:
            row = json.loads(raw)
            o, quotes = targets[rid]
            data = _candidate(
                row, seal, digest, rid, o, window.by_id, events.get(o.event_id), quotes, cutoff, stats
            )
            if data:
                planned.append((key, data, row))
        except (ValueError, KeyError, AttributeError, TypeError, OverflowError) as e:
            why = (
                str(e)
                if type(e) is ValueError
                and str(e)
                in (
                    "changed_target",
                    "changed_quote",
                    "event_unverified",
                    "target_not_seen_again",
                    "expired_target",
                    "mixed_windows",
                )
                else "unverified_terms"
            )
            stats[why] += 1
    if planned:
        with con:
            con.execute("BEGIN IMMEDIATE")
            space = LIMIT - con.execute("SELECT count(*) FROM fwd_market_retry").fetchone()[0]
            for key, data, row in planned:
                if space <= 0:
                    stats["cap"] += 1
                    break
                data["sealed"] = clock()
                if not data["cut"] <= data["sealed"] < data["until"]:
                    stats["outside_window"] += 1
                    continue
                _valid_data(row, data, data["original_sealed"], data["batch_digest"], data["sealed"])
                data["signature"] = op.digest(data)
                blob = op.encode(data)
                if len(blob) > BYTES:
                    stats["size"] += 1
                    continue
                used = con.execute(
                    """INSERT INTO fwd_market_retry VALUES (?,?,?)
                                 ON CONFLICT(cohort,row_id) DO NOTHING""",
                    (prefix, key, blob.decode()),
                ).rowcount
                stats["written"] += used
                space -= used
    return dict(stats)
