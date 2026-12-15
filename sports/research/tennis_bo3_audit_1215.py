"""Offline BO3 price and probability consistency. No model fitting, settlement or publication.

See docs/tennis_bo3_audit_1215.md. The raw source may be corroborated in a second
pregame capture. A source receipt never acquires the earlier member timestamp.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from forecast_feedback import opportunity as op
from forecast_feedback import tail_probability as tail
from scripts.opportunity_report import _verify
from sports import expansion_forecasts as forecasts
from sports import expansion_offers as offers
from sports import expansion_research as research
from sports import tennis_matchup as hook
from sports.projection_candidates import tennis_matchup as model

MARKET = {"sets_won": ("Sets Won", 0.5), "sets_played": ("Sets Played", 2.5)}
SIDES = ["over", "under"]
EPS = 1e-9


class Excluded(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise Excluded(reason)


def score_law(a_wins, b_wins):
    """Reference solution independent of the simulator's set score paths.

    Integrate AA, AB-A + BA-A, BB and AB-B + BA-B under the aggregated
    two-color urn. The historical set counts use a single player order.
    """
    require(all(type(n) is int and n >= 0 for n in (a_wins, b_wins)), "invalid_counts")
    a, b = a_wins + 3.5, b_wins + 3.5
    n = a + b
    aa, bb, split = a * (a + 1) / (n * (n + 1)), b * (b + 1) / (n * (n + 1)), 2 * a * b / (n * (n + 1))
    return (aa, split * (a + 1) / (n + 2), bb, split * (b + 1) / (n + 2))


def check(over, means, *, rounded=False):
    """Exact linear constraints for completed single matches, including point estimates."""
    require(
        len(over) == len(means) == 3
        and all(op.number(x) and 0 <= x <= 1 for x in over)
        and all(op.number(x) for x in means),
        "invalid_margins",
    )
    a, b, d = over
    ma, mb, mt = means
    sweep_a, sweep_b = 1 - b, 1 - a
    mass = [sweep_a, ma - a - sweep_a, sweep_b, mb - b - sweep_b]
    gap, expectation, total = a + b - 1 - d, ma + mb - mt, mt - 2 - d
    precision = 0.5e-6 if rounded else 0
    valid = (
        abs(gap) <= EPS
        and abs(expectation) <= EPS + 3 * precision
        and abs(total) <= EPS + precision
        and abs(sum(mass) - 1) <= EPS + 2 * precision
        and min(mass) >= -EPS - precision
    )
    return {
        "compatible": valid,
        "p_over": over,
        "means": means,
        "implied_third": a + b - 1,
        "third_gap": gap,
        "player_mean_sum_gap": expectation,
        "total_mean_gap": total,
        "implied_scores": dict(zip(("2-0", "2-1", "0-2", "1-2"), mass)),
    }


def leg(x, o, doc, stamp, cut):
    """An authenticated price revision and an exact published forecast, or abstain."""
    p, e, m, b, s = (x[k] for k in ("player", "event", "market", "offer", "scout"))
    f = doc["forecasts"].get(forecasts.offer_key(o))
    h = doc["research"].get(research.key(o)) or {}
    require(
        f and f.get("identity") and not h.get("error") and h.get("identity") == f["identity"],
        "unverified_identity",
    )
    ident = f["identity"]
    comp = ident["competition"]
    fixture = h["event"]
    label, line = MARKET[m["stat"]]
    require(
        comp in hook.LOWER
        and hook._event_id(e["id"], comp)
        and re.fullmatch(hook.LOWER[comp] + r":player:365scores:[1-9][0-9]*", p["id"])
        and (e["id"], p["id"], e["competition"]) == (ident["event_id"], ident["player_id"], comp)
        and e["id_kind"] == "canonical"
        and fixture["event_id"] == e["id"]
        and e["status"] == fixture["status"] == "scheduled"
        and h["scope"] == "full_game"
        and not (h.get("draw_withdrawn") or h.get("doubles") or f.get("doubles_model") or f.get("archived"))
        and f["context_used"]["best_of"] == 3
        and e.get("best_of") in (None, 3)
        and f["history_scope"] == "full_game"
        and (h.get("context") or {}).get("best_of") in (None, 3),
        "unverified_format",
    )
    oid = o["offer_id"]
    link, match, kind = o["ud_ids"]
    require(
        oid
        and link
        and kind == "SoloGame"
        and o["event_id"] == "tennis:underdog:" + str(match)
        and o["player_id"].startswith("tennis:underdog:")
        and o["tour"] == hook.LOWER[comp]
        and o["player"] == (p.get("feed_name") or p["name"])
        and o["opponent"] == p["opponent"]
        and o["player"] != o["opponent"]
        and o["player"]
        and o["opponent"]
        and b["offer_id"] == "e-" + hashlib.sha256(oid.encode()).hexdigest()[:24],
        "wrong_offer",
    )
    require(
        o["sport"] == x["sport"] == "tennis"
        and o["platform"] == b["platform"] == "underdog"
        and (o["variant"], m["line_type"]) == ("balanced", "standard")
        and not o.get("promotional")
        and o["stat"] == m["stat"]
        and o["label"] == m["stat_label"] == label
        and o["scope"] == m["period"] == "full_game"
        and o["line"] == b["line"] == line
        and b["revision_kind"] == "exact"
        and offers.finish({k: v for k, v in o.items() if k != "revision"})["revision"]
        == o["revision"]
        == b["revision"],
        "changed_terms",
    )
    require(
        set(o["sides"]) == set(SIDES)
        and all(
            b[k]["offered"] is True
            and o["sides"][k].get("offered", True) is True
            and op.number(b[k]["payout"])
            and b[k]["payout"] > 0
            and b[k]["payout"] == o["sides"][k]["multiplier"]
            for k in SIDES
        ),
        "price_mismatch",
    )
    start, source, seen, made, built = map(
        op.ts, (o["start"], o["observed_at"], b["seen_at"], f["made_at"], doc["built_at"])
    )
    require(
        all(op.ts(v) == start for v in (fixture["start"], e["start_utc"], e["lock_utc"], f["start"]))
        and max(stamp, built) <= cut < start
        and 0 <= stamp - seen < 300
        and 0 <= built - source < 300
        and op.ts(o["source_updated_at"]) <= min(source, seen)
        and made <= stamp
        and made <= op.ts(doc["forecasts_at"]) <= built
        and op.ts(h["checked_at"]) <= op.ts(doc["research_at"]) <= built,
        "clock_mismatch",
    )
    require(
        all(f[k] == o[k] for k in ("sport", "platform", "offer_id", "scope", "stat", "line"))
        and f["offer_revision"] == o["revision"]
        and f["id"] == s["read_rev"]
        and op.ts(s["forecast_at"]) == made
        and f["side"] in SIDES
        and f["p_side"] == f["p_" + f["side"]]
        and all(
            f[k] == s[k]
            for k in ("p_over", "p_under", "p_push", "p_side", "projection", "model_version", "side", "grade")
        )
        and f["p_push"] == 0
        and all(op.number(f["p_" + k]) and 0 <= f["p_" + k] <= 1 for k in SIDES)
        and abs(f["p_over"] + f["p_under"] - 1) <= EPS
        and op.number(f["projection"]),
        "member_forecast_mismatch",
    )
    return {
        "player": p["id"],
        "name": o["player"],
        "rival": o["opponent"],
        "provider_player": o["player_id"],
        "event": e["id"],
        "competition": comp,
        "provider_event": o["event_id"],
        "source_group": o["competition"],
        "start": o["start"],
        "offer": oid,
        "source_market": link,
        "revision": o["revision"],
        "stat": o["stat"],
        "label": label,
        "period": o["scope"],
        "line": line,
        "payout": {k: b[k]["payout"] for k in SIDES},
        "member_seen": b["seen_at"],
        "quote_observed": o["observed_at"],
        "source_updated": o["source_updated_at"],
        "forecast": f["id"],
        "made": f["made_at"],
        "model": f["model_version"],
        "side": f["side"],
        "grade": f["grade"],
        "over": f["p_over"],
        "under": f["p_under"],
        "mean": f["projection"],
    }


def trio(legs):
    players = sorted((l for l in legs if l["stat"] == "sets_won"), key=lambda x: x["player"])
    totals = [l for l in legs if l["stat"] == "sets_played"]
    require(len(players) == 2 and len(totals) == 1, "incomplete_or_duplicate")
    a, b = players
    total = totals[0]
    require(
        all(
            len({x[k] for x in legs}) == 1
            for k in (
                "provider_event",
                "event",
                "competition",
                "source_group",
                "model",
                "start",
                "member_seen",
                "quote_observed",
            )
        )
        and all(len({x[k] for x in legs}) == 3 for k in ("offer", "forecast", "source_market", "revision"))
        and a["player"] != b["player"]
        and a["provider_player"] != b["provider_player"]
        and a["name"] == b["rival"]
        and b["name"] == a["rival"]
        and any(all(total[k] == x[k] for k in ("player", "provider_player", "name", "rival")) for x in players),
        "mixed_trio",
    )
    return [a, b, total]


def receipts(pages, cut):
    """Reuse the sealed export validator. There is deliberately no outcome lookup."""
    from forecast_feedback import workload_evidence as pagespec

    require(pages and pages[0]["sport"] == "tennis" and pages[0]["basis"] == "production", "wrong_journal")
    facts = list(_verify(pages, cut))
    # Every page must end at its cursor. Never combine two production exports.
    end = None
    for page in pages:
        if page.get("next"):
            top, result_id, after = pagespec._cursor("tennis", "production", page["next"])
            require(
                len(page["rows"]) == pagespec.LIMIT and (not end or end == (top, result_id)), "mixed_export"
            )
            end = (top, result_id)
            require(
                [page["rows"][-1]["sealed"], page["rows"][-1]["batch"]] == [op.iso(after[0]), after[1]],
                "changed_cursor",
            )
    if end:
        require([facts[-1]["sealed"], facts[-1]["batch"]] == [op.iso(end[0][0]), end[0][1]], "wrong_end")
    versions = {hook.version(arm): arm for arm in model.FIELDS}
    index = defaultdict(list)
    stats = {arm: Counter() for arm in model.FIELDS}
    for fact in facts:
        r = fact["row"]
        arm = versions.get(r["candidate_version"])
        if not arm:
            continue
        require(r.get("environment") == "production", "nonproduction")
        stats[arm]["total"] += 1
        if r["stat"] not in MARKET:
            continue
        stats[arm][r["stat"]] += 1
        index[arm, r["offer"], r["revision"]].append((r, fact["sealed"], fact["digest"]))
    return index, {"receipts": len(facts), "arms": stats, "versions": versions}


def paired(arm, legs, index):
    """The simulator must have been captured on each exact same priced line."""
    players = [x["player"] for x in legs[:2]]
    records = []
    tags = set()
    for x in legs:
        hits = index.get((arm, x["offer"], x["revision"]), [])
        require(len(hits) == 1, "no_unique_same_revision")
        row, sealed, digest = hits[0]
        ev = row["evidence"]
        require(
            row["platform"] == "underdog"
            and row["variant"] == ev["variant"] == "balanced"
            and row["event"] == x["competition"] + ":" + x["event"]
            and row["player"] == x["player"]
            and row["stat"] == x["stat"]
            and row["line"] == x["line"]
            and row["period"] == "full_game"
            and row["version"] == x["model"]
            and row["locator"] == x["forecast"]
            and row["ref"] == op.digest(["tennis", x["forecast"]])
            and row.get("sides_offered") == ev["sides"] == SIDES
            and not row.get("promotional")
            and ev["baseline_side"] == x["side"]
            and row["baseline"] == x["mean"]
            and op.ts(row["baseline_at"]) == op.ts(x["made"]),
            "wrong_control",
        )
        require(
            not row.get("missing")
            and not row.get("tail_missing")
            and op.number(row.get("candidate"))
            and row.get("tail_protocol") == tail.PROTOCOL
            and row.get("tail_method") == "posterior_" + arm
            and row.get("raw_candidate_push") == row.get("raw_baseline_push") == 0
            and op.number(row.get("raw_baseline_over"))
            and abs(row["raw_baseline_over"] - x["over"]) <= EPS,
            "missing_probability",
        )
        base = op.ts(x["made"])
        quote = op.ts(row["quote_at"])
        lock = op.ts(x["start"])
        require(
            op.ts(ev["input_cutoff"]) == base
            and op.ts(ev["latest_stat"]) <= base <= op.ts(row["known"])
            and (not ev["target_court"] or op.ts(ev["target_court"][1]) <= base)
            and op.ts(model.REGISTERED) <= quote == op.ts(ev["quote_observed"]) <= op.ts(row["known"])
            and op.ts(row["quote_until"]) == quote + 300
            and op.ts(row["start"]) == op.ts(ev["scheduled"]) == op.ts(ev["quote_start"]) == lock
            and op.ts(sealed) < min(quote + 300, lock),
            "invalid_timestamp",
        )
        require(
            ev["scope_protocol"] == model.PROTOCOL
            and ev["arm"] == arm
            and ev["players"] == players
            and re.fullmatch(r"[0-9a-f]{64}", ev["history_hash"])
            and (
                ev.get("legal_paths") == 1470
                if arm == "sets"
                else ev.get("draws") == model.DRAWS
                and ev.get("seed") == int(op.digest([model.PROTOCOL, x["event"], players])[:16], 16)
            ),
            "wrong_law",
        )
        tags.add(
            op.digest(
                [
                    row["candidate_version"],
                    ev["history_hash"],
                    ev["players"],
                    ev["target_court"],
                    ev["conditions"],
                ]
            )
        )
        records.append(
            {
                "over": row["raw_candidate_over"],
                "mean": row["candidate"],
                "observed": row["quote_at"],
                "until": row["quote_until"],
                "sealed": sealed,
                "input_cutoff": ev["input_cutoff"],
                "receipt": digest,
            }
        )
    require(len(tags) == 1, "different_simulator_inputs")
    require(
        max(op.ts(r["sealed"]) for r in records) < min(op.ts(r["until"]) for r in records),
        "no_common_quote_window",
    )
    return dict(
        inputs=tags.pop(),
        same_cutoff=len({r["input_cutoff"] for r in records}) == 1,
        records=records,
        **check([r["over"] for r in records], [r["mean"] for r in records], rounded=True),
    )


def report(member, doc, pages, as_of):
    cut = op.ts(as_of)
    index, coverage = receipts(pages, cut)
    stamp = member["stamp"]
    require(
        doc["sport"] == member["board"]["sport"] == "tennis"
        and op.number(stamp)
        and max(stamp, op.ts(doc["built_at"])) <= cut,
        "future_snapshot",
    )
    by_rev, groups = defaultdict(list), defaultdict(list)
    for o in doc["offers"]:
        by_rev[o["revision"]].append(o)
    relevant = Counter()
    for x in member["board"]["records"]:
        m = x["market"]
        if m["stat"] in MARKET and m["period"] == "full_game":
            relevant[x["offer"]["platform"]] += 1
            if x["offer"]["platform"] == "underdog":
                groups[x["event"]["id"]].append(x)
    skipped = Counter()
    assessed = []
    compared = {a: Counter() for a in model.FIELDS}
    for event, rows in sorted(groups.items()):
        try:
            require(
                Counter(x["market"]["stat"] for x in rows) == {"sets_won": 2, "sets_played": 1},
                "incomplete_or_duplicate",
            )
            legs = []
            for x in rows:
                os = by_rev[x["offer"]["revision"]]
                require(len(os) == 1, "no_unique_raw_revision")
                require(
                    x["scout"].get("p_over") is not None and x["scout"].get("p_under") is not None,
                    "member_probabilities_withheld",
                )
                legs.append(leg(x, os[0], doc, stamp, cut))
            legs = trio(legs)
            native = check([l["over"] for l in legs], [l["mean"] for l in legs])
        except Excluded as exc:
            skipped[str(exc)] += 1
            continue
        except (ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError):
            skipped["malformed_leg"] += 1
            continue
        comparisons = {}
        for arm in model.FIELDS:
            try:
                proof = paired(arm, legs, index)
                comparisons[arm] = proof
                compared[arm]["compatible" if proof["compatible"] else "incompatible"] += 1
            except (ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError) as exc:
                reason = str(exc) if isinstance(exc, Excluded) else "invalid_journal_entry"
                comparisons[arm] = {"excluded": reason}
                compared[arm][reason] += 1
        assessed.append({"event": event, "legs": legs, "member": native, "comparisons": comparisons})
    gaps = [abs(r["member"]["third_gap"]) for r in assessed]
    return {
        "as_of": as_of,
        "member_at": op.iso(stamp),
        "source_at": doc["built_at"],
        "markets": relevant,
        "events": len(groups),
        "exclusions": skipped,
        "controls": len(assessed),
        "compatible": sum(r["member"]["compatible"] for r in assessed),
        "mean_absolute_gap": sum(gaps) / len(gaps) if gaps else None,
        "maximum_gap": max(gaps, default=None),
        "journal": coverage,
        "comparisons": compared,
        "details": assessed,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("member", "raw", "journal"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--as-of", required=True)
    args = parser.parse_args()
    captures = []
    hashes = []
    for file in (args.member, args.raw, args.journal):
        data = file.read_bytes()
        hashes.append(hashlib.sha256(data).hexdigest())
        captures.append(json.loads(gzip.decompress(data) if data.startswith(b"\x1f\x8b") else data))
    out = report(*captures, args.as_of)
    out["source_sha256"] = dict(zip(("member", "raw", "journal"), hashes))
    print(json.dumps(out, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
