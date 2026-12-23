"""The installed app's own frame (web/v3/app-frame.js, app-frame.css): one header, slim board controls, one Refine sheet, the player card's
own bar. WebKit with the iPhone app's user agent, the real page over the local fixture; nothing leaves this computer."""
import re
from pathlib import Path

import pytest

import whop_auth
from tests.test_ui_next_mobile_overlap_browser import OVERLAP
from tests.test_upgrade_browser import env, no_h_scroll, sync_api, OWNER  # noqa: F401
from tests.test_ui_v3_board_browser import PROD_FLAGS, ROW

IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
APP = IPHONE + "Mobile/15E148 PropGraderApp/1.0"
SAFARI = IPHONE + "Version/18.0 Mobile/15E148 Safari/604.1"
CSS = Path(__file__).resolve().parents[1] / "web" / "v3" / "app-frame.css"
TOP = "q => Math.round(document.querySelector(q).getBoundingClientRect().top)"
# the control under the finger: its middle, and 21 px above and below it, all belong to it (a 44 px tap area)
TAP = """q => { const n = document.querySelector(q); if (!n) return q + ' is missing'; const r = n.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
  for (const d of [0, -20, 20]) { const hit = document.elementFromPoint(x, y + d); if (!hit || !(n === hit || n.contains(hit))) return q + ' ' + d + ' hits ' + (hit && (hit.id || hit.className)); }
  return r.width >= 34 ? '' : q + ' is ' + r.width + ' wide'; }"""


@pytest.fixture(scope="module")
def webkit():
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.webkit.launch()
        except sync_api.Error as e:
            pytest.skip(f"webkit missing: {e}")
        yield b
        b.close()


@pytest.fixture
def app(webkit, env, monkeypatch):
    for flag in ("SCOUT_UI_V3", "SCOUT_WORKSPACE_V2", "SCOUT_RESEARCH_1220", "SCOUT_APP_FEEL", "SCOUT_TOUR", "SCOUT_WB_POLISH", "SCOUT_WB_ALERTS", "SCOUT_PUBLIC_RECORD", *PROD_FLAGS):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    opened = []

    def create(ua=APP, w=402, h=778, setup=None, path="/#/board?sport=nba", wait=True, reduce=False):
        ctx = webkit.new_context(user_agent=ua, viewport={"width": w, "height": h}, has_touch=True, reduced_motion="reduce" if reduce else "no-preference")
        opened.append(ctx)
        ctx.route("https://**/*", lambda route: route.abort())
        ctx.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        p = ctx.new_page()
        p.errors = []
        p.on("pageerror", lambda exc: p.errors.append(str(exc)) if "ResizeObserver" not in str(exc) else None)
        p.set_default_timeout(9000)
        p.add_init_script("try { localStorage.setItem('scout-tour-v1', 'seen') } catch (e) {}")
        if setup:
            setup(p)
        p.goto(env.url + path)
        if wait:
            p.wait_for_selector(ROW, timeout=20000)
            p.wait_for_function("!document.querySelector('#hub-sports [data-reserving]')")
            p.wait_for_timeout(500)
        return p

    yield create
    for ctx in opened:
        ctx.close()


def still(p):
    """what slides (app-feel.js) has arrived: a place is only measured at rest"""
    p.wait_for_function("document.getAnimations().every(a => a.playState !== 'running' || a.effect.getTiming().iterations === Infinity)")


def refine(p):
    p.locator("button.af-refine").click()
    sheet = p.locator("dialog.af-filters")
    sheet.wait_for(state="visible")
    return sheet


@pytest.mark.parametrize("w,h", [(402, 778), (375, 600), (320, 568), (430, 860)])
def test_first_card_starts_high_and_every_control_has_a_full_tap_area(app, w, h):
    p = app(w=w, h=h)
    assert p.evaluate(TOP, ROW) <= 190
    assert p.locator(".sc-v3-bar").bounding_box() == {"x": 0, "y": 0, "width": w, "height": 52}
    assert p.locator("#hub-title").bounding_box()["width"] <= 1                 # the page's title band is not drawn a second time
    assert p.locator(".af-t").inner_text().startswith("NBA")
    assert 52 <= p.locator(".sc-v3-tabs").bounding_box()["height"] <= 56
    for q in (".rx-book-list", '.sc-v3-bar [data-v3="search"]', ".sc-v3-bar [data-v3-bell]", '#hub-sports [aria-pressed="true"]', '#hub-platform [data-id="all"]',
              "button.af-refine", '.rx-tabs [data-rid="board"]', ".rx-explore", ".pg-board-tools", '.sc-v3-tabs [data-v3-nav="slips"]', '.sc-v3-tabs [data-v3="more"]'):
        assert p.evaluate(TAP, q) == ""
    # nothing in the third row runs into its neighbour (320 px: the sort name is shortened, not laid over Explore)
    assert p.locator(".rx-explore").bounding_box()["x"] + p.locator(".rx-explore").bounding_box()["width"] <= p.locator(".pg-board-tools").bounding_box()["x"]
    no_h_scroll(p)
    assert not p.errors


def test_everything_that_was_on_the_board_is_still_reachable(app):
    p = app()
    # sports, apps, the three views, the app picker
    p.locator('#hub-sports [data-id="nfl"]').click()
    p.wait_for_selector('#hub-sports [data-id="nfl"][aria-pressed="true"]')
    p.locator('#hub-sports [data-id="nba"]').click()
    p.wait_for_selector('#hub-sports [data-id="nba"][aria-pressed="true"]')
    p.locator('#hub-platform [data-id="underdog"]').click()
    p.wait_for_selector('#hub-platform [data-id="underdog"][aria-pressed="true"]')
    p.locator('#hub-platform [data-id="all"]').click()
    p.locator('.rx-tabs [data-rid="form"]').click()
    p.wait_for_selector('#hub-board-section[data-rx-mode="form"]')
    p.locator('.rx-tabs [data-rid="board"]').click()
    for button, inside in ((".rx-book-list", ".rx-book-menu"), (".rx-sport-list", ".rx-sports-menu"), (".rx-explore", '[data-rx="pane"]')):
        p.locator(button).click()
        p.locator("dialog[open] " + inside).first.wait_for(state="visible")
        p.keyboard.press("Escape")
        p.wait_for_function("!document.querySelector('dialog[open]')")
    # sorting and List / By game
    p.locator(".pg-board-tools").click()
    assert p.locator("#hub-sort").is_visible() and p.locator(".h-viewmode").is_visible() and p.locator("#sc-bd-legend").is_visible()
    p.locator(".pg-board-tools").click()
    assert p.locator("#hub-sort").is_hidden()
    # the Refine sheet: filters, quick filters, saved views, build, link, refresh, about the grades
    sheet = refine(p)
    for q in ("#hub-side", "#hub-stat", "#hub-minGrade", "[data-af=ranges]", "[data-af=build]", "[data-af=share]", "[data-af=refresh]"):
        assert sheet.locator(q).is_visible(), q
    assert sheet.locator("#hub-views-pop").is_hidden()
    sheet.locator("[data-af=views]").click()
    assert sheet.locator("#hub-views-pop").is_visible() and sheet.locator("[data-af=views]").get_attribute("aria-expanded") == "true"
    sheet.locator("#hub-side").select_option("over")
    p.keyboard.press("Escape")
    p.wait_for_function("!document.querySelector('dialog[open]')")
    p.wait_for_function("document.activeElement.className === 'af-refine'")        # the sheet hands the focus back in its close event
    assert p.locator("button.af-refine").get_attribute("aria-label") == "Refine, 1 on" and p.locator("#hub-chips").is_visible()
    p.locator("#hub-clear").click()
    p.wait_for_function("document.querySelector('button.af-refine').getAttribute('aria-label') === 'Refine'")
    assert p.evaluate(TOP, ROW) <= 190
    refine(p).locator("[data-af=ranges]").click()
    p.locator("dialog[open]:not(.af-filters)").wait_for(state="visible")
    p.keyboard.press("Escape")
    # search
    p.locator('.sc-v3-bar [data-v3="search"]').click()
    p.locator("#hub-q").wait_for(state="visible")
    rows = p.locator(ROW).count()
    p.locator("#hub-q").fill("zzzz")
    p.wait_for_function(f"document.querySelectorAll('{ROW}').length === 0")
    p.locator(".af-cancel").click()
    p.wait_for_function(f"document.querySelectorAll('{ROW}').length === {rows}")
    assert p.locator("#hub-q").is_hidden()
    assert not p.errors


def test_theme_and_help_moved_into_more(app):
    p = app()
    names = p.evaluate("[...document.querySelectorAll('.sc-v3-bar [data-v3-help], .sc-v3-bar [data-v3=theme]')].map(b => b.getAttribute('aria-label'))")
    assert len(names) == 2 and p.locator(".sc-v3-bar [data-v3-help]").is_hidden() and p.locator('.sc-v3-bar [data-v3="theme"]').is_hidden()
    p.locator('.sc-v3-tabs [data-v3="more"]').click()
    rows = p.locator("#sc-v3-more [data-af]")
    rows.first.wait_for(state="visible")
    assert sorted(rows.all_inner_texts()) == sorted(names)
    before = p.evaluate("document.documentElement.getAttribute('data-theme')")
    p.locator('#sc-v3-more [data-af="theme"]').click()
    assert p.evaluate("document.documentElement.getAttribute('data-theme')") != before
    p.locator('#sc-v3-more [data-af="help"]').click()
    p.locator("#sc-help").wait_for(state="visible")
    still(p)
    assert p.locator("#sc-v3-more").is_hidden()
    box = p.locator("#sc-help").bounding_box()
    assert box["y"] + box["height"] <= p.locator(".sc-v3-tabs").bounding_box()["y"]
    p.mouse.click(200, 300)                                     # a tap beside it closes it, and opens nothing under the finger
    p.wait_for_function("document.querySelector('#sc-help').hidden")
    assert p.locator("#hub-card").is_hidden()
    assert not p.errors


def test_controls_leave_while_the_list_moves_and_come_back(app):
    p = app(h=600)
    move = "y => { document.querySelector('#hub-center').scrollTop = y }"
    away = "() => document.querySelector('.af-controls').classList.contains('af-away')"
    p.evaluate(move, 90)
    p.wait_for_timeout(120)
    p.evaluate(move, 260)
    p.wait_for_function(away)
    p.wait_for_timeout(400)
    assert p.locator(".af-controls").bounding_box()["y"] + p.locator(".af-controls").bounding_box()["height"] <= 53
    assert p.locator(".sc-v3-bar").bounding_box()["y"] == 0
    p.evaluate(move, 240)                                       # any way up brings them back
    p.wait_for_function("() => !document.querySelector('.af-controls').classList.contains('af-away')")
    p.wait_for_timeout(400)
    assert round(p.locator(".af-controls").bounding_box()["y"]) == 52
    assert not p.errors


def test_a_card_has_its_own_bar(app):
    p = app()
    p.locator(ROW + " .h-player").first.click()
    p.locator(".af-cardbar").wait_for(state="visible")
    still(p)
    assert p.locator(".af-cardbar").bounding_box() == {"x": 0, "y": 0, "width": 402, "height": 52}
    assert p.evaluate("document.elementFromPoint(201, 26).closest('.af-cardbar') !== null && document.elementFromPoint(30, 26).closest('[data-af=back]') !== null")
    # the same three controls, with the names they have on the page
    for ours, page in (("back", ".h-back"), ("link", ".h-share"), ("star", ".h-star")):
        assert p.locator(f'.af-cardbar [data-af="{ours}"]').get_attribute("aria-label") == p.locator("#hub-detail " + page).get_attribute("aria-label")
        assert p.evaluate(TAP, f'.af-cardbar [data-af="{ours}"]') == ""
    star = p.locator('.af-cardbar [data-af="star"]')
    was = star.get_attribute("aria-pressed")
    star.click()
    p.wait_for_function("w => document.querySelector('.af-cardbar [data-af=star]').getAttribute('aria-pressed') !== w", arg=was)
    # the name shows in the bar once the big one has gone under it
    name = p.locator(".af-cardbar .af-name")
    assert not p.evaluate("document.querySelector('.af-cardbar').classList.contains('af-named')")
    p.evaluate("document.querySelector('#hub-detail').scrollTop = 260")
    p.wait_for_function("document.querySelector('.af-cardbar').classList.contains('af-named')")
    assert name.inner_text() and p.locator("#hub-card-title").inner_text().startswith(name.inner_text())
    # back: the chevron, then the history (the edge swipe of the iPhone)
    p.locator('.af-cardbar [data-af="back"]').click()
    p.wait_for_function("document.querySelector('#hub-card').hidden")
    assert p.evaluate(TOP, ROW) <= 190
    p.locator(ROW + " .h-player").first.click()
    p.locator(".af-cardbar").wait_for(state="visible")
    p.go_back()
    p.wait_for_function("document.querySelector('#hub-card').hidden")
    assert p.evaluate("document.elementFromPoint(100, 26).closest('.sc-v3-bar') !== null")
    assert not p.errors


@pytest.mark.parametrize("route,title,gone", [("slips", "Slips", "#hub-studio-section .sc-lit__title"), ("picks", "My picks", "#hub-picks-section>.h-section-head p"), ("tools", "Tools", "#hub-tools-section>.h-section-head p")])
def test_other_screens_keep_one_title_and_their_text_behind_the_i(app, route, title, gone):
    p = app()
    p.evaluate("r => { location.hash = '#/' + r }", route)
    p.wait_for_function("t => document.querySelector('.af-t').textContent === t", arg=title)
    assert p.evaluate("q => { const n = document.querySelector(q), r = n && n.getBoundingClientRect(); return !r || r.width <= 1 }", gone)
    assert p.locator(".rx-book-list").is_hidden()
    p.locator(".sc-v3-bar [data-af=info]").click()
    about = p.locator("dialog.af-about")
    about.wait_for(state="visible")
    assert about.locator("h2").inner_text() == title and len(about.locator(".af-body").inner_text()) > 20
    p.keyboard.press("Escape")
    p.wait_for_function("!document.querySelector('dialog[open]')")
    no_h_scroll(p)
    assert not p.errors


@pytest.mark.parametrize("row,gone,words", [("EV", "#hub-ev-section .ev-headline p", "Pick'em legs"), ("Line moves", "#v3x-view-note", "moved from where they opened"), ("Moneylines", "#v3-ml-title", "series winners"), ("What everything does", "#sc-guide-t", "")])
def test_a_tool_carries_its_own_name_and_starts_with_its_content(app, row, gone, words):
    p = app()
    p.locator('.sc-v3-tabs [data-v3="more"]').click()
    p.locator("#sc-v3-more .sc-more__a", has_text=row).first.click()
    p.wait_for_function("t => document.querySelector('.af-t').textContent === t", arg=row)
    p.wait_for_selector(gone, state="attached")
    p.wait_for_timeout(500)
    assert p.evaluate("q => document.querySelector(q).getBoundingClientRect().width <= 1", gone)
    if words:
        p.locator(".sc-v3-bar [data-af=info]").click()
        assert words in p.locator("dialog.af-about .af-body").inner_text()
        p.keyboard.press("Escape")
    # no browser triangle, no "another page" arrow outside the prop cards
    assert p.evaluate("""() => [...document.querySelectorAll('#hub-center summary')].filter(n => n.getClientRects().length && !n.closest('#hub-rows') && getComputedStyle(n).listStyleType !== 'none').length""") == 0
    no_h_scroll(p)
    assert not p.errors


def test_what_the_native_shell_holds_on_to_still_works(app):
    """ios/Grader/Member.swift and Board.swift press and extend these parts of the page by id and class."""
    p = app()
    with p.expect_request("**/api/upgrade/board**"):                                 # its pull to refresh
        p.evaluate("""document.querySelector('#u-hub .h-refresh[data-hub="refresh"]').click()""")
    p.wait_for_timeout(500)
    p.locator('.sc-v3-tabs [data-v3="more"]').click()
    p.wait_for_timeout(300)
    assert p.evaluate("""!!document.querySelector('#sc-v3-more > .sc-more__g[aria-label="Legal"]')""")          # its own rows go before this group
    ring = "(() => { const n = document.activeElement, c = getComputedStyle(n); return [!!n.closest('#sc-v3-more'), c.outlineStyle !== 'none' && c.outlineColor !== 'rgba(0, 0, 0, 0)']; })()"
    assert p.evaluate(ring) == [True, False]         # a finger opened it: no ring round the first row
    p.keyboard.press("Tab")
    assert p.evaluate(ring) == [True, True]         # a key: there it is
    p.evaluate("document.querySelector('.sc-v3-scrim:not([hidden])').click()")
    p.wait_for_function("document.querySelector('#sc-v3-more').hidden")
    p.locator(ROW + " .h-player").first.click()
    p.wait_for_selector('#hub-detail > .v3p-tabs3 > .v3p-tabs3__in[role="tablist"]')
    p.evaluate("""() => { const b = document.createElement('button'); b.dataset.pgIos = '1'; b.textContent = 'Line Lab'; document.querySelector('#hub-detail > .v3p-tabs3').append(b);
        document.querySelector('#hub-detail').scrollTop = 1200; }""")
    p.wait_for_timeout(400)
    assert p.evaluate(TOP, "#hub-detail > .v3p-tabs3") == 52                          # the card's tabs, with its Line Lab button, stop under the bar
    p.evaluate("""document.querySelector('.sc-v3-tabs [data-v3-nav="edge"]').click()""")      # a notification's way to Edge
    p.wait_for_function("document.querySelector('#hub-card').hidden && document.querySelector('.sc-v3-bar').getAttribute('data-af-screen') !== 'board'")
    assert not p.errors


def test_the_first_frame_has_its_final_places(app):
    held, free = [], []
    hold = lambda page: page.route("**/api/upgrade/board**", lambda route: route.fallback() if free else held.append(route))  # noqa: E731
    p = app(setup=hold, wait=False)
    p.wait_for_selector(".sc-bd-skel .sc-skrow")
    p.wait_for_timeout(300)
    places = """() => [".sc-v3-bar", ".rx-book-list", ".af-controls", "#hub-sports", "#hub-platform", "button.af-refine", ".rx-bar", ".sc-v3-tabs"].map(q => {
        const r = document.querySelector(q).getBoundingClientRect(); return [q, Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]; })"""
    early, card = p.evaluate(places), p.evaluate(TOP, ".sc-bd-skel .sc-skrow")
    tabs = p.locator(".sc-v3-tabs a:visible").all_inner_texts()
    assert p.evaluate("document.documentElement.hasAttribute('data-af-wait')") and p.locator("#hub-sports .af-now").inner_text() == "NBA"
    free.append(1)
    for route in held:
        route.continue_()
    p.wait_for_selector(ROW, timeout=20000)
    p.wait_for_function("!document.documentElement.hasAttribute('data-af-wait')")
    p.wait_for_timeout(500)
    assert p.evaluate(places) == early
    assert p.evaluate(TOP, ROW) == card <= 190
    assert p.locator(".sc-v3-tabs a:visible").all_inner_texts() == tabs and not p.locator(".af-now").count()
    assert not p.errors


def test_less_movement_means_none(app):
    p = app(h=600, reduce=True)
    move = "y => { document.querySelector('#hub-center').scrollTop = y }"
    moving = "q => { const n = document.querySelector(q); return [getComputedStyle(n).transitionDuration, n.getAnimations({subtree: true}).length] }"
    p.evaluate(move, 90)
    p.wait_for_timeout(60)
    p.evaluate(move, 260)
    p.wait_for_function("document.querySelector('.af-controls').classList.contains('af-away')")
    assert p.evaluate(moving, ".af-controls") == ["0s", 0]
    assert p.locator(".af-controls").bounding_box()["y"] + p.locator(".af-controls").bounding_box()["height"] <= 53      # there at once
    p.evaluate(move, 0)
    p.wait_for_function("!document.querySelector('.af-controls').classList.contains('af-away')")
    refine(p)
    assert p.evaluate(moving, "dialog.af-filters")[1] == 0
    p.keyboard.press("Escape")
    p.locator(ROW + " .h-player").first.click()
    p.locator(".af-cardbar").wait_for(state="visible")
    p.wait_for_timeout(400)
    p.evaluate("document.querySelector('#hub-detail').scrollTop = 260")
    p.wait_for_function("document.querySelector('.af-cardbar').classList.contains('af-named')")
    assert p.evaluate(moving, ".af-cardbar .af-name") == ["0s", 0]
    assert not p.errors


@pytest.mark.parametrize("w,h", [(402, 778), (320, 568)])
def test_generate_is_whole_above_the_bottom_bar_whatever_stands_over_it(app, w, h):
    p = app(w=w, h=h, path="/#/slips?tab=build", wait=False)
    p.wait_for_selector("#hub-build-modes .bm-b")
    p.wait_for_selector(".sb-rail #hub-generate")
    for push in (0, 60, 400):                                                 # a sync line, a note, a long note above the ways to build
        p.evaluate("n => { document.querySelector('#hub-build-modes').style.marginTop = n + 'px'; }", push)
        still(p)
        b, bar = p.locator("#hub-generate").bounding_box(), p.locator(".sc-v3-tabs").bounding_box()
        assert b["y"] >= 52 and 0 <= bar["y"] - b["y"] - b["height"] <= 16, (push, b, bar)      # whole, and resting on the bar
        assert p.evaluate("(() => { const n = document.querySelector('#hub-generate'), r = n.getBoundingClientRect(); return n.contains(document.elementFromPoint(r.left + r.width / 2, r.bottom - 4)); })()")
    assert not p.errors


def test_the_classic_page_keeps_every_control_too(app):
    p = app(path="/?view=classic", wait=False)
    p.wait_for_selector(".sc-v3-bar .af-title")
    p.wait_for_timeout(800)
    assert p.locator(".af-t").inner_text() == "Prop Grader"
    for q in ('.sc-v3-bar [data-v3="search"]', ".sc-v3-bar [data-v3-bell]"):
        assert p.locator(q).is_visible()
    tray = p.locator(".u-tray-btn:visible").first.bounding_box()
    assert round(tray["y"] + tray["height"]) == p.locator(".sc-v3-tabs").bounding_box()["y"]                # no gap over the slimmer bar
    p.locator('.sc-v3-tabs [data-v3="more"]').click()
    for row in ("help", "theme"):
        assert p.locator(f'#sc-v3-more [data-af="{row}"]').is_visible()
    assert not p.errors


def test_a_wide_window_gets_the_page_back(app):
    p = app()
    p.set_viewport_size({"width": 900, "height": 800})
    p.wait_for_function("!document.querySelector('.af-controls')")
    assert p.evaluate("""() => ({bar: document.querySelector('#hub-sports').closest('.h-toolbar').parentElement.id, pop: document.querySelector('#hub-filter-pop').parentElement.className,
        views: document.querySelector('#hub-views-pop').parentElement.className, refine: !!document.querySelector('.af-refine')})""") == {"bar": "hub-board-section", "pop": "h-pop-wrap", "views": "h-pop-wrap", "refine": False}
    # a tablet's head is the page's own two rows (cards-1223): the apps and the tools button stand in the board again
    p.wait_for_selector("#hub-board-section>.rx-book-list", state="visible")
    assert p.locator("#hub-board-section>.pg-board-tools").is_visible() and not p.evaluate("document.querySelector('#hub-board-section').hasAttribute('data-af-frame')")
    p.set_viewport_size({"width": 402, "height": 778})
    p.wait_for_selector(".af-controls")
    p.wait_for_timeout(300)
    assert p.evaluate(TOP, ROW) <= 190
    assert not p.errors


def test_the_new_cards_head_keeps_off_the_apps_own(app):
    """cards-1223 draws a two-row head in a browser. In the app those rules hid the apps and Refine, laid Filters over Views, wrote the
    order into the wrong part of the button and pulled the Apps button out of the top bar at every repaint."""
    p = app()
    assert p.evaluate("document.documentElement.dataset.pgCards") == "1" and p.locator("#hub-rows>tr.pg-card").count()
    assert p.locator("#hub-platform").is_visible() and p.locator("button.af-refine").is_visible()
    word = "document.querySelector('.pg-board-tools').innerText.trim()"
    p.evaluate("""() => { window.moved = []; new MutationObserver(l => l.forEach(m => m.removedNodes.forEach(n => { if (n.classList && n.classList.contains('rx-book-list')) moved.push(1) })))
        .observe(document.querySelector('.rx-book-list').parentNode, {childList: true}) }""")
    p.locator(".pg-board-tools").click()
    p.locator("#hub-sort").select_option("start")
    p.wait_for_function(word + " === 'Start'")
    p.wait_for_timeout(1200)
    assert p.evaluate(word) == "Start" and p.evaluate("moved.length") == 0 and p.locator(".sc-v3-bar .rx-book-list").is_visible()
    icon, text = p.evaluate("['svg', 'span'].map(q => { const r = document.querySelector('.pg-board-tools ' + q).getBoundingClientRect(); return [r.left, r.right] })")
    assert text[0] - icon[1] >= 3                                                        # the word does not touch its icon
    got = p.evaluate(OVERLAP, "#hub-board-section")
    assert got["n"] > 20 and [b for b in got["bad"] if b[0] == "overlap" and not (len(b[2]) == 1 and b[4] <= 6)] == [], got["bad"]
    p.locator(".pg-board-tools").click()
    p.locator('.sc-v3-bar [data-v3="search"]').click()
    p.locator("#hub-q").fill("a")
    p.wait_for_function("document.querySelector('#hub-chips [data-id=q]')")
    assert p.locator(".af-cancel").is_visible() and p.locator("#hub-chips").is_hidden() and p.evaluate(TOP, "#hub-rows") <= 200     # no hole over the list
    p.locator(".af-cancel").click()
    p.locator('.rx-tabs [data-rid="community"]').click()
    p.wait_for_selector(".rx-share-slip", state="visible")
    assert p.evaluate(TAP, ".rx-share-slip") == ""                                        # sharing stands where the order stands on the board
    assert not p.errors


def test_a_browser_tab_is_untouched(app, monkeypatch):
    look = """() => [".sc-v3-bar", ".h-top", "#hub-title", ".h-toolbar", "#hub-sports", "#hub-platform", ".rx-bar", "#hub-health", "#hub-rows tr[data-record]", ".sc-v3-tabs"].map(q => {
        const n = document.querySelector(q), r = n && n.getBoundingClientRect(), s = n && getComputedStyle(n); return r && [q, r.left, r.top, r.width, r.height, s.backgroundColor, s.color, s.fontSize, s.padding, s.position]; })"""
    p = app(ua=SAFARI)
    assert not p.evaluate("document.documentElement.hasAttribute('data-app-feel')")
    assert p.evaluate("document.querySelectorAll('[class*=\"af-\"], [data-af]').length") == 0
    here = p.evaluate(look)
    monkeypatch.setenv("SCOUT_APP_FEEL", "0")
    assert app(ua=SAFARI).evaluate(look) == here
    assert not p.errors


def test_every_rule_needs_the_app_mark():
    css = re.sub(r"/\*.*?\*/", "", CSS.read_text(encoding="utf-8"), flags=re.S)
    css = re.sub(r'url\("[^"]*"\)', "url()", css)
    selectors = [s.strip() for s in re.findall(r"(?:^|[{}])\s*([^{}@]+?)\s*\{", css)]
    assert len(selectors) > 100
    for group in selectors:
        depth = 0
        parts, last = [], 0
        for i, c in enumerate(group):
            depth += (c in "([") - (c in ")]")
            if c == "," and not depth:
                parts.append(group[last:i])
                last = i + 1
        for part in [*parts, group[last:]]:
            assert part.strip().startswith("html[data-app-feel]"), part
