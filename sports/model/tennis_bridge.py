"""T3.2: Flag-gated integration bridge for sports/projection_candidates/tennis.py (`tennis.simulate`).

Flag: SPORTS_TENNIS_SIM (default OFF).
Ground rules:
- Requires verified integer service/return point counts; strictly rejects theScore research percentages
  as substitutes (marks row unprojected rather than filling with a research percentage).
- Models retirement/completion probability separately (`p_complete`).
- Handles unknown first server as a 50/50 mixture (`first_server=None`, `first_server_uncertain=True`).
"""
from __future__ import annotations

import math
import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sports.projection_candidates import tennis as tennis_cand

MODEL_VERSION = "tennis.simulate"
MIN_VERIFIED_POINTS = 50
FORBIDDEN_SOURCES = frozenset({"thescore_percent", "thescore_research", "percent_only"})


def enabled(env=None) -> bool:
    env = os.environ if env is None else env
    return (env.get("SPORTS_TENNIS_SIM") or "").strip().lower() in ("1", "true", "on", "yes")


ALIASES = {"total_games": "games_played", "break_points_won": "breakpoints_won",
           "tie_breakers_played": "tiebreaks_played"}
MATCH_STATS = frozenset({
    "games_played", "games_won", "aces", "double_faults", "breakpoints_won", "breakpoint_chances",
    "service_points", "service_points_won", "return_points_won", "tiebreaks_played", "tiebreaks_won",
    "service_games", "sets_won", "sets_played",
})


def count_source(row):
    src = str(row.get("source") or "").strip().lower()
    unit = str(row.get("unit", "count")).strip().lower()
    return src not in FORBIDDEN_SOURCES and unit in {"count", "counts", "points"}


def _verified_rates(counts: dict | None, *, required=None, min_points: int = MIN_VERIFIED_POINTS) -> tennis_cand.Rates | None:
    """Convert verified integer point counts into tennis_cand.Rates, or None if unverified / percentage-only."""
    from sports.projection_candidates import tennis as tennis_cand
    if not isinstance(counts, dict) or not count_source(counts):
        return None
    # Aces and faults annotate point outcomes. An unobserved annotation can
    # never supply the projected stat, but does not affect games or points.
    if required in ("aces", "double_faults") and required not in counts:
        return None
    sp = counts.get("service_points")
    spw = counts.get("service_points_won")
    aces = counts.get("aces", 0)
    dfs = counts.get("double_faults", 0)
    if any(isinstance(v, bool) or not isinstance(v, int) for v in (sp, spw, aces, dfs)):
        return None
    if not min_points <= sp <= 2**53 or not (0 < spw < sp) or aces < 0 or dfs < 0 or aces > spw or dfs > (sp - spw):
        return None
    return tennis_cand.Rates(
        serve_point_win=spw / sp,
        ace_per_service_point=aces / sp,
        double_fault_per_service_point=min(1 - spw / sp, dfs / sp),
    )


def project_offer(player_counts: dict | None, opp_counts: dict | None, stat: str, line: float, *,
                  best_of: int = 3, first_server: int | None = None,
                  retirement_rate: float | None = None, draws: int = 4000, seed: int = 7) -> dict:
    """Simulate tennis offer using verified point counts only; marks unprojected if counts are unverified."""
    from sports.projection_candidates import tennis as tennis_cand
    key = ALIASES.get(stat, stat) if isinstance(stat, str) else None
    if key not in MATCH_STATS:
        return unavailable("unsupported_stat", first_server)
    ra = _verified_rates(player_counts, required=key)
    rb = _verified_rates(opp_counts)
    if ra is None or rb is None:
        return unavailable("unverified_serve_counts", first_server)
    if not _valid_line(line) or (retirement_rate is not None and not _probability(retirement_rate)):
        return unavailable("invalid_line_or_retirement", first_server)
    if type(seed) is not int or seed < 0 or (first_server is not None and type(first_server) is not int):
        return unavailable("invalid_simulation_inputs", first_server)
    rules = tennis_cand.Rules(best_of=best_of, tiebreak_at=6, tiebreak_to=7, final_tiebreak_at=6, final_tiebreak_to=7)
    try:
        samples = tennis_cand.simulate(ra, rb, rules, draws=draws, seed=seed, first_server=first_server)
    except (ValueError, RuntimeError):
        return unavailable("invalid_or_incomplete_simulation", first_server)
    return _summarize(samples, key, line, 0, first_server, retirement_rate)


def unavailable(reason, first_server=None):
    return dict(projected=False, model_version=MODEL_VERSION, reason=reason, p_complete=None,
                first_server_uncertain=first_server is None, stake_allowed=False, autobuild_eligible=False)


def _valid_line(value):
    return type(value) in (int, float) and 0 <= value <= 2**53 and math.isfinite(value)


def _probability(value):
    return type(value) in (int, float) and 0 <= value <= 1


def from_simulation(sim, stat, line, player):
    """Summarize existing pregame draws, preserving matchup rates, exact format and player."""
    if sim["level"] != "points" or any(min(h["n"], h["r"]) < MIN_VERIFIED_POINTS for h in sim["history"]):
        return unavailable("unverified_serve_counts")
    if stat in ("aces", "double_faults") and stat not in sim["history"][player]["freq"]:
        return unavailable("missing_observed_" + stat)
    if not _valid_line(line) or stat not in sim["samples"]:
        return unavailable("unsupported_stat_or_line")
    # No observed retirement model in this worker. Never imply certain completion.
    return _summarize(sim["samples"], stat, line, player, None, None)


def _summarize(samples, stat, line, player, first_server, retirement_rate):
    from sports.projection_candidates import tennis as tennis_cand
    summary = tennis_cand.summarize(samples, stat, line, player=player)
    p_complete = None if retirement_rate is None else round(1.0 - retirement_rate, 4)
    return {
        "stake_allowed": False,
        "autobuild_eligible": False,
        "projected": True,
        "model_version": MODEL_VERSION,
        "projection": round(summary["projection"], 4),
        "p_over": round(summary["p_over"], 6),
        "p_under": round(summary["p_under"], 6),
        "p_push": round(summary["p_push"], 6),
        "p_complete": p_complete,
        "first_server_uncertain": first_server is None,
        "draws": summary["draws"],
        "basis": summary["basis"],
    }
