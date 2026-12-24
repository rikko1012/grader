"""speed-1222, in Chromium and WebKit with real taps, both phone variants and desktop: a card's research leaves with the tap and is
asked for once; a returning open asks for no script or style again and never loads a module twice; Back returns to the same place."""
from urllib.parse import unquote

import pytest

import server
import whop_auth
from tests.test_app_speed_1222_browser import DESKTOP, PHONE, keeps, members  # noqa: F401
from tests.test_speed_pages_1217_browser import big  # noqa: F401
from tests.test_ui_v3_player_browser import setup
from tests.test_upgrade_browser import env  # noqa: F401

UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 PropGraderApp/1.0"     # local server only
ENGINES = [("chromium", PHONE, ""), ("chromium", PHONE, "app"), ("chromium", DESKTOP, ""), ("webkit", PHONE, ""), ("webkit", PHONE, "app")]


@pytest.fixture(params=ENGINES, ids=lambda x: f"{x[0]}-{x[1]['width']}{x[2]}")
def page(request, env, monkeypatch):  # noqa: F811
    from playwright.sync_api import sync_playwright
    name, size, app = request.param
    setup(env, monkeypatch, "dark")
    for k, v in (("SCOUT_RESEARCH_1220", "1"), ("UI_NEXT", "0"), ("SCOUT_CARD_LAYOUT", "3")):
        monkeypatch.setenv(k, v)
    with sync_playwright() as pw:
        # nothing outside this machine: a proxy nobody listens on (a route handler would turn the browser cache off)
        br = getattr(pw, name).launch(proxy={"server": "http://127.0.0.1:9", "bypass": "127.0.0.1"})
        phone = size is PHONE
        c = br.new_context(viewport=size, has_touch=phone, is_mobile=phone, **({"user_agent": UA} if app else {}))
        c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-open1", "url": env.url}])
        p = c.new_page()
        p.errs, p.reads, p.phone, p.app = [], [], phone, bool(app)
        p.on("pageerror", lambda e: p.errs.append(str(e)))
        p.on("request", lambda r: p.reads.append((r.url.replace(env.url, ""), r.method)))
        p.url0 = env.url + "/#scout/board?sport=cs2"
        yield p
        br.close()


def _open(p):
    p.goto(p.url0)
    p.wait_for_selector("#hub-rows tr[data-record]", state="attached", timeout=60000)
    p.wait_for_timeout(1500)


def _press(p, loc):
    if p.phone and p.context.browser.browser_type.name == "webkit" and p.evaluate("visualViewport.scale") != 1:
        # app-size-1224: Playwright's WebKit takes a page pixel for a screen pixel where the page is shown smaller; a finger is on the screen
        loc.scroll_into_view_if_needed()
        x, y = loc.evaluate("e => { const r = e.getBoundingClientRect(), k = visualViewport.scale; return [(r.left + r.width / 2) * k, (r.top + r.height / 2) * k]; }")
        return p.touchscreen.tap(x, y)
    loc.tap() if p.phone else loc.click()


SCROLL = "()=>[document.scrollingElement,...document.querySelectorAll('#hub-center,.h-scroll,#u-hub')].filter(Boolean).map(e=>Math.round(e.scrollTop))"
MUTE = "window.addEventListener('scout-card-ask',e=>e.stopImmediatePropagation(),true)"           # the card as it was: it asks by itself


@pytest.mark.parametrize("sport", ["cs2", "nba"])
def test_the_research_leaves_with_the_tap_once_and_back_returns_to_the_place(page, monkeypatch, sport):
    """without early cards (they read and send for every sport, test_cards_ready_1222_browser.py and the test below)"""
    monkeypatch.setenv("SCOUT_CARDS_READY", "0")
    p = page
    seen = {}
    for early in (False, True):
        q = p.context.new_page()
        q.phone, reads, errs = p.phone, [], []
        if not early:
            q.add_init_script(MUTE)
        q.on("pageerror", lambda e: errs.append(str(e)))
        q.on("request", lambda r: reads.append(r.url))
        q.goto(p.url0.replace("sport=cs2", "sport=" + sport))
        q.wait_for_selector(f"#hub-rows tr[data-record^='{sport}|']", state="attached", timeout=60000)
        q.wait_for_timeout(1500)
        assert q.evaluate("document.documentElement.hasAttribute('data-pg-iphone')") is p.app
        size = q.viewport_size
        q.set_viewport_size({"width": size["width"], "height": 560 if p.phone else 420})     # a short screen: the fixture's few rows scroll
        rows = q.locator("#hub-rows tr[data-record]")
        row = rows.nth(rows.count() - 1)
        for n in range(rows.count()):                      # rows off the screen have a guessed height until they were drawn once (content-visibility):
            rows.nth(n).evaluate("e=>e.scrollIntoView({block:'center'})")        # a jump to the last one moved as the real heights came in
            q.wait_for_timeout(60)
        q.wait_for_timeout(500)
        rid, before = row.get_attribute("data-record"), q.evaluate(SCROLL)
        spot = row.evaluate("e=>Math.round(e.getBoundingClientRect().top)")
        assert any(before), before
        reads.clear()
        _press(q, row.locator(".h-c-player").first)
        q.wait_for_selector("#hub-detail .h-card-head", timeout=30000)
        q.wait_for_function("performance.getEntriesByType('resource').some(e=>e.name.includes('player-research')&&e.responseEnd>0)", timeout=30000)
        q.wait_for_timeout(1500)
        got = [u for u in reads if "/api/upgrade/player-research" in u]
        assert len(got) == 1 and rid.split("|", 2)[2] in unquote(got[0]), got       # asked for once, for the tapped line
        seen[early] = (got[0].split("?")[1], q.evaluate("document.querySelector('#hub-detail').innerText"),
                       q.evaluate("()=>{const f=t=>performance.getEntriesByType('resource').find(e=>e.name.includes(t));return f('player-research').startTime-f('/api/upgrade/line?').responseEnd}"))
        q.evaluate("history.back()") if p.phone else q.keyboard.press("Escape")
        q.wait_for_selector("#hub-card", state="hidden", timeout=15000)
        q.wait_for_timeout(600)
        assert q.evaluate(SCROLL) == before and not errs, errs
        assert abs(row.evaluate("e=>Math.round(e.getBoundingClientRect().top)") - spot) <= 1       # the tapped row is where it was
        q.close()
    assert seen[False][:2] == seen[True][:2]                   # the same request and, word for word, the same finished card
    if sport == "cs2":
        assert seen[True][2] < 0 < seen[False][2], seen        # it left before the card's own answer was back; it waited for it before
    else:
        assert seen[True][2] > 0 and seen[False][2] > 0, seen  # the other sports ask as before: leaving early gained them nothing


@pytest.mark.parametrize("sport", ["cs2", "nba"])
def test_a_card_nobody_read_ahead_sends_its_line_and_its_research_together_once(page, sport):
    """early cards on, but none was read ahead (a phone that saves data here; every desktop): both answers are asked for at the tap"""
    p, reads, errs = page, [], []
    q = p.context.new_page()
    q.phone = p.phone
    q.add_init_script("Object.defineProperty(navigator,'connection',{value:{saveData:true},configurable:true})")
    q.on("pageerror", lambda e: errs.append(str(e)))
    q.on("request", lambda r: reads.append(r.url))
    q.goto(p.url0.replace("sport=cs2", "sport=" + sport))
    q.wait_for_selector(f"#hub-rows tr[data-record^='{sport}|']", state="attached", timeout=60000)
    q.wait_for_timeout(2500)
    cards = lambda: [u for u in reads if "/api/upgrade/line" in u or "/api/upgrade/player-research" in u]
    assert not cards(), cards()
    row = q.locator("#hub-rows tr[data-record]").first
    rid = row.get_attribute("data-record").split("|", 2)[2]
    _press(q, row.locator(".h-c-player").first)
    q.wait_for_function("performance.getEntriesByType('resource').some(e=>e.name.includes('player-research')&&e.responseEnd>0)", timeout=30000)
    q.wait_for_timeout(1500)
    got = cards()
    assert len(got) == 2 and all(rid in unquote(u) for u in got), got
    gap = q.evaluate("()=>{const f=t=>performance.getEntriesByType('resource').find(e=>e.name.includes(t));return f('player-research').startTime-f('/api/upgrade/line?').responseEnd}")
    assert gap < 0 and not errs, (gap, errs)
    q.close()


def test_a_returning_open_asks_for_no_script_or_style_again(page, monkeypatch):
    p, asked = page, []
    real = server.Handler.do_GET

    def get(h):                                                # everything that reached the server, by versioned or plain name
        if h.path.split("?")[0].endswith((".js", ".css")):
            asked.append(h.path)
        return real(h)
    monkeypatch.setattr(server.Handler, "do_GET", get)
    _open(p)
    first = [x.split("?")[0] for x in asked]
    assert len(first) >= 10 and len(first) == len(set(first)), asked      # every script and style once, one address per module
    p.goto("about:blank")
    asked.clear()
    _open(p)
    assert asked == [], asked
    assert not p.errs, p.errs


def test_an_unchanged_refresh_keeps_every_card_in_webkit(members, monkeypatch):  # noqa: F811
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.webkit.launch()
        try:
            keeps(b, members, monkeypatch)
        finally:
            b.close()
