"""The live store owns these board bytes even when the shared-cache entry leaves.
Losing the entry must not put a fresh member request back in the build queue."""
import importlib
import time

import pytest

import server
from tests.test_web_headroom_1226 import limits  # noqa: F401


@pytest.fixture
def cache(limits, monkeypatch):
    monkeypatch.setattr(server, "_SWEPT", [0])
    monkeypatch.setattr(server, "_HARD_END", {})
    monkeypatch.setattr(server, "RESULTS_MAX_BYTES", 1_000_000)
    monkeypatch.setattr(server, "RESULTS_MAX", 100)
    return server._RESULTS


def put(key, body, ttl=20):
    with server._RG:
        server._store_result(key, 200, body, ttl, ttl)
        assert sum(map(server._result_size, server._RESULTS.values())) == server._RES_BYTES[0]
        assert server._RES_BYTES[0] <= server.RESULTS_MAX_BYTES or len(server._RESULTS) == 1
        assert len(server._RESULTS) <= server.RESULTS_MAX


def shown(monkeypatch, key, body):
    mod = importlib.import_module({
        "ws_board": "workspace_api", "ws_lol": "workspace_lol", "ws_dota": "workspace_dota",
        "ws_sports": "workspace_sports", "ws_newsports": "workspace_newsports", "ws_expansion": "workspace_expansion"
    }[key[0]])
    snapshot = {"body": body, "at": time.time()}
    if key[0] in ("ws_sports", "ws_newsports", "ws_expansion"):
        snapshot = {**mod._SNAP, key[1]: snapshot}
    monkeypatch.setattr(mod, "_SNAP", snapshot)


@pytest.mark.parametrize("key", [
    ("ws_board", ()), ("ws_lol", ()), ("ws_dota",),
    *(("ws_newsports", s) for s in ("cbb", "cfb", "nhl", "cod", "valorant", "wnba", "mlb")),
    *(("ws_expansion", s, ()) for s in ("soccer", "tennis")),
    *(("ws_sports", s, ()) for s in ("nba", "nfl")),
])
def test_live_board_not_rebuilt_after_unrelated_cache_churn(cache, monkeypatch, key):
    body = b"b" * 200_000
    shown(monkeypatch, key, body)
    put(key, body)
    put("older card", b"a" * 400_000)
    put("current card", b"c" * 500_000)
    assert server.shared(key, lambda: pytest.fail("rebuilding the active board"), ttl=20) == (200, body)
    assert "older card" not in cache


@pytest.mark.parametrize("reason", ["different identity", "expired", "all boards", "superseded key", "oversize"])
def test_primary_hint_never_expands_a_budget_or_expiry(cache, monkeypatch, reason):
    body = b"b" * (600_000 if reason == "oversize" else 200_000)
    key = ("ws_newsports", "nhl")
    shown(monkeypatch, key, bytes(bytearray(body)) if reason == "different identity" else body)
    if reason == "superseded key":
        key += ("again", 2)
    put(key, body, -1 if reason == "expired" else 20)
    if reason == "all boards":
        for name in ("cbb", "cfb", "cod", "mlb", "wnba"):
            k = ("ws_newsports", name)
            shown(monkeypatch, k, body)
            put(k, body)
    else:
        put("other", b"y" * 280_000)
        put("new", b"n" * (200_000 if reason == "oversize" else 550_000))
    assert key not in cache
