"""mk-2p candidate (CS2 model track, re-plan 2026-12-03; REPLAN_RULE.md option O2). Frozen spec, used by the holdout scorer.

Projection first, chance second:
  eligible = a perf-2-route prop whose forecast carries a market win price (forecasts.odds_source not null); every
             other prop is unchanged and out of the holdout.
  lam' = lam x (1 + C x (p_win - 0.5)), C frozen in frozen_params_mk2p.json (all-dev OLS of e = clip(actual / lam - 1,
         -1, 2) on (p_win - 0.5), intercept never applied). HS: the same multiplier (HS = kills x HS-per-kill).
  chance: the live perf-2 distribution at lam' (cr1.p_over, frozen perf copy). No recalibration, no cap change.
  side: the live side, flipped only when lam and lam' sit on opposite sides of the line (cr1.side_after).
PLACEBO (registered with it): same magnitude, sign s = +/-1 from sha256("cr1-placebo|<match>|<team>") byte 0:
  lam_p = lam x (1 + C x s x |p_win - 0.5|)."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import perf_frozen_86ed0d9b  # noqa: E402,F401  (loaded from HERE first, so cr1's own import reuses this copy)
import cr1  # noqa: E402  (frozen helpers: placebo_sign, side_after, p_over on the frozen perf copy)

VERSION = "mk-2p/2026-12-03"
ROUTE = "perf-2"


def nz(v):
    """Export values arrive as strings ('None', '') or real values: None when missing."""
    return None if v in (None, "", "None", "null") else v


def market_present(odds_source, p_win):
    return nz(odds_source) is not None and nz(p_win) is not None


def adjust(lam, p_win, C):
    return float(lam) * (1 + C * (float(p_win) - 0.5))


def placebo(lam, p_win, C, match, team):
    return float(lam) * (1 + C * cr1.placebo_sign(match, team) * abs(float(p_win) - 0.5))
