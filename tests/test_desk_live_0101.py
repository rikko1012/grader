"""Local live-reader integration. No wall-clock sleeps, saved events or network."""
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import datetime, timezone
from email.utils import formatdate
import json
import threading
from types import SimpleNamespace

import pytest

import workspace_desk_live as live
import workspace_desk_poly as poly


T = 1_900_000_000
MS = T * 1000
KEY = ("nba", 0, 0)
CONDITION = "0x" + "a"*64


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


class Clock:
    t = T

    def __call__(self):
        return self.t


class Immediate:
    def __init__(self, target, args, **kw):
        self.work = lambda: target(*args)

    def start(self):
        self.work()


class Reply:
    def __init__(self, body, at=T, status=200, **headers):
        self.status_code = status
        self.headers = {"Date": formatdate(at, usegmt=True), **headers}
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()

    def iter_content(self, size):
        assert size <= 65536
        for i in range(0, len(self.body), size):
            yield self.body[i:i+size]

    def raise_for_status(self):
        if self.status_code >= 400:
            error = RuntimeError("private upstream detail")
            error.response = self
            raise error


def responder(response, calls=None):
    def send(url, **kwargs):
        assert url in (poly._BOOKS, poly._EVENTS)
        assert kwargs["stream"] and not kwargs["allow_redirects"]
        assert 0 < max(kwargs["timeout"]) <= 4 and "Authorization" not in kwargs["headers"]
        if calls is not None:
            calls.append((url, kwargs))
        return nullcontext(response)
    return send


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    import requests
    def forbidden(*a, **kw):
        pytest.fail("Unexpected network access")
    monkeypatch.setattr(requests.sessions.Session, "request", forbidden)
    monkeypatch.setattr(live.membudget, "optional_turn", lambda n: nullcontext(True))
    monkeypatch.setattr(poly.background_turn, "allocation", lambda *a, **kw: nullcontext(True))
    monkeypatch.setattr(poly, "_GAMES", OrderedDict())
    monkeypatch.setattr(poly, "_SENDS", deque(maxlen=210))
    monkeypatch.setattr(poly, "_LIMITS", {})
    monkeypatch.setattr(poly, "_BUDGET", poly.Exchange(40))
    monkeypatch.delenv("SCOUT_DESK_LIVE", raising=False)
    now = Clock()
    monkeypatch.setattr(live, "time", SimpleNamespace(time=now))
    return now


def event(sport="nba", **changes):
    active = dict(active=True, archived=False, closed=False)
    name = "Away vs Home"
    market = dict(**active, id="101", gameId=11, enableOrderBook=True, acceptingOrders=True,
                  clobTokenIds=["11", "22"], outcomes='["Away","Home"]', sportsMarketType="moneyline",
                  conditionId=CONDITION, question=name, gameStartTime=iso(T-100),
                  bestBid=0.01, bestAsk=0.99)
    data = dict(**active, id="81", gameId=11, live=True, ended=False, title=name, score="13-14",
                period="Q1", elapsed="08:32", startTime=iso(T-100), updatedAt=iso(T-5),
                tags=[{"id": i} for i in {100639, poly.TAGS[sport]}], markets=[market])
    if sport == "cbb":
        data["seriesSlug"] = "ncaa-cbb"
    if sport == "lol":
        data["series"] = [{"id": "10311"}]
    return {**data, **changes}


def book(token, stamp, top, bid, n):
    return dict(asset_id=token, market=CONDITION, timestamp=str(stamp),
                asks=[dict(price="0.91", size="1"), dict(price=str(top), size=str(n))],
                bids=[dict(price=str(bid), size="9"), dict(price="0.07", size="8")])


def books(ms=MS):
    return [book("22", ms-1200, .43, .39, 7), book("11", ms-450, .60, .58, 3)]


def run(clock, events, orders, calls=None, sport="nba", **kw):
    return poly.fetch(sport, now=clock, get=responder(Reply(events, clock()), calls),
                      post=responder(Reply(orders, clock()), calls), **kw)


@pytest.mark.parametrize("sport", poly.SUPPORTED)
def test_complete_live_receipt_all_configured_leagues(sport, clock):
    calls = []
    batch = run(clock, [event(sport)], books(), calls, sport)
    assert [p[0] for p in calls] == [poly._EVENTS, poly._BOOKS]
    params = calls[0][1]["params"]
    assert params["live"] == "true" and params["closed"] == "false"
    assert (params["series_id"] == "10311" if sport == "lol" else params["tag_id"] == poly.TAGS[sport])
    assert calls[1][1]["json"] == [{"token_id": "11"}, {"token_id": "22"}]
    assert batch["pages"] == 1 and batch["after"] is None and not batch["delayed"]
    game, = batch["games"]
    assert (game["id"], game["score"], game["stamp"], game["until"]) == ("81", "13-14", MS-5000, MS+85000)
    market, = game["markets"]
    assert market["kind"] == "winner" and market["seen"] == MS-1200
    assert market["until"] == MS-1200 + poly.PRICE_MS
    assert market["sides"] == [
        {"label": "Away", "bid": .58, "ask": .60, "size": 3},
        {"label": "Home", "bid": .39, "ask": .43, "size": 7},
    ]
    assert CONDITION not in json.dumps(batch)


@pytest.mark.parametrize("field,value", [
    ("score", ""), ("score", "Final 80-77"), ("updatedAt", iso(T-90)), ("updatedAt", iso(T+4)),
    ("startTime", iso(T+1)), ("live", 1), ("ended", None), ("paused", True),
    ("closed", True), ("status", "suspended"), ("period", "FT"), ("tags", [{"id":"745"}]),
    ("archived", True), ("score", "x"), ("elapsed", "postponed")])
def test_invalid_or_completed_score_never_loads_order_books(clock, field, value):
    calls = []
    result = run(clock, [event(**{field:value})], books(), calls)
    assert len(calls) == 1 and result["games"] == [] and not result["delayed"]


@pytest.mark.parametrize("sport", ["lol", "cbb"])
def test_generic_tag_is_insufficient_for_overlapping_leagues(sport, clock):
    row = event(sport, series=[], seriesSlug="ncaa-womens")
    assert not run(clock, [row], books(), sport=sport)["games"]


@pytest.mark.parametrize("failure", [
    "duplicate", "single", "closed", "wrong_condition", "crossed", "zero_size", "infinite",
    "too_far_apart", "future", "conflicting_pair", "malformed", "nonpositive", "missing_bid"])
def test_invalid_pair_keeps_only_the_verified_score(failure, clock):
    data = books()
    first = data[0]
    if failure == "duplicate":
        data.append(first)
    elif failure == "single":
        data.pop()
    elif failure == "closed":
        first["closed"] = True
    elif failure == "wrong_condition":
        first["market"] = "0x"+"b"*64
    elif failure == "crossed":
        first["bids"][0]["price"] = ".48"
    elif failure == "zero_size":
        first["asks"][1]["size"] = 0
    elif failure == "infinite":
        first["asks"][1]["size"] = "1e309"
    elif failure == "too_far_apart":
        first["timestamp"] = str(MS-4100)
    elif failure == "future":
        first["timestamp"] = str(MS+5000)
    elif failure == "conflicting_pair":
        first["bids"][0]["price"] = ".30"
        first["asks"][1]["price"] = ".35"
    elif failure == "malformed":
        first["asks"] = ["not an order"]
    elif failure == "nonpositive":
        first["asks"][0]["price"] = "0"
    elif failure == "missing_bid":
        first["bids"] = []
    game, = run(clock, [event()], data)["games"]
    assert game["score"] == "13-14" and not game["markets"]


def test_same_league_pricing_refresh_never_restamps_game_or_reuses_order_book(clock):
    calls = []
    a = run(clock, [event()], books(), calls)
    clock.t += 15
    b = run(clock, [], books(MS+15000), calls)
    assert [p[0] for p in calls] == [poly._EVENTS, poly._BOOKS, poly._BOOKS]
    assert a["revision"] == b["revision"] and a["games"][0]["stamp"] == b["games"][0]["stamp"]
    assert b["games"][0]["markets"][0]["seen"] == MS+15000-1200
    clock.t = T+poly.DISCOVERY_S
    c = run(clock, [], books(), calls)
    assert c["revision"] > a["revision"] and not c["games"] and len(calls) == 4


def test_oversize_list_halves_next_page_and_never_caches_partial_results(clock):
    def oversized(*a, **kw):
        response = Reply(None)
        response.iter_content = lambda size: (b"x"*65536 for _ in range(97))
        return nullcontext(response)
    with pytest.raises(poly._Large):
        poly.fetch("nba", now=clock, get=oversized, post=pytest.fail)
    assert not poly._GAMES and poly._LIMITS["nba"] == 3
    clock.t += 3
    calls = []
    batch = run(clock, [None, None, event()], books(), calls, offset=3)
    assert calls[0][1]["params"]["limit"] == 3 and batch["after"] == 6
    clock.t += 3
    assert run(clock, [None]*3, [], offset=160)["after"] is None


@pytest.mark.parametrize("url,header", [
    (poly._EVENTS, {"Age":"36"}), (poly._BOOKS, {"Age":"11"}),
    (poly._BOOKS, {"Date":formatdate(T-13, usegmt=True)}),
    (poly._EVENTS, {"Date":formatdate(T+6, usegmt=True)}),
    (poly._EVENTS, {"Age":"-1"}), (poly._BOOKS, {"Age":"invalid"}),
])
def test_old_transport_receipts_are_denied_before_decoding(clock, url, header):
    with pytest.raises(ValueError):
        poly._receive(url, responder(Reply([], **header)), clock, pytest.fail, 1024)


def test_guard_before_json_and_cold_admission_denial(clock, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(poly.background_turn, "allocation", lambda *a, **kw: nullcontext(False))
        m.setattr(poly.json, "loads", lambda *_: pytest.fail("unexpected JSON parser call"))
        with pytest.raises(RuntimeError):
            run(clock, [event()], books())
    assert not poly._GAMES
    m = live._Source("polymarket", pytest.fail, clock=clock, spawn=Immediate)
    with monkeypatch.context() as ctx:
        ctx.setattr(live.membudget, "optional_turn", lambda n: nullcontext(False))
        result = m.read(KEY)
        assert result["state"] == "failed" and not result["games"]
        assert m.active is None and result["retry"] >= MS+8000


def test_discovery_subbudget_bounds_both_call_rate_and_cache(clock):
    calls = []
    for offset in range(14):
        run(clock, [], [], calls, offset=offset)
        clock.t += 2
    assert len(poly._GAMES) == 12 and len(calls) == 14
    clock.t -= 1
    with pytest.raises(RuntimeError):
        run(clock, [], [], calls, offset=20)
    clock.t += 1
    poly._SENDS.extend([T]*210)
    with pytest.raises(RuntimeError):
        run(clock, [], [], calls, offset=20)
    assert len(calls) == 14
    clock.t = T+3600
    run(clock, [], [], calls, offset=20)
    assert len(calls) == 15


def test_order_book_failure_has_verified_score_only_and_honors_retry(clock):
    calls = []
    rejected = responder(Reply(None, status=429, **{"Retry-After":"97"}), calls)
    first = poly.fetch("nba", now=clock, get=responder(Reply([event()])), post=rejected)
    assert first["delayed"] and first["games"][0]["markets"] == []
    clock.t += 15
    second = poly.fetch("nba", now=clock, get=pytest.fail, post=rejected)
    assert len(calls) == 1 and second["delayed"] and second["games"][0]["score"] == "13-14"
    assert poly._BUDGET.until == T+97


@pytest.mark.parametrize("status,header,delay", [
    (429, "120", 120), (503, "2", 60), (403, "10", 300),
    (503, formatdate(T+7200, usegmt=True), 7200), (429, "172800", 172800),
    (429, "1e308", 300), (429, "1e309", 300), (429, "nan", 300),
    (429, "infinity", 300), (429, "9"*200, 300), (429, "malformed", 300),
    (503, "-7", 300), (429, "", 60),
])
def test_retry_after_bounded_in_transport_and_shared_reader(clock, status, header, delay):
    def fail(sport, *, offset, page, now):
        reply = Reply(None, status=status, **{"Retry-After":header})
        return poly.fetch(sport, now=now, get=responder(reply), post=pytest.fail)
    reader = live._Source("polymarket", fail, clock=clock, spawn=Immediate)
    row = reader.read(KEY)
    assert row["state"] == "failed" and row["games"] == []
    assert row["retry"] == MS+1000*delay
    assert poly._BUDGET.until == reader.cool == T+delay
    assert "private upstream" not in json.dumps(row)
    clock.t += delay-1
    assert reader.read(("nfl", 0, 0))["state"] == "waiting"
    assert reader.active is None


def test_shared_lane_nonblocking_even_during_different_league_burst(clock):
    calls, threads = [], []
    entered, complete = threading.Event(), threading.Event()
    def worker(sport, *, now):
        calls.append(sport)
        entered.set()
        assert complete.wait(10)
        return []
    def spawn(**kwargs):
        threads.append(threading.Thread(**kwargs))
        return threads[-1]
    source = live._Source("kalshi", worker, clock=clock, spawn=spawn)
    try:
        assert source.read(KEY)["state"] == "checking"
        assert entered.wait(5)
        with ThreadPoolExecutor(max_workers=6) as users:
            rows = list(users.map(source.read, [KEY, ("nfl", 0, 0)]*60))
        assert all(row["state"] == ("waiting" if i%2 else "checking") for i, row in enumerate(rows))
        assert calls == ["nba"] and len(threads) == 1
    finally:
        complete.set()
        for thread in threads:
            thread.join(5)
    assert not threads[0].is_alive() and source.active is None
    row = source.read(KEY)
    assert row["state"] == "ready" and row["games"] == [] and row["retry"] == MS+35000
    assert calls == ["nba"]


def test_thread_launch_failure_releases_permit_and_retries(clock):
    attempts = []
    def launch(**kwargs):
        attempts.append(kwargs["name"])
        if len(attempts) == 1:
            raise RuntimeError("thread exhaustion")
        return Immediate(**kwargs)
    source = live._Source("kalshi", lambda *a, **kw: [], clock=clock, spawn=launch)
    first = source.read(KEY)
    assert first["state"] == "waiting" and source.active is None and first["retry"] == MS+5000
    assert source.read(KEY)["state"] == "waiting" and len(attempts) == 1
    clock.t += 5
    assert source.read(KEY)["state"] == "ready" and len(attempts) == 2


def test_old_order_book_and_score_expire_separately_while_reader_occupied(clock):
    def load(sport, *, offset, page, now):
        return run(now, [event()], books())
    source = live._Source("polymarket", load, clock=clock, spawn=Immediate)
    row = source.read(KEY)
    assert row["state"] == "ready" and row["retry"] == MS+15000
    first, = row["games"]
    quote, = first["markets"]
    source.active = ("nfl", 0, 0)
    clock.t = (quote["until"]-1)/1000
    row = source.read(KEY)
    assert row["state"] == "waiting" and row["checked"] == MS
    assert row["games"][0]["markets"] == [quote]
    clock.t = quote["until"]/1000
    assert source.read(KEY)["games"] == [{**first, "markets": []}]
    clock.t = first["until"]/1000
    assert source.read(KEY)["games"] == []


def test_backwards_clock_never_revives_prices(clock):
    source = live._Source("polymarket", lambda *a, **kw: run(clock, [event()], books()),
                          clock=clock, spawn=Immediate)
    assert source.read(KEY)["games"]
    clock.t -= .2
    assert source.read(KEY)["games"] == [] and KEY not in source.recent
    clock.t = T
    assert source.read(KEY)["games"] == []


def test_failed_refresh_discards_prior_books_then_recovers_on_next_request(clock):
    calls = []
    def worker(sport, *, now):
        calls.append(now())
        if len(calls) == 2:
            raise TimeoutError("sensitive exception")
        return [dict(id="1", source="kalshi", stamp=int(now()*1000), start=MS-10,
                     until=MS+90000, delayed=True, markets=[])]
    source = live._Source("kalshi", worker, clock=clock, spawn=Immediate)
    first = source.read(KEY)
    assert first["games"] and first["delayed"] and first["retry"] == MS+10000
    clock.t += 10
    row = source.read(KEY)
    assert row["state"] == "failed" and row["games"] == [] and row["retry"] == MS+18000
    assert "sensitive" not in json.dumps(row)
    clock.t += 8
    assert source.read(KEY)["games"] and len(calls) == 3


def test_memory_bounded_across_pages_and_sports(clock):
    def load(sport, *, offset, page, now):
        return dict(games=[], pages=1, after=None, delayed=False)
    source = live._Source("polymarket", load, clock=clock, spawn=Immediate)
    for offset in range(23):
        assert source.read(("nba", offset, 0))["state"] == "ready"
        clock.t += 1
    assert len(source.recent) == 16 and KEY not in source.recent and source.active is None


@pytest.mark.parametrize("sport,query,code", [
    ("foo", {}, 404), ("NBA", {}, 404), ("nba", {"offset":"161"}, 400),
    ("nba", {"offset":False}, 400), ("nba", {"offset":"00"}, 400),
    ("nba", {"offset":"-1"}, 400), ("nba", {"batch":str(poly.MAX_PAGES)}, 400),
    ("nba", {"batch":"04"}, 400), ("nba", {"batch":"2.0"}, 400),
    ("nba", {"batch":"1\n"}, 400), ("nba", {"batch":1}, 400),
])
def test_rejected_requests_do_not_launch_any_work(clock, monkeypatch, sport, query, code):
    for provider in ("_POLY", "_KALSHI"):
        monkeypatch.setattr(live, provider, SimpleNamespace(read=lambda *_: pytest.fail("launched worker")))
    assert live.read(sport, query)[0] == code
    monkeypatch.setenv("SCOUT_DESK_LIVE", "OFF")
    assert live.read("nba", {})[0] == 404


@pytest.mark.parametrize("sport,query,sources", [
    ("nba", {}, ["polymarket", "kalshi"]), ("cfb", {}, ["polymarket", "kalshi"]),
    ("nba", {"batch":"1"}, ["polymarket"]), ("nba", {"offset":"1"}, ["polymarket"]),
    ("soccer", {}, ["polymarket"]), ("nhl", {}, ["polymarket"]),
])
def test_combined_read_only_requests_applicable_exchange_pages(clock, monkeypatch, sport, query, sources):
    calls = []
    def source(name):
        def read(key):
            calls.append((name, key))
            return {"source":name}
        return SimpleNamespace(read=read)
    monkeypatch.setattr(live, "_POLY", source("polymarket"))
    monkeypatch.setattr(live, "_KALSHI", source("kalshi"))
    status, data = live.read(sport, query)
    key = sport, int(query.get("offset", 0)), int(query.get("batch", 0))
    assert calls == [(name, key) for name in sources]
    assert status == 200 and data["now"] == MS and data["sport"] == sport
    assert data["sources"] == [{"source":name} for name in sources]
