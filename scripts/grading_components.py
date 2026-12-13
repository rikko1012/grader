"""PG-07 local replay of fixed pages from /admin/model/nba8-evidence.

Pass JSONL (optionally gzipped) in day, cursor order. All days, including
empty days, are compulsory. Do not interpret these rows as member exposure.
"""

from __future__ import annotations
import json
import gzip
import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

from gradecore.market_input import instant
from gradecore.market_snapshot import finite, present
from sports.component_evidence import SCHEMA, VERSION, COLUMNS
from sports.capabilities import NBA_STATS8_ALL, NBA_STATS8_TESTED

LO = date(2026, 11, 21)
HI = date(2026, 12, 13)
AT = instant("2026-12-13T13:00:00Z")


def pages(data, lo=LO, hi=HI):
    day = lo
    cursor = None
    read = bad = 0
    seen = set()
    for d in data:
        if (
            day > hi
            or d.get("schema") != SCHEMA
            or d.get("model") != VERSION
            or d.get("day") != day.isoformat()
            or tuple(d.get("columns") or ()) != COLUMNS
            or d.get("after") != cursor
            or not isinstance(d.get("rows"), list)
            or type(d.get("malformed")) is not int
            or d["malformed"] < 0
            or len(d["rows"]) + d["malformed"] != d["scanned"]
        ):
            raise ValueError("mismatched, partial or out-of-order page")
        for row in d["rows"]:
            r = dict(zip(COLUMNS, row, strict=True))
            stamp = r["forecast_at"]
            if not isinstance(stamp, str) or stamp[:10] != day.isoformat() or r["shadow_id"] in seen:
                raise ValueError("repeated or mismatched forecast")
            seen.add(r["shadow_id"])
            yield r
        read += d["scanned"]
        bad += d["malformed"]
        cursor = d["next_after"]
        if cursor is None:
            day += timedelta(days=1)
            seen.clear()
        elif not d["scanned"]:
            raise ValueError("cursor made no progress")
    if day != hi + timedelta(days=1):
        raise ValueError("unfinished extraction")
    if bad:
        raise ValueError(f"cannot certify horizon with {bad} malformed rows in {read} positions")


def _invalid(r):
    if (
        r["stat"] not in NBA_STATS8_ALL
        or (r["platform"], r["variant"]) not in NBA_STATS8_TESTED
        or r["sides"] not in ("over,under", "under,over")
        or not all(
            present(r[k]) for k in ["event_id", "player_id", "shadow_id", "artifact_sha", "offer_record_id"]
        )
    ):
        return "outside_market"
    if not all(
        finite(r[k]) and r[k] >= 0
        for k in ("line", "projection_mean", "ew_min", "l10_min", "prior_n", "p_over", "p_under", "p_push")
    ):
        return "incomplete"
    if not (type(r["in_pop"]) is bool and r["in_pop"] == (r["prior_n"] >= 5 and r["l10_min"] >= 15)):
        return "population_mismatch"
    masses = (r["p_over"], r["p_under"], r["p_push"])
    if (
        any(p > 1 for p in masses)
        or abs(sum(masses) - 1) > 1e-7
        or (not float(r["line"]).is_integer() and r["p_push"] > 1e-9)
        or r["p_push"] >= 1
    ):
        return "invalid_mass"
    if r["chosen_side"] not in ("over", "under"):
        return "no_side"
    selected = r["p_" + r["chosen_side"]]
    if not finite(r["p_side"]) or abs(selected - r["p_side"]) > 1e-7 or selected < max(masses[:2]) - 1e-7:
        return "side_mismatch"
    return None


def outcome(r, end, cutoff):
    if r["problem"]:
        return r["problem"]
    dt = instant(r.get("settled_at"))
    if not dt or dt <= end or not present(r.get("settlement_id")):
        return "settlement_clock"
    if dt > cutoff:
        return "late"
    if r["status"] in ("void", "unresolved", "reopened"):
        return r["status"]
    actual = r["value"]
    if not finite(actual) or actual < 0 or not float(actual).is_integer():
        return "bad_actual"
    over = actual > r["line"]
    correct = "push" if actual == r["line"] else ("win" if over == (r["chosen_side"] == "over") else "loss")
    return correct if correct == r["status"] else "result_conflict"


def select(rows, *, exact=False, cutoff=AT):
    """Freeze the horizon before looking at any outcomes, including holds."""
    groups = defaultdict(list)
    starts = {}
    n = Counter()
    for r in rows:
        n["scanned"] += 1
        at = instant(r["forecast_at"])
        start = instant(r["event_start"])
        if not at or not start or not present(r["event_id"]):
            raise ValueError("unusable event clock")
        if at > cutoff:
            n["future_issue"] += 1
            continue
        event = r["event_id"]
        starts[event] = min(starts.get(event, start), start)
        k = tuple(r[key] for key in ("event_id", "player_id", "stat", "platform", "variant", "artifact_sha"))
        if not finite(r["line"]):
            raise ValueError("missing line")
        groups[k + ((r["line"],) if exact else ())].append((at, r))
    chosen = []
    for key, values in groups.items():
        start = starts[key[0]]
        ok = [(t, r) for t, r in values if t <= start - 1800]
        n["late_issue"] += len(values) - len(ok)
        if not ok:
            continue
        last = max(t for t, r in ok)
        newest = [r for t, r in ok if t == last]
        n["replaced"] += len(ok) - len(newest)
        if len(newest) != 1:
            n["ambiguous"] += len(newest)
            continue
        r = newest[0]
        why = _invalid(r)
        if why:
            n[why] += 1
            continue
        result = outcome(r, start, cutoff)
        n["kept"] += 1
        z = {
            **r,
            "result": result,
            "control_over": r["p_over"] / (r["p_over"] + r["p_under"]),
            "version": VERSION,
            "effective_start": start,
            "phase": "saved_shadow_only",
        }
        if result not in ("win", "loss", "push"):
            z.update(value=None, status=None)
        chosen.append(z)
    return n, chosen


def run(src, dest, exact):
    with (gzip.open if src.name.endswith(".gz") else open)(src, "rt", encoding="utf8") as f:
        n, selected = select(pages(json.loads(s) for s in f), exact=exact)
    with gzip.open(dest, "xt", encoding="utf8") as f:
        for r in selected:
            f.write(json.dumps(r, allow_nan=False) + "\n")
    print(
        json.dumps(
            {
                "version": VERSION,
                "flow": dict(n),
                "status": dict(Counter(r["result"] for r in selected)),
                "decided_events": len({r["event_id"] for r in selected if r["result"] in ("win", "loss")}),
                "release": False,
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--exact", action="store_true")
    args = p.parse_args()
    run(args.input, args.output, args.exact)
