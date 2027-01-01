"""A hockey row that keeps its own last games for one more build keeps its picture too."""
import pytest

from offer_contracts import research_portraits


def row(sport="nhl", source="nhl", **log):
    return {"offer": {"sport": sport, "stat": "points", "scope": "full_game"},
            "quote": {"fresh": True},
            "research_log": dict({"player_id": f"{sport}:{source}:4", "event_id": f"{sport}:{source}:9",
                                  "stat": "points", "scope": "full_game", "games": [["x", "y", None, 1]]}, **log)}


def test_carried_hockey_row_has_the_same_picture():
    assert research_portraits.roster_id("nhl", row()) == "nhl:nhl:4"
    assert research_portraits.roster_id("nhl", row(history_at="2027-01-01T00:00:00+00:00")) == "nhl:nhl:4"


@pytest.mark.parametrize("sport", ["cbb", "cfb"])
def test_other_sports_are_unchanged(sport):
    assert research_portraits.roster_id(sport, row(sport, "espn")) == f"{sport}:espn:4"
    assert research_portraits.roster_id(sport, row(sport, "espn", history_at="2027-01-01T00:00:00+00:00")) is None


def test_a_waiting_or_unproved_hockey_row_still_gets_none():
    waiting = row(history_at="2027-01-01T00:00:00+00:00")
    waiting["quote"]["missing_reason"] = "refresh_pending"
    assert research_portraits.roster_id("nhl", waiting) is None
    for flag in ("participants", "schedule_difference", "late_roster_at", "prior_only"):
        assert research_portraits.roster_id("nhl", row(**{flag: True})) is None
