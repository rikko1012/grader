"""The second-pass multi-sport landing in a real browser at 268, 390 and 1440 px: nothing scrolls or is cut off sideways, the
board's sport tabs and the card's L5 / L10 / L20 buttons work, the three devices hold the new real screens, and with script off
or reduced motion every block is its finished frame. Fixture reviews only; no third-party request besides the fonts."""
import os
import threading
from datetime import timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import pytest

import landing_multi
import landing_v3
import server
from tests.test_landing_multi import _flags
from tests.test_landing_multi2 import BY
from tests.test_landing_v3 import JOIN, board, seed, srv  # noqa: F401

sync_api = pytest.importorskip("playwright.sync_api")
SHOTS = Path(os.environ.get("LANDING_SHOTS") or "")
SIZES = ({"width": 268, "height": 640}, {"width": 390, "height": 844}, {"width": 1440, "height": 900})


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
def base(srv, monkeypatch):
    monkeypatch.setenv("SCOUT_LANDING_STORY", "1")
    for k in ("SCOUT_LANDING_FEATURES", "SCOUT_LANDING_HERO", "SCOUT_LANDING_PRO", "SCOUT_LANDING_AD"):
        monkeypatch.delenv(k, raising=False)
    for k in ("SCOUT_SOCCER_ENABLED", "SCOUT_TENNIS_ENABLED", "SCOUT_DOTA_ENABLED", "SCOUT_NEWSPORT_MEMBER_CBB", "SCOUT_NEWSPORT_MEMBER_CFB",
              "SCOUT_NEWSPORT_MEMBER_NHL", "SCOUT_NEWSPORT_MEMBER_VALORANT", "SCOUT_NEWSPORT_MEMBER_COD"):
        monkeypatch.setenv(k, "1")                                   # the longest page: every sport tab the page can name
    _flags(monkeypatch, SCOUT_LANDING_MULTI2="1")
    monkeypatch.setattr(landing_multi, "_now", lambda: BY - timedelta(hours=20))    # served at once (owner 2026-12-12): a day before the last saved game
    seed(srv, monkeypatch, board())
    landing_v3.reset()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    landing_v3.reset()


OVER = """() => [...document.querySelectorAll('#board *, .mt-grid *, .c2 *, .ml *, .ms *, .bn-t *, .mdv-cap, #sports *, .foot *')].filter(e => {
    if (e.closest('.mb-tabs')) return false;                         /* the board's tab strip scrolls sideways by design */
    const r = e.getBoundingClientRect(); return r.width > 0 && (r.right > innerWidth + 1 || r.left < -1); }).map(e => e.className || e.tagName)"""
# inside the card nothing is clipped: every text box fits its parent (the decorative tab row hides what does not fit by rule)
CLIP = """() => [...document.querySelectorAll('.c2 *, #board .b2-r *')].filter(e => !e.closest('.c2-tabs') && e.children.length === 0 &&
    getComputedStyle(e).textOverflow !== 'ellipsis' && e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== 'inline').map(e => e.className + ':' + e.textContent)"""


@pytest.mark.parametrize("size", SIZES, ids=["268", "390", "1440"])
def test_second_pass_landing_fits_and_works(browser, base, size):
    ctx = browser.new_context(viewport=size, reduced_motion="reduce")
    asked = []
    ctx.on("request", lambda r: asked.append(r.url))
    ctx.route("https://fonts.*/**", lambda r: r.abort())
    pg = ctx.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(base + "/", wait_until="load")
    assert pg.locator("h1").inner_text().replace("\n", " ") == "Every player prop. Every app. One graded board."
    assert pg.evaluate("document.documentElement.scrollWidth") <= size["width"]            # no sideways scroll
    assert pg.evaluate("document.body.classList.contains('multi2')")
    # the sport tabs: NBA open first, a click opens NFL, the arrow key moves on (the strip's order: CS2, NBA, NFL)
    assert pg.locator("#mb-p-nba").is_visible() and not pg.locator("#mb-p-nfl").is_visible()
    pg.locator("#mb-t-nfl").click()
    assert pg.locator("#mb-p-nfl").is_visible() and not pg.locator("#mb-p-nba").is_visible()
    assert pg.locator("#mb-t-nfl").get_attribute("aria-selected") == "true"
    pg.keyboard.press("ArrowRight")
    assert pg.locator("#mb-p-cs2").is_visible() and pg.evaluate("document.activeElement.id") == "mb-t-cs2"
    for k in ("cs2", "nfl", "nba"):
        pg.locator(f"#mb-t-{k}").click()
        assert pg.evaluate("document.documentElement.scrollWidth") <= size["width"]
        assert pg.evaluate(OVER) == [] and pg.evaluate(CLIP) == [], k
        rows = pg.locator(f"#mb-p-{k} .b2-r")
        assert rows.count() >= 3 and all(rows.nth(i).locator(".b2-c").count() == 5 for i in range(rows.count()))
    # the sports switcher: all 12 tabs reachable, a new board's panel says what it shows
    assert pg.locator("#sports [role=tab]").count() == 12
    pg.locator("#sp-t-nhl").click()
    assert pg.locator("#sp-p-nhl").is_visible() and "model estimate where the model has one" in pg.locator("#sp-p-nhl").inner_text()
    assert pg.evaluate(OVER) == []
    # the three devices hold the new real screens in a reserved box
    box = pg.locator("#mdv .mdv-st").bounding_box()
    assert box["width"] > 180 and (1.4 < box["height"] / box["width"] < 1.55 if size["width"] < 768 else 0.6 < box["height"] / box["width"] < 0.72)
    assert pg.locator("#mdv img").count() == 5 and pg.locator("#mtr .mtr-c").count() == 0 and "Lines move; the live board is inside." in pg.locator(".mdv-cap").inner_text()
    assert all("/landing/multi2-" in (pg.locator("#mdv img").nth(i).get_attribute("src") or "") for i in range(5))
    # the card: L10 open (10 bars, every one at its full height with reduced motion); L20 shows 20 bars and its own count
    bars = pg.locator(".c2-bars li:visible")
    assert bars.count() == 10 and pg.locator(".c2-w.on").inner_text() == "L10"
    assert pg.evaluate("[...document.querySelectorAll('.c2-bars li')].filter(e => e.offsetParent).every(e => e.querySelector('i').getBoundingClientRect().height >= 2)")
    b20 = pg.locator(".c2-w").nth(2)
    b20.scroll_into_view_if_needed()
    b20.click()
    assert b20.get_attribute("aria-pressed") == "true" and pg.locator(".c2-w").nth(1).get_attribute("aria-pressed") == "false"
    assert pg.locator("#mc-say").inner_text() == f"{b20.get_attribute('data-k')} of {b20.get_attribute('data-n')}" and bars.count() == 20
    assert pg.evaluate("(() => { const c = document.querySelector('.c2-bars').getBoundingClientRect(); return [...document.querySelectorAll('.c2-bars li')].every(e => { const r = e.getBoundingClientRect(); return r.left >= c.left - 1 && r.right <= c.right + 1; }); })()")
    pg.locator(".c2-w").nth(0).click()
    assert bars.count() == 5 and pg.evaluate(OVER) == [] and pg.evaluate(CLIP) == []
    assert pg.locator(".ms-leg").count() >= 2 and pg.locator(".ml-t li").count() >= 2
    joins = pg.locator("a.btn:visible")
    assert joins.count() >= 3 and all(joins.nth(i).get_attribute("href") == JOIN for i in range(joins.count()))
    if size["width"] < 768:
        pg.evaluate("window.scrollTo(0, document.body.scrollHeight * 0.4)")
        pg.wait_for_timeout(300)
        assert pg.locator("#dock").is_visible()                                              # the phone bar: Join stays in reach
        # dock-1213: the bar holds the price and the Join button, nothing spills out of it or is cut off
        assert pg.locator("#dock .btn-dock").is_visible() and "/mo" in pg.locator("#dock .dk-t").inner_text()
        if pg.locator("#dock .dk2-ar").is_visible():                                         # the arrow sits in the middle of its circle
            off = pg.evaluate("""() => { const c = document.querySelector('#dock .dk2-ar').getBoundingClientRect(),
                a = document.querySelector('#dock .dk2-ar svg').getBoundingClientRect();
                return [Math.abs((c.left + c.right) / 2 - (a.left + a.right) / 2), Math.abs((c.top + c.bottom) / 2 - (a.top + a.bottom) / 2)] }""")
            assert max(off) <= 0.6, off
        assert pg.evaluate("""() => { const d = document.getElementById('dock').getBoundingClientRect();
            return [...document.querySelectorAll('#dock *')].filter(e => { const r = e.getBoundingClientRect();
              return r.width > 0 && (r.right > d.right + .5 || r.left < d.left - .5 || r.bottom > d.bottom + .5 || r.top < d.top - .5); })
              .map(e => e.className + ':' + e.textContent) }""") == []
    hosts = {urlparse(u).netloc for u in asked if not u.startswith("data:")}
    assert hosts <= {urlparse(base).netloc, "fonts.googleapis.com", "fonts.gstatic.com"}, hosts
    assert errors == []
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        pg.evaluate("window.scrollTo(0, 0)")
        pg.wait_for_timeout(300)
        pg.screenshot(path=str(SHOTS / f"landing-multi2-{size['width']}.png"), full_page=True)
    ctx.close()


def test_the_phone_tour_plays_and_keeps_every_scene_on_phones(browser, base):
    for size in (SIZES[1], SIZES[2]):
        ctx = browser.new_context(viewport=size)
        ctx.route("https://fonts.*/**", lambda r: r.abort())
        pg = ctx.new_page()
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(base + "/", wait_until="load")
        pg.wait_for_function("document.querySelectorAll('#mtr .mtr-vp img').length >= 9", timeout=15000)
        # the tour's later strips (NFL, CS2, the card and its four tabs) are all asked for, each a checked picture
        srcs = pg.evaluate("[...document.querySelectorAll('#mtr img')].map(i => new URL(i.src).pathname)")
        assert sorted(s[len("/landing/multi2-tour-"):-5] for s in srcs) == sorted(["bar", "nav", "nba", "nfl", "cs2", "card", "tabs", "card-results", "card-minutes", "card-lines", "card-stats"])
        assert pg.locator("#mtr .mtr-c").count() == 1 and pg.locator("#mtr .mtr-tap").count() == 1
        assert pg.evaluate("document.documentElement.scrollWidth") <= size["width"] and errors == []
        ctx.close()


def test_without_script_every_saved_board_and_the_whole_card_show(browser, base):
    ctx = browser.new_context(viewport=SIZES[1], java_script_enabled=False)
    ctx.route("https://fonts.*/**", lambda r: r.abort())
    pg = ctx.new_page()
    pg.goto(base + "/", wait_until="load")
    assert all(pg.locator(f"#mb-p-{s}").is_visible() for s in ("nba", "nfl", "cs2"))
    assert pg.locator(".c2-bars li:visible").count() == 10 and pg.locator("#mc-say").inner_text().endswith("of 10")
    assert pg.evaluate("[...document.querySelectorAll('.c2-bars li')].filter(e => e.offsetParent).every(e => e.querySelector('i').getBoundingClientRect().height >= 2)")
    assert pg.evaluate("document.documentElement.scrollWidth") <= SIZES[1]["width"]
    assert all(pg.locator(f"#sp-p-{s}").is_visible() for s in ("nba", "dota", "cbb", "cod"))    # every sport's lists, no tab needed
    ctx.close()
