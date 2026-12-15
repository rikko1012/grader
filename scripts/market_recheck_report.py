"""Score later prices separately from contemporaneous forecasts, on matched decisions only."""

from collections import Counter, defaultdict

from forecast_feedback import market_recheck as late, opportunity as op
from scripts.probability_report import _score


def summarize(ordered, now, get_result):
    late._check_protocol()
    seen = set()
    counts = Counter()
    by_group = defaultdict(list)
    fields = (*op.GROUP, "variant", "route", "settlement")
    for f in ordered:
        row = f["row"]
        if "later_market" in f:
            late.verify(f, now)
        if (
            row.get("environment") != "production"
            or row.get("promotional")
            or (
                row.get("variant") not in {"balanced", "standard"}
                or sorted(row.get("sides_offered", ())) != ["over", "under"]
                or set(row.get("flags", ())) & {"non_production", "one_sided_offer", "nonstandard_offer"}
            )
        ):
            continue
        key = op.identity(row)
        if key in seen:
            if "later_market" in f:
                counts["later_revision"] += 1
            continue
        seen.add(key)
        if not late.eligible(row) or row["rivals"]["start"] <= op.ts(late.REGISTERED):
            continue
        counts["originals_missing_price"] += 1
        if "later_market" not in f:
            counts["without_later_pair"] += 1
            continue
        counts["with_later_pair"] += 1
        price = f["later_market"]
        result = get_result(f, now)
        if result is None:
            counts["pending"] += 1
        elif result["status"] == "void":
            counts["void"] += 1
        elif not result["verified"] or op.ts(result["actual_start"]["not_started_seen_at"]) <= price["sealed"]:
            counts["timing_unconfirmed"] += 1
        elif result["actual"] == row["line"]:
            counts["push"] += 1
        else:
            counts["decided"] += 1
            group = tuple(row[k] for k in (*op.GROUP, "variant")) + (
                row["rivals"]["route"],
                row["rivals"]["settlement"],
            )
            by_group[group].append(
                (
                    row["event"],
                    result["actual"] - row["line"],
                    (row["raw_baseline_over"], 0.0),
                    (price["over"], 0.0),
                )
            )
    groups = []
    for g, v in sorted(by_group.items()):
        score = _score(v)
        # Neither market side assigns push mass. Score only conditional outcomes.
        for k in ("baseline", "candidate", "candidate_minus_baseline"):
            del score[k]["brier_with_push"]
        groups.append(dict(group=dict(zip(fields, g)), scores=score))
    return dict(
        protocol=late.PROTOCOL,
        baseline="earlier_raw_statistical",
        candidate="later_exact_market",
        same_time=False,
        automatic_release=False,
        counts=dict(counts),
        groups=groups,
    )
