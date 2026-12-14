"""Private prospective scores. Consume only the verified workload reader's groups."""

from collections import Counter, defaultdict
from types import SimpleNamespace
from gradecore import line_feedback as lf
from forecast_feedback import opportunity as op, line_worker as worker
from scripts.line_feedback_replay import _scores


def _validate(r, h):
    if h["protocol"] != lf.PROTOCOL or not worker.regular(r):
        raise ValueError("unregistered line comparison")
    day = h["day"]
    if (
        day % lf.DAY
        or not day <= op.ts(r["baseline_at"]) <= op.ts(r["issued"]) < day + lf.DAY
        or worker.cohort(r) != h["cohort"]
        or h["version"] != worker.VERSION
    ):
        raise ValueError("line cohort or day mismatch")
    for prediction, sample in (("point", "point_sample"), ("over", "probability_sample")):
        if prediction not in h:
            continue
        n, e = h[sample]
        value = h[prediction]
        if not (
            type(n) is int
            and type(e) is int
            and lf.TRAIN_PLAYERS <= n <= lf.MAX_ROWS
            and lf.TRAIN_EVENTS <= e <= n
            and len(h["source"]) == 64
            and not h.get("reason")
            and lf.finite(value)
            and value >= 0
        ):
            raise ValueError("bad line fit")
        if prediction == "over" and (
            not lf.finite(r.get("raw_baseline_over"))
            or value > 1
            or (r["sport"] == "cs2" and r["stat"] == "kills" and not 0.22 <= value <= 0.78)
        ):
            raise ValueError("over estimate outside protocol")
    if not h.get("reason") and not ({"point", "over"} & h.keys()):
        raise ValueError("unexplained abstention")


def summarize(entries):
    """Split at each source and model boundary, keeping every eligible abstention."""
    waiting = Counter()
    by = defaultdict(list)
    for r, outcome in sorted(entries, key=lambda it: (op.ts(it[0]["issued"]), it[0]["offer"])):
        h = r.get("line_feedback") or {}
        if not worker.regular(r):
            waiting["other_protocol_or_ineligible"] += 1
            continue
        if h:
            if h.get("version") != worker.VERSION:
                waiting["other_version"] += 1
                continue
            _validate(r, h)
        else:
            h = dict(reason=r.get("line_feedback_error", "not_captured"))
        by[worker.cohort(r)].append((r, outcome, h))
    result = []
    for k, group in sorted(by.items()):
        sample = group[0][0]
        seen = set()
        dedup = Counter()
        played = []
        for row, outcome, h in group:
            identity = (row["event"], row["player"])
            if identity in seen:
                dedup["later_offer_for_player"] += 1
                continue
            seen.add(identity)
            dedup[h.get("reason", "forecast")] += 1
            if outcome is None:
                dedup["pending"] += 1
            elif outcome.get("verified") is not True:
                dedup["timing_unconfirmed"] += 1
            elif outcome["status"] == "void":
                dedup["void"] += 1
            elif outcome["status"] == "played":
                actual = outcome["actual"]
                if actual == row["line"]:
                    dedup["push"] += 1
                played.append(
                    (
                        SimpleNamespace(
                            event=row["event"],
                            actual=actual,
                            point=row["baseline"],
                            line=row["line"],
                            over=row.get("raw_baseline_over"),
                        ),
                        h,
                    )
                )
        panels = {}
        for metric in ("point", "over"):
            valid = [
                (r, h)
                for r, h in played
                if (
                    r.over is not None and r.actual != r.line
                    if metric == "over"
                    else r.point is not None and r.actual >= 0 and float(r.actual).is_integer()
                )
            ]
            for kind, data in [("all", valid), ("fitted", [(r, h) for r, h in valid if metric in h])]:
                if data:
                    panels[metric + "_" + kind] = _scores(data, [r.event for r, h in data], metric == "point")
        result.append(
            dict(key=k, variant=sample["variant"], offers=len(seen), counts=dict(dedup), panels=panels)
        )
    return dict(
        cohorts=result,
        excluded=dict(waiting),
        protocol=lf.PROTOCOL,
        version=worker.VERSION,
        automatic_release=False,
        actual_entry_roi=None,
    )
