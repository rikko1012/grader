"""Member demand survives a withdrawal in an already running board warmer."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import board_handoff as handoff
import workspace_ready as wr
from tests.test_board_withdrawal_1229 import _case, _keys, _merge


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setenv("SCOUT_BOARD_READY", "1")
    for name in ("_RUNNING", "_ENDED", "_FAILED", "_CARD_READ"):
        monkeypatch.setattr(wr, name, {})
    monkeypatch.setattr(wr, "ONE", threading.Lock())
    monkeypatch.setattr(wr, "STATS", dict.fromkeys(wr.STATS, 0))
    monkeypatch.setattr(wr.membudget, "optional_room", lambda: True)


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("stage", ["grade", "keep", "compression"])
def test_expired_waiters_leave_one_checked_retry(monkeypatch, sport, stage):
    p = _case(monkeypatch, sport)
    entered, release = threading.Event(), threading.Event()
    calls, sources = [], [0]
    monkeypatch.setattr(wr, "_sources", lambda *a: (sources[0], set(), ()))
    monkeypatch.setattr(handoff, "FIRST_WAIT_S", 0)
    p.old["body"] = b'{"records":[]}'  # force a new compression

    def pause():
        entered.set()
        assert release.wait(5)

    def compress(body, mime):
        if len(calls) == 1 and stage == "compression":
            pause()
        return "etag", body

    def build(*args):
        calls.append((wr.ONE.locked(), wr.behind()))
        result = p.make(*args)
        if len(calls) == 1 and stage != "compression":
            pause()
            if stage == "grade":
                raise wr.Superseded()
        return result

    p.srv.compress_br = compress
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(wr.refresh, p.srv, sport, build, True)
        try:
            assert entered.wait(3)
            _merge(p, p.now - 58, p.rows)
            for _ in range(20):
                with pytest.raises(handoff.NotYet):
                    p.answer()
            assert wr._READY[sport] is p.old and len(calls) == 1
            sources[0] += 1
        finally:
            release.set()
        assert future.result(timeout=4) is True
    assert calls == [(True, True)] * 2 and p.made == [sport] * 2
    assert wr.STATS["superseded"] == wr.STATS["refreshed"] == 1
    assert not wr._RUNNING and not wr._FAILED and not wr.STATS["errors"]
    result = wr._READY[sport]
    assert result["same"] == 1 and p.key not in _keys(result)
    assert p.answer() is result and len(p.made) == 2


@pytest.mark.parametrize("case", ["quiet", "pressure", "deferred", "again", "newer", "failure"])
def test_no_retry_loop_or_false_refresh(monkeypatch, case):
    p = _case(monkeypatch, "nba")
    entered, release = threading.Event(), threading.Event()
    calls, room = [], [True]
    monkeypatch.setattr(wr.membudget, "optional_room", lambda: room[0])
    deferred = [False]
    monkeypatch.setattr(wr.background_turn, "discovery_deferred", lambda: deferred[0])

    def build(*args):
        calls.append(1)
        first = p.make(*args)
        if len(calls) == 1:
            entered.set()
            assert release.wait(5)
            if case == "failure":
                raise ValueError("bad response")
        elif case == "again":
            raise wr.Superseded()
        return first

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(wr.refresh, p.srv, p.lg, build, True)
        try:
            assert entered.wait(3)
            _merge(p, p.now - 58, p.rows)
            token = wr._RUNNING[p.lg]
            wait = token.wait

            def joined(timeout):
                if case == "newer":
                    wr.keep(p.srv, p.lg, *p.make(p.srv, p.lg), wr._sources(p.lg, p.now))
                room[0] = case != "pressure"
                deferred[0] = case == "deferred"
                release.set()
                return wait(timeout)

            monkeypatch.setattr(token, "wait", joined)
            if case == "newer":
                assert p.key not in _keys(p.answer())
            elif case == "again":
                with pytest.raises(handoff.NotYet):
                    p.answer()
            elif case != "quiet":
                monkeypatch.setattr(handoff, "FIRST_WAIT_S", 0)
                with pytest.raises(handoff.NotYet):
                    p.answer()
        finally:
            release.set()
        assert not future.result(timeout=4)
    assert not wr._RUNNING and not wr.STATS["refreshed"]
    assert len(calls) == (2 if case == "again" else 1)
    assert bool(wr._FAILED) == bool(wr.STATS["errors"]) == (case == "failure")
    if case != "newer":
        assert wr._READY[p.lg] is p.old


@pytest.mark.parametrize("fault", ["hold", "proof", "pressure", "unknown"])
def test_preview_retry_keeps_all_delivery_checks(monkeypatch, fault):
    p = _case(monkeypatch, "nba")
    entered, release = threading.Event(), threading.Event()
    src = [0]
    monkeypatch.setattr(wr, "_sources", lambda *a: (src[0], set(), ()))
    monkeypatch.setattr(wr.membudget, "optional_room", lambda: fault != "pressure")

    def build(*args):
        body, snap, listing = p.make(*args)
        if len(p.made) == 1:
            entered.set()
            assert release.wait(5)
        elif fault == "hold":
            src[0] += 1
        elif fault == "proof":
            listing = dict(listing, proof_until=p.now - 1, stop=p.now - 1)
        elif fault == "unknown":
            body = b'{"records":[],"comparison_rows":[1]}'
        return body, snap, listing

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(wr.refresh, p.srv, p.lg, build)
        try:
            assert entered.wait(3)
            _merge(p, p.now - 58, p.rows)
            token = wr._RUNNING[p.lg]
            wait = token.wait

            def joined(timeout):
                release.set()
                return wait(timeout)

            monkeypatch.setattr(token, "wait", joined)
            with pytest.raises(handoff.NotYet):
                p.answer()
        finally:
            release.set()
        future.result(timeout=4)
    assert len(p.made) == (1 if fault == "pressure" else 2)
    assert not wr._RUNNING and not wr._FAILED and not wr.STATS["errors"]
    if fault == "unknown":
        assert wr.STATS["unkept"] == 1 and not wr.STATS["refreshed"]
