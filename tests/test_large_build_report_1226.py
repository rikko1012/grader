"""Private, bounded counts of large builds and actual failed shared reads."""
import json
import threading

import pytest

import background_turn as bt
import membudget
import server


@pytest.fixture(autouse=True)
def state(monkeypatch):
    for key in ("_RESULTS", "_INFLIGHT"):
        monkeypatch.setattr(server, key, {})
    monkeypatch.setattr(server, "_RES_BYTES", [0., 0.])
    monkeypatch.setattr(bt, "COUNTS", dict.fromkeys(bt.COUNTS, 0))
    monkeypatch.setattr(bt, "_BY_KIND", {"cold": {}, "optional": {}}, raising=False)
    monkeypatch.setattr(bt, "COLD_WAIT_S", .005)
    monkeypatch.setenv("SCOUT_ONE_HEAVY", "1")
    monkeypatch.setenv("SCOUT_WEB_HEADROOM", "1")
    monkeypatch.setenv("SCOUT_ANON_ADMISSION", "1")
    memory = {"container_limit_mb": 4295, "container_mb": 4290, "container_anon_mb": 1750}
    monkeypatch.setattr(membudget, "process_memory", lambda: memory.copy())
    monkeypatch.setattr(membudget, "pressure_history", lambda: [])
    return memory


def report():
    return bt.report()["by_class"]


def test_optional_capacity_and_cold_503s_are_different_observations(monkeypatch):
    monkeypatch.setattr(bt, "_HEAVY", threading.Semaphore(0))
    key = ("ws_market_edge", "nba", "private")

    def no():
        pytest.fail("no admission")

    assert not server.shared_refresh(key, no, 30, 20)
    assert server.shared(key, no)[0] == 503
    assert server.shared(key, no)[0] == 503
    rows = report()
    assert rows["optional"]["edge"] == {"deferred_capacity": 1}
    r = rows["cold"]["edge"]
    assert r["delayed_capacity"] == r["deferred_capacity"] == 1 and r["max_wait_ms"] >= 4
    assert r["leader_503"] == r["cached_503"] == 1 and r["admission_503"] == 2
    assert bt.COUNTS["deferred"] == 2 and bt.COUNTS["delayed"] == 1
    assert "private" not in json.dumps(rows)


def test_high_held_and_nested_rejections_keep_root_mode(state):
    state["container_anon_mb"] = 3450
    with bt.allocation(210, optional=True, kind="cards") as ok:
        assert ok
        assert server.shared(("ws_sports", "nba"), lambda: pytest.fail("nested"))[0] == 503
    assert not server.shared_refresh(("ws_market_sheet", "nba"), lambda: pytest.fail("pressure"), 20, 10)
    assert report()["cold"] == {}
    assert report()["optional"] == {"cards": {"admitted": 1}, "boards": {"nested_memory": 1},
                                     "sheet": {"deferred_memory": 1}}
    assert not membudget._OPTIONAL_RESERVED and not bt.COUNTS["running"]


def test_waiters_and_real_503s_count_once_without_attributing_provider_errors_to_pressure():
    key = ("test_ns", "ws_card_books", "private")
    ev = server._INFLIGHT[key] = threading.Event()
    with pytest.raises(server.SharedWaitTimeout):
        server.shared(key, None, wait=.001)
    ev.failed = (503, b'{"error":"temporarily_busy"}')
    ev.set()
    assert server.shared(key, None)[0] == 503
    server._INFLIGHT.clear()
    assert server.shared(key, lambda: (503, b"source"))[0] == 503
    assert report()["cold"]["cards"] == {"wait_timeouts": 1, "joined_503": 1, "admitted": 1, "leader_503": 1}
    assert not report()["optional"]


def test_history_is_bounded_private_and_detached(monkeypatch):
    monkeypatch.setattr(server, "_memory_report", lambda: {"large_builds": dict(bt.COUNTS)})
    for i in range(75):
        with bt.allocation(20, kind=f"private-{i}") as ok:
            assert ok
    assert "by_class" not in server._memory_report()["large_builds"]
    memory = server.memprof("history")["memory"]["large_builds"]
    assert memory["by_class"]["cold"] == {"other": {"admitted": 75}}
    assert memory["admitted"] == 75 and memory["cap"] == bt.MAX_LEADERS and memory["enabled"]
    assert "private" not in json.dumps(memory)
    memory["by_class"]["cold"]["other"].clear()
    assert report()["cold"]["other"] == {"admitted": 75}
