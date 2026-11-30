"""TEMP (not committed): before/after screenshots of the journey role states."""
import os
from pathlib import Path
import pytest
import whop_auth
from tests.test_upgrade_browser import browser, env  # noqa: F401
from tests.test_ui_v3_browser import PHONE, DESK

OUT = Path("C:/Users/tikic/cs2_scout_ops/logs/ar_1130/shots/journey")
TAG = os.environ.get("JOURNEY_TAG", "before")
MODE = {}


def roles(monkeypatch):
    def sess(v):
        if not v:
            return None
        u = v.split("-", 1)[-1]
        m = MODE.get(u, v.split("-", 1)[0])
        if m == "gone":
            return None
        return {"user": u, "name": "Tester", "ok": m == "good"} if m in ("good", "lapsed") else None
    monkeypatch.setattr(whop_auth, "session", sess)
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: bool(sess(v)))
    monkeypatch.setattr(whop_auth, "cookie_user", lambda v: (sess(v) or {}).get("user"))


def page(browser, env, size, cookie=None, theme="dark"):
    c = browser.new_context(viewport=size)
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.route("https://a.espncdn.com/**", lambda r: r.abort())
    c.add_init_script(f"try{{localStorage.setItem('scout-theme','{theme}')}}catch(e){{}}")
    if cookie:
        c.add_cookies([{"name": whop_auth.COOKIE, "value": cookie, "url": env.url}])
    p = c.new_page()
    return c, p


def snap(p, name, size):
    OUT.mkdir(parents=True, exist_ok=True)
    p.wait_for_timeout(500)
    p.screenshot(path=str(OUT / f"{TAG}-fixture-{name}-{size['width']}.png"))


@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1280", "390"])
def test_shots(browser, env, monkeypatch, size):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    roles(monkeypatch)
    MODE.clear()
    # signed out on a share link -> landing
    c, p = page(browser, env, size)
    p.goto(env.url + "/?sport=cs2&player=vargo&stat=kills&period=maps12")
    snap(p, "signed-out-share-link-landing", size); c.close()
    # lapsed member -> gate
    c, p = page(browser, env, size, "lapsed-u2")
    p.goto(env.url + "/")
    p.wait_for_timeout(1500)
    snap(p, "lapsed-member-gate", size); c.close()
    # paid member board
    c, p = page(browser, env, size, "good-u3")
    p.goto(env.url + "/#all-sports")
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000, state="attached")
    snap(p, "member-board", size)
    # session ends mid-visit (lapsed), then a board refresh
    MODE["u3"] = "lapsed"
    p.evaluate("document.querySelector('#u-hub .h-refresh')?.click()")
    p.wait_for_timeout(2500)
    snap(p, "member-session-lapsed-midvisit", size)
    MODE["u3"] = "gone"
    p.evaluate("document.querySelector('#u-hub .h-refresh')?.click()")
    p.wait_for_timeout(2500)
    snap(p, "member-session-signedout-midvisit", size)
    c.close()
    # unknown page navigation
    c, p = page(browser, env, size, "good-u4")
    p.goto(env.url + "/results")
    snap(p, "unknown-page-results", size); c.close()
    # owner board with More open
    c, p = page(browser, env, size, "good-the-owner")
    p.goto(env.url + "/#all-sports")
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000, state="attached")
    p.wait_for_function("!!window.ScoutV3")
    more = ".sc-v3-tabs [data-v3=more]" if size is PHONE else ".sc-v3-bar [data-v3=more]"
    p.locator(more).click()
    snap(p, "owner-more-sheet", size); c.close()
    # member opens an admin page
    c, p = page(browser, env, size, "good-u5")
    p.goto(env.url + "/admin/slips.json")
    snap(p, "member-admin-refused", size); c.close()
