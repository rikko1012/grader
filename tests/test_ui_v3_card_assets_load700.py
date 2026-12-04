"""cl-5 (2026-12-03): 700 members at once on the card's new static routes - the two self-hosted fonts (/v3/font/*.woff2) and the
CS2 map photos (/v3/photo/*.webp). Every answer is 200 with the file's exact bytes and its type; an unknown name is not served;
a repeat with the ETag answers 304. Files from the repo only (no network)."""
import hashlib
import http.client
from concurrent.futures import ThreadPoolExecutor

import pytest

import ui_v3
import whop_auth
from tests.test_workspace_all_sports import env  # noqa: F401

N = 700
PATHS = (("/v3/font/inter-latin.woff2", "font/woff2"), ("/v3/font/manrope-latin.woff2", "font/woff2"),
         ("/v3/photo/map-mirage-320.webp", "image/webp"), ("/v3/photo/map-inferno-640.webp", "image/webp"),
         ("/v3/photo/champ-ahri.webp", "image/webp"), ("/v3/photo/hero-antimage.webp", "image/webp"))


@pytest.fixture
def big_queue(monkeypatch):
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)


def test_700_members_get_fonts_and_map_photos(big_queue, env, monkeypatch):
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: bool(v and v.startswith("good-")))
    want = {p: hashlib.sha256(ui_v3.route(p)[0]).hexdigest() for p, _ in PATHS}

    def member(i):
        path, ctype = PATHS[i % len(PATHS)]
        c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=120)
        try:
            c.request("GET", path, headers={"Cookie": f"{whop_auth.COOKIE}=good-m{i}"})
            r = c.getresponse()
            raw = r.read()
            return path, r.status, r.getheader("Content-Type"), hashlib.sha256(raw).hexdigest(), r.getheader("ETag")
        finally:
            c.close()

    with ThreadPoolExecutor(N) as ex:
        res = list(ex.map(member, range(N)))
    assert all(s == 200 for _, s, _, _, _ in res), sorted({s for _, s, _, _, _ in res})
    for path, _, ctype, digest, etag in res:
        assert ctype == dict(PATHS)[path] and digest == want[path] and etag, (path, ctype)
    # the browser's repeat visit: 304 on the same ETag; a name off the fixed list is never read from disk
    c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=30)
    try:
        etag = next(e for p, _, _, _, e in res if p == PATHS[0][0])
        c.request("GET", PATHS[0][0], headers={"Cookie": f"{whop_auth.COOKIE}=good-x", "If-None-Match": etag})
        r = c.getresponse(); r.read()
        assert r.status == 304
        for bad in ("/v3/font/evil.woff2", "/v3/photo/map-evil-320.webp", "/v3/photo/manifest.json", "/v3/font/LICENSE.txt", "/v3/photo/art-manifest.json",
                    "/v3/photo/champ-evil.webp", "/v3/photo/art-manifest.webp"):
            c.request("GET", bad, headers={"Cookie": f"{whop_auth.COOKIE}=good-x"})
            r = c.getresponse(); r.read()
            assert r.status != 200, bad
    finally:
        c.close()
