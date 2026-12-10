"""qa-1210 tools-14: HEAD answered 501 Not Implemented on every page of both hosts (uptime monitors and link unfurlers ask HEAD /).
HEAD now runs the GET routing and sends its status and headers with no body. 700 visitors at once each send HEAD / then GET / on
ONE keep-alive connection: every HEAD is 200 with the GET's Content-Length and no body bytes (so the GET that follows on the same
connection parses cleanly), every GET is 200 with identical bytes, and the shared page is built once for all of them. The sign-in
steps answer HEAD with 405 (a link scanner's HEAD never starts a Whop sign-in). Fixture upstreams only (no network)."""
import hashlib
import http.client
import os
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import server
import whop_auth
from tests.test_workspace_all_sports import env  # noqa: F401

N = 700


@pytest.fixture
def big_queue(monkeypatch):
    """As the running server sets it (server.py __main__): hundreds of connections may wait to be accepted."""
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def _member_pages(monkeypatch):
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: bool(v and v.startswith("good-")))


def test_700_visitors_head_then_get_on_one_connection(big_queue, env, monkeypatch):    # noqa: F811
    _member_pages(monkeypatch)
    bodies = {}                                     # shared key -> the distinct body objects served under it
    lock = threading.Lock()
    real = server.encoded

    def counted(key, body, keep=60):
        with lock:
            bodies.setdefault(key, set()).add(id(body))
        return real(key, body, keep)
    monkeypatch.setattr(server, "encoded", counted)

    def visitor(i):
        c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=120)
        try:
            h = {"Cookie": f"{whop_auth.COOKIE}=good-h{i}"}
            c.request("HEAD", "/", headers=h)
            r = c.getresponse()
            head_body = r.read()
            hs, hlen, hct = r.status, r.getheader("Content-Length"), r.getheader("Content-Type")
            c.request("GET", "/", headers=h)                       # the same connection: a stray body would corrupt this answer
            g = c.getresponse()
            raw = g.read()
            return hs, head_body, hlen, hct, g.status, len(raw), g.getheader("Content-Type"), hashlib.sha256(raw).hexdigest()
        finally:
            c.close()

    with ThreadPoolExecutor(N) as ex:
        res = list(ex.map(visitor, range(N)))
    assert {r[0] for r in res} == {200}, sorted({r[0] for r in res})
    assert {r[1] for r in res} == {b""}                                         # HEAD sends no body
    assert {r[4] for r in res} == {200}
    assert all(int(r[2]) == r[5] for r in res)                                  # HEAD's length is the GET body's length
    assert all(r[3] == r[6] and r[3].startswith("text/html") for r in res)
    assert len({r[7] for r in res}) == 1                                        # every visitor got the same page
    assert bodies and all(len(v) == 1 for v in bodies.values()), {k: len(v) for k, v in bodies.items()}   # the page built once


def test_head_on_sign_in_steps_is_refused_and_an_unknown_path_keeps_its_answer(env, monkeypatch):    # noqa: F811
    _member_pages(monkeypatch)
    c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=30)
    try:
        for path in ("/auth/login", "/auth/callback?code=abc&state=x"):
            c.request("HEAD", path)
            r = c.getresponse()
            assert r.status == 405 and r.read() == b"" and r.getheader("Allow") == "GET", path
        # rel-1210b review: admin GETs that write (settle_now, reopen ...) never run on a HEAD, whatever the token
        ran = []
        monkeypatch.setattr(server, "settle_pass", lambda *a, **k: ran.append(1))
        for path in ("/admin/settle_now?token=" + (os.environ.get("ADMIN_TOKEN") or "x"), "/admin/reopen?ids=1&token=x", "/admin"):
            c.request("HEAD", path)
            r = c.getresponse()
            assert r.status == 405 and r.read() == b"" and r.getheader("Allow") == "GET", path
        assert not ran
        c.request("HEAD", "/api/upgrade/no-such-route", headers={"Cookie": f"{whop_auth.COOKIE}=good-x"})
        r = c.getresponse()
        assert r.status == 404 and r.read() == b"" and int(r.getheader("Content-Length")) > 0
        c.request("GET", "/api/upgrade/no-such-route", headers={"Cookie": f"{whop_auth.COOKIE}=good-x"})
        r = c.getresponse()
        assert r.status == 404 and int(r.getheader("Content-Length")) == len(r.read())
    finally:
        c.close()
