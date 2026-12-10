"""seo-1210: 700 visitors at once on the new public routes (the six sport pages, robots.txt, sitemap.xml, favicon.ico, the manifest)
on both hosts. Every answer is 200, each path's bytes are identical for everyone, a sport page is built ONCE and gzipped ONCE (the
cached bytes object; send_shared's ETag + gzip copy), and the per-host header is right on every answer. Fixture upstreams only."""
import gzip
import hashlib
import http.client
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import seo
import server
from tests.test_seo_1210 import BRAND, RENDER, SPORT_PATHS, site  # noqa: F401
from tests.test_landing_v3 import srv  # noqa: F401

N = 700
PATHS = SPORT_PATHS + ("/robots.txt", "/sitemap.xml", "/favicon.ico", "/site.webmanifest")


@pytest.fixture
def big_queue(monkeypatch):
    """As the running server sets it (server.py __main__): hundreds of connections may wait to be accepted."""
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def test_700_visitors_on_the_new_public_routes(big_queue, site, monkeypatch):
    from http.server import ThreadingHTTPServer
    builds, lock = [], threading.Lock()
    real_build = seo._build_sport

    def counted_build(*a):
        with lock:
            builds.append(a[0])
        return real_build(*a)
    monkeypatch.setattr(seo, "_build_sport", counted_build)
    zipped = []
    real_gz = gzip.compress

    def counted_gz(data, *a, **k):
        if b'<body data-sp="' in data[:20000]:
            with lock:
                zipped.append(1)
        return real_gz(data, *a, **k)
    monkeypatch.setattr(server.gzip, "compress", counted_gz)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]

    def visit(i):
        path, host = PATHS[i % len(PATHS)], (BRAND, RENDER)[(i // len(PATHS)) % 2]
        for attempt in range(3):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
            try:
                c.request("GET", path, headers={"Host": host, "Accept-Encoding": "gzip"})
                r = c.getresponse()
                raw = r.read()
                body = gzip.decompress(raw) if r.getheader("Content-Encoding") == "gzip" else raw
                return path, host, r.status, r.getheader("X-Robots-Tag"), hashlib.sha256(body).hexdigest()
            except OSError:
                if attempt == 2:
                    raise
            finally:
                c.close()

    try:
        with ThreadPoolExecutor(N) as ex:
            res = list(ex.map(visit, range(N)))
    finally:
        httpd.shutdown()
    assert all(st == 200 for _p, _h, st, _t, _x in res), sorted({st for _p, _h, st, _t, _x in res})
    for p in PATHS:
        assert len({x for q, _h, _s, _t, x in res if q == p}) == 1, p                   # one body per path for everyone
    for p, h, _s, tag, _x in res:
        want = ("noindex" if h == RENDER else None) if p in SPORT_PATHS else None
        assert tag == want, (p, h, tag)
    assert sorted(builds) == sorted(p[1:].split("-")[0] for p in SPORT_PATHS)           # each sport page built once
    assert len(zipped) == len(SPORT_PATHS)                                             # and compressed once
