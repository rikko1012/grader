"""Estimate a separate reliability curve for each prop from dated decisions.

Run with python -m gradecore.side_reliability lines.csv.gz 2026-12-01T00:00:00Z.
The archive is a diagnostic sample, not an authorization to change members'
bets. No inferred settlement clocks. Only published pregame information is
used in features. A player's previous game counts once across all apps.
"""
from collections import defaultdict
from datetime import datetime
from math import exp, isfinite, log, sqrt
import csv
import gzip
import json
import re


def clock(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("timezone required")
    return stamp.timestamp()


def read_rows(lines):
    """Use pregame standard two-way offers with a verified result."""
    for r in lines:
        if r["sport"] in ("soccer", "tennis"):
            sample = re.search(r"\bsample=(\d+)\b", r["notes"])
            if not sample or int(sample.group(1)) == 0:
                continue
        if (r["result_source"] == "bo3.gg provisional"
                or (r["sport"] == "cs2" and r["population"] != "board")
                or r["side"] != "over" or r["line_type"] != "standard"
                or r["sides_offered_basis"] != "recorded"
                or r["sides_offered"] != '["over", "under"]'
                or r["result_over"] not in ("win", "loss")
                or r["source_outcome_disagree"].lower() not in ("", "false", "0")
                or not all(r[k].strip() for k in ("sport", "stat", "period", "model_version",
                        "game_group", "player_id", "platform", "line_key"))):
            continue
        try:
            t, start = clock(r["forecast_at"]), clock(r["start_utc"])
            end = clock(r["settled_at"]) if r["settled_at"] else None
            line, actual, a, b = (float(r[k]) for k in ("line", "actual", "model_p_over", "model_p_under"))
            push = float(r["model_p_push"] or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        if (not all(map(isfinite, (line, actual, a, b, push))) or t >= start
                or (end is not None and end <= start) or actual == line
                or (actual > line) != (r["result_over"] == "win")
                or min(a, b, push) < 0 or max(a, b) > 1 or push >= 1 or not a+b
                or min(abs(a+b-1), abs(a+b+push-1)) > .0011):
            continue
        key = tuple(r[k] for k in ("sport", "stat", "period", "model_version"))
        yield key, r["game_group"], r["player_id"], t, start, end, line, actual, a/(a+b), r["line_key"]


def features(p, line, past):
    """Symmetric features. Push observations do not vote for either side."""
    p = max(.001, min(.999, p))
    recent = past[-20:]
    over, under = sum(x > line for x in recent), sum(x < line for x in recent)
    return (1., log(p/(1-p)), (over-under)/(over+under+8))


def market_comparison(lines, cutoff):
    """Independent benchmark, never blended back into a market-aware model.

    Undated results are acceptable for scoring an already frozen price.
    They still cannot enter the training data. No future or stale quotes.
    """
    bets = defaultdict(dict)
    duplicates = set()
    for raw in lines:
        if raw.get("book_p_source") != "mc-1 consensus":
            continue
        row = next(read_rows([raw]), None)
        if row is None:
            continue
        key, event, player, t, start, end, line, actual, p, k = row
        try:
            quote, price = clock(raw["book_p_at"]), float(raw["book_p_over_novig"])
        except (TypeError, ValueError, OverflowError):
            continue
        if not (cutoff <= t and 0 <= t-quote <= 300 and 0 < price < 1):
            continue
        if k in bets[key] and bets[key][k] != (row, price):
            duplicates.add(k)
        bets[key][k] = (row, price)
    out = []
    for key, by_id in sorted(bets.items()):
        data, base, market = [], [], []
        for k, (row, price) in by_id.items():
            if k in duplicates:
                continue
            data.append((row[1], None, None, None, None, int(row[7] > row[6])))
            base.append(row[8])
            market.append(price)
        if data:
            out.append(dict(zip(("sport","stat","period","model_version"), key),
                            test=len(data), test_events=len({r[0] for r in data}),
                            baseline=scores(data, base), market=scores(data, market)))
    return out


def examples(rows):
    """No duplicate offers, conflicting outcomes or simultaneous fixture leakage."""
    cohorts = defaultdict(list)
    seen, conflicts = {}, set()
    for row in rows:
        k = row[-1]
        if k in seen and seen[k] != row:
            conflicts.add(k)
        seen[k] = row
    for key, event, player, t, start, end, line, actual, p, k in seen.values():
        if k not in conflicts:
            cohorts[key].append((event, player, t, start, end, line, actual, p))
    for key, records in cohorts.items():
        history = defaultdict(dict)
        invalid = set()
        for event, player, t, start, end, line, actual, p in records:
            if end is None:
                continue
            if event in history[player]:
                old = history[player][event]
                if old[1:] != (start, actual):
                    invalid.add((player, event))
                end = max(end, old[0])
            history[player][event] = (end, start, actual)
        group = []
        for event, player, t, start, end, line, actual, p in records:
            if (player, event) in invalid:
                continue
            past = sorted((s, e, y) for e, (done, s, y) in history[player].items()
                          if e != event and done < t and (player, e) not in invalid)
            x = features(p, line, [a[-1] for a in past])
            group.append((event, t, start, end, x, int(actual > line), p))
        yield key, group


def fit(rows):
    """Ridge logistic regression. Equal total training weight per event."""
    import numpy as np
    from collections import Counter
    counts = Counter(r[0] for r in rows)
    w = np.array([1/counts[r[0]] for r in rows])
    x = np.asarray([r[4] for r in rows])
    y = np.asarray([r[5] for r in rows])
    prior = np.array([0., 1., 0.])
    beta = prior.copy()
    ridge = np.diag([12., 3., 3.])
    for _ in range(20):
        q = 1/(1+np.exp(-np.clip(x@beta, -25, 25)))
        h = (x.T*(w*q*(1-q)))@x + ridge
        step = np.linalg.solve(h, x.T@(w*(y-q)) - ridge@(beta-prior))
        beta += step
        if beta[1] < 0:
            beta[1] = 0.
        if max(abs(step)) < 1e-7:
            break
    return beta.tolist()


def predict(beta, x):
    z = sum(a*b for a,b in zip(beta, x))
    return 1/(1+exp(-min(25., max(-25., z))))


def scores(rows, probs):
    n = len(rows)
    decisions = [(r[5], p) for r,p in zip(rows, probs)]
    return dict(brier=sum((p-y)**2 for y,p in decisions)/n,
                logloss=-sum(log(max(1e-9, p if y else 1-p)) for y,p in decisions)/n,
                mean_under=sum(1-p for y,p in decisions)/n,
                under_calls=sum(p < .5 for y,p in decisions),
                ties=sum(p == .5 for y,p in decisions),
                hit=sum(.5 if p == .5 else int((p > .5) == y) for y,p in decisions)/n,
                stated=sum(max(p,1-p) for y,p in decisions)/n)


def run(key, rows, cutoff, step=7*86400):
    """Freeze each fold at its opening UTC time. A later fold can learn
    from a prior test game only once its result is actually recorded."""
    if step <= 0:
        raise ValueError("forward step must be positive")
    train = [r for r in rows if r[3] is not None and r[3] < cutoff]
    test = [r for r in rows if r[1] >= cutoff]
    games = lambda a: len({r[0] for r in a})
    report = dict(zip(("sport","stat","period","model_version"), key))
    report.update(n=len(rows), train=len(train), train_events=games(train), test=len(test),
                  test_events=games(test), undated=sum(r[3] is None for r in rows))
    if {r[0] for r in train} & {r[0] for r in test}:
        return dict(report, status="event overlap")
    if len(train)<300 or games(train)<60 or not test:
        return dict(report, status="insufficient dated training or test sample")
    by_week = defaultdict(list)
    for r in test:
        by_week[int((r[1]-cutoff)//step)].append(r)
    test, trial, folds = [], [], []
    for week, offered in sorted(by_week.items()):
        at = cutoff+week*step
        history = [r for r in rows if r[3] is not None and r[3] < at]
        if {r[0] for r in history} & {r[0] for r in offered}:
            return dict(report, status="event overlap")
        beta = fit(history)
        predictions = [predict(beta, r[4]) for r in offered]
        folds.append(dict(at=at, train=len(history), test=len(offered), coefficients=beta,
                          before=scores(offered, [r[6] for r in offered]), after=scores(offered, predictions)))
        test.extend(offered)
        trial.extend(predictions)
    base = [r[6] for r in test]
    deltas = defaultdict(float)
    for r,p,q in zip(test, base, trial):
        deltas[r[0]] += (q-r[5])**2-(p-r[5])**2
    n, g = len(test), games(test)
    delta = sum(deltas.values())/n
    counts = defaultdict(int)
    for r in test:
        counts[r[0]] += 1
    se = sqrt(g/max(1,g-1)*sum((v-counts[k]*delta)**2 for k,v in deltas.items()))/n
    return dict(report, status="diagnostic only" if g>=60 and n>=300 else "limited test sample",
                folds=folds, baseline=scores(test,base), trial=scores(test,trial),
                brier_delta=delta, event_se=se if g>1 else None,
                actual_under=sum(1-r[5] for r in test)/n)


if __name__ == "__main__":
    import sys
    path, split = sys.argv[1:]
    with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as f:
        results = [run(k,v,clock(split)) for k,v in examples(read_rows(csv.DictReader(f)))]
    with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as f:
        market = market_comparison(csv.DictReader(f), clock(split))
    print(json.dumps(dict(split=split, cohorts=results, market=market), indent=2, allow_nan=False))
