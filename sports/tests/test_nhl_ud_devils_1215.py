"""Underdog's NYR @ NJ offer must prove the ordered team pair before using the official roster."""

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from sports.new_sports import discover, entities, identity, settle, underdog

NOW = "2026-12-15T06:04:30+00:00"
START = "2026-12-16T00:00:00+00:00"


def fixture(nj_home=True, own_nj=True):
    # Real provider keys and game IDs from the saved Dec 15 board. The source
    # response clocks and roster observations are local fixtures only.
    src = Path(__file__).parent / "fixtures/new_sports_shadow_1211/ud_nhl_real_1211.json"
    body = json.loads(src.read_text(encoding="utf-8"))
    teams = ["NYR", "NJ"] if nj_home else ["NJ", "NYR"]
    names = {"NJ": "New Jersey Devils", "NYR": "New York Rangers"}
    team = "NJ" if own_nj else "NYR"
    game = body["games"][0]
    game.update(
        id=201677,
        scheduled_at=START,
        abbreviated_title=" @ ".join(teams),
        full_team_names_title=" @ ".join(names[t] for t in teams),
    )
    person = body["players"][0]
    player_id = "c230d888-d71c-4098-82df-3b1ac866de40" if own_nj else "702d1f8f-8236-4ae5-bcfb-c4aeb07992e9"
    pid = "nhl:nhl:8478414" if own_nj else "nhl:nhl:8479323"
    name = "Timo Meier" if own_nj else "Adam Fox"
    tid = game["home_team_id" if teams.index(team) else "away_team_id"]
    person.update(id=player_id, team_id=tid, first_name=name.split()[0], last_name=name.split()[1])
    body["appearances"][0].update(match_id=201677, team_id=tid, player_id=player_id)
    body["over_under_lines"][0]["over_under"]["appearance_stat"]["match_id"] = 201677
    (offer,) = underdog.parse(body, "nhl", NOW)["offers"]
    raw = {"id": 2026020539, "gameState": "FUT", "startTimeUTC": START}
    for t, slot in zip(teams, ["awayTeam", "homeTeam"]):
        raw[slot] = {
            "id": 1 if t == "NJ" else 3,
            "abbrev": "NJD" if t == "NJ" else "NYR",
            "commonName": {"default": names[t].split()[-1]},
        }
    (event,) = entities.schedule({"games": [raw]}, "nhl", NOW)
    player = {"id": pid, "sport": "nhl", "team_id": 1 if own_nj else 3, "name": name, "observed_at": NOW}
    return offer, event, player, raw


@pytest.mark.parametrize("nj_home", [True, False])
@pytest.mark.parametrize("own_nj", [True, False])
def test_devils_home_away_and_both_players(nj_home, own_nj):
    o, e, p, _ = fixture(nj_home, own_nj)
    events, players = [e], [p]
    for memo in (None, {}):
        for _ in range(2):
            proof = identity.resolve(o, events, players, now=NOW, memo=memo)
            assert proof["resolved"] and proof["event_id"] == e["id"] and proof["player_id"] == p["id"]
            assert proof["team_id"] == p["team_id"] and proof["opponent_id"] == (3 if own_nj else 1)
            assert settle.identity_problem(o, proof, at=NOW) is None
        # The order-sensitive provider title is part of the memo key.
        assert not identity.resolve(dict(o, match="Other"), events, players, now=NOW, memo=memo)["resolved"]
    assert "nj" not in identity.team_keys(e, e["teams"][int(nj_home)])


@pytest.mark.parametrize("own_nj", [True, False])
@pytest.mark.parametrize(
    "case",
    [
        "wrong_index",
        "wrong_reported_order",
        "wrong_event",
        "same_code",
        "wrong_provider",
        "wrong_namespace",
        "missing_name",
        "opposing_label",
        "right_name_wrong_id",
        "nickname",
        "other_nickname",
        "unknown_player",
        "wrong_team",
        "stale_roster",
        "stale_event",
        "late_observation",
        "not_scheduled",
        "post_start",
        "wrong_source",
        "wrong_start",
        "ambiguous_game",
        "ambiguous_player",
        "conflict_tag",
        "conflict_full",
        "other_pair",
    ],
)
def test_fail_closed(own_nj, case):
    o, e, p, _ = fixture(own_nj=own_nj)
    events, players, now = [e], [p], NOW
    if case == "wrong_index":
        e["teams"].reverse()
    if case == "wrong_reported_order":
        o["teams"].reverse()
    if case == "wrong_event":
        p["event_id"] = "nhl:nhl:another"
    if case == "same_code":
        o["teams"] = ["NJ", "NJ"]
    if case == "wrong_provider":
        o["platform"] = "different"
    if case == "wrong_namespace":
        o["event_id"] = "nhl:prizepicks:201677"
    if case == "missing_name":
        o.pop("team_name")
    if case == "opposing_label":
        o["opponent_name"] = "Unrelated name"
    if case == "right_name_wrong_id":
        e["teams"][1]["id"] = 9
    if case == "nickname":
        e["teams"][1]["aliases"][1] = "Other"
    if case == "other_nickname":
        e["teams"][0]["aliases"][1] = "Other"
    if case == "unknown_player":
        p["id"] = "nhl:espn:1"
    if case == "wrong_team":
        p["team_id"] = 3 if own_nj else 1
    if case == "stale_roster":
        p["observed_at"] = "2026-12-14T00:00:00+00:00"
    if case == "stale_event":
        e["observed_at"] = "2026-12-14T00:00:00+00:00"
    if case == "late_observation":
        p["observed_at"] = START
    if case == "not_scheduled":
        e["status"] = "live"
    if case == "post_start":
        now = START
    if case == "wrong_source":
        e["source"] = "espn"
    if case == "wrong_start":
        e["start"] = "2026-12-16T00:45:00+00:00"
    if case == "ambiguous_game":
        events.append(dict(e, id="nhl:nhl:another"))
    if case == "ambiguous_player":
        players.append(dict(p, id="nhl:nhl:999"))
    if case in ["conflict_tag", "conflict_full"]:
        other = deepcopy(e)
        other["teams"][1] = {"id": 99, "aliases": ["NJ" if case == "conflict_tag" else "New Jersey Devils"]}
        other["id"] = "nhl:nhl:conflict"
        events.append(other)
    if case == "other_pair":
        o["teams"] = ["SEA", "NJ"]
    for memo in (None, {}):
        assert not identity.resolve(o, events, players, now=now, memo=memo)["resolved"]


def test_one_team_board_still_finds_both_scheduled_teams(tmp_path, monkeypatch):
    o, _, _, game = fixture()
    start = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    game["startTimeUTC"] = o["start"] = start
    directory = tmp_path / "nhl"
    directory.mkdir()
    (directory / "underdog-offers.json").write_text(json.dumps({"offers": [o]}), encoding="utf-8")

    class Client:
        def get(self, url):
            assert "/score/" in url
            return json.dumps({"games": [game]})

    monkeypatch.setenv("SPORTS_ACTIVE_CALENDAR", "1")
    report = discover.batch("nhl", None, tmp_path, max_details=0, client=Client())
    assert report["events"] == 1
    assert report["rosters_fetched"] == 0
