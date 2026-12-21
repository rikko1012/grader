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

        # Keep real contrast between numbers and secondary labels on mobile WebKit.
        # Confirm both the static board face and the original Manrope title are present.
        type_check = page.evaluate("""() => {
            const name = getComputedStyle(document.querySelector('#hub-detail .h-card-head h3'));
            const line = getComputedStyle(document.querySelector('#hub-decision .v3p-sel3 h4'));
            const price = getComputedStyle(document.querySelector('#hub-decision .v3p-sk b'));
            return [name.fontWeight, line.fontWeight, price.fontFamily.split(',')[0].trim().replace(/"/g, ''),
                [...document.fonts].some(f => f.family.replace(/"/g, '') === 'PGBoardStrong' && f.status === 'loaded')];
        }""")
        assert type_check == ["790", "790", "PGBoardStrong", True]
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


def test_tablet_cards_keep_tappable_controls_and_aligned_grades(browser, env, monkeypatch):
    """Tablet mode uses card rows through 1100px and a full-width detail panel below 1024px."""
    setup(env, monkeypatch, "light")
    context, page = l3_page(browser, env, {"width": 768, "height": 1024}, "light")
    try:
        for width in (641, 768, 1100):
            page.set_viewport_size({"width": width, "height": 1024})
            for name in ("h-add", "h-star", "h-compare", "h-prop-toggle"):
                target = page.locator(f"#hub-rows tr[data-record] .{name}:visible").first
                box = target.bounding_box(timeout=5000)
                assert min(box["width"], box["height"]) >= 44, (width, name, box)
            face = page.locator("#hub-rows tr[data-record] :is(.h-face,.sc-bd-av):visible").first
            assert face.bounding_box(timeout=5000)["width"] >= 40
        page.set_viewport_size({"width": 768, "height": 1024})
        open3(page, "nba", WANT["nba"][0])
        decision = page.locator("#hub-decision")
        labels = [decision.locator(sel).first.bounding_box() for sel in (".v3p-cl", ".v3p-gl", ".v3p-sk span")]
        assert max(r["y"] for r in labels) - min(r["y"] for r in labels) <= 3, labels
        frame = decision.bounding_box()
        assert abs(labels[1]["x"] + labels[1]["width"] / 2 - frame["x"] - frame["width"] / 2) < 3
        actions = decision.locator(".h-dec-act > button:visible")
        assert actions.count() == 2
        first, second = (actions.nth(i).bounding_box() for i in range(2))
        assert first["x"] + first["width"] + 10 <= second["x"] and first["y"] == second["y"]
        clean(page)
    finally:
        context.close()


@pytest.mark.parametrize("width", [320, 390, 768, 1024, 1440])
def test_card_line_first_screen_and_book_mark(browser, env, monkeypatch, width):
    """Use the loaded quote and keep side changes on the native card controls."""
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    setup(env, monkeypatch, "dark")
    context, page = l3_page(browser, env, {"width": width, "height": 844})
    try:
        open3(page, "cs2", WANT["cs2"][0])
        page.evaluate("document.fonts.ready")
        details = page.locator("#hub-detail")
        before = details.evaluate("""d => {
            const rec=d.querySelector('.h-card-head').__v3Card.doc.record,
                q=s=>d.querySelector(s), rect=s=>q(s)?.getBoundingClientRect(),
                source=rect('.h-dec-line>.pg-book-logo'), select=rect('#hub-card-line'),
                price=rect('.h-dec-chance>b'), pick=rect('.h-side-toggle'),
                share=rect('.h-share'), star=rect('.h-star'), name=rect('#hub-card-title');
            return {
                book:rec.offer.platform,
                logo:q('.h-dec-line>.pg-book-logo')?.dataset.book,
                quote:q('#hub-card-line').value,
                positioned:source && source.left>select.left && source.right<select.left+parseFloat(getComputedStyle(q('#hub-card-line')).paddingLeft),
                decisions:price.bottom < pick.top && price.bottom < select.top,
                actions:share.right<=star.left && (share.bottom<=name.top || name.right<=share.left),
                portrait:rect('.h-card-head .u-face,.h-card-head .v3p-avatar')?.width || 0
            };
        }""")
        assert before.get("logo") == before["book"] and before["positioned"], before
        assert before["decisions"] and before["actions"] and before["portrait"] >= 50, before
        alternate = details.locator('.h-side-toggle button[aria-pressed="false"]').first
        alternate.click()
        page.wait_for_selector("#hub-decision .h-dec-line>.pg-book-logo")
        assert details.locator("#hub-card-line").input_value() == before["quote"]
        assert details.locator(".h-dec-line>.pg-book-logo").count() == 1
        assert details.locator(".h-dec-line>.pg-book-logo").get_attribute("data-book") == before["book"]
        clean(page)
        assert not page.errors
    finally:
        context.close()


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_series_and_book_changes_keep_the_reading_position(browser, env, monkeypatch, width):
    setup(env, monkeypatch, "dark")
    context, page = l3_page(browser, env, {"width": width, "height": 844}, "dark")
    try:
        open3(page, "cs2", "vargo")
        page.evaluate("document.fonts.ready")
        card = page.locator("#hub-detail")
        bar = card.locator(".v3p-c2__bar").nth(3)
        bar.evaluate("el=>el.scrollIntoView({block:'center'})")
        page.wait_for_timeout(150)
        y = bar.bounding_box()["y"]
        bar.click()
        page.wait_for_function("document.querySelectorAll('.v3p-c2__bar')[3].getAttribute('aria-pressed')==='true'")
        page.wait_for_timeout(150)
        assert abs(bar.bounding_box()["y"] - y) < 5
        tab3(page, "lines")
        choices = card.locator('[data-hub="detail-line"]')
        line = choices.filter(has_text="34.5").first
        line.evaluate("el=>el.scrollIntoView({block:'center'})")
        page.wait_for_timeout(150)
        y = line.bounding_box()["y"]
        # A slow request must leave the table on screen. The member may
        # choose a different offer before the original answer arrives.
        waiting = []
        page.route("**/api/upgrade/line?*", lambda route: waiting.append(route))
        line.click()
        page.wait_for_function("document.querySelector('.h-line-shop [aria-busy=true]')!==null")
        assert abs(line.bounding_box()["y"] - y) < 4
        assert card.get_attribute("data-v3tab") == "lines"
        if width == 390:
            other = choices.filter(has_text="42.5").first
            other.click()
            page.wait_for_function("document.querySelector('.h-line-shop [aria-busy=true]')?.textContent.includes('42.5')")
            line = other
        page.wait_for_timeout(150)
        assert len(waiting) == (2 if width == 390 else 1)
        want = line.get_attribute("data-id")
        before = line.bounding_box()["y"]
        waiting[-1].continue_()
        page.wait_for_function("id => document.querySelector('#hub-detail').dataset.id === id", arg=want)
        if len(waiting) == 2:
            waiting[0].continue_()
        page.wait_for_timeout(350)
        assert line.get_attribute("aria-pressed") == "true"
        assert card.get_attribute("data-v3tab") == "lines"
        drift, top, remaining = card.evaluate("""(box, y) => {
            const current=box.querySelector('.h-line-shop [aria-pressed=true]');
            return [current.getBoundingClientRect().top-y,box.scrollTop,box.scrollHeight-box.clientHeight-box.scrollTop];
        }""", before)
        assert top > 0
        assert abs(drift) < 5 or (remaining <= 2 and 0 < drift < 60), (drift, top, remaining)
        assert not page.errors
    finally:
        context.close()
