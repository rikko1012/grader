"""soccer-collapse-1201: 700 members at once on the soccer board and a soccer line card through the real server.Handler while the
sports answer swings between the full board and a collapsed one (the coverage watch runs on every shared rebuild). No 5xx, the
sports board read stays shared (never per member), the watch records the drops. Fixture upstream only (no network)."""
import http.client
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import server
import whop_auth
import workspace_api
import workspace_expansion as we
import workspace_sports
from tests.test_workspace_all_sports import env, API  # noqa: F401
from tests.test_soccer_collapse_watch_1201 import doc


@pytest.fixture
def big_queue(monkeypatch):
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def test_700_members_on_the_soccer_board_while_it_collapses_and_recovers(big_queue, env, monkeypatch):
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    we.reset()
    we._WATCH.clear()
    full, cut = doc(n=120), doc(n=120, keep_offers=20)
    box = {"doc": full, "reads": 0}
    lock = threading.Lock()
    original = workspace_sports.call

    def call(srv, path, query=None, **kw):
        if path == "/api/sports/expansion/board":
            with lock:
                box["reads"] += 1
            time.sleep(0.05)                                   # a real round trip: concurrent members must share it
            return box["doc"], None
        return original(srv, path, query, **kw)
    monkeypatch.setattr(workspace_sports, "call", call)
    c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=60)
    c.request("GET", API + "board?sport=soccer", headers={"Cookie": f"{whop_auth.COOKIE}=good-owner"})
    r = c.getresponse(); first = json.loads(r.read()); c.close()
    assert r.status == 200 and len(first["records"]) == 120, first.get("coverage")
    rid = first["records"][0]["offer"]["offer_id"]
    paths = ["board?sport=soccer", f"line?sport=soccer&book=prizepicks&id={rid}"] * 3
    box["reads"] = 0
    stop = threading.Event()

    def swing():                                                # collapse and recover while members load
        flip = False
        while not stop.is_set():
            box["doc"] = cut if flip else full
            flip = not flip
            # The next request rebuilds (the 20 s TTL would hide swings). Expire the cached answer only, as a real refresh does:
            # never we.reset() here - production never clears the snapshot, and clearing it between a member's cache hit and
            # its snapshot read made a 503 that only this test can cause (CI 46625877396 attempt 2, 2026-12-01).
            server._RESULTS.clear()
            time.sleep(0.1)
    t = threading.Thread(target=swing, daemon=True)

    def member(i):
        out = []
        h = http.client.HTTPConnection("127.0.0.1", env.port, timeout=120)
        cookie = {"Cookie": f"{whop_auth.COOKIE}=good-m{i}", "Accept-Encoding": "gzip"}
        try:
            for p in paths:
                h.request("GET", API + p, headers=cookie)
                x = h.getresponse(); x.read(); out.append(x.status)
        finally:
            h.close()
        return out
    t0 = time.time()
    t.start()
    codes = []
    try:
        with ThreadPoolExecutor(max_workers=700) as ex:
            for out in ex.map(member, range(700)):
                codes.extend(out)
    finally:
        stop.set()
        t.join(5)
    took = time.time() - t0
    print("\nload700 soccer:", {k: codes.count(k) for k in set(codes)}, "sports reads", box["reads"], "took %.1fs" % took,
          "watch", {k: v for k, v in we.watch_doc()["sports"]["soccer"].items() if k in ("builds", "counts")})
    assert not [c_ for c_ in codes if c_ >= 500], {k: codes.count(k) for k in set(codes)}
    # board: 200 always; the card: 200, or 404 offer_unavailable while the collapsed answer is the snapshot (its row is gone)
    assert set(codes) <= {200, 404}, {k: codes.count(k) for k in set(codes)}
    assert codes[0::2].count(200) == 3 * 700
    swings = max(1, round(took / 0.1))
    assert box["reads"] <= 3 * swings + 4, (box["reads"], took)          # shared rebuilds, never one per member
    w = we.watch_doc()["sports"]["soccer"]
    assert w["builds"] >= 3 and w["events"] and all(e["cause"] == "offers" for e in w["events"])
    assert took < 150, took
    workspace_api.reset()
