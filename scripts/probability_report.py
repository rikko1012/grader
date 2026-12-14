"""Matched forecast diagnostics on sealed, verified, standard production pairs.

Used only by the private export reader. Scores are for raw forecasts, never
receipts of a shown price, and cannot authorize letters, stakes or deployment.
"""

from __future__ import annotations

from collections import Counter, defaultdict
import math

from forecast_feedback import opportunity as op, tail_probability as tail
from gradecore.projection_study import interval


def _mean(series):
    return math.fsum(series) / len(series) if series else None


def _samples(values):
    """Each tuple contains the forecast and outcome for the chosen side."""
    if not values:
        return {"n": 0, "events": 0, "expected": None, "hit": None, "gap": None}
    expected = _mean([p for p, y, e in values])
    hit = _mean([y for p, y, e in values])
    return dict(
        n=len(values), events=len({e for p, y, e in values}), expected=expected, hit=hit, gap=expected - hit
    )


def _summary(pairs, index):
    probabilities, decisions, events, brier, log_loss, full = [], [], [], [], [], []
    reliability, high = defaultdict(list), defaultdict(list)
    for event, outcome, base, test in pairs:
        p, tie = (base, test)[index]
        over = int(outcome > 0)
        full.append(
            ((1 - tie) * p - over) ** 2
            + ((1 - tie) * (1 - p) - int(outcome < 0)) ** 2
            + (tie - int(outcome == 0)) ** 2
        )
        if outcome == 0:
            continue
        brier.append((p - over) ** 2)
        log_loss.append(-math.log(max(1e-15, p if over else 1 - p)))
        events.append(event)
        probabilities.append((p, over, event))
        if p == 0.5:
            continue
        side = "over" if p > 0.5 else "under"
        picked = (max(p, 1 - p), over if p > 0.5 else 1 - over, event)
        decisions.append(picked)
        band = min(9, int(picked[0] * 10))
        reliability[side + "_" + str(10 * band)].append(picked)
        if picked[0] >= 0.85:
            high[side].append(picked)
    bins = {key: _samples(values) for key, values in sorted(reliability.items())}
    out = dict(
        n=len(events),
        events=len(set(events)),
        brier=_mean(brier),
        log_loss=_mean(log_loss),
        brier_with_push=_mean(full),
        predicted_over=_samples(probabilities),
        at_half=len(events) - len(decisions),
        chosen=_samples(decisions),
        above_85={s: _samples(high[s]) for s in ("over", "under")},
        by_side_decile=bins,
        weighted_calibration_error=(
            math.fsum(r["n"] * abs(r["gap"]) for r in bins.values()) / len(decisions) if decisions else None
        ),
    )
    return out, dict(brier=brier, log_loss=log_loss, brier_with_push=full), events


def _score(pairs):
    control, loss0, events = _summary(pairs, 0)
    candidate, loss1, _ = _summary(pairs, 1)
    all_events = [e for e, _, _, _ in pairs]
    delta = {
        k: interval(
            [y - x for x, y in zip(loss0[k], loss1[k])],
            all_events if k == "brier_with_push" else events,
            reps=2000,
            seed=1214,
        )
        for k in loss0
    }
    return dict(
        played=len(pairs),
        events=len(set(all_events)),
        pushes=len(pairs) - len(events),
        changed=sum(b != q for _, _, b, q in pairs),
        baseline=control,
        candidate=candidate,
        candidate_minus_baseline=delta,
    )


def _read(row, key, uncapped=False):
    p = row.get(("uncapped_" if uncapped else "raw_") + key + "_over")
    tie = row.get("raw_" + key + "_push")
    if p is None or tie is None:
        return None
    if (
        not op.number(p)
        or not op.number(tie)
        or not 0 <= p <= 1
        or not 0 <= tie < 1
        or (not float(row["line"]).is_integer() and tie != 0)
    ):
        raise ValueError("invalid conditional or push mass")
    return p, tie


def _slice(row):
    # A quote need not contain a numeric payout. Never interpret an absent
    # payout as even odds or aggregate across different offered multipliers.
    sides = (row.get("quote") or {}).get("sides") or []
    multipliers = sorted((x["side"], str(x.get("multiplier"))) for x in sides if x.get("offered"))
    return row["variant"], tuple(multipliers), row.get("tail_method") or "native"


def _group(entries):
    excluded, missing = Counter(), Counter()
    pairs, uncapped = [], []
    observed = changed = 0
    for row, result in entries:
        cs2kills = row["sport"] == "cs2" and row["stat"] == "kills"
        if row.get("tail_protocol") is not None:
            if (
                row["tail_protocol"] != tail.PROTOCOL
                or op.ts(row["baseline_at"]) < op.ts(tail.REGISTERED)
                or row["sport"] not in op.SPORTS
                or not row.get("tail_method")
            ):
                raise ValueError("unknown probability protocol")
        elif row["sport"] not in ("nba", "nfl"):
            excluded["no_probability_study"] += 1
            continue
        base, test = _read(row, "baseline"), _read(row, "candidate")
        if base is None:
            excluded[row.get("tail_missing") or "missing_control"] += 1
            continue
        if test and (row["candidate"] is None or row.get("missing") or row.get("tail_missing")):
            raise ValueError("chance on abstention")
        observed += 1
        if test is None:
            missing[row.get("missing") or row.get("tail_missing") or "point_only"] += 1
        if test and base != test:
            changed += 1
        if cs2kills:
            cbase, ctest = _read(row, "baseline", True), _read(row, "candidate", True)
            if (
                not cbase
                or tail._cap(cbase[0]) != base[0]
                or bool(test) != bool(ctest)
                or (ctest and tail._cap(ctest[0]) != test[0])
            ):
                raise ValueError("inconsistent kills cap")
        if not result:
            excluded["pending"] += 1
        elif result.get("verified") is not True:
            excluded["unconfirmed_time"] += 1
        elif result["status"] == "void":
            excluded["void"] += 1
        elif result["status"] == "played":
            outcome = result["actual"] - row["line"]
            pairs.append((row["event"], outcome, base, test or base))
            if cs2kills:
                uncapped.append((row["event"], outcome, cbase, ctest or cbase))
        else:
            raise ValueError("unknown result status")
    report = dict(
        offers=len(entries),
        baseline_captured=observed,
        candidate_captured=observed - sum(missing.values()),
        changed_prestart=changed,
        missing=dict(missing),
        excluded=dict(excluded),
        paired=_score(pairs),
    )
    if uncapped:
        # The same underlying estimates are used on the exact same set of events.
        report.update(
            uncapped_diagnostic=_score(uncapped),
            cap_effect_on_baseline=_score([(e, y, b, un[2]) for (e, y, b, t), un in zip(pairs, uncapped)]),
        )
    return report


def paired(entries):
    """Entries come from opportunity_report after identity, time and batch validation."""
    split = defaultdict(list)
    key = None
    for row, outcome in entries:
        here = tuple(row[k] for k in op.GROUP)
        if key is not None and key != here:
            raise ValueError("mixed probability cohorts")
        key = here
        if (
            row.get("variant") not in {"standard", "balanced"}
            or row.get("promotional")
            or str(row["version"]).startswith("research:")
            or row.get("environment") != "production"
            or sorted(row.get("sides_offered", ())) != ["over", "under"]
        ):
            raise ValueError("expected two-sided production offer")
        split[_slice(row)].append((row, outcome))
    return [
        dict(
            variant=variant,
            multipliers=dict(prices),
            method=method,
            raw_only=True,
            automatic_release=False,
            **_group(rows),
        )
        for (variant, prices, method), rows in sorted(split.items())
    ]
