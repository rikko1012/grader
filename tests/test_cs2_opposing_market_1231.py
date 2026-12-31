"""Only a verified, public two-way market can supply the missing team's historical probability."""
from contextlib import closing
from copy import deepcopy
import json
import sqlite3
from types import SimpleNamespace

import pytest

import player_research_cs2 as cs
from tests.test_player_research import _game


def quote(**changes):
    factors = dict(p_team_market=.330144, market_quality="SOFT", odds_policy="odds-source-3|tp-first-2",
                   detail=dict(market_effect=dict(selected="thunderpick", market_quality="SOFT")),
                   shadow=dict(veto=dict(match_id="hltv:123")))
    row = dict(match_slug="hltv-123", team="Alpha", opponent="Bravo", match_start="2026-12-11T14:00:00Z",
               logged_at="2026-12-11T01:15:46Z", market="SOFT", factors=factors, player_id=1, player="Ace",
               prop="kills", scope="12", book="underdog", line_type="standard", line=15.5, actual=16,
               test=2, status="settled", on_board=1)
    row.update(changes)
    return row


@pytest.fixture
def read(tmp_path, monkeypatch):
    db = tmp_path / "board.db"
    srv = SimpleNamespace(picklog=SimpleNamespace(DB=db))
    monkeypatch.setattr(cs, "_cached", lambda key, ttl, load: load())
    monkeypatch.setattr(cs, "_moneyline", lambda *args: {})
    monkeypatch.setattr(cs, "_kept_prices", lambda *_: None)

    def ask(*rows, bo=3):
        with closing(sqlite3.connect(db)) as con, con:
            con.executescript("""DROP TABLE IF EXISTS picks;
                CREATE TABLE picks(match_slug,team,opponent,match_start,logged_at,market,factors,player_id,
                                   player,prop,scope,book,line_type,line,actual,test,status,on_board);
                CREATE INDEX picks_match ON picks(match_slug);""")
            for row in rows:
                record = dict(row, factors=json.dumps(row["factors"]))
                con.execute("INSERT INTO picks VALUES(" + ",".join(":" + k for k in quote()) + ")", record)
        games, _, _ = _game()
        games[123]["best_of"] = bo
        return cs._markets(srv, games)
    return ask


def test_one_exact_team_market_supplies_the_other_side_without_duplicating_prop_lines(read):
    row = quote()
    prices, lines = read(row, quote(test=0, logged_at="2026-12-11T01:15:53+00:00"))
    assert prices == {(123, 7): 33.014, (123, 9): 66.986}
    assert lines == {(123, 1, "kills", "12", "underdog", 16): 15.5}
    assert read(quote(team="Bravo", opponent="Alpha"))[0] == {(123, 7): 66.986, (123, 9): 33.014}
    assert read(row, bo=2)[0] == {(123, 7): 33.014}
    assert read(row, bo=None)[0] == {(123, 7): 33.014}


@pytest.mark.parametrize("changes", [
    dict(match_slug="hltv-124"), dict(match_slug="hltv-0123"), dict(match_slug="book-123"),
    dict(team="Alpha Academy"), dict(opponent="Other"), dict(team="Bravo"), dict(opponent="Bravo Esports"),
    dict(match_start="2026-12-10T21:00:00Z", logged_at="2026-12-10T20:00:00Z"),
    dict(match_start=None), dict(logged_at="2026-12-11T14:00:00Z"), dict(logged_at="2026-12-11T14:01:00Z"),
    dict(logged_at="2026-12-01T10:00:00Z"), dict(logged_at="2026-12-11T12:01:35"),
    dict(market="HARD"), dict(market="NONE"), dict(status="open"), dict(status="void"), dict(status="push"),
    dict(on_board=0), dict(on_board=2), dict(test=1), dict(factors={"p_win": .63, "projection": .66}),
])
def test_unverified_event_team_time_or_board_never_fills_other_side(read, changes):
    assert (123, 9) not in read(quote(**changes))[0]


@pytest.mark.parametrize("path,value", [
    ("odds_policy", "odds-source-3|unavailable"), ("odds_policy", None), ("market_quality", "NONE"),
    ("detail.market_effect.selected", "polymarket"), ("detail.market_effect.selected", "model"),
    ("detail.market_effect.market_quality", "HARD"), ("shadow.veto.match_id", "hltv:124"),
    ("shadow.veto.match_id", None), ("p_team_market", None), ("p_team_market", 0),
    ("p_team_market", 1), ("p_team_market", True), ("p_team_market", ".330144"),
])
def test_requires_documented_two_way_source_and_event_proof(read, path, value):
    row = quote()
    node = row["factors"]
    *keys, key = path.split(".")
    for k in keys:
        node = node[k]
    node[key] = value
    assert (123, 9) not in read(row)[0]


def test_do_not_resolve_conflicts_with_a_complement_or_replace_a_direct_input(read, monkeypatch):
    first = quote()
    moved = deepcopy(first)
    moved["factors"]["p_team_market"] = .330145  # Ambiguous even though both round to the same display value.
    assert (123, 9) not in read(first, moved)[0]
    assert (123, 9) not in read(first, quote(match_start="2026-12-11T15:00:00Z"))[0]
    assert (123, 9) not in read(first, quote(market="HARD"))[0]
    other = quote(team="Bravo", opponent="Alpha", factors={"p_team_market": .71})
    assert read(first, other)[0][123, 9] == 71
    changed = dict(other, factors={"p_team_market": .69})
    assert (123, 9) not in read(first, other, changed)[0]
    monkeypatch.setattr(cs, "_moneyline", lambda *_: {(123, 7): 61, (123, 9): 39})
    assert read(first)[0] == {(123, 7): 61, (123, 9): 39}
