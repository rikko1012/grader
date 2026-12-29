"""Android opens normal browser tabs to the member host with no app UA."""
import gzip

import pytest

import legal
from tests.test_iphone_legal import APP, PIXEL, SAFARI, pages  # noqa: F401
from tests.test_landing_v3 import srv  # noqa: F401
from tests.test_seo_1210 import BRAND, RENDER, live, site  # noqa: F401

ANDROID = "Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 Chrome/140.0 Mobile Safari/537.36"


@pytest.mark.parametrize("path", legal.PATHS)
@pytest.mark.parametrize("encoding", ("identity", "gzip"))
def test_support_pages_separate_public_pixel_from_member_browser(pages, path, encoding):
    def read(host, *, ua=ANDROID, **extra):
        return pages(path, ua, host, **{"Accept-Encoding": encoding, **extra})

    def unpack(data):
        return gzip.decompress(data) if encoding == "gzip" else data

    st, h, web = read(BRAND)
    assert st == 200 and unpack(web).count(PIXEL) == 1
    expected = unpack(web).replace(PIXEL, b"")
    for host in (RENDER, RENDER.upper() + ":443", RENDER):
        st, app, wire = read(host, **{"If-None-Match": h["etag"], "X-Forwarded-Host": BRAND})
        assert st == 200 and unpack(wire) == expected
        assert b"<script" not in expected and b"t.whop.tw" not in expected
        assert app["cache-control"] == "private, no-store" and "set-cookie" not in app
        st, cached, empty = read(host, **{"If-None-Match": app["etag"]})
        assert st == 304 and not empty and cached["etag"] == app["etag"]
        st, head, empty = read(host, method="HEAD")
        assert st == 200 and not empty and head["etag"] == app["etag"]
        st, public, data = read(BRAND, **{"If-None-Match": app["etag"], "X-Forwarded-Host": RENDER})
        assert st == 200 and public["etag"] == h["etag"] and unpack(data) == unpack(web)
        assert public["cache-control"] == "public, max-age=3600"
    for other in (RENDER + ".example.org", "alias." + RENDER, RENDER + ":444"):
        assert unpack(read(other)[2]) == unpack(web)


def test_render_privacy_is_not_a_user_agent_switch(pages, monkeypatch):
    for flag in ("SCOUT_IPHONE_WELCOME", "SCOUT_RESEARCH_1220"):
        with monkeypatch.context() as off:
            off.setenv(flag, "0")
            for ua in ("", APP, SAFARI, ANDROID):
                assert PIXEL not in pages("/privacy", ua, RENDER)[2]
                assert PIXEL in pages("/privacy", ua, BRAND)[2]
    assert PIXEL not in pages("/privacy", APP, BRAND)[2]
    assert PIXEL in pages("/privacy", SAFARI, BRAND)[2]
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")
    assert pages("/privacy", ANDROID, RENDER)[2] == pages("/privacy", ANDROID, BRAND)[2]


def test_android_terms_and_member_choices_share_one_privacy_notice(pages, monkeypatch):
    monkeypatch.setenv("SCOUT_DELETE_ACCOUNT", "1")
    body = pages("/privacy", ANDROID, RENDER)[2]
    assert body == pages("/privacy", APP, BRAND)[2] == pages("/privacy", ANDROID, BRAND)[2].replace(PIXEL, b"")
    choices = body.split(b'<h2 id="s7">Your choices</h2>')[1].split(b"<h2")[0]
    for words in (b"Android options", b"Delete my account", b"https://cs2-scout.onrender.com/?account=delete",
                  b'Delete my review', b'href="/reviews"', b"rating", b"photos", b"backups", b"server logs", b"picks", b"membership"):
        assert words in choices
    for words in (b"Android", b"Google Play", b"purchase token", b"Line Lab", b"December 29, 2026"):
        assert words in body
    monkeypatch.setenv("SCOUT_DELETE_ACCOUNT", "0")
    off = pages("/privacy", ANDROID, RENDER)[2]
    assert b"?account=delete" not in off and b"Delete my review" in off


def test_other_public_pages_keep_their_pixel(pages):
    for path in ("/cs2-props", "/reviews"):
        for host in (BRAND, RENDER):
            st, _, data = pages(path, ANDROID, host)
            assert st == 200 and data.count(PIXEL) == 1
