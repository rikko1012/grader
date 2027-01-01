"""The factor names of a card say what the number holds (reader audit, Dec 31, 2026)."""
from sports.games import contract


def test_football_averages_say_which_games_they_hold():
    nfl, nba = contract.REGISTRY["nfl"], contract.REGISTRY["nba"]
    for k in ("stat_l3", "stat_l5", "stat_l10", "stat_season", "stat_prior", "stat_home_away", "games_season"):
        assert "box-score entry" in nfl[k]["label"] and "box-score" not in nba[k]["label"]
    assert nfl["stat_l5"]["label"] == "This stat, mean of the last 5 games with a box-score entry"


def test_only_the_used_minutes_are_called_projected():
    assert contract.REGISTRY["nba"]["min_proj"]["label"] == "Minutes, recent trend"
