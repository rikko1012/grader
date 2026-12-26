"""Bounded private attribution of cold shared failures, with no new response fields."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import background_turn as bt
import membudget
import server
from tests.test_large_build_report_1226 import state  # noqa: F401


@pytest.fixture(autouse=True)
def diagnostics(monkeypatch, state):
    monkeypatch.setattr(bt, "_COLD_FAILURES", {}, raising=False)
    monkeypatch.setattr(bt, "COLD_WAIT_S", 0)
    monkeypatch.setattr(bt, "_HEAVY", threading.Semaphore(1))


def failures():
    return bt.report()["cold_failures"]


@pytest.mark.parametrize("key,route,cause", [
    (("ws_market_edge", "nba", "private"), "market-edge", "capacity"),
    (("ws_card_books", "nhl"), "card-lines", "memory"),
    (("ws_team_odds", "cs2"), "team-odds", "capacity"),
])
def test_refusal_followed_by_join_and_short_backoff(monkeypatch, state, key, route, cause):
    entered, joined = threading.Event(), threading.Event()
    take = bt._take_slot
    if cause == "memory":
        state["container_anon_mb"] = 4100

    def pause(*args):
        entered.set()
        assert joined.wait(3)
        return cause == "memory" and take(*args)

    def read():
        return server.shared(key, lambda: pytest.fail("no admission"), wait=3)

    monkeypatch.setattr(bt, "_take_slot", pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        leader = pool.submit(read)
        assert entered.wait(3)
        ev = server._INFLIGHT[key]
        wait = ev.wait

        def join(timeout):
            joined.set()
            return wait(timeout)

        monkeypatch.setattr(ev, "wait", join)
        assert read() is leader.result(3) is server._ADMISSION_BUSY
    assert read() is server._ADMISSION_BUSY
    saved = server._RESULTS[("!fail", key)]
    assert saved[1] is server._ADMISSION_BUSY and saved[3] - saved[0] == pytest.approx(server.FAIL_KEEP)
    assert saved[4] == server._result_size((0, saved[1], None, 0))
    assert failures() == {route: {key[1]: {cause: {"leader_503": 1, "joined_503": 1, "cached_503": 1}}}}
    assert bt.COUNTS["deferred"] == 1 and not membudget._OPTIONAL_RESERVED


def test_timeout_and_equal_payload_are_not_capacity(monkeypatch):
    key = ("test_ns", "ws_team_odds", "nfl", "private")
    server._INFLIGHT[key] = threading.Event()
    with pytest.raises(server.SharedWaitTimeout):
        server.shared(key, None, wait=0)
    server._INFLIGHT.clear()
    body = tuple(list(server._ADMISSION_BUSY))
    assert server.shared(key, lambda: body) == server._ADMISSION_BUSY
    assert server.shared(key, None) == body
    assert failures() == {"team-odds": {"nfl": {"wait": {"wait_timeouts": 1},
                                              "read_503": {"leader_503": 1, "cached_503": 1}}}}
    monkeypatch.setattr(membudget, "processes", lambda: {})
    assert "cold_failures" not in server._memory_report()["large_builds"]
    rows = server.memprof("history")["memory"]["large_builds"]["cold_failures"]
    assert rows == failures()
    rows["team-odds"]["nfl"]["read_503"].clear()
    assert failures()["team-odds"]["nfl"]["read_503"]["leader_503"] == 1


def test_malformed_fields_tail_and_filter_labels_never_escape():
    assert set(bt._ROUTES) == set(server.LARGE)
    for i in range(100):
        private = "private-" + str(i)
        for key in ((private, "ws_market_edge", "nba"), ("ws_more_props", private, "nba"),
                    ("ws_more_props", {"sport": "nba"}), ("ws_more_props",), ("test_ns",),
                    ("ws_market_sheet", "nba", private), ("test_ns", "ws_pickem_ev", "nfl", private)):
            bt.cold_failure(private, "leader_503", admission=True, key=key, reason=private)
            bt.cold_failure(private, private, key=key)

    def row(n):
        return {"admission_unknown": {"leader_503": n}}

    assert failures() == {"other": {"other": row(200)}, "more-props": {"other": row(300)},
                          "market-tools": {"multi": row(100)}, "pickem-ev": {"multi": row(100)}}
    assert "private" not in json.dumps(bt.report())


def test_no_discovery_optional_or_nested_double_count(monkeypatch, state):
    state["container_anon_mb"] = 3450
    with bt.allocation(210, optional=True, kind="cards") as admitted:
        assert admitted
        assert server.shared(("ws_sports", "nba"), None) is server._ADMISSION_BUSY
    monkeypatch.setattr(bt, "_HEAVY", threading.Semaphore(0))
    assert not server.shared_refresh(("ws_more_props", "nfl"), None, 30, 20)
    with bt.discovery():
        assert server.shared(("ws_sports", "nfl"), None) is server._ADMISSION_BUSY
        assert bt.discovery_deferred()
    assert not failures()
