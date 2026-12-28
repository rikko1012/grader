"""Offline audit of saved choices. No board rows, reconstructed scores or stake assumptions."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
import gzip
import json
import math
from pathlib import Path


def instant(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.timestamp() if dt.tzinfo else None
    except (ValueError, OverflowError, OSError):
        return None


def probability(value):
    return value if type(value) in (float, int) and 0 < value < 1 else None


def bucket(p):
    if probability(p) is None:
        return "unknown"
    return next(label for limit, label in ((.55, "<55"), (.60, "55-60"), (.65, "60-65"), (1, "65+")) if p < limit)


def totals(rows):
    counts = Counter(r["result"] for r in rows)
    decided = [r for r in rows if r["result"] in ("hit", "miss")]
    n = len(decided)
    return dict(n=n, wins=counts["hit"], losses=counts["miss"], pushes=counts["push"], voids=counts["void"],
                unresolved=len(rows)-n-counts["push"]-counts["void"],
                events=len({(r["sport"], r["event"]) for r in decided}),
                hit_pct=round(100 * counts["hit"]/n, 2) if n else None)


def summarize(records):
    """Each channel stands alone. Earliest valid record fixes the prediction, even if repeated."""
    first, outcomes, dropped = {}, defaultdict(set), Counter()
    for r in records:
        if not r.get("frozen"):
            t, start = instant(r["at"]), instant(r["start"])
            if t is None or start is None or t >= start:
                dropped["unverified_timing"] += 1
                continue
            r["time"] = t
        identity = tuple(r.get(k) for k in ("sport", "event", "player", "stat", "period", "side"))
        if (not all(identity) or r["side"] not in ("over", "under")
                or type(r["line"]) not in (int, float) or not math.isfinite(r["line"])):
            dropped["incomplete_identity"] += 1
            continue
        key = (*identity, r["line"], r.get("kind"))
        if r["result"] in ("hit", "miss", "push", "void", "conflict"):
            outcomes[key].add(r["result"])
        if key in first:
            dropped["repeat"] += 1
            if first[key].get("time", 0) <= r.get("time", 0):
                continue
        first[key] = r
    groups = defaultdict(list)
    for key, r in first.items():
        if len(outcomes[key]) > 1 or "conflict" in outcomes[key]:
            dropped["conflicting_identity"] += 1
            continue
        r = dict(r, result=next(iter(outcomes[key]), "unresolved"))
        sport, side = r["sport"], r["side"]
        market = "/".join((sport, r["stat"], str(r["period"]), str(r["kind"] or "unknown"), side))
        band, rank = bucket(r["p"]), bucket(r["rank"])
        for group in ("all", "sport/"+sport, "side/"+side, "sport_side/"+sport+"/"+side,
                      "grade/"+str(r["grade"] or "unknown"), "printed/"+band, "ranking/"+rank,
                      "sport_printed/"+sport+"/"+band, "sport_ranking/"+sport+"/"+rank,
                      "market/"+market, "model_market/"+str(r["model"] or "unknown")+"/"+market+"/"+band):
            groups[group].append(r)
    return {"excluded": dict(dropped), "groups": {k: totals(v) for k, v in sorted(groups.items())}}


def separation(legs, score):
    """Does the highest pregame score distinguish players within one market?

    Only saved generated legs. They need not have been offered simultaneously.
    One first line per player. Never replace an unresolved leader with a runner-up.
    """
    groups = defaultdict(dict)
    for r in legs:
        t, start = instant(r["at"]), instant(r["start"])
        if t is None or start is None or t >= start:
            continue
        key = tuple(r[k] for k in ("sport", "event", "prop", "scope", "side", "line_type", "model"))
        if not all(key) or not r["nick"]:
            continue
        who = r["nick"].casefold().strip()
        player = groups[key].get(who)
        if player is None or (t, r["id"]) < player[:2]:
            groups[key][who] = (t, r["id"], r)
    output = defaultdict(list)
    excluded = Counter()
    for key, players in groups.items():
        rows = [v[2] for v in players.values()]
        if len(rows) < 2:
            excluded["single"] += 1
            continue
        if any(probability(r.get(score)) is None for r in rows):
            excluded["no_score"] += 1
            continue
        rows.sort(key=lambda r: -r[score])
        if rows[0][score] == rows[1][score]:
            excluded["tied"] += 1
            continue
        if any(r["result"] not in ("hit", "miss") for r in rows):
            excluded["incomplete"] += 1
            continue
        leader = int(rows[0]["result"] == "hit")
        others = sum(r["result"] == "hit" for r in rows[1:]) / (len(rows)-1)
        for label in ("all", key[0], key[0]+"/"+key[4]):
            output[label].append((leader, others, key[:2]))
    result = {}
    for label, sample in output.items():
        n = len(sample)
        a, b = (100 * sum(r[i] for r in sample) / n for i in (0, 1))
        # Cluster the difference by event, since a slate can contribute
        # multiple correlated player markets. Descriptive, no tuning here.
        residual = defaultdict(float)
        for win, rest, event in sample:
            residual[event] += 100 * (win - rest) - (a - b)
        m = len(residual)
        se = math.sqrt(m / (m-1) * sum(v*v for v in residual.values())) / n if m >= 30 else None
        result[label] = dict(groups=n, events=m, first=round(a, 2), others=round(b, 2), gap=round(a-b, 2),
                             approx95=[round(a-b+x*se, 2) for x in (-1.96, 1.96)] if se is not None else None)
    return {"groups": result, "excluded": dict(excluded)}


def generated(r):
    return dict(sport=r["sport"], event=r["event"], player=r["nick"], stat=r["prop"], period=r["scope"],
                side={"More": "over", "Less": "under"}.get(r["side"]), line=r["line"], kind=r["line_type"],
                at=r["at"], start=r["start"], p=r["p"], rank=r["rank_p"], grade=r["grade"],
                model=r["model"], result=r["result"])


def slips(auto):
    """Score full combinations separately. All-hit does not represent profit or flex payout."""
    legs = {r["id"]: r for r in auto["legs"]}
    groups, seen = defaultdict(Counter), set()
    for s in auto["slips"]:
        k = f"{s['book']}/{s['entry']}/{s['n']}"
        ids = s["legs"]
        rows = [legs.get(i) for i in ids]
        at = instant(s["at"])
        if (not rows or len(set(ids)) != s["n"] or len(ids) != s["n"] or at is None
                or any(not r or at >= (instant(r["start"]) or 0) for r in rows)):
            groups[k]["invalid"] += 1
            continue
        key = k, tuple(sorted(ids))
        if key in seen:
            groups[k]["repeat"] += 1
            continue
        seen.add(key)
        if any(r["result"] not in ("hit", "miss") for r in rows):
            groups[k]["not_fully_decided"] += 1
            continue
        groups[k]["decided"] += 1
        groups[k]["all_hit"] += int(all(r["result"] == "hit" for r in rows))
    return {k: dict(v) for k, v in sorted(groups.items())}


def daily(doc):
    # Public POTD is already frozen per sport/day. Public cards lack the original write timestamp.
    for sport in doc["sports"]:
        for r in [sport.get("today"), *sport["recent"]]:
            if r:
                yield dict(sport=sport["sport"], event=r["day"], player=r["player_key"] or r["player"],
                           stat=r["stat"], period=r["period"], side=r["side"], line=r["line"], kind="standard",
                           frozen=True, p=r["p"], rank=None, grade=r["grade"], model=None,
                           result={"W": "hit", "L": "miss", "Push": "push", "Void": "void"}.get(r.get("result")))


def archive(path):
    channels = {"seen_hub_batch": [], "tracked_receipt": []}
    with gzip.open(path, "rt", encoding="utf8") as stream:
        for line in stream:
            r = json.loads(line)
            if r["population"] not in channels:
                continue
            channels[r["population"]].append(dict(
                sport=r["sport"], event=r.get("event_id") or r.get("match_key"),
                player=r.get("player_key") or r.get("player_id") or r.get("player_name"),
                stat=r["stat"], period=r["period"], side=r["side_shown"], line=r["line"],
                at=r["made_at"], start=r["start_effective"], kind=r["line_type"],
                p=r["p_side"], rank=r["rank_p"], grade=r["letter"], model=r["model_version"],
                result="conflict" if r.get("outcome_disagree") else r["final_outcome"]))
    return {k: summarize(v) for k, v in channels.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("auto", "potd", "receipts", "out"):
        parser.add_argument("--"+arg, type=Path, required=True)
    args = parser.parse_args()
    auto = json.loads(args.auto.read_text(encoding="utf8"))
    report = {"separation": {k: separation(auto["legs"], k) for k in ("p", "rank_p")},
              "generated": summarize(map(generated, auto["legs"])), "slips": slips(auto),
              "daily": summarize(daily(json.loads(args.potd.read_text(encoding="utf8")))), **archive(args.receipts)}
    args.out.write_text(json.dumps(report, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
