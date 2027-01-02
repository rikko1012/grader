"""Tab availability should not wait on an entire slow board or retain a request."""
import gc
import threading
import weakref
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

import background_turn as bt
import smoke_ns
import workspace_api as api


class Page:
    def send(self, code, doc, headers=None):
        return code, doc, headers


def ask(server, sport, page=None):
    return api.get_sport_lines(page or Page(), server, {"sport": sport}, None, None, None)


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(api, "_sport_q", lambda h, srv, q: q.get("sport"))
    monkeypatch.setattr(api, "_hint_starting", lambda *_: False)
    monkeypatch.setattr(api, "_HINT_WAIT_S", .065, raising=False)
    monkeypatch.setenv("SCOUT_TAB_WAIT_0102", "1")
    monkeypatch.setattr(bt, "pressure_on", lambda: True)
    return SimpleNamespace(_INFLIGHT={}, _RG=threading.Lock(), _RESULTS={})


@pytest.mark.parametrize("sport", ["cs2", "lol", "nhl", "dota", "soccer", "tennis"])
def test_delayed_hint_does_not_hold_readers_or_share_their_sessions(server, monkeypatch, sport):
    started, finish = threading.Event(), threading.Event()
    calls = []
    def read(srv, name):
        if name == "cod":
            return {"index": {}}
        calls.append((name, bt.discovering()))
        started.set()
        assert finish.wait(3)
        return {"index": {}}
    monkeypatch.setattr(api, "_league_snapshot", read)
    page = Page()
    ref = weakref.ref(page)
    with ThreadPoolExecutor(5) as pool:
        try:
            first = pool.submit(ask, server, sport, page)
            assert started.wait(1)
            del page
            others = [pool.submit(ask, server, sport) for _ in range(4)]
            want = (202, {"sport": sport, "warming": True}, {"Retry-After": "5"})
            for job in [first] + others:
                assert job.result(timeout=.7) == want
            gc.collect()
            assert ref() is None
            assert ask(server, "cod") == (200, {"sport": "cod", "books": []}, None)
            assert ask(server, None)[0] == 404
            assert calls == [(sport, True)]
            assert not bt.discovering()
            run = api._HINTS[(id(server), sport)]
        finally:
            finish.set()
    assert run.wait(1)
    assert not api._HINTS
    # A later hint must observe the current result, never the old job's answer.
    monkeypatch.setattr(api, "_league_snapshot", lambda *a: None)
    assert ask(server, sport) == (503, {"error": "board_unavailable"}, None)


def test_failed_thread_start_does_not_leave_a_permanent_warmup(server, monkeypatch):
    def fail(*a):
        raise RuntimeError("exhausted")
    monkeypatch.setattr(api, "_league_snapshot", lambda *a: {"index": {}})
    with monkeypatch.context() as m:
        m.setattr(threading.Thread, "start", fail)
        assert ask(server, "cs2") == (503, {"error": "temporarily_busy"}, {"Retry-After": "5"})
        assert not api._HINTS
    assert ask(server, "cs2") == (200, {"sport": "cs2", "books": []}, None)


def test_worker_error_not_cached_or_reported_as_an_empty_book(server, monkeypatch):
    def fail(*a):
        raise RuntimeError("upstream")
    monkeypatch.setattr(api, "_league_snapshot", fail)
    assert ask(server, "cs2") == (503, {"error": "board_unavailable"}, None)
    assert not api._HINTS


@pytest.mark.parametrize("control", ["disabled", "smoke", "off"])
def test_scoped_and_switch_off_stay_local(server, monkeypatch, control):
    reader = threading.current_thread()
    if control == "disabled":
        monkeypatch.setenv("SCOUT_TAB_WAIT_0102", "0")
    if control == "off":
        monkeypatch.setattr(bt, "pressure_on", lambda: False)
    def read(*a):
        assert threading.current_thread() is reader
        return {"index": {}}
    monkeypatch.setattr(api, "_league_snapshot", read)
    with smoke_ns.scope("tab_qa" if control == "smoke" else None):
        assert ask(server, "cs2") == (200, {"sport": "cs2", "books": []}, None)
