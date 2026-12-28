"""Flag-gated display capability for exact full-game player markets.

This registry cannot establish a current offer, a calibrated forecast or a
funding decision. Native offer, grade, stake and slip gates remain authoritative.
"""
from __future__ import annotations

import os

from .. import capabilities, markets

UNLOCK_VERSION = "prop-unlock-3"
_ON = ("1", "true", "yes", "on")

# Canonical player result keys from listed, expansion_offers and new_sports.
# All use the athlete's own exact full-game result. In particular an NFL
# tackle total is not a solo tackle, and sacks taken are not sacks made.
NFL_EXTRA_STATS = (
    "longest_reception", "longest_rush", "longest_completion", "kicking_points",
    "extra_points", "field_goals", "passer_rating", "completion_pct", "sacks_taken",
    "punts", "punts_inside_20", "tackles", "solo_tackles", "defensive_assists",
    "defensive_ints", "sacks", "fumbles_lost", "yards_per_carry",
    "first_reception_yds", "first_5_rush", "first_10_cmp", "consecutive_cmp",
    # Counts across the entire game. These are distinct from a quarter or half offer.
    "q25_pass", "q5_rush", "q1_reception", "h25_rush", "h25_rec", "h100_pass",
)
EXTENDED_LEAGUE_STATS = {
    "soccer": ("shots", "shots_on_target", "goals", "assists", "tackles", "passes_attempted",
               "saves", "crosses", "clearances", "fouls", "fouls_suffered", "attempted_dribbles",
               "shots_assisted", "goals_assists"),
    "tennis": ("aces", "double_faults", "games_won", "games_played", "breakpoints_won",
               "sets_won", "sets_played", "tie_breakers_played"),
    "nhl": ("shots_on_goal", "points", "goals", "assists", "saves", "blocked_shots",
            "hits", "plus_minus", "minutes", "faceoffs_won", "power_play_points",
            "goals_allowed", "penalty_minutes"),
}

# A legacy model spelling may identify a display family. Never rewrite an
# offer's stat or introduce a second cohort into locked_forward.
_ALIASES = {
    ("tennis", "total_games"): "games_played",
    ("tennis", "break_points_won"): "breakpoints_won",
    ("tennis", "tiebreaks_played"): "tie_breakers_played",
}

# Registry-only diagnostics. These keys require evidence outside this API
# and cannot enter the generic projector, settlement or validation cohorts.
_FANTASY = ("platform", "scoring_version", "verified_role", "complete_components")
_MILESTONE = ("platform", "binary_line", "offered_side", "joint_box_categories")
_SCORER = ("platform", "verified_role", "scorer_rule", "official_scoring_log")
_PROVIDER = ("platform", "source_stat", "source_label", "native_player_binding")
_HELD = {
    "nba": {
        **dict.fromkeys(("double_double", "triple_double", "pp_a8a21b1a15eddda6",
                         "pp_81edc39ed44cc71a"), _MILESTONE),
        **dict.fromkeys(("pp_3667b89283deb190", "ud_7540d786231be34e"), _FANTASY),
        # nba_observed.LABELS requires both provider strings, even for a box stat.
        **dict.fromkeys(("pp_1939385109c478dd", "pp_20c1d8da86b0b36a", "pp_479e67f850136a6a",
                         "pp_502d72e91362013f", "pp_62cc355829ccd5ae", "pp_77408b7675c6a070",
                         "pp_92c194fe5cbf0afa", "pp_d8d652b6f9fbf9f4", "pp_defdfd70975b3269",
                         "pp_e73a9a3566e44abc", "pp_f1973d98d0395e7a"), _PROVIDER),
    },
    "nfl": {
        **dict.fromkeys(("rush_td", "rec_td", "rush_rec_td", "pass_rush_rec_td", "first_td_scorer"), _SCORER),
        **dict.fromkeys(("pp_fantasy", "ud_7540d786231be34e"), _FANTASY),
        **dict.fromkeys(("pp_d30803821ebe7e6b", "pp_c1fdb11a7d180612", "pp_2164293d53705602"),
                        _PROVIDER + ("verified_role",)),
    },
    "soccer": {
        "passes": ("attempted_or_completed",),
        "cards": ("line", "red_card_weight", "settlement_rule"),
        "fantasy_goalie": _FANTASY + ("starter",),
        "fantasy_outfield": _FANTASY,
        "goalie_saves_combo": ("both_goalie_ids", "both_event_ids", "settlement_rule"),
    },
    "tennis": {"fantasy_tennis": _FANTASY + ("match_format", "retirement_rule")},
    "nhl": {"first_goal_scorer": _SCORER, "pp_skater_fantasy": _FANTASY},
}


def unlock_all_on() -> bool:
    return os.environ.get("SPORTS_UNLOCK_ALL_PROPS", "").strip().lower() in _ON


def all_canonical_props() -> dict[str, tuple[str, ...]]:
    return {
        "nba": tuple(markets.MARKETS["basketball"]),
        "nfl": tuple(markets.MARKETS["football"]) + NFL_EXTRA_STATS,
        **EXTENDED_LEAGUE_STATS,
    }


def classify_prop(league: str, stat: str, validated_keys=None, *, scope="full_game") -> dict:
    """Return display capability only. Legacy validated_keys carry no authority.

    A mapped research market still needs its own verified projection before
    display. A supported market still needs the complete native offer checks.
    """
    lg = league.strip().lower() if isinstance(league, str) else ""
    st = stat.strip().lower() if isinstance(stat, str) else ""
    proof = _HELD.get(lg, {}).get(st)
    canonical = _ALIASES.get((lg, st), st)
    if scope != "full_game":
        status, reason = "unsupported", "unsupported_scope"
    elif proof:
        status, reason = "unsupported", "market_contract_required"
    elif canonical not in all_canonical_props().get(lg, ()):
        status, reason = "unsupported", "unmapped_stat"
    elif lg in ("nba", "nfl") and capabilities.classify(lg, st).gradable:
        status, reason = "supported", "native_offer_gate_required"
    elif unlock_all_on():
        status, reason = "unlocked_display", "research_display_only"
    else:
        status, reason = "research_only", "display_disabled"
    return {
        "league": lg, "stat": st, "scope": scope, "status": status,
        "canonical_stat": canonical if status != "unsupported" else None,
        "required_proof": list(proof or ()),
        "display_gradable": status in ("supported", "unlocked_display"),
        "autobuild_eligible": False, "stake_allowed": False,
        "research_only": status != "supported", "reason": reason,
        "unlock_version": UNLOCK_VERSION,
    }


def unlock_matrix(validated_keys=None) -> list[dict]:
    """Emit the display capabilities of all canonical full-game props."""
    return [classify_prop(lg, stat) for lg, stats in all_canonical_props().items() for stat in stats]


def held_matrix() -> list[dict]:
    """Report separately which evidence the generic stat lookup cannot prove."""
    return [classify_prop(lg, stat) for lg, stats in _HELD.items() for stat in stats]
