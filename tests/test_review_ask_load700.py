"""ra-1210: 700 members at once on the review request routes (GET + POST /api/upgrade/review-ask) and on the CS2 page that carries
its script. Every answer is 200; a member's answer is read from the databases at most once (a busy cold read answers {"ask": false},
is never cached and reads again next time); the second wave is served from memory with no database read at all; 700 simultaneous
"Not now" presses all land (one writer, group commits) and every member is then quiet; the page with the script is built once.
Fixture upstreams only (no network)."""
import gzip
import hashlib
import http.client
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

import review_ask
import server
import whop_auth
import workspace_api
from tests.test_workspace_all_sports import env  # noqa: F401

N = 700
API = "/api/upgrade/review-ask"


@pytest.fixture
def big_queue(monkeypatch):
    """As the running server sets it (server.py __main__): hundreds of connections may wait to be accepted."""
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def seed_all(n):
    """One won 2-leg slip per member m0..m{n-1}, as Track and the settler write them (one writer op)."""
    st = workspace_api.store()
    t = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat(timespec="seconds")
    s = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds")

    def op(con):
        for i in range(n):
            m = workspace_api.member_key(f"whop:m{i}")
            sid = f"slip{i}"
            con.execute("INSERT INTO slips(slip_id, member, tracked_at, platform, entry_type, sports, legs, rules_version, checks, scratch) "
                        "VALUES(?,?,?,?,?,?,?,?,?,0)", (sid, m, t, "prizepicks", "power", '["cs2"]', 2, "r1", "null"))
            for leg in range(2):
                rid = f"{sid}-{leg}"
                con.execute("INSERT INTO receipts(receipt_id, member, slip_id, leg_no, tracked_at, sport, platform, row_id, offer_rev, side, line, "
                            "line_type, pick_id, forecast_id, match_slug, match_id, match_key, nick, prop, scope, start_utc, model_version, scratch, payload, settle_key) "
                            "VALUES(?,?,?,?,?,'cs2','prizepicks',?,'r','over',38.5,'standard',?,'f','ms',NULL,?,'nick','kills','12',NULL,'perf',0,'{}',NULL)",
                            (rid, m, sid, leg, t, f"pp:{i}:{leg}", 10_000 + i * 2 + leg, f"mk{i}"))
                con.execute("INSERT INTO settlements(receipt_id, revision, result, actual, recorded_at) VALUES(?,1,'hit',40,?)", (rid, s))
            st._bump(con, m)
    st.submit(op, wait=60)


def wave(port, method="GET", body=None):
    def one(i):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
        try:
            h = {"Cookie": f"{whop_auth.COOKIE}=good-m{i}"}
            data = None
            if body is not None:
                data = json.dumps(dict(body, slip_id=f"slip{i}")).encode()
                h.update({"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"})
            c.request(method, API, body=data, headers=h)
            r = c.getresponse()
            return i, r.status, json.loads(r.read())
        finally:
            c.close()
    with ThreadPoolExecutor(N) as ex:
        return list(ex.map(one, range(N)))


def test_700_members_ask_dismiss_and_read_each_answer_once(big_queue, env, monkeypatch):    # noqa: F811
    monkeypatch.setenv("SCOUT_REVIEW_ASK", "1")
    review_ask.reset()
    seed_all(N)
    reads, lock = [0], threading.Lock()
    real = review_ask.read_member

    def counted(*a, **k):
        out = real(*a, **k)                                                   # a read that finished (a busy one raises: uncached)
        with lock:
            reads[0] += 1
        return out
    monkeypatch.setattr(review_ask, "read_member", counted)

    first = wave(env.port)
    assert all(st == 200 for _, st, _ in first), sorted({st for _, st, _ in first})
    won = {i for i, _, d in first if d == {"ask": True, "kind": "won", "slip_id": f"slip{i}", "href": "/reviews#write"}}
    assert all(d == {"ask": False} for i, _, d in first if i not in won)      # a busy cold read: no ask this time
    print(f"\nreview-ask first wave: {len(won)}/{N} answered from a cold read, the rest busy (uncached)")
    assert len(won) >= N * 0.5, len(won)
    assert reads[0] == len(won)                                               # one read per member answered

    # every member asks again: the answered ones from memory, the busy ones read once now (a few waves at most)
    answered = set(won)
    for _ in range(4):
        if len(answered) == N:
            break
        more = wave(env.port)
        assert all(st == 200 for _, st, _ in more)
        assert all(d["ask"] is True and d["slip_id"] == f"slip{i}" for i, _, d in more if i in answered)
        answered |= {i for i, _, d in more if d.get("ask")}
        assert reads[0] == len(answered)                                      # never a second read for an answered member
    assert len(answered) == N, N - len(answered)

    # and again: every answer is in memory - no database read at all
    def boom(*a, **k):
        raise AssertionError("database read on a cached answer")
    monkeypatch.setattr(review_ask, "read_member", boom)
    errors = review_ask.STATS["errors"]
    cached = wave(env.port)
    assert all(st == 200 and d.get("ask") is True for _, st, d in cached)
    assert review_ask.STATS["errors"] == errors

    # 700 "Not now" presses at once: every one lands
    monkeypatch.setattr(review_ask, "read_member", counted)
    presses = wave(env.port, "POST", {"action": "dismiss"})
    assert all(st == 200 and d == {"ok": True} for _, st, d in presses), sorted({(st, json.dumps(d)) for _, st, d in presses})[:5]
    quiet = wave(env.port)
    assert all(st == 200 and d == {"ask": False} for _, st, d in quiet)
    st = workspace_api.store()
    assert all(st.get_state(workspace_api.member_key(f"whop:m{i}"))["prefs"]["reviewAsk"]["dismissed_at"] for i in range(0, N, 50))
    review_ask.reset()


def test_700_members_get_the_page_with_the_script_built_once(big_queue, env, monkeypatch):    # noqa: F811
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    monkeypatch.setenv("SCOUT_REVIEW_ASK", "1")
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: bool(v and v.startswith("good-")))
    sets, lock = [0], threading.Lock()

    class Memo(dict):
        def __setitem__(self, k, v):
            with lock:
                sets[0] += 1
            super().__setitem__(k, v)
    monkeypatch.setattr(server, "_ASK_MEMO", Memo())

    def member(i):
        c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=120)
        try:
            c.request("GET", "/" if i % 2 else "/upgrade/review-ask.js", headers={"Cookie": f"{whop_auth.COOKIE}=good-p{i}", "Accept-Encoding": "gzip"})
            r = c.getresponse()
            raw = r.read()
            if i == 1:
                page[0] = gzip.decompress(raw) if r.getheader("Content-Encoding") == "gzip" else raw
            return i % 2, r.status, hashlib.sha256(raw).hexdigest()
        finally:
            c.close()

    page = [b""]
    with ThreadPoolExecutor(N) as ex:
        res = list(ex.map(member, range(N)))
    assert all(s == 200 for _, s, _ in res), sorted({s for _, s, _ in res})
    assert page[0].count(b'<script src="/upgrade/review-ask.js" defer></script>') == 1
    assert len({h for k, _, h in res if k}) == 1 and len({h for k, _, h in res if not k}) == 1     # identical bytes per route
    assert sets[0] == 1, sets[0]
