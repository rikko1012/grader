"""All-props capability & flag-gated unlock registry.

Maps every player prop stat across NBA, NFL, Soccer, Tennis, and NHL to its
canonical capability state and tracks which stats have passed the locked forward
validation gate.

Ground rules (GEMINI.md + Astra handoff):
  - Research-only offers MUST NEVER enter automated recommendations (Auto-build,
    automated alerts, or staked picks) until they pass the locked forward gate.
  - Behind SPORTS_UNLOCK_ALL_PROPS=1 (default OFF), every mapped player prop
    receives a board-visible projection & grade label (with 0U stake and
    `autobuild_eligible=False` if not yet forward-validated, or full eligibility
    once promoted by `locked_forward.promotion_decision`).
  - With SPORTS_UNLOCK_ALL_PROPS off (default), existing `capabilities.classify`
    behavior is completely unchanged.
"""
from __future__ import annotations

import os
from typing import Dict, Iterable, List, Optional, Set, Tuple

from .. import capabilities, markets

UNLOCK_VERSION = "prop-unlock-1"
_ON = ("1", "true", "yes", "on")

# Additional leagues beyond NBA/NFL that carry player props
EXTENDED_LEAGUE_STATS: Dict[str, Tuple[str, ...]] = {
    "soccer": ("shots", "shots_on_target", "goals", "assists", "tackles", "passes", "saves"),
    "tennis": ("aces", "double_faults", "games_won", "total_games", "break_points_won"),
    "nhl": ("shots_on_goal", "points", "goals", "assists", "saves", "blocked_shots"),
}


def unlock_all_on() -> bool:
    """SPORTS_UNLOCK_ALL_PROPS=1 enables display projections/grades for all mapped player props."""
    return os.environ.get("SPORTS_UNLOCK_ALL_PROPS", "").strip().lower() in _ON


def all_canonical_props() -> Dict[str, Tuple[str, ...]]:
    """Return every canonical player prop stat across supported + extended leagues."""
    out: Dict[str, Tuple[str, ...]] = {
        "nba": tuple(markets.MARKETS["basketball"]),
        "nfl": tuple(markets.MARKETS["football"]),
    }
    out.update(EXTENDED_LEAGUE_STATS)
    return out


def classify_prop(
    league: str,
    stat: str,
    validated_keys: Optional[Set[Tuple[str, str]]] = None,
) -> Dict[str, object]:
    """Classify a (league, stat) pair respecting GEMINI.md safety boundaries.

    Returns:
      - status: 'supported' | 'unlocked_display' | 'research_only' | 'unsupported'
      - display_gradable: bool (True if member board may show a projection/grade)
      - autobuild_eligible: bool (True ONLY for validated supported stats; NEVER True for unvalidated research_only)
      - stake_allowed: bool (True ONLY for validated supported stats)
      - research_only: bool (True if not yet validated)
      - reason: str
    """
    lg = (league or "").strip().lower()
    st = (stat or "").strip().lower()
    val = validated_keys or set()

    if lg in ("nba", "nfl"):
        cap = capabilities.classify(lg, st)
        if cap.gradable or (lg, st) in val:
            return {
                "league": lg,
                "stat": st,
                "status": "supported",
                "display_gradable": True,
                "autobuild_eligible": True,
                "stake_allowed": True,
                "research_only": False,
                "reason": "validated_supported",
                "unlock_version": UNLOCK_VERSION,
            }
        if cap.status == "research_only":
            if unlock_all_on():
                return {
                    "league": lg,
                    "stat": st,
                    "status": "unlocked_display",
                    "display_gradable": True,
                    "autobuild_eligible": False,  # GEMINI.md: keep unvalidated out of automated recs
                    "stake_allowed": False,
                    "research_only": True,
                    "reason": "unlocked_display_pending_forward_validation",
                    "unlock_version": UNLOCK_VERSION,
                }
            return {
                "league": lg,
                "stat": st,
                "status": "research_only",
                "display_gradable": False,
                "autobuild_eligible": False,
                "stake_allowed": False,
                "research_only": True,
                "reason": cap.reason or "research_only",
                "unlock_version": UNLOCK_VERSION,
            }
        return {
            "league": lg,
            "stat": st,
            "status": "unsupported",
            "display_gradable": False,
            "autobuild_eligible": False,
            "stake_allowed": False,
            "research_only": True,
            "reason": cap.reason or "unsupported",
            "unlock_version": UNLOCK_VERSION,
        }

    # Extended leagues (soccer, tennis, nhl)
    known = EXTENDED_LEAGUE_STATS.get(lg, ())
    if st not in known:
        return {
            "league": lg,
            "stat": st,
            "status": "unsupported",
            "display_gradable": False,
            "autobuild_eligible": False,
            "stake_allowed": False,
            "research_only": True,
            "reason": "unmapped_stat",
            "unlock_version": UNLOCK_VERSION,
        }

    if (lg, st) in val:
        return {
            "league": lg,
            "stat": st,
            "status": "supported",
            "display_gradable": True,
            "autobuild_eligible": True,
            "stake_allowed": True,
            "research_only": False,
            "reason": "validated_supported",
            "unlock_version": UNLOCK_VERSION,
        }

    if unlock_all_on():
        return {
            "league": lg,
            "stat": st,
            "status": "unlocked_display",
            "display_gradable": True,
            "autobuild_eligible": False,
            "stake_allowed": False,
            "research_only": True,
            "reason": "unlocked_display_pending_forward_validation",
            "unlock_version": UNLOCK_VERSION,
        }

    return {
        "league": lg,
        "stat": st,
        "status": "research_only",
        "display_gradable": False,
        "autobuild_eligible": False,
        "stake_allowed": False,
        "research_only": True,
        "reason": "pending_forward_validation",
        "unlock_version": UNLOCK_VERSION,
    }


def unlock_matrix(validated_keys: Optional[Set[Tuple[str, str]]] = None) -> List[Dict[str, object]]:
    """Emit the full status matrix for every canonical player prop across all leagues."""
    rows: List[Dict[str, object]] = []
    for lg, stats in all_canonical_props().items():
        for st in stats:
            rows.append(classify_prop(lg, st, validated_keys=validated_keys))
    return rows
