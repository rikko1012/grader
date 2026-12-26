"""Exercise the ordinary shared leader, cache and discovery pool without network calls."""
import json
import threading
import time
from types import SimpleNamespace

import pytest

import background_turn as bt
import board_first as bf
import league_ready as lr
import membudget
import server
import workspace_api as api
import workspace_listings as wl
import workspace_newsports as wn
import workspace_ready as wr
import workspace_sports as ws


@pytest.fixture
def busy(monkeypatch):
    for name in ("_INFLIGHT", "_RESULTS"):
        monkeypatch.setattr(server, name, {})
    monkeypatch.setattr(server, "_RES_BYTES", [0., 0.])
    monkeypatch.setenv("SCOUT_ONE_HEAVY", "1")
    monkeypatch.setenv("SCOUT_WEB_HEADROOM", "1")
    monkeypatch.setenv("SCOUT_ME_NOWAIT", "1")
    monkeypatch.setenv("SCOUT_BOARD_READY", "1")
    monkeypatch.setattr(membudget, "process_memory", lambda: {"container_limit_mb": 4096, "container_mb": 942})
    monkeypatch.setattr(bt, "_HEAVY", threading.BoundedSemaphore(3))
    monkeypatch.setattr(bt, "_BY_KIND", {"cold": {}, "optional": {}})
    monkeypatch.setattr(bt, "COUNTS", {k: 0 for k in bt.COUNTS})
    monkeypatch.setattr(wn, "_INVENTORY", {})
    monkeypatch.setattr(wn, "_SNAP", {})
    monkeypatch.setattr(wn, "enabled", lambda: set(wn.LABEL))
    monkeypatch.setattr(ws, "_SNAP", {s: ws._empty() for s in wr.SPORTS})
    monkeypatch.setattr(wl, "LIVE", {})
    for x in ("_READY", "_FAILED", "_ENDED", "_RUNNING"):
        monkeypatch.setattr(wr, x, {})
    monkeypatch.setattr(lr, "_DUE", {"nhl"})
    monkeypatch.setattr(bf, "_ALL", {})
    assert bt._HEAVY.acquire(False) and bt._HEAVY.acquire(False)
    calls = []

    def build(srv, sport):
        calls.append((sport, bt.discovering()))
        now = time.time()
        wn._SNAP[sport] = {"rows": int(sport != "mlb"), "body": b"{}", "at": now, "built_at": now, "open_until": now+60}
        return 200, b"{}"

    monkeypatch.setattr(wn, "_build", build)
    return calls


def test_discovery_leaves_member_slot_and_next_check_recovers(busy):
    assert wn.inventory(server, wn.LABEL, 2) == (set(), True)
    assert not busy and not bt.discovering()
    # A repeated miss is throttled only for discovery, even under a crowd.
    for _ in range(700):
        assert not wn._readable(server, "nhl")
    assert bt.report()["deferred"] == len(wn.LABEL)
    assert wn.snapshot(server, "nhl")["rows"] == 1
    assert busy == [("nhl", False)]
    assert wn.inventory(server, ["nhl"], 0) == ({"nhl"}, False)
    bt._HEAVY.release()
    # Simulate the existing failure window ending, without sleeping.
    for k in list(server._RESULTS):
        if k[0] == "!fail":
            server._RESULTS.pop(k)
    assert wn.inventory(server, ["nhl", "cfb"], 2) == ({"nhl", "cfb"}, False)
    assert wn.inventory(server, ["mlb"], 2) == (set(), False)
    assert busy == [("nhl", False), ("cfb", True), ("mlb", True)]
    assert not server._INFLIGHT


def test_expired_or_stale_empty_does_not_finish_discovery(busy):
    now = time.time()
    snap = wn._SNAP["nhl"] = {"at": now - wn.SNAP_TTL - 5, "built_at": now - 45,
                             "rows": 0, "open_until": now-5, "body": b"{}"}
    assert wn.inventory(server, ["nhl"], 1) == (set(), True)
    snap["rows"] = 1
    assert wn.inventory(server, ["nhl"], 1) == (set(), True)
    snap["open_until"] = now+50
    assert wn.inventory(server, ["nhl"], 0) == ({"nhl"}, False)
    assert not busy
    # The pool never retains an entire board as a completed task.
    for future in list(wn._INVENTORY.values()):
        assert type(future.result(2)) is bool


@pytest.mark.parametrize("stage", ["primary", "inventory"])
def test_optional_pack_cannot_poison_or_replace_member_answer(busy, monkeypatch, stage):
    now = time.time()
    snap = dict(ws._empty(), at=now, body=b"{}", gen=1)
    def denied(*_):
        assert server.shared(("ws_sports", "nba"), lambda: pytest.fail("used last slot"))[0] == 503
        return None
    monkeypatch.setattr(ws, "snapshot", denied if stage == "primary" else lambda *a: snap)
    monkeypatch.setattr(wl, "view", denied if stage == "inventory" else lambda *a: pytest.fail("inventory after deferral"))
    monkeypatch.setattr(wr, "_sources", lambda *a: ((), set(), ()))
    monkeypatch.setattr(api, "_held_body", lambda *a: pytest.fail("partial board"))
    assert bf.discovery(api._first_board)(server, "nba") is None
    assert not wr._READY and not wr._FAILED and not wr._ENDED
    assert not bt.discovering() and not bt.discovery_deferred()
    assert server.shared(("ws_sports", "nba"), lambda: (200, b"full")) == (200, b"full")


def test_discovery_leaves_due_league_pending(busy):
    assert bf.discovery(api._first_board)(server, "nhl") is None
    assert "nhl" in lr._DUE and not busy


def test_partial_all_keeps_authorized_output_and_direct_pack_is_foreground(busy, monkeypatch):
    asked = []
    now = time.time()
    kept = {"until": now + 20, "raw": b'{"sport":"nhl"}', "same": (), "have": ()}
    monkeypatch.setattr(api, "access", lambda *a: {"nhl": True, "nba": True, "nfl": False})
    monkeypatch.setattr(api, "read_sports", lambda: ("nhl", "nba", "nfl"))
    monkeypatch.setattr(api, "_sport_q", lambda h, s, q: q["sport"] if q["sport"] == "nba" else None)
    monkeypatch.setattr(api, "_first_board", lambda srv, sport: asked.append((sport, bt.discovering())))
    monkeypatch.setattr(bf, "get", lambda srv, s: kept if s == "nhl" else None)
    monkeypatch.setattr(bf, "ask", lambda srv, sports, board: [board(srv, s) for s in sports])
    h = SimpleNamespace(headers={}, send=lambda st, d, headers=None: (st, d))
    status, body = api.get_board_first(h, server, {"sport":"all"}, None, False, "")
    assert status == 200 and set(json.loads(body)["packs"]) == {"nhl"}
    assert asked == [("nba", True)]
    assert api.get_board_first(h, server, {"sport":"nba"}, None, False, "") == (200, {"sport":"nba", "first": None})
    assert api.get_board_first(h, server, {"sport":"nfl"}, None, False, "")[0] == 404
    assert asked == [("nba", True), ("nba", False)]


def test_boot_restores_discovery_state_per_sport(busy, monkeypatch):
    monkeypatch.setattr(bf, "boot_order", lambda srv: ("nhl", "cfb"))
    monkeypatch.setattr(bf, "BOOT", {})
    calls = []
    def build(srv, sport):
        assert bt.discovering() and not bt.discovery_deferred()
        calls.append(sport)
        if len(calls) == 1:
            bt.discovered_busy()
            return None
        return True
    assert bf.warm_boot(server, build, sleep=lambda _: None, wait_s=.2) == ["cfb", "nhl"]
    assert not bt.discovering() and calls == ["nhl", "cfb", "nhl"]
