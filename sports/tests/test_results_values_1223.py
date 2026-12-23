"""et-1: /api/sports/results/values gives one player's number in one finished game, the number his own game log shows, or "open".
A missing row is never zero and never a did-not-play."""
import json
import time
from types import SimpleNamespace as NS

import pytest

from sports import config, listed_research as lr, results_values as rv, web
from sports.new_sports import splits, store
from sports.tests import test_verified_splits_1213 as V
from sports.tests.test_new_sports_settle_1211 import basketball_row
from sports.tests.test_period_inventory_1213 import NOW, game_db
from sports.tests.test_research_periods_1213 import fixture  # noqa: F401  (a games.db with verified first quarters)


@pytest.fixture(autouse=True)
def clean():
    rv.reset()
    yield
    rv.reset()


def ask(sport, *items, **kw):
    return rv.answers(sport, [list(i) for i in items], **kw)


def nba(event, stat, scope="full_game", player="77"):
    return "underdog", f"nba:espn:{event}", f"nba:player:espn:{player}", stat, scope, "2026-12-01T00:00:00Z"


def test_nba_values_are_the_ones_the_cards_game_log_shows(fixture, tmp_path, monkeypatch):
    c, root, r = fixture
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    log = lr.compute(c, "nba", [r], NOW + 1, time.monotonic() + 5)[lr.binding("nba", r)][1]
    got = ask("nba", *(nba(i, "points", "q1") for i in (1, 2, 3)))
    assert [g["value"] for g in got] == [x[2] for x in log][:3] and all(g["status"] == "final" for g in got)
    assert [g.get("value") for g in ask("nba", nba(1, "points"), nba(2, "points"))] == [0, 1]
    # not final in full, unknown game, unknown player, a stat the box does not carry, a period with no play log: open
    for item in (nba(7, "points"), nba(99, "points"), nba(1, "points", player="78"), nba(1, "not_a_stat"), nba(8, "points"), nba(5, "points", "q1")):
        assert ask("nba", item) == [rv.OPEN], item


def test_a_player_the_source_marks_as_not_played_is_void_a_missing_one_is_open(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    db = game_db(tmp_path / "games.db")
    db.execute("UPDATE sports_game_players SET played=0 WHERE event_id='2'")
    db.execute("DELETE FROM sports_game_players WHERE event_id='3'")
    db.execute("UPDATE sports_game_games SET completed=0 WHERE event_id='1'")
    db.commit()
    db.close()
    assert [a["status"] for a in ask("nba", nba(2, "points"), nba(3, "points"), nba(1, "points"))] == ["void", "open", "open"]


def test_nfl_defensive_zero_needs_the_team_box(tmp_path, monkeypatch):
    """listed_research drops a sparse defensive stat when the team totals cannot prove it: so does the result."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    db = game_db(tmp_path / "games.db")
    db.execute("CREATE TABLE sports_game_teams (league,event_id,team_id,opp_id,stats)")
    db.execute("UPDATE sports_game_games SET league='nfl'")
    db.execute("UPDATE sports_game_players SET league='nfl',stats=?", (json.dumps({"receiving.receivingYards": 41, "receiving.receptions": 3}),))
    db.commit()
    db.close()
    item = lambda stat: ("prizepicks", "nfl:espn:1", "nfl:player:espn:77", stat, "full_game", "2026-12-01T00:00:00Z")
    box = lr.scores.box("nfl", {"receiving.receivingYards": 41, "receiving.receptions": 3})
    for stat in box:
        got = ask("nfl", item(stat))[0]
        if stat in ("defensive_ints", "fumbles_lost"):
            assert got == rv.OPEN
        else:
            assert got["status"] == "final" and got["value"] == box[stat], stat
    assert any(ask("nfl", item(s))[0].get("value") == 41 for s in box)


def put(root, sport, rows, split=False):
    path = root / sport / ("splits/history.db" if split else "history.db")
    path.parent.mkdir(parents=True, exist_ok=True)
    store.append(path, rows)


def test_new_sports_follow_their_own_settlement_rules(tmp_path):
    row = basketball_row()
    dnp = dict(basketball_row(), player_id="wnba:espn:p2", stats={"min": 0}, context={"completed": True, "did_not_play": True})
    put(tmp_path, "wnba", [row])
    item = lambda stat, player="wnba:espn:p1", event="wnba:espn:e1", start=row["start"]: ("prizepicks", event, player, stat, "full_game", start)
    got = ask("wnba", item("pra"), item("points"), item("points", "wnba:espn:p9"), item("points", event="wnba:espn:e2"),
              item("points", start="2026-07-04T23:00:00+00:00"), item("no_such_stat"), root=tmp_path)
    assert [(g["status"], g.get("value")) for g in got] == [("final", 32), ("final", 20), ("open", None), ("open", None), ("open", None), ("open", None)]
    del dnp


def test_cfb_periods_and_first_scorer_come_from_the_verified_play_log(tmp_path):
    a, b, boxes = V._cfb()
    put(tmp_path, "cfb", boxes)
    put(tmp_path, "cfb", splits.football(a, b, boxes, V.ASOF), split=True)
    item = lambda player, stat, scope: ("underdog", "cfb:espn:123", f"cfb:espn:{player}", stat, scope, V.START)
    got = ask("cfb", item(3, "rec_yds", "first_half"), item(3, "rec", "q1"), item(3, "first_td_scorer", "full_game"), item(4, "first_td_scorer", "full_game"),
              item(4, "rush_yds", "q1"), item(4, "pass_yds", "full_game"), item(5, "rec", "q1"), item(3, "rec_yds", "q3"), root=tmp_path)
    assert [(g["status"], g.get("value")) for g in got] == [("final", 13), ("final", 0), ("final", 1), ("final", 0), ("final", -5), ("final", 13), ("open", None), ("open", None)]


def test_nhl_power_play_and_first_goal_need_ice_time(tmp_path):
    game, boxes = V._nhl()
    boxes[2]["stats"]["minutes"] = 0
    put(tmp_path, "nhl", boxes)
    put(tmp_path, "nhl", splits.hockey(game, boxes, V.ASOF) if hasattr(splits, "hockey") else [], split=True)
    item = lambda player, stat: ("underdog", "nhl:nhl:123", f"nhl:nhl:{player}", stat, "full_game", V.START)
    got = ask("nhl", item(4, "power_play_points"), item(3, "power_play_points"), item(4, "first_goal_scorer"), item(3, "first_goal_scorer"),
              item(6, "power_play_points"), root=tmp_path)
    assert [(g["status"], g.get("value")) for g in got] == [("final", 1), ("final", 1), ("final", 1), ("final", 0), ("open", None)]


def test_one_game_is_read_once_and_the_memory_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    game_db(tmp_path / "games.db").close()
    calls, real = [], rv._league_game
    monkeypatch.setattr(rv, "_league_game", lambda lg, eid: calls.append(eid) or real(lg, eid))
    for _ in range(3):
        ask("nba", nba(1, "points"), nba(1, "rebounds"), nba(2, "points"))
    assert calls == ["1", "2"]
    assert len(ask("nba", *(nba(i, "points") for i in range(40)))) == 40 and len(calls) <= 2 + rv.GAMES        # the rest is asked again later
    for i in range(100, 100 + 2 * rv.KEEP, rv.GAMES):
        ask("nba", *(nba(j, "points") for j in range(i, i + rv.GAMES)))
    assert len(rv._CACHE) <= rv.KEEP and all(type(v[1]) is bytes for v in rv._CACHE.values())


@pytest.mark.parametrize("query", [{}, {"sport": "nba"}, {"sport": "soccer", "items": '[["a","b","c","d","e","f"]]'}, {"sport": "nba", "items": "[]"},
                                   {"sport": "nba", "items": "{"}, {"sport": "nba", "items": '[["a","b"]]'}, {"sport": "nba", "items": json.dumps([["a"] * 6] * 41)},
                                   {"sport": "nba", "items": json.dumps([["a", "b", "c", "d", "e", 5]])}])
def test_a_malformed_question_is_refused(query):
    assert rv.values(NS(query=query))[0] == 400


def test_the_route_is_members_only_and_never_reads_a_strange_id(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    assert web.ROUTES["/api/sports/results/values"][1] == web.MEMBER
    st, doc = rv.values(NS(query={"sport": "nba", "items": json.dumps([["underdog", "nba:espn:1' OR 1=1", "x", "points", "full_game", "s"]])}))
    assert st == 200 and doc == {"sport": "nba", "values": [rv.OPEN]}
    st, doc = rv.values(NS(query={"sport": "cfb", "items": json.dumps([["underdog", "nhl:nhl:1", "x", "rec", "full_game", "s"]])}))
    assert st == 200 and doc["values"] == [rv.OPEN]
