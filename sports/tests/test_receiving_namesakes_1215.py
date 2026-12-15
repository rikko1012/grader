"""An active receiver and a same-name player on another club must never share a box."""

import json
import sqlite3
import time
import zlib
from contextlib import closing

import pytest

from sports import listed
from sports import listed_research as research
from sports.tests.test_nfl_transfer_1214 import body
from sports.tests.test_period_inventory_1213 import NOW, game_db

RECEIVER = "4262921"
LINEBACKER = "5150249"
ROSTER = (("MIN", "justin jefferson", "offense:WR", RECEIVER),)


def offer(stat="longest_reception", label="Longest Rec", period="full_game"):
    return listed.make_row(
        "line",
        NOW + 3600,
        "game",
        "book-player",
        "Justin Jefferson",
        "MIN",
        "DET",
        "WR",
        stat,
        label,
        period,
        24.5,
        True,
        True,
    )


@pytest.fixture
def games(tmp_path, monkeypatch):
    for flag in (
        "SPORTS_NFL_RECEIVER_HISTORY",
        "SCOUT_PERIOD_LISTINGS",
        "SCOUT_UD_COMBINED",
        "SCOUT_PP_COMBINED",
    ):
        monkeypatch.setenv(flag, "1")
    with closing(game_db(tmp_path / "games.db")) as db:
        db.execute("CREATE TABLE sports_game_teams(league,event_id,team_id,opp_id,stats)")
        db.execute("UPDATE sports_game_games SET league='nfl', home_abbr='DET', away_abbr='MIN'")
        db.execute(
            "UPDATE sports_game_players SET league='nfl',player_key='justin jefferson',"
            "player='Justin Jefferson',athlete_id=?,stats=?",
            (RECEIVER, json.dumps({"receiving.longReception": 19, "receiving.receivingYards": 98})),
        )
        db.execute("UPDATE sports_game_games SET away_abbr='CLE' WHERE event_id='2'")
        db.execute(
            "UPDATE sports_game_players SET athlete_id=?,stats=? WHERE event_id='2'",
            (LINEBACKER, json.dumps({"receiving.longReception": 81})),
        )
        db.commit()
        yield db


def identity(db, row, roster=ROSTER):
    _, proof = research.identities(db, "nfl", [row], NOW, rosters=roster)
    return proof.get(research.binding("nfl", row))


@pytest.mark.parametrize(
    "stat,label,period",
    [
        ("longest_reception", "Longest Rec", "full_game"),
        ("longest_reception", "Longest Reception", "full_game"),
        ("first_td_scorer", "First TD Scorer", "full_game"),
        ("fumbles_lost", "Fumbles Lost", "full_game"),
        ("rush_rec_td", "Anytime TD", "full_game"),
        ("rush_rec_td", "Rush + Rec TDs", "first_half"),
        ("rush_rec_td", "Rush + Rec TDs", "q1"),
        ("rec", "Receptions", "first_half"),
        ("rec", "Receptions", "q1"),
        ("rec_yds", "Rec Yards", "first_half"),
        ("rec_yds", "Rec Yards", "q1"),
    ],
)
def test_same_club_active_receiver_breaks_only_the_cross_club_tie(games, stat, label, period):
    assert identity(games, offer(stat, label, period)) == RECEIVER


@pytest.mark.parametrize(
    "mismatch",
    [
        "missing",
        "wrong_id",
        "position",
        "name",
        "club",
        "duplicate_id",
        "duplicate_name",
        "two_on_club",
        "wrong_role",
        "unknown",
        "pass",
        "fantasy",
        "scorer_split",
        "combo",
        "started",
        "off",
    ],
)
def test_no_inferred_identity(games, mismatch, monkeypatch):
    row = offer()
    roster = ROSTER
    if mismatch == "missing":
        roster = ()
    if mismatch in ("wrong_id", "position", "name", "club"):
        entry = list(ROSTER[0])
        idx, value = {
            "wrong_id": (3, LINEBACKER),
            "position": (2, "offense:TE"),
            "name": (1, "justin jefferson jr."),
            "club": (0, "CLE"),
        }[mismatch]
        entry[idx] = value
        roster = (tuple(entry),)
    if mismatch == "duplicate_id":
        roster += (("CLE", "different player", "offense:WR", RECEIVER),)
    if mismatch == "duplicate_name":
        roster += (("MIN", "justin jefferson", "offense:TE", LINEBACKER),)
    if mismatch == "two_on_club":
        games.execute("UPDATE sports_game_games SET away_abbr='MIN' WHERE event_id='2'")
    if mismatch == "wrong_role":
        row[7] = "LB"
    if mismatch == "unknown":
        row[8] = "ud_unknown"
    if mismatch == "pass":
        row[8] = "pass_yds"
    if mismatch == "fantasy":
        row[8] = "ud_7540d786231be34e"
    if mismatch == "scorer_split":
        row = offer("first_td_scorer", "First TD Scorer", "q1")
    if mismatch == "combo":
        row[14] = True
    if mismatch == "started":
        row[1] = NOW
    if mismatch == "off":
        monkeypatch.setenv("SPORTS_NFL_RECEIVER_HISTORY", "0")
    assert identity(games, row, roster) is None


def test_no_foreign_values_no_full_game_substitution_and_no_new_grade(games):
    from pathlib import Path

    whole = offer()
    quarter = offer("rec_yds", "Rec Yards", "q1")
    series = research.compute(games, "nfl", [whole, quarter], NOW, time.monotonic() + 3, rosters=ROSTER)
    key = research.binding("nfl", whole)
    assert set(series) == {key}
    pid, days, estimate = series[key]
    assert pid == RECEIVER and [r[-1] for r in days] == [19, 19, 19]
    assert estimate["model"] == "history-p1" and estimate["projection"] == 19
    assert "previous_clubs_only" not in estimate
    # Carry the real serialized contract across the service boundary. The web-side
    # test reads the same bytes and verifies the member card remains research only.
    fixture = Path(__file__).resolve().parents[2] / "tests/fixtures/receiver_history_1215.json"
    assert json.loads(json.dumps({"now": NOW, "offer": whole, "series": series})) == json.loads(
        fixture.read_text(encoding="utf8")
    )


def test_exact_unambiguous_player_unchanged_without_a_roster(games, monkeypatch):
    games.execute("DELETE FROM sports_game_players WHERE event_id='2'")
    row = offer()

    def solve():
        return research.compute(games, "nfl", [row], NOW, time.monotonic() + 3)

    control = solve()
    assert control[research.binding("nfl", row)][0] == RECEIVER
    monkeypatch.setenv("SPORTS_NFL_RECEIVER_HISTORY", "0")
    assert solve() == control


def test_current_roster_required_even_when_only_fumbles_listed(games, tmp_path, monkeypatch):
    # Existing transfer bindings do not cover fumbles. An isolated request must still
    # read the current roster, with no duplicate reads or cache hit after expiry.
    monkeypatch.setenv("SPORTS_NFL_NEW_CLUB_HISTORY", "0")
    root = tmp_path / "new_sports"
    root.mkdir()
    row = offer("fumbles_lost", "Fumbles Lost")
    listed.write(
        root, "nfl", "underdog", {"v": 1, "league": "nfl", "book": "underdog", "at": NOW, "rows": [row]}
    )
    source = body()
    source["team"] = {"id": "16", "abbreviation": "MIN"}
    source["athletes"][0]["items"][0].update(
        id=RECEIVER, displayName="Justin Jefferson", position={"abbreviation": "WR"}
    )
    with closing(sqlite3.connect(tmp_path / "cache.db")) as db, db:
        db.execute("CREATE TABLE kv(bucket,name,at,data)")
        db.execute(
            "INSERT INTO kv VALUES('espn:roster','nfl:16',?,?)",
            (NOW - 45, zlib.compress(json.dumps(source).encode())),
        )

    def prepare():
        return research._prepare(root, "nfl", NOW, {"inputs": {}}, root / "absent")

    rows, _, before, roster, _ = prepare()
    assert roster == ROSTER
    assert identity(games, rows[0], roster) == RECEIVER
    monkeypatch.setenv("SPORTS_NFL_RECEIVER_HISTORY", "0")
    assert prepare()[2] != before
    monkeypatch.setenv("SPORTS_NFL_RECEIVER_HISTORY", "1")
    with closing(sqlite3.connect(tmp_path / "cache.db")) as db, db:
        db.execute("UPDATE kv SET at=?", (NOW - 43200 + research.CACHE_AGE - 1,))
    rows, _, after, roster, _ = prepare()
    assert after != before and not roster
    assert identity(games, rows[0], roster) is None
