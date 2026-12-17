"""qa-health-1210: the esports server fixes from the 2026-12-10 live health audit (cs2_scout_ops/logs/qa_1210/health).

health-1  a stale NBA / NFL sportsbook (or DraftKings) board says since when: feed.at = its newest quote read
health-5  server.shared(stale=): the last answer is served at once while ONE background build replaces it (book-lines)
health-9  /admin/diagnostics.json builds in the background: an older copy is answered at once with its age
health-12 the last 5xx answers (path without the query) on the admin-only /admin/timings, never on /health
health-16 /health without the admin token: ok / commit / preload / warm_start only
"""
import json
import threading
import time

import pytest

import server
import workspace_books as wb
from tests.test_audit13_site import get, site  # noqa: F401  (site = the shared fixture)


# ------------------------------------------------------------------------------------------------ health-5: stale-while-revalidate

@pytest.fixture
def fresh_store(monkeypatch):
    for name, val in (("_RESULTS", {}), ("_INFLIGHT", {}), ("_RES_BYTES", [0, 0.0])):
        monkeypatch.setattr(server, name, val)


def _age(key, by):
    """As if the answer had been stored `by` seconds earlier (its time and its expiry)."""
    v = server._RESULTS[key]
    server._RESULTS[key] = (v[0] - by, v[1], v[2], v[3] - by) + tuple(v[4:])


def test_stale_answer_is_served_at_once_and_one_background_build_replaces_it(fresh_store):
    calls, gate = [], threading.Event()

    def compute():
        calls.append(1)
        if len(calls) > 1:
            gate.wait(5)
        return 200, json.dumps({"n": len(calls)}).encode()

    key = ("qa_swr",)
    assert server.shared(key, compute, ttl=30, stale=270) == (200, b'{"n": 1}')
    _age(key, 31)                                                       # past ttl, inside the stale window
    t0 = time.time()
    outs = [server.shared(key, compute, ttl=30, stale=270) for _ in range(50)]
    assert time.time() - t0 < 1.0                                       # nobody waited for the rebuild
    assert all(o == (200, b'{"n": 1}') for o in outs)
    assert len(calls) == 2                                              # exactly one background build
    gate.set()
    for _ in range(100):
        if key not in server._INFLIGHT:
            break
        time.sleep(0.02)
    assert server.shared(key, compute, ttl=30, stale=270) == (200, b'{"n": 2}')
    assert len(calls) == 2


def test_a_failed_refresh_keeps_the_last_answer_for_the_stale_window(fresh_store):
    state = {"fail": False}

    def compute():
        if state["fail"]:
            raise RuntimeError("upstream blip")
        return 200, b'{"ok":1}'

    key = ("qa_swr_fail",)
    server.shared(key, compute, ttl=30, stale=270)
    state["fail"] = True
    _age(key, 31)
    assert server.shared(key, compute, ttl=30, stale=270) == (200, b'{"ok":1}')
    for _ in range(100):
        if key not in server._INFLIGHT:
            break
        time.sleep(0.02)
    tries = len([1 for _ in range(20) if server.shared(key, compute, ttl=30, stale=270) == (200, b'{"ok":1}')])
    assert tries == 20                                                  # still the last good answer
    assert key not in server._INFLIGHT                                  # a refresh that just failed is not retried at once
    _age(key, 300)                                                      # past the stale window: callers wait for a build again
    with pytest.raises(RuntimeError):
        server.shared(key, compute, ttl=30, stale=270)



def test_a_refresh_thread_that_cannot_start_gives_the_key_back(fresh_store, monkeypatch):
    """rel-1210b review: Thread.start() raising (no threads left under load) left the key claimed in _INFLIGHT with an event nobody
    sets: no later refresh, and callers past the stale window parked. Now the claim is undone and the stale answer still goes out."""
    real = server.threading.Thread

    class NoStart(real):
        def start(self):
            raise RuntimeError("can't start new thread")

    key = ("qa_swr_nothread",)
    server.shared(key, lambda: (200, b'{"n":1}'), ttl=30, stale=270)
    _age(key, 31)
    monkeypatch.setattr(server.threading, "Thread", NoStart)
    assert server.shared(key, lambda: (200, b'{"n":2}'), ttl=30, stale=270) == (200, b'{"n":1}')   # the stale answer, no 500
    assert key not in server._INFLIGHT                                  # the claim was given back
    monkeypatch.setattr(server.threading, "Thread", real)
    assert server.shared(key, lambda: (200, b'{"n":3}'), ttl=30, stale=270) == (200, b'{"n":1}')
    for _ in range(100):                                                # a later caller does start the refresh
        if key not in server._INFLIGHT and server._RESULTS[key][2] == b'{"n":3}':
            break
        time.sleep(0.02)
    assert server.shared(key, lambda: (200, b'{"n":4}'), ttl=30, stale=270) == (200, b'{"n":3}')

def test_without_stale_nothing_changes(fresh_store):
    n = []
    key = ("qa_plain",)
    server.shared(key, lambda: n.append(1) or (200, b"1"), ttl=30)
    v = server._RESULTS[key]
    assert v[3] - v[0] == pytest.approx(30)                             # kept ttl only, as before
    _age(key, 31)
    assert server.shared(key, lambda: n.append(1) or (200, b"2"), ttl=30) == (200, b"2")
    assert len(n) == 2


def test_book_lines_asks_for_the_stale_window(monkeypatch):
    import workspace_api
    seen = {}

    class Srv:
        def shared(self, key, compute, ttl=None, stale=None, wait=None):
            seen.update(key=key, ttl=ttl, stale=stale)
            return 200, b"{}"
    workspace_api._book_lines(Srv(), ("nba",))
    assert seen["ttl"] == workspace_api.BOOK_LINES_TTL == 30
    assert seen["stale"] == workspace_api.BOOK_LINES_STALE_S and 0 < workspace_api.BOOK_LINES_STALE_S <= 270


# ------------------------------------------------------------------------------------------------ health-1: stale board says since when

def test_stale_sportsbook_board_carries_its_newest_quote_time(monkeypatch):
    now = time.time()
    seen = now - 2000                                                   # older than Bovada's fixed 900 s
    quote = {"platform": "bovada", "line": 20.5, "seen_at": wb._iso(seen), "over": 1.9, "under": 1.9}
    monkeypatch.setattr(wb, "records", lambda srv, sport: ([], {"index": {}, "props": {}}))
    monkeypatch.setattr(wb, "display_book_quotes", lambda s, pid: ([(("bovada", "e", "p", "pts", "game", 20.5), quote, {})], {}))
    monkeypatch.setattr(wb, "reader", lambda srv, sport, s: None)
    st, doc = wb.build(None, "nba", "bovada", now=now)
    assert st == 200 and doc["feed"]["state"] == "stale" and doc["records"] == []
    assert doc["feed"]["at"] == wb._iso(seen)                          # was None: the tab could not say since when
    assert doc["coverage"]["stale"] == 1


def test_fresh_sportsbook_board_keeps_its_time(monkeypatch):
    now = time.time()
    quote = {"platform": "bovada", "line": 20.5, "seen_at": wb._iso(now - 60), "over": 1.9, "under": 1.9}
    monkeypatch.setattr(wb, "records", lambda srv, sport: ([], {"index": {}, "props": {}}))
    monkeypatch.setattr(wb, "display_book_quotes", lambda s, pid: ([(("bovada", "e", "p", "pts", "game", 20.5), quote, {})], {}))
    monkeypatch.setattr(wb, "reader", lambda srv, sport, s: None)
    monkeypatch.setattr(wb, "_recs_of", lambda s, props, x: [])
    st, doc = wb.build(None, "nba", "bovada", now=now)
    assert doc["feed"]["state"] == "ok" and doc["feed"]["at"] == wb._iso(now - 60)


# ------------------------------------------------------------------------------------------------ health-9: diagnostics off the request

def _wait_build():
    for _ in range(500):
        t = server._DIAG_BUILD.get("thread")
        if t is None or not t.is_alive():
            return
        time.sleep(0.01)


def test_diagnostics_older_copy_is_answered_at_once_and_rebuilt_behind(site, monkeypatch):  # noqa: F811
    import diagnostics
    monkeypatch.setattr(server, "ADMIN_TOKEN", "tok123")
    monkeypatch.setattr(server, "_DIAG", {"data": {"cohorts": {}, "n": 1}, "at": time.time() - 3600})
    gate, calls = threading.Event(), []

    def slow(pl, batches=(), now=None):
        calls.append(1)
        gate.wait(5)
        return {"cohorts": {}, "n": 2}
    monkeypatch.setattr(diagnostics, "build_from_log", slow)
    monkeypatch.setattr(server.slip_batches, "read", lambda: [])
    t0 = time.time()
    h = get("/admin/diagnostics.json", headers={"X-Admin-Token": "tok123"})
    assert time.time() - t0 < 2 and h.code == 200
    b = h.body()
    assert b["n"] == 1 and b["cache_age_s"] >= 3600 and b["rebuilding"] is True
    get("/admin/diagnostics.json", headers={"X-Admin-Token": "tok123"})
    assert len(calls) == 1                                              # one build at a time
    gate.set()
    _wait_build()
    b = get("/admin/diagnostics.json", headers={"X-Admin-Token": "tok123"}).body()
    assert b["n"] == 2 and b["cache_age_s"] < 5 and b["rebuilding"] is False


def test_diagnostics_first_read_says_it_is_building(site, monkeypatch):  # noqa: F811
    import diagnostics
    monkeypatch.setattr(server, "ADMIN_TOKEN", "tok123")
    monkeypatch.setattr(server, "_DIAG", {})
    monkeypatch.setattr(server, "DIAG_FIRST_WAIT_S", 0.2)
    gate = threading.Event()
    monkeypatch.setattr(diagnostics, "build_from_log", lambda pl, batches=(), now=None: gate.wait(5) and {"cohorts": {}, "n": 7})
    monkeypatch.setattr(server.slip_batches, "read", lambda: [])
    h = get("/admin/diagnostics.json", headers={"X-Admin-Token": "tok123"})
    assert h.code == 202 and h.body()["building"] is True and "being built" in h.body()["error"]
    gate.set()
    _wait_build()
    h = get("/admin/diagnostics.json", headers={"X-Admin-Token": "tok123"})
    assert h.code == 200 and h.body()["n"] == 7


def test_diagnostics_needs_the_admin_token(site, monkeypatch):  # noqa: F811
    monkeypatch.setattr(server, "ADMIN_TOKEN", "tok123")
    assert get("/admin/diagnostics.json").code == 404


# ------------------------------------------------------------------------------------------------ health-12: recent 5xx, admin only

def test_recent_5xx_names_the_path_without_its_query(site, monkeypatch):  # noqa: F811
    monkeypatch.setattr(server, "ADMIN_TOKEN", "tok123")
    monkeypatch.setattr(server, "RECENT_5XX", server.collections.deque(maxlen=server.RECENT_5XX_MAX))
    from tests.test_audit13_site import H
    h = H("/api/upgrade/book-lines?token=secret&x=1")
    h.command = "GET"
    h._t0 = time.time()
    h.send(503, {"error": "book_lines_unavailable"})
    h.send(200, {"ok": True})
    rows = list(server.RECENT_5XX)
    assert len(rows) == 1 and rows[0]["path"] == "/api/upgrade/book-lines" and rows[0]["status"] == 503
    assert rows[0]["error"] == "book_lines_unavailable" and rows[0]["method"] == "GET"
    assert "secret" not in json.dumps(rows)
    t = get("/admin/timings", headers={"X-Admin-Token": "tok123"}).body()
    assert t["recent_5xx"][-1]["path"] == "/api/upgrade/book-lines"
    assert {"recent", "built", "shared", "failed", "warm"} <= set(t["generate"])     # Auto-build times, audit 2026-12-17
    assert "recent_5xx" not in json.dumps(get("/health").body())


def test_recent_5xx_is_bounded(monkeypatch):
    monkeypatch.setattr(server, "RECENT_5XX", server.collections.deque(maxlen=server.RECENT_5XX_MAX))
    for i in range(server.RECENT_5XX_MAX + 20):
        server.note_5xx("GET", f"/api/x{i}?a=b", 500, b'{"error": "Something went wrong (ref abc123)"}')
    assert len(server.RECENT_5XX) == server.RECENT_5XX_MAX
    assert server.RECENT_5XX[-1]["path"] == f"/api/x{server.RECENT_5XX_MAX + 19}"
    server.note_5xx("GET", None, 500, object())                         # never raises


# ------------------------------------------------------------------------------------------------ health-16: public /health

def test_public_health_is_up_and_commit_only(site, monkeypatch):  # noqa: F811
    monkeypatch.setattr(server, "ADMIN_TOKEN", "tok123")
    monkeypatch.setenv("RENDER_GIT_COMMIT", "b" * 40)
    monkeypatch.delenv("SCOUT_HEALTH_FULL_PUBLIC", raising=False)
    h = get("/health")
    assert h.code == 200
    assert set(h.body()) == {"ok", "commit", "preload", "warm_start"} and h.body()["commit"] == "b" * 40
    full = get("/health", headers={"X-Admin-Token": "tok123"}).body()
    assert full["ok"] is True and full["commit"] == "b" * 40 and "diagnostics" in full
    monkeypatch.setenv("SCOUT_HEALTH_FULL_PUBLIC", "1")                 # rollback: the whole document for everyone
    doc = get("/health").body()
    assert set(doc) != {"ok", "commit", "preload", "warm_start"} and "diagnostics" in doc
