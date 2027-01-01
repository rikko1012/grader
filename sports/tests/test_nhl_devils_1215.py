"""Resolve the exact Devils opponent on the PrizePicks NHL board."""

from copy import deepcopy

import pytest

from sports.new_sports import entities, identity, settle

NOW = "2026-12-15T03:28:00+00:00"
START = "2026-12-16T00:00:00+00:00"


def matchup():
    games = [
        {
            "id": 2026020539,
            "gameState": "FUT",
            "startTimeUTC": START,
            "awayTeam": {"id": 3, "abbrev": "NYR", "commonName": {"default": "Rangers"}},
            "homeTeam": {"id": 1, "abbrev": "NJD", "commonName": {"default": "Devils"}},
        }
    ]
    (event,) = entities.schedule({"games": games}, "nhl", NOW)
    offer = {
        "sport": "nhl",
        "platform": "prizepicks",
        "team": "NYR",
        "opponent": "NJ",
        "teams": ["NYR", "NJ"],
        "team_name": "Rangers",
        "opponent_name": "New Jersey Devils",
        "start": START,
        "player_id": "nhl:prizepicks:218657",
        "event_id": "nhl:prizepicks:204518",
        "player": "Adam Fox",
    }
    roster = [
        {"id": "nhl:nhl:8479323", "name": "Adam Fox", "sport": "nhl", "team_id": 3, "observed_at": NOW},
        {"id": "nhl:nhl:8482109", "name": "Alexis Lafrenière", "sport": "nhl", "team_id": 3, "observed_at": NOW},
    ]
    return offer, event, roster


@pytest.mark.parametrize("cached", [False, True])
def test_exact_official_name_and_current_roster(cached):
    offer, event, roster = matchup()
    memo = {} if cached else None
    for idx, player_id in enumerate(["218657", "59488"]):
        current = dict(offer, player_id="nhl:prizepicks:" + player_id, player=roster[idx]["name"])
        match = identity.resolve(current, [event], roster, now=NOW, memo=memo)
        assert match["resolved"] and match["event_id"] == event["id"] and match["player_id"] == roster[idx]["id"]
        assert match["team_id"] == 3 and match["opponent_id"] == 1
        assert settle.identity_problem(current, match, at=NOW) is None
        assert identity.resolve(dict(current, opponent_name=None), [event], roster, now=NOW, memo=memo)["resolved"]
    native = dict(offer, opponent="NJD", teams=["NYR", "NJD"])
    assert identity.resolve(native, [event], roster, now=NOW, memo=memo)["resolved"]


@pytest.mark.parametrize(
    "case",
    [
        "incorrect_code",
        "incorrect_id",
        "different_league",
        "wrong_name",
        "other_book",
        "bad_label",
        "unknown_match",
        "wrong_player_team",
        "wrong_team_tag",
        "no_player",
        "stale",
        "future",
        "conflict",
        "ambiguous",
        "duplicate_name",
        "missing_id",
        "not_scheduled",
        "wrong_start",
    ],
)
def test_refuse_incomplete_or_conflicting_alias(case):
    offer, event, roster = matchup()
    events = [event]
    if case == "incorrect_code":
        event["teams"][1]["aliases"][0] = "NJC"
    if case == "incorrect_id":
        event["teams"][1]["id"] = 8
    if case == "different_league":
        event["source"] = "espn"
    if case == "wrong_name":
        event["teams"][1]["aliases"][1] = "New Club"
    if case == "other_book":
        offer["platform"] = "underdog"
    if case == "bad_label":
        offer["opponent_name"] = "Other Devils"
    if case == "unknown_match":
        offer["teams"] = ["NYR", "OT"]
    if case == "wrong_player_team":
        roster[0]["team_id"] = 1
    if case == "wrong_team_tag":
        offer["team"] = "ZZ"
        offer["teams"] = ["ZZ", "NJ"]
    if case == "no_player":
        roster.pop(0)
    if case == "stale":
        roster[0]["observed_at"] = "2026-12-14T18:00:00+00:00"
    if case == "future":
        roster[0]["observed_at"] = START
    if case == "conflict":
        other = deepcopy(event)
        other["teams"][1] = {"id": 40, "aliases": ["NJ", "Other"]}
        other["id"] = "nhl:nhl:111"
        events.append(other)
    if case == "ambiguous":
        events.append(dict(event, id="nhl:nhl:another"))
    if case == "duplicate_name":
        roster.append(dict(roster[0], id="nhl:nhl:999"))
    if case == "missing_id":
        offer.pop("player_id")
    if case == "not_scheduled":
        event["status"] = "live"
    if case == "wrong_start":
        event["start"] = "2026-12-16T01:00:00+00:00"
    for memo in (None, {}):
        assert not identity.resolve(offer, events, roster, now=NOW, memo=memo)["resolved"]


@pytest.mark.parametrize("short,code,club,nick", [("LA", "LAK", 26, "Kings"), ("SJ", "SJS", 28, "Sharks"), ("TB", "TBL", 14, "Lightning")])
def test_a_club_with_a_short_book_code_resolves_against_the_devils(short, code, club, nick):
    """Jan 1, 2027: every LA player at home to New Jersey stood without a game log, PrizePicks says LA and the NHL LAK."""
    offer, event, roster = matchup()
    (event,) = entities.schedule({"games": [{"id": 2026020665, "gameState": "FUT", "startTimeUTC": START,
        "awayTeam": {"id": 1, "abbrev": "NJD", "commonName": {"default": "Devils"}},
        "homeTeam": {"id": club, "abbrev": code, "commonName": {"default": nick}}}]}, "nhl", NOW)
    player = dict(roster[0], team_id=club)
    offer = dict(offer, team=short, teams=["NJ", short], team_name=nick)
    for memo in (None, {}):
        got = identity.resolve(offer, [event], [player], now=NOW, memo=memo)
        assert got["resolved"] and got["player_id"] == player["id"] and got["event_id"] == event["id"]
        assert settle.identity_problem(offer, got, at=NOW) is None
    for bad in (dict(offer, team="XX", teams=["NJ", "XX"], team_name="Nobody"), dict(offer, opponent_name="New York Rangers")):
        assert not identity.resolve(bad, [event], [player], now=NOW)["resolved"]
    other = deepcopy(event)
    other["id"], other["teams"] = "nhl:nhl:2026020999", [dict(event["teams"][0], id=77, aliases=["ZZZ", short]), dict(event["teams"][1], id=78, aliases=["YYY"])]
    assert not identity.resolve(offer, [event, other], [player], now=NOW)["resolved"]      # the code also names another club: never guessed
