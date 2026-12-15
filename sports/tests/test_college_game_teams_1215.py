"""Only the home team has props in this Ohio State vs Stony Brook feed."""

from copy import deepcopy

import pytest

from sports.new_sports import identity, offers, settle

AT = "2026-12-15T10:00:00+00:00"
START = "2026-12-15T23:00:00+00:00"


def fixture(sport="cbb"):
    def link(kind, uid):
        return {"data": {"type": kind, "id": uid}}

    prefix = "NCAAMB" if sport == "cbb" else "NCAAFB"
    league = offers.PP_LEAGUES[sport]
    game = {
        "type": "game",
        "id": "204583",
        "attributes": {
            "start_time": START,
            "metadata": {
                "game_info": {"teams": {"away": {"abbreviation": "STON"}, "home": {"abbreviation": "OSU"}}}
            },
        },
        "relationships": {"away_team_data": link("team", "1865"), "home_team_data": link("team", "1595")},
    }
    player = {
        "type": "new_player",
        "id": "290367",
        "attributes": {
            "name": "Amare Bynum",
            "market": "Ohio State",
            "team_name": "Buckeyes",
            "team": "OSU",
            "league_id": league,
            "position": "F",
            "combo": False,
        },
        "relationships": {"team_data": link("team", "1595")},
    }
    prop = {
        "type": "projection",
        "id": "9091",
        "attributes": {
            "description": "STON",
            "stat_type": "Points" if sport == "cbb" else "Pass Yards",
            "line_score": 14.5,
            "odds_type": "standard",
            "status": "pre_game",
            "start_time": START,
            "allowed_wager_types": "under_or_over",
            "projection_type": "Single Stat",
        },
        "relationships": {
            "game": link("game", "204583"),
            "league": link("league", str(league)),
            "new_player": link("new_player", "290367"),
            "duration": link("duration", "11"),
        },
    }
    away = {
        "type": "team",
        "id": "1865",
        "attributes": {
            "ppid": prefix + "_team_away",
            "market": "Stony Brook",
            "name": "Seawolves",
            "abbreviation": "STON",
        },
    }
    home = {
        "type": "team",
        "id": "1595",
        "attributes": {
            "ppid": prefix + "_team_home",
            "market": "Ohio State",
            "name": "Buckeyes",
            "abbreviation": "OSU",
        },
    }
    return {
        "data": [prop],
        "included": [
            game,
            player,
            away,
            home,
            {"type": "duration", "id": "11", "attributes": {"name": "Full"}},
        ],
    }


def read(body, sport="cbb"):
    (row,) = offers.prizepicks(body, sport, AT)["offers"]
    return row


def test_game_teams_resolve_only_with_exact_pregame_evidence(monkeypatch):
    monkeypatch.delenv("SPORTS_PP_COLLEGE_GAME_TEAMS", raising=False)
    offer = read(fixture())
    assert offer["opponent_name"] == "Stony Brook Seawolves"
    event = {
        "sport": "cbb",
        "source": "espn",
        "id": "cbb:espn:401916322",
        "start": START,
        "status": "scheduled",
        "observed_at": AT,
        "teams": [
            {"id": "194", "aliases": ["OSU", "Ohio State Buckeyes", "Buckeyes"]},
            {"id": "2619", "aliases": ["STBK", "Stony Brook Seawolves", "Seawolves"]},
        ],
    }
    player = {
        "sport": "cbb",
        "id": "cbb:espn:5196946",
        "name": "Amare Bynum",
        "observed_at": AT,
        "team_id": "194",
        "role": "F",
    }
    for memo in (None, {}):
        proof = identity.resolve(offer, [event], [player], now=AT, memo=memo)
        assert proof["resolved"] and proof["player_id"] == player["id"]
        assert settle.identity_problem(offer, proof, at=AT) is None
    other = deepcopy(event)
    other["id"] = "cbb:espn:999"
    other["teams"] = [{"id": "999", "aliases": ["STON"]}, {"id": "198", "aliases": ["DUKE"]}]
    assert not identity.resolve(offer, [event, other], [player], now=AT)["resolved"]
    assert not identity.resolve(offer, [event], [{**player, "team_id": "2619"}], now=AT)["resolved"]
    assert not identity.resolve(offer, [{**event, "start": "2026-12-15T20:00:00Z"}], [player], now=AT)[
        "resolved"
    ]
    monkeypatch.setenv("SPORTS_PP_COLLEGE_GAME_TEAMS", "0")
    old = read(fixture())
    assert "opponent_name" not in old
    assert not identity.resolve(old, [event], [player], now=AT)["resolved"]
    assert {k: v for k, v in offer.items() if k != "opponent_name"} == old


@pytest.mark.parametrize("sport", ["cbb", "cfb"])
def test_relationships_follow_both_sides_of_the_game(sport):
    body = fixture(sport)
    assert read(body, sport)["opponent_name"] == "Stony Brook Seawolves"
    g = body["included"][0]
    sides = g["attributes"]["metadata"]["game_info"]["teams"]
    sides["home"], sides["away"] = sides["away"], sides["home"]
    refs = g["relationships"]
    refs["home_team_data"], refs["away_team_data"] = refs["away_team_data"], refs["home_team_data"]
    assert read(body, sport)["opponent_name"] == "Stony Brook Seawolves"


@pytest.mark.parametrize(
    "bad",
    [
        "person",
        "home",
        "away",
        "wrong_sport",
        "opponent",
        "time",
        "duplicate",
        "duplicate_player",
        "missing",
        "wrong_type",
        "different_game",
        "name",
        "malformed",
        "same_id",
        "wrong_order",
    ],
)
def test_reject_incomplete_or_ambiguous_relationships(bad):
    body = fixture()
    game, player, away, home, _ = body["included"]
    if bad == "person":
        player["relationships"]["team_data"]["data"]["id"] = "1865"
    if bad == "home":
        home["attributes"]["market"] = "Other"
    if bad == "away":
        away["attributes"]["abbreviation"] = "STBK"
    if bad == "wrong_sport":
        away["attributes"]["ppid"] = "NFL_team_away"
    if bad == "opponent":
        body["data"][0]["attributes"]["description"] = "UNLISTED"
    if bad == "time":
        game["attributes"]["start_time"] = "2026-12-15T22:00:00Z"
    if bad == "duplicate":
        body["included"].append(deepcopy(away))
    if bad == "duplicate_player":
        body["included"].append(deepcopy(player))
    if bad == "missing":
        del game["relationships"]["away_team_data"]
    if bad == "wrong_type":
        game["relationships"]["home_team_data"]["data"]["type"] = "league"
    if bad == "different_game":
        body["included"].append(deepcopy(game))
    if bad == "name":
        away["attributes"]["name"] = ""
    if bad == "malformed":
        game["relationships"]["away_team_data"] = 7
    if bad == "same_id":
        game["relationships"]["away_team_data"]["data"]["id"] = "1595"
    if bad == "wrong_order":
        game["relationships"]["home_team_data"], game["relationships"]["away_team_data"] = (
            game["relationships"]["away_team_data"],
            game["relationships"]["home_team_data"],
        )
    assert "opponent_name" not in read(body)


def test_linked_team_cannot_override_conflicting_player_labels():
    body = fixture()
    for uid, school in [("4901", "Stony Brook"), ("4902", "Other")]:
        player = deepcopy(body["included"][1])
        player["id"] = uid
        player["attributes"].update(team="STON", market=school, team_name="Seawolves")
        player["relationships"]["team_data"]["data"]["id"] = "1865"
        prop = deepcopy(body["data"][0])
        prop["id"] = "p" + uid
        prop["attributes"].update(description="OSU", is_promo=True)
        prop["relationships"]["new_player"]["data"]["id"] = uid
        body["included"].append(player)
        body["data"].append(prop)
    assert "opponent_name" not in read(body)
    body["data"].pop()
    assert read(body)["opponent_name"] == "Stony Brook Seawolves"


@pytest.mark.parametrize("sport", ["cbb", "cfb"])
@pytest.mark.parametrize("teams_first", [False, True])
def test_shared_feed_and_direct_capture_agree(tmp_path, monkeypatch, sport, teams_first):
    from datetime import datetime
    import json

    from sports import pp_slate
    from sports.new_sports import quotes

    monkeypatch.setattr(pp_slate, "enabled", lambda: True)
    monkeypatch.setattr(quotes, "sched_on", lambda: True)
    monkeypatch.setattr(quotes, "record_quote_history", lambda *a, **k: {"state": "ok"})
    monkeypatch.delenv("SPORTS_PP_COLLEGE_GAME_TEAMS", raising=False)
    ts = datetime.fromisoformat(AT).timestamp()
    payload = fixture(sport)
    payload["included"].append({"type": "league", "id": str(offers.PP_LEAGUES[sport]), "attributes": {}})
    payload["meta"] = {"current_page": 1, "total_pages": 1, "total_count": 1}
    payload["included"].sort(key=lambda r: (r["type"] == "team") != teams_first)
    for record in payload["included"]:
        if record["type"] == "team":
            record["attributes"]["not_for_cache"] = "do not persist"

    def shared_download(path):
        raw = json.dumps(payload).encode()
        return pp_slate.save_stream(path, (raw[i : i + 67] for i in range(0, len(raw), 67)), ts)

    run = quotes.combined(tmp_path, clock=lambda: ts + 10, reader=shared_download)
    assert run["status"] == "captured"
    board = json.loads((tmp_path / sport / "offers.json").read_text())
    (item,) = board["offers"]
    assert item.get("opponent_name") == "Stony Brook Seawolves"
    assert item == read(payload, sport)
    with pp_slate.Current(tmp_path / pp_slate.FILE, now=ts + 15) as snap:
        assert "not_for_cache" not in json.dumps(snap.league(offers.PP_LEAGUES[sport]))
        assert snap.league(offers.PP_LEAGUES["nhl"])["included"] == []


@pytest.mark.parametrize("problem", ["missing", "wrong_sport", "duplicate", "too_long"])
def test_shared_capture_refuses_ambiguous_college_team(tmp_path, problem):
    from datetime import datetime
    import json

    from sports import pp_slate

    ts = datetime.fromisoformat(AT).timestamp()
    body = fixture()
    lid = offers.PP_LEAGUES["cbb"]
    body["included"].append({"type": "league", "id": str(lid), "attributes": {}})
    body["meta"] = {"current_page": 1, "total_pages": 1, "total_count": 1}
    team = body["included"][2]
    if problem == "duplicate":
        body["included"].append(deepcopy(team))
    elif problem == "missing":
        del team["attributes"]["ppid"]
    elif problem == "wrong_sport":
        team["attributes"]["ppid"] = "NCAAFB_team_away"
    else:
        team["attributes"]["ppid"] = "NCAAMB_team_" + "a" * 201

    path = tmp_path / pp_slate.FILE
    pp_slate.save_stream(path, [json.dumps(body).encode()], ts, wanted={lid})
    with pp_slate.Current(path, now=ts + 1) as snap:
        assert "opponent_name" not in read(snap.league(lid))
