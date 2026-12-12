"""Regression for 602 CFB and 419 NHL lines excluded by the old allowlist."""
import json
from pathlib import Path

import pytest

from sports.new_sports import member, underdog
from sports.new_sports.settle import positions


def parse(sport, key):
    body = json.loads((Path(__file__).parent / "fixtures/new_sports_1210/ud_val.json").read_text(encoding="utf-8"))
    for obj in body["games"] + body["players"]:
        obj["sport_id"] = underdog.SPORT_IDS[sport]
    stat = body["over_under_lines"][0]["over_under"]["appearance_stat"]
    stat.update(stat=key, display_stat=key)
    return underdog.parse(body, sport, "2026-12-01T00:00:00+00:00")


@pytest.mark.parametrize("sport,key,market,period", [
    ("cfb","period_1_passing_yds","pass_yds","q1"),
    ("cfb","period_1_2_passing_yds","pass_yds","first_half"),
    ("cfb","passing_yds","pass_yds","full_game"),
    ("cfb","period_first_touchdown_scored","first_td_scorer","full_game"),
    ("cfb","rush_rec_tds","rush_rec_td","full_game"),
    ("cfb","passing_long","longest_completion","full_game"),
    ("cfb","rushing_long","longest_rush","full_game"),
    ("cfb","receiving_long","longest_reception","full_game"),
    ("cfb","field_goals_made","field_goals","full_game"),
    ("cfb","extra_points_made","extra_points","full_game"),
    ("cfb","kicking_points","kicking_points","full_game"),
    ("nhl","period_first_goal_scorer","first_goal_scorer","full_game"),
    ("nhl","power_play_points","power_play_points","full_game"),
    ("nhl","blocked_shots","blocked_shots","full_game"),
])
def test_scoped_offers(sport,key,market,period):
    offer, = parse(sport, key)["offers"]
    assert (offer["stat"], offer["scope"]) == (market, period)
    if period != "full_game":
        assert member.coverage(sport, market, period) == "line_not_graded"
        with pytest.raises(ValueError):
            positions(period)
    if market in {"first_td_scorer","first_goal_scorer","power_play_points","rush_rec_td"}:
        assert member.coverage(sport, market, period) == "stat_not_graded"


def test_val_three_maps_does_not_reuse_two_map_line():
    a, = parse("valorant", "kills_on_maps_1_2")["offers"]
    b, = parse("valorant", "kills_on_maps_1_2_3")["offers"]
    assert positions(a["scope"]) == (1, 2)
    assert positions(b["scope"]) == (1, 2, 3)
    assert a["revision"] != b["revision"]
    maps = [{"scope": "map" + str(i), "value": val, "event_id": "x", "used_for": ["rate"]}
            for i, val in enumerate((11, 16, 18), 1)]
    assert member.history_of({"period": b["scope"], "inputs": maps[:2]}, 32.5)[0] == []
    assert member.history_of({"period": b["scope"], "inputs": maps}, 32.5)[0][0]["value"] == 45
    assert member.history_of({"period": a["scope"], "inputs": maps}, 32.5)[0][0]["value"] == 27


def test_distinct_revisions_and_unsupported_markets():
    keys = ["passing_yds","period_1_passing_yds","period_1_2_passing_yds"]
    assert len({parse("cfb",k)["offers"][0]["revision"] for k in keys}) == 3
    for sport,k in [("cfb","period_1_3_passing_yds"),("nhl","passing_long"),("cfb","period_1_2_3_receiving_rec"),
                    ("valorant","period_1_passing_yds"),("cbb","passing_long")]:
        assert parse(sport,k)["excluded"] == {"unsupported_market_period":1}
