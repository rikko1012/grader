"""Joint eligibility before the normal private, stat-specific error summaries.

Each receipt has a separate native outcome. A result cannot stand for either
sibling. Apply the first-fixture rule before looking at those outcomes.
"""

import re
from collections import defaultdict

from forecast_feedback import event_clock
from forecast_feedback import opportunity as op
from forecast_feedback import tail_probability as tail
from forecast_feedback import workload_evidence as api
from sports.projection_candidates import tennis_bo3_reconciliation_1215 as model

PREFIX = "tennis-bo3-reconciliation-1@"
METHOD = "bo3_brier_projection"
HEX = re.compile("[a-f0-9]{64}")


def _require(test):
    if not test:
        raise ValueError("inconsistent BO3 proof")


def _pages(pages):
    # All three results must come from one export generation, including
    # fixtures split at a page boundary.
    end = None
    for page in pages:
        if page.get("next"):
            top, ceiling, cursor = api._cursor("tennis", "production", page["next"])
            _require((end is None or end == (top, ceiling)) and len(page["rows"]) == api.LIMIT)
            end = top, ceiling
            last = page["rows"][-1]
            _require([last["sealed"], last["batch"]] == [op.iso(cursor[0]), cursor[1]])
    if end:
        last = pages[-1]["rows"][-1]
        _require([last["sealed"], last["batch"]] == [op.iso(end[0][0]), end[0][1]])
    return end[1] if end else None


def _leg(r):
    ev = r["evidence"]
    slot = ev["slot"]
    sides = ["over", "under"]
    _require(type(slot) is int and slot in (0, 1, 2))
    stat = "sets_won" if slot < 2 else "sets_played"
    label, lines = model.MARKETS[stat]
    seen = op.ts(r["quote_at"])
    made = op.ts(r["baseline_at"])
    stamps = ev["side_updates"]
    tour = r["event"].split(":")[1]
    _require(
        re.fullmatch(PREFIX + r"[a-f0-9]{20}-[a-f0-9]{20}", r["candidate_version"])
        and event_clock._source("tennis", r["event"]) == "365scores"
        and re.fullmatch(tour + r":player:365scores:[1-9][0-9]*", r["player"])
        and ev["coherence_protocol"] == model.PROTOCOL
        and ev["settlement"] == "completed_bo3_only"
        and ev["native_checked"] is True
        and ev["unboosted"] is True
        and ev["book_label"] == label
        and r["stat"] == stat
        and r["line"] in lines
        and r["period"] == "full_game"
        and r["platform"] == "underdog"
        and r["variant"] == ev["variant"] == "balanced"
        and r["sides_offered"] == ev["sides"] == sides
        and ev["baseline_side"] in sides
        and not r.get("promotional")
        and not r.get("flags")
        and set(ev["payout"]) == set(stamps) == set(sides)
        and all(op.number(x) and x > 0 for x in ev["payout"].values())
        and all(
            HEX.fullmatch(v)
            for v in (r["revision"], r["locator"], ev["group"], ev["quote_key"], ev["publication_digest"])
        )
        and r["ref"] == op.digest(["tennis", r["locator"]])
        and re.fullmatch(r"tennis:underdog:[^:\s]+", ev["provider_match"])
        and op.ts(ev["quote_start"]) == op.ts(ev["scheduled"]) == op.ts(r["start"])
        and min(map(op.ts, stamps.values())) == op.ts(ev["source_updated"])
        and max(map(op.ts, stamps.values())) <= min(seen, made)
        and op.ts(model.REGISTERED) <= min(seen, made)
        and seen == op.ts(ev["quote_observed"])
        and made == op.ts(ev["input_cutoff"])
        and max(seen, made) <= op.ts(r["known"])
        and op.ts(r["quote_until"]) == seen + 300
        and r["tail_method"] == METHOD
        and r["tail_protocol"] == tail.PROTOCOL
        and r["raw_candidate_push"] == r["raw_baseline_push"] == 0
        and all(op.number(r[x]) and 0 <= r[x] <= 1 for x in ("raw_baseline_over", "raw_candidate_over"))
    )


def _trio(group):
    rows = [f["row"] for f in group]
    a, b, t = rows
    players = [a["player"], b["player"]]
    evidence = [r["evidence"] for r in rows]
    expected = op.digest(
        [
            model.PROTOCOL,
            a["candidate_version"],
            players,
            [(r["offer"], r["revision"], r["locator"]) for r in rows],
        ]
    )
    _require(
        players[0] < players[1]
        and t["player"] in players
        and all(ev["players"] == players and ev["group"] == expected for ev in evidence)
        and all(
            len({r[k] for r in rows}) == 1
            for k in ("event", "version", "candidate_version", "baseline_at", "known", "start", "quote_at")
        )
        and len({ev["provider_match"] for ev in evidence}) == 1
        and all(len({r[k] for r in rows}) == 3 for k in ("offer", "revision", "locator"))
        and len({ev["quote_key"] for ev in evidence}) == 3
        and max(op.ts(f["sealed"]) for f in group) < min(op._deadline(r) for r in rows)
    )
    # Verify the score distribution and the individual probabilities, not
    # merely a shared group label or the raw forecast envelope checksum.
    original = [
        {
            "scope": r["period"],
            "stat": r["stat"],
            "line": r["line"],
            "projection": r["baseline"],
            "p_over": r["raw_baseline_over"],
            "p_under": 1 - r["raw_baseline_over"],
            "p_push": 0,
        }
        for r in rows
    ]
    result = model.reconcile(*original)
    for r, ev, price in zip(rows, evidence, result["prices"]):
        _require(
            abs(r["candidate"] - price["projection"]) <= 0.000000501
            and abs(r["raw_candidate_over"] - price["p_over"]) < 1e-9
            and len(ev["score_mass"]) == 4
            and all(abs(u - v) < 1e-9 for u, v in zip(ev["score_mass"], result["score_mass"]))
            and abs(ev["native_third"] - result["original_third"]) < 1e-9
            and abs(ev["implied_third"] - result["implied_third"]) < 1e-9
            and abs(ev["distance_squared"] - result["distance_squared"]) < 1e-9
        )


def _outcome(group, now, read):
    results = [read(f, now) for f in group]
    if any(v is None for v in results):
        return "bo3_pending"
    if any(v["status"] != "played" for v in results):
        return "bo3_void"
    if any(v["verified"] is not True for v in results):
        return "bo3_unverified_clock"
    # expansion_challenger.parse_games emits all three final stats from
    # one 365Scores observation. Do not combine different correction passes.
    if len({op.ts(v["available"]) for v in results}) != 1:
        return "bo3_mixed_result_times"
    a, b, t = [v["actual"] for v in results]
    if (a, b) not in model.SCORES or t != a + b:
        return "bo3_inconsistent_score"
    return None


def _filter(ordered, pages, now, read):
    groups = defaultdict(list)
    refs = {}
    generations = {}
    for fact in ordered:
        r = fact["row"]
        if not (
            r["candidate_version"].startswith(PREFIX)
            or r.get("tail_method") == METHOD
            or (r.get("evidence") or {}).get("coherence_protocol") == model.PROTOCOL
        ):
            continue
        _leg(r)
        group = r["evidence"]["group"]
        generation = r["candidate_version"], r["event"], r["known"], r["evidence"]["provider_match"]
        _require(generations.setdefault(generation, group) == group)
        groups[group].append(fact)
        refs[r["ref"]] = fact["result"]
    if not groups:
        return {}
    ceiling = _pages(pages)
    # One native reference cannot simultaneously have two latest outcomes,
    # even if it also appears under another independent shadow version.
    for fact in ordered:
        ref = fact["row"]["ref"]
        if ref in refs:
            _require(fact["result"] == refs[ref])
    ids = [v["result_id"] for v in refs.values() if v is not None]
    _require(
        len(set(ids)) == len(ids)
        and all(type(i) is int and i > 0 and (ceiling is None or i <= ceiling) for i in ids)
    )
    blocked = {}
    first = set()
    for group in groups.values():
        group.sort(key=lambda f: f["row"]["evidence"]["slot"])
        slots = [f["row"]["evidence"]["slot"] for f in group]
        _require(len(set(slots)) == len(group))
        r = group[0]["row"]
        fixture = r["candidate_version"], r["version"], r["event"]
        if any(f["row"]["environment"] != "production" for f in group):
            reason = "bo3_non_production"
        elif fixture in first:
            reason = "bo3_repeat_fixture"
        else:
            first.add(fixture)
            if slots != [0, 1, 2]:
                reason = "bo3_missing_leg"
            else:
                _trio(group)
                reason = _outcome(group, now, read)
        if reason:
            blocked.update({f["batch"]: reason for f in group})
    return blocked


def exclusions(ordered, pages, now, read):
    try:
        return _filter(ordered, pages, now, read)
    except (AttributeError, KeyError, IndexError, TypeError, ArithmeticError) as exc:
        raise ValueError("invalid BO3 receipt") from exc
