"""T3.2: Flag-gated integration bridge for sports/projection_candidates/tennis.py (`tennis.simulate`).

Flag: SPORTS_TENNIS_SIM (default OFF).
Ground rules:
- Requires verified integer service/return point counts; strictly rejects theScore research percentages
  as substitutes (marks row unprojected rather than filling with a research percentage).
- Models retirement/completion probability separately (`p_complete`).
- Handles unknown first server as a 50/50 mixture (`first_server=None`, `first_server_uncertain=True`).
"""
from __future__ import annotations

import os

from sports.projection_candidates import tennis as tennis_cand

MODEL_VERSION = "tennis.simulate"
MIN_VERIFIED_POINTS = 50
FORBIDDEN_SOURCES = frozenset({"thescore_percent", "thescore_research", "percent_only"})


def enabled(env=None) -> bool:
    env = os.environ if env is None else env
    return (env.get("SPORTS_TENNIS_SIM") or "").strip().lower() in ("1", "true", "on", "yes")


def _verified_rates(counts: dict | None, *, min_points: int = MIN_VERIFIED_POINTS) -> tennis_cand.Rates | None:
    """Convert verified integer point counts into tennis_cand.Rates, or None if unverified / percentage-only."""
    if not isinstance(counts, dict):
        return None
    src = str(counts.get("source") or "").strip().lower()
    if src in FORBIDDEN_SOURCES or str(counts.get("unit") or "").strip().lower() == "percent":
        return None
    # Reject research-only percentage dicts with no integer point counts
    if any(k in counts for k in ("first_serve_in_pct", "first_serve_won_pct", "second_serve_won_pct")):
        if "service_points" not in counts:
            return None
    sp = counts.get("service_points")
    spw = counts.get("service_points_won")
    aces = counts.get("aces", 0)
    dfs = counts.get("double_faults", 0)
    if any(isinstance(v, bool) or not isinstance(v, int) for v in (sp, spw, aces, dfs)):
        return None
    if sp < min_points or not (0 < spw < sp) or aces < 0 or dfs < 0 or aces > spw or dfs > (sp - spw):
        return None
    return tennis_cand.Rates(
        serve_point_win=spw / sp,
        ace_per_service_point=aces / sp,
        double_fault_per_service_point=dfs / sp,
    )


def project_offer(player_counts: dict | None, opp_counts: dict | None, stat: str, line: float, *,
                  best_of: int = 3, first_server: int | None = None,
                  retirement_rate: float = 0.03, draws: int = 4000, seed: int = 7) -> dict:
    """Simulate tennis offer using verified point counts only; marks unprojected if counts are unverified."""
    ra = _verified_rates(player_counts)
    rb = _verified_rates(opp_counts)
    if ra is None or rb is None:
        return {
            "projected": False,
            "model_version": MODEL_VERSION,
            "reason": "unverified_serve_counts",
            "p_complete": None,
            "first_server_uncertain": first_server is None,
        }
    rules = tennis_cand.Rules(best_of=best_of, tiebreak_at=6, tiebreak_to=7, final_tiebreak_at=6, final_tiebreak_to=7)
    samples = tennis_cand.simulate(ra, rb, rules, draws=draws, seed=seed, first_server=first_server)
    summary = tennis_cand.summarize(samples, stat, line, player=0)
    p_complete = round(max(0.5, min(0.999, 1.0 - max(0.0, float(retirement_rate)))), 4)
    return {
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
