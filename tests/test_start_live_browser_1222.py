"""start-live-1222: the ad landing page at /start in a real browser, the server's own handler behind it and SCOUT_CSP=1. The recording
plays and goes round, nothing moves while the page loads, no sideways scroll, the join bar comes and goes, a Join tap is counted and
leads to the weekly checkout; reduced motion keeps the still and never asks for the recording; without script every word and picture is
there; Global Privacy Control sends nothing. Skipped where Playwright or the browser is missing. Not in CI's default set: run by hand
through heavy.py (START_BROWSER=webkit for the second engine)."""
import json
import os
import threading
from http.server import ThreadingHTTPServer
from urllib.parse import urlparse

import pytest

import server
from tests.test_landing_v3 import seed, srv  # noqa: F401
from tests.test_start_live_1222 import _fresh  # noqa: F401  (the autouse set-up: data dir, plans, member tabs, no timers)

sync_api = pytest.importorskip("playwright.sync_api")
PHONE, DESK = {"width": 390, "height": 664}, {"width": 1440, "height": 900}
WATCH = """window.__cls=0;window.__csp=[];try{new PerformanceObserver(l=>{for(const e of l.getEntries())if(!e.hadRecentInput)window.__cls+=e.value})
.observe({type:'layout-shift',buffered:true})}catch(e){};document.addEventListener('securitypolicyviolation',e=>window.__csp.push(e.blockedURI))"""


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        try:
            b = getattr(pw, os.environ.get("START_BROWSER") or "chromium").launch()
        except sync_api.Error as e:
            pytest.skip(f"browser missing: {e}")
        yield b
        b.close()


@pytest.fixture
def base(srv, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_SEO", "1")
    monkeypatch.setenv("SCOUT_CSP", "1")
    seed(srv, monkeypatch, None, rv=None, recs=False)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def opened(browser, base, size, path="/start?utm_source=meta&angle=v4_check", init="", **kw):
    ctx = browser.new_context(viewport=size, **kw)
    host, asked = urlparse(base).netloc, []

    def route(r):
        asked.append((r.request.url, r.request.post_data))
        r.continue_() if urlparse(r.request.url).netloc == host else r.abort()       # this server only
    ctx.route("**/*", route)
    ctx.add_init_script(WATCH + ";" + init)
    p = ctx.new_page()
    p.goto(base + path, wait_until="load")
    return ctx, p, asked


def until(p, js, seconds=15):
    """Wait for a script expression (Playwright's own wait uses eval, which the page's security policy refuses)."""
    for _ in range(seconds * 10):
        if p.evaluate(js):
            return
        p.wait_for_timeout(100)
    raise AssertionError(js)


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["phone", "desktop"])
def test_first_screen_recording_join_bar_and_count(browser, base, size):
    ctx, p, asked = opened(browser, base, size)
    until(p, "document.getElementById('vid-box').classList.contains('on') && document.getElementById('vid').currentTime > .3")
    assert p.locator("h1").inner_text().split() == ["Stop", "tailing.", "Check", "it", "first."]
    box = p.locator("#hero-join").bounding_box()
    assert box["y"] + box["height"] < size["height"] and p.locator("#vid-still").bounding_box()["y"] < size["height"]      # button and app both in view
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if browser.browser_type.name == "chromium":        # Playwright's WebKit on Windows stops any looping <video> at its end, also on an empty page
        p.evaluate("document.getElementById('vid').currentTime = 11.6")
        until(p, "(() => { const v = document.getElementById('vid'); return !v.paused && v.currentTime > .4 && v.currentTime < 5 })()")
    bar = p.locator("#dock")
    assert "show" not in (bar.get_attribute("class") or "")
    p.evaluate("scrollTo(0, document.getElementById('proof').offsetTop)")
    until(p, "document.getElementById('dock').classList.contains('show')")
    assert bar.is_visible() == (size is PHONE)
    p.evaluate("document.getElementById('plans').scrollIntoView({block: 'center'})")
    until(p, "!document.getElementById('dock').classList.contains('show')")                       # never over the plans
    assert p.evaluate("window.__cls") < .02 and all("t.whop.tw" in u for u in p.evaluate("window.__csp"))
    p.evaluate("scrollTo(0, 0)")
    p.click("#hero-join", no_wait_after=True)
    p.wait_for_timeout(500)
    sent = [json.loads(b) for u, b in asked if "/api/landing_funnel" in u]
    assert sent == [{"e": "view", "v": "v2", "a": "v4_check", "pos": "", "plan": ""}, {"e": "join_click", "v": "v2", "a": "v4_check", "pos": "hero", "plan": "weekly"}]
    assert any("plan_4zOzRl7roBDFf" in u for u, _b in asked)
    ctx.close()


def test_reduced_motion_keeps_the_still_and_never_asks_for_the_recording(browser, base):
    ctx, p, asked = opened(browser, base, PHONE, reduced_motion="reduce")
    p.wait_for_timeout(1200)
    assert p.locator("#vid-still").is_visible() and p.evaluate("getComputedStyle(document.getElementById('vid')).display") == "none"
    assert not [u for u, _b in asked if u.endswith((".mp4", ".webm"))]
    ctx.close()


def test_without_script_every_word_and_picture_is_there(browser, base):
    ctx, p, asked = opened(browser, base, PHONE, path="/start?angle=v4_byhand", java_script_enabled=False)
    assert p.locator("h1").inner_text().split() == ["By", "hand,", "or", "on", "one", "board."]
    for sel in ("#hero-join", "#proof", "#plans-weekly", "#plans-monthly", "#reviews", "#close-join", "footer"):
        assert p.locator(sel).first.is_visible(), sel
    assert p.locator("#hero-join").get_attribute("href").startswith("https://whop.com/checkout/plan_4zOzRl7roBDFf")
    ctx.close()


def test_global_privacy_control_sends_nothing(browser, base):
    ctx, p, asked = opened(browser, base, PHONE, init="Object.defineProperty(navigator,'globalPrivacyControl',{get:()=>true})")
    p.wait_for_timeout(800)
    p.click("#hero-join", no_wait_after=True)
    p.wait_for_timeout(300)
    assert not [u for u, _b in asked if "landing_funnel" in u or "t.whop.tw" in u]
    ctx.close()
