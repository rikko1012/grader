"""speed-03: "Report a problem" is on every card, so it must be accepted for every sport a member's board offers and for the lines only
an app's newest list has (ids i- and i-v-). Made-up players and ids only."""
import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

import board_parity
import workspace_api as api
import workspace_expansion_ladder
import workspace_ladders
import workspace_listings

APP = "prizepicks"
SPORTS = ("cs2", "lol", "nba", "nfl", "soccer", "tennis", "dota", "wnba", "cbb", "cfb", "mlb", "nhl", "valorant", "cod")


def stamp(s):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + s))


def record(sport, rid, start=7200):
    return {"sport": sport, "player": {"name": f"Test {sport}"}, "market": {"stat": "kills"}, "event": {"id": "e1", "start_utc": stamp(start)},
            "offer": {"platform": APP, "offer_id": rid, "line": 4.5}}


class Store:
    def __init__(self):
        self.con = sqlite3.connect(":memory:")

    def submit(self, op):
        return op(self.con)

    def rows(self):
        return self.con.execute("SELECT sport, offer_id, player, line FROM data_issues ORDER BY id").fetchall()


@pytest.fixture
def site(monkeypatch):
    monkeypatch.setenv("SCOUT_PARITY_REPORT", "1")
    for s in api.NEW_SPORTS:
        monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_" + s.upper(), "1")
    store, snaps, live = Store(), {}, {}
    monkeypatch.setattr(api, "store", lambda: store)
    monkeypatch.setattr(api, "_limited", lambda *a: False)
    monkeypatch.setattr(api, "access", lambda *a: {s: True for s in SPORTS})
    monkeypatch.setattr(api, "_read_json", lambda h, srv, n: h.body)
    monkeypatch.setattr(api, "record_of", lambda x: x["made"])
    monkeypatch.setattr(api, "snapshot", lambda srv: snaps.get("cs2"))
    monkeypatch.setattr(api, "_adapter", lambda s: SimpleNamespace(snapshot=lambda srv, *a: snaps.get(s)))
    monkeypatch.setattr(workspace_listings, "LIVE", live)
    monkeypatch.setattr(workspace_listings, "view", lambda *a: pytest.fail("a report built the newest list"))

    def report(sport, rid, book=APP):
        h = SimpleNamespace(body={"sport": sport, "book": book, "id": rid, "reason": "line"}, send=lambda st, doc: (st, doc))
        return api.post_report_problem(h, None, {}, "member", False, "", 100)
    return SimpleNamespace(store=store, snaps=snaps, live=live, report=report)


def shaped(sport, rid):
    """One line in this sport's own index shape."""
    r = record(sport, rid)
    return {"made": r} if sport == "cs2" else r if sport == "dota" else {"rec": json.dumps(r).encode() if sport in ("nba", "nfl") else r}


def test_the_list_here_is_every_sport_a_board_can_offer(site):
    assert set(SPORTS) == set(api.read_sports())


@pytest.mark.parametrize("sport", SPORTS)
def test_every_sport_takes_a_report(site, sport):
    site.snaps[sport] = {"index": {(APP, "x-1"): shaped(sport, "x-1")}}
    assert site.report(sport, "x-1") == (200, {"ok": True, "duplicate": False})
    assert site.store.rows() == [(sport, "x-1", f"Test {sport}", 4.5)]
    assert site.report(sport, "x-2")[0] == 404                               # not on the board
    site.snaps[sport] = None
    assert site.report(sport, "x-1")[0] == 404                               # no board, nothing is guessed


@pytest.mark.parametrize("sport,key", [("soccer", "pending_cards"), ("tennis", "pending_cards"), ("dota", "warming")])
def test_a_line_beside_the_index_takes_a_report(site, sport, key):
    site.snaps[sport] = {"index": {}, key: {(APP, "w-1"): shaped(sport, "w-1")}}
    assert site.report(sport, "w-1")[0] == 200


def test_facts_only_and_demon_lines_take_a_report(site, monkeypatch):
    site.snaps["cs2"] = {"index": {}, "research_cards": {(APP, "c-1"): (record("cs2", "c-1"), {}, "t")}}
    assert site.report("cs2", "c-1")[0] == 200
    site.snaps["soccer"] = {"index": {}}
    monkeypatch.setattr(workspace_expansion_ladder, "item", lambda snap, book, rid, now: {"rec": record("soccer", rid)} if rid == "d-1" else None)
    assert site.report("soccer", "d-1")[0] == 200 and site.report("soccer", "d-2")[0] == 404


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_newest_list_lines_take_a_report_while_the_list_is_in_date(site, monkeypatch, sport):
    rid, rung = "i-" + "a" * 24, "i-v-" + "b" * 24
    entry = lambda r: (json.dumps(r).encode(), b"[]", "src")
    view = site.live[sport] = {"at": time.time(), "stop": time.time() + 60, "cards": {(APP, rid): entry(record(sport, rid))}}
    monkeypatch.setattr(workspace_ladders, "resolve", lambda v, i, now: dict(v, cards={(APP, i): entry(record(sport, i))}) if i == rung else None)
    assert site.report(sport, rid)[0] == 200 and site.report(sport, rung)[0] == 200
    assert [r[1] for r in site.store.rows()] == [rid, rung]
    assert site.report(sport, "i-" + "c" * 24)[0] == 404 and site.report(sport, "i-v-" + "c" * 24)[0] == 404
    assert site.report(sport, rung, "underdog")[0] == 404                    # rungs are PrizePicks' own
    view["cards"][(APP, rid)] = entry(record(sport, rid, start=-5))
    assert site.report(sport, rid)[0] == 404                                 # the game has started
    view["cards"][(APP, rid)] = entry(record(sport, rid))
    view["stop"] = time.time() - 1
    assert site.report(sport, rid)[0] == 404 and site.report(sport, rung)[0] == 404


@pytest.mark.parametrize("sport", ["curling", "", None, ["nba"], {"nba": 1}])
def test_an_unknown_sport_is_still_refused(site, sport):
    assert site.report(sport, "x-1") == (400, {"error": "bad sport"})


def test_a_sport_whose_switch_is_off_is_refused(site, monkeypatch):
    monkeypatch.delenv("SCOUT_NEWSPORT_MEMBER_NHL")
    assert site.report("nhl", "x-1")[0] == 400
    assert board_parity.clean_report({"sport": "nhl", "book": APP, "id": "x", "reason": "line"})[1] == "bad sport"
