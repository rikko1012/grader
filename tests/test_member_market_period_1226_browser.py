"""One market can have several periods. Preserve its scope through search and keyboard selection."""
import base64
import json
import re
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_ui_v3_board_browser import ROW
from tests.test_member_navigation_1226_browser import app


def setup(page):
    now = time.time()
    bets = [
        line(1, now, stat="points", market__stat_label="1H Points", period="first_half",
             market__period_label="1st half", book="prizepicks"),
        line(2, now, stat="points", market__stat_label="Points", period="full_game",
             market__period_label="Full game", book="underdog"),
        line(3, now, stat="points", market__stat_label="1Q Points", period="q1",
             market__period_label="1st quarter", book="prizepicks"),
        line(4, now, stat="assists", period="full_game", market__period_label="Full game"),
    ]
    payload = board_of(bets, board_at=stamp(now))

    def serve(route):
        if parse_qs(urlsplit(route.request.url).query).get("sport") == ["nba"]:
            route.fulfill(status=200, content_type="application/json", body=payload)
        else:
            route.fallback()

    page.route(re.compile(r"/api/upgrade/board[?]"), serve)


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_period_picker_and_exact_filter(phone, width):
    p = phone(path="/#/board?sport=nba", w=width, setup=setup, wait=".rx-markets-open")
    p.set_default_timeout(3500)
    open_sheet = p.locator(".rx-markets-open")
    modal = p.locator('dialog[data-kind="markets"]')
    rows = modal.locator('.rx-market-results [data-rx="market"]')
    search = modal.get_by_role("searchbox")
    picker = modal.get_by_role("combobox", name="Market period")
    points = p.locator('.rx-market-rail [data-rid="nba|points"]')
    clear = p.locator('[data-rx="market-period-clear"]')
    assert points.inner_text().strip() == "Points"
    assert p.locator('#hub-stat option[value="nba|points"]').text_content() == "Points"
    open_sheet.click()
    assert picker.is_visible()
    assert "4 lines" in modal.locator(".rx-market-results h3").first.inner_text()
    search.fill("1Q points")
    assert rows.count() == 1 and "1st quarter" in rows.first.inner_text()
    assert rows.first.get_attribute("data-period") == "q1"
    assert modal.evaluate("e=>e.scrollWidth<=e.clientWidth")
    search.press("ArrowDown")
    assert rows.first.evaluate("e=>document.activeElement===e")
    p.keyboard.press("ArrowUp")
    assert search.evaluate("e=>document.activeElement===e")
    search.press("Enter")
    modal.wait_for(state="hidden")
    assert p.locator(ROW).count() == 1 and "Player 3" in p.locator(ROW).first.inner_text()
    assert clear.is_visible() and "1st quarter" in clear.inner_text()
    open_sheet.click()
    picker.select_option("firsthalf")
    assert rows.count() == 1 and "1st half" in rows.first.inner_text()
    search.fill("UD points")
    assert not rows.count()
    modal.get_by_role("button", name="Search all periods").click()
    assert not picker.input_value() and search.input_value() == "UD points"
    assert rows.count() == 1 and "Points" in rows.first.inner_text()
    picker.select_option("firsthalf")
    search.fill("PP points")
    assert rows.count() == 1
    if width == 390:
        rows.first.tap()
    else:
        rows.first.click()
    modal.wait_for(state="hidden")
    assert p.locator(ROW).count() == 1 and "Player 1" in p.locator(ROW).first.inner_text()
    assert clear.is_visible() and "1st half" in clear.inner_text()
    clear.click()
    assert p.locator("#hub-stat").input_value() == "nba|points"
    assert p.locator(ROW).count() == 3 and not clear.count()
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if width == 390:
        open_sheet.tap()
        picker.select_option("firsthalf")
        rows.first.tap()
        assert clear.is_visible()
        app(p, "underdog")
        assert not clear.count()
        assert p.locator("#hub-stat").input_value() == "nba|points"
        assert p.locator(ROW).count() == 1 and "Player 2" in p.locator(ROW).first.inner_text()
        app(p, "all")
        open_sheet.tap()
        picker.select_option("firsthalf")
        rows.first.tap()
        assert clear.is_visible()
        p.locator('.rx-sport-list').tap()
        p.locator('dialog[open] [data-rid="all"]').tap()
        assert p.locator("#hub-stat").input_value() == "all"
        assert not clear.count()
    assert not p.errors


def test_shared_period_does_not_widen_when_a_book_no_longer_offers_it(phone):
    p = phone(path="/#/board?sport=nba", w=390, setup=setup, wait=".rx-markets-open")
    p.set_default_timeout(6000)
    def views():
        if not p.locator("#hub-views-toggle").is_visible():
            p.locator(".pg-board-tools").tap()
        p.locator("#hub-views-toggle").click()

    app(p, "prizepicks")
    p.locator(".rx-markets-open").tap()
    p.get_by_role("combobox", name="Market period").select_option("q1")
    p.locator('.rx-market-results [data-rx="market"]').first.tap()
    chip = p.locator('[data-rx="market-period-clear"]')
    assert "1st quarter" in chip.inner_text()
    views()
    p.locator("#hub-views-pop [data-hub=save-view]").click()
    p.locator("#hub-save-name").fill("Q1 only")
    p.locator("#hub-save-confirm").click()
    p.wait_for_function("document.querySelector('#hub-views').textContent.includes('Q1 only')")
    # Open someone else's explicit half-game view while a different book's Q1 is in memory.
    # A full-game offer is available. It must never stand in for a shared first half.
    view = {"v": 1, "base": {"sport": "nba", "stat": "nba|points", "book": "underdog"},
            "refine": {"marketPeriod": {"stat": "nba|points", "period": "firsthalf", "label": "1st half"}}}
    token = base64.urlsafe_b64encode(json.dumps(view).encode()).decode().rstrip("=")
    p.evaluate("t => location.hash = '#/board?sport=nba&research=' + t", token)
    p.wait_for_function("document.querySelector('#hub-platform [data-id=underdog]')?.getAttribute('aria-pressed')==='true'")
    assert "1st half" in chip.inner_text()
    assert not p.locator(ROW).count()
    views()
    p.locator("#hub-views").select_option(label="Q1 only")
    assert "1st quarter" in chip.inner_text()
    assert p.locator(ROW).count() == 1 and "Player 3" in p.locator(ROW).first.inner_text()
    assert not p.errors


def test_dota_stat_labels_cover_raw_map_periods(phone, monkeypatch):
    monkeypatch.setenv("SCOUT_DOTA_ENABLED", "1")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")

    def setup_dota(page):
        now = time.time()
        bets = [
            line(1, now, "dota", stat="MAP 3 Kills", market__stat_label="Kills", period="MAP 3",
                 market__period_label="Map 3", book="prizepicks"),
            line(2, now, "dota", stat="MAPS 1-2 Kills", market__stat_label="Kills", period="MAPS 1-2",
                 market__period_label="Maps 1-2", book="prizepicks"),
            line(3, now, "dota", stat="MAPS 1-2 Kills", market__stat_label="Kills", period="Maps 1-2",
                 market__period_label="Maps 1-2", book="underdog"),
        ]
        payload = board_of(bets, sport="dota", board_at=stamp(now))

        def serve(route):
            if parse_qs(urlsplit(route.request.url).query).get("sport") == ["dota"]:
                route.fulfill(status=200, content_type="application/json", body=payload)
            else:
                route.fallback()

        page.route(re.compile(r"/api/upgrade/board[?]"), serve)

    p = phone(path="/#/board?sport=dota", w=390, setup=setup_dota, wait=".rx-markets-open")
    p.set_default_timeout(4000)
    for stat, period in (("MAP 3 Kills", "Map 3"), ("MAPS 1-2 Kills", "Maps 1-2")):
        key = "dota|" + stat
        text = "Kills · " + period
        assert p.locator(f'.rx-market-rail [data-rid="{key}"]').inner_text().strip() == text
        assert p.locator(f'#hub-stat option[value="{key}"]').text_content() == text
    p.locator(".rx-markets-open").tap()
    dialog = p.locator('dialog[data-kind="markets"]')
    rows = dialog.locator('.rx-market-results [data-rx="market"]')
    assert rows.count() == 2
    for label in ("Kills · Map 3", "Kills · Maps 1-2"):
        assert rows.filter(has_text=label).count() == 1
    dialog.get_by_role("searchbox").fill("kills map 3")
    assert rows.count() == 1 and "Kills · Map 3" in rows.first.inner_text()
    rows.first.tap()
    assert p.locator("#hub-stat").input_value() == "dota|MAP 3 Kills"
    assert p.locator(ROW).count() == 1 and "Player 1" in p.locator(ROW).first.inner_text()
    p.locator('.rx-market-rail [data-rid="dota|MAPS 1-2 Kills"]').tap()
    assert p.locator("#hub-stat").input_value() == "dota|MAPS 1-2 Kills"
    assert p.locator(ROW).count() == 2 and not p.locator(ROW).filter(has_text="Player 1").count()
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not p.errors
