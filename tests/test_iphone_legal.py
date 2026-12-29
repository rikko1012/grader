"""The installed iPhone app gets the same public legal copy without the tracking script."""
import gzip

import pytest

import landing_v3
import legal
from tests.test_landing_v3 import srv  # noqa: F401
from tests.test_seo_1210 import BRAND, RENDER, live, req, site  # noqa: F401

APP = "Mozilla/5.0 (iPhone) AppleWebKit/605.1.15 PropGraderApp/1.0"
SAFARI = "Mozilla/5.0 (iPhone) AppleWebKit/605.1.15 Version/17.4 Mobile/15E148 Safari/604.1"
PIXEL = landing_v3.WHOP_PIXEL.encode()


@pytest.fixture
def pages(live, monkeypatch):
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "1")
    monkeypatch.delenv("SCOUT_IPHONE_WELCOME", raising=False)
    monkeypatch.delenv("SCOUT_RESEARCH_1220", raising=False)
    monkeypatch.setattr(legal, "_CACHE", {})

    def get(path, ua=APP, host=BRAND, method="GET", **headers):
        return req(live, path, host=host, method=method, headers={"User-Agent": ua, **headers})

    return get


def test_iphone_and_safari_keep_identical_legal_text_on_both_hosts(pages):
    for path in ("/privacy", "/terms", "/contact"):
        raw = legal._body(path, legal._origin(), delete_on=True)
        for host in (BRAND, RENDER):
            st, web, ordinary = pages(path, SAFARI, host)
            assert st == 200 and ordinary == legal.page(path, member_host=host == RENDER)
            assert ordinary.count(PIXEL) == int(host == BRAND) and ordinary.replace(PIXEL, b"") == raw
            assert web["cache-control"] == ("public, max-age=3600" if host == BRAND else "private, no-store")
            st, app, body = pages(path, APP, host)
            assert st == 200 and body == raw and b"<script" not in body and b"t.whop.tw" not in body
            assert app["cache-control"] == "private, no-store"
            assert (app["etag"] != web["etag"]) == (host == BRAND)
            for h in (web, app):
                assert {"user-agent", "accept-encoding"} <= {v.strip().lower() for v in h["vary"].split(",")}
                assert h.get("x-robots-tag") == (None if host == BRAND else "noindex")
                assert "set-cookie" not in h
            for ua, previous, expected in ((SAFARI, app, ordinary), (APP, web, raw)):
                st, _, received = pages(path, ua, host, **{"If-None-Match": previous["etag"]})
                assert (st, received) == ((200, expected) if host == BRAND else (304, b""))
            st, cached, empty = pages(path, APP, host, **{"If-None-Match": app["etag"]})
            assert st == 304 and not empty and cached["vary"] == app["vary"]
            st, h, head = pages(path, APP, host, method="HEAD")
            assert st == 200 and not head and h["etag"] == app["etag"] and int(h["content-length"]) == len(raw)


def test_iphone_legal_cache_and_rollbacks(pages, monkeypatch):
    path = "/privacy"
    status, h, wire = pages(path, **{"Accept-Encoding": "gzip", "Cookie": "cs2s=local-fixture"})
    assert status == 200 and h["content-encoding"] == "gzip"
    raw = gzip.decompress(wire)
    assert raw == legal._body(path, legal._origin(), delete_on=True)
    assert b"Whop Pixel" in raw and PIXEL not in raw  # keep the disclosure
    assert pages(path, "PropGraderApp/1.0")[2] == raw
    for ua in (SAFARI, APP + "-other", "PropGraderApp/1.1", ""):
        assert pages(path, ua)[2] == legal.page(path) != raw
    for flag in ("SCOUT_IPHONE_WELCOME", "SCOUT_RESEARCH_1220"):
        with monkeypatch.context() as rollback:
            rollback.setenv(flag, "0")
            assert pages(path)[2] == legal.page(path) != raw
        assert pages(path)[2] == raw
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")
    assert pages(path, SAFARI)[2] == pages(path)[2] == raw
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "1")
    assert pages(path)[2] == raw and PIXEL in pages(path, SAFARI)[2]
