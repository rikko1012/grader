"""The multi-sport landing in a real browser at 390 and 1440: no sideways scroll, no page error, nothing requested beyond the page
and the app's own fonts, the sport tabs switch the saved-example board by click and keyboard, the phone bar offers Join, and with
script off every saved board is shown. LANDING_SHOTS=<folder> keeps a full-page screenshot per width (landing-multi-<width>.png).
Skipped where Playwright or Chromium is missing."""
import os
import threading
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import pytest

import landing_multi
import landing_v3
import server
from tests.test_landing_multi import _flags
from tests.test_landing_v3 import JOIN, REVIEWS, board, seed, srv  # noqa: F401

sync_api = pytest.importorskip("playwright.sync_api")
SHOTS = Path(os.environ.get("LANDING_SHOTS") or "")
SIZES = ({"width": 390, "height": 844}, {"width": 1440, "height": 900})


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
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    monkeypatch.setenv("SCOUT_DOTA_ENABLED", "1")
    _flags(monkeypatch)
    monkeypatch.setattr(landing_multi, "_now", lambda: datetime(2026, 12, 12, tzinfo=timezone.utc))
    seed(srv, monkeypatch, board())
    landing_v3.reset()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    landing_v3.reset()


@pytest.mark.parametrize("size", SIZES, ids=["390", "1440"])
def test_multi_landing_fits_and_works(browser, base, size):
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
    assert pg.evaluate("document.body.classList.contains('multi')")
    # the sport tabs: NBA open first, a click opens NFL, the arrow key moves on to CS2
    assert pg.locator("#mb-p-nba").is_visible() and not pg.locator("#mb-p-nfl").is_visible()
    pg.locator("#mb-t-nfl").click()
    assert pg.locator("#mb-p-nfl").is_visible() and not pg.locator("#mb-p-nba").is_visible()
    assert pg.locator("#mb-t-nfl").get_attribute("aria-selected") == "true"
    pg.keyboard.press("ArrowRight")
    assert pg.locator("#mb-p-cs2").is_visible() and pg.evaluate("document.activeElement.id") == "mb-t-cs2"
    assert pg.evaluate("document.documentElement.scrollWidth") <= size["width"]
    pg.locator("#mb-t-nba").click()
    # nothing in the board window is cut off sideways
    over = pg.evaluate("""() => [...document.querySelectorAll('#board *, .mt-grid *, .mc *, .ml *, .ms *, .bn-t *, .mdv-cap')].filter(e => {
        const r = e.getBoundingClientRect(); return r.width > 0 && (r.right > innerWidth + 1 || r.left < -1); }).length""")
    assert over == 0
    # the sports switcher (the upgrade pass's own script) opens a sport's prop lists
    pg.locator("#sp-t-nfl").click()
    assert pg.locator("#sp-p-nfl").is_visible() and "Pass completions" in pg.locator("#sp-p-nfl").inner_text()
    # the three devices hold the three real screens in a reserved box (the pictures are lazy: the box never depends on them)
    box = pg.locator("#mdv .mdv-st").bounding_box()
    assert box["width"] > 250 and (1.4 < box["height"] / box["width"] < 1.55 if size["width"] < 768 else 0.6 < box["height"] / box["width"] < 0.72)   # phones: one whole phone (mob-1211, tour-1211)
    assert pg.locator("#mdv img").count() == 5 and pg.locator("#mtr .mtr-c").count() == 0 and "Not current picks" in pg.locator(".mdv-cap").inner_text()
    # the card demo's recount: opening another window moves the sentence to that window's own tally
    t20 = pg.locator(".mc-t").nth(2)
    t20.scroll_into_view_if_needed()
    t20.click()
    assert t20.get_attribute("aria-pressed") == "true" and pg.locator(".mc-t").nth(1).get_attribute("aria-pressed") == "false"
    assert pg.locator("#mc-say").inner_text() == f"{t20.get_attribute('data-k')} of the last {t20.get_attribute('data-n')}"
    assert pg.locator(".ms-leg").count() >= 2 and pg.locator(".ml-t li").count() >= 2
    joins = pg.locator("a.btn:visible")
    assert joins.count() >= 3 and all(joins.nth(i).get_attribute("href") == JOIN for i in range(joins.count()))
    if size["width"] < 768:
        pg.evaluate("window.scrollTo(0, document.body.scrollHeight * 0.4)")
        pg.wait_for_timeout(300)
        assert pg.locator("#dock").is_visible()                                              # the phone bar: Join stays in reach
    hosts = {urlparse(u).netloc for u in asked if not u.startswith("data:")}
    assert hosts <= {urlparse(base).netloc, "fonts.googleapis.com", "fonts.gstatic.com"}, hosts
    assert errors == []
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        pg.evaluate("window.scrollTo(0, 0)")
        pg.wait_for_timeout(300)
        pg.screenshot(path=str(SHOTS / f"landing-multi-{size['width']}.png"), full_page=True)
        pg.screenshot(path=str(SHOTS / f"landing-multi-{size['width']}-first.png"))
    ctx.close()


def test_without_script_every_saved_board_shows(browser, base):
    ctx = browser.new_context(viewport=SIZES[0], java_script_enabled=False)
    ctx.route("https://fonts.*/**", lambda r: r.abort())
    pg = ctx.new_page()
    pg.goto(base + "/", wait_until="load")
    assert all(pg.locator(f"#mb-p-{s}").is_visible() for s in ("nba", "nfl", "cs2"))
    ctx.close()


def test_saved_prop_practice(browser, base):
    ctx = browser.new_context(viewport={"width": 360, "height": 780}, has_touch=True, reduced_motion="reduce")
    try:
        pg = ctx.new_page()
        pg.goto(base + "/?sport=NFL&utm_source=mobile")
        assert pg.locator("#mb-p-nfl").is_visible()
        assert not pg.locator(".walk").is_visible()
        pg.locator("#mb-t-nba").tap()
        pg.locator("#mb-p-nba .study-link").first.tap()
        dialog = pg.locator("#study")
        assert dialog.is_visible() and "Andrew Nembhard" in dialog.inner_text()
        assert "8 of the last 10" in dialog.inner_text()
        dialog.get_by_text("L20", exact=True).tap()
        assert "14 of the last 20" in dialog.inner_text()
        dialog.get_by_text("Add to practice slip").tap()
        assert "Underdog practice slip" in dialog.inner_text()
        assert dialog.locator(".study-leg").count() == 2
        assert "Dennis Schroder" in dialog.inner_text()
        dialog.get_by_text("Swap second pick").tap()
        assert "Dennis Schroder" not in dialog.inner_text()
        assert "Andrew Nembhard" in dialog.inner_text()
        dialog.get_by_text("See membership plans").tap()
        assert not dialog.is_visible()
        assert pg.url.endswith("#pricing")
        assert pg.locator("#hero-cta .btn").get_attribute("href") == JOIN
        for button in pg.locator("#tools summary").all():
            button.tap()
            assert button.locator("..").locator("p").is_visible()
            button.tap()
        assert pg.evaluate("document.documentElement.scrollWidth") <= 360
    finally:
        ctx.close()


def test_phone_tour_control(browser, base):
    ctx = browser.new_context(viewport=SIZES[0])
    try:
        pg = ctx.new_page()
        pg.goto(base + "/?sport=cs2")
        pg.locator(".walk").wait_for(state="visible", timeout=7000)
        for i, label in enumerate(("grades", "projection", "across apps", "stats")):
            pg.locator(".walk button").nth(i).click()
            assert label in pg.locator(".walk p").inner_text()
            assert pg.locator("#walk-play").inner_text() == "Play"
        pg.locator("#walk-play").click()
        assert pg.locator("#walk-play").inner_text() == "Pause"
        pg.locator("#mb-p-cs2 .study-link").first.click()
        assert "Twistzz" in pg.locator("#study").inner_text()
        assert pg.locator("#study .study-bands button").count() == 1
    finally:
        ctx.close()
