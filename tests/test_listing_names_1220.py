"""sweep-1220 D9: one ESPN player id shows one name on the NBA / NFL board (listing rows included). Display only."""

import json

import workspace_listings as lists
from tests.test_member_inventory_1213 import FIXTURE, document, rows


def bound(name="Nikola Jokić"):
    src = document()
    for r in src["books"][0]["rows"]:
        r[4] = name
    k = lists._binding("nba", src["books"][0]["rows"][0])
    series = [["2027-03-01", "GS", 8], ["2027-02-28", "NY", 0], ["2027-02-27", "NY", 15]]
    point = dict(model="history-p1", n=3, projection=7.5, through=series[0][0])
    src["research"] = dict(v=1, at=FIXTURE, league="nba", series={k: ["778", series, point]})
    return src


def snap(**names):
    index = {("prizepicks", f"r{i}"): {"pkey": k, "name": n} for i, (k, n) in enumerate(names.items())}
    return {"index": index, "gen": 1}


def built(src, s):
    first, second = json.loads(lists.build("nba", s, src, FIXTURE)["body"])["records"]
    return first, second


def test_a_bound_row_uses_the_main_board_name_for_its_player_id(monkeypatch):
    monkeypatch.setenv("SCOUT_LISTING_CANON_NAMES", "1")
    first, second = built(bound(), snap(nbaplayerespn778="Nikola Jokic"))
    assert first["player"]["id"] == "nba:player:espn:778" and first["player"]["name"] == "Nikola Jokic"
    # The second row has no verified history, so it keeps its app id and the app's own name.
    assert second["player"]["id"] == "nba:prizepicks:p" and second["player"]["name"] == "Nikola Jokić"
    # Keys, ids and history are unchanged by the name.
    plain, _ = built(bound(), None)
    assert plain["player"]["name"] == "Nikola Jokić"
    assert {**first["player"], "name": None} == {**plain["player"], "name": None}
    assert first["offer"] == plain["offer"] and first["key"] == plain["key"] and first["history"] == plain["history"]


def test_no_main_board_name_or_two_names_keeps_the_app_name(monkeypatch):
    monkeypatch.setenv("SCOUT_LISTING_CANON_NAMES", "1")
    assert built(bound(), snap(nbaplayerespn779="Somebody Else"))[0]["player"]["name"] == "Nikola Jokić"
    two = snap(nbaplayerespn778="Nikola Jokic")
    two["index"][("underdog", "x")] = {"pkey": "nbaplayerespn778", "name": "N. Jokic"}
    assert built(bound(), two)[0]["player"]["name"] == "Nikola Jokić"
    assert lists._names(two) == {}


def test_suffix_names_follow_the_board_and_the_switch_turns_it_off(monkeypatch):
    s = snap(nbaplayerespn778="Bobby Portis Jr.")
    assert built(bound("Bobby Portis"), s)[0]["player"]["name"] == "Bobby Portis Jr."
    monkeypatch.setenv("SCOUT_LISTING_CANON_NAMES", "0")
    assert built(bound("Bobby Portis"), s)[0]["player"]["name"] == "Bobby Portis"


def test_rows_are_unchanged_when_the_board_has_no_index():
    assert [r[4] for r in rows()] == ["Test Guard", "Test Guard"]
    assert lists._names(None) == {} and lists._names({"index": {}}) == {}
