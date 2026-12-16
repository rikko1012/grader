"""Paired retrospective check for soccer and tennis (see docs/expansion-reliability.md).

Example: python scripts/review_expansion_reliability.py EXPORT_DIR
EXPORT_DIR contains tennis-paired and soccer-paired, each with {after}.json.gz.
This program only reads pinned admin exports. It cannot enable a model.
"""
import argparse
import gzip
import json
import math
import random
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

VERSION = "expansion-count-predictive-v1.1"
MATCH_TOTALS = ("games_played", "sets_played", "tie_breakers_played")
PINS = {"tennis": "43833-38501", "soccer": "44086-33515"}
AS_OF = "2026-12-16T07:38:00Z"


def rows(root, sport, pin):
    after = 0
    while after is not None:
        path = root / (sport + "-paired") / f"{after}.json.gz"
        with gzip.open(path, "rt", encoding="utf-8") as source:
            page = json.load(source)
        if (page["through"] != pin or page["sport"] != sport or page["version"] != "expansion-pairs-1"
                or (page["next"] is not None and page["next"] <= after)):
            raise ValueError(f"Page mismatch at {after}")
        yield from page["rows"]
        after = page["next"]


def stamp(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not t.tzinfo:
        raise ValueError("Naive timestamp")
    return t.astimezone(timezone.utc)


def first_observations(data, sport, asof):
    first = {}
    for r in data:
        if (r.get("sport") != sport or r.get("model_version") != VERSION or not r.get("identity_ok")
                or not all(r.get(k) for k in ("event_id", "player_id", "stat", "platform", "scope", "distribution"))
                or r.get("thin") or (r.get("sample") or 0) < 5 or r["side"] not in ("over", "under")
                or not stamp(r["made_at"]) < stamp(r["start"]) < asof):
            continue
        over, under, push, p = (r.get(k) for k in ("p_over", "p_under", "p_push", "p_side"))
        if (not all(isinstance(x, (int, float)) and 0 <= x <= 1 for x in (over, under, push, p))
                or abs(over + under + push - 1) > 1e-6 or push == 1
                or abs(r["p_" + r["side"]] / (1 - push) - p) > 1e-6):
            continue
        who = None if sport == "tennis" and r["stat"] in MATCH_TOTALS else r["player_id"]
        k = (sport, r["event_id"], who, r["stat"], r["scope"], r["platform"])
        if k not in first or (stamp(r["made_at"]), r["pos"]) < (stamp(first[k]["made_at"]), first[k]["pos"]):
            first[k] = r
    return list(first.values())


def final_review(r, asof):
    if (not r.get("reviewed") or not r.get("known_at") or not stamp(r["start"]) <= stamp(r["known_at"]) < asof
            or not r.get("review_id")):
        return None
    return r.get("outcome")


def cohort(r):
    return (r["sport"], r["platform"], r["stat"], r["scope"], r.get("best_of"), r.get("settlement_scope"),
            r["distribution"], r["model_version"], "favoured" if r["p_side"] >= .5 else "opposite")


def logit(p):
    p = max(1e-9, min(1 - 1e-9, p))
    return math.log(p / (1 - p))


def sigmoid(z):
    return 1 / (1 + math.exp(-z))


def fit(train):
    if len(train) < 100 or len({x[0] for x in train}) < 40:
        return None
    # Convex one-dimensional log loss with derivative 4*(slope-1) from the ridge term.
    lo, hi = 0., 1.
    for _ in range(32):
        slope = (lo + hi) / 2
        g = sum(z * (sigmoid(slope * z) - y) for _, z, y in train) + 4 * (slope - 1)
        if g > 0:
            hi = slope
        else:
            lo = slope
    return (lo + hi) / 2


def walk(data):
    scored, slopes = [], {}
    for r in sorted(data, key=lambda r: r["made_at"]):
        midnight = stamp(r["made_at"]).replace(hour=0, minute=0, second=0, microsecond=0)
        if midnight not in slopes:
            train = [(x["event_id"], logit(x["p_side"]), int(x["outcome"] == x["side"])) for x in data
                     if stamp(x["known_at"]) < midnight and stamp(x["start"]) < midnight]
            slopes[midnight] = fit(train)
        if slopes[midnight] is not None:
            scored.append((r, sigmoid(slopes[midnight] * logit(r["p_side"]))))
    return scored


def loss(p, y):
    return -math.log(max(1e-9, min(1 - 1e-9, p if y else 1 - p)))


def interval(values):
    # Resample whole events. Each decision has one vote within a bootstrap draw.
    pairs = [(sum(v), len(v)) for v in values.values()]
    rng, result = random.Random(121216), []
    for _ in range(2000):
        picked = rng.choices(pairs, k=len(pairs))
        result.append(sum(x for x, n in picked) / sum(n for x, n in picked))
    result.sort()
    return [round(result[49], 5), round(result[1949], 5)]


def table(pairs, details=True):
    pairs = sorted(pairs, key=lambda v: (v[0]["start"], v[0]["event_id"]))
    if not pairs:
        return {"n": 0}
    events = list(dict.fromkeys(r["event_id"] for r, _ in pairs))
    res = {"n": len(pairs), "events": len(events),
           "wins": sum(r["side"] == r["outcome"] for r, _ in pairs)}
    errors = defaultdict(list)
    for r, new in pairs:
        y = int(r["side"] == r["outcome"])
        errors[r["event_id"]].append(loss(new, y) - loss(r["p_side"], y))
    res["hit"] = round(res["wins"] / res["n"], 5)
    for name in ("before", "candidate"):
        data = [(r["p_side"] if name == "before" else new, int(r["side"] == r["outcome"])) for r, new in pairs]
        res[name] = {"avg": round(mean(p for p, y in data), 5),
                     "brier": round(mean((p-y)**2 for p, y in data), 5),
                     "log_loss": round(mean(loss(p, y) for p, y in data), 5)}
    if details and len(pairs) >= 300 and len(events) >= 60:
        left = set(events[:len(events)//2])
        res["halves"] = [table([(r, v) for r, v in pairs if (r["event_id"] in left) == first], False)
                         for first in (True, False)]
        res["delta_logloss_ci"] = interval(errors)
    return res


def display_review(decided):
    """Secondary diagnostic. Do not confuse archived ungraded tails with graded picks."""
    groups = defaultdict(list)
    for r in decided:
        if r["p_side"] >= .65 and r.get("grade") and not r.get("lean_cap") and not r.get("letter_basis"):
            groups[r["sport"], r["platform"], r["stat"], r["scope"]].append(r)
    results = []
    for key, eligible in sorted(groups.items()):
        gaps = defaultdict(list)
        for r in eligible:
            gaps[r["event_id"]].append(float(r["side"] == r["outcome"]) - r["p_side"])
        if len(gaps) >= 60:
            results.append(dict(key=key, n=len(eligible), events=len(gaps),
                                hits=sum(r["side"] == r["outcome"] for r in eligible),
                                average=round(mean(r["p_side"] for r in eligible), 5), gap_ci=interval(gaps)))
    return results


def report(data, sport, asof):
    first = first_observations(data, sport, asof)
    decided = [r for r in first if final_review(r, asof) in ("over", "under")]
    bands = []
    for platform in sorted({r["platform"] for r in first}):
        for invert in (False, True):
            for cut in (.65, .85, .90):
                selected = [r for r in first if r["platform"] == platform and
                            (1 - r["p_side"] if invert else r["p_side"]) >= cut]
                valid = [r for r in selected if final_review(r, asof) in ("over", "under")]
                if valid:
                    errors = defaultdict(list)
                    for r in valid:
                        y = float((r["outcome"] == r["side"]) != invert)
                        p = 1 - r["p_side"] if invert else r["p_side"]
                        errors[r["event_id"]].append(y-p)
                    bands.append(dict(platform=platform, inverted=invert, band=cut, eligible=len(selected),
                                      pushes=sum(final_review(r, asof) == "push" for r in selected),
                                      n=len(valid), events=len(errors), hits=sum((r["outcome"] == r["side"]) != invert for r in valid),
                                      printed=round(mean(1-r["p_side"] if invert else r["p_side"] for r in valid), 5),
                                      gap_ci=interval(errors)))
    groups = defaultdict(list)
    for r in decided:
        groups[cohort(r)].append(r)
    checks = []
    for key, bucket in groups.items():
        scored = walk(bucket) if len(bucket) >= 100 else []
        checks.append(dict(key=key, all_decided=len(bucket), paired=table(scored),
                           high=table([(r, c) for r, c in scored if max(r["p_side"], 1-r["p_side"]) >= .65])))
    return dict(eligible=len(first), outcomes=dict(Counter(final_review(r, asof) or "pending" for r in first)),
                bands=bands, display_review=display_review(decided), checks=sorted(checks, key=lambda x: -x["paired"]["n"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    result = {sp: report(rows(args.root, sp, pin), sp, stamp(AS_OF)) for sp, pin in PINS.items()}
    print(json.dumps(result, indent=2, allow_nan=False))
