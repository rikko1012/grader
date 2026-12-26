"""Keep aliases out unless current position, full name and a historical ESPN ID agree."""
from contextlib import closing
import json
import sqlite3
import time
import zlib

import pytest

from sports import listed, listed_defense as ld, listed_research as lr
from sports.tests.test_listed_defense_1213 import same_name
from sports.tests.test_period_inventory_1213 import NOW, game_db


def market(kicker=False):
    who, team, role, stat, label = (
        ("Riley Patterson", "WAS", "K", "field_goals", "FG Made") if kicker else
        ("Byron Murphy", "MIN", "CB", "tackles", "Tackles + Assists")
    )
    return listed.make_row("quote", NOW + 3600, "event", "native", who, team, "DET", role,
                           stat, label, "full_game", 1.5, True, True)


def roster(kicker=False):
    name, pid, club, pos = (
        ("Riley Patterson", "4243371", "WSH", "PK") if kicker else
        ("Byron Murphy Jr.", "4038999", "MIN", "CB")
    )
    athlete = dict(displayName=name, id=pid, position=dict(abbreviation=pos),
                   status=dict(type="active", name="Active"))
    return dict(status="success", timestamp=listed.iso(NOW-30), team=dict(abbreviation=club, id="16"),
                athletes=[dict(position="defense", items=[] if kicker else [athlete]),
                          dict(position="specialTeam", items=[athlete] if kicker else [])])


def cached(tmp_path, data):
    path = tmp_path / "cache.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE kv(bucket,name,at,data)")
        db.execute("INSERT INTO kv VALUES('espn:roster','nfl:16',?,?)",
                   (NOW-10, zlib.compress(json.dumps(data).encode())))
    return ld.read(path, NOW, publish_ttl=lr.CACHE_AGE, include_offense=True)


@pytest.mark.parametrize("kicker", [False, True])
@pytest.mark.parametrize("mode", ["expired", "future", "no_stamp", "inactive", "practice", "position",
                                  "injured", "duplicate", "surname", "no_status", "group", "failed"])
def test_exact_active_role_only(tmp_path, kicker, mode):
    data = roster(kicker)
    group = data["athletes"][int(kicker)]
    person = group["items"][0]
    if mode == "expired":
        data["timestamp"] = listed.iso(NOW-43200+lr.CACHE_AGE-1)
    if mode == "future":
        data["timestamp"] = listed.iso(NOW+1)
    if mode == "no_stamp":
        del data["timestamp"]
    if mode == "inactive":
        person["active"] = False
    if mode == "practice":
        person["status"]["type"] = "practice-squad"
    if mode == "position":
        person["position"]["abbreviation"] = "P" if kicker else "DB"
    if mode == "injured":
        data["athletes"].append(dict(position="injuredReserveOrOut", items=[group["items"].pop()]))
    if mode == "duplicate":
        data["athletes"].append(dict(position="practiceSquad", items=[dict(person, id="88")]))
    if mode == "surname":
        person["displayName"] = "Patterson" if kicker else "Murphy"
    if mode == "no_status":
        del person["status"]
    if mode == "group":
        data["athletes"].append(dict(position=group["position"], items=[]))
    if mode == "failed":
        data["status"] = "error"
    assert cached(tmp_path, data) == ()


def test_only_the_on_club_corner_can_resolve_a_namesake(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_NFL_DEFENSE_ID_1213", "1")
    row = market()
    current = cached(tmp_path, roster())
    with closing(game_db(tmp_path / "games.db")) as db:
        same_name(db)

        def match(r, proof=current):
            return lr.identities(db, "nfl", [r], NOW, rosters=proof)[1].get(lr.binding("nfl", r))

        assert match(row) == "4038999"
        assert match(row, ()) is None
        assert match(row, (("MIN", "byron murphy jr.", "corner", "4570040"),)) is None
        for stat, title in [("tackles", "Tackles+Ast"), ("sacks", "Sacks"), ("defensive_ints", "Defensive INTs"),
                            ("defensive_assists", "Assists"), ("solo_tackles", "Solo Tackles")]:
            good = list(row)
            good[4] = "Byron Murphy Jr."
            good[8:10] = [stat, title]
            assert match(good) == "4038999"
        for i, value in [(4, "Byron Murphy II"), (4, "Murphy"), (5, "SEA"), (7, "DB"), (9, "Sacks"),
                         (10, "first_half"), (14, 1)]:
            bad = list(row)
            bad[i] = value
            assert match(bad) is None
        monkeypatch.setenv("SPORTS_NFL_DEFENSE_ID_1213", "0")
        assert match(row) is None
        monkeypatch.setenv("SPORTS_NFL_DEFENSE_ID_1213", "1")
        db.execute("UPDATE sports_game_games SET away_abbr='MIN'")
        assert match(row) is None


def test_kicker_requires_exact_previous_id_and_visible_transfer_note(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_NFL_NEW_CLUB_HISTORY", "1")
    row = market(True)
    current = cached(tmp_path, roster(True))
    for i, value in [(4, "Patterson"), (7, "P"), (8, "rush_yds"), (9, "Kicking Points"),
                     (10, "q1"), (14, 1)]:
        bad = list(row)
        bad[i] = value
        assert not ld.confirms_move(bad, "WSH", "4243371", current)
    assert not ld.confirms_move(row, "WSH", "42", current)
    assert not ld.confirms_move(row, "BAL", "4243371", current)
    with closing(game_db(tmp_path / "games.db")) as db:
        db.execute("UPDATE sports_game_games SET league='nfl', away_abbr='BAL', home_abbr='DEN'")
        db.execute("UPDATE sports_game_players SET league='nfl', player_key='riley patterson', "
                   "player='Riley Patterson', athlete_id='4243371', stats=?",
                   (json.dumps({"kicking.fieldGoalsMade": 2}),))
        db.execute("CREATE TABLE sports_game_teams(league,event_id,team_id,opp_id,stats)")

        def run(proof):
            return lr.compute(db, "nfl", [row], NOW, time.monotonic()+2, rosters=proof)

        assert not run(())
        pid, history, estimate = run(current)[lr.binding("nfl", row)]
        assert pid == "4243371" and len(history) >= 3
        assert estimate["previous_clubs_only"] is True
        monkeypatch.setenv("SPORTS_NFL_NEW_CLUB_HISTORY", "0")
        assert not run(current)
        monkeypatch.setenv("SPORTS_NFL_NEW_CLUB_HISTORY", "1")
        db.execute("UPDATE sports_game_players SET played=0 WHERE event_id NOT IN ('1','2')")
        assert not run(current)
