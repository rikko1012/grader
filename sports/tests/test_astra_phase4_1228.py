"""Only exact, dated inputs can support a Phase 4 research comparison."""
import pytest

from sports.model import correlation, edge_signals as edge, prop_unlock, universal_projector as projector


def test_two_prices_are_arithmetic_only():
    assert edge.novig_two_way(-110, -110) == {"p_over": .5, "p_under": .5}
    assert edge.novig_two_way(-165, 130)["p_over"] > .5
    assert edge.american_to_implied(150) == .4
    assert edge.american_to_implied(-150) == .6
    for sharp in (21.5, 22.5):
        out = edge.stale_steam_edge(21.5, sharp, sharp_over_odds=-165, sharp_under_odds=130)
        assert not out["stale_steam"] and out["side"] is None and out["flex_ev_edge"] is None


def test_injury_flag_does_not_create_an_effect():
    for value in (True, False, "false", 1):
        result = edge.injury_cascade_adjustment(6, .12, value, 5.)
        assert not result["applied"] and result["adjusted_mean"] is None


def test_script_does_not_create_an_effect():
    for sport, stat in (("nba", "points"), ("nfl", "rush_att"), ("nfl", "pass_yds")):
        result = edge.game_script_adjustment(sport, stat, 28., spread=-14., is_b2b=True)
        assert not result["applied"] and result["adjusted_mean"] is None


def test_unbound_sharp_claims_and_actuals_cannot_upgrade_a_pick(monkeypatch):
    monkeypatch.setenv("SPORTS_EDGE_SIGNALS", "1")
    with pytest.raises(edge.EdgeLeakError):
        edge.evaluate_edge("nba","points",20.5,17,.729,"under",{"actual_minutes":36})
    for ctx in ({"sharp_line":21}, {"sharp_p_over":.2}, {"sharp_p_over":.8}):
        out = edge.evaluate_edge("nba","points",20.5,17,.729,"under",ctx)
        assert not out["available"] and not out["stake_allowed"] and not out["edge_tags"]
        assert out["recommended_tier"] is None


def test_no_combo_distribution_from_legacy_means(monkeypatch):
    monkeypatch.setenv("SPORTS_CORRELATION_ENGINE", "1")
    out = correlation.combo_joint_projection("nba", "pra", {"points":24., "rebounds":7.5, "assists":6.5}, 36.5)
    assert not out["available"] and out["projection_mean"] is None
    assert all(out[k] is None for k in ("p_over", "p_under", "p_push"))


def test_no_same_game_lift_from_unverified_legs(monkeypatch):
    monkeypatch.setenv("SPORTS_CORRELATION_ENGINE", "1")
    for stats in (("pass_yds", "rec_yds"), ("rebounds", "rebounds")):
        legs = [dict(event_id="g", sport="nba" if st == "rebounds" else "nfl",
                     team="A", stat=st, side="over", p_win=.56) for st in stats]
        out = correlation.correlated_slip_prob(legs)
        assert not out["available"] and out["p_correlated"] is None


def test_every_mapped_prop_abstains_without_evidence(monkeypatch):
    for k in ("SPORTS_UNLOCK_ALL_PROPS", "SPORTS_UNIVERSAL_PROJECTOR", "SPORTS_EDGE_SIGNALS"):
        monkeypatch.setenv(k, "1")
    for sport, stats in prop_unlock.all_canonical_props().items():
        for stat in stats:
            for mu in (None, 6.8):
                out = projector.project_prop(sport,stat,5.5,base_mean=mu, validated_keys={(sport,stat)})
                assert not out["available"] and out["reason"] and out["research_only"]
                assert not any(out[k] for k in ("projected","display_gradable","stake_allowed","autobuild_eligible"))
                assert all(out[k] is None for k in ("projection_mean","best_side","best_chance",
                                                    "p_over","p_under","p_push","recommended_tier"))
