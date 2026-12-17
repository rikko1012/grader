"""Private rate & opportunity trial for standard full-game expansion offers.

Reads no member state. Model weights and inputs are frozen before issue.
The release path for letters, stakes and slips does not consume this journal.
"""

import hashlib
import json
import math
import os
import sys
import time
from functools import lru_cache
from pathlib import Path

from forecast_feedback import opportunity as op
from forecast_feedback import tail_probability as tail

from . import deployment_model, forecast, workload
from . import history_features_1217 as features

WEIGHTS = Path(__file__).with_suffix(".json")
EXPECTED = "fe6b6ec88e02569dbe6e963305d96266b082d08c5eea953cb7ac404205098993"
REGISTERED = "2026-12-17T15:20:00Z"
VERSION = op.version(
    "rate-shape-1",
    __file__,
    WEIGHTS,
    features.__file__,
    forecast.__file__,
    workload.__file__,
    deployment_model.__file__,
    op.__file__,
    tail.__file__,
)


def _read(raw):
    if hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest() != EXPECTED:
        raise ValueError("rate-shape weights changed")
    p = json.loads(raw)
    if p.get("source") != "rate-shape-1217" or set(p.get("weights", {})) != set(features.SPECS):
        raise ValueError("invalid sports")
    if not op.ts(p["generated_after"]) <= op.ts(p["frozen_at"]) < op.ts(REGISTERED):
        raise ValueError("rate-shape clock")
    for sport, weights in p["weights"].items():
        h = p["training"][sport]
        if not op.ts(h["end"]) <= op.ts(h["observed_before"]) <= op.ts(h["snapshot"]) <= op.ts(
            p["frozen_at"]
        ) or set(weights) != set(features.SPECS[sport]):
            raise ValueError("invalid evidence")
        for fitted in weights.values():
            vectors = [fitted[k] for k in ("lo", "hi", "b", "centers")]
            if (
                len(set(map(len, vectors))) != 1
                or not fitted["b"]
                or fitted["events"] < 30
                or fitted["n"] < 100
                or not math.isfinite(fitted["base"])
                or not all(math.isfinite(v) for a in vectors for v in a)
            ):
                raise ValueError("invalid fit")
    return p


@lru_cache(maxsize=1)
def artifact():
    return _read(WEIGHTS.read_bytes())


def eligible(sp, market):
    return (
        market in features.SPECS.get(sp, ()) and os.environ.get("SCOUT_RATE_SHAPE_" + sp.upper(), "1") == "1"
    )


def candidate(f, observations):
    sp = f["sport"]
    market = f["market"]
    if not eligible(sp, market) or f["period"] != "full_game":
        return op.skip("outside_scope")
    at = op.ts(f["forecast_at"])
    if at < op.ts(REGISTERED):
        return op.skip("prior_to_registration")
    recent = [r for r in workload._usable(f, observations, None) if 86400 <= at - r["start"] < 400 * 86400][
        :40
    ]
    if len(recent) < 5:
        return op.skip("thin_history", games=len(recent))
    if (
        sp in ("nhl", "mlb")
        and str(recent[0]["team"]).isdigit()
        and str(recent[0]["team"]) != str(f["identity"]["team_id"])
    ):
        return op.skip("unmatched_team")
    base = []
    for g in recent:
        row = {"context": g["c"], "team": g["team"], "stats": g["s"]}
        base.append((row, g["y"], g["e"], features.start_role(sp, market, row)))
    condition = sp == "mlb" or (sp == "nhl" and market == "saves")
    if condition and sum(x[3] is True for x in base) < 3:
        return op.skip("start_not_supported")
    fit = artifact()["weights"][sp][market]
    value = features.estimate(features.design(sp, market, base), fit)
    if value is None or value <= 0 or not math.isfinite(value):
        return op.skip("no_positive_projection")
    return op.estimate(
        value,
        games=len(base),
        cutoff=op.iso(at - 86400),
        # Feed order is not evidence. A later, excluded game can move every index.
        history=op.digest([{k: v for k, v in row.items() if k != "i"} for row in recent]),
        condition="if_starting" if condition else "participation",
        observations=fit["n"],
        training_events=fit["events"],
        fit=EXPECTED[:16],
    )


def prediction(f, observations, title=None):
    if (
        not eligible(f["sport"], f["market"])
        or f["period"] != "full_game"
        or op.ts(f["forecast_at"]) < op.ts(REGISTERED)
    ):
        return None
    # Reuse the existing strict stamp checks, independent of the result of its model.
    # Its estimate or tail is never copied. This new row carries its own immutable identity.
    if deployment_model.prediction(f, observations, title) is None:
        return None
    q = f["quote"]
    i = f["identity"]
    at = f["forecast_at"]
    if (q.get("start") and op.ts(q["start"]) <= op.ts(at)) or op.ts(i["source_start"]) <= op.ts(at):
        return None
    ref = workload.reference(f)
    row = op.prediction(
        sport=f["sport"],
        platform=f["platform"],
        event=f["event_id"],
        player=f["player_id"],
        stat=f["market"],
        period=f["period"],
        line=f["line"],
        offer=f["offer_id"],
        revision=f["quote_hash"],
        base=f["projection"],
        model=f["version"] + "@" + f["artifact_sha256"],
        variant=VERSION,
        start=min(f["start_at"], i["source_start"], q.get("start") or f["start_at"], key=op.ts),
        baseline_at=at,
        known=at,
        ref=ref,
        locator={"identity": ref, "inputs": f["inputs_hash"]},
        result=candidate(f, observations),
        quote=(q["variant"], q["sides"], f["quote_known_at"]),
    )
    row["quote_until"] = op.iso(op.ts(f["quote_known_at"]) + forecast.QUOTE_FRESH_S)
    return tail.attach(
        row,
        tail.triple(f.get("outcome_probs") or {}, ""),
        "pmf_rate_shape",
        lambda: tail.count_shift(f, row["candidate"]),
    )


def capture(root, *, budget, clock):
    if budget <= 0 or os.environ.get("SCOUT_RATE_SHAPE", "1") != "1" or not op.on():
        return {}
    from . import workload_recovery

    return workload_recovery._capture(
        Path(root), time.monotonic() + min(0.7, budget), clock, deployment=sys.modules[__name__]
    )
