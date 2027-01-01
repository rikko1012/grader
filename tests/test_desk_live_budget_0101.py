"""Bound the actual sends of the single-process live desk under member load.

Every external transport is a local response tape. The same exchange state
is exercised by all sports, all pages, and both reads of a Polymarket quote.
"""
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from email.utils import formatdate
from types import SimpleNamespace

import pytest
import requests

import feedgate
import workspace_desk_kalshi as kalshi
import workspace_desk_live as live
import workspace_desk_poly as poly
from workspace_desk_budget import Exchange, Busy
from tests import test_desk_live_0101 as p
from tests import test_desk_kalshi_0101 as k


T = k.NOW
KEY = ("nba", 0, 0)
STOP_CODES = (401, 403, 429, 503)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    def no_wire(*args, **kwargs):
        pytest.fail("Unexpected real network access")
    monkeypatch.setattr(requests.sessions.Session, "request", no_wire)
    monkeypatch.setattr(live.membudget, "optional_turn", lambda n: nullcontext(True))
    monkeypatch.setattr(poly.background_turn, "allocation", lambda *a, **kw: nullcontext(True))
    monkeypatch.setattr(poly, "_GAMES", OrderedDict())
    monkeypatch.setattr(poly, "_SENDS", deque(maxlen=poly._SENDS.maxlen))
    monkeypatch.setattr(poly, "_LIMITS", {})
    # Reset counters for each independent scenario but retain the production limits.
    for provider in (poly, kalshi):
        monkeypatch.setattr(provider, "_BUDGET", Exchange(provider._BUDGET._recent.maxlen))
    monkeypatch.delenv("SCOUT_DESK_LIVE", raising=False)
    now = p.Clock()
    now.t = T
    monkeypatch.setattr(live, "time", SimpleNamespace(time=now))
    return now


class Traffic:
    def __init__(self, clock):
        self.clock = clock
        self.sends = {"gamma": [], "books": [], "milestones": [], "live_data": [], "events": []}
        self.fail = None
        self.code = 429
        self.retry = "111"
        self.empty = False

    def listing(self, sport, offset):
        if self.empty:
            return []
        t = self.clock()
        event = p.event(sport, startTime=p.iso(t-100), updatedAt=p.iso(t-1))
        market, = event["markets"]
        market.update(gameStartTime=event["startTime"])
        if offset == 1:
            # One real second page on the fixture. Tokens remain distinct.
            for i in range(1, poly.MAX_MARKETS+1):
                event["markets"].append(dict(market, id=str(i+110), conditionId=f"0x{i:064x}",
                                             clobTokenIds=[str(i*2+100), str(i*2+101)]))
        return [event]

    def poly(self, sport, *, offset, page, now):
        def send(url, **kwargs):
            assert url in (poly._EVENTS, poly._BOOKS)
            assert kwargs["allow_redirects"] is False
            key = "gamma" if url == poly._EVENTS else "books"
            self.sends[key].append(now())
            if key == self.fail:
                result = p.Reply(None, now(), self.code, **{"Retry-After": self.retry})
            elif key == "gamma":
                assert kwargs["params"]["offset"] == offset
                result = p.Reply(self.listing(sport, offset), now())
            else:
                assert 0 < len(kwargs["json"]) <= poly.MAX_MARKETS*2
                result = p.Reply(p.books(int(now()*1000)), now())
            return nullcontext(result)
        return poly.fetch(sport, offset=offset, page=page, now=now, get=send, post=send)

    def kalshi(self, sport, *, now):
        tape = k.Tape(sport)
        tape.live["details"]["last_updated_ts"] = int(now())-2
        def record(index, resp):
            key = ("milestones", "live_data", "events")[index]
            self.sends[key].append(now())
            resp.headers["Date"] = formatdate(now()-1, usegmt=True)
            if key == self.fail:
                resp.status_code = self.code
                resp.headers["Retry-After"] = self.retry
        tape.modify = record
        return kalshi.fetch(sport, get=tape.get, now=now)

    def counts(self):
        return {name: len(times) for name, times in self.sends.items()}


@pytest.mark.parametrize("exchange,endpoint", [
    ("polymarket", "gamma"), ("polymarket", "books"), ("kalshi", "milestones"),
    ("kalshi", "live_data"), ("kalshi", "events"),
])
@pytest.mark.parametrize("code", STOP_CODES)
def test_every_refusal_stops_the_exchange_and_suppresses_all_cached_prices(clock, exchange, endpoint, code):
    tape = Traffic(clock)
    fetch = tape.poly if exchange == "polymarket" else tape.kalshi
    budget = poly._BUDGET if exchange == "polymarket" else kalshi._BUDGET
    source = live._Source(exchange, fetch, clock=clock, spawn=p.Immediate)
    assert source.read(KEY)["games"][0]["markets"]
    clock.t += 3
    tape.fail, tape.code = endpoint, code
    tape.retry = formatdate(clock()+450, usegmt=True)
    failure = source.read(("nfl", 0, 0))
    assert not any(game["markets"] for game in failure["games"])
    if endpoint == "books":
        assert failure["games"][0]["score"] and failure["delayed"]
    assert budget.until == source.cool == T+453
    paused = tape.counts()
    # The already cached NBA quote was good. It must now be withheld too.
    row = source.read(KEY)
    assert row["games"][0]["score"] and not row["games"][0]["markets"]
    assert row["delayed"] and row["retry"] == (T+453)*1000
    tape.fail = None
    clock.t += 3
    if exchange == "polymarket":
        # Cached listing would normally cause a CLOB call, a new offset or
        # sport would instead call Gamma. Both must stay completely silent.
        cached = tape.poly("nba", offset=0, page=0, now=clock)
        assert cached["delayed"] and not cached["games"][0]["markets"]
        with pytest.raises(Busy):
            tape.poly("cbb", offset=3, page=1, now=clock)
    else:
        with pytest.raises(Busy):
            tape.kalshi("cbb", now=clock)
    for t in (T+10, T+95, T+452.999):
        clock.t = t
        assert not source.read(("cfb", 0, 0))["games"]
        assert tape.counts() == paused
    clock.t = T+453
    restored = source.read(("cfb", 0, 0))
    assert restored["games"][0]["markets"] and not restored["delayed"]


@pytest.mark.parametrize("code,minimum", [(401,300), (403,300), (429,60), (503,60)])
def test_floor_for_short_retry_and_other_exchange_stays_independent(clock, code, minimum):
    tape = Traffic(clock)
    tape.fail, tape.code, tape.retry = "books", code, "1"
    result = tape.poly("nba", offset=0, page=0, now=clock)
    assert result["delayed"] and not result["games"][0]["markets"]
    assert poly._BUDGET.until == T+minimum
    assert tape.kalshi("nba", now=clock)[0]["markets"] and not kalshi._BUDGET.until


def test_partial_minute_admission_at_last_kalshi_step_keeps_verified_score(clock):
    tape = Traffic(clock)
    for _ in range(58):
        kalshi._BUDGET.reserve(clock())
    game, = tape.kalshi("nba", now=clock)
    assert game["score"] and game["delayed"] and not game["markets"]
    assert not tape.sends["events"]
    assert kalshi._BUDGET.next_attempt(clock()) == T+60
    with pytest.raises(Busy):
        tape.kalshi("nfl", now=clock)
    assert len(tape.sends["milestones"]) == 1


def test_failed_requests_consume_budget_but_rejected_requests_do_not(clock):
    calls = []
    def timeout(*a, **kw):
        calls.append(clock())
        raise requests.Timeout("busy")
    for _ in range(60):
        with pytest.raises(requests.Timeout):
            kalshi.fetch("nba", get=timeout, now=clock)
    clock.t += 59.999
    with pytest.raises(Busy):
        kalshi.fetch("nfl", get=timeout, now=clock)
    assert len(calls) == 60
    clock.t = T+60
    with pytest.raises(requests.Timeout):
        kalshi.fetch("nfl", get=timeout, now=clock)
    assert len(calls) == 61


def test_host_gate_wait_is_outside_physical_send_counter(monkeypatch, clock):
    def gate(dispatch, service, max_wait):
        assert service == "web" and max_wait <= .5
        def wrapped(url, **kw):
            clock.t += .4
            return dispatch(url, **kw)
        return wrapped
    monkeypatch.setattr(feedgate, "wrap_get", gate)
    calls = []
    def local(url, **kwargs):
        assert url == poly._EVENTS and not kwargs["allow_redirects"]
        calls.append(clock())
        return nullcontext(p.Reply([], at=clock()))
    monkeypatch.setattr(requests, "get", local)
    assert not poly.fetch("nba", now=clock)["games"]
    assert list(poly._SENDS) == calls == [T+.4]
    clock.t += 3
    def held(*args, **kwargs):
        def denied(*a, **kw):
            raise feedgate.Held("gamma-api.polymarket.com", clock()+123, "hold", clock())
        return denied
    monkeypatch.setattr(feedgate, "wrap_get", held)
    with pytest.raises(feedgate.Held):
        poly.fetch("nfl", now=clock)
    assert poly._BUDGET.until == clock()+123
    assert list(poly._SENDS) == calls == [T+.4]


def peak(times, window):
    """Maximum observed sends in any half-open sliding interval."""
    times = sorted(times)
    start = maximum = 0
    for i, now in enumerate(times):
        while now-times[start] >= window:
            start += 1
        maximum = max(maximum, i+1-start)
    return maximum


def test_listing_budget_reaches_exact_hourly_ceiling_across_leagues(clock):
    tape = Traffic(clock)
    tape.empty = True
    for i in range(210):
        clock.t = T+10*i
        tape.poly(poly.SUPPORTED[i%14], offset=i%161, page=0, now=clock)
    assert len(tape.sends["gamma"]) == 210
    clock.t = T+3599.999
    with pytest.raises(Busy):
        tape.poly("nba", offset=8, page=0, now=clock)
    assert len(tape.sends["gamma"]) == len(poly._SENDS) == 210
    clock.t = T+3600
    tape.poly("nba", offset=8, page=0, now=clock)
    assert len(tape.sends["gamma"]) == 211 and peak(tape.sends["gamma"], 3600) == 210


def test_700_members_overlapping_requests_small_pool_true_send_counts(clock, monkeypatch):
    """700 pending member reads per wave, 6 threads. Hold the two background
    readers until the entire wave has joined, then run their real transports
    against separate mocked tapes and measure dispatch rather than cache hits.
    """
    tape = Traffic(clock)
    pending, launched = {}, []
    class Deferred:
        def __init__(self, target, args, name, **kwargs):
            self.name = name
            self.run = lambda: target(*args)
        def start(self):
            launched.append(self.name)
            pending[self.name] = self.run
    monkeypatch.setattr(live, "_POLY", live._Source("polymarket", tape.poly, clock, Deferred))
    monkeypatch.setattr(live, "_KALSHI", live._Source("kalshi", tape.kalshi, clock, Deferred))
    def peers(start):
        count = 0
        for member in range(start, 700, 6):
            league = kalshi.SUPPORTED[member%4]
            query = {} if member%3 else {"offset":str(member%161), "batch":str(member%24)}
            code, doc = live.read(league, query)
            assert code == 200 and 0 < len(doc["sources"]) <= 2
            count += 1
        return count
    with ThreadPoolExecutor(max_workers=6) as users:
        for wave in range(61):
            clock.t = T + 2*wave
            # First two join each lane, then concurrent members page or
            # switch leagues before either reader has returned.
            index, page = (1, 1) if wave == 1 else (wave+1, 0)
            assert live.read("nba", {"offset":str(index), "batch":str(page)})[0] == 200
            assert live.read(kalshi.SUPPORTED[wave%4], {})[0] == 200
            assert sum(users.map(peers, range(2,8))) + 2 == 700
            assert len(launched) == len(pending) <= 2
            for work in pending.values():
                work()
            pending.clear()
            launched.clear()
    s = tape.sends
    poly_sends = sorted(s["gamma"] + s["books"])
    kalshi_sends = sorted(s["milestones"] + s["live_data"] + s["events"])
    assert s["books"][:2] == [T, T+2] and T+2 not in s["gamma"]
    assert peak(poly_sends, 60) == 40 and peak(kalshi_sends, 60) == 60
    assert len(poly_sends) > 80 and len(kalshi_sends) > 120
    print("700 members x 61 waves", tape.counts(), "rolling peak", peak(poly_sends,60), peak(kalshi_sends,60))
