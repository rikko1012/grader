"""mem-1224: large shared answers are remade one at a time behind their readers; readers never wait for the turn, and a stuck remake
holds the others up for a few seconds only."""
import threading
import time

import pytest

import background_turn
import server


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv("SCOUT_ONE_HEAVY", raising=False)
    yield
    with server._RG:
        for k in [k for k in server._RESULTS if "turns-test" in repr(k)]:
            server._RESULTS.pop(k)


def older(key, seconds):
    with server._RG:
        h = server._RESULTS[key]
        server._RESULTS[key] = (h[0] - seconds,) + tuple(h[1:])


def until(what, most=10):
    end = time.time() + most
    while not what() and time.time() < end:
        time.sleep(.01)
    return what()


def remake(names, seconds):
    """Each name: a kept answer past its ttl, then 30 readers. -> (the most remakes at once, how long the readers took, remakes)"""
    now, most, done, lock = [0], [0], [], threading.Lock()

    def compute(name):
        def run():
            with lock:
                now[0] += 1
                most[0] = max(most[0], now[0])
            time.sleep(seconds)
            with lock:
                now[0] -= 1
                done.append(name)
            return 200, b"new"
        return run
    for x in names:
        assert server.shared((x, "turns-test"), lambda: (200, b"old"), ttl=20, stale=60) == (200, b"old")
        older((x, "turns-test"), 25)
    t = time.time()
    for _ in range(30):
        for x in names:
            assert server.shared((x, "turns-test"), compute(x), ttl=20, stale=60)[1] in (b"old", b"new")
    took = time.time() - t
    assert until(lambda: len(done) >= len(names)), done
    time.sleep(.1)
    for x in names:
        assert server.shared((x, "turns-test"), compute(x), ttl=20, stale=60) == (200, b"new")
    return most[0], took, sorted(done)


def test_large_answers_are_remade_one_at_a_time_and_nobody_waits():
    names = ["ws_sports", "ws_market_edge", "ws_market_sheet", "ws_team_odds"]
    most, took, done = remake(names, .4)
    assert most == 1 and took < .35 and done == sorted(names)


def test_small_answers_and_the_switch_off_are_as_before(monkeypatch):
    assert remake(["small_a", "small_b", "small_c"], .4)[0] == 3
    monkeypatch.setenv("SCOUT_ONE_HEAVY", "0")
    assert remake(["ws_sports", "ws_market_edge", "ws_team_odds"], .4)[0] == 3


def test_a_stuck_remake_holds_the_others_up_for_a_moment_only(monkeypatch):
    monkeypatch.setattr(background_turn, "REFRESH_S", .2)
    go, done = threading.Event(), []
    for x, run in (("ws_sports", lambda: go.wait(10) and None or (200, b"a")), ("ws_team_odds", lambda: done.append(1) or (200, b"b"))):
        server.shared((x, "turns-test"), lambda: (200, b"old"), ttl=20, stale=60)
        older((x, "turns-test"), 25)
        assert server.shared((x, "turns-test"), run, ttl=20, stale=60) == (200, b"old")
        time.sleep(.05)
    assert until(lambda: done, 3)
    go.set()


def test_a_failed_remake_gives_the_turn_back(capsys):
    def broken():
        raise RuntimeError("feed")
    server._RESULTS.pop(("ws_sports", "turns-failed"), None)      # the test before leaves its own late answer here
    server.shared(("ws_sports", "turns-failed"), lambda: (200, b"old"), ttl=20, stale=60)
    older(("ws_sports", "turns-failed"), 25)
    assert server.shared(("ws_sports", "turns-failed"), broken, ttl=20, stale=60) == (200, b"old")
    assert until(lambda: not background_turn._REFRESH.locked() and ("ws_sports", "turns-failed") not in server._INFLIGHT)
