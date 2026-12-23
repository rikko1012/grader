"""speed-1217 (SCOUT_FAST_PAGES, default on): the member workspace's shared bodies also travel as brotli, made once per body, and the
member page's head asks for its first answers early. "0" = the exact headers and page bytes of before. Bodies are never changed."""
import gzip
import http.client
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import server
import whop_auth
from tests.test_workspace_all_sports import env, API  # noqa: F401

brotli = pytest.importorskip("brotli")
CHROME = "gzip, deflate, br, zstd"


def get(port, path, accept=None, tag=None, user="m1"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=90)
    h = {"Cookie": f"{whop_auth.COOKIE}=good-{user}", **({"Accept-Encoding": accept} if accept else {}), **({"If-None-Match": tag} if tag else {})}
    try:
        c.request("GET", path, headers=h)
        r = c.getresponse()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
    finally:
        c.close()


@pytest.fixture
def site(env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    monkeypatch.setenv("SPORTS_UI", "1")
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_MARKET_EDGE", "1")
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: bool(v and v.startswith("good-")))
    monkeypatch.delenv("SCOUT_FAST_PAGES", raising=False)
    return env


@pytest.mark.parametrize("path", [API + "board?sport=nba", API + "board", "/upgrade/hub.js", "/upgrade/hub.css", "/v3/member.js"])
def test_brotli_is_the_same_body_and_the_same_revision(site, path):
    st, h, plain = get(site.port, path)
    assert st == 200 and "content-encoding" not in h
    st, hb, b = get(site.port, path, CHROME)
    assert st == 200 and hb["content-encoding"] == "br" and hb["vary"] == "Accept-Encoding" and hb["cache-control"] == h["cache-control"]
    assert brotli.decompress(b) == plain and int(hb["content-length"]) == len(b)
    st, hz, z = get(site.port, path, "gzip")
    assert hz["content-encoding"] == "gzip" and gzip.decompress(z) == plain and len(b) < len(z)
    assert hb["etag"] == h["etag"][:-1] + '-br"' and hz["etag"] == h["etag"][:-1] + '-gz"'
    for tag in (h["etag"], hb["etag"], hz["etag"], "W/" + hb["etag"]):                # any copy's tag proves the same body
        st, h3, none = get(site.port, path, CHROME, tag)
        assert st == 304 and none == b""
    assert get(site.port, path, "gzip, br;q=0")[1]["content-encoding"] == "gzip"


def test_switch_off_is_the_old_page_and_the_old_headers(site, monkeypatch):
    monkeypatch.setenv("SCOUT_ASSET_VERSIONS", "0")       # speed-1222 names the scripts by hash (tests/test_asset_versions_1222.py)
    on = get(site.port, "/")[2]
    assert server.FAST_HEAD in on
    monkeypatch.setenv("SCOUT_FAST_PAGES", "0")
    assert get(site.port, "/")[2] == on.replace(server.FAST_HEAD, b"", 1)
    for path in (API + "board?sport=nba", "/upgrade/hub.js"):
        assert get(site.port, path, CHROME)[1]["content-encoding"] == "gzip"


def test_without_the_package_everything_stays_gzip(site, monkeypatch):
    monkeypatch.setattr(server, "brotli", None)
    assert get(site.port, API + "board?sport=nba", CHROME)[1]["content-encoding"] == "gzip"


def test_classic_routes_keep_gzip(site):
    h = get(site.port, "/api/board?book=prizepicks", CHROME)[1]
    assert h.get("content-encoding") in (None, "gzip")


def test_a_gone_sport_or_a_signed_out_reader_is_refused_as_before(site):
    c = http.client.HTTPConnection("127.0.0.1", site.port, timeout=30)
    c.request("GET", API + "board?sport=nba", headers={"Accept-Encoding": CHROME})
    r = c.getresponse(); r.read(); c.close()
    assert r.status in (401, 403, 404) and r.getheader("Content-Encoding") != "br"


def test_700_members_share_one_brotli_copy(site, monkeypatch):
    """One compression per body for 700 members at once (one kept-alive connection each) on the routes whose answer changed; no 5xx."""
    from http.server import ThreadingHTTPServer
    made, lock, real = [], threading.Lock(), brotli.compress

    class Counted:
        @staticmethod
        def compress(body, quality):
            with lock:
                made.append(len(body))
            time.sleep(0.05)
            return real(body, quality=quality)
    monkeypatch.setattr(server, "brotli", Counted)
    httpd = type("Srv", (ThreadingHTTPServer,), {"request_queue_size": 2048, "daemon_threads": True})(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    paths = ("/", "/upgrade/hub.js", "/upgrade/upgrade.js", "/upgrade/hub.css", "/v3/member.js", "/v3/member.css", API + "me",
             API + "market-edge?sport=nba", API + "board?sport=nba", API + "board?sport=nfl", API + "board",
             API + "board-first?sport=nba", API + "board-first?sport=cs2", API + "board-first?sport=all")

    def member(i):
        out, c = [], http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=120)
        h = {"Cookie": f"{whop_auth.COOKIE}=good-m{i}", "Accept-Encoding": CHROME}
        try:
            for left in range(9, -1, -1):
                try:
                    c.connect()
                    break
                except ConnectionRefusedError:                                      # the client OS refused before the server saw it
                    if not left:                                                    # (Windows accept backlog full), as the other load tests
                        raise
                    time.sleep(0.3)
            for p in paths:
                c.request("GET", p, headers=h)
                r = c.getresponse(); r.read()
                tag = r.getheader("ETag")
                out.append((p, r.status, r.getheader("Content-Encoding"), tag))
                if tag:
                    c.request("GET", p, headers={**h, "If-None-Match": tag})
                    r = c.getresponse(); r.read()
                    out.append((p, r.status, None, None))
        finally:
            c.close()
        return out
    try:
        with ThreadPoolExecutor(700) as ex:
            rows = [x for r in ex.map(member, range(700)) for x in r]
    finally:
        httpd.shutdown(); httpd.server_close()
    assert len(rows) >= 700 * len(paths)
    bad = [x for x in rows if x[1] not in (200, 304)]
    assert not bad, bad[:5]
    assert all(x[2] == ("gzip" if x[0] == "/" else "br") for x in rows if x[3])
    bodies = {(x[0], x[3]) for x in rows if x[3] and x[0] != "/"}
    import board_first                                                              # board-instant 1222: each first page is compressed once when it
    firsts = board_first.STATS["made"] + 4                                          # is made, and "all" once per set of them in hand
    assert len(made) <= len(bodies) + 2 + firsts < 40, (len(made), len(bodies), firsts)      # shared, never once per member
