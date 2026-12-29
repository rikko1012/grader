"""No request should wait out a busy full-board replacement or get back a withdrawn pick."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import board_handoff as handoff
import workspace_api as api
import workspace_ready as wr
from tests.test_board_ready_1222 import SRV, board  # noqa: F401
from tests.test_board_withdrawal_1229 import _case, _keys, _merge


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_pending_replacement_shares_one_bounded_wait_and_finishes_after_clients_leave(monkeypatch, sport):
    p = _case(monkeypatch, sport)
    monkeypatch.setattr(wr, "_RUNNING", {})
    monkeypatch.setattr(handoff, "FIRST_WAIT_S", .09)
    _merge(p, p.now - 58, p.rows)
    entered = threading.Event()
    release = threading.Event()
    calls = []
    make = p.make

    def slow(*args):
        calls.append(1)
        entered.set()
        assert release.wait(6)
        return make(*args)

    p.make = slow
    with ThreadPoolExecutor(max_workers=20) as pool:
        futures = [pool.submit(p.answer) for _ in range(20)]
        try:
            assert entered.wait(2)
            token = wr._RUNNING[sport]
            for future in futures:
                with pytest.raises(handoff.NotYet):
                    future.result(timeout=1.5)
            assert calls == [1] and not token.is_set()
            assert wr._READY[sport] is p.old
            with pytest.raises(handoff.NotYet):
                p.answer()
        finally:
            release.set()
    assert token.wait(3)
    assert sport not in wr._RUNNING
    assert p.key not in _keys(p.answer()) and calls == [1]


def test_withdrawn_listing_never_reaches_coverage_or_compression(monkeypatch):
    import member_coverage
    p = _case(monkeypatch)
    slow = api._league_board(p.srv, p.lg)
    _merge(p, p.now - 58, p.rows)
    monkeypatch.setattr(member_coverage, "bind", lambda *a: pytest.fail("obsolete coverage pass"))
    p.srv.compress_br = lambda *a: pytest.fail("obsolete compression")
    assert wr.keep(p.srv, p.lg, *slow, wr._sources(p.lg, p.now)) is None


def test_withdrawal_inside_compression_gets_a_new_repair(monkeypatch):
    p = _case(monkeypatch)
    p.old["until"] = p.now - 60
    p.old["body"] = b'{"records":[]}'
    calls = []

    def compress(body, mime):
        if not calls:
            _merge(p, p.now - 58, p.rows)
        calls.append(body)
        return "etag", body

    p.srv.compress_br = compress
    assert p.key not in _keys(p.answer())
    assert len(calls) == 2
    assert wr._READY[p.lg]["body"] is calls[1]


def test_running_warmer_and_demand_share_the_same_deadline(monkeypatch):
    p = _case(monkeypatch)
    _merge(p, p.now - 58, p.rows)
    other = threading.Event()
    monkeypatch.setattr(wr, "_RUNNING", {p.lg: other})
    monkeypatch.setattr(handoff, "FIRST_WAIT_S", .05)
    with pytest.raises(handoff.NotYet):
        p.answer()
    assert p.made == [] and not other.is_set()
    wr._finish(p.lg, other)
    assert p.key not in _keys(p.answer())


def test_failed_thread_does_not_lock_out_next_repair(monkeypatch):
    p = _case(monkeypatch)
    _merge(p, p.now - 58, p.rows)
    monkeypatch.setattr(wr, "_RUNNING", {})
    with monkeypatch.context() as m:
        def no_thread(*args):
            raise RuntimeError("simulated resource exhaustion")
        m.setattr(threading.Thread, "start", no_thread)
        with pytest.raises(handoff.NotYet):
            p.answer()
        assert not wr._RUNNING and not p.made
    assert p.key not in _keys(p.answer())


def test_expired_board_cannot_use_grace_to_ignore_new_hold(board, monkeypatch):
    import self_audit
    monkeypatch.setattr(wr, "_cards", lambda *a: None)
    monkeypatch.setenv("SCOUT_BOARD_GRACE", "1")
    old = wr.answer(SRV, "nba", board["make"])
    old["until"] = time.time() - 1
    monkeypatch.setitem(self_audit._STATE, "gen", self_audit._STATE["gen"] + 1)
    assert wr._why_not(SRV, "nba", old, time.time()) == "switch or hold changed"
    assert wr.answer(SRV, "nba", board["make"]) is not old
    assert board["n"] == 2


def test_warm_pass_binds_price_inputs_after_other_sport_finishes(board, monkeypatch):
    monkeypatch.setattr(wr, "ONE", threading.Lock())
    inside = []
    original = wr._sources

    def sources(*args):
        inside.append(wr.ONE.locked())
        return original(*args)

    monkeypatch.setattr(wr, "_sources", sources)
    assert wr.refresh(SRV, "nba", board["make"])
    assert inside == [True]


def test_preview_and_repair_share_a_single_full_pass(monkeypatch):
    p = _case(monkeypatch)
    monkeypatch.setattr(wr, "_RUNNING", {})
    _merge(p, p.now - 58, p.rows)
    gate = threading.Event()
    started = threading.Event()

    def slow_preview(*args):
        started.set()
        assert gate.wait(5)
        return p.make(*args)

    with ThreadPoolExecutor(max_workers=3) as pool:
        preview = pool.submit(wr.refresh, p.srv, p.lg, slow_preview)
        try:
            assert started.wait(2)
            assert wr.refresh(p.srv, p.lg, p.make) is None
            reader = pool.submit(p.answer)
        finally:
            gate.set()
        assert preview.result() and p.key not in _keys(reader.result())
    assert p.made == [p.lg] and not wr._RUNNING


def test_deadline_change_during_repair_cannot_publish_invalid_offer(board, monkeypatch):
    import self_audit
    monkeypatch.setattr(wr, "_cards", lambda *a: None)
    monkeypatch.setenv("SCOUT_BOARD_GRACE", "0")
    old = wr.answer(SRV, "nba", board["make"])
    old["until"] = time.time() - 1

    def hold_after_start(*args):
        monkeypatch.setitem(self_audit._STATE, "gen", self_audit._STATE["gen"] + 1)
        return board["make"](*args)

    with pytest.raises(handoff.NotYet):
        wr.answer(SRV, "nba", hold_after_start)
    fixed = wr.answer(SRV, "nba", board["make"])
    assert wr._why_not(SRV, "nba", fixed, time.time()) is None
