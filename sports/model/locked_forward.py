"""Locked forward evaluation of sm-2 against sm-1. No live funding authority."""
from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from datetime import datetime, timezone

from gradecore.projection_study import interval

from .audit_report import _finite, _prob, reliability_bands
from .prop_unlock import all_canonical_props

EXCLUDED_MARKETS = frozenset({("nfl", "pass_yds")})
MIN_ROWS, MIN_EVENTS = 300, 60
SCHEMA = "astra-forward-2"


class LeakError(ValueError):
    """A timestamp cannot prove that both forecasts were made in the forward window."""


def _ts(val, *, cutoff=False) -> float:
    try:
        if isinstance(val, (float, int)):
            if not _finite(val):
                raise ValueError
            return datetime.fromtimestamp(val, timezone.utc).timestamp()
        dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
        if not cutoff and dt.tzinfo is None:
            raise LeakError("forecast evidence requires an explicit time zone")
        return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()
    except (ValueError, OSError, OverflowError) as exc:
        raise LeakError("invalid or missing forward timestamp") from exc


def config_hash(config: dict) -> str:
    raw = json.dumps(config, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()[:16]


def _times(row, cutoff):
    # The flat row is a joint capture. Any separately recorded forecast time
    # also has to pass, even when the shared timestamp was earlier.
    times = [_ts(row.get("forecast_at"))]
    times.extend(_ts(row[k]) for k in ("sm1_forecast_at", "sm2_forecast_at", "captured_at") if k in row)
    start = _ts(row.get("start_at", row.get("start_utc")))
    locks = [start] + [_ts(row[k]) for k in ("start_utc", "lock_at", "lock_utc", "expires_at") if k in row]
    if min(times) <= cutoff or max(times) >= min(locks):
        raise LeakError("forecast outside (cutoff, earliest lock)")
    if "captured_at" in row and _ts(row["captured_at"]) < max(times):
        raise LeakError("forecast postdates capture")
    if row.get("outcome") in ("win", "loss") and not row.get("settled_at"):
        raise LeakError("missing settlement time")
    if "settled_at" in row and row["settled_at"] is not None and _ts(row["settled_at"]) < start:
        raise LeakError("settlement predates start")


def _identifier(value):
    return isinstance(value, str) and value.strip() == value and value.lower() not in ("", "unknown", "none", "null")


def _paired(r, digest):
    if (r.get("sm2_version") != "sm-2" or r.get("sm1_version") != "sm-1"
            or r.get("model_version", "sm-2") != "sm-2" or r.get("config_hash") != digest
            or r.get("sm2_config_hash", digest) != digest
            or r.get("scope") != "full_game" or r.get("variant") not in ("standard", "balanced", "main")
            or not all(_identifier(r.get(k)) for k in ("offer_id", "event_id", "player_id", "platform"))
            or r.get("side") not in ("over", "under") or r.get("outcome") not in ("win", "loss")
            or not _finite(r.get("line")) or not _finite(r.get("actual")) or r["actual"] == r["line"]):
        return False
    won = (r["actual"] > r["line"]) == (r["side"] == "over")
    if won != (r["outcome"] == "win"):
        return False
    for model in ("sm1", "sm2"):
        crps, p = r.get(model + "_crps"), r.get(model + "_p")
        if not _finite(crps) or crps < 0 or not _prob(p):
            return False
        if model + "_proj" in r and not _finite(r[model + "_proj"]):
            return False
    return True


def _score_model(rows, prefix):
    """All selected rows have paired CRPS and decided-side probabilities.
    Optional sharp scores report their own coverage and never affect approval.
    """
    crps, loss, mae, brier, rel = [], [], [], [], []
    for r in rows:
        c, p, proj = (r.get(prefix + "_" + k) for k in ("crps", "p", "proj"))
        if not (_finite(c) and c >= 0 and _prob(p)):
            continue
        crps.append(c)
        if _finite(proj):
            mae.append(abs(proj - r["actual"]))
        won = r["outcome"] == "win"
        loss.append(-math.log(p if won else 1 - p))
        brier.append((p - won) ** 2)
        rel.append({"outcome": r["outcome"], "stated_chance": p})
    bands = reliability_bands(rel, rounded=False)

    def mean(xs):
        return math.fsum(xs) / len(xs) if xs else None

    return {"n": len(crps), "crps": mean(crps), "brier": mean(brier), "log_loss": mean(loss),
            "mae": mean(mae), "max_cal_gap": max((b["gap"] for b in bands), default=None),
            "reliability_bands": bands}


def _scores(rows):
    events = [r["event_id"] for r in rows]
    deltas = []
    for r in rows:
        y = int(r["outcome"] == "win")
        deltas.append((r["sm2_p"] - y) ** 2 - (r["sm1_p"] - y) ** 2)
    return {"events": len(set(events)), "pairs": len(rows),
            "brier_delta": interval(deltas, events, reps=2000, seed=7),
            **{model: _score_model(rows, model) for model in ("sm1", "sm2", "sharp")}}


def run_locked_forward(rows, *, cutoff_utc: str, config: dict,
                       excluded=EXCLUDED_MARKETS, feature_ablations: dict | None = None) -> dict:
    """Score one paired pre-lock capture per offer, with exact versions and config.

    sm1_p and sm2_p are P(win | no push) for the same offered side. Pushes
    and pending rows supply no decided evidence. No pooling across books or
    payout variants within a market. A mixed cohort needs separate evaluations.
    """
    cut = _ts(cutoff_utc, cutoff=True)
    digest = config_hash(config)
    excluded = EXCLUDED_MARKETS.union(excluded)
    canonical = all_canonical_props()
    grouped, cohorts = defaultdict(list), {}
    seen, identities, errors, mixed = set(), set(), set(), set()
    for r in rows:
        sp, st = r.get("sport"), r.get("stat")
        if not (_identifier(sp) and _identifier(st)) or st not in canonical.get(sp, ()):
            errors.add("unmapped_market")
            continue
        if (sp, st) in excluded:
            continue
        _times(r, cut)
        if r.get("outcome") in (None, "pending", "void", "push"):
            continue
        key = f"{sp}:{st}"
        if not _paired(r, digest):
            errors.add(f"invalid_pair:{key}")
            continue
        cohort = {k: r[k] for k in ("sport", "stat", "platform", "variant", "scope")}
        if cohorts.setdefault(key, cohort) != cohort:
            mixed.add(key)
            errors.add(f"mixed_cohort:{key}")
            continue
        identity = (key, r["platform"], r["event_id"], r["player_id"])
        offer = (r["platform"], r["offer_id"])
        if offer in seen or identity in identities:
            errors.add(f"duplicate_offer:{key}")
            continue
        seen.add(offer)
        identities.add(identity)
        grouped[key].append(r)
    for key in mixed:
        grouped.pop(key, None)
    eligible = [r for batch in grouped.values() for r in batch]
    report = {
        "schema": SCHEMA, "cutoff_utc": cutoff_utc, "config_hash": digest,
        "model_version": config.get("version"), "baseline_version": "sm-1",
        "sample_size": len(eligible), "errors": sorted(errors),
        "excluded_markets": sorted(f"{s}:{m}" for s, m in excluded),
        "candidate_markets": sorted(grouped), "overall": _scores(eligible),
        "per_market": {key: {"cohort": cohorts[key], **_scores(batch)} for key, batch in grouped.items()},
        "feature_ablations": feature_ablations or {},
    }
    # Integrity check for persisted summaries. This is not an authorization token.
    report["report_hash"] = config_hash(report)
    return report


def _check(scores, name, gap_limit):
    reasons = []
    a, b = scores["sm2"], scores["sm1"]
    n, events = scores["pairs"], scores["events"]
    if (type(n) is not int or type(events) is not int or n < MIN_ROWS or not MIN_EVENTS <= events <= n
            or a["n"] != n or b["n"] != n):
        reasons.append(f"insufficient_pairs_or_events:{name}")
    for model in (a, b):
        if not all(_finite(model[k]) and model[k] >= 0 for k in ("crps", "brier", "log_loss", "max_cal_gap")):
            reasons.append(f"missing_metric:{name}")
            return reasons
        bands = model["reliability_bands"]
        if (sum(band["n"] for band in bands) != n or not all(_finite(band["gap"]) for band in bands)
                or max((band["gap"] for band in bands), default=None) != model["max_cal_gap"]):
            reasons.append(f"incomplete_calibration:{name}")
    if a["crps"] >= b["crps"]:
        reasons.append(f"crps_not_better:{name}")
    ci = scores["brier_delta"]["ci95"]
    if (a["brier"] >= b["brier"] or not ci or len(ci) != 2
            or not all(map(_finite, ci)) or not ci[0] <= ci[1] < 0):
        reasons.append(f"brier_not_better:{name}")
    if a["max_cal_gap"] > gap_limit:
        reasons.append(f"cal_gap_exceeded:{name}")
    return reasons


def promotion_decision(report: dict, *, max_cal_gap: float = 0.03, per_stat_crps_tol: float = 0.02) -> dict:
    """Research verdict only. Each exact market must improve on its own.

    The legacy per_stat_crps_tol parameter no longer permits a losing market.
    """
    reasons = []
    if not isinstance(report, dict):
        report = {}
    try:
        body = {k: v for k, v in report.items() if k != "report_hash"}
        markets = report["per_market"]
        if (report.get("schema") != SCHEMA or report.get("report_hash") != config_hash(body)
                or report["model_version"] != "sm-2" or report["baseline_version"] != "sm-1"
                or not _identifier(report["config_hash"]) or not _finite(max_cal_gap)
                or not 0 <= max_cal_gap <= 0.03 or not markets
                or sorted(markets) != report["candidate_markets"]
                or report["sample_size"] != report["overall"]["pairs"]
                or sum(m["pairs"] for m in markets.values()) != report["sample_size"]):
            reasons.append("invalid_forward_report")
        reasons.extend(report["errors"])
        reasons.extend(_check(report["overall"], "overall", max_cal_gap))
        for key, scores in markets.items():
            cohort = scores["cohort"]
            if (key != f"{cohort['sport']}:{cohort['stat']}" or cohort["scope"] != "full_game"
                    or key in report["excluded_markets"]):
                reasons.append(f"invalid_cohort:{key}")
            reasons.extend(_check(scores, key, max_cal_gap))
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        reasons.append("malformed_forward_report")
    return {
        "promote": not reasons, "model_version": "sm-1" if reasons else "sm-2",
        "config_hash": report.get("config_hash"), "cutoff_utc": report.get("cutoff_utc"),
        "approved_markets": [] if reasons else sorted(markets),
        "approved_cohorts": [] if reasons else [dict(m["cohort"]) for m in markets.values()],
        "reasons": reasons,
    }
