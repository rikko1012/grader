"""ns-sweep-1212 (production bug sweep of f08a9ae3), web side: a new-sport book never says 'ok' while its rows are 0.

Live 2026-12-12: CBB PrizePicks 1,073 -> 0 rows (Valorant 19 -> 0) once the quotes passed QUOTE_MAX_AGE_S, while the board's feed
for that book still read 'ok'. Now: every row of a book aged out -> 'stale' since its newest read (the hub's "Lines older than ...
stay off the board until the next good read"); no row at all -> 'empty'. Plus the 700-members-at-once board read at that moment.
Fixture data only; the sports service is the real member.py over a tmp root (test_workspace_newsports_1211's ns fixture)."""
import gzip
import http.client
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

import whop_auth
import workspace_newsports as wn
from sports.new_sports import member
from sports.tests import test_new_sports_member_1211 as S
from tests.test_workspace_all_sports import API, env  # noqa: F401  (env is the fixture)
from tests.test_workspace_newsports_1211 import SW, board, fresh, ns, offer, publish  # noqa: F401  (ns is the fixture)


def now():
    return datetime.now(timezone.utc)


@pytest.fixture
def aged(ns, monkeypatch):
    """A CBB-shaped board of WNBA rows (PrizePicks + Underdog) whose quotes are 280 s old when published; the clock of the web side
    then moves 40 s on, past QUOTE_MAX_AGE_S (300 s) for every row, inside the snapshot's own 180 s life."""
    monkeypatch.setenv(SW["wnba"], "1")
    seen = now() - timedelta(seconds=280)
    pp = [offer("wnba", f"p{i}", seen=seen, line=10.5 + i) for i in range(5)]
    publish(ns, monkeypatch, "wnba", pp)
    st, b = board(ns, "wnba")
    assert st == 200 and len(b["records"]) == 5 and b["feeds"]["prizepicks"]["state"] == "ok", b.get("feeds")
    real = time.time
    monkeypatch.setattr(wn.time, "time", lambda: real() + 40)
    fresh()
    ns.seen = seen
    return ns


def test_book_whose_rows_all_aged_out_is_stale_never_ok(aged):
    st, b = board(aged, "wnba")
    assert st == 200 and b["records"] == []
    f = b["feeds"]["prizepicks"]
    assert f["state"] == "stale", f                                     # f08a9ae3: 'ok' with 0 rows
    assert abs(datetime.fromisoformat(f["at"]).timestamp() - aged.seen.timestamp()) < 1   # since its newest read
    assert wn._SNAP["wnba"]["left"].get("expired") == 5


def test_member_side_feed_is_stale_when_every_quote_of_a_fresh_file_is_too_old(tmp_path):
    S.clock()
    o = S.offer(oid="old", seen=S.NOW - timedelta(seconds=member.QUOTE_MAX_AGE_S + 30))
    S.offers_file(tmp_path, "wnba", [o])                                  # the file itself is 40 s old: fresh
    S.put(tmp_path, S.receipt(o))
    doc = member.build(tmp_path, "wnba", env={}, now=S.iso(S.NOW))
    assert doc["rows"] == [] and doc["counts"].get("quote_stale") == 1
    assert doc["feeds"]["prizepicks"] == {"state": "stale", "at": S.iso(S.NOW - timedelta(seconds=member.QUOTE_MAX_AGE_S + 30))}
    fresh_o = S.offer(oid="new")
    S.offers_file(tmp_path, "wnba", [o, fresh_o])                         # one current quote: the feed is ok
    assert member.build(tmp_path, "wnba", env={}, now=S.iso(S.NOW))["feeds"]["prizepicks"]["state"] == "ok"


def test_book_with_no_rows_at_all_is_empty_not_ok(ns, monkeypatch):
    monkeypatch.setenv(SW["wnba"], "1")
    publish(ns, monkeypatch, "wnba", [offer("wnba", "w1")])
    S.offers_file(ns.root, "wnba", [], platform="underdog")              # Underdog lists nothing for this sport
    monkeypatch.setenv(member.SNAPSHOT_ENV, "1")
    assert member.run(ns.root, sports=["wnba"])["sports"]["wnba"]["status"] == "ok"
    fresh()
    st, b = board(ns, "wnba")
    assert st == 200 and len(b["records"]) == 1
    assert b["feeds"]["prizepicks"]["state"] == "ok" and b["feeds"]["underdog"]["state"] == "empty", b["feeds"]


@pytest.fixture
def big_queue(monkeypatch):
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def test_700_members_read_the_new_sport_board_at_the_aged_out_moment(big_queue, aged, monkeypatch):
    """700 members at once, the moment every row ages out: no 5xx, ONE snapshot build for the crowd, every answer the same
    stale feed and no row."""
    n, lock, real = [0], threading.Lock(), wn._build

    def build(*a, **k):
        with lock:
            n[0] += 1
        time.sleep(0.05)                                                  # slow: the crowd must wait for this one build
        return real(*a, **k)
    monkeypatch.setattr(wn, "_build", build)
    fresh()

    def one(i):
        c = http.client.HTTPConnection("127.0.0.1", aged.port, timeout=120)
        try:
            t0 = time.perf_counter()
            c.request("GET", API + "board?sport=wnba", headers={"Cookie": f"{whop_auth.COOKIE}=good-m{i}", "Accept-Encoding": "gzip"})
            r = c.getresponse()
            raw = r.read()
            if r.getheader("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return r.status, time.perf_counter() - t0, raw
        finally:
            c.close()
    with ThreadPoolExecutor(max_workers=700) as ex:
        res = list(ex.map(one, range(700)))
    codes = [st for st, _, _ in res]
    assert not [c for c in codes if c >= 500], sorted(set(codes))
    ok = [json.loads(raw) for st, _, raw in res if st == 200]
    assert len(ok) == 700, sorted(set(codes))
    assert n[0] == 1, n[0]
    assert all(b["records"] == [] and b["feeds"]["prizepicks"]["state"] == "stale" for b in ok)
    lat = sorted(dt for _, dt, _ in res)
    print(f"700 board reads: p50 {lat[350]:.3f}s p95 {lat[665]:.3f}s max {lat[-1]:.3f}s, builds {n[0]}")
