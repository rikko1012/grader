"""A long NBA rebuild need not delay an unrelated hockey or college confirmation."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import league_ready as lr
import membudget
import server
import workspace_newsports as wn
from tests.test_league_ready_1223 import site  # noqa: F401
from tests.test_web_headroom_1226 import limits  # noqa: F401


@pytest.fixture()
def lanes(site, limits, monkeypatch):
    monkeypatch.setenv("SCOUT_PARALLEL_LEAGUES_0102", "1")
    monkeypatch.setenv("SCOUT_LEAGUE_SPARE_0102", "1")
    monkeypatch.setattr(lr, "STATS", dict(lr.STATS))
    monkeypatch.setattr(lr.wr, "ONE", threading.Lock())
    monkeypatch.setattr(lr, "_SPARE", threading.Lock())
    monkeypatch.setattr(lr.background_turn, "slots_busy", lambda: False)
    lr.used()
    yield site
    assert not lr._SPARE.locked() and not lr.wr.ONE.locked()
    assert membudget._OPTIONAL_RESERVED == 0


def run(board, sport="nhl"):
    return lr.refresh(server, sport, board["make"], board["snapshot"], scheduled=True, peers=True)


def test_urgent_hockey_completes_during_basketball_and_never_starts_a_third(lanes):
    entered, leave = threading.Event(), threading.Event()
    def hold(srv, sport):
        assert lr._SPARE.locked() and lr.wr.ONE.locked()
        assert membudget._OPTIONAL_RESERVED == 350
        entered.set()
        assert leave.wait(4)
        return lanes["make"](srv, sport)
    with ThreadPoolExecutor(1) as jobs:
        with lr.wr.ONE:
            result = jobs.submit(run, dict(lanes, make=hold))
            try:
                assert entered.wait(2)
                with lr.background_turn.discovery():
                    assert run(lanes, "cfb") is lr._YIELD_LEAGUE
                assert lanes["n"] == 0
            finally:
                leave.set()
            assert result.result(2) is True and lanes["n"] == 1
        assert run(lanes, "cfb") is True


def test_no_grade_or_queue_for_a_verified_poll_while_both_lanes_busy(lanes):
    previous = lanes["get"]("cbb")
    old = dict(previous)
    lanes["now"][0] += 60
    with lr.wr.ONE, lr._SPARE, lr.background_turn.discovery():
        assert run(lanes, "cbb") is True
        assert lanes["n"] == 1 and lr._READY["cbb"] is previous
        assert previous["snap_at"] == lanes["now"][0]
        assert previous["until"] == old["until"] and previous["etag"] == old["etag"]


@pytest.mark.parametrize("change", ["body", "hold", "hard", "quote", "old", "proof", "other", "lock"])
def test_fast_path_never_takes_an_unconfirmed_read(lanes, change):
    e = lanes["get"]("nhl")
    originally = e["at"]
    lanes["now"][0] += 60
    snap = lanes["snapshot"](server, "nhl")
    snap["at"] = lanes["now"][0]
    if change == "body":
        snap["body"] += b" "
    if change == "hold":
        snap["hold_rev"] = 5
    if change == "hard":
        e["hard"] = lanes["now"][0] + 3
    if change == "quote":
        snap["quote_only"] = True
    if change == "old":
        snap["at"] = originally
    if change == "proof":
        snap["history_until"] = lanes["now"][0]
    if change == "other":
        snap = dict(snap)
    if change == "lock":
        lr._LOCKS["nhl"].acquire()
    try:
        assert not lr._fast_poll(server, "nhl", snap, membudget.optional_turn)
    finally:
        if change == "lock":
            lr._LOCKS["nhl"].release()
    assert lr._READY["nhl"]["at"] == originally


@pytest.mark.parametrize("deny", ["pressure", "member", "unknown", "flips", "off", "serial"])
def test_extra_work_never_borrows_the_foreground_reserve(lanes, limits, monkeypatch, deny):
    if deny == "pressure":
        limits["container_anon_mb"] = 3100
    if deny == "unknown":
        limits.pop("container_anon_mb")
    if deny in ("member", "flips"):
        waiting = iter([deny == "member", True])
        monkeypatch.setattr(lr.background_turn, "slots_busy", lambda: next(waiting))
    if deny in ("off", "serial"):
        name = "SCOUT_LEAGUE_SPARE_0102" if deny == "off" else "SCOUT_PARALLEL_LEAGUES_0102"
        monkeypatch.setenv(name, "0")
        with lr.wr.ONE:
            assert not lr._overlap(True)
    else:
        with lr.wr.ONE, lr.background_turn.discovery():
            assert run(lanes) is lr._YIELD_LEAGUE
    assert not lanes["n"] and not lr._SPARE.locked()
    assert run(lanes) is True


def test_release_spare_on_fault(lanes):
    def broken(*_):
        raise ValueError("test")
    with lr.wr.ONE:
        assert run(dict(lanes, make=broken)) is False
        assert not lr._SPARE.locked()
        assert run(lanes) is True
        assert wn._SNAP["nhl"]["at"] == lr._READY["nhl"]["snap_at"]
