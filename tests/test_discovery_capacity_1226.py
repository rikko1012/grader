"""Background inventory yields to a member without punching through the memory limit."""
import threading

import pytest

import background_turn as bt
import membudget
import server
from tests.test_waiting_cold_1226 import clock  # noqa: F401


@pytest.fixture
def pool(monkeypatch):
    for name in ("_RESULTS", "_INFLIGHT"):
        monkeypatch.setattr(server, name, {})
    monkeypatch.setattr(server, "_RES_BYTES", [0., 0.])
    monkeypatch.setattr(bt, "_HEAVY", threading.BoundedSemaphore(3))
    monkeypatch.setattr(bt, "COUNTS", dict.fromkeys(bt.COUNTS, 0))
    monkeypatch.setattr(bt, "_BY_KIND", {"cold": {}, "optional": {}})
    monkeypatch.setattr(bt, "COLD_WAIT_S", .01)
    monkeypatch.setenv("SCOUT_ONE_HEAVY", "1")
    monkeypatch.setenv("SCOUT_WEB_HEADROOM", "1")
    monkeypatch.setenv("SCOUT_ANON_ADMISSION", "1")
    mem = {"container_limit_mb": 4295, "container_mb": 4250, "container_anon_mb": 1750}
    monkeypatch.setattr(membudget, "process_memory", lambda: dict(mem))
    yield mem
    assert not bt.discovering() and not bt.discovery_deferred()
    assert bt._BOARD_WAITING == 0 and not bt.report()["waiting_capacity"]
    assert not server._INFLIGHT and not membudget._OPTIONAL_RESERVED


def test_inventory_leaves_last_slot_and_its_throttle_never_fails_a_tap(pool):
    for _ in range(2):
        assert bt._HEAVY.acquire(False)
    key = "ws_newsports", "nhl"
    def nope():
        pytest.fail("last slot taken")
    with bt.discovery():
        assert server.shared(key, nope) is server._ADMISSION_BUSY
        assert bt.discovery_deferred()
        with bt.discovery():
            assert bt.discovery_deferred()
        assert bt.discovery_deferred()
    assert bt.report()["by_class"]["cold"] == {}
    with bt.discovery():
        assert not bt.discovery_deferred()
        assert server.shared(key, nope) is server._ADMISSION_BUSY
        assert bt.discovery_deferred()
    assert server.shared(key, lambda: (200, b"current")) == (200, b"current")
    assert bt.report()["by_class"]["optional"]["boards"] == {"deferred_capacity": 1}
    with bt.discovery():
        assert server.shared(key, nope) == (200, b"current")
        assert not bt.discovery_deferred()


def test_does_not_treat_a_provider_failure_as_a_declined_turn(pool):
    key = "ws_newsports", "wnba"
    with bt.discovery():
        failure = server.shared(key, lambda: (503, b"source"))
        assert failure == (503, b"source") and not bt.discovery_deferred()
    assert server.shared(key, lambda: pytest.fail("provider called twice")) == failure


def test_inventory_memory_check_and_pool_thread_reuse(pool):
    pool["container_anon_mb"] = 4040
    key = "ws_sports", "nba"
    with pytest.raises(ValueError):
        with bt.discovery():
            assert server.shared(key, lambda: pytest.fail("over limit")) is server._ADMISSION_BUSY
            assert bt.discovery_deferred()
            raise ValueError
    assert not bt.discovering() and not bt.discovery_deferred()
    assert bt.report()["by_class"]["optional"]["boards"] == {"deferred_memory": 1}
    assert server.shared(key, lambda: pytest.fail("cold over limit")) is server._ADMISSION_BUSY


def test_member_joined_declined_discovery_takes_the_free_turn(pool, monkeypatch):
    key = "ws_newsports", "nhl"
    for _ in range(2):
        assert bt._HEAVY.acquire(False)
    ev = server._INFLIGHT[key] = threading.Event()
    def finish(wait):
        with bt.discovery():
            server._lead(key, lambda: pytest.fail("discovery stole last slot"), 5, ev, optional=True)
        return True
    monkeypatch.setattr(ev, "wait", finish)
    assert server.shared(key, lambda: (200, b"joined")) == (200, b"joined")


def test_earlier_board_has_priority_over_a_new_comparison(clock, monkeypatch):
    for _ in range(3):
        assert bt._HEAVY.acquire(False)
    def tick(seconds):
        clock.sleeps.append(seconds)
        clock.now += seconds
        bt._HEAVY.release()
        # A new comparison should use a spare, never the only slot.
        with monkeypatch.context() as p:
            p.setattr(bt, "COLD_WAIT_S", 0.)
            with bt.allocation(210, kind="edge") as allowed:
                assert not allowed
            bt._HEAVY.release()
            with bt.allocation(210, kind="edge") as allowed:
                assert allowed
    clock.sleep = tick
    with bt.allocation(440, kind="boards") as started:
        assert started and not bt._BOARD_WAITING
    assert len(clock.sleeps) == 1


def test_feature_off_keeps_old_admission_and_clears_inventory_state(pool, monkeypatch):
    monkeypatch.setenv("SCOUT_WEB_HEADROOM", "0")
    for _ in range(3):
        assert bt._HEAVY.acquire(False)
    with bt.discovery():
        assert not bt.discovering()
        assert server.shared(("ws_newsports","cod"),lambda: (200,b"ok")) == (200,b"ok")
        assert not bt.discovery_deferred()


@pytest.mark.parametrize("sport", ["nhl", "nba"])
def test_direct_link_inventory_yields_to_selected_board(pool, monkeypatch, sport):
    from types import SimpleNamespace
    import workspace_api as api
    import workspace_listings as listings
    for _ in range(2):
        assert bt._HEAVY.acquire(False)
    key = ("ws_newsports", sport) if sport == "nhl" else ("ws_sports", sport, "test")
    monkeypatch.setattr(api, "_sport_q", lambda *args: sport)
    monkeypatch.setattr(api, "_hint_starting", lambda *args: False)
    monkeypatch.setattr(listings, "enabled", lambda: True)
    monkeypatch.setattr(listings, "LIVE", {})
    monkeypatch.setattr(listings, "view", lambda *args: pytest.fail("started second lookup"))
    def snapshot(srv, name):
        assert name == sport and bt.discovering()
        assert srv.shared(key, lambda: pytest.fail("took last slot")) is srv._ADMISSION_BUSY
        return None
    monkeypatch.setattr(api, "_league_snapshot", snapshot)
    h = SimpleNamespace(send=lambda status, body, headers: (status, body, headers))
    assert api.get_sport_lines(h, server, {}, None, None, None) == (
        503, {"error": "temporarily_busy"}, {"Retry-After": "5"})
    assert not bt.discovering()
    assert server.shared(key, lambda: (200, b"member board")) == (200, b"member board")


def test_async_stale_inventory_refresh_preserves_the_last_slot(pool, monkeypatch):
    import time
    key = ("ws_newsports", "valorant")
    for _ in range(2):
        assert bt._HEAVY.acquire(False)
    old = (time.time() - 30, 200, b"original", time.time() + 30)
    server._RESULTS[key] = old
    done = threading.Event()
    lead = server._lead_quietly
    def marked(*args):
        try:
            return lead(*args)
        finally:
            done.set()
    monkeypatch.setattr(server, "_lead_quietly", marked)
    with bt.discovery():
        assert server.shared(key, lambda: (200, b"discarded"), ttl=10, stale=60) == (200, b"original")
        assert bt.discovery_stale()
    assert done.wait(3)
    assert server._RESULTS[key] is old
    assert server._RESULTS[("!fail", key)][1] is server._REFRESH_SKIPPED
    assert server.shared(("ws_newsports", "cbb"), lambda: (200, b"opened")) == (200, b"opened")


def test_first_inventory_reads_every_sport_without_blocking_open_boards(monkeypatch, pool):
    import workspace_newsports as wn
    from concurrent.futures import ThreadPoolExecutor

    sports = wn.NEW_SPORTS
    monkeypatch.setattr(wn, "_INVENTORY", {})
    monkeypatch.setattr(wn, "_SNAP", {})
    monkeypatch.setattr(wn, "enabled", lambda: sports)
    ready = threading.Barrier(3)
    resume = threading.Event()
    seen = set()

    def build(sport):
        if sport in sports[:2]:
            ready.wait(timeout=4)
            assert resume.wait(4)
        seen.add(sport)
        return 200, b"ok"

    def snap(srv, sport):
        assert srv.shared(("ws_newsports", sport), lambda: build(sport))[0] == 200
        return {"at": 0}

    monkeypatch.setattr(wn, "snapshot", snap)
    monkeypatch.setattr(wn, "visible", lambda s: s in seen)
    with ThreadPoolExecutor(max_workers=1) as callers:
        request = callers.submit(wn.inventory, server, sports, 5)
        try:
            ready.wait(timeout=4)
            assert server.shared(("ws_sports", "nba"), lambda: (200, b"opened")) == (200, b"opened")
        finally:
            resume.set()
        assert request.result(timeout=6) == (set(sports), False)
    assert seen == set(sports)
    assert not bt.report()["by_class"]["optional"]["boards"].get("deferred_capacity")
