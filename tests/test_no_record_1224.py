"""Owner, Dec 24 2026: "Get rid of public record no-longer needed". No menu, link, letter or shared picture leads to the Public Record, on the
site or in the app; its old addresses open My picks (members) or the front page. SCOUT_RECORD_PAGE=1 brings it back; the stored results stay."""
import http.client
import re
import urllib.parse
from pathlib import Path

import pytest

import server
from tests.test_upgrade_browser import browser, context, env  # noqa: F401 (fixtures)

PHONE, DESK = {"width": 402, "height": 778}, {"width": 1440, "height": 900}
APP = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 PropGraderApp/1.0"
WORDS = "[...document.querySelectorAll('a,button,h1,h2,option')].filter(e=>/public record/i.test(e.textContent+' '+(e.getAttribute('aria-label')||''))&&!e.closest('#hub-record-section')).map(e=>e.outerHTML.slice(0,140))"
LINKS = "[...document.querySelectorAll('a[href]')].map(a=>a.getAttribute('href')).filter(h=>/^\\/(?:record|sports\\/results)\\b|#\\/(?:record|results)/.test(h))"


@pytest.fixture(autouse=True)
def gone(monkeypatch):
    for k, v in {"SCOUT_RECORD_PAGE": "0", "SCOUT_CLASSIC_BOARD": "0", "SCOUT_UI_V3": "1", "SCOUT_PUBLIC_RECORD": "1", "SCOUT_PUBLIC_RECORD_SLIPS": "1"}.items():
        monkeypatch.setenv(k, v)


def _open(browser, env, size, path, app=False):
    c = context(browser, env, size)
    if app:
        c.add_init_script("Object.defineProperty(navigator,'userAgent',{get:()=>'%s'})" % APP)
        c.set_extra_http_headers({"User-Agent": APP})
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)) if "ResizeObserver" not in str(e) else None)
    p.goto(env.url + path)
    p.wait_for_selector("#u-hub:not([hidden])", timeout=30000)
    return c, p


@pytest.mark.parametrize("size, app", [(PHONE, True), (PHONE, False), (DESK, False)], ids=["app", "phone", "desk"])
def test_nothing_names_or_links_the_record(browser, env, size, app):
    c, p = _open(browser, env, size, "/#/picks", app)
    try:
        p.wait_for_selector("#hub-picks-section:not([hidden])", timeout=30000)
        p.wait_for_timeout(800)
        assert p.evaluate(WORDS) == [] and p.evaluate(LINKS) == []
        p.locator("[data-v3=more]:visible").first.click()
        p.wait_for_timeout(500)
        assert p.evaluate(WORDS) == [] and p.evaluate(LINKS) == []
        assert p.locator(".sc-more__a[href='/reviews'][target=_blank]").count() == 1                # the reviews keep a way in
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("app", [True, False], ids=["app", "phone"])
@pytest.mark.parametrize("old", ["/#/record", "/#/results", "/#/record?sport=nba", "/#scout/record", "/#results"])
def test_an_old_record_address_opens_my_picks(browser, env, old, app):
    c, p = _open(browser, env, PHONE, old, app)
    try:
        p.wait_for_selector("#hub-picks-section:not([hidden])", timeout=30000)
        assert p.evaluate("location.hash") == "#/picks" and p.locator("#hub-record-section").is_hidden()
        p.evaluate("location.hash='#/board?sport=cs2'")
        p.wait_for_selector("#hub-board-section:not([hidden])", timeout=15000)
        p.evaluate("location.hash='#/record'")                                                       # typed or tapped while the page is open
        p.wait_for_selector("#hub-picks-section:not([hidden])", timeout=15000)
        assert p.evaluate("location.hash") == "#/picks" and not p.errors, p.errors
    finally:
        c.close()


def _get(env, path):
    u = urllib.parse.urlparse(env.url)
    h = http.client.HTTPConnection(u.hostname, u.port, timeout=20)
    h.request("GET", path)
    r = h.getresponse()
    out = r.status, r.getheader("Location"), r.read()
    h.close()
    return out


def test_the_public_page_is_gone_and_its_links_open_the_front_page(env, monkeypatch):
    for path in ("/record", "/sports/results"):
        assert _get(env, path)[:2] == (302, "/"), path
    for path in ("/api/record", "/api/record/slips", "/record.js"):
        assert _get(env, path)[0] == 404, path
    monkeypatch.setenv("SCOUT_RECORD_PAGE", "1")                                                     # the undo switch
    assert _get(env, "/record")[0] == 200


def test_no_public_page_or_shared_text_leads_there():
    root = Path(server.__file__).parent
    assert "/record" not in (root / "web/reviews.html").read_text("utf-8")
    js = (root / "web/v3/distinct.js").read_text("utf-8")
    for line in js.splitlines():
        if "/record" in line and not line.strip().startswith(("/*", "*", "Grader's")):
            assert "data-no-record" in line, line
    marked = server.upgrade_page(b"<html><head><title>x</title></head><body></body></html>", "cs2")
    assert b"data-no-record" in marked


def test_the_first_frame_names_my_picks():
    s = (Path(server.__file__).parent / "web/v3/app-first.html").read_text("utf-8")
    assert re.search(r"rec=r\.hasAttribute\('data-no-record'\)\?\['My picks','picks'\]", s)
