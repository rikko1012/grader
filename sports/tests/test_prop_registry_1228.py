"""Exact full-game routing. Fixtures reflect saved member receipts from December 28."""
import pytest

from history_point import nba_forms, offer_stats
from sports import expansion_offers, listed, nba_observed
from sports.model import prop_unlock as pu, universal_projector as projector
from sports.new_sports import offers, ud_periods


@pytest.mark.parametrize("sport,stat", [
    ("nfl", "sacks"), ("nfl", "sacks_taken"), ("nfl", "defensive_ints"), ("nfl", "tackles"),
    ("nfl", "solo_tackles"), ("nfl", "defensive_assists"), ("nfl", "longest_reception"),
    ("nfl", "first_10_cmp"), ("nfl", "q25_pass"), ("soccer", "goals_assists"),
    ("soccer", "fouls_suffered"), ("soccer", "fouls"), ("soccer", "shots_assisted"),
    ("tennis", "sets_played"), ("tennis", "sets_won"), ("tennis", "tie_breakers_played"),
    ("nhl", "hits"), ("nhl", "plus_minus"), ("nhl", "minutes"), ("nhl", "power_play_points"),
])
def test_observed_full_game_keys_never_supply_evidence_or_authority(sport, stat, monkeypatch):
    monkeypatch.delenv("SPORTS_UNLOCK_ALL_PROPS", raising=False)
    assert pu.classify_prop(sport, stat)["status"] == "research_only"
    monkeypatch.setenv("SPORTS_UNLOCK_ALL_PROPS", "1")
    monkeypatch.setenv("SPORTS_UNIVERSAL_PROJECTOR", "1")
    row = pu.classify_prop(sport, stat, {(sport, stat)})
    assert row["stat"] == row["canonical_stat"] == stat
    assert row["status"] == "unlocked_display" and row["research_only"]
    assert not row["stake_allowed"] and not row["autobuild_eligible"]
    assert not projector.project_prop(sport, stat, 2.5, base_mean=4.5)["projected"]


def test_registry_covers_adapter_keys_and_separates_provider_rules(monkeypatch):
    monkeypatch.setenv("SPORTS_UNLOCK_ALL_PROPS", "1")
    full = pu.all_canonical_props()
    held = pu.held_matrix()
    assert len(full) == 5 and len(held) == len({(e["league"], e["stat"]) for e in held})
    for e in held:
        assert e["stat"] not in full[e["league"]]
        assert e["reason"] == "market_contract_required" and e["required_proof"]
        assert e["status"] == "unsupported" and not e["display_gradable"]
        assert e["canonical_stat"] is None and not e["stake_allowed"] and not e["autobuild_eligible"]
    keys = {lg: set(v) | {r["stat"] for r in held if r["league"] == lg} for lg, v in full.items()}
    assert set(nba_forms.MILESTONES) | set(nba_observed.LABELS) <= keys["nba"]
    assert {offer_stats.UD_POINTS, offer_stats.PP_NFL, offer_stats.PASS_20, offer_stats.PASS_30,
            offer_stats.FIRST_RUSH} <= keys["nfl"]
    assert set(listed.PP_EXTRA.values()) <= keys["nfl"]
    for raw, stat in listed.UD_EXTRA.items():
        league = "nba" if raw in ("double_doubles", "triple_doubles") else "nfl"
        assert stat in keys[league]
    for league in ("soccer", "tennis"):
        assert set(expansion_offers.PP_MARKETS[league].values()) <= keys[league]
    assert set(expansion_offers.UD_SOCCER_MARKETS.values()) <= keys["soccer"]
    assert {v for v, scope in expansion_offers.UD_MARKETS.values() if scope == "full_game"} <= keys["tennis"]
    assert set(offers.PP_MARKETS["nhl"].values()) | set(ud_periods.HOCKEY.values()) <= keys["nhl"]


@pytest.mark.parametrize("sport,stat,proof", [
    ("nba", "pp_a8a21b1a15eddda6", "binary_line"), ("nba", "double_double", "joint_box_categories"),
    ("nfl", "rush_rec_td", "verified_role"), ("nfl", "first_td_scorer", "scorer_rule"),
    ("nfl", "ud_7540d786231be34e", "scoring_version"), ("nba", "ud_7540d786231be34e", "scoring_version"),
    ("soccer", "passes", "attempted_or_completed"), ("soccer", "fantasy_goalie", "verified_role"),
    ("soccer", "cards", "red_card_weight"), ("tennis", "fantasy_tennis", "retirement_rule"),
    ("nhl", "first_goal_scorer", "scorer_rule"), ("nhl", "pp_skater_fantasy", "verified_role"),
])
def test_variable_terms_cannot_be_enabled_by_legacy_argument(sport, stat, proof, monkeypatch):
    monkeypatch.setenv("SPORTS_UNLOCK_ALL_PROPS", "1")
    r = pu.classify_prop(sport, stat, {(sport, stat)})
    assert r["stat"] == stat and r["status"] == "unsupported"
    assert proof in r["required_proof"] and not r["display_gradable"]


@pytest.mark.parametrize("scope", ["q1", "first_half", "first_period", "set1", "set2", "", None, "Full"])
def test_no_defaulting_partial_or_unknown_scope(scope, monkeypatch):
    monkeypatch.setenv("SPORTS_UNLOCK_ALL_PROPS", "1")
    for lg, stats in pu.all_canonical_props().items():
        for stat in stats:
            r = pu.classify_prop(lg, stat, scope=scope)
            assert r["reason"] == "unsupported_scope" and not r["display_gradable"]


def test_spelling_aliases_never_change_offer_ids_or_duplicate_forward_cohorts(monkeypatch):
    monkeypatch.setenv("SPORTS_UNLOCK_ALL_PROPS", "1")
    tennis = pu.all_canonical_props()["tennis"]
    for raw, key in [("break_points_won", "breakpoints_won"), ("total_games", "games_played"),
                     ("tiebreaks_played", "tie_breakers_played")]:
        e = pu.classify_prop("tennis", raw)
        assert raw not in tennis and key in tennis
        assert e["canonical_stat"] == key and e["stat"] == raw and e["research_only"]
    for lg, st in (("nhl","shots"), ("tennis","goals"), ("nfl","assists"), ("nba","sacks"),
                   ("nfl","pp_combo_22822284cc4d41ab"), ("soccer","shots assisted"),
                   ("nba","pp_a8a21b1a15eddda7"), ("nfl","pp_a8a21b1a15eddda6")):
        assert pu.classify_prop(lg, st)["reason"] == "unmapped_stat"
