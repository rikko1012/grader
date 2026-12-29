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


@pytest.mark.usefixtures("old_card")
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


@pytest.mark.usefixtures("old_card")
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


@pytest.mark.parametrize("width", [320, 344, 360, 390, 768, 1024, 1440])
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
        # The arrow and the book mark do not participate in native option
        # layout. Check the actual font against the remaining text area.
        check = details.locator('#hub-card-line').evaluate("""el => {
            const s=getComputedStyle(el), ctx=document.createElement('canvas').getContext('2d');
            ctx.font=s.fontWeight+' '+s.fontSize+' '+s.fontFamily;
            const available=el.clientWidth-parseFloat(s.paddingLeft)-parseFloat(s.paddingRight);
            const widths=['PrizePicks 22.5 · Standard', 'PrizePicks 520.5 · Standard',
                          'PrizePicks 59.25 · Standard', 'PrizePicks 150.5 · Goblin',
                          'Underdog 270.5 · Alternate'].map(t=>Math.ceil(ctx.measureText(t).width));
            return {available, widest:Math.max(...widths), height:el.clientHeight,
                    paddingRight:parseFloat(s.paddingRight)};
        }""")
        assert check["widest"] <= check["available"] and check["height"] >= 40, check
        assert check["paddingRight"] >= 23, check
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


@pytest.mark.parametrize("width,theme", [
    (320, "dark"),
    (390, "dark"), (390, "light"),
    (430, "dark"), (430, "light"),
    (1280, "dark"), (1280, "light"),
])
def test_series_and_book_changes_keep_the_reading_position(browser, env, monkeypatch, width, theme):
    setup(env, monkeypatch, theme)
    context, page = l3_page(browser, env, {"width": width, "height": 844}, theme)
    try:
        open3(page, "cs2", "vargo")
        page.evaluate("document.fonts.ready")
        card = page.locator("#hub-detail")
        initial_id = card.get_attribute("data-id")
        # Series bar taps must hold the exact reading position across repeated selections.
        for idx in (3, 1):
            bar = card.locator(".v3p-c2__bar").nth(idx)
            bar.evaluate("el=>el.scrollIntoView({block:'center'})")
            page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            y = bar.bounding_box()["y"]
            bar.click()
            page.wait_for_function(
                "i => document.querySelectorAll('#hub-detail .v3p-c2__bar')[i]?.getAttribute('aria-pressed')==='true'",
                arg=idx,
            )
            page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            assert abs(bar.bounding_box()["y"] - y) < 4, (width, theme, idx, bar.bounding_box()["y"], y)

        def controls_state():
            return page.evaluate("""() => {
                const box = document.querySelector('#hub-detail');
                const btns = [...(box?.querySelectorAll('#hub-decision .h-dec-act button,[data-hub="detail-add"],[data-v3p="add"]') || [])];
                const busy = [...(box?.querySelectorAll('.h-line-shop [aria-busy="true"]') || [])].map(b => b.dataset.id);
                return {
                    count: btns.length,
                    allInert: btns.length > 0 && btns.every(b => b.inert === true),
                    anyInert: [...(box?.querySelectorAll('[inert]') || [])].some(b => b.inert === true),
                    busy,
                };
            }""")

        tab3(page, "lines")
        choices = card.locator('[data-hub="detail-line"]')
        line = choices.filter(has_text="34.5").first
        line_a_id = line.get_attribute("data-id")
        line.evaluate("el=>el.scrollIntoView({block:'center'})")
        page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        y = line.bounding_box()["y"]
        mine_before = context.request.get(env.url + "/api/upgrade/mine").json()
        slip_before = page.locator("#hub-slip-count").inner_text()
        # A slow request must leave the table on screen and disable add actions.
        # Rapidly choosing another offer supersedes the first (latest tap wins).
        waiting = []
        page.route("**/api/upgrade/line?*", lambda route: waiting.append(route))
        with page.expect_request("**/api/upgrade/line?*"):
            line.click()
        page.wait_for_function("document.querySelector('.h-line-shop [aria-busy=true]')!==null")
        assert abs(line.bounding_box()["y"] - y) < 4
        assert card.get_attribute("data-v3tab") == "lines"
        st_a = controls_state()
        assert st_a["allInert"] and st_a["busy"] == [line_a_id], st_a
        if width in (390, 430, 1280):
            other = choices.filter(has_text="42.5").first
            with page.expect_request("**/api/upgrade/line?*"):
                other.click()
            page.wait_for_function("document.querySelector('.h-line-shop [aria-busy=true]')?.textContent.includes('42.5')")
            line = other
            st_b = controls_state()
            assert st_b["allInert"] and st_b["busy"] == [line.get_attribute("data-id")], st_b
        assert len(waiting) == (2 if width in (390, 430, 1280) else 1)
        want = line.get_attribute("data-id")
        before = line.bounding_box()["y"]
        b_url = waiting[-1].request.url
        with page.expect_response(lambda r: r.url == b_url):
            waiting[-1].continue_()
        page.wait_for_function(
            "id => document.querySelector('#hub-detail')?.dataset.id === id && !document.querySelector('.h-line-shop [aria-busy=true]')",
            arg=want,
        )
        page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        st_after_b = controls_state()
        assert not st_after_b["anyInert"] and st_after_b["busy"] == [], st_after_b

        def card_snapshot():
            return page.evaluate("""() => {
                const card = document.querySelector('#hub-detail');
                const rec = card?.querySelector('.h-card-head')?.__v3Card?.doc?.record || null;
                const row = card?.querySelector('#hub-decision .h-dec-chance');
                const pick = row?.querySelector(':scope > :is(.v3p-lean,.h-dec-pick,.v3p-nog)')?.textContent?.trim() || '';
                const chance = row?.querySelector(':scope > b')?.textContent?.trim() || '';
                return {
                    id: card?.dataset.id || null,
                    tab: card?.dataset.v3tab || null,
                    docKey: rec ? [rec.sport, rec.offer.platform, rec.offer.offer_id].join('|') : null,
                    docGrade: rec?.scout?.grade || null,
                    docLine: rec?.offer?.line ?? null,
                    pick,
                    chance,
                };
            }""")

        expected = card_snapshot()
        assert expected["id"] == want and expected["docKey"] == want, expected
        assert expected["chance"] and expected["pick"], expected
        if len(waiting) == 2:
            a_url = waiting[0].request.url
            with page.expect_response(lambda r: r.url == a_url):
                waiting[0].continue_()
            page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        assert card.get_attribute("data-id") == want
        assert card.locator('.h-line-shop [aria-pressed="true"]').get_attribute("data-id") == want
        assert line.get_attribute("aria-pressed") == "true"
        assert card.get_attribute("data-v3tab") == "lines"
        assert card_snapshot() == expected
        assert not controls_state()["anyInert"]
        assert context.request.get(env.url + "/api/upgrade/mine").json() == mine_before
        assert page.locator("#hub-slip-count").inner_text() == slip_before
        drift, top, remaining = card.evaluate("""(box, y) => {
            const current=box.querySelector('.h-line-shop [aria-pressed=true]');
            return [current.getBoundingClientRect().top-y,box.scrollTop,box.scrollHeight-box.clientHeight-box.scrollTop];
        }""", before)
        assert top > 0
        assert abs(drift) < 5 or (remaining <= 2 and 0 < drift < 60), (drift, top, remaining)
        if width in (390, 430, 1280):
            # Pick an uncached sibling book offer to verify failed-response recovery and in-flight tab changes.
            used_ids = {initial_id, line_a_id, want}
            third_id = page.evaluate(
                """used => {
                    const btn = [...document.querySelectorAll('#hub-detail .h-line-shop [data-hub="detail-line"]')]
                        .find(b => !used.includes(b.dataset.id));
                    return btn ? btn.dataset.id : null;
                }""",
                list(used_ids),
            )
            assert third_id, used_ids
            third = card.locator(f'.h-line-shop [data-hub="detail-line"][data-id="{third_id}"]')
            third.evaluate("el=>el.scrollIntoView({block:'center'})")
            page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            third_y = third.bounding_box()["y"]

            # 1) Failed response recovers disabled controls, keeps reading position, and preserves last valid grade.
            page.unroute("**/api/upgrade/line?*")
            failed = []
            page.route("**/api/upgrade/line?*", lambda route: failed.append(route))
            with page.expect_request("**/api/upgrade/line?*"):
                third.click()
            page.wait_for_function("document.querySelector('.h-line-shop [aria-busy=true]')!==null")
            assert controls_state()["allInert"]
            fail_url = failed[0].request.url
            with page.expect_response(lambda r: r.url == fail_url):
                failed[0].fulfill(status=503, content_type="application/json", body='{"error":"unavailable"}')
            page.wait_for_function("!document.querySelector('.h-line-shop [aria-busy=true]')")
            page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            st_fail = controls_state()
            assert not st_fail["anyInert"] and st_fail["busy"] == [], st_fail
            assert card_snapshot() == expected
            assert abs(third.bounding_box()["y"] - third_y) < 5
            assert "unavailable" in page.locator("#u-toast").inner_text().casefold()

            # 2) An intentional tab change while a line request is in flight recovers controls and stays on the chosen tab.
            page.unroute("**/api/upgrade/line?*")
            late = []
            page.route("**/api/upgrade/line?*", lambda route: late.append(route))
            with page.expect_request("**/api/upgrade/line?*"):
                third.click()
            page.wait_for_function("document.querySelector('.h-line-shop [aria-busy=true]')!==null")
            assert len(late) == 1 and controls_state()["allInert"]
            card.locator('.v3p-tabs3 [data-v3p-tab="results"]').click()
            page.wait_for_function("document.querySelector('#hub-detail')?.dataset.v3tab === 'results'")
            assert not controls_state()["anyInert"]
            late_url = late[0].request.url
            with page.expect_response(lambda r: r.url == late_url):
                late[0].continue_()
            page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            after_tab = card_snapshot()
            assert after_tab["tab"] == "results", after_tab
            assert after_tab["id"] == want and after_tab["docKey"] == want, after_tab
            assert after_tab["pick"] == expected["pick"] and after_tab["chance"] == expected["chance"], after_tab
            assert not controls_state()["anyInert"]
            assert context.request.get(env.url + "/api/upgrade/mine").json() == mine_before
            assert page.locator("#hub-slip-count").inner_text() == slip_before
        assert not page.errors
    finally:
        context.close()


@pytest.mark.parametrize("width,theme", [(390, "light"), (430, "dark"), (1280, "light")])
@pytest.mark.parametrize("line,kind", [(38.5, "standard"), (42.5, "demon")], ids=["standard", "demon"])
def test_card_line_select_preserves_tab_and_scroll_position(browser, env, monkeypatch, width, theme, line, kind):
    setup(env, monkeypatch, theme)
    context, page = l3_page(browser, env, {"width": width, "height": 844}, theme)
    try:
        open3(page, "cs2", "vargo")
        page.evaluate("document.fonts.ready")
        card = page.locator("#hub-detail")
        original = card.get_attribute("data-id")
        bar = card.locator(".v3p-c2__bar").nth(3)
        bar.click()
        tab3(page, "maps")
        assert card.get_attribute("data-v3tab") == "maps"
        card.locator(".v3p-clear").click()
        tile = card.locator(".v3p-t3:not([disabled])").nth(1)
        chosen = tile.get_attribute("data-v3p-map")
        tile.click()
        card.evaluate("el => { el.scrollTop = Math.min(260, Math.max(80, el.scrollHeight - el.clientHeight)); }")
        page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        before_top = card.evaluate("el => el.scrollTop")
        assert before_top >= 60
        sel = card.locator("#hub-card-line")
        target_val = sel.evaluate("""(el, line) => [...el.options].find(
            opt => opt.value !== el.value && opt.textContent.includes(line))?.value""", str(line))
        assert target_val and target_val != card.get_attribute("data-id")
        pending = []
        page.route("**/api/upgrade/line?*", lambda route: pending.append(route))
        with page.expect_request("**/api/upgrade/line?*"):
            sel.select_option(value=target_val)
        if kind == "standard":
            # An ordinary switch shows the pending offer while its chart loads.
            page.wait_for_selector("#hub-detail[data-v3wait]", timeout=5000)
            assert card.get_attribute("data-id") == target_val
        else:
            # An alternate must keep the original card until its own receipt is verified.
            page.wait_for_timeout(500)  # beyond the ordinary 250ms loading threshold
            assert card.get_attribute("data-id") == original
            assert card.get_attribute("data-v3wait") is None
            assert card.evaluate("el => el.querySelector('.h-card-head').__v3Card.doc.record.offer.line") == 38.5
        assert card.get_attribute("data-v3tab") == "maps"
        assert card.evaluate("el => el.scrollTop") == before_top
        pending[0].continue_()
        page.wait_for_function(
            "id => document.querySelector('#hub-detail')?.dataset.id === id && document.querySelector('#hub-detail>.h-card-head')?.__v3Card?.doc?.record",
            arg=target_val,
        )
        page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        after = card.evaluate("""el => ({
            id: el.dataset.id,
            tab: el.dataset.v3tab,
            top: el.scrollTop,
            line: el.querySelector('.h-card-head')?.__v3Card?.doc?.record?.offer?.line ?? null,
            kind: el.querySelector('.h-card-head')?.__v3Card?.doc?.record?.market?.line_type,
        })""")
        assert after["id"] == target_val and after["line"] == line and after["kind"] == kind, after
        assert after["tab"] == "maps", after
        assert after["top"] == before_top, (after, before_top)
        assert sel.input_value() == target_val
        assert card.locator('[data-v3p-map][aria-pressed="true"]').get_attribute("data-v3p-map") == chosen
        # A cached return to the first offer also keeps the chosen map and series.
        page.unroute("**/api/upgrade/line?*")
        sel.select_option(value=original)
        page.wait_for_function("id => document.querySelector('#hub-detail').dataset.id === id", arg=original)
        assert card.get_attribute("data-v3tab") == "maps"
        assert card.evaluate("el => el.scrollTop") == before_top
        assert card.locator('[data-v3p-map][aria-pressed="true"]').get_attribute("data-v3p-map") == chosen
        tab3(page, "results")
        assert bar.get_attribute("aria-pressed") == "true"
        assert not page.errors
    finally:
        context.close()
