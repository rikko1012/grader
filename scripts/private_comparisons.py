"""Read-only scoring of private NFL controls and NBA/NFL statistical and market predictions."""
from collections import Counter, defaultdict
import math

from gradecore.projection_study import interval


def _avg(xs):
    return sum(xs)/len(xs) if xs else None


def _scores(pairs):
    # Each prediction is for Over conditional on no push. A tie at 0.5 is
    # neutral, never assigned a side. Clip only for numerical log safety.
    buckets = defaultdict(list)
    brier, logloss, hits = [], [], []
    for p, y in pairs:
        if not 0 <= p <= 1:
            raise ValueError("probability outside [0,1]")
        buckets[min(9, int(p*10))].append((p, y))
        brier.append((p-y)**2)
        logloss.append(-math.log(max(1e-12, p if y else 1-p)))
        if p != .5:
            hits.append(int((p > .5) == y))
    bands = [{"band_start":b/10,"n":len(a),"average_p":_avg([p for p,_ in a]),
              "observed":_avg([y for _,y in a])} for b,a in sorted(buckets.items())]
    return dict(decisions=len(pairs),sides=len(hits),hit_rate=_avg(hits),brier=_avg(brier),
                log_loss=_avg(logloss),bands=bands)


def _compare(v):
    events = [x[0] for x in v]
    return dict(events=len(set(events)),
                control=_scores([(a,y) for _,a,b,y in v]),
                rival=_scores([(b,y) for _,a,b,y in v]),
                brier_delta=interval([(b-y)**2-(a-y)**2 for _,a,b,y in v],events,reps=2000,seed=1214))


def _price_coverage(entries):
    """An absent trial, an unpriced trial and a printed chance are different facts.

    A single offer may have several dropped quotes, including two or more
    conflicting latest observations. Never count those as separate offers.
    """
    checks, shown, dropped, affected, verified = Counter(), Counter(), Counter(), Counter(), Counter()
    for row, result in entries:
        r = row.get("rivals")
        state = (r["reason"] or "consensus") if r else "no_comparison"
        checks[state] += 1
        if result and result["status"] == "played" and result["verified"] is True:
            verified[state] += 1
        display = (result or {}).get("as_shown") or {}
        if isinstance(display, dict) and type(display.get("p_over")) in (int, float) and 0 <= display["p_over"] <= 1:
            shown[state] += 1
        if r:
            dropped.update(r["drops"])
            affected.update(reason for reason, count in r["drops"].items() if count)
    return {
        "offers": sum(checks.values()),
        "first_check": dict(checks),
        "as_shown_by_check": dict(shown),
        "timing_verified_played_by_check": dict(verified),
        "quote_drop_counts": dict(dropped),
        "offers_by_drop_reason": dict(affected),
    }


def rivals(entries):
    """Same offers for both sides of each comparison. Never pool a different price basis."""
    from gradecore import market_rivals as mr
    entries = list(entries)
    cohorts = defaultdict(list)
    absent = Counter()
    for row, result in entries:
        r = row.get("rivals")
        if not r:
            absent["no_comparison"] += 1
            continue
        if (r["protocol"] != mr.PROTOCOL or r["version"] != mr.VERSION or
                r["signature"] != mr._sha({k:v for k,v in r.items() if k!="signature"})):
            raise ValueError("invalid comparison record")
        offer = mr._offer(row,r)
        if (r["estimates"].get("statistical") != offer.independent
                or r["estimates"].get("market") != offer.market_p or offer.at < mr._at(mr.REGISTERED)
                or offer.at > mr._at(row["issued"]) or mr._at(r["before"]) > offer.at
                or any(p[5] <= offer.at or p[3] > p[4] for p in offer.market.prices)):
            raise ValueError("wrong comparison basis")
        c=offer.cohort
        cohorts[(c.route,c.variant,c.settlement,r.get("price_basis", "legacy"))].append((row,result,r))
    out=[]
    for (route,variant,settlement,basis), rows in sorted(cohorts.items()):
        losses, books = defaultdict(list), defaultdict(list)
        why=Counter()
        for row,result,r in rows:
            why.update([r["reason"] or "priced"])
            if not result or result["status"]!="played" or not result["verified"] or result["actual"]==row["line"]:
                continue
            if mr._at(r["start"]) <= mr._at(result["sealed"]) or any(
                    p[5] <= mr._at(result["sealed"]) for p in r["prices"]):
                why["expired_before_seal"]+=1
                continue
            event, y = row["event"], int(result["actual"]>row["line"])
            base = r["estimates"]["statistical"]
            for k,p in r["estimates"].items():
                if k != "statistical":
                    losses[k].append((event,base,p,y))
            for fam,book,p,*_ in r["prices"]:
                books[book].append((event,base,p,y))
        out.append(dict(route=route,variant=variant,rule_version=settlement,coverage=dict(why),
                        **({"price_basis": basis} if basis != "legacy" else {}),
                        vs_independent={k:_compare(a) for k,a in sorted(losses.items())},
                        prices_vs_independent={k:_compare(a) for k,a in sorted(books.items())}))
    matched = [(row, result) for row, result in entries if row.get("candidate") is not None
               and result and result["status"] == "played"]
    return {
        "cohorts": out,
        "absent": dict(absent),
        "price_coverage": _price_coverage(entries),
        "played_with_candidate_price_coverage": _price_coverage(matched),
    }


def line_group(group, entries):
    events, points, raw, reasons = [], [], [], Counter()
    for row,res in entries:
        if row["candidate"] is None:
            reasons["no_projection"]+=1
            reasons["missing_"+row["missing"]]+=1
        if res is None:
            reasons["pending"]+=1
        elif res["status"]=="void":
            reasons["void"]+=1
        elif not res["verified"]:
            reasons["unverified_timing"]+=1
        elif row["candidate"] is not None:
            y=res["actual"]
            events.append(row["event"])
            points.append((abs(row["line"]-y),abs(row["candidate"]-y)))
            if row["line"]==y:
                reasons["push"]+=1
            elif row.get("raw_candidate_over") is not None:
                raw.append((row["event"],.5,row["raw_candidate_over"],int(y>row["line"])))
    return dict(zip(("sport","stat","period","platform","candidate_version"),group),
                offers=len(entries),counts=dict(reasons),events=len(set(events)),played=len(points),
                line_mae=_avg([a for a,b in points]),candidate_mae=_avg([b for a,b in points]),
                candidate_minus_line=interval([b-a for a,b in points],events,reps=2000,seed=1214),
                raw_vs_equal_chances=_compare(raw),comparison="line_only",actual_entry_roi=None,
                projection_review=False,probability_review=False)
