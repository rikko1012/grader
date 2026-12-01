"""edge700-1201: a market-edge read that finds the shared build already running waits at most workspace_market_edge.WAIT s,
then answers 503 market_edge_unavailable (never "busy", which the page's api() would re-send). Found by the 700-member load
test of the hub's timed retry (5, 10, 20 s after a failed read): with the build stalled for 100 s, every abandoned 15 s read
left one server thread parked behind the build, 10,500 at the peak (4,200 without the retry). server.shared(wait=None) is
unchanged for every other caller. Fixture data only."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import server
import workspace_market_edge as wme
import workspace_sports
from tests.test_market_edge import board  # noqa: F401
from tests.test_workspace_api import env, API  # noqa: F401


def _leader(key, gate, started, out, wait=None):
    def compute():
        started.set()
        gate.wait(30)
        return 200, b'{"ok":1}'
    out.append(server.shared(key, compute, ttl=30, wait=wait))


def _isolated(monkeypatch):
    for name, val in (("_RESULTS", {}), ("_INFLIGHT", {}), ("_RES_BYTES", [0, 0.0])):
        monkeypatch.setattr(server, name, val)


def test_a_bounded_wait_gives_up_and_the_build_still_lands(monkeypatch):
    _isolated(monkeypatch)
    key, gate, started, out = ("t-edge-wait", 1), threading.Event(), threading.Event(), []
    t = threading.Thread(target=_leader, args=(key, gate, started, out, 0.3))
    t.start()
    assert started.wait(5)
    ran = []
    t0 = time.time()
    with pytest.raises(server.SharedWaitTimeout):
        server.shared(key, lambda: ran.append(1) or (200, b"x"), ttl=30, wait=0.3)
    assert time.time() - t0 < 5 and not ran                           # the follower never runs its own build
    assert key in server._INFLIGHT and ("!fail", key) not in server._RESULTS   # giving up leaves the leader's key alone
    gate.set()
    t.join(10)
    assert out == [(200, b'{"ok":1}')]
    assert server.shared(key, lambda: ran.append(1) or (200, b"x"), ttl=30, wait=0.3) == (200, b'{"ok":1}') and not ran


def test_without_wait_a_follower_still_waits_for_the_answer(monkeypatch):
    _isolated(monkeypatch)
    key, gate, started, out = ("t-edge-wait", 2), threading.Event(), threading.Event(), []
    t = threading.Thread(target=_leader, args=(key, gate, started, out))
    t.start()
    assert started.wait(5)
    got = []
    f = threading.Thread(target=lambda: got.append(server.shared(key, lambda: (500, b"never"), ttl=30)))
    f.start()
    f.join(1.0)
    assert f.is_alive() and not got                                   # default: still waiting after 1 s
    gate.set()
    f.join(10)
    t.join(10)
    assert got == [(200, b'{"ok":1}')]


@pytest.fixture
def big_queue(monkeypatch):
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def _send(port, path, cookie, tries=6):
    import http.client
    for k in range(tries):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
        try:
            c.request("GET", path, headers={"Cookie": cookie, "Accept-Encoding": "gzip"})
            r = c.getresponse()
            return r.status, r.read()
        except ConnectionRefusedError:          # the client OS refused before the server saw it (accept backlog full)
            time.sleep(0.2 * (k + 1))
        finally:
            c.close()
    return 0, b""


def test_700_members_on_a_stalled_build_are_answered_and_not_parked(big_queue, env, board, monkeypatch):
    import whop_auth
    monkeypatch.setenv("SCOUT_MARKET_EDGE", "1")
    monkeypatch.setattr(workspace_sports, "on", lambda h, q, owner: True)
    monkeypatch.setattr(wme, "WAIT", 1.0)
    gate, started, builds, lock = threading.Event(), threading.Event(), [0], threading.Lock()
    real_build = wme.build

    def stalled(srv, sport, now=None):
        with lock:
            builds[0] += 1
        started.set()
        gate.wait(120)
        return real_build(srv, sport, now)
    monkeypatch.setattr(wme, "build", stalled)
    path = API + "market-edge?sport=nba"
    lead = ThreadPoolExecutor(max_workers=1).submit(_send, env.port, path, f"{whop_auth.COOKIE}=good-lead")
    assert started.wait(30)
    try:
        with ThreadPoolExecutor(max_workers=700) as ex:
            res = list(ex.map(lambda i: _send(env.port, path, f"{whop_auth.COOKIE}=good-m{i}"), range(700)))
        assert not lead.done()                                          # every member was answered while the build still ran
        assert {st for st, _ in res} == {503}, {st: [s for s, _ in res].count(st) for st in {s for s, _ in res}}
        assert all(b"market_edge_unavailable" in body for _, body in res)  # never "busy": the page's api() does not re-send this
    finally:
        gate.set()
    assert lead.result(60)[0] == 200
    with ThreadPoolExecutor(max_workers=700) as ex:
        after = [st for st, _ in ex.map(lambda i: _send(env.port, path, f"{whop_auth.COOKIE}=good-m{i}"), range(700))]
    assert after.count(200) == 700 and builds[0] == 1, (after.count(200), builds)   # the stalled build's answer serves everyone
