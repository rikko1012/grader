"""Read private workload-evidence pages (one JSON document per line).

Run with python -m scripts.opportunity_report path-to-pages.jsonl.
No access to production, training, threshold changes or promotion.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import time

from forecast_feedback import opportunity as op, period_receipts, cfb_receipts, nhl_receipts
from forecast_feedback.workload_evidence import NATIVE, study
from gradecore.projection_study import interval
from gradecore.release import forward_readiness


def _check(ok, reason):
    if not ok:
        raise ValueError(reason)


def _verify(page_set, now):
    _check(page_set and not page_set[-1].get("next"), "empty or incomplete export")
    seen, batches = set(), defaultdict(list)
    sport, basis = page_set[0]["sport"], page_set[0]["basis"]
    _, registration, protocol = study(sport, basis)
    line_only = basis == "line"
    from forecast_feedback import published_offer as pub
    single = basis in ("single", "published_side")
    published = basis in pub.STORES
    if published:
        _check(sport in pub.SPORTS, "invalid published sport")
    period = basis == "period"
    if period:
        _check(sport in period_receipts.SPORTS, "unsupported period sport")
    receiving = basis == cfb_receipts.BASIS
    if receiving:
        _check(sport == "cfb", "unsupported receiving sport")
    power_play = basis == nhl_receipts.BASIS
    if power_play:
        _check(sport == "nhl", "unsupported power-play sport")
    if single:
        from forecast_feedback import esports_single, single_offer
        if sport in esports_single.SPORTS:
            single_offer = esports_single
        _check(sport in single_offer.SPORTS, "unsupported single-side sport")
    if line_only:
        _check(sport=="nfl", "unknown control")
    for i, page in enumerate(page_set):
        if published:
            _check(page.get("published_protocol") == pub.PROTOCOL, "wrong published protocol")
        else:
            _check("published_protocol" not in page, "unexpected published source")
        if period:
            _check(page.get("period_protocol") == period_receipts.PROTOCOL, "wrong period protocol")
        if receiving:
            _check(page.get("receiving_protocol") == cfb_receipts.PROTOCOL, "wrong receiving protocol")
        else:
            _check("receiving_protocol" not in page, "unexpected receiving source")
        if power_play:
            _check(page.get("power_play_protocol") == nhl_receipts.PROTOCOL, "wrong power-play protocol")
        else:
            _check("power_play_protocol" not in page, "unexpected power-play source")
        if single:
            _check(page.get("single_protocol") == single_offer.PROTOCOL, "wrong supplement")
        _check((page["sport"], page["basis"], page["protocol"]) == (sport, basis, protocol),
               "mixed sources")
        _check(page["status"] == "ok" if page["rows"] else
               page["status"] == "no_capture" and len(page_set) == 1, "unavailable evidence")
        _check((bool(page["next"]) == (i+1 < len(page_set))) and page["next"] not in seen,
               "missing or repeated page")
        seen.add(page["next"])
        for fact in page["rows"]:
            batches[fact["batch"]].append(fact)
    for facts in batches.values():
        s = facts[0]
        _check(s["count"] == len(facts) and s["registered"] == registration, "incomplete batch")
        for seq, f in enumerate(facts):
            _check(f["seq"] == seq and all(f[k] == s[k] for k in ("sealed","registered","count","digest")),
                   "inconsistent batch")
        body = dict(registered=s["registered"], sealed=s["sealed"], forecasts=[f["row"] for f in facts])
        if line_only:
            body["kind"] = "research_control"
        digest = op.digest(body)
        _check(digest == s["digest"], "changed batch")
        for f in facts:
            row = f["row"]
            _check(row["sport"] == sport and row["protocol"] == protocol, "wrong sport or study")
            if published:
                _check(pub.valid(row, basis), "wrong published receipt")
            else:
                _check("published_protocol" not in row, "unexpected published receipt")
            if not receiving:
                _check("receiving_protocol" not in row, "unexpected receiving receipt")
            if not power_play:
                _check("power_play_protocol" not in row, "unexpected power-play receipt")
            if power_play:
                _check(nhl_receipts.valid(row), "wrong power-play receipt")
            elif receiving:
                _check(cfb_receipts.valid(row), "wrong receiving receipt")
            elif period:
                _check(period_receipts.valid(row), "wrong period receipt")
            else:
                _check("period_protocol" not in row, "unexpected period supplement")
                if single:
                    _check(single_offer.valid(row), "wrong single-side receipt")
                else:
                    _check("single_protocol" not in row, "unexpected supplement")
            if line_only:
                _check(row.get("kind")=="research_control" and all(k not in row for k in
                       ("baseline","version","baseline_forecast_id","baseline_at","as_shown")), "invalid control")
            _check(max(op.ts(registration), op.ts(row["known"]), op.ts(row["issued" if line_only else "baseline_at"])) <=
                   op.ts(row["issued"]) <= op.ts(f["sealed"]) < op._deadline(row)
                   and op.ts(f["sealed"]) <= now, "forecast timing")
            _check(all(row.get(k) and str(row[k]).strip() not in {"", "None"}
                       for k in op.IDENTITY + ("candidate_version",) + (() if line_only else ("version",))),
                   "missing offer identity")
            if not line_only:
                _check((basis in ("history", "period", cfb_receipts.BASIS, nhl_receipts.BASIS)) ==
                       str(row["version"]).startswith("research:"), "wrong control")
            _check((line_only or op.number(row["baseline"])) and op.number(row["line"]) and
                   ((op.number(row["candidate"]) and not row.get("missing")) or
                    (row["candidate"] is None and row.get("missing"))), "invalid forecast")
            if sport not in NATIVE:
                _check(op.identity(row).hex() == f["batch"], "wrong offer key")
                _check(op.ts(row["quote_at"]) <= op.ts(row["known"]), "future quote")
            yield f


def _result(f, now):
    row, r = f["row"], f["result"]
    if r is None:
        return None
    status = r["status"]
    _check((status == "played" and op.number(r["actual"])) or
           (status in {"pending", "void"} and r["actual"] is None), "invalid result")
    if row["sport"] in NATIVE:
        fields = op.IDENTITY + ("line", "issued", "protocol", "candidate_version")
        if row.get("kind")=="research_control":
            fields += ("kind", "candidate", "first_observation")
            same_start = op.ts(r.get("event_start_at_result") or row["start"]) == op.ts(row["start"])
        else:
            fields += ("version", "baseline_forecast_id")
            same_start = not r["scheduled_start_changed"]
        _check(all(r[k] == row[k] for k in fields)
               and r["sealed"] == f["sealed"] and r["scheduled_start"] == row["start"], "unmatched result")
        observed = f["settled_at"]
        verified = (r["timing_unresolved"] is False and same_start
                    and op.ts(r["actual_start"]["not_started_seen_at"]) >= op.ts(f["sealed"]))
    else:
        _check(r["ref"] == row["ref"], "unmatched result")
        observed = r["observed"]
        from forecast_feedback import event_clock
        verified = event_clock.confirmed(f,r)
    _check(op.ts(row["start"]) <= op.ts(r["available"]) <= op.ts(observed) <= now, "result timing")
    return None if status == "pending" else dict(r, verified=verified)


def _checked_result(f, now, facts):
    """Apply the same identity, timing and total checks to every scored revision."""
    outcome = _result(f, now)
    if outcome and outcome["status"] == "played":
        stat_key = tuple(f["row"][k] for k in op.IDENTITY[:6])
        _check(facts.setdefault(stat_key, outcome["actual"]) == outcome["actual"], "conflicting results")
    return outcome


def _raw_scores(played):
    # Raw conditional probabilities are diagnostic only. They cannot be passed
    # as published numbers or used for ROI. A push has no decisive side.
    out = {}
    for label, key in (("baseline", "raw_baseline_over"), ("candidate", "raw_candidate_over")):
        values = []
        for row, y in played:
            if row["line"] == y or not op.number(row.get("raw_baseline_over")):
                continue
            if row["candidate"] is not None and not op.number(row.get("raw_candidate_over")):
                continue
            p = row[key] if row["candidate"] is not None else row["raw_baseline_over"]
            _check(0 <= p <= 1, "invalid raw chance")
            values.append((p, int(y > row["line"])))
        if values:
            n = len(values)
            out[label] = dict(n=n, brier=sum((p-y)**2 for p,y in values)/n,
                              log_loss=-sum(math.log(max(1e-15, p if y else 1-p)) for p,y in values)/n,
                              accuracy=sum((p>.5) == y for p,y in values if p!=.5)/sum(p!=.5 for p,_ in values)
                              if any(p!=.5 for p,_ in values) else None,
                              ties=sum(p==.5 for p,_ in values),
                              over_bias=sum(p-y for p,y in values)/n)
            extreme = [(max(p,1-p), (p>.5) == y) for p,y in values if max(p,1-p) >= .85]
            if extreme:
                out[label]["extreme_85"] = dict(n=len(extreme), expected=sum(p for p,_ in extreme)/len(extreme),
                                                hit=sum(y for _,y in extreme)/len(extreme))
    return out


def summarize(group, entries, basis):
    period = basis in ("period", cfb_receipts.BASIS, nhl_receipts.BASIS)
    single = basis in ("single", "published_side") or (period and group[-1] in ("over", "under"))
    played = [(r, v["actual"]) for r, v in entries if v and v["status"] == "played"
              and (not (single or period or basis=="published") or v["verified"])]
    events = [r["event"] for r, _ in played]
    loss, bias = {}, {}
    for key in ("baseline", "candidate", "line"):
        errors = [(r[key] if r[key] is not None else r["baseline"]) - y for r, y in played]
        loss[key] = list(map(abs, errors))
        bias[key] = sum(errors)/len(errors) if errors else None
    def delta(left, right):
        return interval([x-y for x,y in zip(loss[left],loss[right])], events, reps=2000, seed=1214)
    missing = Counter(r["missing"] for r, _ in entries if r["candidate"] is None)
    changed = lambda r: r["candidate"] is not None and r["candidate"] != r["baseline"]
    summary = dict(zip(op.GROUP, group))
    if period:
        summary["offered_side"] = group[-1]
    summary.update(offers=len(entries), played=len(played), events=len(set(events)),
                   pending=sum(v is None for r, v in entries),
                   voids=sum(bool(v and v["status"] == "void") for r, v in entries),
                   pushes=sum(r["line"] == y for r,y in played),
                   timing_unconfirmed=sum(bool(v and not v["verified"]) for r,v in entries),
                   unavailable=dict(missing), changed_pregame=sum(changed(r) for r,_ in entries),
                   changed_played=sum(changed(r) for r,_ in played), signed_bias=bias,
                   mae={k:sum(v)/len(v) if v else None for k,v in loss.items()},
                   candidate_minus_baseline=delta("candidate","baseline"),
                   baseline_minus_line=delta("baseline","line"), candidate_minus_line=delta("candidate","line"),
                   raw_decisive_diagnostics=_raw_scores(played), actual_entry_roi=None)
    if single:
        side = group[-1]
        wins = sum(y > r["line"] if side == "over" else y < r["line"] for r,y in played)
        summary.update(offered_side=side, offered_wins=wins, offered_losses=len(played)-wins-summary["pushes"],
                       projection_review=False, probability_review=False,
                       projection_holds=["One-sided comparison only"],
                       probability_holds=["One-sided comparison only"])
        return summary
    # No challenger currently has the complete published-probability pipeline.
    point_rows = [({k:v for k,v in r.items() if k not in {"basis","candidate_over","baseline_over"}}, result)
                  for r,result in entries]
    summary.update(forward_readiness(point_rows, summary, interval))
    if any("rivals" in row for row, result in entries):
        from scripts.private_comparisons import rivals
        summary["market_comparison"] = rivals(entries)
    for blocked, reason in [(basis == "published", "Separate review of published observations"),
                            (basis not in ("production","published"), "Independent history control only"),
                            (summary["timing_unconfirmed"], "Pregame timing requires verification"),
                            (not summary["changed_played"], "No changed forecasts settled")]:
        if blocked:
            for kind in ("projection","probability"):
                summary[kind+"_review"] = False
                summary[kind+"_holds"].append(reason)
    return summary


def _timing_groups(entries):
    """Report late/unconfirmed receipts beside verified ones. A diagnostic only."""
    output = {}
    for label, valid in (("verified", True), ("unconfirmed", False)):
        group = [(r, outcome) for r,outcome in entries if outcome and outcome["verified"] is valid]
        decided = [(r, outcome["actual"]) for r, outcome in group if outcome["status"] == "played"]
        errors = {}
        for field in ("line", "baseline", "candidate"):
            values = []
            for row, y in decided:
                point = row.get(field)
                if field == "candidate" and point is None:
                    point = row.get("baseline")
                if op.number(point):
                    values.append(abs(point-y))
            errors[field] = dict(n=len(values), mae=sum(values)/len(values) if values else None)
        output[label] = dict(played=len(decided), voids=len(group)-len(decided),
                             events=len({r["event"] for r,y in decided}), errors=errors)
    return output


def _matched(entries):
    return [(r, v["actual"]) for r, v in entries
            if v and v["status"] == "played" and v["verified"] is True and op.number(r.get("candidate"))]


def progress(entries, now):
    """Collection and eligibility are independent. Count a missing estimate as an abstention even when
    a comparison using the registered fallback would fill it with the baseline. No grading changes."""
    waiting, played, missing, reasons, exact = Counter(), [], Counter(), Counter(), set()
    voids, last = 0, None
    for r, result in entries:
        exact.add((r["sport"], r["event"], r["player"], r["stat"], r["period"], r["platform"], r["offer"],
                   r["line"], tuple(sorted(r["sides_offered"]))))
        if not result:
            age = now - op.ts(r["start"])
            stage = "waiting_before_start" if age < 0 else "waiting_after_start"
            waiting[stage] += 1
            waiting["waiting_8h"] += int(age >= 8 * 3600)
        else:
            when = result.get("observed") or result.get("available")
            if when and (not last or op.ts(when) > op.ts(last)):
                last = when
            if result["status"] == "void":
                voids += 1
                stage = "void"
            else:
                played.append((r, result))
                if result["verified"] is not True:
                    stage = "played_timing_unconfirmed"
                elif not op.number(r.get("candidate")):
                    stage = "played_no_estimate"
                    missing[r.get("missing") or "unspecified"] += 1
                elif r.get("baseline") is None:
                    stage = "played_line_control"
                elif r["candidate"] == r["baseline"]:
                    stage = "played_same_estimate"
                else:
                    stage = "played_changed_estimate"
        reasons[stage] += 1
    matched = _matched(played)
    changed = [r for r, _ in matched if op.number(r.get("baseline")) and r["candidate"] != r["baseline"]]
    verified = sum(v["verified"] is True for _, v in played)
    return dict(selected=len(entries), unique_offers=len(exact), events=len({r["event"] for r, _ in entries}),
                waiting_before_start=waiting["waiting_before_start"], waiting_after_start=waiting["waiting_after_start"],
                waiting_8h=waiting["waiting_8h"], played=len(played), void=voids, latest_result=last,
                events_played=len({r["event"] for r, _ in played}), verified_played=verified,
                timing_unconfirmed=len(played)-verified,
                abstained_played=sum(not op.number(r.get("candidate")) for r, _ in played),
                verified_missing=dict(missing), matched=len(matched), events_matched=len({r["event"] for r, _ in matched}),
                changed=len(changed), changed_events=len({r["event"] for r in changed}),
                by_result=[dict(stage=k, rows=v) for k, v in sorted(reasons.items())])


def paired_errors(entries):
    """Same matched, timing-verified rows on both sides. No substitute for a missing prediction.
    Point errors include exact pushes. Direction hits require a decisive prediction from both arms.
    A line-only control has no baseline direction and is evaluated on point error alone."""
    keys = {tuple(r.get(k) for k in op.GROUP) for r, _ in entries}
    _check(len(keys) <= 1, "mixed outcome groups")
    matched = _matched(entries)
    n = len(matched)
    baseline = bool(n) and all(op.number(r.get("baseline")) for r, _ in matched)
    directions = [(r, y) for r, y in matched if baseline and r["line"] not in (y, r["baseline"], r["candidate"])]
    mae = {}
    hits = {}
    for k in ("line", "baseline", "candidate"):
        mae[k] = (math.fsum(abs(r[k]-y) for r, y in matched) / n
                  if n and (baseline or k != "baseline") else None)
        if k != "line":
            hits[k] = (sum((r[k] > r["line"]) == (y > r["line"]) for r, y in directions) if directions else None)
    return dict(n=n, events=len({r["event"] for r, _ in matched}), mae=mae,
                pushes=sum(r["line"] == y for r, y in matched), decisions=len(directions),
                candidate_hits=hits["candidate"], baseline_hits=hits["baseline"])


def evaluate(pages, *, now=None):
    now = time.time() if now is None else now
    ordered = sorted(_verify(pages, now), key=lambda f: (op.ts(f["sealed"]), f["seq"]))
    groups = defaultdict(list)
    line_only = pages[0]["basis"] == "line"
    single = pages[0]["basis"] in ("single", "published_side")
    period = pages[0]["basis"] in ("period", cfb_receipts.BASIS, nhl_receipts.BASIS)
    fields = tuple(k for k in op.GROUP if not line_only or k!="version")
    excluded, seen, facts = Counter(), set(), {}
    waiting = defaultdict(Counter)
    native_moves = defaultdict(list)
    native_production = pages[0]["basis"] == "production" and pages[0]["sport"] in NATIVE
    price_seals = {}
    blocked = {}
    if pages[0]["sport"] == "tennis" and pages[0]["basis"] == "production":
        from scripts import tennis_bo3_report_1215
        blocked = tennis_bo3_report_1215.exclusions(ordered, pages, now, _result)
    for f in ordered:
        if f["batch"] in blocked:
            excluded[blocked[f["batch"]]] += 1
            continue
        row = f["row"]
        if row.get("environment") != "production" or "non_production" in row.get("flags", ()):
            excluded["non_production"] += 1
            continue
        one_way = single or (period and "single_protocol" in row)
        if not one_way and (row.get("variant") not in {"standard","balanced"} or row.get("promotional")
                or sorted(row.get("sides_offered", ())) != ["over","under"]
                or set(row.get("flags", ())) & {"one_sided_offer","nonstandard_offer"}):
            excluded["nonstandard_or_one_sided"] += 1
            continue
        key = (tuple(row[k] for k in op.IDENTITY[:-1]+("candidate_version",))
               if line_only else op.identity(row))
        if "price_law" in row:
            price_seals[id(row)] = f["sealed"]
        if key in seen:
            # The original trial counts the first provider offer. Its ID can
            # survive a change of line. For the distribution trials retain
            # the first sealed observation of each new *revision* as well,
            # then dedupe by the actual line in distribution_report.
            if native_production and row.get("first_observation") is True:
                native_moves[tuple(row[k] for k in fields)].append(f)
            excluded["later_revision"] += 1
            continue
        seen.add(key)
        outcome = _checked_result(f, now, facts)
        group = tuple(row[k] for k in fields)
        if period or one_way:
            group += (row["sides_offered"][0] if one_way else "two_sided",)
        groups[group].append((row, outcome))
        if outcome is None and f.get("follow_up"):
            follow = f["follow_up"]
            why = str(follow.get("reason") or "unknown")[:70]
            waiting[group][("daily:" if follow.get("daily") else "waiting:") + why] += 1
    if line_only:
        from scripts.private_comparisons import line_group
    first = pages[0]
    output = []
    for k,v in sorted(groups.items()):
        summary = line_group(k,v) if line_only else summarize(k,v,first["basis"])
        if (first["basis"] == "history" and first["sport"] == "nba"
                and k[1] in ("pra", "pr", "pa", "ra")):
            from scripts import nba_p1_report
            summary["p1_comparison"] = nba_p1_report.summarize(
                v, {id(f["row"]): f["sealed"] for f in ordered})
        if first["basis"] in ("production","published"):
            from scripts.probability_report import paired
            summary["verified_probability_comparisons"] = paired(v)
            moves = native_moves.get(k, ())
            dist_entries = None
            for field in ("count_distribution", "price_law"):
                if (any(field in row or field+"_error" in row for row, _ in v)
                        or any(field in f["row"] or field+"_error" in f["row"] for f in moves)):
                    from scripts import distribution_report
                    if dist_entries is None:
                        dist_entries = v + [(f["row"], _checked_result(f, now, facts)) for f in moves]
                    summary[field] = distribution_report.summarize(dist_entries, field, seals=price_seals)
            if any("line_feedback" in row or "line_feedback_error" in row for row,result in v):
                from scripts import line_feedback_report
                summary["line_learning"] = line_feedback_report.summarize(v)
            if any("count_continuity" in row or "count_continuity_error" in row for row, result in v):
                from scripts import count_continuity_report
                summary["count_continuity"] = count_continuity_report.summarize(v)
            if any("receiving_volume" in row or "receiving_volume_error" in row for row, result in v):
                from scripts import nfl_receiving_report
                summary["receiving_volume"] = nfl_receiving_report.summarize(
                    v, {id(f["row"]): f["sealed"] for f in ordered})
            if any("qb_workload" in row or "qb_workload_error" in row for row, _ in v):
                from scripts import qb_workload_report
                summary["qb_workload"] = qb_workload_report.summarize(
                    v, {id(f["row"]): f["sealed"] for f in ordered})
        summary.update(outcome_timing=_timing_groups(v), pending_checks=dict(waiting[k]),
                       progress=progress(v, now), verified_matched=paired_errors(v))
        output.append(summary)
    report = dict(sport=first["sport"], basis=first["basis"], status=first["status"], total=len(ordered),
                excluded=dict(excluded), selected=len(seen), automatic_release=False,
                last_seal=ordered[-1]["sealed"] if ordered else None,
                groups=output, progress=progress([item for v in groups.values() for item in v], now))
    if any("later_market" in f for f in ordered):
        _check(first["sport"] in NATIVE and first["basis"] == "production", "unexpected market recheck")
        from scripts import market_recheck_report
        report["later_market"] = market_recheck_report.summarize(ordered, now, _result)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("pages", type=Path)
    a = p.parse_args()
    with a.pages.open(encoding="utf-8") as src:
        data = evaluate([json.loads(s) for s in src if s.strip()])
    print(json.dumps(data, sort_keys=True, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
