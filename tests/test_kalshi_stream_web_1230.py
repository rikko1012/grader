"""The web service's Kalshi tab reads the sports service's live stream when there is one, and the public list as before when there is not.
Made-up players and tickers; no request leaves this test."""
import json
from datetime import datetime, timezone

import pytest

import book_providers as bp

NOW = 2_000_000_000.0
EVENT = "33MAY18NYKBOS"


def market(series, n, seen=None, league="nba", bid=.44, ask=.46, name="Mae Upton"):
    m = {"ticker": f"{series}-{EVENT}-NYKMUPTON7-{n}", "event_ticker": f"{series}-{EVENT}", "yes_sub_title": f"{name}: {n}+", "floor_strike": n - .5, "status": "active",
         "yes_ask_dollars": f"{ask:.4f}", "no_ask_dollars": f"{1 - bid:.4f}", "occurrence_datetime": datetime.fromtimestamp(NOW + 9000, timezone.utc).isoformat()}
    return m if seen is None else dict(m, league=league, series=series, seen=seen)


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setenv("SCOUT_BOOK_KALSHI_PROPS", "1")
    monkeypatch.setenv("SCOUT_DFS_KALSHI_PROPS", "1")
    monkeypatch.setattr(bp, "_STATE", {})
    box = type("Box", (), {})()
    box.now, box.doc, box.asked, box.requests = NOW, {"state": "off", "markets": []}, 0, []

    def live():
        box.asked += 1
        if isinstance(box.doc, Exception):
            raise box.doc
        return box.doc

    def fetch(url, timeout=None, tries=1):
        series = url.split("series_ticker=")[1].split("&")[0]
        box.requests.append(series)
        return 200, json.dumps({"markets": [market(series, 20)] if series.startswith("KXNBA") else []}).encode(), None

    def turn(seconds=0):
        box.now += seconds
        return bp.poll_kalshi_props(None, fetch=fetch, clock=lambda: box.now)
    box.turn = turn
    monkeypatch.setattr(bp, "KALSHI_LIVE", live)
    return box


@pytest.mark.parametrize("doc", [{"state": "off", "markets": []}, {"state": "stopped", "markets": []}, None, RuntimeError("down")])
def test_without_a_stream_the_public_reader_works_as_before(web, monkeypatch, doc):
    web.doc = doc
    for _ in range(9):
        web.turn(5)
    with_hook, st = list(web.requests), bp.state("kalshi_props")
    offers = list(st["offers"])
    assert len(with_hook) == 9 and web.asked == 1 and len(offers) == 4       # one look at the sports service in ten minutes
    monkeypatch.setattr(bp, "KALSHI_LIVE", None)
    monkeypatch.setattr(bp, "_STATE", {})
    web.now, web.requests[:] = NOW, []
    for _ in range(9):
        web.turn(5)
    assert web.requests == with_hook and bp.state("kalshi_props")["offers"] == offers


def test_the_stream_replaces_the_requests_and_brings_the_series_the_tab_never_had(web):
    web.doc = {"state": "live", "markets": [market(s, 20, NOW - 30) for s in ("KXNBAPTS", "KXNBAREB", "KXNBAAST", "KXNBA3PT", "KXNBAPRA", "KXNBASTL", "KXNBAUNKNOWN")]
               + [dict(market(s, 20, NOW - 30, "nfl"), ticker=f"{s}-33MAY18BUFKC-BUFMUPTON7-20", event_ticker=f"{s}-33MAY18BUFKC")
                  for s in ("KXNFLPASSYDS", "KXNFLRECYDS", "KXNFLRSHYDS", "KXNFLREC", "KXNFLPASSTDS")]}
    web.turn()
    offers = bp.offers("kalshi_props", "nba", NOW)
    assert web.requests == [] and {o["stat"] for o in offers} == {"points", "rebounds", "assists", "threes", "pra", "steals"}
    assert all(o["observed_at"] == NOW - 30 and (o["over"]["price"], o["under"]["price"]) == (.46, .56) for o in offers)
    for _ in range(11):
        web.turn(5)
    assert web.asked == 1 and web.requests == []
    web.turn(5)
    assert web.asked == 2


def test_only_the_series_the_stream_is_silent_on_are_requested(web):
    web.doc = {"state": "live", "markets": [market("KXNBAPTS", 20, NOW)]}
    for _ in range(8):
        web.turn(5)
    assert len(web.requests) == 8 and "KXNBAPTS" not in web.requests


def test_the_newer_reading_wins_and_a_dead_stream_hands_back(web):
    for _ in range(9):
        web.turn(5)
    st = bp.state("kalshi_props")
    read = st["series"]["KXNBAPTS"]["at"]
    web.doc = {"state": "live", "markets": [market("KXNBAPTS", 20, read - 10, bid=.20, ask=.22)]}
    st["stream_next"] = 0
    web.turn(1)
    get = lambda: next(o for o in bp.offers("kalshi_props", "nba", web.now) if o["stat"] == "points")
    assert get()["observed_at"] == read                                       # a late list or a late stream never covers a newer price
    web.doc["markets"][0]["seen"] = read + 20
    st["stream_next"] = 0
    web.turn(1)
    assert get()["over"]["price"] == .22 and get()["observed_at"] == read + 20
    web.doc = RuntimeError("down")
    n = len(web.requests)
    web.turn(300)
    for _ in range(9):
        web.turn(5)
    assert "KXNBAPTS" in web.requests[n:] and get()["over"]["price"] == .46


def test_an_old_or_future_price_and_the_switch(web, monkeypatch):
    web.doc = {"state": "live", "markets": [market("KXNBAPTS", 20, NOW - 1300), market("KXNBAREB", 20, NOW + 60), dict(market("KXNBAAST", 20, NOW), seen="x")]}
    web.turn()
    assert not [o for o in bp.offers("kalshi_props", "nba", NOW) if o["observed_at"] != NOW]
    monkeypatch.setenv("SPORTS_KALSHI_FEED", "0")
    asked = web.asked
    web.turn(700)
    assert web.asked == asked
