"""Both NHL tabs need matching evidence for a future PrizePicks created game."""
import pytest

from sports.new_sports import offers
from sports.tests.test_pp_period_prices_1226 import AT, source, switches  # noqa: F401


def fixture(period, status="created", variant="standard"):
    body = source("nhl", status)
    rows = {r["type"]: r for r in body["included"]}
    item = body["data"][0]
    fields = {k: v["attributes"] for k, v in rows.items()}
    fields["meta"] = fields["game"]["metadata"]
    fields["item"] = a = item["attributes"]
    if not period:
        for name, rid in (("league", "8"), ("duration", "11")):
            rows[name]["id"] = item["relationships"][name]["data"]["id"] = rid
        fields["duration"]["name"] = "Full"
        fields["league"]["name"] = "NHL"
        fields["new_player"].update(league_id=8, league="NHL")
        a.update(description="B", event_type="team", odds_type=variant,
                 allowed_wager_types="under_or_over" if variant == "standard" else "over")
    return body, fields


def read(body, period, when=AT):
    return offers.prizepicks(body, "nhl", when, league="227" if period else "8", period_tab=period)


@pytest.mark.parametrize("period,variant", [(False, "standard"), (False, "demon"), (True, "demon")])
def test_created_keeps_the_same_verified_quote_as_scheduled(period, variant):
    body, fields = fixture(period, variant=variant)
    actual = read(body, period)
    assert actual == read(fixture(period, "scheduled", variant)[0], period)
    if variant == "standard":
        assert len(actual["offers"]) == 1 and actual["offers"][0]["scope"] == "full_game"
    else:
        assert not actual["offers"]
        packed, prices, history = actual["research_prices"]["other"][0]
        assert packed[12] == ("first_period" if period else "full_game")
        assert prices[1] == [["demon", 1.5, 1]] and history is None
    expired = read(body, period, fields["item"]["start_time"])
    assert not expired["offers"] and "research_prices" not in expired


@pytest.mark.parametrize("period", [False, True])
@pytest.mark.parametrize("where,key,value", [
    ("game", "status", "live"), ("game", "status", "scheduled"),
    ("game", "external_game_id", "NHL_game_other"), ("game", "start_time", AT),
    ("game", "end_time", AT), ("game", "is_live", True), ("game", "is_live", None),
    ("meta", "status", "scheduled"), ("meta", "league_name", "MLB"), ("meta", "game_id", "x"),
    ("item", "event_type", "combo"), ("item", "status", "suspended"),
    ("item", "is_live", True), ("item", "is_live", None), ("item", "in_game", True),
    ("item", "in_game", None), ("item", "is_promo", True), ("item", "end_time", AT),
    ("item", "start_time", None), ("item", "start_time", AT), ("item", "game_id", "NHL_game_other"),
    ("item", "description", "WRONG"), ("item", "league_ppid", "NBA"),
    ("new_player", "team", "B"), ("new_player", "league", "NBA"), ("new_player", "combo", True),
    ("duration", "name", "3P"), ("projection_type", "name", "Combo"), ("league", "name", "NBA"),
])
def test_created_never_forgives_a_conflict_or_live_flag(period, where, key, value):
    body, fields = fixture(period)
    fields[where][key] = value
    result = read(body, period)
    assert not result["offers"] and "research_prices" not in result


def test_created_without_typed_market_is_not_a_legacy_scheduled_row():
    body, _ = fixture(False)
    del body["data"][0]["relationships"]["stat_type"]
    assert not read(body, False)["offers"]


@pytest.mark.parametrize("period", [False, True])
def test_created_requires_the_actual_projection_and_one_unambiguous_game(period):
    body, fields = fixture(period)
    body["data"][0]["type"] = "score"
    missing = read(body, period)
    assert not missing["offers"] and "research_prices" not in missing
    body["data"][0]["type"] = "projection"
    original = next(r for r in body["included"] if r["type"] == "game")
    body["included"].insert(0, dict(original, attributes=dict(fields["game"], is_live=True)))
    conflict = read(body, period)
    assert not conflict["offers"] and "research_prices" not in conflict
