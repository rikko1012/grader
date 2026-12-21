"""Geometry regressions for the mobile player sheet (real app, fixture offers)."""
import pytest

from tests.test_ui_v3_board_browser import ROW, open_board
from tests.test_ui_v3_card_layout3_browser import (
    WANT, browser, clean, env, flags, l3_page, open3, setup, tab3,
)


@pytest.mark.parametrize("sport,width,theme", [
    ("nfl", 320, "light"), ("nba", 390, "dark"), ("cs2", 360, "dark"),
])
def test_player_selection_and_grade_fit_without_collisions(browser, env, monkeypatch, sport, width, theme):
    setup(env, monkeypatch, theme)
    context, page = l3_page(browser, env, {"width": width, "height": 844}, theme)
    try:
        open3(page, sport, WANT[sport][0])
        page.evaluate("document.fonts.ready")
        decision = page.locator("#hub-decision")
        box = decision.bounding_box()

        def bounds(selector):
            return decision.locator(selector).first.bounding_box()

        selected = bounds(".v3p-sel3 h4")
        market = bounds(".v3p-sel3__mk")
        assert selected["x"] + selected["width"] + 8 <= market["x"]
        assert market["x"] + market["width"] <= box["x"] + box["width"] - 10
        # Include full-length status words such as "Letters switched off".
        cells = decision.evaluate("""d => {
            const row = d.querySelector(".h-dec-chance");
            const selectors = [":scope > b", ":scope > :is(.v3p-lean,.h-dec-pick,.v3p-nog)", ".v3p-sk b"];
            return selectors.map(s => [...row.querySelectorAll(s)].find(e => e.getClientRects().length))
              .map(e => ({...e.getBoundingClientRect().toJSON(), spill:e.scrollWidth-e.clientWidth}));
        }""")
        for left, right in zip(cells, cells[1:]):
            assert left["right"] + 5 <= right["left"], cells
        assert max(cell["spill"] for cell in cells) <= 1, cells
        assert cells[-1]["right"] <= box["x"] + box["width"] - 10, cells
        clean(page)
        if sport == "cs2":
            tab3(page, "maps")
            a, b = [page.locator(".v3p-tiles3 .v3p-t3").nth(i).bounding_box() for i in range(2)]
            assert a["x"] + a["width"] + 14 <= b["x"]
            clean(page)
    finally:
        context.close()


def test_long_hold_never_covers_projection(browser, env, monkeypatch):
    context, page = open_board(browser, env, monkeypatch, "/sports#/board", {"width": 360, "height": 800}, "dark")
    try:
        # Reproduce the longer explanation shown on low-history soccer markets.
        row = page.locator(ROW).filter(has=page.locator(".h-scout-grade .sc-stake")).first
        geometry = row.evaluate("""r => {
            const grade = r.querySelector(".h-scout-grade");
            grade.innerHTML = '<span class="h-grade-text sc-lean">Model used 0 past games</span>' +
                '<span class="sc-stake">Stake <b>0U</b></span>';
            const proj = r.querySelector(".h-c-proj").getBoundingClientRect();
            const reason = grade.firstElementChild.getBoundingClientRect();
            return [proj.width, proj.right, reason.left, reason.right, r.getBoundingClientRect().right];
        }""")
        width, end, start, right, limit = geometry
        assert width > 0 and end < start and right < limit, geometry
    finally:
        context.close()
