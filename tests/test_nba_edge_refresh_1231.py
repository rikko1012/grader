"""Dabble poll refreshes must never spend the last NBA slot or deny a fresh member."""
import json
import threading
import time
from types import SimpleNamespace

import pytest

import background_turn as bt
import book_providers as bp
import server
import workspace_market_edge as edge
from tests.test_discovery_capacity_1226 import pool  # noqa: F401


KEY = ("ws_market_edge", "nba")


@pytest.fixture
def poll(pool, monkeypatch):
    monkeypatch.setattr(server, "_SWEPT", [0])
    monkeypatch.setattr(bt, "_COLD_FAILURES", {})
    monkeypatch.setattr(bt, "COLD_WAIT_S", 0)
    monkeypatch.setattr(bp, "_DABBLE_LAST", {})
    monkeypatch.setattr(bp, "_DABBLE_BG", {})
    monkeypatch.setattr(bp, "_STATE", {})
    monkeypatch.setenv("SCOUT_BOOK_DABBLE", "1")
    monkeypatch.setattr(edge.wb, "withdrawn", lambda pid: False)
    clock = [time.time()]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    state = bp.state("dabble")
    state.update(at=1, deadlines={"nba": (clock[0] + 600,)}, withdrawn_at=None)
    calls, finished = [], threading.Event()
    refresh = bp._dabble_refresh

    def observe(*args):
        try:
            refresh(*args)
        finally:
            finished.set()

    def build(srv, sport):
        calls.append((state["at"], bt.discovering()))
        return 200, {"sport": sport, "publication": state["at"]}

    monkeypatch.setattr(bp, "_dabble_refresh", observe)
    monkeypatch.setattr(edge, "build", build)
    old = edge.shared(server, "nba")
    assert old[0] == 200
    calls.clear()
    expiry = clock[0] + edge.TTL + edge.STALE_S
    clock[0] = expiry - 1
    state["at"] = 2
    return SimpleNamespace(old=old, clock=clock, expiry=expiry, calls=calls, state=state, done=finished)


def fresh():
    status, body = edge.shared(server, "nba")
    assert status == 200 and json.loads(body)["publication"] == 2


@pytest.mark.parametrize("occupied", [2, 3])
def test_poll_yields_and_expiry_rebuilds_inside_failure_backoff(poll, occupied):
    for _ in range(occupied):
        assert bt._HEAVY.acquire(False)
    previous = bp._DABBLE_LAST[KEY]
    assert edge.shared(server, "nba") == poll.old
    assert poll.done.wait(5)
    assert bp._DABBLE_LAST[KEY] is previous and not poll.calls
    if occupied == 3:
        bt._HEAVY.release()
    poll.clock[0] = poll.expiry
    fresh()
    assert poll.calls == [(2, False)]
    assert not bt._COLD_FAILURES
    assert bt.report()["by_class"]["optional"]["edge"]["deferred_capacity"] == 1


@pytest.mark.parametrize("occupied", [1, 2])
def test_member_joins_running_poll_or_retries_after_its_decline(poll, monkeypatch, occupied):
    for _ in range(occupied):
        assert bt._HEAVY.acquire(False)
    entered, joined = threading.Event(), threading.Event()
    take = bt._take_slot

    def pause(optional, kind):
        if threading.current_thread() is not threading.main_thread():
            entered.set()
            assert joined.wait(5)
        return take(optional, kind)

    monkeypatch.setattr(bt, "_take_slot", pause)
    assert edge.shared(server, "nba") == poll.old
    assert entered.wait(5)
    event = server._INFLIGHT[KEY + bp._dabble_key(("nba",))]
    wait = event.wait

    def joining(timeout):
        joined.set()
        return wait(timeout)

    monkeypatch.setattr(event, "wait", joining)
    poll.clock[0] = poll.expiry
    fresh()
    assert joined.is_set() and poll.done.wait(5)
    assert poll.calls == [(2, occupied == 1)]
    assert not bt._COLD_FAILURES


@pytest.mark.parametrize("change", ["withdrawal", "deadline"])
@pytest.mark.parametrize("occupied", [2, 3])
def test_hard_change_must_rebuild_even_if_prior_body_is_available(poll, change, occupied):
    if change == "withdrawal":
        poll.state["withdrawn_at"] = 2
    else:
        poll.state["deadlines"]["nba"] = (poll.clock[0],)
    for _ in range(occupied):
        assert bt._HEAVY.acquire(False)
    if occupied == 3:
        assert edge.shared(server, "nba")[0] == 503
        assert not poll.calls
    else:
        fresh()
        assert poll.calls == [(2, False)]
    assert not bp._DABBLE_BG


def test_member_still_needs_memory_after_skipped_poll(poll, pool):
    pool["container_anon_mb"] = 4040
    assert edge.shared(server, "nba") == poll.old
    assert poll.done.wait(5)
    assert bt.report()["by_class"]["optional"]["edge"]["deferred_memory"] == 1
    poll.clock[0] = poll.expiry
    assert edge.shared(server, "nba")[0] == 503
    assert not poll.calls
    assert bt._COLD_FAILURES["market-edge"]["nba"] == {"memory": {"leader_503": 1}}
