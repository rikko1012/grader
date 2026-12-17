"""Private, pregame-only point and probability comparisons for the Dec 17 models."""
from collections import Counter, defaultdict
from types import SimpleNamespace

from forecast_feedback import opportunity as op, line_worker, price_fit
from gradecore import conditional_counts as counts, line_feedback as lf, price_law
from scripts.line_feedback_replay import _scores


def _valid(result, row, capped=False):
    if not op.number(result.get("point")):
        raise ValueError("point missing")
    if "over" in result or "push" in result:
        p = result.get("over")
        push = result.get("push")
        if (not op.number(p) or not 0 < p < 1 or not op.number(push) or not 0 <= push < 1
                or (not float(row["line"]).is_integer() and push != 0)
                or (capped and row["sport"] == "cs2" and row["stat"] == "kills" and not .22 <= p <= .78)):
            raise ValueError("probability or push outside protocol")


def _count(row, h):
    day = h["day"]
    if (not op.number(day) or day % counts.WINDOW or not counts.route(row)
            or not day <= op.ts(row["baseline_at"]) <= op.ts(row["issued"]) < day + counts.WINDOW):
        raise ValueError("count route or clock")
    if h.get("reason"):
        if any(k in h for k in ("point", "over", "push")):
            raise ValueError("count abstention with estimate")
        return {}
    if (not lf.TRAIN_PLAYERS <= h["n"] <= lf.MAX_ROWS or not lf.TRAIN_EVENTS <= h["events"] <= h["n"]
            or len(h["source"]) != 64 or "over" in h and not op.number(row.get("raw_baseline_over"))):
        raise ValueError("count evidence")
    _valid(h, row, True)
    return h


def _price(row, h, sealed=None):
    prices, at = h["prices"], h["as_of"]
    if sealed is None:
        sealed = op.ts(row["issued"])
    if (at != op.ts(row["forecast_at"]) or at != op.ts(row["baseline_at"])
            or not price_fit.START <= at <= op.ts(row["issued"]) <= sealed
            or not price_fit.alive_through(h, sealed, op.ts(row["start"]))):
        raise ValueError("invalid target or price lock")
    if (len(h["source"]) != 64 or h["families"] != len(prices)
            or len({q[0] for q in prices}) != len(prices)
            or h["exact"] != sum(1 for q in prices if q[2] == row["line"])):
        raise ValueError("invalid family identity or clock")
    for family, provider, threshold, probability, checked, available, expires in prices:
        if not (family and provider and op.number(threshold) and 0 < probability < 1
                and 0 < checked <= available <= at <= op.ts(row["issued"]) < expires):
            raise ValueError("invalid provider evidence")
    result = h.get("prediction") or {}
    if result:
        _valid(result, row)
    if "book" in h:
        _valid(h["book"], row)
        if not prices or not result or h["reason"] != ("single_source" if len(prices)==1 else "multiple_sources"):
            raise ValueError("unverified consensus")
    elif result and (not h.get("opportunity") or result != h.get("prior")):
        raise ValueError("unpriced estimate without an independent projection")
    return result


def _metrics(pairs):
    metrics = {}
    if pairs:
        line = [abs(r.line - r.actual) for r, _ in pairs]
        metrics["offered_line_mae"] = sum(line) / len(line)
        metrics["point"] = _scores(pairs, [r.event for r, _ in pairs], True)
        direction = [(r, v) for r,v in pairs if r.line != r.actual and r.point != r.line
                     and v.get("point", r.point) != r.line]
        metrics["point_direction"] = dict(
            n=len(direction),
            old=sum((r.point > r.line) == (r.actual > r.line) for r, _ in direction),
            new=sum((v.get("point", r.point) > r.line) == (r.actual > r.line) for r, v in direction))
        decided = [(r, v) for r,v in pairs if op.number(r.over) and r.actual != r.line]
        if decided:
            metrics["chance"] = _scores(decided, [r.event for r,_ in decided], False)
    return metrics


def summarize(entries, field, *, seals=None):
    """Called per sport/stat/period/book/model pair after native seal verification."""
    if field == "price_law":
        version, begin, validate = price_fit.VERSION, price_fit.START, _price
    elif field == "count_distribution":
        version, begin, validate = line_worker.COUNT_VERSION, line_worker.COUNT_START, _count
    else:
        raise ValueError("unknown experiment")
    partitions = defaultdict(list)
    seen = set()
    physical = set()
    reasons = Counter()
    for row, outcome in sorted(entries, key=lambda x: (op.ts(x[0]["issued"]), x[0]["offer"])):
        if (not line_worker.regular(row) or op.ts(row["baseline_at"]) < begin
                or (field == "price_law" and row["stat"] not in price_law.STATS.get(row["sport"], ()))
                or (field == "count_distribution" and not counts.route(row))):
            reasons["ineligible"] += 1
            continue
        h = row.get(field)
        if h and h["version"] != version:
            reasons["other_version"] += 1
            continue
        identity = tuple(row[k] for k in op.GROUP + ("event","player","line","variant"))
        if identity in seen:
            reasons["later_offer"] += 1
            continue
        seen.add(identity)
        player = row["event"], row["player"]
        first = player not in physical
        physical.add(player)
        if h and field == "price_law" and seals is not None:
            v = validate(row, h, op.ts(seals[id(row)]))
        else:
            v = validate(row,h) if h else {}
        reasons[(h or {}).get("reason") or ("fitted" if v else
                ("capture_error" if field + "_error" in row else "not_captured"))] += 1
        if not outcome or outcome.get("verified") is not True or outcome.get("status") != "played":
            reasons["pending_void_or_unverified"] += 1
            continue
        actual = outcome["actual"]
        if not op.number(actual):
            raise ValueError("unverified total")
        r = SimpleNamespace(event=row["event"], actual=actual, point=row["baseline"],
                            over=row.get("raw_baseline_over"), line=row["line"])
        partitions["all"].append((r, v))
        if first:
            partitions["first_player_event"].append((r, v))
        if v:
            partitions["adjusted"].append((r, v))
            if op.number(row.get("candidate")):
                sibling = SimpleNamespace(event=r.event, actual=r.actual, point=row["candidate"],
                                          over=row.get("raw_candidate_over"), line=r.line)
                partitions["compared_to_opportunity"].append((sibling, v))
        if field == "price_law" and h and h.get("book"):
            scope = ("exact" if h["families"] == h["exact"] else "nearby")
            scope += "_single" if h["families"] == 1 else "_multiple"
            partitions[scope].append((r, v))
            partitions[scope + "_market"].append((r, h["book"]))
    return dict(version=version, counts=dict(reasons), eligible=len(seen),
                comparisons={k:_metrics(pairs) for k,pairs in partitions.items()}, automatic_release=False)
