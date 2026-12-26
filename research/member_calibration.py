"""Run a paired, date-ordered probability audit from a private per-side CSV export.

python -m research.member_calibration <export.csv.gz> --out <new-directory>
Inputs stay local. Only aggregate report cells leave memory. This is never a
source for a live switch. It does not infer an entry payout or promote a model.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from itertools import groupby
from pathlib import Path

from gradecore.calibrate import SHRINK_N, fit_platt

VERSION = "settled-day-1"
SPORTS = "nba nfl nhl cbb cfb mlb wnba soccer tennis cs2 lol dota cod valorant".split()


def number(s):
    try:
        x = float(s)
        if math.isfinite(x):
            return x
    except (TypeError, OverflowError, ValueError):
        pass
    return None


def instant(s):
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        if t.tzinfo is not None:
            return t.timestamp()
    except (ValueError, OSError, OverflowError):
        pass
    return None


@dataclass(frozen=True)
class Sample:
    key: tuple
    price: float
    start: float
    known: float
    ready: float | None
    chance: float
    outcome: int
    grade: str
    projection: float | None
    actual: float
    book: str
    direct: bool

    @property
    def cohort(self):
        return self.key[:4]  # sport, model, stat, period

    @property
    def event(self):
        return self.key[4]


def sample(r):
    if r.get("side", "over") != "over":
        return "other_side"
    if r.get("line_type") != "standard":
        return "alternate"
    try:
        offered = json.loads(r.get("sides_offered", ""))
    except (TypeError, ValueError):
        return "offer_missing"
    if not isinstance(offered, list) or sorted(map(str, offered)) != ["over", "under"]:
        return "not_two_sided"
    basis = str(r.get("sides_offered_basis", ""))
    if basis != "recorded" and not (basis.startswith("rule: PrizePicks standard") and r.get("platform") == "prizepicks"):
        return "unknown_basis"
    key = tuple(r.get(k) for k in ("sport", "model_version", "stat", "period", "event_id", "player_id"))
    if not all(key) or not r.get("platform"):
        return "missing_key"
    fs, t, start = (instant(r.get(k)) for k in ("line_first_seen_at", "forecast_at", "start_utc"))
    if not fs or not t or not start or not fs <= t < start:
        return "timing"
    a, b = (number(r.get(k)) for k in ("model_p_over", "model_p_under"))
    push = number(r.get("model_p_push") or "0")
    if (a is None or b is None or push is None or min(a, b, push) < 0 or max(a, b) > 1 or
            push >= 1 or a + b <= 0 or min(abs(a+b-1), abs(a+b+push-1)) > .0002):
        return "probability"
    q = a / (a+b)
    if q == .5 or r.get("model_side") != ("over" if q > .5 else "under"):
        return "tie_or_inconsistent_side"
    line = number(r.get("line"))
    if line is None:
        return "no_line"
    # Freeze the representative quote before checking its outcome. If this one was
    # pushed or voided we cannot substitute a different, settled price afterwards.
    return key, t, str(r["platform"]), line, str(r.get("line_key", "")), q, start, basis == "recorded"


def collect(rows, counts):
    first = {}
    for r in rows:
        s = r.get("sport")
        if s not in SPORTS:
            continue
        c = counts[s]
        c["records"] += 1
        ref = sample(r)
        if isinstance(ref, str):
            c[ref] += 1
            continue
        key = ref[0]
        if key in first:
            c["repeat_offer"] += 1
            if ref[1:5] >= first[key][0][1:5]:
                continue
        first[key] = ref, r
    for (key, t, book, line, _, q, start, direct), r in first.values():
        c = counts[key[0]]
        c["frozen"] += 1
        if str(r.get("source_outcome_disagree", "")).lower() in ("1", "true", "yes"):
            c["disagreement"] += 1
            continue
        actual, label = number(r.get("actual")), r.get("result_over")
        if label == "push":
            c["push"] += 1
            continue
        if actual is None or label not in ("win", "loss"):
            c["no_verified_final"] += 1
            continue
        if actual == line or (actual > line) != (label == "win"):
            c["other_settlement_contract"] += 1
            continue
        ready = instant(r.get("settled_at"))
        if not ready or not ready > start:
            c["unclocked"] += 1
            ready = None
        c["scored"] += 1
        if not direct:
            c["rule_sides"] += 1
        yield Sample(key, line, start, t, ready, q, int(label == "win"), r.get("letter", ""),
                     number(r.get("model_projection")), actual, book, direct)


def forward(samples):
    groups = defaultdict(list)
    for s in samples:
        groups[s.cohort].append(s)
    for group in groups.values():
        completed = sorted((s for s in group if s.ready is not None), key=lambda s: s.ready)
        n = 0
        events = set()
        for day, batch in groupby(sorted(group, key=lambda s: s.known), key=lambda s: int(s.known // 86400)*86400):
            while n < len(completed) and completed[n].ready < day:
                events.add(completed[n].event)
                n += 1
            coefficients = None
            # Use a common prior and a conservative minimum across all sports.
            # These are audit-only fit minimums, never a change to a release gate.
            if n >= 100 and len(events) >= 15:
                hist = completed[:n]
                classes = {s.outcome for s in hist}
                if len(classes) == 2:
                    coefficients = fit_platt([s.chance for s in hist], [s.outcome for s in hist], prior=SHRINK_N)
            for s in batch:
                # Same event with conflicting starts is not independent.
                if coefficients is None or s.event in events:
                    yield s, None
                    continue
                a, b = coefficients
                p = min(1-1e-6, max(1e-6, s.chance))
                z = max(-36., min(36., a * math.log(p/(1-p)) + b))
                yield s, 1/(1+math.exp(-z))


def paired_ci(deltas):
    groups = defaultdict(float)
    n = len(deltas)
    if not n:
        return None
    m = sum(d for _, d in deltas)/n
    for event, d in deltas:
        groups[event] += d-m
    j = len(groups)
    if j < 2:
        return None
    radius = 1.96*math.sqrt(sum(x*x for x in groups.values())*j/(j-1))/n
    return [m-radius, m+radius]


def score(rows):
    n = len(rows)
    if not n:
        return None
    def metrics(data):
        win = [(p > .5) == bool(s.outcome) for s,p in data if p != .5]
        bins = defaultdict(list)
        for s,p in data:
            bins[min(int(max(p, 1-p) * 20), 19)].append(s.outcome-p if p >= .5 else p-s.outcome)
        return dict(wins=sum(win), decisions=len(win), hit=sum(win)/len(win) if win else None,
                    confidence=sum(max(p,1-p) for _,p in data)/n,
                    brier=sum((p-s.outcome)**2 for s,p in data)/n,
                    log_loss=-sum(math.log(max(1.e-6, p if s.outcome else 1-p)) for s,p in data)/n,
                    calibration_error=sum(abs(sum(b)) for b in bins.values())/n)
    proj = [s for s,_ in rows if s.projection is not None]
    report = dict(n=n, events=len({s.event for s,_ in rows}),
                  direct=sum(s.direct for s,_ in rows),
                  original=metrics([(s,s.chance) for s,_ in rows]))
    if proj:
        report.update(projections=len(proj), projection_mae=sum(abs(s.projection-s.actual) for s in proj)/len(proj),
                      line_mae=sum(abs(s.price-s.actual) for s in proj)/len(proj))
    if all(p is not None for _,p in rows):
        delta = [(s.event,(s.chance-s.outcome)**2-(p-s.outcome)**2) for s,p in rows]
        report.update(candidate=metrics(rows), gain=sum(x for _,x in delta)/n, gain_ci=paired_ci(delta))
    return report


def audit(rows):
    counts = defaultdict(Counter)
    pairs = list(forward(collect(rows, counts)))
    breakdown = defaultdict(list)
    for s,q in pairs:
        sport = s.key[0]
        for k in ((sport,), s.cohort, (sport, "letter", s.grade or "unlettered"),
                  (sport, "source", s.book), (sport, "stat", *s.key[2:4])):
            breakdown[k].append((s,q))
        if max(s.chance, 1-s.chance) >= .85:
            breakdown[(sport, "85+")].append((s,q))
    def report(group):
        return dict(all=score([(s,None) for s,q in group]),
                    matched=score([(s,q) for s,q in group if q is not None]))
    return dict(version=VERSION, counts=counts, sports={s:report(breakdown[(s,)]) for s in SPORTS},
                sections=[dict(group=k,**report(v)) for k,v in sorted(breakdown.items()) if len(k)>1])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    load = gzip.open if args.csv.suffix == ".gz" else open
    with load(args.csv, "rt", newline="", encoding="utf-8-sig") as src:
        data = audit(csv.DictReader(src))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out/"calibration.json").write_text(json.dumps(data, allow_nan=False, indent=1), encoding="utf-8")
    for sport, group in data["sports"].items():
        all_rows = group["all"]
        a = group["matched"]
        if all_rows:
            print(sport,all_rows["n"],all_rows["events"],round(all_rows["original"]["hit"],4),
                  round(all_rows["original"]["confidence"],4),
                  (a["n"],round(a["gain"],5),[round(x,5) for x in a["gain_ci"] or []]) if a else "no eligible fit")
        else:
            print(sport,"no scored sample")


if __name__ == "__main__":
    main()
