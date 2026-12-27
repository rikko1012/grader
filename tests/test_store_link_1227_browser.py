"""The App Store link since the iPhone app is out (Dec 27, 2026 UTC): a row under Account in a browser, never in the app itself or on Android, and three quiet links on
the landing page. SCOUT_LAUNCH_OFF=store takes them away. STORE_SHOTS=<folder> keeps the pictures."""
import os
from pathlib import Path

import pytest

import landing_multi3
import whop_auth as w
from tests.test_account_delete_1224_browser import LIVE, browser, engines, held, real  # noqa: F401
from tests.test_landing_multi3_browser import base, open_, srv  # noqa: F401
from tests.test_stay_signed_in_1223 import APP, whop  # noqa: F401
from tests.test_upgrade_browser import env  # noqa: F401

SHOTS = os.environ.get("STORE_SHOTS")
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.6 Mobile/15E148 Safari/604.1"
ANDROID = "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36"
ROW = "#hub-tools-body .v3-getapp"


def shot(p, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        p.screenshot(path=str(Path(SHOTS) / f"store_{name}.png"))


def account(browser, real, size, theme, ua=None):  # noqa: F811
    c = browser.new_context(viewport={"width": size[0], "height": size[1]}, color_scheme=theme, **({"user_agent": ua, "is_mobile": True, "has_touch": True} if ua else {}))
    c.route("https://**/*", lambda r: r.abort())
    c.add_cookies([{"name": w.COOKIE, "value": held(), "url": real.url}])
    c.add_init_script("try{localStorage.setItem('scout-theme','%s');localStorage.setItem('scout-tour-v1','seen')}catch(e){}" % theme)
    p = c.new_page()
    p.errors = []
    p.set_default_timeout(20000)
    p.on("pageerror", lambda e: p.errors.append(str(e)) if "ResizeObserver" not in str(e) else None)
    p.goto(real.url + "/#/tools?v3=account")
    p.locator("#hub-tools-body .v3-acct").wait_for()
    p.wait_for_timeout(1200)
    return c, p


@pytest.mark.parametrize("name, size, theme, ua, there", [
    ("iphone", (402, 778), "dark", IPHONE, True), ("small", (320, 568), "light", IPHONE, True), ("computer", (1366, 850), "dark", None, True),
    ("app", (402, 778), "dark", APP, False), ("android", (402, 778), "dark", ANDROID, False)])
def test_the_row_under_account(browser, real, monkeypatch, name, size, theme, ua, there):  # noqa: F811
    for k, v in LIVE.items():
        monkeypatch.setenv(k, v)
    c, p = account(browser, real, size, theme, ua)
    try:
        row = p.locator(ROW)
        assert row.count() == int(there) and p.errors == []
        shot(p, name)
        if there:
            row.scroll_into_view_if_needed()
            shot(p, name + "_row")
            a, card, box = row.locator("a"), p.locator("#hub-tools-body .v3-acct").bounding_box(), row.bounding_box()
            link = a.bounding_box()
            assert a.get_attribute("href") == landing_multi3.STORE_URL and a.get_attribute("target") == "_blank" and link["height"] >= 44
            assert box["x"] == card["x"] and box["width"] == card["width"] and box["y"] >= card["y"] + card["height"]
            assert link["x"] >= box["x"] and link["x"] + link["width"] <= box["x"] + box["width"]
            assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    finally:
        c.close()


def test_switched_off_there_is_no_row(browser, real, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "store")
    c, p = account(browser, real, (402, 778), "dark", IPHONE)
    assert p.locator(ROW).count() == 0
    c.close()


@pytest.mark.parametrize("size", [(375, 667), (1280, 800)])
def test_the_links_on_the_landing_page(browser, base, size):  # noqa: F811
    c, p = open_(browser, base, {"width": size[0], "height": size[1]})
    links = p.locator(f'a[href="{landing_multi3.STORE_URL}"]')
    assert links.count() == 3 and (size[0] > 400 or p.evaluate("document.documentElement.scrollWidth <= innerWidth"))
    foot = p.locator(".foot a.appst")
    foot.scroll_into_view_if_needed()
    p.wait_for_timeout(500)
    shot(p, f"foot_{size[0]}")
    near = p.locator(".foot nav[aria-label=Footer] a").nth(1)
    look = "e => { const s = getComputedStyle(e), r = e.getBoundingClientRect(); return [s.color, s.fontSize, s.textDecorationLine, Math.round(r.height)]; }"
    assert foot.inner_text() == "iPhone app" and foot.evaluate(look) == near.evaluate(look)
    first = links.first
    first.scroll_into_view_if_needed()
    p.wait_for_timeout(700)
    shot(p, f"line_{size[0]}")
    c.close()


@pytest.mark.parametrize("ua, there", [(IPHONE, True), (APP, False)], ids=["browser", "app"])
def test_the_news_entry_is_not_told_to_people_in_the_app(browser, real, monkeypatch, ua, there):  # noqa: F811
    monkeypatch.setenv("SCOUT_WB_POLISH", "1")
    c, p = account(browser, real, (402, 778), "dark", ua)
    try:
        p.wait_for_function("window.scoutBell")
        p.evaluate("scoutBell.open('news')")
        p.wait_for_selector(".sc-bell__list .sc-bi, .sc-bell__list li, .sc-bell__list article")
        said = p.locator(".sc-bell__list").inner_text()
        assert ("Prop Grader is on the App Store" in said) is there and len(said) > 200 and p.errors == []
    finally:
        c.close()
