"""Private NFL receiving trial. The parent verifies seals and matches native results first."""

from __future__ import annotations

import math
from collections import Counter, defaultdict

from forecast_feedback import opportunity as op
from gradecore.projection_study import interval
from scripts import probability_report as score
from sports.model import receiving_volume as rv


def _timing(row, result):
    bracket = result.get("actual_start") or {}
    try:
        return (
            result["verified"] is True
            and result["scheduled_start_changed"] is False
            and op.ts(result["event_start_at_result"]) == op.ts(row["start"])
            and op.ts(result["sealed"])
            <= op.ts(bracket["not_started_seen_at"])
            < op.ts(bracket["first_live_observed_at"])
            <= op.ts(result["available"])
        )
    except (KeyError, TypeError, ValueError):
        return False


def _compare(played, control):
    pairs = [
        (row["event"], y - row["line"], score._read(row, control), (item["over"], item["push"]))
        for row, item, y in played
    ]
    report = score._score(pairs)
    changed = [(e, delta, a, b) for e, delta, a, b in pairs if delta and (a[0] - 0.5) * (b[0] - 0.5) < 0]
    report["changed_sides"] = {
        "n": len(changed),
        "events": len({e for e, *_ in changed}),
        "baseline_hits": sum((delta > 0) == (a[0] > 0.5) for _, delta, a, _ in changed),
        "candidate_hits": sum((delta > 0) == (b[0] > 0.5) for _, delta, _, b in changed),
    }
    return report


def _loss(played):
    groups = [row["event"] for row, _, _ in played]
    loss = {
        tag: [abs(row[k] - y) for row, _, y in played]
        for tag, k in (("sm1", "baseline"), ("rvs2", "candidate"), ("line", "line"))
    }
    trial = [abs(item["point"] - y) for _, item, y in played]
    paired = {
        tag: interval([a - b for a, b in zip(trial, parent)], groups, reps=2000, seed=1215)
        for tag, parent in loss.items()
    }
    return {
        "mae": {
            tag: math.fsum(values) / len(values) for tag, values in dict(loss, receiving=trial).items()
        },
        "receiving_minus": paired,
        "zero_yards": {
            "expected": math.fsum(item["zero_yards"] for _, item, _ in played) / len(played),
            "actual": sum(y == 0 for _, _, y in played) / len(played),
        },
        "versus_sm1": _compare(played, "baseline"),
        "versus_rvs2": _compare(played, "candidate"),
    }


def summarize(entries, seals):
    """Separate candidate-only matched metrics. Abstentions never inherit control values."""
    counts, missing, failures = Counter(), Counter(), Counter()
    groups = defaultdict(list)
    for row, result in entries:
        item = row.get("receiving_volume")
        if "receiving_volume_error" in row:
            if item is not None:
                raise ValueError("chance on failed comparison")
            failures[str(row["receiving_volume_error"])[:45]] += 1
            continue
        if item is None:
            counts["without_annotation"] += 1
            continue
        rv.verify(row, item)
        if "missing" in item:
            missing[item["missing"]] += 1
            continue
        if op.ts(seals[id(row)]) >= item["until"]:
            counts["expired_before_seal"] += 1
            continue
        identity = tuple(row[k] for k in op.GROUP)
        key = identity, score._slice(row), item["model"], item["game_line"], item["availability"]
        if result is None:
            reason = "pending"
        elif result["status"] == "void":
            reason = "void"
        elif result["status"] != "played" or not _timing(row, result):
            reason = "timing_unconfirmed"
        elif result["actual"] == row["line"]:
            reason = "push"
        else:
            reason = "decided"
        counts[reason] += 1
        groups[key].append((reason, row, item, result))
    output = []
    for (parent, (variant, multipliers, method), version, script, availability), group in sorted(
        groups.items()
    ):
        played = [
            (row, item, result["actual"])
            for reason, row, item, result in group
            if reason in ("push", "decided")
        ]
        decisions = [row for row, _, y in played if y != row["line"]]
        events = len({r["event"] for r in decisions})
        days = len({op.iso(op.ts(r["start"]))[:10] for r in decisions})
        summary = dict(
            zip(op.GROUP, parent),
            variant=variant,
            multipliers=multipliers,
            method=method,
            model=version,
            game_line=script,
            availability=availability,
            receipts=len(group),
            counts=dict(Counter(x[0] for x in group)),
            decided_events=events,
            decided_days=days,
            sample_minimum_only=len(decisions) >= 500 and events >= 60 and days >= 7,
            automatic_release=False,
        )
        if played:
            summary.update(_loss(played))
        output.append(summary)
    return {
        "protocol": rv.PROTOCOL,
        "registered": rv.PLAN["registered"],
        "groups": output,
        "counts": dict(counts),
        "abstained": dict(missing),
        "errors": dict(failures),
        "automatic_release": False,
    }
