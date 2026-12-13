"""PG-04 dated paired sports replay. A private evidence bundle in, diagnostics out.

No writes to a model, ledger or server. Input JSONL[.gz] has one complete page per line,
newest to oldest. The final cursor may be nonzero for a bounded development sample.
"""

from collections import Counter
from dataclasses import asdict
import argparse
import gzip
import hashlib
import json
import math
from pathlib import Path

from gradecore.market_input import instant, reference
from gradecore.market_snapshot import finite, present
from gradecore.paired_trials import Cohort, Offer, Outcome, replay, VERSION

SCHEMA = "pg-paired-inputs-1"
HORIZON = 1800


def _sides(d):
    values = [r.get("side") for r in d.get("sides") or [] if r.get("offered") is True]
    if not values or set(values) - {"over", "under"} or len(set(values)) != len(values):
        raise ValueError("ambiguous_availability")
    return tuple(sorted(values))


def _mass(z):
    a, b, c = (z.get(k) for k in ("p_over", "p_under", "p_push"))
    if (
        not all(finite(x) and 0 <= x <= 1 for x in (a, b, c))
        or abs(math.fsum((a, b, c)) - 1) > 1e-6
        or not a + b
    ):
        raise ValueError("invalid_mass")
    return a / (a + b)


def parse(z):
    if z.get("reason"):
        raise ValueError(z["reason"])
    if z.get("model_version") != "sm-1" or z.get("superseded") != 0:
        raise ValueError("invalid_source")
    q = z.get("offer") or {}
    allowed = _sides(q)
    if sorted(allowed) != sorted(z.get("sides_available") or ()):
        raise ValueError("side_conflict")
    if not all(
        present(z.get(k))
        for k in (
            "forecast_id",
            "revision",
            "artifact_version",
            "model_version",
            "player_id",
            "event_id",
            "stat",
            "scope",
            "settlement_id",
        )
    ):
        raise ValueError("missing_identity")
    if not all(
        z.get(k) == q.get(k) for k in ("league", "player_id", "event_id", "stat", "scope", "platform", "line")
    ):
        raise ValueError("offer_mismatch")
    at = instant(z["forecast_at"])
    start = instant(z.get("start"))
    if not at or not start:
        raise ValueError("no_verified_clock")
    if q.get("listed_time_kind") == "start":
        listed = instant(q.get("listed_start_utc"))
        if not listed:
            raise ValueError("ambiguous_start")
        start = min(start, listed)
    if at > start - HORIZON:
        raise ValueError("late")
    ref = reference(q, (z.get("market") or {}).get("sources", []), at, start)
    variant = q["variant"]
    control = _mass(z)
    population = "paired-2way" if len(allowed) == 2 else "only-" + allowed[0]
    cohort = Cohort(
        z["league"],
        z["stat"],
        z["scope"],
        z["platform"],
        variant,
        z["model_version"],
        z["artifact_version"],
        "saved/" + str(z.get("calibration_version") or "unknown"),
        "preboard_no_push",
        q["rule_version"],
        population,
    )
    # Raw probabilities are the statistical track only for the explicit independent route.
    independent = "statistical_only" in (z.get("reason_codes") or ())
    o = Offer(
        cohort,
        z["forecast_id"],
        z["event_id"],
        z["player_id"],
        z["line"],
        start,
        at,
        instant(q["known_at"]),
        control,
        control if independent else None,
        None,
        ref,
    )
    return o


def _outcome(o, z):
    value = z.get("value")
    if z.get("status") == "void" or z.get("outcome") == "void":
        return None, "void"
    if not finite(value):
        return None, "missing_actual"
    label = "over" if value > o.line else "under" if value < o.line else "push"
    if label != z.get("outcome"):
        return None, "disputed"
    known = instant(z.get("settled_at"))
    if not known or known <= o.start:
        return None, "invalid_known"
    return Outcome(o, value, known), label


def select(rows, exact=False):
    tally = Counter()
    selected = {}
    ambiguous = set()
    for z in rows:
        tally["input"] += 1
        try:
            o = parse(z)
        except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError) as e:
            why = str(e) if isinstance(e, ValueError) else "invalid_record"
            tally[why] += 1
            continue
        c = o.cohort
        k = (c.sport, o.event, o.player, c.stat, c.scope, c.platform, c.variant, c.population)
        if exact or c.variant not in ("balanced", "standard", "main"):
            k += (o.line,)
        if k in selected:
            tally["repeated"] += 1
            old, _ = selected[k]
            if o.at < old.at:
                continue
            if o.at == old.at:
                if old != o or selected[k][1] != z:
                    ambiguous.add(k)
                continue
        selected[k] = o, z
        ambiguous.discard(k)
    picked = {o.token: (o, z) for k, (o, z) in selected.items() if k not in ambiguous}
    tally.update({"ambiguous": len(ambiguous), "selected": len(picked)})
    if len(picked) + len(ambiguous) != len(selected):
        raise ValueError("conflicting_forecast_key")
    return picked, tally


def shown(z, o):
    # The reconstructed side is not a claim that a member opened the prop.
    d = z.get("display_evidence") or {}
    when = instant(d.get("shown_at"))
    if not when or not o.at <= when <= o.start - HORIZON:
        return None
    try:
        return _mass(d)
    except ValueError:
        return None


def evaluate(rows, exact=False):
    picked, tally = select(rows, exact)
    outcomes = {}
    for token, (o, z) in picked.items():
        result, kind = _outcome(o, z)
        tally["result_" + kind] += 1
        if result:
            outcomes[token] = result

    def predicted():
        for o, v in replay([o for o, z in picked.values()], outcomes.values()):
            z = picked[o.token][1]
            c = o.cohort
            rec = outcomes.get(o.token)
            yield dict(
                cohort=asdict(c),
                key=o.key,
                event=o.event,
                player=o.player,
                at=o.at,
                start=o.start,
                observed=o.known,
                line=o.line,
                revision=z["revision"],
                projection=z.get("projection_mean"),
                allowed=_sides(z["offer"]),
                control=o.control,
                display_evidence=shown(z, o),
                board_fit=(z.get("display_evidence") or {}).get("cal_version"),
                stored_side=z.get("side"),
                models={k: asdict(m) for k, m in v.items()},
                market=asdict(o.market),
                actual=rec.actual if rec else None,
                settled=rec.known if rec else None,
                evidence=z["settlement_id"],
                entry_roi=None,
            )

    return tally, predicted()


def _pages(f):
    prior = None
    seq = None
    league = None
    for raw in f:
        doc = json.loads(raw)
        if doc.get("schema") != SCHEMA or doc.get("band") != "all":
            raise ValueError("incomplete source or filtered prior")
        if league is None:
            league = doc["league"]
        elif league != doc["league"] or not prior or prior != doc.get("before"):
            raise ValueError("mismatched page group or broken cursor chain")
        for z in doc["rows"]:
            if z["league"] != league or seq and z["seq"] >= seq:
                raise ValueError("row sequence mismatch")
            seq = z["seq"]
            yield z
        prior = doc["next_before"]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("pages", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--exact", action="store_true")
    a = p.parse_args()
    opener = gzip.open if a.pages.suffix == ".gz" else open
    with opener(a.pages, "rt", encoding="utf-8") as f:
        tally, results = evaluate(_pages(f), a.exact)
    with gzip.open(a.output, "xt", encoding="utf-8") as f:
        for doc in results:
            f.write(json.dumps(doc, allow_nan=False) + "\n")
    with a.pages.open("rb") as f:
        h = hashlib.sha256()
        for b in iter(lambda: f.read(2**20), b""):
            h.update(b)
    print(
        json.dumps(
            dict(hash=h.hexdigest(), model=VERSION, counts=tally, eligible_for_release=False), sort_keys=True
        )
    )


if __name__ == "__main__":
    main()
