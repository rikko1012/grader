"""A tiny Auto-build calibration should not be pushed out by a single tab switch.
Eviction cannot extend the original clock, reset, or cross an account namespace.
"""
import time

import pytest

import server
import smoke_ns
import workspace_api as api
from tests.test_autobuild_warm_1210 import env, fx, gen, same_build, table_reads  # noqa: F401


KEY = api.SLIP_TABLE_KEY


@pytest.fixture
def results(monkeypatch):
    monkeypatch.setattr(server, "_RESULTS", {})
    monkeypatch.setattr(server, "_RES_BYTES", [0, 0])
    monkeypatch.setattr(server, "_SWEPT", [0])
    monkeypatch.setattr(server, "RESULTS_MAX_BYTES", 1_000_000)
    return server._RESULTS


def fill(count=12):
    for i in range(count):
        server._store_result(("ws_sports", i), 200, b"B" * 280_000, 20, 20)
        assert server._RES_BYTES[0] <= server.RESULTS_MAX_BYTES
        assert len(server._RESULTS) <= server.RESULTS_MAX


def test_board_pressure_keeps_the_calibration_and_all_existing_auto_build_checks(fx, results):
    # Churn enough to evict both the previous slip and the Results answers.
    fx.delay = .025
    start = time.perf_counter()
    first = gen(fx)
    cold_s = time.perf_counter() - start
    assert first["slips"]
    table = api._slip_table(server)
    before = table_reads(fx)
    assert before == 3 and results[KEY][2] is table
    charge = results[KEY][4]
    assert 0 < charge <= server.RESULTS_MAX_BYTES // 20
    fill()
    assert not any(k[0] == "ws_gen" for k in results if isinstance(k, tuple))
    start = time.perf_counter()
    second = gen(fx, user="u2")
    print("table charge", charge, "cold seconds", round(cold_s, 3),
          "after churn seconds", round(time.perf_counter() - start, 3),
          "extra history reads", table_reads(fx) - before)
    assert same_build(second) == same_build(first)
    assert table_reads(fx) == before and api._slip_table(server) is table


def test_expiry_shorter_keep_manual_invalidation_and_warm_update_still_win(results):
    before = {"version": "first"}
    current = {"version": "current"}
    assert server.shared(KEY, lambda: (200, before, 30), ttl=900)[1] is before
    entry = results[KEY]
    fill()
    assert results[KEY] is entry
    assert server.shared(KEY, lambda: pytest.fail("table was recomputed"), ttl=900)[1] is before
    assert server.shared_refresh(KEY, lambda: (200, current), 900, 0)
    assert results[KEY][2] is current
    results.pop(KEY)
    assert server.shared(KEY, lambda: (200, before, 30), ttl=900)[1] is before
    at, code, body, end, cost = results[KEY]
    results[KEY] = at - 31, code, body, end - 31, cost
    assert server.shared(KEY, lambda: (200, current), ttl=900)[1] is current
    results.clear()
    assert server.shared(KEY, lambda: (200, before), ttl=900)[1] is before


def test_count_pressure_uses_only_the_exact_shared_key(results, monkeypatch):
    monkeypatch.setattr(server, "RESULTS_MAX", 2)
    server._store_result(KEY, 200, {"stamp": "main"}, 60, 60)
    with smoke_ns.scope("held-out"):
        assert smoke_ns.shared_key(KEY) == KEY
        assert smoke_ns.shared_key(("ws_gen",))[0] == "test_ns"
        assert server.shared(("ws_gen",), lambda: (200, b"smoke"), ttl=60)[1] == b"smoke"
    assert server.shared(("ws_gen",), lambda: (200, b"member"), ttl=60)[1] == b"member"
    assert len(results) == 2 and results[KEY][2]["stamp"] == "main"
    assert results[("ws_gen",)][2] == b"member"
    monkeypatch.setattr(server, "RESULTS_MAX", 1)
    fill(1)
    assert len(results) == 1 and KEY not in results


@pytest.mark.parametrize("key,status,body", [
    (("test_ns", "ws_slip_cal"), 200, {}),
    (("ws_slip_cal", "copy"), 200, {}),
    (KEY, 404, {}),
    (KEY, 200, {"oversized": "x" * 16000}),
    (KEY, 200, b"other-format"),
])
def test_unrelated_entries_are_not_protected(results, key, status, body):
    server._store_result(key, status, body, 60, 60)
    fill()
    assert key not in results


def test_incoming_that_cannot_coexist_always_wins(results):
    server._store_result(KEY, 200, {"v": "test"}, 60, 60)
    server._store_result("now", 200, b"x" * server.RESULTS_MAX_BYTES, 60, 60)
    assert list(results) == ["now"] and server._RES_BYTES[0] == server.RESULTS_MAX_BYTES


def test_big_response_does_not_clear_unrelated_smaller_entries(results):
    server._store_result(KEY, 200, {"v": "test"}, 60, 60)
    cost = results[KEY][4]
    assert cost > 1
    server._store_result("small", 200, b"x", 60, 60)
    server._store_result("now", 200, b"x" * (server.RESULTS_MAX_BYTES - 1), 60, 60)
    assert list(results) == ["small", "now"] and server._RES_BYTES[0] == server.RESULTS_MAX_BYTES


def test_expired_calibration_is_an_ordinary_victim_even_between_sweeps(results, monkeypatch):
    monkeypatch.setattr(server, "RESULTS_MAX", 2)
    server._store_result(KEY, 200, {"v": "test"}, 60, 60)
    at, code, body, end, cost = results[KEY]
    results[KEY] = at - 61, code, body, end - 61, cost
    fill(2)
    assert list(results) == [("ws_sports", 0), ("ws_sports", 1)]
