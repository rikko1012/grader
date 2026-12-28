"""T4.1 & T7.2: Per-stat, per-game-day skew-aware dispersion model.

Research candidate keyed by (sport, stat, line). Coefficients are hypotheses,
not fitted or validated gains:
  - Count stats (assists, rebounds, threes, steals, blocks, turnovers, receptions,
    rush_att, goals, shots, aces, kills, headshots, etc.) use a Negative Binomial
    (Poisson-Gamma) distribution whose variance scales with mean + alpha * mean^2,
    naturally producing right-skew so +0.5 line moves shift P(Over) and P(Under)
    asymmetrically.
  - Yardage / continuous stats (points, pass_yds, rush_yds, rec_yds, pra, etc.)
    use a line-scaled Gaussian with an integer-line continuity correction.

Flag-gated behind SPORTS_GAMEDAY_DISPERSION=1 (default OFF).
"""
from __future__ import annotations

import math
import os
from typing import Dict, Optional, Tuple

DISPERSION_VERSION = "disp-gd-2"
_ON = ("1", "true", "yes", "on")

# Count stats modeled with Negative Binomial (right-skewed discrete counts).
COUNT_STATS = frozenset({
    "assists", "rebounds", "threes", "steals", "blocks", "stocks", "turnovers",
    "rec", "rush_att", "pass_td", "pass_int", "pass_cmp", "pass_att",
    "shots", "shots_on_target", "goals", "tackles", "saves", "aces", "double_faults",
    "kills", "headshots", "assists_esports", "deaths", "ra", "targets", "hits",
    "shots_on_goal", "blocked_shots", "goals_allowed", "power_play_points", "faceoffs_won",
    "passes", "passes_attempted", "clearances", "fouls", "crosses", "attempted_dribbles",
    "games_played", "games_won", "sets_played", "sets_won", "breakpoints_won", "tiebreaks_played",
    "breakpoint_chances", "tiebreaks_won", "service_games", "service_points", "service_points_won",
    "return_points_won",
})

# Default game-day overdispersion parameters (alpha in Var = mu + alpha * mu^2)
# for count stats, and CV (std / line) for continuous stats.
ALIASES = {
    ("nhl", "shots"): "shots_on_goal", ("nhl", "sog"): "shots_on_goal",
    ("tennis", "total_games"): "games_played", ("tennis", "break_points_won"): "breakpoints_won",
    ("tennis", "tie_breakers_played"): "tiebreaks_played",
    ("nfl", "receptions"): "rec", ("nfl", "rushing_attempts"): "rush_att",
    ("nfl", "receiving_rec"): "rec", ("nfl", "receiving_tgts"): "targets",
    ("nba", "three_points_made"): "threes",
}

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


def _number(value, name):
    if type(value) not in (int, float) or not -1e100 <= value <= 1e100:
        raise ValueError(f"invalid {name}")
    return float(value)


def _params(sport, stat, line, mean):
    if any(not isinstance(k, str) or not k.strip() for k in (sport, stat)):
        raise ValueError("sport and stat required")
    sp, st = sport.strip().lower(), stat.strip().lower()
    st = ALIASES.get((sp, st), st)
    ln, mu = _number(line, "line"), _number(mean, "mean")
    count = st in COUNT_STATS or (sp, st) == ("nhl", "points")
    # The exact count CDF sums through floor(line). Bound that work even
    # for malformed provider data and preserve a real zero mean.
    if count and not (0 <= ln <= 10000 and 0 <= mu <= 10000):
        raise ValueError("unsupported count range")
    return sp, st, ln, mu, count


def gameday_variance(sport: str, stat: str, line: float, mean: Optional[float] = None) -> float:
    """Return game-day variance keyed by (sport, stat, line)."""
    sp, st, ln, mu, count = _params(sport, stat, line, line if mean is None else mean)
    ref = max(0.5, abs(ln) if ln else abs(mu))

    if count:
        alpha = DEFAULT_COUNT_ALPHA.get((sp, st), 0.16)
        # Variance around game-day line scales with mu + alpha * mu^2
        return mu + alpha * (mu ** 2)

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
    sp, st, ln, mu, count = _params(sport, stat, line, mean)
    if alpha_override is not None and (not count or _number(alpha_override, "alpha") < 0):
        raise ValueError("nonnegative count overdispersion required")
    if count:
        alpha = alpha_override if alpha_override is not None else DEFAULT_COUNT_ALPHA.get((sp, st), 0.16)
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
    s = _number(sd, "sd")
    if s <= 0:
        raise ValueError("positive sd required")
    z = (_number(actual, "actual") - _number(mean, "mean")) / s
    phi = math.exp(-0.5 * z * z) / math.sqrt(2.0 * math.pi)
    Phi = _norm_cdf(z)
    return s * (z * (2.0 * Phi - 1.0) + 2.0 * phi - 1.0 / math.sqrt(math.pi))
