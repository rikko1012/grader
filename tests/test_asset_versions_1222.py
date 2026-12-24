"""speed-1222 (SCOUT_ASSET_VERSIONS): a member page's scripts and styles are named by the hash of their bytes and kept by the browser;
"0" = the page bytes and headers of before. Only the exact hash is long-lived."""
import json
import re
import urllib.request

import pytest

import asset_versions as av
import server
from tests.test_speed_pages_1217 import CHROME, get, site  # noqa: F401
from tests.test_workspace_all_sports import env  # noqa: F401

NAMED = ("/upgrade/upgrade.js", "/upgrade/hub.js", "/upgrade/cards.js", "/upgrade/lines.js", "/upgrade/upgrade.css", "/upgrade/hub.css",
         "/upgrade/hub-plus.css", "/v3/member.js", "/v3/member.css", "/scout-ui.css")


SWR = "public, max-age=120, stale-while-revalidate=86400"     # a plain name: the kept copy opens, a new one is fetched behind it


def plain(path):
    return server.MEMBER_CACHE if path.startswith("/scout-ui.css") else SWR


def named(page):
    return dict(re.findall(r'(/[\w/.-]+)\?v=([0-9a-f]{16})', page.decode()))


def test_every_script_and_style_of_the_page_is_named_by_its_hash_and_kept(site):  # noqa: F811
    st, h, page = get(site.port, "/")
    assert st == 200 and h["cache-control"] == server.MEMBER_CACHE              # the page itself is asked for on every open
    v = named(page)
    assert set(NAMED) <= set(v)
    assert page.index(b'type="importmap"') < page.index(b'rel="modulepreload"') and page.count(b'type="importmap"') == 1
    maps = json.loads(re.search(rb'<script type="importmap">(.*?)</script>', page).group(1))["imports"]
    assert maps["/upgrade/hub.js"] == "/upgrade/hub.js?v=" + v["/upgrade/hub.js"] and maps["/upgrade/hub.js"].encode() in page
    for p in NAMED:
        st, plain_h, by_name = get(site.port, p, CHROME)
        st2, h, body = get(site.port, p + "?v=" + v[p], CHROME)
        assert (st, st2) == (200, 200) and body == by_name, p
        assert plain_h["cache-control"] == plain(p) and h["cache-control"] == av.LONG["Cache-Control"], p
        assert h["etag"] == plain_h["etag"] and h["vary"] == plain_h["vary"], p


def test_no_script_or_style_of_the_page_is_left_without_a_version(site):  # noqa: F811
    """A file added to the member page later joins _files / _build here, else a returning open mixes a new page with its old copy."""
    page = get(site.port, "/")[2].decode()
    tags = re.findall(r'<script[^>]*\ssrc="(/[^"]+)"', page) + re.findall(r'<link[^>]*rel="(?:stylesheet|modulepreload)"[^>]*href="(/[^"]+)"', page)
    assert len(tags) >= 5 and [t for t in tags if not re.search(r"\?v=[0-9a-f]{16}$", t)] == []


@pytest.mark.parametrize("v", ["3", "0" * 16, "", "x"])
def test_any_other_version_is_never_kept(site, v):  # noqa: F811
    for p in ("/upgrade/hub.js", "/v3/member.js", "/scout-ui.css"):
        assert get(site.port, f"{p}?v={v}")[1]["cache-control"] == plain(p)


def test_a_changed_file_changes_its_name(site, monkeypatch):  # noqa: F811
    old = named(get(site.port, "/")[2])
    real = server.web_file
    body = real("upgrade-hub.js") + b"\n/* next */"
    monkeypatch.setattr(server, "web_file", lambda name: body if name == "upgrade-hub.js" else real(name))
    av._SEEN["until"] = 0.0
    new = named(get(site.port, "/")[2])
    assert new["/upgrade/hub.js"] != old["/upgrade/hub.js"] and new["/upgrade/cards.js"] == old["/upgrade/cards.js"]
    assert get(site.port, "/upgrade/hub.js?v=" + old["/upgrade/hub.js"])[1]["cache-control"] == SWR   # an open page's old name
    assert get(site.port, "/upgrade/hub.js?v=" + new["/upgrade/hub.js"])[1]["cache-control"] == av.LONG["Cache-Control"]


def test_switch_off_is_the_page_and_the_headers_of_before(site, monkeypatch):  # noqa: F811
    v = named(get(site.port, "/")[2])
    on = get(site.port, "/v3/font/inter-latin.woff2")[1]
    monkeypatch.setenv("SCOUT_ASSET_VERSIONS", "0")
    page = get(site.port, "/")[2]
    assert not named(page) and b"importmap" not in page
    assert get(site.port, "/upgrade/hub.js?v=" + v["/upgrade/hub.js"])[1]["cache-control"] == SWR
    off = get(site.port, "/v3/font/inter-latin.woff2")[1]
    assert on["cache-control"] == off["cache-control"] == "public, max-age=604800, immutable" and on["etag"] == off["etag"]


def test_the_signed_out_page_is_untouched(site, monkeypatch):  # noqa: F811
    def signed_out():
        with urllib.request.urlopen(f"http://127.0.0.1:{site.port}/", timeout=60) as r:
            return r.read()
    a = signed_out()
    monkeypatch.setenv("SCOUT_ASSET_VERSIONS", "0")
    assert signed_out() == a and b"importmap" not in a and b"/upgrade/hub.js" not in a
