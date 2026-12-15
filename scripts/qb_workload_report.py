"""Score sealed NFL workload scenarios separately from the live recommendations."""

from collections import Counter, defaultdict
from statistics import mean

from forecast_feedback import opportunity as op
from gradecore.projection_study import interval
from scripts import probability_report as scores
from scripts.nfl_receiving_report import _compare, _timing
from sports.model import qb_workload as qb


def _loss(played):
    groups = [row["event"] for row, _, y in played]
    loss = {
        tag: [abs(row[k] - y) for row, _, y in played] for tag, k in (("sm1", "baseline"), ("line", "line"))
    }
    trial = [abs(item["point"] - y) for _, item, y in played]
    deltas = {
        tag: interval([a - b for a, b in zip(trial, parent)], groups, reps=2000, seed=1215)
        for tag, parent in loss.items()
    }
    return {
        "mae": {k: mean(values) for k, values in dict(loss, full_role=trial).items()},
        "difference": deltas,
        "probability": _compare(played, "baseline"),
    }


def summarize(entries, seals):
    # Parent verifies hash, clocks and outcome identity. First offer wins even when
    # missing, pushed or void. A later revision can never replace a losing result.
    counts, excluded, errors = Counter(), Counter(), Counter()
    seen, groups = set(), defaultdict(list)
    for row, result in sorted(entries, key=lambda r: op.ts(seals[id(r[0])])):
        item = row.get("qb_workload")
        problem = row.get("qb_workload_error")
        if item is not None:
            qb.verify(row, item)
            if problem is not None:
                raise ValueError("QB estimate on failed capture")
        if item is None and problem is None:
            counts["without_annotation"] += 1
            continue
        key = tuple(row[k] for k in ("event", "player", "stat", "period", "platform"))
        if key in seen:
            counts["later_line"] += 1
            continue
        seen.add(key)
        if problem is not None:
            errors[str(problem)[:45]] += 1
            continue
        if "missing" in item:
            excluded[item["missing"]] += 1
            continue
        sealed = op.ts(seals[id(row)])
        if not op.ts(row["issued"]) <= sealed < item["until"]:
            counts["expired_before_seal"] += 1
            continue
        group = (
            tuple(row[k] for k in op.GROUP),
            scores._slice(row),
            item["model"],
            "under_15" if item["recent_attempts"] < 15 else "15_plus",
            "same_time" if op.ts(row["baseline_at"]) == op.ts(row["forecast_at"]) else "older_baseline",
        )
        if result is None:
            state = "pending"
        elif result["status"] == "void":
            state = "void"
        elif (
            result["status"] != "played"
            or result.get("timing_unresolved") is not False
            or not _timing(row, result)
            or op.ts(result["sealed"]) != sealed
        ):
            state = "timing_unconfirmed"
        else:
            state = "push" if result["actual"] == row["line"] else "decided"
        counts[state] += 1
        groups[group].append((state, row, item, result))

    output = []
    for (key, price, version, workload, timing), data in sorted(groups.items()):
        played = [(row, item, r["actual"]) for state, row, item, r in data if state in ("push", "decided")]
        output.append(
            dict(
                zip(op.GROUP, key),
                scenario_version=version,
                offer_terms=price,
                workload=workload,
                baseline_timing=timing,
                statuses=dict(Counter(x[0] for x in data)),
                score=_loss(played) if played else None,
            )
        )
    return {
        "protocol": qb.PROTOCOL,
        "registered": qb.PLAN["registered"],
        "groups": output,
        "counts": dict(counts),
        "abstained": dict(excluded),
        "errors": dict(errors),
        "automatic_release": False,
    }
