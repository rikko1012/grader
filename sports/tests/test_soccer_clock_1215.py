"""Exact book/official fixtures. A schedule correction never becomes a fuzzy join."""
from copy import deepcopy
import pytest
from sports import expansion_history as history

START = "2026-12-15T17:30:00Z"
NEW = "2026-12-15T17:00:00Z"
MATCH = "soccer:espn:ksa.1:401900854:401900854"


@pytest.fixture
def clubs(monkeypatch):
    monkeypatch.setenv("SOCCER_VERIFIED_LINKS_1213", "1")
    monkeypatch.setenv("SOCCER_CLOCK_LINKS_1215", "1")
    clubs = [dict(id="soccer:team:espn:8346", name="Al Ahli"),
             dict(id="soccer:team:espn:8363", name="Al Ettifaq")]
    players = [dict(team_id=clubs[1]["id"], id="soccer:player:espn:194970", name="Marek Rodák")]
    offer = dict(sport="soccer", platform="prizepicks", event_id="soccer:prizepicks:201209",
                 stat="saves", player="Marek Rodák", player_id="soccer:prizepicks:213523",
                 team="Ettifaq", teams=["Ettifaq", "Ahli"], start=START)
    return offer, dict(event_id=MATCH, competition="ksa.1", status="scheduled",
                       participants=clubs, players=players, start=NEW)


def test_verified_kickoff_preserves_pair(clubs, monkeypatch):
    offer, game = clubs
    identity = history.resolve(offer, [game])
    assert identity == dict(competition="ksa.1", event_id=MATCH, player_id=game["players"][0]["id"])
    assert history.soccer_teams(offer, game) == [game["participants"][1]]
    monkeypatch.setenv("SOCCER_CLOCK_LINKS_1215", "0")
    assert history.resolve(offer, [game]) is None
    assert history.resolve(offer, [dict(game, start=START)]) == identity


@pytest.mark.parametrize("key,val", [
    ("event_id", "soccer:prizepicks:201210"), ("platform", "underdog"),
    ("teams", ["Ettifaq","Unknown"]), ("start", "2026-12-15T17:30:01Z"),
    ("stat", "goalie_saves_combo"), ("player", "Another Player")])
def test_wrong_book_game_never_joins(clubs, key, val):
    o, g = clubs
    assert history.resolve({**o, key: val}, [g]) is None


def test_no_joins_across_roster_or_club_change(clubs):
    o, g = clubs
    p = g["players"][0]
    for fields in (dict(players=[p,p]), dict(players=[dict(p, team_id=g["participants"][0]["id"])]),
                   dict(players=[]), dict(competition="eng.1"), dict(start="2026-12-15T16:59:59Z"),
                   dict(event_id=MATCH+"1"),dict(status="cancelled")):
        assert history.resolve(o,[dict(g, **fields)]) is None
    assert history.resolve(o,[g,dict(g, start=START, event_id=MATCH+"1")]) is None
    for i in range(2):
        edited = deepcopy(g)
        edited["participants"][i]["id"] += "3"
        assert history.resolve(o,[edited]) is None


def test_later_schedule_retains_only_one_prior_verified_slot(clubs):
    o, g = clubs
    later = "2026-12-15T17:15:00Z"
    game = dict(g, event_id=MATCH+"2")
    past = dict(game, start=START)
    before = deepcopy(past)
    assert history.resolve(o, [game]) is None
    moved = history.merge_catalog_game(past, game)
    assert history.resolve(o, [moved])
    assert history.resolve(o, [history.merge_catalog_game(moved, game)])
    assert past == before and "previous_kickoff" not in game
    twice = history.merge_catalog_game(moved, dict(game, start=later))
    assert history.resolve(o, [twice]) is None
    assert history.resolve(dict(o,start=NEW), [twice])
    assert history.resolve(o,[dict(moved,event_id="other")]) is None
    assert history.resolve(o,[dict(moved,previous_kickoff={"start":START})]) is None
    assert history.resolve(o,[dict(moved,start=later)]) is None


@pytest.mark.parametrize("field,value", [
    ("participants", []), ("event_id", MATCH+"3"), ("competition", "esp.1"),
    ("status", "final"), ("start","2026-12-15T14:00:00Z")])
def test_drift_only_for_identical_pregame_fixture(clubs, field, value):
    _, game = clubs
    previous = dict(game,start=START,event_id=MATCH+"2")
    current = dict(previous,start=NEW)
    assert "previous_kickoff" not in history.merge_catalog_game({**previous,field:value}, current)
    assert "previous_kickoff" not in history.merge_catalog_game(previous,{**current,field:value})
