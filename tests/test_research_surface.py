"""Endpoint isolation, rollback, permissions and parity with the member card."""
import json
import sys
import time
from types import SimpleNamespace

import pytest

import research_index
import research_trends
import team_odds
import ui_v3
import workspace_api as api


class Handler:
    def load_test(self):
        return False

    def send(self, status, data, **kwargs):
        return status, json.loads(data) if isinstance(data, bytes) else data

    def send_shared(self, key, status, body, **kwargs):
        return self.send(status, body, **kwargs)


@pytest.fixture
def routes(monkeypatch):
    old = api._ST.get('srv')
    calls = []
    identity = {"member": "test-member", "scratch": False, "name": "Amy"}
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setattr(api, "_v3_request", lambda h: True)
    monkeypatch.setattr(api, "identity", lambda h, q: tuple(identity.values()))
    monkeypatch.setattr(api, "access", lambda *args: {"nba": False, "cs2": True, "lol": False, "nfl": True})
    monkeypatch.setattr(api, "store", lambda: object())
    monkeypatch.setattr(team_odds, "on", lambda: True)
    monkeypatch.setattr(research_index, "snapshot", lambda s, t: json.dumps({"directory": s}).encode())
    monkeypatch.setattr(research_index, "community", lambda s, allowed, t: {"rows": [], "sports": list(allowed)})

    def shared(k, build, **opts):
        calls.append((k, opts))
        return build()

    srv = SimpleNamespace(WORKSPACE_API="/api/upgrade/", shared=shared)
    def get(name, **q):
        return api.handle(Handler(), srv, "GET", srv.WORKSPACE_API+name, q)

    try:
        yield get, identity, calls
    finally:
        api._ST["srv"] = old


@pytest.mark.parametrize("kind", ["smoke", "load", "scratch"])
def test_community_never_crosses_traffic_namespaces(kind, routes, monkeypatch):
    get, user, calls = routes
    # Identical permissions but unrelated stores. Even on a warm cache, a smoke
    # test must not receive (or overwrite) the real member aggregate.
    expected = (200, {"sports": ["cs2", "nfl"], "rows": []})
    assert get("community") == expected
    with monkeypatch.context() as m:
        m.setattr(api.smoke_ns, "active", lambda: kind == "smoke")
        m.setattr(Handler, "load_test", lambda self: kind == "load")
        m.setitem(user, "scratch", kind == "scratch")
        m.setattr(api, "store", lambda: pytest.fail("test traffic read a member store"))
        assert get("community") == (200, {"minimum": 10, "rows": []})
        assert len(calls) == 1
    assert get("community") == expected
    assert len(calls) == 2


def test_community_method_does_not_depend_on_member_name(routes):
    get, user, calls = routes
    assert get("community") == (200, {"sports": ["cs2", "nfl"], "rows": []})
    assert calls == [(("ws_community", ("cs2", "nfl")), {"ttl": 90, "wait": 3})]
    user.update(name="community")
    assert get("research-index", sport="cs2") == (200, {"directory": "cs2"})
    user.update(scratch=True)
    assert get("community") == (200, {"minimum": 10, "rows": []})
    assert len(calls) == 1


@pytest.mark.parametrize("route", ["community", "player-research", "player-split", "research-index", "research-games"])
def test_members_only_with_two_switches(routes, monkeypatch, route):
    get, user, calls = routes
    user.update(member=None)
    assert get(route)[0] == 401
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    assert get(route)[0] == 404
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setattr(api, "_v3_request", lambda h: False)
    assert get(route)[0] == 404
    assert not calls


def test_sports_permissions_and_degraded_prices(routes, monkeypatch):
    get, _, calls = routes
    for name in ["research-index", "research-games"]:
        for sport in ["bad", "nba", "lol"]:
            assert get(name, sport=sport)[0] == 404
    def broken(*a):
        raise TimeoutError
    monkeypatch.setitem(sys.modules, "research_games", SimpleNamespace(shared=broken))
    assert get("research-games", sport="cs2")[0] == 503
    monkeypatch.setitem(sys.modules, "research_games", SimpleNamespace(shared=lambda s, sp: (200, b'{"events":{}}')))
    assert get("research-games", sport="cs2") == (200, {"events": {}})
    monkeypatch.setattr(team_odds, "on", lambda: False)
    assert get("research-games", sport="cs2")[0] == 404
    assert not calls


def test_same_offer_id_new_revision_never_reuses_data(routes, monkeypatch):
    get, _, calls = routes
    doc = {"record": {"offer": {"line": 15, "offer_id": "test", "revision": "1"}}}
    monkeypatch.setattr(api, "_line_shared", lambda *args: (200, json.dumps(doc).encode()))
    monkeypatch.setitem(sys.modules, "player_research", SimpleNamespace(for_line=lambda s, v: v["record"]))
    assert get("player-research")[1]["offer"]["line"] == 15
    doc["record"]["offer"].update(line=15.5, revision="2")
    assert get("player-research")[1]["offer"]["line"] == 15.5
    assert calls[0][0] != calls[1][0] and all(c[1] == {"ttl": 15, "wait": 3} for c in calls)
    monkeypatch.setattr(api, "_line_shared", lambda *a: None)
    assert get("player-research")[0] == 404
    monkeypatch.setattr(api, "_line_shared", lambda *a: (503, b'{"error":"refresh"}'))
    assert get("player-research") == (503, {"error": "refresh"})


def test_busy_reader_release_after_failure(routes, monkeypatch):
    import threading
    get, _, _ = routes
    cap = threading.BoundedSemaphore(1)
    monkeypatch.setattr(api, "_RESEARCH_READERS", cap)
    monkeypatch.setattr(api, "_line_shared", lambda *args: (200, b'{}'))
    with cap:
        assert get("player-research") == (503, {"error": "busy"})
    monkeypatch.setitem(sys.modules, "player_research", SimpleNamespace(for_line=lambda s, doc: {"n": float("nan")}))
    assert get("player-research")[0] == 503
    assert cap.acquire(False)
    cap.release()


def test_roll_back_and_resume_bundle(monkeypatch):
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    before = ui_v3.bundle("member.js")
    assert b"ScoutEvidence" in before and b"ScoutResearch" in before and b"playerExtras=function" in before
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    off = ui_v3.bundle("member.js")
    assert b"ScoutEvidence" not in off and b"ScoutResearch" not in off
    assert b"rx-detail" not in ui_v3.bundle("member.css")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    assert before == ui_v3.bundle("member.js")


def test_trends_never_reverse_history_or_count_void_as_zero(monkeypatch):
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    seq = [8, 2, 10, 1, 0] * 4
    assert research_trends.fields(seq, 10) == {"trend": [4.2, 0, 12, 15, -2]}
    assert research_trends.fields(seq, 0) == {"trend": [4.2, 12, 0, 15, 4]}
    assert research_trends.fields([{"value": i} for i in seq], 3) == {"trend": [4.2, 6, 9, 15, 1]}
    for bad in (None, True, "10", float("inf"), float("nan")):
        assert not research_trends.fields([bad, 2], 8)
    assert not research_trends.fields(seq, 2, {"n": 10, "over": 3, "under": 3})
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    assert not research_trends.fields(seq, 8)
