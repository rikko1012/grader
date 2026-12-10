"""700 members at once on the routes the QA 2026-12-10 books fixes touch, every flag on: /me (graded DFS books), the FanDuel tab
(bt-1210: the All board's own record of each book line, else po-1204's age hold), the Sleeper tab, /book-lines (kept counts named)
and market-edge (Sleeper / Dabble reads on the card's Books and lines rows). No 5xx, one shared build per (sport, book) per window
(single flight), and no provider or sports-service request from any member. Fixture data only."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import book_providers as bp
import workspace_books as wb
import workspace_market_edge as wme
import workspace_sports
from tests.test_market_edge import board  # noqa: F401
from tests.test_market_edge_load700 import _send
from tests.test_workspace_api import env, API  # noqa: F401


@pytest.fixture
def big_queue(monkeypatch):
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def test_700_members_at_once(big_queue, env, board, monkeypatch):
    import whop_auth
    for k in ("SCOUT_MARKET_EDGE", "SCOUT_BOOK_FANDUEL", "SCOUT_BOOK_SLEEPER", "SCOUT_DFS_SLEEPER", "SCOUT_BOOK_LINES"):
        monkeypatch.setenv(k, "1")
    monkeypatch.delenv("SCOUT_BOOK_TAB_OWN", raising=False)
    monkeypatch.setattr(workspace_sports, "on", lambda h, q, owner: True)
    monkeypatch.setattr(bp, "start", lambda d: False)
    calls = []
    monkeypatch.setattr(bp, "http_get", lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(AssertionError("no member request may reach a provider")))
    bp.state("sleeper").update(at=time.time(), offers=[])
    per_key, lock = {}, threading.Lock()
    real_b, real_e = wb.build, wme.build

    def count(name, fn):
        def run(*a, **k):
            with lock:
                per_key[(name,) + tuple(a[1:])] = per_key.get((name,) + tuple(a[1:]), 0) + 1
            time.sleep(0.05)
            return fn(*a, **k)
        return run
    monkeypatch.setattr(wb, "build", count("books", real_b))
    monkeypatch.setattr(wme, "build", count("edge", real_e))
    paths = ["me", "book-board?sport=nba&book=fanduel", "book-board?sport=cs2&book=sleeper", "book-lines", "market-edge?sport=nba"]
    codes = []

    def member(i):
        return [_send(env.port, API + p, f"{whop_auth.COOKIE}=good-m{i}") for p in paths]
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=700) as ex:
        for r in ex.map(member, range(700)):
            codes.extend(r)
    took = time.time() - t0
    assert codes.count(200) == len(codes), {c: codes.count(c) for c in set(codes)}
    assert per_key and max(per_key.values()) <= 2, per_key                             # one shared build per key per window
    assert not calls
    assert took < 120, took
    st, doc = wb.build(None, "nba", "fanduel")                  # the tab the members read answers (own-record joins: test_qa_books_1210)
    assert st == 200 and "coverage" in doc, doc
