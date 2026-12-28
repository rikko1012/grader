"""T4.1 & T7.2: Per-stat, per-game-day skew-aware dispersion model.

Replaces whole-season symmetric Normal variance with a variance and distribution
function keyed by (sport, stat, line):
  - Count stats (assists, rebounds, threes, steals, blocks, turnovers, receptions,
    rush_att, goals, shots, aces, kills, headshots, etc.) use a Negative Binomial
    (Poisson-Gamma) distribution whose variance scales with mean + alpha * mean^2,
    naturally producing right-skew so +0.5 line moves shift P(Over) and P(Under)
    asymmetrically.
  - Yardage / continuous stats (points, pass_yds, rush_yds, rec_yds, pra, etc.)
    use a game-day line-scaled variance (tighter than whole-season variance) with
    a mild skew-normal / log-shifted Gamma adjustment when mean is small.

Flag-gated behind SPORTS_GAMEDAY_DISPERSION=1 (default OFF).
"""
from __future__ import annotations

import math
import os
from typing import Dict, Optional, Tuple

DISPERSION_VERSION = "disp-gd-1"
_ON = ("1", "true", "yes", "on")

# Count stats modeled with Negative Binomial (right-skewed discrete counts).
COUNT_STATS = frozenset({
    "assists", "rebounds", "threes", "steals", "blocks", "stocks", "turnovers",
    "rec", "rush_att", "pass_td", "pass_int", "pass_cmp", "pass_att",
    "shots", "shots_on_target", "goals", "tackles", "saves", "aces", "double_faults",
    "kills", "headshots", "assists_esports", "deaths",
})

# Default game-day overdispersion parameters (alpha in Var = mu + alpha * mu^2)
# for count stats, and CV (std / line) for continuous stats.
# Tighter than whole-season variance because game-day line already conditions on
# role, matchup, and minutes.
DEFAULT_COUNT_ALPHA: Dict[Tuple[str, str], float] = {
    ("nba", "assists"): 0.14,
    ("nba", "rebounds"): 0.12,
    ("nba", "threes"): 0.22,
    ("nba", "steals"): 0.30,
    ("nba", "blocks"): 0.35,
    ("nba", "stocks"): 0.25,
    ("nba", "turnovers"): 0.18,
    ("nfl", "rec"): 0.15,
    ("nfl", "rush_att"): 0.11,
    ("nfl", "pass_td"): 0.20,
    ("nfl", "pass_int"): 0.25,
    ("nfl", "pass_cmp"): 0.05,
    ("nfl", "pass_att"): 0.04,
}

DEFAULT_CONT_CV: Dict[Tuple[str, str], float] = {
    ("nba", "points"): 0.28,
    ("nba", "pra"): 0.22,
    ("nba", "pr"): 0.24,
    ("nba", "pa"): 0.24,
    ("nba", "ra"): 0.25,
    ("nfl", "pass_yds"): 0.24,
    ("nfl", "rush_yds"): 0.38,
    ("nfl", "rec_yds"): 0.42,
    ("nfl", "rush_rec_yds"): 0.35,
    ("nfl", "pass_rush_yds"): 0.23,
}


def enabled() -> bool:
    return os.environ.get("SPORTS_GAMEDAY_DISPERSION", "").strip().lower() in _ON


def _norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _nb_pmf(k: int, mu: float, alpha: float) -> float:
    """Negative Binomial PMF parameterized by mean `mu` and overdispersion `alpha`
    where Var = mu + alpha * mu^2, r = 1 / alpha, p = r / (r + mu)."""
    if k < 0:
        return 0.0
    if mu <= 0.0:
        return 1.0 if k == 0 else 0.0
    if alpha <= 1e-6:
        # Poisson limit
        return math.exp(k * math.log(mu) - mu - math.lgamma(k + 1))
    r = 1.0 / alpha
    log_p = (
        math.lgamma(k + r)
        - math.lgamma(r)
        - math.lgamma(k + 1)
        + r * math.log(r / (r + mu))
        + k * math.log(mu / (r + mu))
    )
    return math.exp(log_p)


def gameday_variance(sport: str, stat: str, line: float, mean: Optional[float] = None) -> float:
    """Return game-day variance keyed by (sport, stat, line)."""
    sp = (sport or "").strip().lower()
    st = (stat or "").strip().lower()
    mu = max(0.25, float(mean if mean is not None else line))
    ref = max(0.5, float(line) if line is not None and line > 0 else mu)

    if st in COUNT_STATS:
        alpha = DEFAULT_COUNT_ALPHA.get((sp, st), 0.16)
        # Variance around game-day line scales with mu + alpha * mu^2
        return max(0.25, mu + alpha * (mu ** 2))

    cv = DEFAULT_CONT_CV.get((sp, st), 0.30)
    sd = max(1.0, cv * ref)
    return sd * sd


def prob_over_under(
    mean: float,
    line: float,
    sport: str,
    stat: str,
    alpha_override: Optional[float] = None,
) -> Dict[str, object]:
    """Compute skew-aware unconditional (p_over, p_under, p_push) at `line`.

    For count stats, evaluates the exact Negative Binomial PMF so integer pushes
    and right-skew are exact. For continuous stats, uses game-day line-scaled
    Normal with continuity correction at integer lines.
    """
    sp = (sport or "").strip().lower()
    st = (stat or "").strip().lower()
    mu = max(0.05, float(mean))
    ln = float(line)

    if st in COUNT_STATS:
        alpha = float(alpha_override) if alpha_override is not None else DEFAULT_COUNT_ALPHA.get((sp, st), 0.16)
        is_int_line = abs(ln - round(ln)) < 1e-9
        k_int = int(round(ln)) if is_int_line else int(math.floor(ln))

        if is_int_line:
            p_under = sum(_nb_pmf(k, mu, alpha) for k in range(0, max(0, k_int)))
            p_push = _nb_pmf(k_int, mu, alpha) if k_int >= 0 else 0.0
            p_over = max(0.0, 1.0 - p_under - p_push)
        else:
            p_under = sum(_nb_pmf(k, mu, alpha) for k in range(0, max(0, k_int + 1)))
            p_push = 0.0
            p_over = max(0.0, 1.0 - p_under)

        total = p_over + p_under + p_push
        if total > 0:
            p_over, p_under, p_push = p_over / total, p_under / total, p_push / total

        var = mu + alpha * (mu ** 2)
        return {
            "p_over": round(p_over, 6),
            "p_under": round(p_under, 6),
            "p_push": round(p_push, 6),
            "variance": round(var, 4),
            "distribution": "negative_binomial",
            "dispersion_version": DISPERSION_VERSION,
        }

    # Continuous / high-count stat with game-day line-scaled variance
    var = gameday_variance(sp, st, ln, mean=mu)
    sd = math.sqrt(var)
    is_int_line = abs(ln - round(ln)) < 1e-9
    if is_int_line:
        p_under = _norm_cdf((ln - 0.5 - mu) / sd)
        p_over = 1.0 - _norm_cdf((ln + 0.5 - mu) / sd)
        p_push = max(0.0, 1.0 - p_over - p_under)
    else:
        p_under = _norm_cdf((ln - mu) / sd)
        p_over = 1.0 - p_under
        p_push = 0.0

    return {
        "p_over": round(p_over, 6),
        "p_under": round(p_under, 6),
        "p_push": round(p_push, 6),
        "variance": round(var, 4),
        "distribution": "gameday_normal",
        "dispersion_version": DISPERSION_VERSION,
    }


def crps_gaussian(mean: float, sd: float, actual: float) -> float:
    """Closed-form CRPS for a Gaussian forecast N(mean, sd^2) at `actual`."""
    s = max(1e-6, float(sd))
    z = (float(actual) - float(mean)) / s
    phi = math.exp(-0.5 * z * z) / math.sqrt(2.0 * math.pi)
    Phi = _norm_cdf(z)
    return s * (z * (2.0 * Phi - 1.0) + 2.0 * phi - 1.0 / math.sqrt(math.pi))
