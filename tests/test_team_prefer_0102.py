"""A delayed odds read must not tie up the card or other sports."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

import team_odds as odds
import workspace_api as api


@pytest.fixture()
def srv(monkeypatch):
    monkeypatch.setenv("SCOUT_CARD_PRICES_0102", "1")
    monkeypatch.setattr(odds, "_CARD_WAIT_S", .08)
    return SimpleNamespace(_RG=threading.Lock(), _RESULTS={})


def ask(srv, sport="cs2", prefer="respond-async"):
    return odds.for_card(srv, sport, None, None, prefer)


def test_slow_cold_read_does_not_block_other_leagues(srv, monkeypatch):
    begin, release, calls = threading.Event(), threading.Event(), []
    def read(server, sport, *args):
        calls.append(sport)
        if sport == "cs2":
            begin.set()
            assert release.wait(5)
        doc = odds.encode({"sport": sport, "events": {"match": {"source": "test"}}})
        server._RESULTS[("ws_team_odds", sport)] = (time.time(), 200, doc, time.time() + 120)
        return 200, doc
    monkeypatch.setattr(odds, "shared", read)
    try:
        with ThreadPoolExecutor(max_workers=16) as pool:
            first = pool.submit(ask, srv)
            assert begin.wait(1)
            run = odds._CARD_RUNS[id(srv), "cs2"]
            assert pool.submit(ask, srv, "nfl").result(timeout=1)[0] == 200
            assert first.result(timeout=1)[0] == 202
            for code, body in pool.map(lambda _: ask(srv), range(100)):
                assert code == 202 and json.loads(body) == {"sport":"cs2", "warming":True}
        assert calls == ["cs2", "nfl"]
    finally:
        release.set()
        assert run.wait(2)
    code, raw = ask(srv)
    assert code == 200 and "match" in json.loads(raw)["events"]
    assert calls == ["cs2", "nfl"] and (id(srv), "cs2") not in odds._CARD_RUNS


def test_error_cleanup_and_opt_out(srv, monkeypatch):
    caller = threading.current_thread()
    calls = []
    def read(*args):
        calls.append(threading.current_thread() is caller)
        if len(calls) == 1:
            raise ValueError("miss")
        return 503, b'{"error":"upstream_down"}'
    monkeypatch.setattr(odds, "shared", read)
    assert ask(srv)[0] == 503 and (id(srv), "cs2") not in odds._CARD_RUNS
    assert ask(srv, prefer=None) == (503, b'{"error":"upstream_down"}')
    monkeypatch.setenv("SCOUT_CARD_PRICES_0102", "0")
    assert ask(srv)[0] == 503 and calls == [False,True,True]


def test_uses_only_server_verified_fallback(srv, monkeypatch):
    release = threading.Event()
    key = ("ws_team_odds", "cs2")
    srv._RESULTS[key] = (time.time()-140, 200, b"expired", time.time()-10)
    monkeypatch.setattr(odds, "shared", lambda *args: (release.wait(4), b"result"))
    srv._fallback_body = lambda hit, now: None
    try:
        assert ask(srv)[0] == 202
        run = odds._CARD_RUNS[id(srv), "cs2"]
        srv._fallback_body = lambda hit, now: b"trimmed"
        assert ask(srv) == (200, b"trimmed")
    finally:
        release.set()
        assert run.wait(2)


def test_http_declares_pending_only_to_opted_in_readers(srv, monkeypatch):
    monkeypatch.setattr(odds, "shared", lambda *a: (200,b"cached"))
    handler = SimpleNamespace(headers={}, send_shared=lambda key, st, body, **kw: (st, body),
                              send=lambda st, body, **kw: (st, body, kw))
    def request():
        return api.get_team_odds(handler, srv, {"sport":"cs2"}, "member", {}, "team-odds")
    assert request() == (200,b"cached")
    handler.headers["Prefer"] = "respond-async"
    release = threading.Event()
    monkeypatch.setattr(odds, "shared", lambda *a: (release.wait(3),b"done"))
    try:
        code, body, options = request()
        run = odds._CARD_RUNS[id(srv), "cs2"]
        assert code == 202 and options["headers"]["Retry-After"] == "2"
        assert json.loads(body) == {"sport":"cs2","warming":True}
    finally:
        release.set()
        assert run.wait(2)
