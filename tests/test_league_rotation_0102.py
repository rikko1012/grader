"""One publication's delay must not postpone every other league's refresh."""
import threading
import time

import pytest

import board_handoff as handoff
import league_ready as lr
import membudget as mb
import server
from tests.test_web_headroom_1226 import limits  # noqa: F401


@pytest.fixture
def queue(monkeypatch, limits):
    now = time.time()
    sports = ("cfb", "soccer", "cbb", "nhl", "lol")
    monkeypatch.setenv("SCOUT_LEAGUE_ROTATE_0102", "1")
    monkeypatch.setattr(lr, "_USED", [0.])
    monkeypatch.setattr(lr, "_YIELDED", set())
    monkeypatch.setattr(lr, "_READY", {})
    monkeypatch.setattr(lr, "_LATER", {})
    monkeypatch.setattr(lr, "_DUE", set(sports))
    monkeypatch.setattr(lr, "_ASKED", dict.fromkeys(sports, now))
    monkeypatch.setattr(lr, "_open", lambda sport: sport in sports)
    monkeypatch.setattr(lr, "STATS", dict(lr.STATS))
    monkeypatch.setattr(lr, "_WAKE", threading.Event())
    built = []
    def make(srv, sport, _):
        assert mb._OPTIONAL_RESERVED == 350
        built.append(sport)
        return True
    monkeypatch.setattr(lr, "_make", make)
    yield built
    assert not mb._OPTIONAL_RESERVED and not lr.wr.behind()


def test_waiting_on_another_league_does_not_use_its_readers_turn(queue):
    waits = []
    class Flight(threading.Event):
        def wait(self, timeout=None):
            waits.append(timeout)
            if timeout > .1:
                raise RuntimeError("blocked")
            return False
    key = handoff.primary_key("cfb")
    server._INFLIGHT[key] = Flight()
    def snapshot(srv, sport):
        return {"at": time.time() - (35 if sport == "cfb" and key in srv._INFLIGHT else 0)}
    assert lr.warm_once(server, None, snapshot) == ["soccer", "cbb", "nhl", "lol"]
    assert max(waits, default=0.) <= .1
    assert queue == ["soccer", "cbb", "nhl", "lol"]
    assert lr._DUE == {"cfb"} and not lr._LATER
    server._INFLIGHT.pop(key).set()
    queue.clear()
    lr._DUE.clear()
    lr._ASKED.clear()
    lr._ASKED["cfb"] = time.time()
    assert lr.warm_once(server, None, snapshot) == ["cfb"]


def test_loader_cooldown_is_local_to_the_league(queue):
    key = handoff.primary_key("cfb")
    with server._RG:
        server._store_result(("!fail", key), server._REFRESH_SKIPPED, None, 2, 2)
    def snapshot(srv, sport):
        return {"at": time.time() - (35 if sport == "cfb" else 0)}
    assert lr.warm_once(server, None, snapshot) == ["soccer", "cbb", "nhl", "lol"]
    assert set(lr._LATER) == lr._DUE == {"cfb"}
    assert queue == ["soccer", "cbb", "nhl", "lol"]


def test_a_reader_building_one_league_does_not_park_the_others(queue, monkeypatch):
    lock = threading.Lock()
    monkeypatch.setitem(lr._LOCKS, "soccer", lock)
    with lock:
        assert lr.warm_once(server, None, lambda *_: {"at": time.time()}) == ["cfb", "cbb", "nhl", "lol"]
    assert queue == ["cfb", "cbb", "nhl", "lol"]
    assert lr._DUE == {"soccer"} and not lr._LATER


def test_full_memory_stop_still_applies_to_everyone(queue, limits):
    limits["container_anon_mb"] = 4100
    assert lr.warm_once(server, None, lambda *_: pytest.fail("low memory")) == []
    assert not queue and len(lr._DUE) == 5


def test_switch_off_keeps_prior_order(queue, monkeypatch):
    monkeypatch.setenv("SCOUT_LEAGUE_ROTATE_0102", "0")
    lock = threading.Lock()
    monkeypatch.setitem(lr._LOCKS, "soccer", lock)
    with lock:
        assert lr.warm_once(server, None, lambda *_: {"at": time.time()}) == ["cfb"]
    assert queue == ["cfb"]


def test_unpublished_renewal_is_read_twice_then_lets_peers_through(queue):
    reads = []
    def snapshot(srv, sport):
        if sport == "cfb":
            reads.append(sport)
            if len(reads) > 2:
                raise AssertionError("busy-polling stale bytes")
            return {"at": issued}
        return {"at": time.time()}
    initial_errors = lr.STATS.get("errors", 0)
    issued = time.time() - 33.
    assert lr.warm_once(server, None, snapshot) == ["soccer", "cbb", "nhl", "lol"]
    assert queue == ["soccer", "cbb", "nhl", "lol"]
    assert reads == ["cfb", "cfb"]
    assert lr._DUE == {"cfb"} and lr.STATS.get("errors", 0) == initial_errors
    assert not lr._LATER


def test_release_before_second_read_is_used_in_same_round(queue):
    reads = []
    def snapshot(srv, sport):
        if sport == "cfb":
            reads.append(sport)
            if len(reads) == 1:
                return {"at": time.time() - 31.}
        return {"at": time.time()}
    assert lr.warm_once(server, None, snapshot) == ["cfb", "soccer", "cbb", "nhl", "lol"]
    assert reads == ["cfb", "cfb"]
    assert not lr._DUE and not lr._LATER


def test_overdue_league_gets_full_turn_even_when_all_peers_due_again(queue):
    issued = time.time() - 35.
    reads = []
    def snapshot(srv, sport):
        if sport == "cfb":
            reads.append(sport)
            if len(reads) < 5:
                return {"at": issued}
        return {"at": time.time()}
    assert lr.warm_once(server, None, snapshot) == ["soccer", "cbb", "nhl", "lol"]
    assert lr._YIELDED == {"cfb"}
    queue.clear()
    assert lr.warm_once(server, None, snapshot) == ["cfb", "soccer", "cbb", "nhl", "lol"]
    assert len(reads) == 5 and queue[0] == "cfb"
    assert not lr._YIELDED and not lr._DUE
