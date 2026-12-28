"""An alternate opt-in belongs to the scope where the member chose it."""
import re
import time

import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_research_views_browser import select_view


def board(page):
    now = time.time()
    # Jones has a cross-app gap only when the PrizePicks Goblin is included.
    # Smith has no ordinary quote, so the classic view must drop that row.
    rows = [
        line(1, now, player="Jones", ln=24.5, offer__revision="main"),
        line(2, now, player="Jones", player__id="1", book="prizepicks", ln=12.5,
             market__line_type="goblin", offer__revision="easy", scout__units=0),
        line(3, now, player="Smith", book="prizepicks", ln=32.5,
             market__line_type="demon", offer__revision="hard", scout__units=0),
        line(4, now, player="Clark", book="prizepicks", ln=8.5, offer__revision="regular"),
    ]
    body = board_of(rows, board_at=stamp(now))
    page.route(re.compile(r"/api/upgrade/board[?]sport=nba(?:&|$)"),
               lambda route: route.fulfill(status=200, content_type="application/json", body=body))


def ordinary_view(phone):
    page = phone(path="/#/board?sport=nba", w=1280, setup=board)
    page.locator("#hub-rows").get_by_text("Player Clark", exact=True).first.wait_for()
    page.locator("#hub-views-toggle").click()
    page.locator('[data-hub="save-view"]').click()
    page.locator("#hub-save-name").fill("Main lines")
    page.locator("#hub-save-confirm").click()
    page.locator("#hub-save-dialog").wait_for(state="hidden")
    return page


def restore(page):
    page.locator("#hub-views-toggle").click()
    page.locator("#hub-views").select_option(label="Main lines")


def test_classic_saved_main_view_drops_opt_in_on_the_same_book(phone, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "0")
    page = ordinary_view(phone)
    alternate = page.locator("#hub-rows").get_by_text("Player Smith", exact=True)
    assert not alternate.count()
    page.locator("#hub-filters-toggle").click()
    page.locator("#hub-alts").click()
    alternate.first.wait_for()
    restore(page)
    assert not alternate.count()
    assert page.locator("#hub-alts").get_attribute("aria-pressed") == "false"
    assert not page.errors


@pytest.mark.parametrize("action", ["book", "saved"])
def test_line_gaps_drops_all_types_on_scope_change(phone, action):
    page = ordinary_view(phone)
    select_view(page, "gaps")
    toggle = page.locator('[data-rx="extras"]')
    gap = page.locator(".rx-gaps article")
    assert toggle.get_attribute("aria-pressed") == "false" and not gap.count()
    toggle.click()
    gap.first.wait_for()
    assert toggle.get_attribute("aria-pressed") == "true" and "12.5" in gap.first.inner_text()
    if action == "book":
        for book in ("prizepicks", "all"):
            page.locator(f'#hub-platform [data-id="{book}"]').click()
    else:
        restore(page)
    if not toggle.is_visible():
        select_view(page, "gaps")
    assert toggle.get_attribute("aria-pressed") == "false"
    assert not gap.count()
    assert not page.errors
