"""Replay line-feedback-1214 on the archived pregame cohort export.

This is a development report, deliberately separate from the active forward
comparison. Excludes unsupported settlement and input times. Never supplies
live coefficients or treats a stored prediction as a paid entry.
"""

from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import csv
import gzip
import json
import math
from pathlib import Path

from gradecore import line_feedback as lf
from gradecore.projection_study import interval

SPLIT = ("s", "stat", "period", "app", "variant", "v", "art", "route", "basis", "evidence", "settlement")
SIDE = ("over", "under")


def read(row, sport):
    if row.get("outcome") not in {"over", "under", "push"}:
        return "no_decision_or_tie"
    if (
        not all(lf.finite(row.get(k)) for k in ("at", "t", "settled", "actual", "line", "p"))
        or not 0 < row["at"] < row["t"] < row["settled"]
        or not 0 <= row["p"] <= 1
    ):
        return "missing_evidence_or_clock"
    if (
        row.get("s") != sport
        or any(not row.get(k) for k in ("stat", "app", "player", "event", "period", "v", "id"))
        or row.get("basis") in {"calmi_adjusted_value_not_exported", "maybe_calmi_adjusted"}
    ):
        return "unresolved_identity_or_probability"
    verdict = "push" if row["line"] == row["actual"] else "over" if row["actual"] > row["line"] else "under"
    if verdict != row["outcome"]:
        return "outcome_conflict"
    if row["variant"] in ("standard", "balanced") and sorted(row.get("allowed") or []) == list(SIDE):
        evidence = "two_sides"
    elif row["variant"] == "unknown" and row.get("allowed") is None:
        evidence = "unknown_terms_existing_predictions_only"
    else:
        return "one_sided_or_nonstandard"
    key = tuple(str(row.get(k) or "") for k in SPLIT)
    terms = row.get("payout") or {}
    group = key + (evidence, str(terms.get("line_type") or ""), str(terms.get("multiplier") or ""))
    point = row.get("mu")
    if point is not None and not lf.finite(point):
        return "invalid_point"
    if not float(row["actual"]).is_integer() or min(row["line"], row["actual"]) < 0:
        point = None
    obs = lf.Example(
        lf.digest(group),
        str(row["event"]),
        str(row["player"]),
        str(row["id"]),
        row["at"],
        row["t"],
        row["settled"],
        row["line"],
        point,
        row["p"],
        row["actual"],
    )
    assert obs.valid()
    return group, obs


def replay(samples, cap):
    days = defaultdict(list)
    for r in samples:
        days[int(r.issued // lf.DAY) * lf.DAY].append(r)
    prior = []
    for day, batch in sorted(days.items()):
        fitted = lf.fit(prior, batch[0].cohort, day, {r.event for r in batch})
        for r in batch:
            if r.point is not None and (r.point < 0 or r.line < 0):
                raise ValueError("negative player count")
            yield (
                r,
                lf.estimate(
                    fitted,
                    cohort=r.cohort,
                    event=r.event,
                    issued=r.issued,
                    line=r.line,
                    point=r.point,
                    over=r.over,
                    cap=cap,
                ),
            )
        prior.extend(batch)


def _scores(series, events, point=False):
    key = "point" if point else "over"
    a = [r.point if point else r.over for r, v in series]
    b = [v.get(key, k) for (r, v), k in zip(series, a)]
    y = [r.actual if point else float(r.actual > r.line) for r, v in series]

    def summarize(label, x):
        d = {label + "_mean": sum(x) / len(x)}
        if point:
            d[label + "_mae"] = sum(abs(z - v) for z, v in zip(x, y)) / len(x)
            d[label + "_bias"] = sum(z - v for z, v in zip(x, y)) / len(x)
        else:
            first = [(max(z, 1 - z), float((z > 0.5) == v)) for z, v in zip(x, y) if z != 0.5]
            d[label + "_calls"] = len(first)
            d[label + "_accuracy"] = sum(v for z, v in first) / len(first) if first else None
            d[label + "_confidence"] = sum(z for z, v in first) / len(first) if first else None
            d[label + "_brier"] = sum((z - v) ** 2 for z, v in zip(x, y)) / len(x)
            d[label + "_log_loss"] = -sum(math.log(max(1e-15, z if v else 1 - z)) for z, v in zip(x, y)) / len(
                x
            )
            d[label + "_over_calls"] = sum(z > 0.5 for z in x)
            for side, flag in (("over", True), ("under", False)):
                rows = [
                    (max(z, 1 - z), float(flag == v)) for z, v in zip(x, y) if z != 0.5 and (z > 0.5) == flag
                ]
                d[label + "_" + side + "_hit"] = sum(h for p, h in rows) / len(rows) if rows else None
                d[label + "_" + side + "_calibration_gap"] = (
                    sum(p - h for p, h in rows) / len(rows) if rows else None
                )
            extreme = [(z, v) for z, v in first if z >= 0.85]
            d[label + "_extremes"] = len(extreme)
            d[label + "_extreme_hit"] = sum(v for z, v in extreme) / len(extreme) if extreme else None
        return d

    out = dict(
        n=len(series),
        events=len(set(events)),
        adjusted=sum(key in v for r, v in series),
        changed=sum(abs(u - v) > 1e-9 for u, v in zip(a, b)),
        **summarize("control", a),
        **summarize("test", b),
    )
    losses = (
        {"mae": lambda v, y: abs(v - y)}
        if point
        else {
            "brier": lambda v, y: (v - y) ** 2,
            "log_loss": lambda v, y: -math.log(max(1e-15, v if y else 1 - v)),
        }
    )
    if point:
        out["line_mae"] = sum(abs(r.line - r.actual) for r, v in series) / len(series)
    for name, fn in losses.items():
        change = [fn(v, target) - fn(u, target) for u, v, target in zip(a, b, y)]
        metrics = interval(change, events, reps=2000, seed=1214)
        x, z = metrics["ci95"] or [None, None]
        out.update({name + "_delta": metrics["mean"], name + "_delta_low": x, name + "_delta_high": z})
        if point:
            rel = [abs(v - r.actual) - abs(r.line - r.actual) for (r, _), v in zip(series, b)]
            m = interval(rel, events, reps=2000, seed=1214)
            lo, hi = m["ci95"] or [None, None]
            out.update(test_minus_line=m["mean"], test_minus_line_low=lo, test_minus_line_high=hi)
    return out


def study(rows, sport):
    counts = Counter()
    groups = defaultdict(dict)
    for r in rows:
        counts["source"] += 1
        record = read(r, sport)
        if isinstance(record, str):
            counts[record] += 1
            continue
        cohort, obs = record
        k = obs.event, obs.player
        prev = groups[cohort].get(k)
        if prev:
            counts["later_identity"] += 1
            if (prev.issued, prev.offer) <= (obs.issued, obs.offer):
                continue
        groups[cohort][k] = obs
    scored = []
    for k, sample in groups.items():
        parts = list(replay(sample.values(), sport == "cs2" and k[1] == "kills"))
        counts[k[-3]] += len(parts)
        for key in ["over", "point"]:
            valid = [
                (r, v)
                for r, v in parts
                if (r.over is not None and r.actual != r.line if key == "over" else r.point is not None)
            ]
            for view, data in (("complete", valid), ("after_warmup", [(r, v) for r, v in valid if key in v])):
                if not data:
                    continue
                scored.append(
                    dict(
                        zip(SPLIT + ("availability", "price_type", "multiplier"), k),
                        metric=key,
                        view=view,
                        **_scores(data, [r.event for r, v in data], key == "point"),
                        actual_entry_roi="unavailable",
                        evidence_type="development_replay",
                    )
                )
    return scored, counts


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    audits = {}
    results = []
    for path in sorted(args.source.glob("cohort-*.gz")):
        sport = path.name[7:-3]
        if sport not in (
            "cs2",
            "dota",
            "nba",
            "nfl",
            "soccer",
            "tennis",
            "lol",
            "valorant",
            "cod",
            "nhl",
            "cfb",
            "mlb",
            "cbb",
            "wnba",
        ):
            continue
        with gzip.open(path, "rt", encoding="utf-8") as feed:
            scored, counts = study((json.loads(line) for line in feed), sport)
        results.extend(scored)
        audits[sport] = counts
        print(sport, dict(counts), len(scored))
    if not results:
        raise SystemExit("no eligible observations")
    for metric in ("point", "over"):
        rows = sorted([r for r in results if r["metric"] == metric], key=lambda r: (r["s"], r["view"], -r["n"]))
        if not rows:
            continue
        with (args.output / ("line-replay-" + metric + ".csv")).open(
            "w", encoding="utf-8-sig", newline=""
        ) as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    (args.output / "line-replay-audit.json").write_text(
        json.dumps(dict(protocol=lf.PROTOCOL, sources=audits, development_only=True), indent=2), encoding="utf8"
    )


if __name__ == "__main__":
    main()
