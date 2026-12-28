"""T3.1: Flag-gated integration bridge for sports/projection_candidates/soccer.py (`soccer.fit`).

Flag: SPORTS_SOCCER_FIT (default OFF).
Ground rules:
- Strictly rejects post-kickoff data or actual match minutes as input features (raises LeakError).
- Models participation probability (`participation_p`) separately from conditional count distribution;
  a low minute estimate is never converted into a DNP rule.
- The participation gate alone cannot approve a candidate for funding.
"""
from __future__ import annotations

import math
import os
from datetime import datetime

MODEL_VERSION = "soccer.fit"
FORBIDDEN_FEATURE_KEYS = frozenset({"actual_minutes", "minutes_played", "actual", "result", "post_match_minutes", "minutes", "outcome", "final_score", "played_minutes"})
DEFAULT_PARTICIPATION_GATE = 0.70


class LeakError(ValueError):
    """Raised when post-kickoff data or actual match minutes are passed to soccer.fit projection."""


def enabled(env=None) -> bool:
    env = os.environ if env is None else env
    return (env.get("SPORTS_SOCCER_FIT") or "").strip().lower() in ("1", "true", "on", "yes")


def _ts(val) -> float:
    try:
        dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
    except ValueError as exc:
        raise LeakError("invalid observation time") from exc
    if not dt.tzinfo:
        raise LeakError("observation timezone required")
    return dt.timestamp()


def validate_pregame_features(features: dict, *, known_at: str, forecast_at: str, start_at: str) -> None:
    if not isinstance(features, dict):
        raise ValueError("pregame features required")
    bad = {str(k).strip().lower() for k in features} & FORBIDDEN_FEATURE_KEYS
    if bad:
        raise LeakError(f"Post-event feature(s) forbidden: {sorted(bad)}")
    if not (_ts(known_at) <= _ts(forecast_at) < _ts(start_at)):
        raise LeakError(f"Timestamp leak: known_at={known_at}, forecast_at={forecast_at}, start_at={start_at}")


def estimate_participation(*, confirmed_starter: bool | None, prior_start_rate: float | None) -> float:
    """Separate participation probability from expected minutes (low minutes != DNP)."""
    if confirmed_starter is not None and type(confirmed_starter) is not bool:
        raise ValueError("explicit boolean or unknown starter required")
    if prior_start_rate is not None and not _probability(prior_start_rate):
        raise ValueError("invalid start rate")
    if confirmed_starter is True:
        return 0.96
    if confirmed_starter is False:
        base = float(prior_start_rate) if isinstance(prior_start_rate, (int, float)) else 0.45
        return round(max(0.15, min(0.75, 0.35 + 0.4 * base)), 4)
    if isinstance(prior_start_rate, (int, float)):
        return round(max(0.20, min(0.92, float(prior_start_rate))), 4)
    return 0.65


def _probability(value):
    return type(value) in (int, float) and 0 <= value <= 1


def participation(*, confirmed_starter, prior_start_rate=None, participation_gate=DEFAULT_PARTICIPATION_GATE):
    if not _probability(participation_gate) or not participation_gate:
        raise ValueError("invalid participation gate")
    if confirmed_starter is None and prior_start_rate is None:
        return dict(participation_p=None, participation_eligible=False, stake_allowed=False, autobuild_eligible=False)
    p = estimate_participation(confirmed_starter=confirmed_starter, prior_start_rate=prior_start_rate)
    return dict(participation_p=p, participation_eligible=p >= participation_gate,
                stake_allowed=False, autobuild_eligible=False)


def project_samples(artifact, features, *, known_at, forecast_at, start_at,
                    confirmed_starter, market, period, draws, seed, prior_start_rate=None,
                    participation_gate=DEFAULT_PARTICIPATION_GATE):
    """Require the artifact for this exact market and period. Preserve unrounded samples."""
    from sports.projection_candidates import soccer as soccer_cand
    validate_pregame_features(features, known_at=known_at, forecast_at=forecast_at, start_at=start_at)
    if (not market or not period or artifact.get("market") != market or artifact.get("period") != period
            or artifact.get("version") != "soccer-exposure-candidate-1"):
        raise ValueError("candidate market or period mismatch")
    if "starter" in features and (type(features["starter"]) is not int or features["starter"] not in (0, 1)
                                  or confirmed_starter is not None and features["starter"] != confirmed_starter):
        raise ValueError("invalid or inconsistent starter")
    eligibility = participation(confirmed_starter=confirmed_starter, prior_start_rate=prior_start_rate,
                                participation_gate=participation_gate)
    result = soccer_cand.project(artifact, features, known_at=known_at, forecast_at=forecast_at,
                                 start_at=start_at, draws=draws, seed=seed)
    return dict(result, **eligibility)


def project_offer(artifact: dict, features: dict, line: float, *,
                  known_at: str, forecast_at: str, start_at: str,
                  confirmed_starter: bool | None = None,
                  prior_start_rate: float | None = None,
                  participation_gate: float = DEFAULT_PARTICIPATION_GATE,
                  draws: int = 4000, seed: int = 7, market=None, period=None) -> dict:
    """Run soccer.fit candidate projection with strict leak checks and separate participation output."""
    if type(line) not in (int, float) or not 0 <= line <= 2**53 or not math.isfinite(line):
        raise ValueError("finite nonnegative line required")
    res = project_samples(artifact, features, known_at=known_at, forecast_at=forecast_at, start_at=start_at,
                          market=artifact["market"] if market is None else market,
                          period=artifact["period"] if period is None else period, draws=draws, seed=seed,
                          confirmed_starter=confirmed_starter, prior_start_rate=prior_start_rate,
                          participation_gate=participation_gate)
    samples = res["samples"]
    p_over = float((samples > line).mean())
    p_under = float((samples < line).mean())
    p_push = float((samples == line).mean())
    return {
        "model_version": MODEL_VERSION,
        "artifact_sha256": res["artifact_sha256"],
        "projection": round(res["projection"], 4),
        "expected_minutes": round(res["expected_minutes"], 2),
        "p_over": round(p_over, 6),
        "p_under": round(p_under, 6),
        "p_push": round(p_push, 6),
        "participation_p": res["participation_p"],
        "participation_eligible": res["participation_eligible"],
        "stake_allowed": False,
        "autobuild_eligible": False,
        "basis": res["basis"],
    }
