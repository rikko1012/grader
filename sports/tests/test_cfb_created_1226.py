"""A provider 'created' game with explicit matching future CFB projections."""
import pytest

from sports.new_sports import offers
from sports.tests.test_cfb_pairs_1226 import data, ASOF, START


def source():
    body = data()
    game = next(r["attributes"] for r in body["included"] if r["type"] == "game")
    game["status"] = game["metadata"]["status"] = "created"
    return body, game


def test_linked_future_cfb_created_game_matches_scheduled_inventory():
    normal = offers.prizepicks(data(), "cfb", ASOF)
    observed = offers.prizepicks(source()[0], "cfb", ASOF)
    assert normal == observed
    assert len(observed["offers"]) == 3 and any(r.get("pair") for r in observed["offers"])
    assert not offers.prizepicks(source()[0], "cfb", START)["offers"]


@pytest.mark.parametrize("where,key,value", [
    ("game", "status", "live"), ("game", "external_game_id", "NCAAFB_game_other"),
    ("game", "is_live", True), ("game", "is_live", None), ("game", "end_time", START),
    ("game", "start_time", ASOF), ("metadata", "game_id", "x"),
    ("metadata", "status", "postponed"), ("metadata", "league_name", "NFL"),
    ("item", "league_ppid", "NFL"), ("item", "status", "in_game"),
    ("item", "is_live", True), ("item", "in_game", True), ("item", "in_game", None),
    ("item", "start_time", None), ("item", "start_time", ASOF),
])
def test_unconfirmed_created_game_is_never_kept(where, key, value):
    body, game = source()
    for p in body["data"]:
        {"item": p["attributes"], "game": game, "metadata": game["metadata"]}[where][key] = value
    assert not offers.prizepicks(body, "cfb", ASOF)["offers"]


def test_created_game_is_cfb_only():
    body, game = source()
    assert not offers._pregame_link("nhl", body["data"][0]["attributes"], game)
