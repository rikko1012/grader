"""PG-05B. Bounded raw model and component replay. Offline only.

All candidates are ablations. A scorecard is not a member receipt. Payout,
promotion, grade and exposure decisions must not be inferred from these rows.
"""

from dataclasses import asdict
import math
import numpy as np

from scripts import grading_history as source
from gradecore.market_snapshot import finite
from gradecore.feature_trials import Signal, trial
from sports.model import dists, nflfix

NFL = ("snap_3", "opportunity_6")
NBA = ("minutes_5_vs_10", "starter_10", "absent", "pace", "short_rest", "absent_x_shots")
CAP = 0.9


def repair(o, z):
    """Test precisely the existing pc-cap repair, without changing any switch."""
    if o.cohort.sport != "nfl" or max(o.control, 1 - o.control) < 0.85:
        return {"status": "outside_band"}
    if o.independent is None or nflfix.CAP_CODE in (z.get("reason_codes") or ()):
        return {"status": "control_not_raw"}
    pmf, lo = z.get("pmf"), z.get("lo")
    if type(lo) is not int or not isinstance(pmf, list) or not pmf:
        return {"status": "pmf_unavailable"}
    if len(pmf) > 1600 or not all(finite(v) and 0 <= v <= 1 for v in pmf) or abs(math.fsum(pmf) - 1) > 1e-6:
        return {"status": "invalid_pmf"}
    obs = dists.line_probs(pmf, lo, o.line)
    if not all(
        finite(z.get(k)) and abs(z[k] - v) <= 1e-7 for k, v in zip(("p_over", "p_under", "p_push"), obs)
    ):
        return {"status": "mismatched_masses"}
    p, w = nflfix.cap_repair(np.asarray(pmf, float), lo, o.line, cap=CAP)
    a, b, push = dists.line_probs(p, lo, o.line)
    if not a + b:
        return {"status": "no_decision_mass"}
    return {
        "status": "paired",
        "control_push": obs[2],
        "p_over": a / (a + b),
        "push": push,
        "weight": w,
        "zero": pmf[-lo] if -len(pmf) < lo <= 0 else None,
    }


def signals(o, z):
    """Only values persisted with this exact forecast. No window rebuilt today."""
    x = z.get("features") or {}

    def fields(*names):
        return all(finite(x.get(k)) for k in names)

    def emit(name, v):
        return Signal(name, float(v), o.at, "sm-1/input/" + o.key)

    if o.independent is None:
        return
    if o.cohort.sport == "nfl":
        if fields("l3_snap"):
            yield emit("snap_3", x["l3_snap"])
        k = {
            "rush_att": "l6_carries",
            "rush_yds": "l6_carries",
            "rec": "l6_targets",
            "rec_yds": "l6_targets",
            "pass_yds": "l6_pass_att",
        }.get(o.cohort.stat)
        if k and fields(k):
            yield emit("opportunity_6", x[k])
    elif o.cohort.sport == "nba":
        if fields("l5_min", "l10_min"):
            yield emit("minutes_5_vs_10", x["l5_min"] - x["l10_min"])
        for name, k in (
            ("starter_10", "starter_rate10"),
            ("absent", "absent_share"),
            ("pace", "opp_pace_l10"),
        ):
            if fields(k):
                yield emit(name, x[k])
        if fields("rest_days") and x["rest_days"] >= 0:
            yield emit("short_rest", int(x["rest_days"] < 2))
        if fields("absent_share", "l5_fga_pm"):
            yield emit("absent_x_shots", x["absent_share"] * x["l5_fga_pm"])


def audit(rows, exact=False):
    """Yield the paired predictions with refusal reasons for every selected offer."""
    picked, tally = source.select(rows, exact)
    labels = {}
    results = {}
    fx = {}
    pairs = {}
    by_sport = {}
    for token, (o, z) in picked.items():
        actual, kind = source._outcome(o, z)
        results[token] = kind
        tally["outcome_" + kind] += 1
        if actual is not None:
            labels[token] = actual
        sig = list(signals(o, z))
        fx[token] = {v.name: v.value for v in sig}
        by_sport.setdefault(o.cohort.sport, []).append((o, sig))
        pairs[token] = {}
    for sport, offers in by_sport.items():
        if sport not in ("nba", "nfl"):
            raise ValueError("require NBA or NFL")
        decisions = [labels[o.token] for o, _ in offers if o.token in labels]
        for o, p in trial(offers, decisions, NFL if sport == "nfl" else NBA):
            pairs[o.token][p.signal] = asdict(p)

    def rows_out():
        for token, (o, z) in picked.items():
            side = "over" if o.control >= 0.5 else "under"
            decisive = max(o.control, 1 - o.control)
            actual = labels.get(token)
            market = o.market_p
            yield {
                "id": o.key,
                "seq": z["seq"],
                "cohort": asdict(o.cohort),
                "event": o.event,
                "player": o.player,
                "line": o.line,
                "side": side,
                "decision": results[token],
                "at": o.at,
                "start": o.start,
                "revision": z["revision"],
                "settlement": z["settlement_id"],
                "allowed": source._sides(z["offer"]),
                "projection": z.get("projection_mean"),
                "actual": actual.actual if actual else None,
                "result_known": actual.known if actual else None,
                "display_p_over": source.shown(z, o),
                "display_basis": (z.get("display_evidence") or {}).get("mode"),
                "independent": o.independent is not None,
                "input_context": {
                    name: (z.get("features") or {}).get(name)
                    for name in (
                        "position",
                        "prior_n",
                        "l3_snap",
                        "l6_pass_att",
                        "l6_targets",
                        "l6_carries",
                        "week",
                        "season",
                    )
                },
                "decision_side_available": side in source._sides(z["offer"]),
                "original_reasons": z.get("reason_codes"),
                "control": o.control,
                "saved_push": z.get("p_push"),
                "market_p_over": market,
                "eligible_books": len(o.market.prices),
                "books": [
                    dict(zip(("family", "source", "p_over", "observed", "available", "until"), book))
                    for book in o.market.prices
                ],
                "market_state": (z.get("market") or {}).get("state"),
                "book_exclusion": o.market.reason,
                "drops": dict(o.market.drops),
                "raw_disagreement": None
                if market is None or decisive < 0.85
                else abs(o.control - market) >= 0.20 - 1e-12,
                "repair": repair(o, z),
                "features": fx[token],
                "tests": pairs[token],
                "verified_wind": None,
                "entry_roi": None,
            }

    return tally, rows_out()


def main():
    """Run with python -m scripts.grading_sm_trials. No network access or promotion."""
    import argparse
    import gzip
    import hashlib
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pages", type=Path, help="One complete JSON object per page, in cursor order")
    parser.add_argument("output", type=Path, help="New .jsonl.gz, one record per selected offer")
    parser.add_argument("--exact", action="store_true")
    args = parser.parse_args()
    raw = hashlib.sha256()
    with args.pages.open("rb") as f:
        for chunk in iter(lambda: f.read(1048576), b""):
            raw.update(chunk)
    with (gzip.open if args.pages.suffix == ".gz" else open)(args.pages, "rt", encoding="utf8") as f:
        counts, rows = audit(source._pages(f), args.exact)
    with gzip.open(args.output, "xt", encoding="utf8") as out:
        for row in rows:
            out.write(json.dumps(row, allow_nan=False) + "\n")
    print(
        json.dumps(
            dict(
                protocol="PG-05B",
                counts=counts,
                eligible_for_release=False,
                input_sha256=raw.hexdigest(),
                exact=args.exact,
            ),
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
