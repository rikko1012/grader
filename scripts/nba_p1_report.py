"""Measure three pregame NBA point totals on identical, timing-proven outcomes.

The original nba8 vs n8r1 report, version, and release policy are unchanged.
A rechecked control is never presented as evidence from its earlier issue.
"""

from collections import Counter
from statistics import fmean

from forecast_feedback import opportunity as op
from gradecore.projection_study import interval
from sports.model import nba_p1_receipt as capture


def _outcome_proof(row, result, sealed):
    actual = result["actual_start"]
    ns = op.ts(actual["not_started_seen_at"])
    ns_source = actual["not_started_source"]
    available = op.ts(result["available"])
    sources = result["result_sources"]
    parts = capture.MARKETS[row["stat"]]
    live = actual.get("first_live_observed_at")
    live_source = actual.get("first_live_source")
    return (result.get("verified") is True and not result["timing_unresolved"]
            and op.number(result["actual"]) and 0 <= result["actual"] == int(result["actual"])
            and result["scheduled_start_changed"] is False
            and op.ts(result["event_start_at_result"]) == op.ts(row["start"])
            and ns_source["record_id"] and op.ts(ns_source["observed_at"]) <= ns
            and op.ts(sealed) <= ns < available
            and (not live or (ns < op.ts(live) and live_source["record_id"]
                              and live_source["status"] in {"in_progress", "final"}))
            and len(sources) == len(parts) and {r["stat"] for r in sources} == set(parts)
            and len({r["record_id"] for r in sources}) == len(parts)
            and all(r["record_id"] and ns < op.ts(r["observed_at"]) <= available for r in sources))


def _measure(rows):
    points = ("history_p1", "nba8", "n8r1", "line")
    events = [r["event"] for r in rows]
    errors = {k: [r[k] - r["actual"] for r in rows] for k in points}

    def difference(other):
        values = [abs(a)-abs(b) for a, b in zip(errors["n8r1"], errors[other])]
        return interval(values, events, reps=2000, seed=1217)

    directions = [r for r in rows if all(r[k] != r["line"] for k in
                                         ("actual", "history_p1", "nba8", "n8r1"))]
    return dict(
        n=len(rows), events=len(set(events)), players=len({r["player"] for r in rows}),
        mae={k: fmean(map(abs, v)) if v else None for k, v in errors.items()},
        signed_bias={k: fmean(v) if v else None for k, v in errors.items()},
        n8r1_minus_p1=difference("history_p1"), n8r1_minus_line=difference("line"),
        pushes=sum(r["line"] == r["actual"] for r in rows), decisions=len(directions),
        correct={k: sum((r[k] > r["line"]) == (r["actual"] > r["line"]) for r in directions)
                 for k in ("history_p1", "nba8", "n8r1")},
    )


def summarize(entries, seals):
    """Call after opportunity_report's sealed identity and first-offer checks."""
    paired, rechecked, excluded = [], [], Counter()
    matched = 0
    for row, result in entries:
        if op.ts(row["baseline_at"]) < op.ts(capture.REGISTERED):
            excluded["before_registration"] += 1
            continue
        if "p1_reference" not in row:
            excluded["no_reference"] += 1
            continue
        sealed = seals[id(row)]
        try:
            snapshot = capture.validate(row, sealed)
            original, baseline = op.ts(row["stored_control_at"]), op.ts(row["baseline_at"])
            if original > baseline:
                raise ValueError("control after comparison")
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError, capture.Missing):
            excluded["invalid_receipt"] += 1
            continue
        matched += 1
        if row["candidate"] is None:
            excluded["no_candidate"] += 1
        elif result is None:
            excluded["pending"] += 1
        elif result["status"] == "void":
            excluded["void"] += 1
        else:
            try:
                ok = result["status"] == "played" and _outcome_proof(row, result, sealed)
            except (ValueError, KeyError, TypeError, OverflowError):
                ok = False
            if not ok:
                excluded["result_unverified"] += 1
                continue
            target = paired if original == baseline else rechecked
            target.append(dict(player=row["player"], event=row["event"], actual=result["actual"],
                               line=row["line"], history_p1=snapshot["projection"],
                               nba8=row["baseline"], n8r1=row["candidate"]))
    return dict(version=capture.VERSION, registered=capture.REGISTERED, offers=len(entries),
                eligible_since_registration=len(entries)-excluded["before_registration"],
                reference_coverage=matched, excluded=dict(excluded), original=_measure(paired),
                recomputed_at_recheck=_measure(rechecked), automatic_release=False)
