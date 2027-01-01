"""NFL supporting data stays separate from scored prop results."""
import json
import sqlite3
from contextlib import closing

import pytest
from sports import listed, listed_nfl_context as support, listed_research as lr
from sports.tests.test_period_inventory_1213 import NOW, game_db


def make(pos="QB", title="Fantasy Points", stat=support.FANTASY):
    return listed.make_row("ud", NOW+10800, "game", "player", "Sam Game", "SEA", "DAL", pos, stat,
                           title, "full_game", 18.45, 1, 1)


def seed(path, vals):
    with closing(game_db(path/"games.db")) as db, db:
        db.execute("UPDATE sports_game_games SET league='nfl',home_abbr='DAL',away_abbr='SEA'")
        db.execute("UPDATE sports_game_players SET league='nfl',player_key='sam game',player='Sam Game',"
                   "athlete_id='344', stats=?", (json.dumps(vals),))
        db.execute("CREATE TABLE sports_game_teams(league,event_id,team_id,opp_id,stats)")
        db.execute("UPDATE sports_game_players SET stats='{}' WHERE event_id='2'")
    root = path/"new_sports"
    root.mkdir()
    return root


def generate(root, row, monkeypatch, now=NOW):
    for flag in ("SCOUT_PERIOD_LISTINGS", "SCOUT_PP_COMBINED", "SCOUT_UD_COMBINED"):
        monkeypatch.setenv(flag, "1")
    listed.write(root,"nfl","underdog",dict(v=1,league="nfl",book="underdog",at=now,rows=[row]))
    report = lr.run(root,now)
    assert report["nfl"] == 0
    d = json.loads((root/"listed-nfl-stats.json").read_bytes())
    assert not d["series"]
    return d.get("supporting",{})


@pytest.mark.parametrize("role,name,stats,expected", [
    ("QB","passer",{"passing.passingAttempts":32,"passing.passingYards":238,"passing.interceptions":0},
     [32,238,None,0,None,None]),
    ("WR","receiver",{"receiving.receivingTargets":8,"receiving.receptions":5,"receiving.receivingYards":55},
     [8,5,55,None,None,None]),
    ("RB","runner",{"rushing.rushingAttempts":15,"rushing.rushingYards":60,"receiving.receptions":0},
     [15,60,None,0,None,None]),
    ("SAF","defense",{"defensive.totalTackles":4,"defensive.sacks":0.5,"defensive.defensiveTouchdowns":1},
     [4,None,0.5,None,1])])
def test_research_fields_do_not_create_over_under_results(tmp_path, monkeypatch, role, name, stats, expected):
    row = make(role) if name!="defense" else make(role,"Anytime TD","rush_rec_td")
    root = seed(tmp_path,stats)
    item = generate(root,row,monkeypatch)[lr.binding("nfl",row)]
    assert item[:4] == ["344",name,"game","player"]
    assert item[4] and all(x[1:] == ["DAL",expected] for x in item[4])
    dates = {x[0] for x in item[4]}
    assert listed.iso(NOW-2*86400)[:10] not in dates
    assert listed.iso(NOW-5*86400)[:10] not in dates
    assert all(x < listed.iso(NOW)[:10] for x in dates)
    row[3]="changed"
    assert generate(root,row,monkeypatch,NOW+5)[lr.binding("nfl",row)][3] == "changed"
    monkeypatch.setenv("SPORTS_LISTED_NFL_BOXES","0")
    assert generate(root,row,monkeypatch,NOW+11)=={}


def test_shape_role_stat_period_guards():
    assert listed.stat_key("nfl","fantasy_points","Fantasy Points",False) == support.FANTASY
    for ix, value in ((7,"CB"), (8,"other"), (9,"Fantasy Score"), (10,"q1"), (3,None), (14,1)):
        r=make()
        r[ix]=value
        assert not support.kind(r)
    assert not support.row("passer",{"pass_att":True,"pass_td":-1,"pass_yds":float('nan')},
                           {}, "2026-11-05","DAL")


def test_a_supporting_row_beside_an_ordinary_prop_keeps_the_newest_games(tmp_path, monkeypatch):
    """Jan 1, 2027: the supporting pass reused the name of the newest-games map, so every full NFL pass ended in a TypeError."""
    monkeypatch.setenv("SCOUT_LISTED_NEWEST_1231", "1")
    for flag in ("SCOUT_PERIOD_LISTINGS", "SCOUT_PP_COMBINED", "SCOUT_UD_COMBINED"):
        monkeypatch.setenv(flag, "1")
    root = seed(tmp_path, {"passing.passingAttempts": 32, "passing.passingYards": 238, "passing.interceptions": 0})
    prop = make(title="Passing Yards", stat="pass_yds")
    listed.write(root, "nfl", "underdog", dict(v=1, league="nfl", book="underdog", at=NOW, rows=[make(), prop]))
    log = {}
    with closing(sqlite3.connect(tmp_path / "games.db")) as db:
        db.row_factory = sqlite3.Row
        out = lr.compute(db, "nfl", [make(), prop], NOW, lr.time.monotonic() + 10, supporting={}, log=log)
    key = lr.binding("nfl", prop)
    assert out[key][1] and log[key][0] == "344" and len(log[key][4]) == len(out[key][1])
    assert lr.run(root, NOW)["nfl"] == 1
