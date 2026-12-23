"""Trades may expose a verified player's history, never an inferred lineup."""

from contextlib import closing
import json, sqlite3, zlib, time

import pytest

from sports import listed, listed_defense as ld, listed_research as lr
from sports.tests.test_period_inventory_1213 import game_db, NOW


def market():
    return listed.make_row(
        "1",
        NOW + 3200,
        "e",
        "a",
        "One Player",
        "JAX",
        "PIT",
        "RB",
        "rush_yds",
        "Rush Yards",
        "full_game",
        8.5,
        True,
        1.08,
    )


def body():
    rd = dict(
        id="77",
        displayName="One Player",
        position={"abbreviation": "RB"},
        status={"type": "active", "name": "Active"},
    )
    return dict(
        status="success",
        timestamp=listed.iso(NOW - 55),
        team={"abbreviation": "JAX", "id": "30"},
        athletes=[dict(position="offense", items=[rd]), dict(position="defense", items=[])],
    )


def get_roster(tmp_path, d, at=NOW - 45):
    path = tmp_path / "cache.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE kv(bucket,name,at,data)")
        db.execute(
            "INSERT INTO kv VALUES('espn:roster','nfl:30',?,?)", (at, zlib.compress(json.dumps(d).encode()))
        )
    return ld.read(path, NOW, publish_ttl=lr.CACHE_AGE, include_offense=True)


@pytest.mark.parametrize(
    "bad",
    [
        "status",
        "expired",
        "missing_stamp",
        "future",
        "team",
        "same_name",
        "inactive",
        "practice",
        "position",
        "athlete",
        "no_active",
        "prefix",
    ],
)
def test_do_not_bridge_clubs_when_identity_or_current_role_is_unproved(tmp_path, monkeypatch, bad):
    d = body()
    person = d["athletes"][0]["items"][0]
    if bad == "expired":
        d["timestamp"] = listed.iso(NOW - 43200 + lr.CACHE_AGE - 1)
    if bad == "missing_stamp":
        d.pop("timestamp")
    if bad == "future":
        d["timestamp"] = listed.iso(NOW + 1)
    if bad == "status":
        d["status"] = "error"
    if bad == "team":
        d["team"]["abbreviation"] = "DEN"
    if bad == "same_name":
        d["athletes"][1]["items"].append(dict(person, id="999"))
    if bad == "practice":
        d["athletes"][0]["position"] = "practiceSquad"
    if bad == "inactive":
        person["status"]["type"] = "inactive"
    if bad == "position":
        person["position"]["abbreviation"] = "FB"
    if bad == "athlete":
        person["id"] = "92"
    if bad == "no_active":
        person["status"] = {}
    if bad == "prefix":
        person["displayName"] = "One Player Jr."
        monkeypatch.setenv("SPORTS_NFL_SUFFIX_1223", "0")     # on: the same ESPN id with its Jr. is him (test_names_1223)
    assert not ld.confirms_move(market(), "JAX", "77", get_roster(tmp_path, d))


def test_earlier_club_player_id_and_current_active_roster_required(tmp_path, monkeypatch):
    for flag in [
        "SPORTS_NFL_NEW_CLUB_HISTORY",
        "SCOUT_PERIOD_LISTINGS",
        "SCOUT_PP_COMBINED",
        "SCOUT_UD_COMBINED",
    ]:
        monkeypatch.setenv(flag, "1")
    with closing(game_db(tmp_path / "games.db")) as db, db:
        db.execute("UPDATE sports_game_games SET league='nfl',away_abbr='DEN',home_abbr='LV'")
        db.execute(
            "UPDATE sports_game_players SET league='nfl', stats=?", (json.dumps({"rushing.rushingYards": 14}),)
        )
        db.execute("CREATE TABLE sports_game_teams(league,event_id,team_id,opp_id,stats)")
        roster = get_roster(tmp_path, body())
        row = market()
        key = lr.binding("nfl", row)

        def solve(r):
            return lr.compute(db, "nfl", [row], NOW, time.monotonic() + 2, rosters=r)

        assert not solve(())
        exact = solve(roster)
        assert exact[key][0] == "77" and exact[key][2]["previous_clubs_only"] is True
        assert exact[key][2]["projection"] == 14
        db.execute("UPDATE sports_game_players SET athlete_id='88' WHERE event_id='1'")
        assert not solve(roster)
        db.execute("UPDATE sports_game_players SET athlete_id='77' WHERE event_id='1'")
    root = tmp_path / "new_sports"
    root.mkdir()
    listed.write(root, "nfl", "underdog", dict(v=1, league="nfl", book="underdog", at=NOW, rows=[row]))
    assert lr.run(root, NOW) == {"nfl": 1}
    assert lr.run(root, NOW + 1) == {"nfl": "current"}
    monkeypatch.setenv("SPORTS_NFL_NEW_CLUB_HISTORY", "0")
    assert lr.run(root, NOW + 2) == {"nfl": 0}
    assert not json.loads((root / "listed-nfl-stats.json").read_text())["series"]
