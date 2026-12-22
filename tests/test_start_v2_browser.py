"""start-v2-1221: the rebuilt /start in a real browser. First screen of an in-app ad browser (390 x 664) for every ad angle: rating,
two-line headline, the priced Weekly button and the Monthly link all above the fold with the demo card starting under them; no
sideways scroll; the sport tabs, "Show n more", the phone Join bar's show rule and the page's own counter (what it sends, and that
Global Privacy Control sends nothing); two columns at 1440; the page under SCOUT_CSP=1 (no blocked script, style or beacon); with
script off the first sport shows every row and the Join bar stays on screen (the other sports need script, as on the page of before).
START_SHOTS=<folder> keeps first-screen and full-page pictures of each angle and of the home page at both sizes;
START_REVIEWS=<file> uses a saved /api/reviews answer instead of the fixture reviews. Skipped where Playwright or Chromium is
missing. Not in CI's default set: run by hand through heavy.py."""
import json
import os
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import pytest

import landing_funnel
import landing_v3
import seo
import server
import start_v2
from tests.test_landing_multi import _flags
from tests.test_landing_v3 import board, seed, srv  # noqa: F401
from tests.test_start_v2_1221 import PINS, RV, production_flags

sync_api = pytest.importorskip("playwright.sync_api")
SHOTS = Path(os.environ.get("START_SHOTS") or "")
PHONE, DESK = {"width": 390, "height": 664}, {"width": 1440, "height": 900}
ANGLES = (None, "v4_check", "v4_byhand", "v4_proof")
FONTS = "document.fonts.ready.then(() => document.fonts.check('800 36px Manrope') && document.fonts.check('400 16px Inter'))"


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except sync_api.Error as e:
            pytest.skip(f"chromium missing: {e}")
        yield b
        b.close()


@pytest.fixture
def base(srv, monkeypatch):  # noqa: F811
    production_flags(monkeypatch)
    monkeypatch.setenv("SCOUT_LANDING_STORY", "1")                  # the home page beside it: the live third pass
    _flags(monkeypatch, SCOUT_LANDING_MULTI2="1", SCOUT_LANDING_MULTI3="1")
    saved = os.environ.get("START_REVIEWS")
    seed(srv, monkeypatch, board(), rv=json.loads(Path(saved).read_text(encoding="utf-8")) if saved else RV, recs=False)
    monkeypatch.setattr(seo, "_CACHE", {})
    monkeypatch.setattr(seo, "_START2_FAIL", [0.0, 0.0])
    monkeypatch.setattr(start_v2, "_RV", [(object(), None, None)])
    if not saved:                                                    # the fixture reviews' own list; a saved live answer is read
        monkeypatch.setattr(seo, "START_QUOTES", PINS)               # with the shipped list (seo.START_QUOTES names live reviews)
        monkeypatch.setattr(seo, "START_HERO_QUOTE", 3)
    monkeypatch.setattr(landing_funnel, "_schedule", lambda: None)   # no file write from a timer after the test's data dir is gone
    landing_funnel.reset()
    landing_v3.reset()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    landing_v3.reset()
    landing_funnel.reset()


def open_page(browser, base, size, angle=None, script=True, init=None, path="/start"):
    ctx = browser.new_context(viewport=size, reduced_motion="reduce", java_script_enabled=script)
    host = urlparse(base).netloc
    ctx.route("**/*", lambda r: r.continue_() if urlparse(r.request.url).netloc == host else r.abort())   # this server only
    if init:
        ctx.add_init_script(init)
    pg = ctx.new_page()
    pg.errors, pg.beacons, pg.console = [], [], []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("console", lambda m: pg.console.append(m.text) if m.type in ("error", "warning") else None)
    pg.on("request", lambda r: pg.beacons.append(json.loads(r.post_data)) if r.url.endswith("/api/landing_funnel") else None)
    pg.goto(base + path + (f"?angle={angle}" if angle else ""), wait_until="load")
    if script:
        assert pg.evaluate(FONTS)                                    # the page's own fonts are in before anything is measured
    return ctx, pg


def words(pg, sel):
    return " ".join(pg.locator(sel).first.inner_text().split())


def box(pg, sel):
    return pg.locator(sel).first.bounding_box()


@pytest.mark.parametrize("angle", ANGLES, ids=[a or "default" for a in ANGLES])
def test_first_screen_of_an_in_app_browser(browser, base, angle):
    ctx, pg = open_page(browser, base, PHONE, angle)
    a, b, _sub = start_v2.ANGLES.get(angle, start_v2.DEFAULT)
    assert pg.locator("h1").inner_text().split("\n") == [a, b]
    h1 = box(pg, "h1")
    lh = pg.evaluate("parseFloat(getComputedStyle(document.querySelector('h1')).lineHeight)")
    assert h1["height"] < 2.3 * lh, (h1, lh)                         # exactly two lines: neither line wraps
    assert pg.evaluate("document.documentElement.scrollWidth") <= PHONE["width"]
    join, alt, pill, demo = box(pg, "#hero-join"), box(pg, ".hero .alt"), box(pg, ".pill"), box(pg, "#demo")
    assert pill["y"] < h1["y"] < join["y"] < alt["y"]
    assert join["height"] >= 56 and join["width"] >= 330 and alt["height"] >= 44
    assert alt["y"] + alt["height"] <= 480                           # the whole ask well above the fold of a 664 px screen
    assert alt["y"] + alt["height"] <= demo["y"] < 520               # and the fold lands on the product, not on blank space
    assert box(pg, ".tabs")["y"] + 46 <= PHONE["height"]             # the sport tabs are on the first screen
    assert words(pg, "#hero-join") == "Join for $9.99 a week →"
    assert words(pg, ".terms") == "Renews weekly · Cancel anytime · Every sport included"
    assert box(pg, ".terms")["height"] < 24                          # one line
    assert words(pg, ".hero .alt") == "Prefer monthly? $24.99 a month →"
    assert pg.locator(".hq").count() == (1 if angle == "v4_proof" else 0)
    # the rating names the membership; the site's own figure (the ads' number) is a second pill, or sits under the member quote
    assert words(pg, ".pill [aria-hidden=true]:not(.star)") == "4.83 · 670 membership reviews on Whop"
    assert box(pg, ".pill")["x"] + box(pg, ".pill")["width"] <= PHONE["width"] - 16 and box(pg, ".pill")["height"] <= 34
    if angle == "v4_proof":
        assert pg.locator(".pill").count() == 1 and words(pg, ".hq span + span").endswith("member reviews on this site")
    else:
        assert pg.locator(".pill").count() == 2 and words(pg, ".pill.p2 [aria-hidden=true]:not(.star)").endswith("member reviews on this site")
        assert box(pg, ".pill.p2")["y"] + box(pg, ".pill.p2")["height"] <= h1["y"]
    key = box(pg, "#st-p-nba .key")                                  # the first row's figures are named right over it
    assert words(pg, "#st-p-nba .key").startswith("Reading the first row:") and key["y"] + key["height"] <= box(pg, "#st-r-nba > li.r")["y"]
    assert not pg.locator("#dock").is_visible() or pg.evaluate("getComputedStyle(document.getElementById('dock')).opacity") == "0"
    assert pg.errors == []
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        name = angle or "default"
        pg.screenshot(path=str(SHOTS / f"v2-{name}-390-first.png"))
        if angle in (None, "v4_check"):
            pg.add_style_tag(content="#dock{display:none!important}")   # a fixed bar repeats down a stitched full-page picture
            pg.screenshot(path=str(SHOTS / f"v2-{name}-390-full.png"), full_page=True)
    ctx.close()


def test_phone_tabs_more_rows_join_bar_and_counter(browser, base):
    ctx, pg = open_page(browser, base, PHONE, "v4_check")
    pg.evaluate("document.addEventListener('click', e => { if (e.target.closest('a[href^=\"https://\"]')) e.preventDefault(); })")
    assert pg.beacons == [{"e": "view", "v": "v2", "a": "v4_check", "pos": "", "plan": ""}]
    # NBA is open with the saved card's row first, its chart under it, three rows, then the button
    assert pg.locator("#st-p-nba").is_visible() and not pg.locator("#st-p-nfl").is_visible()
    assert pg.locator("#st-r-nba > li.r:visible").count() == 3 and pg.locator("#st-r-nba > li.rp").is_visible()
    assert "Power forward" in pg.locator("#st-r-nba > li").first.inner_text()
    assert pg.locator("#st-r-nba .bars > li").count() == 10
    over = pg.evaluate("""() => [...document.querySelectorAll('#demo *')].filter(e => { const r = e.getBoundingClientRect();
        return r.width > 0 && (r.right > innerWidth + 1 || r.left < -1); }).length""")
    assert over == 0                                                 # nothing in the demo is cut off sideways
    pg.locator("#st-p-nba .all-b").click()
    assert pg.locator("#st-r-nba > li.r:visible").count() == 5 and not pg.locator("#st-p-nba .all-b").is_visible()
    pg.locator("#st-t-nfl").click()
    assert pg.locator("#st-p-nfl").is_visible() and not pg.locator("#st-p-nba").is_visible()
    assert "Under 5.5 8 of 10 · Average 3.6 · Median 4" in pg.locator("#st-p-nfl .rp-s").inner_text()
    pg.keyboard.press("ArrowRight")
    assert pg.locator("#st-p-cs2").is_visible() and pg.evaluate("document.activeElement.id") == "st-t-cs2"
    assert pg.locator("#st-p-cs2 .rp").count() == 0                  # CS2: rows only
    assert [b["e"] for b in pg.beacons] == ["view", "rows_more", "sport_tap"]
    # the phone bar: hidden on the first screen, shown once the hero button is off the top, hidden again beside a plan button
    dock = "getComputedStyle(document.getElementById('dock')).opacity"
    assert pg.evaluate(dock) == "0"
    pg.evaluate("document.getElementById('reviews').scrollIntoView()")
    pg.wait_for_timeout(350)
    assert pg.evaluate(dock) == "1" and pg.locator("#dock").inner_text().split("\n")[0] == "$9.99/week"
    pg.locator("#dock a").click()
    pg.evaluate("document.querySelector('.pl .btn').scrollIntoView({block: 'center'})")
    pg.wait_for_timeout(350)
    assert pg.evaluate(dock) == "0"
    pg.locator(".pl .btn").nth(0).click()
    pg.locator(".pl .btn").nth(1).click()
    pg.locator(".dc a").click()
    pg.locator("#fin-join").scroll_into_view_if_needed()
    pg.wait_for_timeout(350)
    assert pg.evaluate(dock) == "0"
    pg.locator("#fin-join").click()
    pg.locator(".fin .alt").first.click()
    pg.evaluate("window.scrollTo(0, 0)")
    pg.locator("#hero-join").click()
    pg.wait_for_timeout(100)
    got = [(b["e"], b["pos"], b["plan"]) for b in pg.beacons[3:]]
    assert got == [("join_click", "sticky", "weekly"), ("join_click", "plans_weekly", "weekly"), ("join_click", "plans_monthly", "monthly"),
                   ("discord_click", "", ""), ("join_click", "final", "weekly"), ("join_click", "final", "monthly"),
                   ("join_click", "hero", "weekly")]
    assert all(b["v"] == "v2" and b["a"] == "v4_check" for b in pg.beacons) and pg.errors == []
    ctx.close()


def test_privacy_signal_sends_nothing_and_an_unknown_angle_is_other(browser, base):
    ctx, pg = open_page(browser, base, PHONE, "v4_check", init="Object.defineProperty(navigator, 'globalPrivacyControl', {get: () => true})")
    pg.locator("#st-t-nfl").click()
    pg.wait_for_timeout(100)
    assert pg.beacons == [] and pg.locator("#st-p-nfl").is_visible()   # the page works; nothing is sent
    ctx.close()
    ctx, pg = open_page(browser, base, PHONE, "zz%3Cb%3E")
    assert pg.beacons == [{"e": "view", "v": "v2", "a": "other", "pos": "", "plan": ""}]
    assert pg.locator("h1").inner_text().split("\n") == list(start_v2.DEFAULT[:2])
    ctx.close()
    ctx, pg = open_page(browser, base, PHONE, None, path="/start?sp=cs2")
    assert pg.locator("#st-p-cs2").is_visible() and [b["a"] for b in pg.beacons] == ["none"]
    ctx.close()


@pytest.mark.parametrize("angle", ANGLES, ids=[a or "default" for a in ANGLES])
def test_desktop_two_columns(browser, base, angle):
    ctx, pg = open_page(browser, base, DESK, angle)
    a, b, _sub = start_v2.ANGLES.get(angle, start_v2.DEFAULT)
    assert pg.locator("h1").inner_text().split("\n") == [a, b]
    left, demo, join = box(pg, ".hero-l"), box(pg, "#demo"), box(pg, "#hero-join")
    assert left["x"] + left["width"] <= demo["x"] and abs(demo["y"] - left["y"]) < 80      # side by side
    assert join["width"] <= 420 and join["y"] + join["height"] < DESK["height"]
    slack = pg.evaluate("""() => { const h = document.querySelector('h1'), w = document.createTreeWalker(h, NodeFilter.SHOW_TEXT), right = [];
        for (let n; (n = w.nextNode());) { const r = document.createRange(); r.selectNodeContents(n); right.push(...[...r.getClientRects()].map(x => x.right)); }
        return h.getBoundingClientRect().right - Math.max(...right); }""")
    assert slack >= 24, slack                                        # the longest headline line is not a pixel from wrapping
    assert box(pg, ".hero .alt")["y"] + 44 <= DESK["height"]
    assert not pg.locator("#dock").is_visible()                      # no sticky bar on desktop
    assert pg.locator("#st-p-nba").is_visible() and pg.evaluate("document.documentElement.scrollWidth") <= DESK["width"]
    assert pg.errors == []
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        name = angle or "default"
        pg.screenshot(path=str(SHOTS / f"v2-{name}-1440-first.png"))
        if angle in (None, "v4_check"):
            pg.screenshot(path=str(SHOTS / f"v2-{name}-1440-full.png"), full_page=True)
    ctx.close()


@pytest.mark.parametrize("width", (320, 360, 430, 768, 1024, 1280))
def test_other_widths_fit_with_a_two_line_headline(browser, base, width):
    for angle in ANGLES:
        ctx, pg = open_page(browser, base, {"width": width, "height": 800}, angle)
        over = pg.evaluate("""() => [...document.querySelectorAll('header *, main *, footer *')].filter(e => { const r = e.getBoundingClientRect();
            return r.width > 0 && !e.closest('.sr-only') && (r.right > innerWidth + 1 || r.left < -1); }).map(e => String(e.className || e.tagName))""")
        assert over == [], (width, angle, over[:6])
        assert pg.evaluate("document.documentElement.scrollWidth") <= width, (width, angle)
        lh = pg.evaluate("parseFloat(getComputedStyle(document.querySelector('h1')).lineHeight)")
        assert box(pg, "h1")["height"] < 2.3 * lh, (width, angle)
        # each rating pill is one line inside its own outline (a shrunk pill wraps its words without any sideways scroll)
        pills = pg.evaluate("""() => [...document.querySelectorAll('.pill')].map(e => { const t = e.lastElementChild, r = e.getBoundingClientRect();
            return [Math.round(t.getBoundingClientRect().height), e.scrollWidth - e.clientWidth, Math.round(r.height),
                    t.getBoundingClientRect().right <= r.right && r.right <= innerWidth - 12]; })""")
        assert len(pills) == (1 if angle == "v4_proof" else 2), (width, angle, pills)
        assert all(text_h <= 24 and extra <= 1 and h <= 34 and inside for text_h, extra, h, inside in pills), (width, angle, pills)
        if SHOTS.parts and angle is None and width == 320:
            pg.screenshot(path=str(SHOTS / "v2-default-320-first.png"))
        if SHOTS.parts and angle == "v4_check" and width in (768, 1024):
            pg.screenshot(path=str(SHOTS / f"v2-v4_check-{width}-full.png"), full_page=True)
        ctx.close()


def test_under_the_content_security_policy_nothing_is_blocked_and_the_counter_counts(browser, base, monkeypatch):
    monkeypatch.setenv("SCOUT_CSP", "1")
    for size in (PHONE, DESK):
        ctx, pg = open_page(browser, base, size, "v4_check")         # open_page also waits for the page's own fonts
        policy = pg.evaluate("fetch(location.href).then(r => r.headers.get('content-security-policy'))")
        assert policy and "script-src 'self' 'unsafe-inline'" in policy and "connect-src 'self'" in policy
        assert pg.evaluate("document.documentElement.classList.contains('js')")                   # the inline script ran
        assert pg.evaluate("getComputedStyle(document.querySelector('.btn-xl')).height") == "56px"   # the inline style applied
        assert pg.evaluate("getComputedStyle(document.querySelector('.mark')).backgroundImage").endswith('/favicon-96.png")')
        pg.locator("#st-t-nfl").click()
        assert pg.locator("#st-p-nfl").is_visible()
        pg.wait_for_timeout(200)
        assert [b["e"] for b in pg.beacons] == ["view", "sport_tap"]
        assert not [m for m in pg.console + pg.errors if "content security policy" in m.lower() or "refused to" in m.lower()], pg.console
        assert pg.console == [] and pg.errors == []
        ctx.close()
    totals = landing_funnel.admin_view()["totals"]                   # and the server counted them: the beacon was not blocked
    assert totals == {"view": 2, "sport_tap": 2}, totals


def test_without_script_the_first_sport_shows_every_row(browser, base):
    ctx, pg = open_page(browser, base, PHONE, script=False)
    assert pg.locator("#st-p-nba").is_visible() and not pg.locator("#st-p-nba .all-b").is_visible()   # as on the page of before
    assert pg.locator("#st-r-nba > li.r:visible").count() == 5 and pg.locator("#dock").is_visible()
    assert pg.locator("#hero-join").get_attribute("href").startswith("https://whop.com/checkout/plan_4zOzRl7roBDFf")
    ctx.close()


@pytest.mark.skipif(not SHOTS.parts, reason="pictures only when START_SHOTS is set")
@pytest.mark.parametrize("size", (PHONE, DESK), ids=["390", "1440"])
def test_home_page_pictures_for_comparison(browser, base, size):
    ctx, pg = open_page(browser, base, size, path="/")
    SHOTS.mkdir(parents=True, exist_ok=True)
    pg.wait_for_timeout(600)
    pg.screenshot(path=str(SHOTS / f"home-{size['width']}-first.png"))
    pg.add_style_tag(content="#dock{display:none!important}")
    pg.screenshot(path=str(SHOTS / f"home-{size['width']}-full.png"), full_page=True)
    ctx.close()
