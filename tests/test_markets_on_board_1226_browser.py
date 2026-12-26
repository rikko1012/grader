"""Browse the complete offer set with a real member page and a local fixture."""
import re
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_ui_v3_board_browser import ROW


def board(page):
    now = time.time()
    offers = [
        line(1, now, stat="assists", period="full_game"),
        line(2, now, stat="points", period="full_game", player="p1"),
        line(3, now, stat="pr", market__stat_label="Pts+Rebs", period="full_game"),
        line(4, now, stat="pp_3667b89283deb190", market__stat_label="Fantasy Score",
             book="prizepicks", offer__platform_label="PrizePicks", scout__projection=21.4, period="full_game"),
        line(5, now, stat="pp_3667b89283deb190", market__stat_label="Fantasy Score",
             book="prizepicks", offer__platform_label="PrizePicks", period="first_half"),
        line(6, now, stat="ud_7540d786231be34e", market__stat_label="Fantasy Points",
             book="underdog", scout__projection=24.5, period="full_game"),
        line(7, now, stat="pair", market__stat_label="Points", player__name="One + Two", period="full_game"),
        line(8, now, stat="closed", market__stat_label="Started", start=-60),
    ]
    for r in offers:
        r["market"]["period_label"] = "1st half" if r["market"]["period"] == "first_half" else "Full game"
        r["history"] = {"l5": {"over":3,"under":1,"push":1,"n":5}}
    body = board_of(offers, board_at=stamp(now))

    def serve(route):
        if parse_qs(urlsplit(route.request.url).query).get("sport") == ["nba"]:
            route.fulfill(status=200, content_type="application/json", body=body)
        else:
            route.fallback()

    page.route(re.compile(r"/api/upgrade/board[?]"), serve)


@pytest.mark.parametrize("width,theme", [(320, "dark"), (390, "light"), (1280, "dark")])
def test_market_chooser_scopes_fantasy_and_restores_board(phone, width, theme):
    p = phone(path="/#/board?sport=nba", w=width, theme=theme, setup=board, wait=".rx-markets-open")
    nav = p.locator(".rx-markets-nav")
    modal = p.locator('dialog[data-kind="markets"]')
    assert "6" in nav.locator(".rx-markets-open").inner_text()
    assert "Started" not in nav.inner_text()
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    nav.locator('[data-rid="fantasy"]').click()
    rows = modal.locator(".rx-market-results button")
    assert rows.count() == 2
    assert "2 lines" in rows.first.inner_text() and "1 projected" in rows.first.inner_text()
    assert "Underdog" in rows.last.inner_text()
    modal.locator('[data-rx="market-format"][data-rid="rate"]').click()
    assert modal.get_by_role("button", name="Percentage").get_attribute("aria-pressed") == "true"
    assert modal.evaluate("e=>e.scrollWidth<=e.clientWidth")
    search = modal.get_by_role("searchbox")
    search.fill("UD")
    assert rows.count() == 1 and "Underdog" in rows.first.inner_text()
    rows.first.click()
    p.wait_for_function("document.querySelector('#hub-stat').value === 'nba|ud_7540d786231be34e'")
    assert "Fantasy Points" in p.locator(ROW).first.inner_text()
    if width < 600:
        assert "75%" in p.locator(ROW).first.inner_text()  # 3 of 4 decisions, one push
    modal.wait_for(state="hidden")
    nav.locator('.rx-markets-open').click()
    search.fill("points + rebounds")
    assert rows.count() == 1 and "Pts+Rebs" in rows.first.inner_text()
    search.fill("")
    modal.locator('[data-rid="pairs"]').click()
    assert rows.count() == 1 and "Duo" in rows.first.inner_text()
    modal.locator('[data-rid="fantasy"]').click()
    rows.first.click()
    p.wait_for_function("document.querySelector('#hub-stat').value === 'nba|pp_3667b89283deb190'")
    assert "Fantasy Score" in p.locator(ROW).first.inner_text()
    nav.locator('[data-rid="all"]').click()
    p.wait_for_function("document.querySelector('#hub-stat').value === 'all'")
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not p.errors


@pytest.mark.parametrize("width,kills", [(320, 0), (390, 6), (1280, 6)])
def test_headshots_can_be_found_without_opening_a_group(phone, width, kills):
    now = time.time()
    marks = [line(i, now, "cs2", stat="kills", period="maps12") for i in range(kills)]
    marks.extend(line(30 + i, now, "cs2", stat="hs", player="p" + str(i), period="maps12",
                      market__stat_label="Headshots", market__period_label="Maps 1-2",
                      offer__over={"offered": True, "payout": .91}, offer__under={"offered": True, "payout": 1.05})
                 for i in range(3))
    body = board_of(marks, sport="cs2", board_at=stamp(now))

    def setup(page):
        def serve(route):
            if parse_qs(urlsplit(route.request.url).query).get("sport", ["cs2"]) == ["cs2"]:
                route.fulfill(status=200, content_type="application/json", body=body)
            else:
                route.fallback()
        page.route(re.compile(r"/api/upgrade/board(?:[?]|$)"), serve)

    p = phone(path="/#/board?sport=cs2", w=width, setup=setup, wait=".rx-markets-open")
    nav = p.locator(".rx-markets-nav")
    hs = nav.locator('[data-rid="cs2|hs"]')
    assert "Headshots" in hs.inner_text() and "3" in hs.inner_text()
    assert hs.evaluate("el=>el.getBoundingClientRect().right<=innerWidth")
    hs.click()
    p.wait_for_function("document.querySelector('#hub-stat').value === 'cs2|hs'")
    assert p.locator(ROW).filter(has_text="Headshots").count() == 3
    nav.locator('[data-rid="all"]').click()
    nav.locator(".rx-markets-open").click()
    modal = p.locator('dialog[data-kind="markets"]')
    modal.get_by_role("searchbox").fill("hs")
    assert modal.locator(".rx-market-results button").count() == 1
    assert "Headshots" in modal.locator(".rx-market-results button").inner_text()
    p.keyboard.press("Escape")
    p.locator("#hub-q").evaluate("el=>{el.value='HS';el.dispatchEvent(new Event('input',{bubbles:true}))}")
    p.wait_for_function("document.querySelector('#hub-rows').innerText.includes('Headshots') && !document.querySelector('#hub-rows').innerText.includes('Kills')")
    assert p.locator(ROW).filter(has_text="Headshots").count() == 3
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not p.errors
