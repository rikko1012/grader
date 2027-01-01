"""Pregame and depth readers honor the same venue hold as live comparisons."""
from email.utils import formatdate

import pytest

import kalshi
import workspace_desk_kalshi as desk
import workspace_desk_live as live
from tests.test_desk_kalshi_0101 import NOW, Tape
from tests.test_desk_kalshi_pressure_0101 import clock  # noqa: F401
from tests.test_desk_live_0101 import Immediate
from tests.test_kalshi_ratelimit import Resp, Session


@pytest.mark.parametrize("method", ["events", "orderbook"])
@pytest.mark.parametrize("code,header,delay", [
    (401, None, 300), (401, "901", 901),
    (403, "1", 300), (403, formatdate(NOW+902, usegmt=True), 902),
    (503, None, 60), (503, "903", 903), (503, "inf", 600),
])
def test_pregame_rejection_stops_new_sends_and_suspends_cached_quotes(clock, method, code, header, delay):
    tape = Tape()
    src = live._Source("kalshi", lambda sport, *, now: desk.fetch(sport, get=tape.get, now=now),
                       clock=clock.time, spawn=Immediate)
    key = ("nba", 0, 0)
    assert src.read(key)["games"][0]["markets"]
    old = dict(kalshi.COOL)
    session = Session([Resp(code, {"Retry-After": header} if header is not None else {})])
    with pytest.raises(RuntimeError, match=str(code)):
        if method == "events":
            kalshi.fetch_events(session)
        else:
            kalshi.fetch_orderbook("T1", session)
    # An HTTP date is absolute. Delta-seconds start after the send gate.
    until = (NOW if header and header.endswith('GMT') else clock.t) + delay
    assert kalshi._hold_until() == until
    assert all(old[k] == kalshi.COOL[k] for k in ("hits", "last_retry_after", "last_429"))
    assert desk._BUDGET.next_attempt(clock.t) == until
    cached = src.read(key)
    assert cached["delayed"] and cached["retry"] == int(until*1000)
    assert cached["games"][0]["score"] and not cached["games"][0]["markets"]
    assert not src.read(("cfb", 0, 0))["games"] and len(tape.calls) == 3
    clock.t = until - .001
    with pytest.raises(kalshi.RateLimited):
        kalshi.fetch_events(session)
    assert session.calls == 1
    clock.t = until
    assert desk._BUDGET.next_attempt(clock.t) <= clock.t


@pytest.mark.parametrize("code", [400, 404, 422, 500])
def test_an_individual_unavailable_ticker_never_mutes_other_games(clock, code):
    with pytest.raises(RuntimeError, match=str(code)):
        kalshi.fetch_orderbook("T1", Session([Resp(code)]))
    assert not kalshi._hold_until()
    assert kalshi.fetch_events(Session([Resp(200)])) == []
