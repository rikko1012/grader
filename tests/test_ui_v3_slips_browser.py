"""v3 group B (slips) in a real browser against the real Handler with fixture data (web/UI_V3.md): SCOUT_UI_V3=1, 390x844 and
1280x900, dark and light. Slip Studio (My slip / Auto-build / Tracked), the desktop slip column, the phone toast dock. Every field the
slip shows today stays: the hub's own nodes keep their ids and text (slips.js only wraps, moves within the section and mirrors them).
V3_SHOTS=<folder> keeps a screenshot per page, size and theme."""
import re

import pytest

from tests.test_ui_v3_browser import v3_page, shot, PHONE, DESK
from tests.test_upgrade_browser import browser, env, context, no_h_scroll  # noqa: F401

GEN_DONE = (r"document.querySelector('#hub-generated .h-generated-card li') || /\w/.test(document.querySelector('#hub-generation-status').textContent)"
            r" && !document.querySelector('#hub-generate').disabled")


def seg(p, sel_id, value):
    p.locator(f'.sb-seg[data-for="{sel_id}"] button[data-v="{value}"]').click()
    p.wait_for_function(f"document.getElementById('{sel_id}').value === '{value}'")


def build_and_open(p, env):
    """Auto-build one PrizePicks 3-pick slip through the v3 controls, then open it in My slip (the hub's own flow)."""
    p.goto(env.url + '/#/slips?tab=build')
    p.wait_for_selector('.sb-seg[data-for="hub-generation-book"]')
    p.locator('#hub-generation-sports input[value=lol]').uncheck()
    seg(p, 'hub-generation-book', 'prizepicks')
    seg(p, 'hub-generation-count', '3')
    seg(p, 'hub-generation-slips', '2')
    p.locator('#hub-generate').click()
    p.wait_for_function(GEN_DONE, timeout=30000)
    assert p.locator('#hub-generated .h-generated-card li').count(), p.locator('#hub-generation-status').inner_text()


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_v3_slip_studio_my_slip_auto_build_and_tracked(browser, env, monkeypatch, size, theme):
    c, p = v3_page(browser, env, monkeypatch, "slips", size, theme)
    w = size["width"]
    try:
        # empty My slip: band (title, the hub's sync line, its action), tabs, the hub's empty state and Before you track
        p.wait_for_selector('#hub-studio-section .sb-band .h-studio-intro #hub-studio-sync')
        band = p.locator('#hub-studio-section .sb-band')
        assert band.locator('.sc-lit__title').inner_text() == 'Slips'
        assert [t.strip() for t in p.locator('.h-studio-tabs [role=tab]').all_inner_texts()][1:] == ['Auto-build', 'Tracked']
        # with nothing on the slip, Slips opens on the studio (approved mock 08); My slip's own empty state is one tap away
        p.wait_for_selector('[role=tab][data-hub=studio-tab][data-id=build][aria-selected=true]')
        shot(p, f"slips-lead-build-{w}-{theme}")
        p.locator('[role=tab][data-hub=studio-tab][data-id=slip]').click()
        p.wait_for_selector('#hub-studio-body .h-empty h3')
        assert band.locator('[data-hub=section][data-id=board]').is_visible()
        assert 'Add player props' in band.locator('[data-hub=section][data-id=board]').inner_text()
        assert p.locator('#hub-studio-body .h-empty h3').inner_text() == 'Your slip is empty'
        assert p.locator('.sb-aside .h-studio-explain h3').inner_text() == 'Before you track'
        no_h_scroll(p)
        shot(p, f"slips-empty-{w}-{theme}")

        # Auto-build: two panels; every select has a segmented control that drives it; the rail mirrors the live summary
        build_and_open(p, env)
        assert p.locator('.sb-panel').count() == 2
        for sid in ('hub-generation-book', 'hub-generation-type', 'hub-generation-slips', 'hub-generation-count', 'hub-generation-mix',
                    'hub-generation-games', 'hub-generation-repeats', 'hub-generation-side'):
            assert p.locator(f'#{sid}').count() == 1, sid                                     # the hub's own control stays
            assert p.locator(f'.sb-seg[data-for="{sid}"] button').count() == p.locator(f'#{sid} option').count(), sid
            assert p.locator(f'.sb-seg[data-for="{sid}"] [aria-pressed=true]').get_attribute('data-v') == p.evaluate(f"document.getElementById('{sid}').value"), sid
        assert p.locator('.sb-seg[data-for="hub-generation-type"] button').all_inner_texts() == ['Power', 'Flex']   # PrizePicks types
        assert p.locator('#hub-generation-lines').input_value() == 'standard' and not p.locator('#hub-generation-lines').is_visible()   # gen-1
        summary = p.evaluate("document.getElementById('hub-generation-summary').textContent")
        assert summary.startswith('2 slips × 3 picks · PrizePicks')
        assert p.locator('.sb-rail .sb-big').inner_text().startswith('2 slips × 3 picks')
        assert p.locator('.sb-rail #hub-generate').is_visible() and p.locator('.sb-rail #hub-generation-status').count() == 1
        assert p.locator('.sb-build > details summary').inner_text() == 'How lineups are built'
        cards = p.locator('#hub-generated .h-generated-card')
        assert cards.count() >= 1 and p.locator('#hub-generated .h-batch-head h2').inner_text().endswith('separate slips')
        p.locator('#hub-generated .h-batch-about > summary').click()                            # launch 2.11: what explains a batch is behind one line
        market_detail = p.locator('#hub-generated details details').filter(has_text='Available markets used for ranking')
        market_detail.locator('summary').click()
        assert 'eligible props' in market_detail.inner_text()
        no_h_scroll(p)
        market_detail.locator('summary').click()
        for i in range(cards.locator('li').count()):                                          # each leg: chance + its texts stay
            li = cards.locator('li').nth(i)
            assert re.fullmatch(r"\d+\.\d%", li.locator(':scope > b').inner_text()), li.inner_text()
            assert li.locator('.sb-av, .u-face').count() == 1
        no_h_scroll(p)
        shot(p, f"slips-build-{w}-{theme}")
        p.locator('#hub-generated').scroll_into_view_if_needed()
        shot(p, f"slips-generated-{w}-{theme}")
        # switching platform rebuilds the entry-type control from the hub's own options
        seg(p, 'hub-generation-book', 'underdog')
        p.wait_for_function("[...document.querySelectorAll('.sb-seg[data-for=\"hub-generation-type\"] button')].map(b=>b.textContent).join()===[...document.getElementById('hub-generation-type').options].map(o=>o.textContent.trim()).join()")
        seg(p, 'hub-generation-book', 'prizepicks')

        # My slip: the generated slip opened in the hub's own flow
        p.locator('#hub-generated [data-hub=use-generated]').first.click()
        p.locator('[role=tab][data-hub=studio-tab][data-id=slip]').click()
        p.wait_for_selector('#hub-studio-body .u-entry.ready', timeout=20000)
        p.wait_for_selector('.sb-sum--slip:not([hidden])')
        legs = p.locator('#hub-studio-body .u-leg')
        assert legs.count() == 3
        for i in range(3):
            leg = legs.nth(i)
            assert leg.locator('.u-leg-name').count() and leg.locator('.u-leg-pick').count() and leg.locator('.u-x').count()
            src = leg.locator('.u-leg-meta .sb-src').text_content()                             # today's read text, kept for readers
            assert re.match(r"^(?:[A-F][+-]? |Lean )(?:Over|Under) \d+\.\d%$", src), src
            read = leg.locator('.sb-read')
            assert read.locator(':scope > b').inner_text() == src.split()[-1]
            assert read.locator(':scope > small:not(.sb-stake)').inner_text() == 'Model estimate'
            assert read.locator('.sc-grade').inner_text() in src
            assert re.match(r"^Stake \d+(\.\d+)?U$", read.locator('.sb-stake').inner_text()), read.inner_text()   # one stake per line
            # the period stays one token: "Maps 1-2" never breaks after its hyphen
            per = leg.locator('.u-leg-pick .sb-per')
            assert per.count() == 1 and p.evaluate("e => e.getClientRects().length", per.element_handle()) == 1
            assert leg.locator('.sb-av, .sb-face').count() == 1
        for sel in ('.u-status', '.u-det[data-det=checks]', '.u-entry-h .u-seg', '.u-entry-foot', '[data-u=track]', '[data-u=copy]', '[data-u=clear]', '[data-u=check]'):
            assert p.locator(f'#hub-studio-body {sel}').count() >= 1, sel
        assert p.locator('.sb-sum--slip h3').inner_text() == 'This slip'
        rows = p.locator('.sb-sum--slip dt').all_inner_texts()
        assert rows[0].startswith('PrizePicks · ') and rows[-1] == 'Checked'
        assert p.locator('.sb-sum--slip dd').first.inner_text().startswith('3 picks')
        assert p.locator('#hub-studio-tab-n').inner_text() == '3'
        p.wait_for_function("document.querySelector('#hub-studio-sync').textContent.startsWith('Saved to your account')", timeout=20000)
        no_h_scroll(p)
        shot(p, f"slips-my-slip-{w}-{theme}")
        # entry-type switch is the hub's own button; the leg reads repaint
        p.locator('#hub-studio-body .u-seg [data-u=etype]').nth(1).click()
        p.wait_for_function("document.querySelector('#hub-studio-body .u-seg [aria-pressed=true]').textContent==='Flex'")
        p.wait_for_function("document.querySelectorAll('#hub-studio-body .u-leg .sb-read').length===3")

        # Tracked: the hub's own panel
        p.locator('[role=tab][data-hub=studio-tab][data-id=tracked]').click()
        p.wait_for_selector('[data-studio-panel=tracked]:not([hidden]) .h-tracked-slips h2')
        assert p.locator('.h-tracked-slips h2').inner_text() == 'Tracked slips'
        assert not p.locator('.sb-band [data-hub=section][data-id=board]').is_visible()          # My slip's action stays in My slip
        assert p.locator('.sb-band #hub-studio-sync').is_visible()
        no_h_scroll(p)
        shot(p, f"slips-tracked-{w}-{theme}")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_v3_desktop_slip_column_reads_like_the_board_row(browser, env, monkeypatch, theme):
    c, p = v3_page(browser, env, monkeypatch, "board", DESK, theme)
    try:
        # polish2 (mocks 11 / B): no slip rail while the slip is empty, and no Hide slip button in the sort row
        p.wait_for_selector('#hub-rows tr[data-record]')
        p.wait_for_function("document.getElementById('u-hub').classList.contains('h-focus-board')")
        assert not p.locator('#u-hub .h-slip').is_visible() and not p.locator('#hub-focus').is_visible()
        # with a pick on a 1440+ screen the rail opens by itself
        p.set_viewport_size({"width": 1440, "height": 900})
        p.locator("#hub-rows tr[data-record] .h-add:not(.h-add-info)").first.click()
        p.wait_for_selector('#u-hub .h-slip #hub-slip-content')
        p.wait_for_selector('#hub-slip-content .u-leg .sb-read', timeout=20000)
        leg = p.locator('#hub-slip-content .u-leg').first
        assert leg.locator('.u-leg-meta .sb-src').count() == 1 and leg.locator('.u-x').count() == 1
        assert p.locator('.h-slip > header h2').inner_text().startswith('Slip')
        assert p.locator('.h-slip > footer').inner_text().startswith('One entry per platform')
        bg = p.evaluate("getComputedStyle(document.querySelector('#u-hub .h-slip')).backgroundColor")
        assert bg == ('rgb(246, 247, 249)' if theme == 'light' else 'rgb(12, 14, 17)')
        no_h_scroll(p)
        shot(p, f"slips-column-1440-{theme}")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_v3_phone_toast_docks_above_the_bottom_bar(browser, env, monkeypatch, theme):
    c, p = v3_page(browser, env, monkeypatch, "board", PHONE, theme)
    try:
        p.locator("#hub-rows tr[data-record] .h-add:not(.h-add-info)").first.click()
        p.wait_for_selector('.u-toast.on')
        t = p.evaluate("document.querySelector('.u-toast.on').getBoundingClientRect().bottom")
        bar = p.evaluate("document.querySelector('.sc-v3-tabs').getBoundingClientRect().top")
        assert t <= bar
        shot(p, f"slips-toast-390-{theme}")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_v3_book_dialog_and_lineup_image_action(browser, env, monkeypatch, theme):
    import server
    monkeypatch.setenv('SCOUT_WORKSPACE_V2', '1')
    monkeypatch.setattr(server, 'PP_OPEN_LINK', True)
    c, p = v3_page(browser, env, monkeypatch, "slips", DESK, theme)
    try:
        p.wait_for_selector('[role=tab][data-hub=studio-tab][data-id=build][aria-selected=true]')   # an empty slip opens on Auto-build
        p.locator('[role=tab][data-hub=studio-tab][data-id=slip]').click()
        p.wait_for_selector('.sb-band [data-hub=share-card] svg')                            # the hub's own button, in the band
        assert 'Share slip picture' in p.locator('.sb-band [data-hub=share-card]').inner_text()
        p.goto(env.url + '/#/board')
        p.wait_for_selector('#hub-rows tr[data-record]')
        p.locator('#hub-sports [data-id=cs2]').click()
        p.locator('#hub-platform [data-id=prizepicks]').click()
        for name in ('vargo', 'orlo'):                                                       # as test_workspace_v2_browser does
            p.locator('#hub-q').fill(name)
            p.locator('#hub-rows .h-add:not([disabled])').first.click()
        p.evaluate("location.hash='/slips'")
        p.wait_for_selector('#hub-studio-body [data-u=open-entry]', timeout=20000)
        p.locator('#hub-studio-body [data-u=open-entry]').first.click()
        box = p.locator('#u-book-open')
        box.wait_for(state='visible')
        assert box.locator('a.u-gold').get_attribute('href').startswith('https://app.prizepicks.com/board?projections=')
        assert box.bounding_box()['width'] <= 421
        shot(p, f"slips-book-dialog-1280-{theme}")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_v3_slips_between_1024_and_1100(browser, env, monkeypatch):
    c, p = v3_page(browser, env, monkeypatch, "slips", {"width": 1060, "height": 900}, "dark")
    try:
        build_and_open(p, env)
        no_h_scroll(p)
        shot(p, "slips-build-1060-dark")
        p.locator('#hub-generated [data-hub=use-generated]').first.click()
        p.locator('[role=tab][data-hub=studio-tab][data-id=slip]').click()
        p.wait_for_selector('#hub-studio-body .u-entry.ready', timeout=20000)
        no_h_scroll(p)
        shot(p, "slips-my-slip-1060-dark")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_flag_off_the_slip_studio_is_untouched(browser, env, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "0")
    c = context(browser, env, PHONE)
    try:
        p = c.new_page()
        p.goto(env.url + '/#/slips')
        p.wait_for_selector('#hub-studio-section:not([hidden])')
        assert p.evaluate("!window.ScoutV3") and p.locator('.sb-band, .sb-panel, .sb-seg, .sb-aside').count() == 0
        assert p.locator('[data-studio-panel=slip] > .h-studio-intro').count() == 1
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_v3_empty_slip_leads_with_auto_build_but_never_hides_picks(browser, env, monkeypatch, size):
    """polish1: an empty slip opens Slips on Auto-build. That switch is undone as soon as the slip holds picks: a pick added from the
    board brings My slip back on the next visit, and a reload straight onto /#/slips with a saved slip shows My slip."""
    c, p = v3_page(browser, env, monkeypatch, "slips", size, "dark")
    try:
        p.wait_for_selector('[role=tab][data-hub=studio-tab][data-id=build][aria-selected=true]')
        p.goto(env.url + '/#/board')
        p.wait_for_selector('#hub-rows tr[data-record] .h-add:not([disabled]):not(.h-add-info)')
        p.locator('#hub-rows tr[data-record] .h-add:not([disabled]):not(.h-add-info)').first.click()
        if p.locator('#hub-card').is_visible():
            p.locator('#hub-detail [data-hub=detail-add]:not([disabled])').click()
        p.wait_for_function("document.getElementById('hub-studio-tab-n').textContent.trim() !== '0'")
        p.evaluate("location.hash='/slips'")
        p.wait_for_selector('#hub-studio-section:not([hidden])')
        p.wait_for_selector('[role=tab][data-hub=studio-tab][data-id=slip][aria-selected=true]', timeout=10000)
        p.reload()
        p.wait_for_selector('#hub-studio-section:not([hidden])', timeout=30000)
        p.wait_for_function("document.getElementById('hub-studio-tab-n').textContent.trim() !== '0'", timeout=20000)
        p.wait_for_timeout(500)
        assert p.locator('[role=tab][data-hub=studio-tab][data-id=slip]').get_attribute('aria-selected') == 'true'
        assert not p.errors, p.errors
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------ qa 11-20 (bug hunt on live data)
def test_v3_studio_arrives_on_auto_build_without_a_focus_ring(browser, env, monkeypatch):
    """The empty-slip switch to Auto-build presses the hub's tab, and the hub focuses the tab it selects: the tab showed its focus
    outline on arrival, as if the member had tabbed to it."""
    c, p = v3_page(browser, env, monkeypatch, "slips", DESK, "dark")
    try:
        p.wait_for_selector('[role=tab][data-hub=studio-tab][data-id=build][aria-selected=true]')
        p.wait_for_timeout(300)
        assert p.evaluate("document.activeElement && document.activeElement.matches('[data-hub=studio-tab]')") is False
        assert p.evaluate("getComputedStyle(document.querySelector('[data-hub=studio-tab][data-id=build]')).outlineStyle") == "none"
        build_and_open(p, env)
        badges = p.evaluate("[...document.querySelectorAll('#hub-generated .h-generated-card>header>span')].map(s => Math.round(s.getBoundingClientRect().height))")
        assert badges and len(set(badges)) == 1                                       # SLIP over its number on every card alike
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_v3_lean_leg_reads_model_estimate_not_no_grade(browser, env, monkeypatch, size):
    """A sports line with Grader's side and no letter reads Lean Under / Stake 0U on the board; its slip leg kept the hub's raw
    'No grade: No grade yet' under the chance (a status label). It reads 'Model estimate', as every other leg does."""
    c, p = v3_page(browser, env, monkeypatch, "board", size, "light")
    try:
        row = p.locator('#hub-rows tr[data-record]', has_text="Karl Anders").first
        row.wait_for(timeout=30000)
        assert "Lean Under" in row.inner_text()
        row.locator('.h-add:not(.h-add-info)').click()
        if p.locator('#hub-detail [data-hub=detail-add]:not([disabled])').is_visible():
            p.locator('#hub-detail [data-hub=detail-add]:not([disabled])').click()
        p.goto(env.url + '/#/slips')
        p.wait_for_selector('#hub-studio-section:not([hidden])')
        p.locator('[role=tab][data-hub=studio-tab][data-id=slip]').click()
        leg = p.locator('#hub-studio-body .u-leg', has_text="Karl Anders").first
        leg.locator('.sb-read .sc-grade--lean').wait_for(timeout=20000)
        read = leg.locator('.sb-read').inner_text()
        assert "Lean Under" in read and "Model estimate" in read and "No grade" not in read, read
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("width", [1280, 1440])
def test_v3_slip_column_leg_stays_inside_the_column(browser, env, monkeypatch, width):
    """A column leg with the hub's swap advice: its read (chance, label, grade, stake) sat under the advice in one line and the stake
    ran past the column's right edge. The read follows the pick and wraps; the advice spans the leg."""
    c, p = v3_page(browser, env, monkeypatch, "board", {"width": width, "height": 900}, "dark")
    try:
        p.wait_for_selector('#hub-rows tr[data-record]')
        p.locator('#hub-rows tr[data-record]', has_text="brandr").first.locator('.h-add:not(.h-add-info)').click()
        if not p.locator('#u-hub .h-slip').is_visible():
            p.locator('#hub-focus').click()
        p.wait_for_selector('#hub-slip-content .u-leg .sb-read .sb-stake', timeout=20000)
        p.wait_for_selector('#hub-slip-content .u-leg .u-leg-advice', timeout=20000)
        out = p.evaluate("""() => { const col = document.querySelector('#u-hub .h-slip').getBoundingClientRect();
          return [...document.querySelectorAll('#hub-slip-content *')].filter(e => e.offsetParent && e.getBoundingClientRect().right > col.right + 1).map(e => e.className) }""")
        assert not out, out
        read, advice = p.evaluate("""() => { const l = document.querySelector('#hub-slip-content .u-leg');
          return [l.querySelector('.sb-read').getBoundingClientRect().top, l.querySelector('.u-leg-advice').getBoundingClientRect().top] }""")
        assert read < advice                                                           # the read follows the pick, above the advice
        assert not p.errors, p.errors
    finally:
        c.close()


def test_v3_phone_generate_brings_the_batch_into_view(browser, env, monkeypatch):
    """Phone: the generated slips sit about 1,800px under the Auto-build form and only the bar's subtitle changed, so a tap on
    Generate looked like nothing happened. A fresh batch now scrolls its header into view under the 56px app bar."""
    c, p = v3_page(browser, env, monkeypatch, "slips", PHONE, "dark")
    try:
        p.wait_for_selector('[role=tab][data-hub=studio-tab][data-id=build][aria-selected=true]')
        p.locator('#hub-generate').click()
        p.wait_for_selector('#hub-generated .h-generated-card', timeout=30000)
        p.wait_for_function("(() => { const t = document.querySelector('#hub-generated .h-batch-head').getBoundingClientRect().top; return t >= 56 && t < innerHeight / 2 })()",
                            timeout=5000)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_v3_autobuild_presets_and_sport_bar(browser, env, monkeypatch, size):
    """Auto-build UX: 1-tap quick presets drive count/type/slips on both PrizePicks and Underdog, and All/Clear sport buttons
    toggle every enabled sport with a live X / Y count badge and zero horizontal overflow."""
    c, p = v3_page(browser, env, monkeypatch, "slips", size, "dark")
    try:
        p.wait_for_selector('.sb-quickstart .sb-preset[data-preset="2p"]')
        p.locator('.sb-qs-book[data-book="prizepicks"]').click()
        p.wait_for_function("document.getElementById('hub-generation-book').value==='prizepicks'")
        assert p.locator('.sb-qs-book[data-book="prizepicks"]').get_attribute('aria-pressed') == 'true'
        p.locator('.sb-preset[data-preset="2p"]').click()
        p.wait_for_function("document.getElementById('hub-generation-count').value==='2' && document.getElementById('hub-generation-type').value==='power' && document.getElementById('hub-generation-slips').value==='4'")
        assert p.locator('.sb-preset[data-preset="2p"]').get_attribute('aria-pressed') == 'true'

        p.locator('.sb-preset[data-preset="6f"]').click()
        p.wait_for_function("document.getElementById('hub-generation-count').value==='6' && document.getElementById('hub-generation-type').value==='flex' && document.getElementById('hub-generation-slips').value==='2'")
        assert p.locator('.sb-preset[data-preset="6f"]').get_attribute('aria-pressed') == 'true'
        assert p.locator('.sb-preset[data-preset="2p"]').get_attribute('aria-pressed') == 'false'

        # Underdog maps power -> standard and flex -> flex
        p.locator('.sb-qs-book[data-book="underdog"]').click()
        p.wait_for_function("document.getElementById('hub-generation-book').value==='underdog'")
        assert p.locator('.sb-qs-book[data-book="underdog"]').get_attribute('aria-pressed') == 'true'
        p.locator('.sb-preset[data-preset="2p"]').click()
        p.wait_for_function("document.getElementById('hub-generation-count').value==='2' && document.getElementById('hub-generation-type').value==='standard' && document.getElementById('hub-generation-slips').value==='4'")
        assert p.locator('.sb-preset[data-preset="2p"]').get_attribute('aria-pressed') == 'true'
        p.locator('.sb-preset[data-preset="3f"]').click()
        p.wait_for_function("document.getElementById('hub-generation-count').value==='3' && document.getElementById('hub-generation-type').value==='flex' && document.getElementById('hub-generation-slips').value==='4'")
        assert p.locator('.sb-preset[data-preset="3f"]').get_attribute('aria-pressed') == 'true'

        # Instant All / Clear sport selection controls (only counts visible sports with open lines)
        bar = p.locator('#hub-generation-sports .sb-sport-bar')
        assert bar.is_visible()
        total = p.locator('#hub-generation-sports > label:not(.sb-sport-empty) input[type="checkbox"]:not(:disabled)').count()
        assert total >= 1
        bar.locator('[data-sb-sports="none"]').click()
        p.wait_for_function("document.querySelectorAll('#hub-generation-sports > label:not(.sb-sport-empty) input[type=\"checkbox\"]:checked').length===0")
        assert bar.locator('.sb-sport-n').inner_text() == f"0 / {total}"
        assert bar.locator('[data-sb-sports="none"]').is_disabled()
        assert not bar.locator('[data-sb-sports="all"]').is_disabled()

        bar.locator('[data-sb-sports="all"]').click()
        p.wait_for_function(f"document.querySelectorAll('#hub-generation-sports > label:not(.sb-sport-empty) input[type=\"checkbox\"]:checked').length==={total}")
        assert bar.locator('.sb-sport-n').inner_text() == f"{total} / {total}"
        assert bar.locator('[data-sb-sports="all"]').is_disabled()
        # A sport with 0 open lines (data-zero="true") is hidden from Eligible sports
        p.evaluate("""() => {
            const lab = document.querySelector('#hub-generation-sports > label:not(.sb-sport-empty)');
            let n = lab.querySelector('.h-gen-n');
            if (!n) { n = document.createElement('small'); n.className = 'h-gen-n'; (lab.querySelector('span') || lab).appendChild(n); }
            n.textContent = '0 open'; n.setAttribute('data-zero', 'true');
        }""")
        p.wait_for_function("document.querySelectorAll('#hub-generation-sports > label.sb-sport-empty').length >= 1")
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


def test_v3_my_slip_quick_check_and_lock_summary(browser, env, monkeypatch):
    """My slip: 'Check a slip you have' finds open lines for typed names, reports unknown names honestly without
    silently adding them, and 1-tap Add lands the pick in My slip."""
    c, p = v3_page(browser, env, monkeypatch, "board", PHONE, "dark")
    try:
        p.wait_for_selector('#hub-rows tr[data-record]')
        sample_name = p.locator('#hub-rows tr[data-record] .h-player b').first.inner_text().strip()
        p.goto(env.url + '/#/slips?tab=slip')
        p.wait_for_selector('[role=tab][data-hub=studio-tab][data-id=slip]')
        p.locator('[role=tab][data-hub=studio-tab][data-id=slip]').click()
        p.wait_for_selector('.sb-check > summary')
        p.locator('.sb-check > summary').click()
        p.locator('.sb-check__in').fill(f"{sample_name}, zzz_unknown_player_xyz")
        p.locator('.sb-check__go').click()
        p.wait_for_selector('.sb-check__add')
        assert 'No open PrizePicks or Underdog line' in p.locator('.sb-check__out').inner_text()
        p.locator('.sb-check__add').first.click()
        p.wait_for_selector('#hub-studio-body .u-leg', timeout=20000)
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


def test_v3_quick_check_never_mixes_two_players_and_prints_no_made_up_chance(browser, env, monkeypatch):
    """a surname that is two people is two groups (a line on two players together comes last), an accent does not matter, and a line without a chance has none"""
    c, p = v3_page(browser, env, monkeypatch, "board", PHONE, "dark")
    try:
        p.wait_for_selector('#hub-rows tr[data-record]')
        p.goto(env.url + '/#/slips?tab=slip')
        p.locator('[role=tab][data-hub=studio-tab][data-id=slip]').click()
        p.wait_for_selector('.sb-check > summary')
        p.evaluate("""() => { const line = (name, team, p, side = 'over') => ({sport: 'nba', player: {name, team}, event: {id: 'g'}, offer: {platform: 'prizepicks', line: 9.5},
            market: {line_type: 'standard', stat: 'points', stat_label: 'Points', period_label: 'Full game'}, scout: {side, p_side: p, grade: 'B'}});
          const all = {a: line('Dylan Harper + Josh Hart', '', .7), b: line('Dylan Harper', 'SAS', .55), c: line('Ron Harper', 'BOS', null), d: line('Luka Dončić', 'LAL', .6)};
          window.ScoutV3.boardRecs = () => all; }""")
        p.locator('.sb-check > summary').click()

        def ask(what):
            p.locator('.sb-check__in').fill(what)
            p.locator('.sb-check__go').click()
            return p.evaluate("[...document.querySelectorAll('.sb-check__grp')].map(g => [g.querySelector('strong').firstChild.textContent.trim(), g.querySelectorAll('li').length, (g.querySelector('small ~ small, li small') || {}).textContent])")
        assert [g[:2] for g in ask("Harper")] == [["Dylan Harper", 1], ["Ron Harper", 1], ["Dylan Harper + Josh Hart", 1]]
        assert "· 0.0%" not in p.locator('.sb-check__out').inner_text() and "NaN" not in p.locator('.sb-check__out').inner_text() and "55.0%" in p.locator('.sb-check__out').inner_text()
        assert [g[0] for g in ask("ron harper")] == ["Ron Harper"] and [g[0] for g in ask("doncic")] == ["Luka Dončić"]
        assert p.evaluate("typeof window.scoutNow()") == "number" and not p.errors
        no_h_scroll(p)
    finally:
        c.close()
