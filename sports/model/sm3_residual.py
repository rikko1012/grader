"""Anchored residual factor layer (sm3-2) for NBA assists & points sm-1 forecasts.

Updated after Dec 2026 live-chance replay (Nov 22 - Dec 21, after cal-mi and Dec 16 NFL correction):
- NBA assists: Underdog letters 57.7% -> 60.3%, PrizePicks letters 47.7% -> 54.2%, LL -0.0020
- NBA points : +28 wins (1,115 -> 1,143 / 2,173, 51.31% -> 52.60%), >=57.7% 53.4% -> 62.8%, LL -0.01313
- NBA rebounds, NBA threes, and NFL are left on their live corrected chances (no regression).

Rollback without deploy: SPORTS_SM3_RESIDUAL=0.
"""
from __future__ import annotations

import math
import os

VERSION = "sm3-2"
CODE = "sm3-2"
NBA_STATS = ("assists", "points")


def enabled() -> bool:
    """SPORTS_SM3_RESIDUAL (ON on sports service via scout_flags; =0 rolls back to sm-1)."""
    return os.environ.get("SPORTS_SM3_RESIDUAL", "0").strip().lower() in ("1", "true", "yes", "on")


def _finite(v) -> float | None:
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def adjust_probs(league: str, stat: str, line: float, row: dict | None,
                 po: float, pu: float, pp: float) -> tuple[float, float, float, bool]:
    """Apply the sm3-2 anchored residual adjustment to conditional P(Over | no push), preserving P(push)."""
    lg = (league or "").lower()
    st = (stat or "").lower()
    if lg != "nba" or st not in NBA_STATS:
        return float(po), float(pu), float(pp), False
    dec = float(po) + float(pu)
    if dec <= 1e-6:
        return float(po), float(pu), float(pp), False
    p_cond = min(max(float(po) / dec, 1e-4), 1.0 - 1e-4)
    z = math.log(p_cond / (1.0 - p_cond))
    r = row if isinstance(row, dict) else {}
    ln = float(line)

    rest = _finite(r.get("rest_days"))
    rest_f = min(max(rest, 0.0), 7.0) if rest is not None else 2.0
    if st == "assists":
        z_new = 0.35000 * z + 0.40497 - 0.06126 * ln - 0.09066 * rest_f
    else:
        szn = _finite(r.get("szn_pts"))
        l5 = _finite(r.get("l5_pts"))
        szn_diff = (szn - ln) if szn is not None else 0.0
        form_trend = (l5 - szn) if (l5 is not None and szn is not None) else 0.0
        z_new = 0.35000 * z + 0.19492 - 0.04877 * szn_diff - 0.09852 * rest_f - 0.02584 * form_trend

    p_new = 1.0 / (1.0 + math.exp(-max(min(z_new, 20.0), -20.0)))
    return p_new * dec, (1.0 - p_new) * dec, float(pp), True
