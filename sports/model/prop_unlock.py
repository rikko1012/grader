"""Flag-gated display capability for exact full-game player markets.

This registry cannot establish a current offer, a calibrated forecast or a
funding decision. Native offer, grade, stake and slip gates remain authoritative.
"""
from __future__ import annotations

import os

from .. import capabilities, markets

UNLOCK_VERSION = "prop-unlock-2"
_ON = ("1", "true", "yes", "on")

EXTENDED_LEAGUE_STATS = {
    "soccer": ("shots", "shots_on_target", "goals", "assists", "tackles", "passes", "passes_attempted", "saves"),
    "tennis": ("aces", "double_faults", "games_won", "total_games", "games_played", "break_points_won", "breakpoints_won"),
    "nhl": ("shots_on_goal", "points", "goals", "assists", "saves", "blocked_shots"),
}


def unlock_all_on() -> bool:
    return os.environ.get("SPORTS_UNLOCK_ALL_PROPS", "").strip().lower() in _ON


def all_canonical_props() -> dict[str, tuple[str, ...]]:
    return {
        "nba": tuple(markets.MARKETS["basketball"]),
        "nfl": tuple(markets.MARKETS["football"]),
        **EXTENDED_LEAGUE_STATS,
    }


def classify_prop(league: str, stat: str, validated_keys=None, *, scope="full_game") -> dict:
    """Return display capability only. Legacy validated_keys carry no authority.

    A mapped research market still needs its own verified projection before
    display. A supported market still needs the complete native offer checks.
    """
    lg = league.strip().lower() if isinstance(league, str) else ""
    st = stat.strip().lower() if isinstance(stat, str) else ""
    if st not in all_canonical_props().get(lg, ()):
        status, reason = "unsupported", "unmapped_stat"
    elif scope != "full_game":
        status, reason = "unsupported", "unsupported_scope"
    elif lg in ("nba", "nfl") and capabilities.classify(lg, st).gradable:
        status, reason = "supported", "native_offer_gate_required"
    elif unlock_all_on():
        status, reason = "unlocked_display", "research_display_only"
    else:
        status, reason = "research_only", "display_disabled"
    return {
        "league": lg, "stat": st, "scope": scope, "status": status,
        "display_gradable": status in ("supported", "unlocked_display"),
        "autobuild_eligible": False, "stake_allowed": False,
        "research_only": status != "supported", "reason": reason,
        "unlock_version": UNLOCK_VERSION,
    }


def unlock_matrix(validated_keys=None) -> list[dict]:
    """Emit the display capabilities of all canonical full-game props."""
    return [classify_prop(lg, stat) for lg, stats in all_canonical_props().items() for stat in stats]
