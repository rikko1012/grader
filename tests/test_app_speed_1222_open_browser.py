"""speed-1222, in Chromium and WebKit with real taps, both phone variants and desktop: a card's research leaves with the tap and is
asked for once; a returning open asks for no script or style again and never loads a module twice; Back returns to the same place."""
import pytest

import whop_auth
from tests.test_app_speed_1222_browser import DESKTOP, PHONE, members  # noqa: F401
from tests.test_speed_pages_1217_browser import big  # noqa: F401
from tests.test_upgrade_browser import env  # noqa: F401

UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 PropGraderApp/1.0"     # local server only
ENGINES = [("chromium", PHONE, ""), ("chromium", PHONE, "app"), ("chromium", DESKTOP, ""), ("webkit", PHONE, ""), ("webkit", PHONE, "app")]


@pytest.fixture(params=ENGINES, ids=lambda x: f"{x[0]}-{x[1]['width']}{x[2]}")
def page(request, members, monkeypatch):  # noqa: F811
    from playwright.sync_api import sync_playwright
    name, size, app = request.param
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    with sync_playwright() as pw:
        # nothing outside this machine: a proxy nobody listens on (a route handler would turn the browser cache off)
        br = getattr(pw, name).launch(proxy={"server": "http://127.0.0.1:9", "bypass": "127.0.0.1"})
        phone = size is PHONE
        c = br.new_context(viewport=size, has_touch=phone, is_mobile=phone, **({"user_agent": UA} if app else {}))
        c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-open1", "url": members.url}])
        p = c.new_page()
        p.errs, p.reads, p.phone, p.app = [], [], phone, bool(app)
        p.on("pageerror", lambda e: p.errs.append(str(e)))
        p.on("request", lambda r: p.reads.append((r.url.replace(members.url, ""), r.method)))
        p.url0 = members.url + "/#scout/board?sport=cs2"
        yield p
        br.close()


def _open(p):
    p.goto(p.url0)
    p.wait_for_selector("#hub-rows tr[data-record][data-sc]", state="attached", timeout=60000)
    p.wait_for_timeout(1500)


def _press(p, loc):
    loc.tap() if p.phone else loc.click()


SCROLL = "()=>[document.scrollingElement,...document.querySelectorAll('#hub-center,.h-scroll,#u-hub')].filter(Boolean).map(e=>Math.round(e.scrollTop))"


def test_the_research_leaves_with_the_tap_once_and_back_returns_to_the_place(page):
    p = page
    _open(p)
    assert p.evaluate("window.scoutFast===true")
    assert p.evaluate("document.documentElement.hasAttribute('data-pg-iphone')") is p.app
    row = p.locator("#hub-rows tr[data-record]").nth(6)
    row.scroll_into_view_if_needed()
    p.wait_for_timeout(400)
    rid, before = row.get_attribute("data-record"), p.evaluate(SCROLL)
    p.reads.clear()
    _press(p, row.locator(".h-c-player").first)
    p.wait_for_selector("#hub-detail .h-card-head", timeout=30000)
    p.wait_for_timeout(2500)
    got = [u for u, _ in p.reads if "/api/upgrade/player-research" in u]
    line = [i for i, (u, _) in enumerate(p.reads) if "/api/upgrade/line?" in u]
    assert len(got) == 1, got
    assert rid.split("|", 2)[2] in got[0].replace("%7C", "|")
    if line:                                                  # CS2 on a phone: the touch itself already asked for the line
        assert [u for u, _ in p.reads].index(got[0]) - line[0] <= 3, p.reads[:8]
    p.keyboard.press("Escape") if not p.phone else p.evaluate("history.back()")
    p.wait_for_selector("#hub-card", state="hidden", timeout=15000)
    p.wait_for_timeout(600)
    assert p.evaluate(SCROLL) == before
    assert not p.errs, p.errs


def test_a_returning_open_asks_for_no_script_or_style_again(page):
    p = page
    _open(p)
    first = [u for u, _ in p.reads if u.split("?")[0].endswith((".js", ".css")) and "?v=" in u]
    names = [u.split("?")[0] for u, _ in p.reads if u.startswith("/upgrade/") and ".js" in u]
    assert len(names) == len(set(names)), names               # one address per module
    assert len(first) >= 9, first
    p.goto("about:blank")
    p.reads.clear()
    _open(p)
    kept = p.evaluate("""()=>performance.getEntriesByType('resource').filter(e=>/\\?v=[0-9a-f]{16}/.test(e.name)).map(e=>[e.name.split('?')[0].split('/').pop(),e.transferSize])""")
    assert kept and all(n == 0 for _, n in kept), kept
    assert not p.errs, p.errs
