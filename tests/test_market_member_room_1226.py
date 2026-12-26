"""A cold sheet cut shares one memory reservation. Warm readers use none."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import background_turn
import book_providers
import workspace_api as api
import workspace_markets as wm


@pytest.fixture
def read(monkeypatch):
    monkeypatch.setattr(wm, "_CUT", {})
    monkeypatch.setenv("SCOUT_MARKET_TOOLS", "1")
    monkeypatch.setattr(book_providers, "start", lambda *_: None)
    monkeypatch.setattr(api, "access", lambda *a: {"nba": True})
    doc = {"sports": {"nba": {"ev": [], "arbitrage": [], "flagged": []}, "nfl": {"ev": []}},
           "method": {"ev": "owner-only pricing"}}
    raw = json.dumps(doc).encode()
    monkeypatch.setattr(wm, "shared", lambda *a: (200, raw))
    handler = SimpleNamespace(_sports_owner=lambda: False, send=lambda code, body: (code, body),
                              send_shared=lambda key, code, body, keep: (code, json.loads(body)))
    return lambda owner=False: api.get_market_tools(handler, None, {}, "one", owner, "")


def test_pressure_is_retryable_with_no_unredacted_fallback(monkeypatch, read):
    calls = []

    @contextmanager
    def permit(mb, **kwargs):
        calls.append(mb)
        assert wm._CUT_LOCK.acquire(False)
        wm._CUT_LOCK.release()
        yield len(calls) > 1
    monkeypatch.setattr(background_turn, "allocation", permit)
    assert read() == (503, {"error": "busy"})
    assert not wm._CUT
    status, result = read()
    assert status == 200 and result["method"] == {} and set(result["sports"]) == {"nba"}
    assert read() == (status, result) and len(calls) == 2
    assert read(True)[1]["method"]["ev"] == "owner-only pricing"
    assert read() == (status, result) and len(calls) == 3


@pytest.mark.parametrize("body,reason", [(b'{"error":"temporarily_busy"}', "busy"),
                                         (b'{"error":"unavailable"}', "market_tools_unavailable")])
def test_only_a_capacity_failure_uses_the_existing_backoff(monkeypatch, read, body, reason):
    monkeypatch.setattr(wm, "shared", lambda *a: (503, body))
    assert read() == (503, {"error": reason})


def test_cold_burst_and_cached_read_during_a_different_admission(monkeypatch, read):
    calls = []
    waiting, go = threading.Event(), threading.Event()

    @contextmanager
    def permit(mb, **kwargs):
        calls.append(mb)
        if len(calls) > 1:
            waiting.set()
            assert go.wait(5)
        yield True
    monkeypatch.setattr(background_turn, "allocation", permit)
    assert read()[0] == 200
    with ThreadPoolExecutor(max_workers=6) as pool:
        pending = [pool.submit(read, True) for _ in range(5)]
        try:
            assert waiting.wait(2)
            assert pool.submit(read).result(2)[0] == 200
        finally:
            go.set()
        assert all(x.result()[0] == 200 for x in pending)
    assert len(calls) == 2


def test_decode_failure_releases_leader_for_later_cut(read):
    with pytest.raises(json.JSONDecodeError):
        wm.member_bytes(b"{", {"nba": True})
    assert read()[0] == 200
