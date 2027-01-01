"""kalshi-feed-1231: as shipped, no letter switch is on, and without Kalshi's key on the sports service nothing asks for the stream."""
import copy
import io
import json
import types
import urllib.error
from datetime import timedelta

import pytest

import book_providers as bp
import scout_flags
import standard_line as sl
import workspace_books as wb
import workspace_sports as ws
from sports import kalshi_feed
from tests.test_kalshi_display_1221 import NOW, rung, source  # noqa: F401 - source is a fixture
from tests.workspace_other_fixture import iso
from tests.test_kalshi_states_1230 import AT, P, m, page, places, read  # noqa: F401 - places is a fixture

LETTERS = ("SCOUT_KALSHI_STD_1230", "SCOUT_KALSHI_NEWEST_1230", "SPORTS_KALSHI_FEED_GRADES")


@pytest.fixture(autouse=True)
def _as_shipped(monkeypatch):
    for k in LETTERS + ("SPORTS_KALSHI_FEED",):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(ws, "_KALSHI_FEED", {"key": False})


def test_the_letter_switches_are_off_at_the_start_and_on_only_at_exactly_1(monkeypatch):
    for base in ({}, {"RENDER": "true"}):
        for service in scout_flags.PROCESSES:
            env = dict(base)
            scout_flags.apply(service, env)
            assert not set(LETTERS) & set(env)
    for value in (None, "", "0", "true", "on", "1 ", "1"):
        for k in LETTERS[:2]:
            monkeypatch.delenv(k, raising=False) if value is None else monkeypatch.setenv(k, value)
        assert (sl.kalshi_on(), bp.kalshi_newest()) == ((value == "1"),) * 2, value
        assert kalshi_feed.grades_on({} if value is None else {LETTERS[2]: value}) is (value == "1"), value


def test_the_graded_tab_reads_a_list_as_before_and_strictly_only_with_the_switch(monkeypatch):
    """A contract the strict check refuses, one listed twice, and a close time: before, the first two were on the tab and the third not kept."""
    odd = page(m(strike_type="less"), m(23), m(23, over="0.30", under="0.72"), m(25, closes=3600))
    got = lambda: [(o["line"], o["over"]["price"], o["closes"]) for o in bp.kalshi_props_offers(odd, "nba", "KXNBAPTS", ["points", "game"], AT)[0]]
    assert got() == [(20.5, .4, None), (22.5, .4, None), (22.5, .3, None), (24.5, .4, None)]
    monkeypatch.setenv("SCOUT_KALSHI_NEWEST_1230", "1")
    assert [x[0] for x in got()] == [24.5] and got()[0][2] == AT + 3600


def test_the_rows_of_the_tab_carry_nothing_new(places, monkeypatch):
    read(1, page(m()))
    r, = places.tab(AT + 5)["records"]
    assert "contract" not in r["extra"] and "expires_at" not in r["offer"]
    monkeypatch.setenv("SCOUT_KALSHI_NEWEST_1230", "1")
    r, = wb.build(None, "nba", P, AT + 5)[1]["records"]
    assert r["extra"]["contract"] == m()["ticker"]


def test_our_own_lists_stay_out_of_the_rows_and_cards_without_the_stream(places):
    read(1, page(m()))
    assert bp.kalshi_reading("nba", AT + 5)[0] == {} and not bp.kalshi_gone(m()["ticker"], AT - 5, AT + 5)
    assert ws.exchange_tickers("nba", ws._SNAP["nba"]) == ws.exchange_tickers("nba", ws._SNAP["nba"], True) == {}


def test_without_the_key_nothing_is_asked_and_no_state_is_kept(monkeypatch):
    calls = []
    monkeypatch.setattr(ws, "call", lambda srv, path, *a, **k: calls.append(path) or ({"state": "live", "markets": []}, None))
    monkeypatch.setattr(bp, "KALSHI_LIVE", lambda: ws.kalshi_live(None))
    st = {}
    for t in range(0, 7200, 5):
        bp._kalshi_stream(st, {}, AT + t)
    assert calls == [] and st == {}
    ws._KALSHI_FEED["key"] = True
    assert ws.kalshi_live(None)["state"] == "live" and calls == ["/api/sports/kalshi/live"]


def test_without_the_key_a_board_keeps_nothing_for_newer_prices_and_only_loses_rows_by_age(source, monkeypatch):  # noqa: F811
    """The contracts of a board are kept beside it, and looked at again, only where a newer price can come: a key or the owner's switch."""
    old = rung(24, t=iso(NOW - timedelta(hours=9)))
    source.doc["markets"][0].update(kn=[old, rung(23)], kr=2)
    monkeypatch.setattr(ws, "_exchange_live", lambda *a, **k: pytest.fail("nobody has a newer price"))
    first = json.loads(ws._build(None, "nba")[1])
    s = ws._SNAP["nba"]
    assert [r["offer"]["line"] for r in first["exchange_rows"]] == [22.5] and s["exchange_kept"] is None
    source.clock.now += timedelta(seconds=779)
    assert ws._expire_exchanges("nba") is s                                   # two minutes old when it was read: nothing to do yet
    source.clock.now += timedelta(seconds=1)
    after = ws._expire_exchanges("nba")
    assert json.loads(after["body"]) == {k: v for k, v in first.items() if k != "exchange_rows"} and after["exchange_due"] is None
    source.clock.now += timedelta(seconds=3600)
    assert ws._expire_exchanges("nba") is after


def test_without_the_key_the_limit_counts_only_prices_that_are_shown(source, monkeypatch):  # noqa: F811
    """Hours old contracts in front, which no newer price can revive, take no place from the ones that are shown."""
    monkeypatch.setattr(ws, "EXCHANGE_ROW_LIMIT", 1)
    old = [rung(n, t=iso(NOW - timedelta(hours=9))) for n in (24, 25)]
    first, more = copy.deepcopy(source.doc), copy.deepcopy(source.doc)
    first["markets"][0].update(kn=old, kr=2)
    more["markets"][0].update(kn=[rung(23)], kr=1)
    assert [r["offer"]["line"] for r in ws._exchange_rows("nba", first, more, NOW)] == [22.5]
    assert len(ws._exchange_contracts("nba", first, more, NOW)) == 1


def test_with_the_key_the_contracts_are_kept_for_the_stream(source, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_BOOK_KALSHI_PROPS", "1")
    monkeypatch.setitem(ws._KALSHI_FEED, "key", True)
    ws._build(None, "nba")
    assert [q["l"] for _, q, _ in ws._exchange_kept(ws._SNAP["nba"]["exchange_kept"])] == [22.5]


@pytest.mark.parametrize("status", [200, 304])
def test_a_board_answer_says_whether_the_sports_service_has_the_key(monkeypatch, status):
    monkeypatch.setattr(ws, "_token", lambda srv: ("t", "http://sports.invalid"))
    said = {}

    def opened(base, path_q, head, timeout):
        if status == 304:
            raise urllib.error.HTTPError(path_q, 304, "same", dict(said), io.BytesIO(b""))
        r = io.BytesIO(json.dumps({"records": []}).encode())
        r.headers = dict(said)
        return r
    monkeypatch.setattr(ws, "_open_routed", opened)
    ask = lambda path: ws._service(None, path, None, "e", 5)
    ask("/api/sports/board")
    assert ws._KALSHI_FEED["key"] is False
    said["X-Kalshi-Feed"] = "1"
    ask("/api/sports/games")                                                  # only a board answer says it
    assert ws._KALSHI_FEED["key"] is False
    ask("/api/sports/board")
    assert ws._KALSHI_FEED["key"] is True
    said.clear()                                                              # the key was taken away
    ask("/api/sports/board")
    assert ws._KALSHI_FEED["key"] is False


def test_a_failed_board_read_says_nothing_about_the_key(monkeypatch):
    monkeypatch.setattr(ws, "_token", lambda srv: ("t", "http://sports.invalid"))
    monkeypatch.setattr(ws, "_hold", lambda path, query: {"until": 0})
    ws._KALSHI_FEED["key"] = True

    def refused(*a):
        raise urllib.error.HTTPError("/x", 503, "down", {}, io.BytesIO(b"{}"))
    monkeypatch.setattr(ws, "_open_routed", refused)
    assert ws._service(types.SimpleNamespace(), "/api/sports/board", None, None, 5)[0] == 503 and ws._KALSHI_FEED["key"] is True
