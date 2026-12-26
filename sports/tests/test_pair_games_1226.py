"""Pregame NBA combo evidence through the listing worker and its actual wire cache."""

from contextlib import closing
import json
import sqlite3
import time

import pytest

from history_point import paired_games as contract
from sports import listed, listed_research, paired_games
from sports.games import store
from sports.tests.test_listing_continuity_1213 import NOW, PP, UD, run, send


def offers(raw="Points", label="Points"):
    key = listed.stat_key("nba", raw + " (Combo)", label, True, True)
    return [
        listed.make_row("1", NOW + 3600, "3", "101", "One Guard", "GSW", "DEN", "PG",
                        "points", "Points", "full_game", 20, True, True),
        listed.make_row("2", NOW + 3600, "3", "102", "Two Guard", "DEN", "GSW", "PG",
                        "points", "Points", "full_game", 15, True, True),
        listed.make_row("3", NOW + 3600, "3", "103", "One Guard + Two Guard", "GSW/DEN", "DEN @ GSW", "",
                        key, label, "full_game", 30, True, True, True),
    ]


@pytest.fixture
def slate(tmp_path, monkeypatch):
    for flag in ("SCOUT_PERIOD_LISTINGS", "SCOUT_PP_COMBINED", "SCOUT_UD_COMBINED", "SPORTS_PAIRED_FORMS"):
        monkeypatch.setenv(flag, "1")
    root = tmp_path / "new_sports"
    root.mkdir()
    with closing(sqlite3.connect(tmp_path / "games.db")) as db:
        db.row_factory = sqlite3.Row
        db.executescript(store.SCHEMA.format(ID="INTEGER PRIMARY KEY", REAL="REAL"))
        for i in range(1, 10):
            # The latest games are independent, even though each pair
            # has the same date and opposing clubs. Only 8 and 9 are shared.
            for who, side, rival, name, number in [
                ("81", "h", "a", "One Guard", 10), ("82", "a", "h", "Two Guard", 20)
            ]:
                start = NOW - i * 86400
                eid = str(i if i >= 8 or who == "81" else i + 100)
                db.execute("""INSERT OR IGNORE INTO sports_game_games
                    (league, event_id, start, ended_at, fetched_at, home_id, away_id, home_abbr, away_abbr,
                     completed, state, season_type, box_source)
                    VALUES ('nba',?,?,?,?, 'h','a','GS','DEN',1,'post',2,'full')""",
                           (eid, listed.iso(start), None if i == 8 else listed.iso(start + 7000),
                            listed.iso(start + 7100)))
                stats = dict(minutes=30, points=number, assists=2, rebounds=i,
                             threePointFieldGoalsMade=0 if who == "81" else 1)
                db.execute("""INSERT INTO sports_game_players
                    (league,event_id,athlete_id,team_id,opp_id,player,player_key,played,stats)
                    VALUES ('nba',?,?,?,?,?,?,1,?)""", (eid, who, side, rival, name, name.lower(), json.dumps(stats)))
        db.commit()
        yield root, db


def card(proof, rows):
    eid = "nba:espn:900"
    start = listed.iso(NOW + 3600)
    events = {(NOW + 3600, ("DEN", "GSW")): dict(id=eid, status="scheduled", start_utc=start)}
    index = {n: dict(e=eid, pid="nba:player:espn:" + str(81 + n), name=r[4], team=r[5])
             for n, r in enumerate(rows[:2])}
    cards = contract.cards(rows, proof, index, events, NOW, lambda c: "GSW" if c == "GS" else c,
                           listed.timestamp)
    return next(iter(cards.values()))[1]


@pytest.mark.parametrize("raw,label,values", [
    ("Points", "Points", [10, 20]), ("3-PT Made", "3PTM", [0, 1]),
    ("Rebounds", "Rebounds", [8, 8]), ("Assists", "Assists", [2, 2]),
])
def test_common_games_can_predate_either_recent_five(slate, raw, label, values):
    root, _ = slate
    rows = offers(raw, label)
    send(root, PP, NOW, rows)
    proof = run(root, NOW)["research"]
    result = card(proof, rows)
    assert [p["id"] for p in result["players"]] == ["nba:player:espn:81", "nba:player:espn:82"]
    assert all(len(p["games"]) == 5 for p in result["players"])
    assert len(result["common"]) == 2
    assert result["common"][0]["parts"] == values
    assert result["common"][0]["value"] == sum(values)
    rows[-1][11] = sum(values)
    assert card(proof, rows)["equal"] == (1 if raw == "Rebounds" else 2)
    assert not any("line" in str(k) for k in proof["pair_games"])


@pytest.mark.parametrize("case", [
    "dnp", "zero_minutes", "stat_absent", "fractional", "future", "late_end", "wrong_club",
    "bad_opponent", "partial", "not_final", "preseason", "wrong_league",
])
def test_no_inference_when_shared_box_is_not_proven(slate, case):
    root, db = slate
    if case in ("dnp", "zero_minutes", "stat_absent", "fractional", "wrong_club", "bad_opponent"):
        facts = {"minutes": 0 if case == "zero_minutes" else 20, "points": 7.5 if case == "fractional" else 11}
        if case == "stat_absent":
            facts.pop("points")
        db.execute("""UPDATE sports_game_players SET played=?, stats=?, team_id=?, opp_id=?
                   WHERE athlete_id='82' AND event_id IN ('8','9')""",
                   (int(case != "dnp"), json.dumps(facts), "h" if case == "wrong_club" else "a",
                    "a" if case in ("wrong_club", "bad_opponent") else "h"))
    else:
        field, value = {"future": ("fetched_at", listed.iso(NOW + 1)), "late_end": ("ended_at", listed.iso(NOW)),
                        "partial": ("box_source", "partial"), "not_final": ("completed", 0),
                        "preseason": ("season_type", 1), "wrong_league": ("league", "nfl")}[case]
        db.execute(f"UPDATE sports_game_games SET {field}=? WHERE event_id IN ('8','9')", (value,))
    db.commit()
    rows = offers()
    send(root, PP, NOW, rows)
    item = card(run(root, NOW)["research"], rows)
    assert item["common"] == [] and item["equal"] == item["over"] == item["under"] == 0
    assert all(len(p["games"]) == 5 for p in item["players"])


def test_optional_budget_and_identity_guards_preserve_regular_history(slate, monkeypatch):
    root, db = slate
    rows = offers()
    send(root, PP, NOW, rows)
    series = run(root, NOW)["research"]["series"]
    assert not paired_games.extension(db, rows, series, NOW, time.monotonic(), listed_research.team)
    monkeypatch.setattr(contract, "MAX_BYTES", 1)
    assert not paired_games.extension(db, rows, series, NOW, time.monotonic() + 3, listed_research.team)
    assert len(series) == 2


def test_wrong_book_and_rollback_keep_the_board(slate, monkeypatch):
    root, _ = slate
    rows = offers()
    send(root, UD, NOW, rows)
    assert "pair_games" not in run(root, NOW)["research"]
    send(root, PP, NOW + 1, rows)
    assert "pair_games" in run(root, NOW + 1)["research"]
    monkeypatch.setenv("SPORTS_PAIRED_FORMS", "0")
    proof = run(root, NOW + 2)["research"]
    assert "pair_games" not in proof and proof["series"]
