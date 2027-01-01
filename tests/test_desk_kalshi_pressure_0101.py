"""Offline integration of the production Desk limiter, ordinary reads and member cache."""
from contextlib import nullcontext
from email.utils import formatdate
from types import SimpleNamespace

import pytest
import requests

import kalshi
import workspace_desk_kalshi as desk
import workspace_desk_live as live
from tests.test_desk_kalshi_0101 import NOW, Tape
from tests.test_desk_live_0101 import Immediate
from tests.test_kalshi_ratelimit import Resp, Session


@pytest.fixture
def clock(monkeypatch):
    def deny(*args, **kwargs):
        pytest.fail("No external traffic")
    monkeypatch.setattr(requests.sessions.Session, "request", deny)
    c = SimpleNamespace(t=float(NOW))
    c.time = c.monotonic = lambda: c.t
    c.sleep = lambda seconds: setattr(c, "t", c.t + seconds)
    monkeypatch.setattr(kalshi, "time", c)
    monkeypatch.setattr(kalshi, "_last_sent", 0)
    monkeypatch.setattr(kalshi, "COOL", dict(kalshi.COOL, until=0., hits=0))
    monkeypatch.setattr(live.membudget, "optional_turn", lambda n: nullcontext(True))
    # Use the actual runtime type, with a clean rolling window.
    monkeypatch.setattr(desk, "_BUDGET", type(desk._BUDGET)(60))
    return c


def test_external_limit_stops_desk_sends_and_hides_unexpired_cached_prices(clock):
    tape = Tape()
    def fetch(sport, *, now):
        return desk.fetch(sport, get=tape.get, now=now)
    src = live._Source("kalshi", fetch, clock=clock.time, spawn=Immediate)
    key = ("nba", 0, 0)
    assert src.read(key)["games"][0]["markets"]
    with pytest.raises(kalshi.RateLimited):
        kalshi.fetch_events(Session([Resp(429, {"Retry-After": "600"})]))
    until = clock.t + 600
    assert desk._BUDGET.next_attempt(clock.t) == until
    cached = src.read(key)
    assert cached["delayed"] and cached["retry"] == int(until*1000)
    assert cached["games"][0]["score"] and not cached["games"][0]["markets"]
    assert not src.read(("cfb", 0, 0))["games"] and len(tape.calls) == 3
    clock.t = until - .001
    with pytest.raises(desk.Busy):
        fetch("nba", now=clock.time)
    assert len(tape.calls) == 3 and not desk._BUDGET._recent  # all sends aged past 60s
    clock.t = until
    assert desk._BUDGET.next_attempt(clock.t) <= clock.t


@pytest.mark.parametrize("index", (0, 1, 2))
@pytest.mark.parametrize("code", (401, 403, 429, 503))
def test_all_desk_stops_close_pregame_and_orderbook_sends(clock, code, index):
    tape = Tape()
    def refuse(i, response):
        if i == index:
            response.status_code = code
            response.headers["Retry-After"] = "900"
    tape.modify = refuse
    if index == 2 and code in (401, 503):
        game, = desk.fetch("nba", get=tape.get, now=clock.time)
        assert game["delayed"] and not game["markets"]
    else:
        with pytest.raises(requests.HTTPError) as hit:
            desk.fetch("nba", get=tape.get, now=clock.time)
        assert hit.value.response.status_code == code
    assert len(tape.calls) == index+1 and all(r.closed for r in tape.responses)
    assert kalshi.COOL["until"] == desk._BUDGET.until == clock.t + 900
    assert kalshi.COOL["hits"] == int(code == 429)
    session = Session([])
    for call in (lambda: kalshi.fetch_events(session), lambda: kalshi.fetch_orderbook("T", session)):
        with pytest.raises(kalshi.RateLimited) as hit:
            call()
        assert hit.value.held and hit.value.retry_after == 900
    assert not session.calls


def test_discovery_status_quotes_and_pregame_share_real_send_gap(clock):
    session = Session([Resp(200), Resp(200)])
    kalshi.fetch_events(session)
    tape = Tape()
    assert desk.fetch("nba", get=tape.get, now=clock.time)[0]["markets"]
    assert list(desk._BUDGET._recent) == pytest.approx(
        [NOW+.3, NOW+.6, NOW+.9], abs=.00001)
    kalshi.fetch_orderbook("T", session)
    assert clock.t - NOW == pytest.approx(1.2, abs=.00001)
    assert desk._BUDGET._recent.maxlen == 60
    assert len(tape.calls) == 3 and session.calls == 2


def test_hold_arriving_while_waiting_sends_nothing_and_spends_nothing(clock):
    tape = Tape()
    kalshi.fetch_events(Session([Resp(200)]))
    clock.sleep = lambda seconds: kalshi.COOL.update(until=clock.t+600)
    with pytest.raises(desk.Busy):
        desk.fetch("nba", get=tape.get, now=clock.time)
    assert not tape.calls and not desk._BUDGET._recent


def test_prior_request_cannot_leak_prices_after_a_peer_refusal(clock):
    tape = Tape()
    def peer(i, response):
        if i == 2:
            kalshi.COOL.update(until=clock.t+600, hits=4)
    tape.modify = peer
    game, = desk.fetch("nba", get=tape.get, now=clock.time)
    assert game["score"] and game["delayed"] and not game["markets"]
    assert kalshi.COOL["hits"] == 4
    desk._BUDGET.observe(Resp(429, {"Retry-After": "20"}), clock.t)
    assert desk._BUDGET.until == clock.t+600
    desk._BUDGET.observe(Resp(503, {"Retry-After": formatdate(NOW+1200, usegmt=True)}), clock.t)
    assert desk._BUDGET.until == kalshi.COOL["until"] == NOW+1200


def test_shared_repeated_429_fallback_is_not_reduced_to_desk_floor(clock):
    kalshi.COOL["hits"] = 5
    desk._BUDGET.observe(Resp(429), clock.t)
    assert desk._BUDGET.until == kalshi.COOL["until"] == NOW+600


def test_shared_turn_will_not_expand_desk_rolling_cap(clock):
    for _ in range(60):
        desk._BUDGET.reserve(clock.t)
    assert desk._BUDGET.next_attempt(clock.t) == NOW+60
    with pytest.raises(desk.Busy):
        desk._BUDGET.reserve(clock.t)
    assert desk._BUDGET.until == kalshi.COOL["until"] == 0
    assert kalshi.fetch_events(Session([Resp(200)])) == []
    clock.t = NOW + 60
    desk._BUDGET.reserve(clock.t)
    assert len(desk._BUDGET._recent) == 60


@pytest.mark.parametrize("code, pause", [(401, 300), (403, 300), (429, 60), (503, 60)])
def test_shared_floors_with_no_header(clock, code, pause):
    desk._BUDGET.observe(Resp(code), clock.t)
    assert desk._BUDGET.until == kalshi.COOL["until"] == NOW + pause


@pytest.mark.parametrize("header, pause", [
    ("inf", 600), ("1e308", 600), (formatdate(NOW+22000, usegmt=True), 22000),
])
def test_pregame_headers_cannot_break_desk_clock(clock, header, pause):
    with pytest.raises(kalshi.RateLimited):
        kalshi.fetch_events(Session([Resp(429, {"Retry-After": header})]))
    src = live._Source("kalshi", pytest.fail, clock=clock.time, spawn=Immediate)
    row = src.read(("nba", 0, 0))
    assert row["delayed"] and row["retry"] == (NOW + pause)*1000
