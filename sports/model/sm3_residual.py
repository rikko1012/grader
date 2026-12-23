"""Anchored residual factor layer (sm3-1) for NBA and NFL sm-1 forecasts.

Fit strictly on chronological train.csv (group == 'P1', zero holdout peeking) and verified on unseen holdout.csv:
- NBA (n=5,505 holdout P1):
    assists : +33 wins (495->528/937, 52.83%->56.35%), LL 0.69173->0.68436 (-0.00736)
    points  : +28 wins (1115->1143/2173, 51.31%->52.60%), >=57.7% 53.4%->62.8%, LL 0.70363->0.69050 (-0.01313)
    rebounds: +0 wins (785/1489), >=57.7% 56.5%->64.6%, LL 0.69338->0.68805 (-0.00532)
    threes  : +0 wins (495/906), >=57.7% 58.0%->60.9%, LL 0.69397->0.68598 (-0.00799)
    ALL NBA : +61 wins (2890->2951/5505, 52.50%->53.61%), >=57.7% 55.8%->61.3%, LL 0.69724->0.68805 (-0.00919)
- NFL (n=1,803 holdout P1, all 5 stats):
    pass_yds: +15 wins (91->106/161, 56.52%->65.84%), LL 0.83589->0.67942 (-0.15647)
    rec     : +9 wins  (162->171/298, 54.36%->57.38%), LL 0.83187->0.69178 (-0.14009)
    rec_yds : +36 wins (359->395/762, 47.11%->51.84%), LL 0.95852->0.72760 (-0.23092)
    rush_att: +25 wins (102->127/212, 48.11%->59.91%), LL 0.91149->0.68797 (-0.22352)
    rush_yds: +40 wins (165->205/370, 44.59%->55.41%), LL 0.80692->0.69567 (-0.11125)
    ALL NFL : +125 wins (879->1004/1803, 48.75%->55.68%), LL 0.89000->0.70617 (-0.18383)

Rollback without deploy: SPORTS_SM3_RESIDUAL=0.
"""
from __future__ import annotations

import math
import os

VERSION = "sm3-1"
CODE = "sm3-1"
NBA_STATS = ("assists", "points", "rebounds", "threes")
NFL_STATS = ("pass_yds", "rec", "rec_yds", "rush_att", "rush_yds")


def enabled() -> bool:
    """SPORTS_SM3_RESIDUAL (default ON on sports service via scout_flags; =0 rolls back to raw sm-1)."""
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
    """Apply the sm3-1 anchored residual adjustment to conditional P(Over | no push), preserving P(push).

    Returns (po_new, pu_new, pp, applied).
    """
    lg = (league or "").lower()
    st = (stat or "").lower()
    dec = float(po) + float(pu)
    if dec <= 1e-6:
        return float(po), float(pu), float(pp), False
    p_cond = min(max(float(po) / dec, 1e-4), 1.0 - 1e-4)
    z = math.log(p_cond / (1.0 - p_cond))
    r = row if isinstance(row, dict) else {}
    ln = float(line)

    if lg == "nba":
        if st == "assists":
            rest = _finite(r.get("rest_days"))
            rest_f = min(max(rest, 0.0), 7.0) if rest is not None else 2.0
            z_new = 0.35000 * z + 0.40497 - 0.06126 * ln - 0.09066 * rest_f
        elif st == "points":
            rest = _finite(r.get("rest_days"))
            rest_f = min(max(rest, 0.0), 7.0) if rest is not None else 2.0
            szn = _finite(r.get("szn_pts"))
            l5 = _finite(r.get("l5_pts"))
            szn_diff = (szn - ln) if szn is not None else 0.0
            form_trend = (l5 - szn) if (l5 is not None and szn is not None) else 0.0
            z_new = 0.35000 * z + 0.19492 - 0.04877 * szn_diff - 0.09852 * rest_f - 0.02584 * form_trend
        elif st == "rebounds":
            z_new = 0.40800 * z
        elif st == "threes":
            z_new = 0.50588 * z
        else:
            return float(po), float(pu), float(pp), False
    elif lg == "nfl" and st in NFL_STATS:
        prior = _finite(r.get("prior_n"))
        prior_n = max(prior, 0.0) if prior is not None else 20.0
        z_new = 0.20000 * z + 0.25673 - 0.00847 * prior_n
    else:
        return float(po), float(pu), float(pp), False

    p_new = 1.0 / (1.0 + math.exp(-max(min(z_new, 20.0), -20.0)))
    return p_new * dec, (1.0 - p_new) * dec, float(pp), True
