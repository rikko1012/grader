"""audit-nbacap-1210 under load: 700 members at once on the NBA board over its row cap, the Bovada tab (with its loaded / available
count) and the first two pages of Bovada's left-out rows (book-board ?cursor=). No 5xx, the main board stays at MAX_RECORDS, one
shared build per (sport, book, cursor) per window (single flight), one Sports board build for everyone, and each page is the
changed code's answer. Fixture data only (a ~14,000-quote synthetic NBA slate, as the audited one)."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import book_providers as bp
import whop_auth
import workspace_books as wb
import workspace_sports
from tests.test_audit_nbacap_1210 import _with_bare
from tests.test_market_edge_load700 import _send
from tests.test_qa_books_1210_load700 import _get
from tests.test_workspace_api import env, API  # noqa: F401


@pytest.fixture
def big_queue(monkeypatch):
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def test_700_members_at_once(big_queue, env, monkeypatch):
    for k in ("SCOUT_BOOK_BOVADA", "SCOUT_BOOK_FANDUEL", "SCOUT_WORKSPACE_V2"):
        monkeypatch.setenv(k, "1")
    monkeypatch.delenv("SCOUT_BOOK_TAB_OWN", raising=False)
    monkeypatch.setattr(workspace_sports, "on", lambda h, q, owner: True)
    monkeypatch.setattr(bp, "start", lambda d: False)
    bp.reset(); wb.reset(); workspace_sports.reset()
    n = workspace_sports.MAX_RECORDS // 17 + 400
    head, more = _with_bare(n_props=n, n_bare=200)
    blobs = {"primary": json.dumps(head), "more": json.dumps(more), "view": json.dumps({"rows": {}})}
    sports_calls, lock = [], threading.Lock()

    def call(srv, path, query=None, etag=None, timeout=None):
        with lock:
            sports_calls.append((path, (query or {}).get("part")))
        if path != "/api/sports/board":
            raise workspace_sports.Down("fixture")
        return json.loads(blobs[query["part"]]), "e-" + query["part"]
    monkeypatch.setattr(workspace_sports, "call", call)
    monkeypatch.setattr(wb, "reader", lambda srv, sport, s_: None)
    per_key = {}
    real_b, real_c = wb.build, wb.build_cut_page

    def count(name, fn):
        def run(*a, **k):
            with lock:
                per_key[(name,) + tuple(a[1:4])] = per_key.get((name,) + tuple(a[1:4]), 0) + 1
            return fn(*a, **k)
        return run
    monkeypatch.setattr(wb, "build", count("books", real_b))
    monkeypatch.setattr(wb, "build_cut_page", count("cut", real_c))
    paths = ["board?sport=nba", "book-board?sport=nba&book=bovada", "book-board?sport=nba&book=bovada&cursor=0",
             f"book-board?sport=nba&book=bovada&cursor={wb.CUT_PAGE}"]
    codes = []

    def member(i):
        return [_send(env.port, API + p, f"{whop_auth.COOKIE}=good-m{i}") for p in paths]
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=700) as ex:
        for r in ex.map(member, range(700)):
            codes.extend(r)
    took = time.time() - t0
    assert codes.count(200) == len(codes), {c: codes.count(c) for c in set(codes)}
    assert per_key and max(per_key.values()) <= 2, per_key          # one shared build per key per window
    builds = sum(1 for p, part in sports_calls if part == "primary")
    assert builds <= 2, builds                                       # one Sports board build for 700 members
    assert took < 180, took
    me = f"{whop_auth.COOKIE}=good-m1"
    st, board = _get(env.port, "board?sport=nba", me)
    assert st == 200 and len(board["records"]) == workspace_sports.MAX_RECORDS and board["omitted"]["records"] > 0
    st, tab = _get(env.port, "book-board?sport=nba&book=bovada", me)
    assert st == 200 and tab["cut"]["available"] > tab["cut"]["loaded"] == len(tab["records"])
    st, p0 = _get(env.port, "book-board?sport=nba&book=bovada&cursor=0", me)
    assert st == 200 and len(p0["records"]) == wb.CUT_PAGE and p0["cut"]["next"] == wb.CUT_PAGE
    st, p1 = _get(env.port, f"book-board?sport=nba&book=bovada&cursor={wb.CUT_PAGE}", me)
    assert st == 200 and p1["records"] and not ({r["offer"]["offer_id"] for r in p0["records"]} & {r["offer"]["offer_id"] for r in p1["records"]})
    st, bad = _get(env.port, "book-board?sport=nba&book=bovada&cursor=-1", me)
    assert st == 400
