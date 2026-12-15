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
