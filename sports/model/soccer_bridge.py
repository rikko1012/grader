"""T3.1: Flag-gated integration bridge for sports/projection_candidates/soccer.py (`soccer.fit`).

Flag: SPORTS_SOCCER_FIT (default OFF).
Ground rules:
- Strictly rejects post-kickoff data or actual match minutes as input features (raises LeakError).
- Models participation probability (`participation_p`) separately from conditional count distribution;
  a low minute estimate is never converted into a DNP rule.
- Exposes `autobuild_eligible` gated on `participation_p >= participation_gate`.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

from sports.projection_candidates import soccer as soccer_cand

MODEL_VERSION = "soccer.fit"
FORBIDDEN_FEATURE_KEYS = frozenset({"actual_minutes", "minutes_played", "actual", "result", "post_match_minutes"})
DEFAULT_PARTICIPATION_GATE = 0.70


class LeakError(ValueError):
    """Raised when post-kickoff data or actual match minutes are passed to soccer.fit projection."""


def enabled(env=None) -> bool:
    env = os.environ if env is None else env
    return (env.get("SPORTS_SOCCER_FIT") or "").strip().lower() in ("1", "true", "on", "yes")


def _ts(val) -> float:
    dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()


def validate_pregame_features(features: dict, *, known_at: str, forecast_at: str, start_at: str) -> None:
    bad = set(features) & FORBIDDEN_FEATURE_KEYS
    if bad:
        raise LeakError(f"Post-event feature(s) forbidden: {sorted(bad)}")
    if not (_ts(known_at) <= _ts(forecast_at) < _ts(start_at)):
        raise LeakError(f"Timestamp leak: known_at={known_at}, forecast_at={forecast_at}, start_at={start_at}")


def estimate_participation(*, confirmed_starter: bool | None, prior_start_rate: float | None) -> float:
    """Separate participation probability from expected minutes (low minutes != DNP)."""
    if confirmed_starter is True:
        return 0.96
    if confirmed_starter is False:
        base = float(prior_start_rate) if isinstance(prior_start_rate, (int, float)) else 0.45
        return round(max(0.15, min(0.75, 0.35 + 0.4 * base)), 4)
    if isinstance(prior_start_rate, (int, float)):
        return round(max(0.20, min(0.92, float(prior_start_rate))), 4)
    return 0.65


def project_offer(artifact: dict, features: dict, line: float, *,
                  known_at: str, forecast_at: str, start_at: str,
                  confirmed_starter: bool | None = None,
                  prior_start_rate: float | None = None,
                  participation_gate: float = DEFAULT_PARTICIPATION_GATE,
                  draws: int = 4000, seed: int = 7) -> dict:
    """Run soccer.fit candidate projection with strict leak checks and separate participation output."""
    validate_pregame_features(features, known_at=known_at, forecast_at=forecast_at, start_at=start_at)
    res = soccer_cand.project(artifact, features, known_at=known_at, forecast_at=forecast_at,
                              start_at=start_at, draws=draws, seed=seed)
    samples = res["samples"]
    p_over = float((samples > line).mean())
    p_under = float((samples < line).mean())
    p_push = float((samples == line).mean())
    part_p = estimate_participation(confirmed_starter=confirmed_starter, prior_start_rate=prior_start_rate)
    return {
        "model_version": MODEL_VERSION,
        "artifact_sha256": res["artifact_sha256"],
        "projection": round(res["projection"], 4),
        "expected_minutes": round(res["expected_minutes"], 2),
        "p_over": round(p_over, 6),
        "p_under": round(p_under, 6),
        "p_push": round(p_push, 6),
        "participation_p": part_p,
        "autobuild_eligible": part_p >= participation_gate,
        "basis": res["basis"],
    }
