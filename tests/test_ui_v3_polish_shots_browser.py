"""Section 7 polish (2026-11-30): before / after screenshots of the v3 board and Slips at 390 and 1280, dark and light, against the
real Handler with FIXTURE data only (no network, no production read). Every file name says 'fixture'. Off unless POLISH_SHOTS=<folder>
(and optionally POLISH_TAG=before|after), so a normal run skips it. Nothing here asserts a layout: the assertions live in
tests/test_ui_v3_polish_browser.py."""
import os
from pathlib import Path

import pytest

from tests.test_upgrade_browser import browser, env, context  # noqa: F401
from tests.test_ui_v3_board_browser import open_board, ROW
from tests.test_ui_v3_browser import PHONE, DESK

SHOTS = Path(os.environ.get("POLISH_SHOTS") or "")
TAG = os.environ.get("POLISH_TAG") or "after"
pytestmark = pytest.mark.skipif(not SHOTS.parts, reason="POLISH_SHOTS not set")


def snap(p, name, full=False):
    SHOTS.mkdir(parents=True, exist_ok=True)
    p.wait_for_timeout(400)
    p.screenshot(path=str(SHOTS / f"polish_fixture_{TAG}_{name}.png"), full_page=full)


def delay_prizepicks(p, state="stale", hours=3):
    """The CS2 board answers with PrizePicks behind (the server's own feed state), as a slow source does."""
    from datetime import datetime, timedelta, timezone
    at = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def behind(route):
        h = dict(route.request.headers)
        h.pop("if-none-match", None)
        response = route.fetch(headers=h)
        if "sport=" in route.request.url:
            return route.fulfill(response=response)
        d = response.json()
        for name, f in d["feeds"].items():
            if name == "prizepicks":
                f["state"], f["at"] = state, at
        route.fulfill(response=response, json=d)
    p.route("**/api/upgrade/board*", behind)


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_polish_shots(browser, env, monkeypatch, size, theme):
    w = size["width"]
    c, p = open_board(browser, env, monkeypatch, "/#all-sports", size, theme)
    try:
        snap(p, f"board_all_{w}_{theme}")
        p.locator("#hub-filters-toggle").click()
        p.wait_for_selector("#hub-filter-pop:not([hidden])")
        snap(p, f"board_filters_open_{w}_{theme}")
        more = p.locator("#hub-filter-pop .sc-more-filters")
        if more.count() and not more.evaluate("d => d.open"):          # after: the "More filters" disclosure opened
            more.locator("summary").click()
            snap(p, f"board_more_filters_open_{w}_{theme}")
        p.locator("#hub-filter-pop .h-pop-foot [data-hub=filters]").click()
        p.locator("#hub-sports [data-id=nba]").click()
        p.wait_for_selector(f"{ROW}[data-record^='nba|']", timeout=20000)
        p.wait_for_timeout(600)
        snap(p, f"board_nba_{w}_{theme}")
        p.locator("#hub-sports [data-id=cs2]").click()
        p.wait_for_selector(f"{ROW}[data-record^='cs2|']", timeout=20000)
        delay_prizepicks(p)
        p.locator(".h-toolbar [data-hub=refresh]").click()
        p.wait_for_function("document.querySelector('#hub-sources').textContent.includes('PrizePicks')", timeout=20000)
        snap(p, f"board_cs2_prizepicks_delayed_{w}_{theme}")
        p.goto(env.url + "/#/slips")
        p.wait_for_selector("#hub-studio-section:not([hidden])", timeout=20000)
        p.wait_for_timeout(1500)
        snap(p, f"slips_prizepicks_delayed_{w}_{theme}")
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_polish_shots_failed_read_and_first_load(browser, env, monkeypatch, size):
    w = size["width"]
    c, p = open_board(browser, env, monkeypatch, "/#all-sports", size, "dark")
    try:
        p.locator("#hub-sports [data-id=cs2]").click()
        p.wait_for_selector(f"{ROW}[data-record^='cs2|']", timeout=20000)
        p.route("**/api/upgrade/board*", lambda r: r.fulfill(status=500, body="{}", content_type="application/json"))
        p.locator(".h-toolbar [data-hub=refresh]").click()
        p.wait_for_selector("#hub-empty:not([hidden])", timeout=20000)
        p.wait_for_timeout(800)
        snap(p, f"board_cs2_refresh_failed_{w}_dark")
    finally:
        c.close()
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c = context(browser, env, size)
    c.add_init_script("try{localStorage.setItem('scout-theme','dark')}catch(e){}")
    p = c.new_page()
    held = []
    try:
        p.route("**/api/upgrade/board*", lambda r: held.append(r))      # the first board read waits: the page's loading state
        p.goto(env.url + "/#all-sports")
        p.wait_for_selector("#hub-empty", timeout=20000)
        p.wait_for_timeout(1200)
        snap(p, f"board_first_load_{w}_dark")
        for r in held:
            try:
                r.abort()
            except Exception:
                pass
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_polish_shots_os_light_without_saved_theme(browser, env, monkeypatch, size):
    w = size["width"]
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c = browser.new_context(viewport=size, color_scheme="light")
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.route("https://a.espncdn.com/**", lambda r: r.abort())
    import whop_auth
    c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-the-owner", "url": env.url}])
    p = c.new_page()
    try:
        p.goto(env.url + "/sports#/board")
        p.wait_for_selector(ROW, timeout=30000)
        p.locator("#hub-sports [data-id=nba]").click()
        p.wait_for_selector(f"{ROW}[data-record^='nba|']", timeout=20000)
        p.wait_for_timeout(800)
        snap(p, f"board_nba_os_light_no_saved_theme_{w}")
    finally:
        c.close()


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_polish_shots_picks_record_slip(browser, env, monkeypatch, size, theme):
    w = size["width"]
    c, p = open_board(browser, env, monkeypatch, "/#all-sports", size, theme)
    try:
        p.locator(f"{ROW} .h-add:not(.h-add-info):not(.selected)").first.click()
        p.wait_for_selector(f"{ROW} .h-add.is-on")
        p.locator(f"{ROW} .h-add:not(.h-add-info):not(.selected):not(.is-on)").first.click()
        p.wait_for_timeout(600)
        snap(p, f"board_two_picked_{w}_{theme}")
        p.goto(env.url + "/#/slips")
        p.wait_for_selector("#hub-studio-section:not([hidden])", timeout=20000)
        p.locator("#hub-studio-section [data-hub=studio-tab][data-id=slip]").click()
        p.wait_for_timeout(1200)
        snap(p, f"slips_my_slip_two_legs_{w}_{theme}")
        p.goto(env.url + "/#/picks")
        p.wait_for_selector("#hub-picks-section:not([hidden])", timeout=20000)
        p.wait_for_timeout(1200)
        snap(p, f"my_picks_{w}_{theme}")
        p.goto(env.url + "/#/record")
        p.wait_for_selector("#hub-record-section:not([hidden])", timeout=20000)
        p.wait_for_timeout(1500)
        snap(p, f"record_hub_{w}_{theme}")
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_polish_shots_reduced_motion(browser, env, monkeypatch, size):
    w = size["width"]
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c = browser.new_context(viewport=size, reduced_motion="reduce")
    c.route("https://a.espncdn.com/**", lambda r: r.abort())
    import whop_auth
    c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-the-owner", "url": env.url}])
    c.add_init_script("try{localStorage.setItem('scout-theme','dark')}catch(e){}")
    p = c.new_page()
    try:
        p.goto(env.url + "/#all-sports")
        p.wait_for_selector(ROW, timeout=30000)
        p.locator(".h-toolbar [data-hub=refresh]").click()
        snap(p, f"board_refresh_reduced_motion_{w}_dark")
    finally:
        c.close()
