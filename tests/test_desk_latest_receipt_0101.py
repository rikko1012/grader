"""Deterministic delivery races with the real single-reader cache and local tapes."""
import pytest

import workspace_desk_live as live
from tests.test_desk_live_0101 import Immediate
from tests.test_desk_live_budget_0101 import KEY, Traffic, clock  # noqa: F401
from tests.test_desk_poly_group_0101 import ready


def during_delivery(source, callback):
    # Third clock read is after taking the immutable row and releasing the
    # reader lock. Interleave an actual worker completion without a sleep.
    clock = source.clock
    calls = 0

    def step():
        nonlocal calls
        calls += 1
        if calls == 3:
            source.clock = clock
            callback()
        return clock()

    source.clock = step


def test_batch_terminal_during_sibling_delivery(clock):
    tape, source = ready(clock)
    peer = ("cfb", 0, 0)
    cached, = source.recent[peer]["games"]
    assert cached["id"] == "1003" and cached["markets"][0]["until"] > clock()*1000

    def terminal(rows):
        next(row for row in rows if row["id"] == "1003")["ended"] = True
        return rows

    def renew():
        assert source.read(KEY)["games"][0]["markets"]
        assert len(tape.renewals) == 1 and peer not in source.recent

    tape.modify = terminal
    during_delivery(source, renew)
    answer = source.read(peer)
    assert not answer["games"] and answer["delayed"] and answer["state"] == "waiting"
    assert answer["checked"] is None and answer["after"] is None and answer["pages"] == 1
    assert clock()*1000 < answer["retry"] <= (clock()+3)*1000
    assert not source.read(peer)["games"]


def ordinary(name, clock):
    tape = Traffic(clock)
    source = live._Source(name, tape.poly if name == "polymarket" else tape.kalshi,
                          clock=clock, spawn=Immediate)
    assert source.read(KEY)["games"][0]["markets"]
    return source


@pytest.mark.parametrize("name", ("polymarket", "kalshi"))
@pytest.mark.parametrize("failed", (False, True))
def test_ordinary_refresh_replaces_same_timestamp_before_delivery(clock, name, failed):
    source = ordinary(name, clock)
    old = source.recent[KEY]

    def refreshed(*args, **kwargs):
        if failed:
            raise TimeoutError()
        return [] if name == "kalshi" else dict(games=[], after=None, pages=1, delayed=False)

    source.fetch = refreshed
    during_delivery(source, lambda: source._load(KEY))
    result = source.read(KEY)
    assert source.recent[KEY] is not old and source.recent[KEY]["at"] == old["at"]
    assert source.recent[KEY]["failed"] is failed
    assert not result["games"] and result["delayed"] and not source.read(KEY)["games"]


@pytest.mark.parametrize("name", ("polymarket", "kalshi"))
def test_mid_copy_hold_suppresses_price_without_mutating_cached_score(clock, name):
    source = ordinary(name, clock)
    game, = source.recent[KEY]["games"]
    until = clock()+901

    class MidCopy(list):
        def __iter__(self):
            source.provider._BUDGET.hold(until)
            return super().__iter__()

    game["markets"] = MidCopy(game["markets"])
    result = source.read(KEY)
    assert result["games"][0]["score"] == game["score"] and not result["games"][0]["markets"]
    assert result["delayed"] and result["retry"] == int(until*1000)
    assert game["markets"]


@pytest.mark.parametrize("name", ("polymarket", "kalshi"))
@pytest.mark.parametrize("expire", ("price", "score"))
def test_response_stops_at_first_reached_deadline_during_copy(clock, name, expire):
    source = ordinary(name, clock)
    game, = source.recent[KEY]["games"]
    deadline = game["markets"][0]["until"] if expire == "price" else game["until"]

    class MidCopy(list):
        def __iter__(self):
            clock.t = deadline / 1000
            return super().__iter__()

    game["markets"] = MidCopy(game["markets"])
    result = source.read(KEY)
    if expire == "score":
        assert not result["games"]
    else:
        assert result["games"] and not result["games"][0]["markets"]
    assert game["markets"]
