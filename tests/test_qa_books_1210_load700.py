"""700 members at once on the routes the QA 2026-12-10 books fixes touch, every flag on: /me (graded DFS books, books-12), the
FanDuel tab (bt-1210: the All board's own record of each book line, else po-1204's age hold), the Sleeper tab, the DraftKings tab
(books-5: no-odds lines left off), /book-lines (books-3: kept counts named) and market-edge (books-4: Sleeper's own read on the
card's Books and lines rows). No 5xx, one shared build per (sport, book) per window (single flight), no provider or sports-service
request from any member, and the changed code ran on what the members read. Fixture data only."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import book_providers as bp
import workspace_books as wb
import workspace_game_books
import workspace_market_edge as wme
import workspace_sports
from tests.test_market_edge_load700 import _send
from tests.test_phase4_browser import offer
from tests.test_qa_books_1210 import srec, snap
from tests.test_workspace_api import env, API  # noqa: F401


@pytest.fixture
def big_queue(monkeypatch):
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def _nba(now):
    """An NBA board: a PrizePicks row whose FanDuel line has the board's own FanDuel record (own_record), and a second FanDuel quote
    at another line with no record of its own, last read 40 minutes ago (po-1204 price-age hold)."""
    pp = srec("prizepicks", 23.5, p=0.537, grade="C", rid="pp1", seen=now - 60)
    fd = srec("fanduel", 23.5, p=0.565, grade="B", rid="fd-own", seen=now - 60)
    for r in (pp, fd):                     # 100 h out on this clock: the ladder's far rung (a 40-min quote is not yet stale)
        r["event"].update(start_utc=wb._iso(now + 100 * 3600), lock_utc=wb._iso(now + 100 * 3600))
    old = {"platform": "fanduel", "line": 24.5, "over": 1.9, "under": 1.85, "seen_at": wb._iso(now - 40 * 60), "variant": "main"}
    return [pp, fd], snap(pp, own=[fd], book_quotes=[old])


def _get(port, path, cookie):
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    try:
        c.request("GET", API + path, headers={"Cookie": cookie})
        r = c.getresponse()
        return r.status, json.loads(r.read() or b"{}")
    finally:
        c.close()


def _lists(o, key):
    if isinstance(o, dict):
        for k, v in o.items():
            if k == key and isinstance(v, list):
                yield v
            yield from _lists(v, key)
    elif isinstance(o, list):
        for v in o:
            yield from _lists(v, key)


def test_700_members_at_once(big_queue, env, monkeypatch):
    import whop_auth
    for k in ("SCOUT_MARKET_EDGE", "SCOUT_BOOK_FANDUEL", "SCOUT_BOOK_SLEEPER", "SCOUT_DFS_SLEEPER", "SCOUT_BOOK_LINES",
              "SCOUT_BOOK_DRAFTKINGS", "SCOUT_WORKSPACE_V2", "SCOUT_PARITY_PLAYS"):
        monkeypatch.setenv(k, "1")
    monkeypatch.delenv("SCOUT_BOOK_TAB_OWN", raising=False)
    monkeypatch.setattr(workspace_sports, "on", lambda h, q, owner: True)
    monkeypatch.setattr(bp, "start", lambda d: False)
    bp.reset(); wb.reset()
    calls = []
    monkeypatch.setattr(bp, "http_get", lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(AssertionError("no member request may reach a provider")))
    now = time.time()
    nba_recs, nba_snap = _nba(now)
    real_records, real_reader = wb.records, wb.reader
    monkeypatch.setattr(wb, "records", lambda srv, sport: (nba_recs, nba_snap) if sport == "nba" else real_records(srv, sport))
    monkeypatch.setattr(wb, "reader", lambda srv, sport, s_: None if sport == "nba" else real_reader(srv, sport, s_))
    dk_doc = {"league": "nba", "events": [{"id": "espn:1", "start_utc": wb._iso(now + 3 * 3600), "reference_props": [
        {"player_id": "301", "player": "Karl Anders", "market": "points", "period": "game", "line": 20.5, "kind": "line",
         "revision_id": 9, "seen_at": wb._iso(now - 60), "reported_prices": []}]}]}
    monkeypatch.setattr(workspace_game_books, "shared",
                        lambda srv, lg: (200, json.dumps(dk_doc if lg == "nba" else {"league": lg, "events": []}).encode()))
    bp.state("sleeper").update(at=now, offers=[offer("vargo", "Halcyon", 38.5), offer("brandr", "Norrland", 33.5, sid="2")])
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
    paths = ["me", "book-board?sport=nba&book=fanduel", "book-board?sport=cs2&book=sleeper", "book-board?sport=nba&book=draftkings",
             "book-lines", "market-edge?sport=cs2"]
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
    # the changed code ran on what the members read (the shared builds, read back)
    me = f"{whop_auth.COOKIE}=good-m1"
    st, fd = _get(env.port, "book-board?sport=nba&book=fanduel", me)
    assert st == 200 and fd["coverage"].get("own_record", 0) >= 1 and fd["coverage"].get("price_old", 0) >= 1, fd["coverage"]
    st, sl = _get(env.port, "book-board?sport=cs2&book=sleeper", me)
    assert st == 200 and len(sl["records"]) == 2
    st, dk = _get(env.port, "book-board?sport=nba&book=draftkings", me)
    assert st == 200 and dk["records"] == []
    st, edge = _get(env.port, "market-edge?sport=cs2", me)
    assert st == 200 and any(len(row) == 6 and isinstance(row[5], dict) for bk in _lists(edge, "bk") for row in bk), "no Sleeper read rode on a bk row"
