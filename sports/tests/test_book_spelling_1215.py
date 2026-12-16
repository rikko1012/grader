"""Pregame book identity examples from Dec 15. Only local fixture clocks are used."""

from copy import deepcopy

import pytest

from sports.new_sports import identity, settle

AT = "2026-12-15T08:07:14+00:00"
OLD = "2026-12-15T01:00:00+00:00"
START = "2026-12-16T00:00:00+00:00"
LATER = "2026-12-16T01:00:00+00:00"

# Named book side + current official ID/tag/nickname, and the opposing side.
GAMES = {
    "TB": (
        2026020540,
        ("TB", "PIT"),
        "Tampa Bay Lightning",
        "Pittsburgh Penguins",
        (14, "TBL", "Lightning"),
        (5, "PIT", "Penguins"),
    ),
    "SEA": (
        2026020543,
        ("SEA", "NSH"),
        "Seattle Kraken",
        "Nashville Predators",
        (55, "SEA", "Kraken"),
        (18, "NSH", "Predators"),
    ),
    "BOS": (
        2026020536,
        ("FLA", "BOS"),
        "Boston Bruins",
        "Florida Panthers",
        (6, "BOS", "Bruins"),
        (13, "FLA", "Panthers"),
    ),
    "CGY": (
        2026020537,
        ("CGY", "BUF"),
        "Calgary Flames",
        "Buffalo Sabres",
        (20, "CGY", "Flames"),
        (7, "BUF", "Sabres"),
    ),
    "DUKE": (
        401909570,
        ("CAMP", "DUKE"),
        "Duke Blue Devils",
        "Campbell Fighting Camels",
        ("150", "DUKE", "Blue Devils"),
        ("2097", "CAM", "Fighting Camels"),
    ),
    "RUTG": (
        401926136,
        ("SPC", "RUTG"),
        "Rutgers Scarlet Knights",
        "Saint Peter's Peacocks",
        ("164", "RUTG", "Scarlet Knights"),
        ("2612", "SPU", "Peacocks"),
    ),
}
CASES = [
    ("TB", 204520, 348301, "Jeff Viel", "F", 8479705, "Jeffrey Viel", "L"),
    ("SEA", 204732, 268019, "Freddy Gaudreau", "F", 8477919, "Frederick Gaudreau", "C"),
    (
        "SEA",
        201680,
        "5ed314a1-da46-48ba-af0c-f2e7b3b65cb6",
        "Freddy Gaudreau",
        "C",
        8477919,
        "Frederick Gaudreau",
        "C",
    ),
    (
        "CGY",
        201674,
        "636eaa1b-e2d3-4614-937d-bdcbd8d65eb3",
        "Jacob Middleton",
        "D",
        8478136,
        "Jake Middleton",
        "D",
    ),
    ("BOS", 201676, "121de35d-d4f0-4ca1-a801-8bed7807c99d", "William Borgen", "D", 8478840, "Will Borgen", "D"),
    ("DUKE", 204589, 274124, "Patrick Ngongba II", "C", 4873209, "Patrick Ngongba II", "C"),
    ("DUKE", 204589, 360447, "Joaquim Boumtje Boumtje", "F-C", 5347090, "Joaquim Boumtje Boumtje", "C"),
    ("DUKE", 204589, 360448, "John Blackwell", "G", 5103630, "John Blackwell", "G"),
    (
        "DUKE",
        209586,
        "3b22da9d-f74a-42a9-ba97-248494519502",
        "Patrick Ngongba",
        "C",
        4873209,
        "Patrick Ngongba II",
        "C",
    ),
    (
        "RUTG",
        224868,
        "ea7e46b9-29bb-4b3d-abfa-6f7dc218335b",
        "Darren Buchanan",
        "G",
        5105402,
        "Darren Buchanan Jr.",
        "G",
    ),
]


@pytest.fixture(params=CASES, ids=lambda x: f"{x[0]}-{x[2]}")
def records(request):
    club, game, pid, name, role, oid, official, position = request.param
    gid, pair, title, other, team, rival = GAMES[club]
    sport, source = ("cbb", "espn") if club in ("DUKE", "RUTG") else ("nhl", "nhl")
    start = LATER if club == "SEA" else START
    if club == "RUTG":
        start = "2026-12-16T23:30:00+00:00"
    platform = "prizepicks" if isinstance(pid, int) else "underdog"
    offer = {
        "sport": sport,
        "platform": platform,
        "player_id": f"{sport}:{platform}:{pid}",
        "player": name,
        "role": role,
        "event_id": f"{sport}:{platform}:{game}",
        "team": club,
        "teams": list(pair),
        "team_name": team[2] if platform == "prizepicks" else title,
        "opponent": pair[1 - pair.index(club)],
        "match": " @ ".join(pair),
        "start": start,
    }
    if not (club == "DUKE" and platform == "prizepicks"):
        offer["opponent_name"] = other
    own = {"id": team[0], "aliases": [team[1], team[2]]}
    opp = {"id": rival[0], "aliases": [rival[1], rival[2]]}
    if sport == "cbb":
        own["aliases"].append(title)
        opp["aliases"].append(other)
    ordered = [own, opp] if sport == "cbb" or pair[0] == club else [opp, own]
    event = {
        "sport": sport,
        "source": source,
        "id": f"{sport}:{source}:{gid}",
        "start": start,
        "status": "scheduled",
        "observed_at": AT,
        "teams": ordered,
    }
    player = {
        "sport": sport,
        "id": f"{sport}:{source}:{oid}",
        "name": official,
        "role": position,
        "team_id": team[0],
        "observed_at": AT,
    }
    return offer, event, player


@pytest.mark.parametrize("warm", [False, True])
def test_match_and_prove_exact_keys_only(records, warm):
    offer, event, player = records
    events, players, memo = [event], [player], {} if warm else None

    def match(**changes):
        return identity.resolve({**offer, **changes}, events, players, now=AT, memo=memo)

    result = match()
    assert result["resolved"] and result["event_id"] == event["id"] and result["player_id"] == player["id"]
    assert result["team_id"] == player["team_id"]
    assert result["proof"]["provider_event_id"] == offer["event_id"]
    assert result["proof"]["provider_player_id"] == offer["player_id"]
    assert settle.identity_problem(offer, result, at=AT) is None
    for change in [
        {"player_id": offer["player_id"] + "9"},
        {"event_id": "other:source:1"},
        {"event_id": offer["event_id"] + "bad"},
        {"platform": "other"},
        {"player": offer["player"] + " Jr."},
        {"role": "X"},
        {"match": "wrong"},
        {"team": "wrong"},
        {"team_name": "wrong"},
        {"opponent": "wrong"},
        {"opponent_name": "wrong"},
        {"teams": offer["teams"][::-1]},
        {"teams": []},
        {"start": "2026-12-16T02:00:00+00:00"},
    ]:
        assert not match(**change)["resolved"], change
    assert match() == result


@pytest.mark.parametrize("warm", [False, True])
def test_reject_conflicting_or_unavailable_authority(records, warm):
    offer, event, player = records

    def resolve(events, players):
        return identity.resolve(offer, events, players, now=AT, memo={} if warm else None)

    for change in [
        {"id": player["id"] + "0"},
        {"name": player["name"] + " Jr."},
        {"team_id": 9999},
        {"role": "X"},
        {"observed_at": OLD},
        {"observed_at": START},
        {"event_id": event["id"] + "9"},
    ]:
        assert not resolve([event], [{**player, **change}])["resolved"], change
    for change in [
        {"id": event["sport"] + ":other:99"},
        {"source": "other"},
        {"status": "live"},
        {"observed_at": OLD},
        {"observed_at": START},
        {"start": AT},
        {"teams": event["teams"][::-1]},
    ]:
        assert not resolve([{**event, **change}], [player])["resolved"], change
    for index in [0, 1]:
        for field, value in [
            ("id", 9999),
            ("aliases", ["XYZ"]),
            ("aliases", event["teams"][index]["aliases"][:1]),
        ]:
            broken = deepcopy(event)
            broken["teams"][index][field] = value
            assert not resolve([broken], [player])["resolved"]
    assert not resolve([event], [])["resolved"]
    duplicate = {**event, "id": event["id"] + "1"}
    assert resolve([event, duplicate], [player])["reason"] == "ambiguous_identity"
    for alias in offer["teams"]:
        other = {**duplicate, "teams": [{"id": 9999, "aliases": [alias]}, {"id": 9998, "aliases": ["OTH"]}]}
        assert not resolve([event, other], [player])["resolved"]
    for name in {offer["player"], player["name"]}:
        other = {**player, "id": player["id"] + "1", "name": name}
        assert resolve([event], [player, other])["reason"] == "ambiguous_identity"
        assert not resolve([event], [other])["resolved"]
