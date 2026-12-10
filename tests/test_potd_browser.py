"""potd-1 in a real browser: the Pick of the Day view on the v3 interface and the classic hub, 1440 and 390, the real Handler with
fixture data only (a frozen pick seeded in the store; no network). The view opens from its entry and from #/tools?v3=potd, shows the
frozen values (letter, model estimate, projection, read, start in CT), never a Copy post button for a member, keeps the page free of
script errors and sideways scroll, and closes when the member goes back to the board. SCOUT_POTD off: no script, no entry."""
import re
from datetime import datetime, timedelta, timezone

import pytest

import potd
from tests.test_upgrade_browser import browser, env, context  # noqa: F401

DESK, PHONE = {"width": 1440, "height": 900}, {"width": 390, "height": 844}
BANNED = re.compile(r"hit rate|unconfirmed|not confirmed|unverified|line moved|not betting advice|undefined|NaN|null", re.I)


def pick():
    now = datetime.now(timezone.utc)
    p = {"v": potd.VERSION, "sport": "cs2", "day": potd.ct_day(now), "platform": "prizepicks", "player": "vargo", "player_id": 545,
         "team": "Halcyon", "opponent": "Norrland", "matchup": "Halcyon vs Norrland", "competition": "Meridian Cup", "stat": "kills",
         "stat_label": "Kills", "period": "maps12", "period_label": "Maps 1-2", "line": 38.5, "side": "over", "grade": "B", "p": 0.608,
         "projection": 40.0, "read": "Projection 40 against the 38.5 line.", "maps": None, "start_utc": (now + timedelta(hours=2)).isoformat(),
         "settle": {"kind": "picklog"}, "result": None, "actual": None}
    p["post"] = potd.post_text(p)
    return p


@pytest.fixture
def seeded(env, monkeypatch):     # noqa: F811
    monkeypatch.setenv("SCOUT_POTD", "1")
    potd.reset()
    potd.freeze("cs2", pick())
    yield env
    potd.reset()


def page(browser, env, size, path="/#/tools?v3=potd"):
    c = context(browser, env, size, user="member1")
    p = c.new_page()
    p.set_default_timeout(20000)
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.goto(env.url + path)
    return c, p


@pytest.mark.parametrize("v3", ["1", "0"], ids=["v3", "classic"])
@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1440", "390"])
def test_potd_view_opens_shows_the_frozen_pick_and_closes(browser, seeded, monkeypatch, size, v3):
    monkeypatch.setenv("SCOUT_UI_V3", v3)
    monkeypatch.setenv("UI_NEXT", "1")
    c, p = page(browser, seeded, size)
    try:
        p.wait_for_selector("#potd-section:not([hidden]) .pd-card")
        text = p.locator("#potd-section").inner_text()
        for want in ("vargo", "38.5", "Kills (Maps 1-2)", "60.8%", "40", "Projection 40 against the 38.5 line.", " CT"):
            assert want in text, want
        assert "B" in p.locator("#potd-section .pd-grade").inner_text()
        assert not BANNED.search(text), BANNED.search(text).group(0)
        assert p.locator("#potd-section [data-potd-copy]").count() == 0
        assert p.evaluate("document.documentElement.scrollWidth - innerWidth") <= 1
        assert p.locator("#hub-tools-section").is_hidden()
        # sport tabs switch the view; a sport without a pick says so plainly
        p.click('#potd-section [data-potd-sport="nba"]')
        assert "No Pick of the Day for NBA right now." in p.locator("#potd-section").inner_text()
        assert p.locator('#potd-section [data-potd-sport="dota"]').count() == 0     # no Dota letters: no Dota tab at all
        # back to the board closes the view; its entry opens it again
        p.goto(seeded.url + "/#/board")
        p.wait_for_function("!document.getElementById('potd-section') || document.getElementById('potd-section').hidden")
        if v3 == "1" and size is DESK:                 # the v3 header entry
            p.locator(".sc-v3-bar [data-potd-nav]").click()
        elif v3 == "1":                                # the phone More sheet (its row presses the hub's More item)
            p.locator('.sc-v3-tabs [data-v3="more"]').first.click()
            p.locator("#sc-v3-more").get_by_text("Pick of the Day").first.click()
        else:                                          # the classic hub's sidebar / More list
            p.locator("[data-potd-open]:visible").first.click() if p.locator("[data-potd-open]:visible").count() else p.evaluate(
                "document.querySelector('[data-potd-open]').click()")
        p.wait_for_selector("#potd-section:not([hidden]) .pd-empty")      # the tab the member last chose (NBA) stays chosen
        assert "v3=potd" in p.evaluate("location.hash")
        p.click('#potd-section [data-potd-sport="cs2"]')
        assert "vargo" in p.locator("#potd-section .pd-card").inner_text()
        assert not p.errors, p.errors
    finally:
        c.close()


def test_flag_off_no_script_no_entry(browser, env, monkeypatch):     # noqa: F811
    monkeypatch.delenv("SCOUT_POTD", raising=False)
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c, p = page(browser, env, DESK, path="/#/tools?v3=potd")
    try:
        p.wait_for_selector("#u-hub", timeout=20000)
        p.wait_for_timeout(500)
        assert p.evaluate("!window.scoutPotd && !document.querySelector('script[src=\"/upgrade/potd.js\"]')")
        assert p.locator("[data-potd-nav], [data-potd-open], #potd-section").count() == 0
        assert not p.errors, p.errors
    finally:
        c.close()
