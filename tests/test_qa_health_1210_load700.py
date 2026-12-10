"""qa-health-1210: 700 members at once on the routes this release changes.

health-5  book-lines past its 30 s window: every member gets the last count at once (no one waits for the rebuild that walks
          every book board) and ONE background build replaces it
health-16 the public /health: 700 reads, all 200, up / commit only (no memory, process or ops detail)
No 5xx. Fixture upstreams only."""
import gzip
import http.client
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import book_providers as bp
import server
import workspace_api
import workspace_books as wb
from tests.test_workspace_api import env, API  # noqa: F401


@pytest.fixture
def big_queue(monkeypatch):
    """As the running server sets it (server.py __main__): hundreds of connections may wait to be accepted."""
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def _sleeper(now):
    return [{"provider": "sleeper", "book": "sleeper", "sport": "cs2", "raw_stat": "kills_maps_1_2", "stat": "kills", "period": "maps12",
             "subject_id": "7", "player": "vargo", "player_norm": "vargo", "team": "Halcyon", "team_norm": "halcyon", "game_id": "g",
             "line": 38.5, "over": {"offered": True, "payout": 1.8, "price": None}, "under": {"offered": True, "payout": 1.76, "price": None},
             "source_at": now - 60, "observed_at": now}]


def _run(env, paths, n=700, headers=None):
    def member(i):
        import whop_auth
        out = []
        c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=60)
        try:
            for p in paths:
                t0 = time.time()
                c.request("GET", p, headers={"Cookie": f"{whop_auth.COOKIE}=good-m{i}", "Accept-Encoding": "gzip", **(headers or {})})
                r = c.getresponse()
                body = r.read()
                out.append((r.status, time.time() - t0, body, r.getheader("Content-Encoding")))
        finally:
            c.close()
        return out
    rows = []
    with ThreadPoolExecutor(max_workers=n) as ex:
        for r in ex.map(member, range(n)):
            rows.extend(r)
    return rows


def test_700_members_get_the_last_book_count_while_one_build_replaces_it(big_queue, env, monkeypatch):
    monkeypatch.setenv("SCOUT_BOOK_SLEEPER", "1")
    bp.reset(); wb.reset()
    monkeypatch.setattr(bp, "start", lambda d: False)
    monkeypatch.setattr(bp, "http_get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no member request may reach a provider")))
    bp.state("sleeper").update(at=time.time(), offers=_sleeper(time.time()))
    first = _run(env, [API + "book-lines"], n=1)
    assert first[0][0] == 200
    # the count's 30 s window ran out; the next build is slow (every book board, DraftKings NBA alone is a 16 MB build live)
    builds, lock = [], threading.Lock()
    real = wb.open_lines

    def slow(*a, **k):
        with lock:
            builds.append(a[1:3])
        time.sleep(3.0)
        return real(*a, **k)
    monkeypatch.setattr(wb, "open_lines", slow)
    keys = [k for k in server._RESULTS if isinstance(k, tuple) and k and k[0] == "ws_book_lines"]
    assert keys
    for k in keys:
        v = server._RESULTS[k]
        server._RESULTS[k] = (v[0] - workspace_api.BOOK_LINES_TTL - 1,) + tuple(v[1:])
    t0 = time.time()
    rows = _run(env, [API + "book-lines"])
    took = time.time() - t0
    codes = [r[0] for r in rows]
    assert codes.count(200) == 700, {c: codes.count(c) for c in set(codes)}
    assert max(r[1] for r in rows) < 3.0, max(r[1] for r in rows)       # nobody waited for the 3 s rebuild
    # audit-books-1210: every answer carries the Sportsbooks coverage table's keys (feed state + last read, kind + priced sports)
    for st, _t, body, enc in rows[:50] + rows[-50:]:
        d = json.loads(gzip.decompress(body) if enc == "gzip" else body)
        assert d["feeds"]["sleeper"]["cs2"]["state"] == "ok" and d["feeds"]["sleeper"]["cs2"]["at"], d
        assert d["about"]["sleeper"] == {"group": "pickem", "priced": []}, d
    per_book_sport = {}
    for b in builds:
        per_book_sport[b] = per_book_sport.get(b, 0) + 1
    assert per_book_sport and max(per_book_sport.values()) == 1, per_book_sport    # one background build, not one per member
    assert took < 120, took


def test_700_public_health_reads_are_up_and_commit_only(big_queue, env, monkeypatch):
    monkeypatch.setenv("RENDER_GIT_COMMIT", "c" * 40)
    monkeypatch.delenv("SCOUT_HEALTH_FULL_PUBLIC", raising=False)
    rows = _run(env, ["/health"])
    assert [r[0] for r in rows].count(200) == 700
    import gzip
    docs = [json.loads(gzip.decompress(r[2]) if r[3] == "gzip" else r[2]) for r in rows]
    assert all(set(d) == {"ok", "commit", "preload", "warm_start"} and d["commit"] == "c" * 40 for d in docs)
    assert server.STATS["errors_5xx"] == 0 or not [r for r in server.RECENT_5XX if r["path"] == "/health"]
