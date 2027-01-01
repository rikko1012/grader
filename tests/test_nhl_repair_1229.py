"""A hard NHL hold must neither pin all the request handlers nor leak a superseded replacement."""
from concurrent.futures import ThreadPoolExecutor
import contextvars
import threading

import pytest

import board_handoff
import league_ready as lr
import server
import workspace_api as api
import workspace_newsports as wn
from tests.test_league_ready_1223 import site, text  # noqa: F401


@pytest.fixture
def held(site, monkeypatch):
    monkeypatch.setattr(lr, "_RUNS", {})
    monkeypatch.setattr(board_handoff, "FIRST_WAIT_S", .05)
    monkeypatch.setenv("SCOUT_BOARD_HANDOFF", "1")
    monkeypatch.setenv("SCOUT_LEAGUES_READY", "1")
    old = site["get"]("nhl")
    site["now"][0] += 2
    new = site["put"]("nhl", 2)
    wn._SNAP["nhl"]["hold_rev"] = 2
    assert lr._why_not("nhl", old, site["now"][0]) == "switch or hold changed"
    monkeypatch.setattr(board_handoff, "first", lambda *_: pytest.fail("used a restart copy"))
    monkeypatch.setattr(board_handoff, "mark_primary", lambda *_: pytest.fail("posted a cold-start hint"))
    yield site, old, new
    if site["gate"]:
        site["gate"].set()
    for run in tuple(lr._RUNS.values()):
        assert run.wait(2)


def test_group_joins_one_bounded_repair_then_all_get_the_new_board(held, monkeypatch):
    site, old, new = held
    site["gate"] = threading.Event()
    seen = threading.Event()
    callers = []
    marker = contextvars.ContextVar("caller", default=None)

    def make(srv, sport):
        callers.append(marker.get())
        seen.set()
        return site["make"](srv, sport)

    def one():
        marker.set("member")
        with pytest.raises(board_handoff.NotYet):
            lr.answer(server, "nhl", make)

    with ThreadPoolExecutor(max_workers=12) as pool:
        pending = [pool.submit(one) for _ in range(12)]
        try:
            assert seen.wait(1)
            for job in pending:
                job.result(1)
            assert callers == ["member"] and site["most"] == 1
            assert lr._READY["nhl"] is old and not lr._FAILED
            run = lr._RUNS["nhl"]
            assert not run.is_set()
        finally:
            site["gate"].set()
        assert run.wait(2)
        assert not lr._RUNS and site["n"] == 2
        hits = list(pool.map(lambda _: site["get"]("nhl"), range(12)))
        assert all(e is lr._READY["nhl"] for e in hits)
        assert text(hits[0]) == new and site["n"] == 2


def test_slow_hold_does_not_block_real_api_beyond_retry_deadline(held, monkeypatch):
    site, old, new = held
    gate = site["gate"] = threading.Event()
    monkeypatch.setattr(api, "_sport_q", lambda *_: "nhl")
    monkeypatch.setattr(api, "_v3_request", lambda *_: True)
    monkeypatch.setattr(api, "_ready_board", site["make"])

    class Handler:
        def send(self, status, body, headers):
            return status, body, headers

    with ThreadPoolExecutor(max_workers=1) as pool:
        waiting = pool.submit(api.get_board, Handler(), server, {}, None, None, "board")
        try:
            assert waiting.result(1) == (503, {"error": "board_starting"}, {"Retry-After": str(board_handoff.RETRY_S)})
            run = lr._RUNS["nhl"]
        finally:
            gate.set()
        assert run.wait(2) and text(site["get"]("nhl")) == new


@pytest.mark.parametrize("during", ["hold", "policy", "history", "price", "clock"])
def test_changed_while_grading_no_leak(held, monkeypatch, during):
    site, old, new = held
    monkeypatch.setattr(board_handoff, "FIRST_WAIT_S", 1)
    snap = wn._SNAP["nhl"]
    if during in ("history", "price"):
        snap["history_until" if during == "history" else "price_due"] = site["now"][0] + 1
    keep = lr._keep

    def race(*args):
        val = keep(*args)
        if during == "policy":
            monkeypatch.setenv("SCOUT_PRICE_COMPARISON", "moved")
        elif during == "hold":
            wn._SNAP["nhl"] = dict(snap, hold_rev=3)
        elif during == "clock":
            site["now"][0] -= 1
        else:
            site["now"][0] += 1
        return val

    monkeypatch.setattr(lr, "_keep", race)
    with pytest.raises(board_handoff.NotYet):
        site["get"]("nhl")
    assert site["n"] == 2 and not lr._RUNS


def test_failed_repair_leaves_rejected_copy_ineligible(held, monkeypatch):
    site, old, new = held
    monkeypatch.setattr(board_handoff, "FIRST_WAIT_S", 1)
    assert lr.answer(server, "nhl", lambda *_: (None, None)) is None
    assert not lr._RUNS and lr._READY["nhl"] is old
    assert lr._why_not("nhl", old, site["now"][0]) == "switch or hold changed"
    site["now"][0] += lr.FAIL_S + 1
    assert text(site["get"]("nhl")) == new


def test_lock_waiter_uses_concurrent_publication_without_remaking(held):
    site, old, new = held
    with ThreadPoolExecutor(max_workers=1) as pool:
        with lr._LOCKS["nhl"]:
            result = pool.submit(lr.answer, server, "nhl", lambda *_: pytest.fail("duplicated successful build"))
            with pytest.raises(board_handoff.NotYet):
                result.result(1)
            run = lr._RUNS["nhl"]
            got = lr._make(server, "nhl", site["make"])
    assert run.wait(2) and site["get"]("nhl") is got
    assert not lr._RUNS and site["n"] == 2


def test_normal_nhl_refresh_grace_does_not_start_a_worker(site, monkeypatch):
    monkeypatch.setattr(lr, "_RUNS", {})
    monkeypatch.setenv("SCOUT_BOARD_GRACE", "1")
    old = site["get"]("nhl")
    old["until"] = site["now"][0] - 1
    assert site["get"]("nhl") is old and "nhl" in lr._DUE
    assert not lr._RUNS and site["n"] == 1


@pytest.mark.parametrize("cut", ["1", "0"])
def test_cold_answer_superseded_during_first_pass_never_waits_twice(site, monkeypatch, cut):
    """cut-1231: the next board is made within the one wait of this reader (13 s, the page gives up at 15). "0" = refused at once, as before."""
    monkeypatch.setenv("SCOUT_LEAGUE_CUT_1231", cut)
    monkeypatch.setenv("SCOUT_BOARD_HANDOFF", "1")
    monkeypatch.setattr(board_handoff, "first", lambda *_: None)
    monkeypatch.setattr(lr, "_RUNS", {})
    original = lr._keep

    def supersede(*args):
        answer = original(*args)
        wn._SNAP["nhl"] = dict(wn._SNAP["nhl"], hold_rev=2)
        return answer

    monkeypatch.setattr(lr, "_keep", supersede)
    if cut == "1":
        got = site["get"]("nhl")
        assert got is lr._READY["nhl"] and got["hold_rev"] == 2 and site["n"] == 2 and not lr._RUNS
        return
    with pytest.raises(board_handoff.NotYet):
        site["get"]("nhl")
    assert site["n"] == 1 and not lr._RUNS


def test_refused_thread_cannot_strand_the_next_caller(held, monkeypatch):
    site, old, new = held

    def unavailable(*a, **k):
        raise RuntimeError("worker unavailable")

    with monkeypatch.context() as blocked:
        blocked.setattr(lr.threading, "Thread", unavailable)
        with pytest.raises(board_handoff.NotYet):
            site["get"]("nhl")
        assert not lr._RUNS and site["n"] == 1
    monkeypatch.setattr(board_handoff, "FIRST_WAIT_S", 1)
    assert text(site["get"]("nhl")) == new and site["n"] == 2
