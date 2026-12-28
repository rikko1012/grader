"""T2.1 + T2.2: Strict cutoff-enforcing locked forward test harness and promotion gate for sm-2."""
from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from datetime import datetime, timezone

from .audit_report import reliability_bands

EXCLUDED_MARKETS = frozenset({("nfl", "pass_yds")})


class LeakError(ValueError):
    """Raised when a forecast generated on or before the locked cutoff enters the forward test."""


def _ts(val) -> float:
    if isinstance(val, (int, float)):
        return float(val)
    dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()


def config_hash(config: dict) -> str:
    raw = json.dumps(config, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _score_model(rows, key_prefix: str) -> dict:
    """Compute CRPS, log-loss, MAE, and max 10-pt calibration gap for one model prefix (sm2, sm1, sharp)."""
    crps_v, ll_v, mae_v, rel_rows = [], [], [], []
    for r in rows:
        if r.get("outcome") not in ("win", "loss", "push"):
            continue
        c = r.get(f"{key_prefix}_crps")
        if isinstance(c, (int, float)):
            crps_v.append(float(c))
        proj = r.get(f"{key_prefix}_proj")
        act = r.get("actual")
        if isinstance(proj, (int, float)) and isinstance(act, (int, float)):
            mae_v.append(abs(float(proj) - float(act)))
        p = r.get(f"{key_prefix}_p")
        if r.get("outcome") in ("win", "loss") and isinstance(p, (int, float)) and 0.0 < p < 1.0:
            y = 1.0 if r["outcome"] == "win" else 0.0
            pp = max(1e-6, min(1.0 - 1e-6, float(p)))
            ll_v.append(-(y * math.log(pp) + (1.0 - y) * math.log(1.0 - pp)))
            rel_rows.append({"outcome": r["outcome"], "stated_chance": float(p)})
    bands = reliability_bands(rel_rows)
    return {
        "n": len(rows),
        "crps": round(sum(crps_v) / len(crps_v), 5) if crps_v else None,
        "log_loss": round(sum(ll_v) / len(ll_v), 5) if ll_v else None,
        "mae": round(sum(mae_v) / len(mae_v), 4) if mae_v else None,
        "max_cal_gap": round(max((b["gap"] for b in bands), default=0.0), 4),
        "reliability_bands": bands,
    }


def run_locked_forward(rows, *, cutoff_utc: str, config: dict,
                       excluded=EXCLUDED_MARKETS, feature_ablations: dict | None = None) -> dict:
    """Score untouched forward rows strictly AFTER cutoff_utc. Refuses any row at or before cutoff."""
    cut_ts = _ts(cutoff_utc)
    eligible = []
    excluded_seen = set()
    for r in rows:
        ft = _ts(r["forecast_at"])
        if ft <= cut_ts:
            raise LeakError(f"Leak detected: forecast_at={r['forecast_at']} <= cutoff={cutoff_utc}")
        mk = (str(r.get("sport") or "").lower(), str(r.get("stat") or "").lower())
        if mk in excluded:
            excluded_seen.add(f"{mk[0]}:{mk[1]}")
            continue
        eligible.append(r)

    by_market = defaultdict(list)
    for r in eligible:
        by_market[(str(r["sport"]).lower(), str(r["stat"]).lower())].append(r)

    per_market = {}
    for (sp, st), mrows in sorted(by_market.items()):
        per_market[f"{sp}:{st}"] = {
            "sm2": _score_model(mrows, "sm2"),
            "sm1": _score_model(mrows, "sm1"),
            "sharp": _score_model(mrows, "sharp"),
        }

    return {
        "cutoff_utc": cutoff_utc,
        "config_hash": config_hash(config),
        "sample_size": len(eligible),
        "excluded_markets": sorted(excluded_seen | {f"{s}:{m}" for s, m in excluded}),
        "candidate_markets": sorted(per_market.keys()),
        "overall": {
            "sm2": _score_model(eligible, "sm2"),
            "sm1": _score_model(eligible, "sm1"),
            "sharp": _score_model(eligible, "sharp"),
        },
        "per_market": per_market,
        "feature_ablations": feature_ablations or {},
    }


def promotion_decision(report: dict, *, max_cal_gap: float = 0.03, per_stat_crps_tol: float = 0.02) -> dict:
    """T2.2 promotion gate: all criteria must hold on the locked forward window."""
    reasons = []
    ov = report.get("overall") or {}
    sm2, sm1 = ov.get("sm2") or {}, ov.get("sm1") or {}
    if report.get("sample_size", 0) <= 0:
        reasons.append("no_forward_samples")
    if sm2.get("crps") is None or sm1.get("crps") is None or sm2["crps"] >= sm1["crps"]:
        reasons.append(f"crps_not_better (sm2={sm2.get('crps')} vs sm1={sm1.get('crps')})")
    if sm2.get("max_cal_gap") is None or sm2["max_cal_gap"] > max_cal_gap:
        reasons.append(f"cal_gap_exceeded ({sm2.get('max_cal_gap')} > {max_cal_gap})")
    for mk, scores in (report.get("per_market") or {}).items():
        c2, c1 = (scores.get("sm2") or {}).get("crps"), (scores.get("sm1") or {}).get("crps")
        if c2 is not None and c1 is not None and (c2 - c1) > per_stat_crps_tol:
            reasons.append(f"market_regression:{mk} (+{c2 - c1:.4f} > {per_stat_crps_tol})")
    return {
        "promote": len(reasons) == 0,
        "model_version": "sm-2" if len(reasons) == 0 else "sm-1",
        "config_hash": report.get("config_hash"),
        "cutoff_utc": report.get("cutoff_utc"),
        "reasons": reasons,
    }
