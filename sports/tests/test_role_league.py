"""No offers, current prices, live feeds or settlement data required."""
from contextlib import closing
import json
import sqlite3

import pytest

from sports import role_league as rl

AT = 1796000000


@pytest.fixture
def db(tmp_path):
    with closing(sqlite3.connect(tmp_path / "games.db")) as con:
        con.executescript(rl.store.SCHEMA.format(REAL="REAL", ID="INTEGER PRIMARY KEY"))
        yield con


def game(db, eid, days=1, sport="nba"):
    start = AT - 86400 * days
    db.execute("""INSERT INTO sports_game_games
        (league,event_id,start,home_id,away_id,completed,season_type,state,box_source,ended_at,fetched_at)
        VALUES(?, ?, ?, '1','2',1,2,'post','full',?,?)""",
        (sport, eid, rl.listed.iso(start), rl.listed.iso(start + 300), rl.listed.iso(start + 400)))


def player(db, eid, pid, position, sport="nba", played=1, **stats):
    if sport == "nba":
        stats.setdefault("minutes", 25)
    db.execute("""INSERT INTO sports_game_players
        (league,event_id,athlete_id,team_id,opp_id,position,stats,played)
        VALUES(?,?,?,'1','2',?,?,?)""", (sport, eid, pid, position, json.dumps(stats), played))


def test_all_players_equal_weight_last_ten_per_market(tmp_path, db):
    for i in range(1, 12):
        game(db, str(i), i)
        player(db, str(i), "10", "G", points=i, **({"assists": 3} if i == 11 else {}))
    player(db, "1", "20", "G", points=0, assists=1)
    player(db, "1", "30", "F", points=28)
    player(db, "1", "40", "G", points=99, minutes=0)
    player(db, "1", "50", "G", points=99, played=0)
    player(db, "1", "60", None, points=9)
    db.execute("INSERT INTO sports_game_athletes (league,athlete_id,position,updated_at) VALUES('nba','60','F',?)",
               (rl.listed.iso(AT - 100),))
    game(db, "old", 366)
    player(db, "old", "70", "G", points=100)
    game(db, "later", 0)
    player(db, "later", "80", "G", points=100)
    db.commit()
    result = rl.build(tmp_path / "snap", "nba", AT)
    assert result["players"] == {"nba:player:espn:" + p: pos for p, pos in
                                 [("10", "G"), ("20", "G"), ("30", "F"), ("60", "F")]}
    markets = result["cohorts"]["G"]["markets"]
    assert markets["points|full_game"] == dict(avg=2.75, players=2, games=11)
    assert markets["assists|full_game"] == dict(avg=2, players=2, games=2)
    assert "points|q1" not in markets
    assert result["cohorts"]["F"]["markets"]["points|full_game"]["avg"] == 18.5
    json.dumps(result, allow_nan=False)


def test_nfl_no_inferred_zeros_and_correction(tmp_path, db, monkeypatch):
    game(db, "1", sport="nfl")
    player(db, "1", "8", "WR", "nfl", **{"receiving.receivingYards": 54, "receiving.receptions": 4})
    player(db, "1", "9", "WR", "nfl", **{"receiving.receptions": 0})
    player(db, "1", "10", "RB", "nfl", **{"receiving.receptions": 2})
    db.commit()
    root = tmp_path / "snap"
    result = rl.build(root, "nfl", AT)
    wr = result["cohorts"]["WR"]["markets"]
    assert wr["rec_yds|full_game"] == dict(avg=54, players=1, games=1)
    assert wr["rec|full_game"] == dict(avg=2, players=2, games=2)
    assert rl.build(root, "nba", AT) is None
    with monkeypatch.context() as mp:
        mp.setattr(rl, "_game", lambda *_: pytest.fail("warm cache re-read the box"))
        assert rl.build(root, "nfl", AT) == result
    db.execute("UPDATE sports_game_players SET stats=? WHERE athlete_id='8'",
               (json.dumps({"receiving.receptions": 6}),))
    db.execute("UPDATE sports_game_games SET fetched_at=?", (rl.listed.iso(AT - 10),))
    db.commit()
    assert rl.build(root, "nfl", AT)["cohorts"]["WR"]["markets"]["rec|full_game"]["avg"] == 3


def test_splits_require_reconciliation_and_cache_resumes(tmp_path, db, monkeypatch):
    root = tmp_path / "snap"
    game(db, "1")
    game(db, "2", 2)
    player(db, "1", "8", "G", points=2)
    player(db, "2", "8", "G", points=10)
    db.execute("UPDATE sports_game_games SET participants=1,n_plays=4,pbp_source='full'")
    db.commit()
    seen = []

    def plays(reader, sport, event):
        seen.append(event)
        if event == "2" and seen.count("2") == 1:
            raise TimeoutError()
        return [dict(play_id=str(i), period=i, seq=i, athletes='[{"id":"8"}]', type="Jump Shot", shooting=True,
                     scoring=i == 1, score_value=2, text="Jump Shot") for i in range(1, 5)]

    monkeypatch.setattr(rl.store, "plays", plays)
    assert rl.build(root, "nba", AT) is None
    market = rl.build(root, "nba", AT)["cohorts"]["G"]["markets"]
    assert seen == ["1", "2", "2"]
    assert market["points|full_game"] == dict(avg=6, players=1, games=2)
    assert market["points|q1"] == dict(avg=2, players=1, games=1)
    assert market["points|first_half"] == dict(avg=2, players=1, games=1)
