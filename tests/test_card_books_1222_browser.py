"""bl-1222: the Lines block on the real card, phone and desktop: its place, its sizes, a tap on a book, and one tracked sportsbook pick."""
import pytest

import workspace_api
from tests.test_ui_v3_card_layout3_browser import DESK, PHONE, clean, flags, l3_page, open3  # noqa: F401
from tests.test_ui_v3_player_browser import setup
from tests.test_upgrade_browser import browser, env  # noqa: F401

FID = "fc-aaaaaaaa00000001"
SIZES = """() => ({rows: [...document.querySelectorAll('.v3p-lines button')].map(b => Math.round(b.getBoundingClientRect().height)),
  small: [...document.querySelectorAll('.v3p-lines *')].filter(e => !e.children.length && e.textContent.trim() && !e.classList.contains('bl-sr') && parseFloat(getComputedStyle(e).fontSize) < 11).length})"""


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_the_lines_block_opens_a_book_and_tracks_one_pick(browser, env, monkeypatch, size):
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    env.sports.boards["nba"][0]["markets"][0]["q"][2]["lr"] = {"f": FID, "ln": 20.5, "po": 0.4412, "pu": 0.5588, "pp": 0.0}
    setup(env, monkeypatch, "dark")
    c, p = l3_page(browser, env, size)
    try:
        open3(p, "nba", "Karl Anders")
        box = p.locator("#hub-detail > .v3p-lines")
        box.locator(".bl-row[data-hub]").first.wait_for(timeout=15000)
        assert p.evaluate("""() => { const k = [...document.getElementById('hub-detail').children], at = s => k.findIndex(e => e.matches(s));
          return at('.h-decision') < at('.v3p-lines') && at('.v3p-lines') < at('.v3p-tabs3'); }""")
        text = box.inner_text()
        assert "Lines" in text and "FanDuel" in text and "PrizePicks" in text and "Underdog" in text
        m = p.evaluate(SIZES)
        assert min(m["rows"]) >= 44 and m["small"] == 0
        box.locator(".bl-row", has_text="FanDuel").first.click()
        p.wait_for_function("document.getElementById('hub-detail').dataset.id.startsWith('nba|fanduel|')")
        assert "FanDuel" in box.locator("[aria-current=true]").inner_text()
        add = box.locator("[data-bl-track]")
        add.wait_for()
        assert add.bounding_box()["height"] >= 44 and "at FanDuel" in add.inner_text()
        assert p.locator("#hub-decision .h-dec-add").count() == 0                 # a sportsbook line is no slip leg: no Add button
        add.click()
        box.locator(".bl-ok").wait_for(timeout=15000)
        assert "in My picks" in box.inner_text()
        with workspace_api.store().reader() as con:
            assert [tuple(r) for r in con.execute("SELECT platform, entry_type, legs FROM slips")] == [("fanduel", "single", 1)]
        clean(p)
    finally:
        c.close()


def test_without_the_block_the_card_is_as_before(browser, env, monkeypatch):
    monkeypatch.setenv("SCOUT_BOOKS_ON_CARDS", "0")
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    setup(env, monkeypatch, "dark")
    c, p = l3_page(browser, env, PHONE)
    try:
        open3(p, "nba", "Karl Anders")
        assert p.locator(".v3p-lines").count() == 0
        clean(p)
    finally:
        c.close()
