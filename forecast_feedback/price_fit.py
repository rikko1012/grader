"""Bounded in-memory NBA and NFL comparison at the native receipt boundary."""
from __future__ import annotations

import hashlib
import json
import math
import os
import time

from gradecore import book_rules, market_input, market_rivals as mr, market_snapshot, price_law
from . import opportunity as op

VERSION = op.version("price-law-1", __file__, price_law.__file__, market_snapshot.__file__,
                     market_input.__file__, mr.__file__, book_rules.__file__)
START = op.ts(price_law.REGISTERED)
MAX_QUOTES = 128
BUDGET = 1.5
SKIP_ROLE = {"target_not_in_recent_rotation", "team_changed", "teammate_id_unmapped",
             "target_ruled_out", "outside_validated_population", "thin_history", "target_not_in_last3"}


def _price_rows(quotes, at):
    rows, mains, alts = [], {}, {}
    for rid, obj, last, updated in quotes:
        # Only primary two-way markets, with source and underlying rules known.
        if book_rules.family_of(book_rules.base_book(obj.platform)) == book_rules.UNLISTED:
            continue
        if obj.platform in market_snapshot.EXCHANGES:
            continue
        try:
            terms = mr._terms(obj, last, updated)
            if getattr(obj, "listed_time_kind", None) == "start":
                terms["expires"] = mr._at(obj.listed_start_utc)
                if terms["expires"] <= at:
                    terms["availability"] = "suspended"
            if not rid:
                terms["rule_version"] = None
            listing = mr._listing(obj, terms, rid, at)
            if listing:
                read, ids = listing
                if terms["variant"] == "main":
                    mains.setdefault(read, []).append(ids)
                else:
                    alts[len(rows)] = listing
        except (ValueError, TypeError, AttributeError):
            # Leave an invalid observation to bar a fallback to a different,
            # earlier line from the same book.
            terms = None
        rows.append(dict(source=obj.platform, id=str(rid), quote=terms))
    # Apply the pre-existing proof for two distinct products in one
    # provider read. No identity, no exception for an alternate.
    for i, (read, ids) in sorted(alts.items(), reverse=True):
        if read in mains and all(all(a != b for a, b in zip(ids, main)) for main in mains[read]):
            del rows[i]
    return rows


def _sha(p):
    # Matches sports.model.forward.build_forecast, not the dashboard mean
    # (which can legitimately have been recorded before shape calibration).
    raw = json.dumps([round(float(v), 15) for v in p])
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _role(row, res, at, base):
    if not res.get("ok") or res.get("point_only") or not res.get("box_known_at"):
        return
    if (set(base.reason_codes) | set(res.get("flags", [])) | set(row.get("flags", []))) & SKIP_ROLE:
        return
    if any(op.ts(t) > at for t in [res["box_known_at"], res.get("availability_observed_at"),
                                   res.get("line_at")] if t):
        return
    role = ((res.get("components") or {}).get("minutes") or {}).get("role") or {}
    if role.get("basis") == "pregame_lineup":
        if type(role.get("starter")) is not bool or not role.get("observed_at") or op.ts(role["observed_at"]) > at:
            return
    if row["sport"] == "nba" and role.get("basis") not in ("recent_starter_rate", "pregame_lineup"):
        return
    if not op.number(row["candidate"]) or not math.isclose(
            float(res["mean"]), row["candidate"], abs_tol=1e-6):
        return
    return res["pmf"], int(res["lo"])


def calculate(row, obj, base, role, source, inputs, low, *, history_key):
    """Use neither a market-blended control nor the sm-1 dashboard overlay."""
    if (row.get("environment") != "production" or row.get("first_observation") is not True
            or row.get("stat") not in price_law.STATS.get(row.get("sport"), ())
            or row["period"] != "full_game" or not mr._ordinary(obj)
            or row["platform"] not in ("prizepicks", "underdog")
            or len(source) > MAX_QUOTES or row["line"] != obj.line):
        return
    key = row["event"], row["player"], row["stat"]
    if (key != (obj.event_id, obj.player_id, obj.stat) or obj.platform != row["platform"]
            or obj.scope != row["period"] or obj.league != row["sport"]
            or key != (base.event_id, base.player_id, base.stat) or base.line != obj.line
            or base.forecast_id != row["baseline_forecast_id"]
            or base.artifact_version != row["version"]
            or base.model_version != "sm-1" or "statistical_only" not in base.reason_codes
            or any(c.startswith(("cal-mi", "pmf_cap:", "mi-1")) for c in base.reason_codes)):
        return
    t, lock = op.ts(row["forecast_at"]), op.ts(row["start"])
    if obj.listed_time_kind == "start":
        lock = min(lock, op.ts(obj.listed_start_utc))
    if not (START <= t == op.ts(row["baseline_at"]) == op.ts(base.forecast_at)
            and op.ts(row["known"]) <= op.ts(row["issued"]) < lock and t <= op.ts(row["issued"])):
        return
    # Distribution keys are raw history IDs. The book uses canonical IDs.
    # The recorder already bound these through the exact game and player.
    pmf = inputs[history_key][0]
    shape = dict(base.distribution)
    if shape.get("pmf_lo") != low or _sha(pmf) != shape.get("pmf_sha"):
        return
    target = mr._terms(obj)
    sources = _price_rows(source, t)
    prices = [q for q in price_law.observations(target, sources, t, lock) if q[-1] > op.ts(row["issued"])]
    result = price_law.project(pmf, int(low), obj.line, prices, _role(row, role, t, base))
    result.update(version=VERSION, prices=prices, as_of=t, target_lock=lock,
                  source=op.digest([target, lock, sources, shape["pmf_sha"], row["components_sha"]]))
    if len(op.encode(result)) > 1536:
        raise ValueError("evidence limit")
    return result


def alive_through(result, sealed, start):
    """Both the target and every book must still be open at the batch seal."""
    if not isinstance(result, dict):
        return False
    lock, prices = result.get("target_lock"), result.get("prices")
    return (op.number(lock) and op.number(sealed) and op.number(start) and sealed < lock <= start
            and isinstance(prices, (tuple, list))
            and all(isinstance(q, (tuple, list)) and len(q) == 7
                    and op.number(q[-1]) and sealed < q[-1] for q in prices))


def attach(recorder, row, obj, base, role, history_key):
    """Budget applies to all markets in this league, not each offer."""
    context = getattr(recorder, "_law_inputs", None)
    used = getattr(recorder, "_law_time", 0.)
    if not context or os.getenv("SPORTS_PRICE_LAW", "1") != "1":
        return row
    if os.getenv("SPORTS_PRICE_LAW_" + row["sport"].upper(), "1") != "1":
        return row
    if used >= BUDGET:
        # Count skipped attempts only. Never write to the stored receipt,
        # consume its byte allowance or change the order of the next pass.
        counters = getattr(recorder, "c", None)
        if isinstance(counters, dict):
            counters["price_law_budget"] = counters.get("price_law_budget", 0) + 1
        return row
    started = time.monotonic()
    try:
        quotes, distributions, lo = context
        sources = quotes.get((obj.event_id, obj.player_id, obj.stat), ())
        result = calculate(row, obj, base, role, sources, distributions, lo, history_key=history_key)
        if result is not None:
            return dict(row, price_law=result)
        return row
    finally:
        recorder._law_time = used + time.monotonic() - started
