"""The installed app's signed-in pages are the site's phone pages (owner 2026-12-23: "keep this header and style", "just don't make it look
cluttered"): the same brand bar, sport, page and market rows, Slips page, sheets, card and bottom bar, place by place. What the app has of its own is how it
moves (app-feel.*), where it opens and what it says without a connection (app-open.js, app-live.*). WebKit with the iPhone app's user agent,
the real page over the local fixture; nothing leaves this computer."""
import re
import time
from pathlib import Path

import pytest

import whop_auth
from tests.test_upgrade_browser import env, no_h_scroll, sync_api, OWNER  # noqa: F401
from tests.test_ui_v3_board_browser import PROD_FLAGS, ROW

IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
APP = IPHONE + "Mobile/15E148 PropGraderApp/1.0"
SAFARI = IPHONE + "Version/18.0 Mobile/15E148 Safari/604.1"
V3 = Path(__file__).resolve().parents[1] / "web" / "v3"
TOP = "q => Math.round(document.querySelector(q).getBoundingClientRect().top)"
# everything that is seen of the page: what it is, where it stands, its colours and letters, its words (as far as the screen's lower edge: how
# long a page is below it hangs on counts the server learns while the test runs)
LOOK = r"""() => { const out = [], w = innerWidth, h = innerHeight;
  for (const root of document.querySelectorAll('.sc-v3-bar, #u-hub, .sc-v3-tabs, dialog[open], #sc-v3-more, #sc-help')) for (const n of [root, ...root.querySelectorAll('*')]) {
    if (n.closest('svg') && n.tagName !== 'svg') continue;
    const r = n.getBoundingClientRect(), s = getComputedStyle(n);
    if (r.width < 1 || r.height < 1 || r.bottom <= 0 || r.top >= h || r.right <= 0 || r.left >= w || s.visibility === 'hidden') continue;
    const words = [...n.childNodes].filter(c => c.nodeType === 3).map(c => c.nodeValue.trim()).join(' ').replace(/\d+ ?(s|sec|min|m) ago|\d+:\d\d(:\d\d)?/g, '#')
      .replace(/\bin (\d+h) \d+m\b/g, 'in $1 #m');  // opened separately, sometimes on either side of the minute
    out.push([n.tagName.toLowerCase() + (n.id ? '#' + n.id : '') + '.' + String(n.getAttribute('class') || '').trim().split(/\s+/).filter(c => !c.startsWith('fe-')).sort().join(' '), [r.left, r.top, r.width, Math.min(r.bottom, h) - r.top].map(Math.round).join(' '), s.color, s.backgroundColor, s.fontSize, s.fontWeight, s.borderRadius, s.boxShadow, words].join(' | ')); }
  return out; }"""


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

    def create(ua=APP, w=402, h=778, setup=None, path="/#/board?sport=nba", wait=True, theme="dark"):
        ctx = webkit.new_context(user_agent=ua, viewport={"width": w, "height": h}, has_touch=True, reduced_motion="reduce")
        opened.append(ctx)
        ctx.route("https://**/*", lambda route: route.abort())
        ctx.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        p = ctx.new_page()
        p.errors = []
        p.on("pageerror", lambda exc: p.errors.append(str(exc)) if "ResizeObserver" not in str(exc) else None)
        p.set_default_timeout(9000)
        p.add_init_script("try { localStorage.setItem('scout-tour-v1', 'seen'); localStorage.setItem('scout-theme', '" + theme + "') } catch (e) {}")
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


def look(p):
    """what stands there once nothing changes any more"""
    p.evaluate("document.fonts.ready.then(() => {})")
    was = None
    for _ in range(40):
        p.wait_for_timeout(250)
        now = p.evaluate(LOOK)
        if now == was:
            return now
        was = now
    raise AssertionError("the page does not come to rest")


def same(a, b, what):
    """a: the site's phone page, b: the app's"""
    end = time.time() + 15                                      # prices, tickets and sizes come one after another, on each page in its own order
    while True:
        for p in (a, b):
            p.evaluate("() => { if (window.ScoutTickets && window.ScoutTickets.paint) window.ScoutTickets.paint(); }")      # Sportsbook picks: drawn with the hub's next event, sooner or later
        x, y = look(a), look(b)
        if x == y or time.time() > end:
            break
    assert len(x) > 25, (what, len(x))
    if x != y:                                                  # short lines: pytest cuts a long comparison in the middle
        pytest.fail("\n".join([what] + ["site " + k[:170] for k in x if k not in y][:8] + ["app  " + k[:170] for k in y if k not in x][:8]), pytrace=False)


def check_market_row(p):
    # The Markets selector and shortcuts now sit beneath Props on both surfaces.
    rail = p.locator(".rx-markets-nav:visible")
    assert rail.locator(".rx-market-rail button:visible").count() >= 2
    box = rail.bounding_box()
    assert (box["y"], box["height"]) == (146, 44)
    assert p.evaluate(TOP, ROW) == box["y"] + box["height"] + 4


def both(app, **how):
    return app(ua=SAFARI, **how), app(ua=APP, **how)


@pytest.mark.parametrize("w,h,theme", [(402, 778, "dark"), (402, 778, "light"), (320, 568, "dark"), (430, 860, "dark"), (536, 1037, "dark"), (536, 1037, "light")])
def test_the_board_is_the_sites_own(app, w, h, theme):
    site, p = both(app, w=w, h=h, theme=theme)
    assert p.evaluate("document.documentElement.hasAttribute('data-app-feel')") and not site.evaluate("document.documentElement.hasAttribute('data-app-feel')")
    if 500 <= w <= 640:
        # The app increases these two type sizes at compact scale. Reflow the
        # reference with the expected sizes so an inline Edge figure's width
        # is compared with the correct glyphs. All other geometry must match.
        for selector, browser_px, app_px in (("tr.pg-card .pc-n>small", "11px", "13px"),
                                              ("tr.pg-card .pc-n :is(b,.h-hit,.h-edge)", "13.5px", "15px")):
            for page, size in ((site, browser_px), (p, app_px)):
                sizes = page.locator(selector + ":visible").evaluate_all("nodes => nodes.map(n => getComputedStyle(n).fontSize)")
                assert set(sizes) == {size}, (selector, sizes)
            site.locator(selector).evaluate_all("(nodes, px) => nodes.forEach(n => n.style.setProperty('font-size', px, 'important'))", app_px)
    same(site, p, "board")
    # The board begins directly below the sport, page and market rows.
    assert p.locator(".sc-v3-bar .sc-brand").inner_text() == "Prop Grader" and p.locator(".sc-v3-bar button:visible").count() == 4
    assert p.locator(".sc-v3-bar").bounding_box() == {"x": 0, "y": 0, "width": w, "height": 48}
    check_market_row(p)
    # nothing of the app's own is drawn
    assert p.evaluate("""[...document.querySelectorAll('[class*="af-"],[data-af],#af-first')].filter(n => !n.matches('.af-say') && n.getClientRects().length).map(n => n.className)""") == []
    no_h_scroll(p)
    assert not p.errors and not site.errors


@pytest.mark.parametrize("path,ready", [("/#/slips", "#hub-studio-section"), ("/#/slips?tab=build", "#hub-build-modes .bm-b"), ("/#/slips?tab=tracked", "#hub-studio-section"), ("/#/ev", "#hub-ev-section"),
                                        ("/#/tools?v3=moneylines", "#v3-ml-title"), ("/#/board?v3=moves&sport=nba", ".sc-v3-edge"), ("/#/picks", "#hub-picks-section"), ("/#/record", "#hub-record-section"), ("/#/tools", "#hub-tools-body")])
def test_every_other_page_is_the_sites_own(app, path, ready):
    first = app(ua=SAFARI, path=path, wait=False)                # the server's very first answers hold a count more than all later ones, whoever asks
    first.wait_for_selector(ready, state="visible", timeout=20000)
    first.wait_for_timeout(3000)
    pages = both(app, path=path, wait=False)
    for p in pages:
        p.wait_for_selector(ready, state="visible", timeout=20000)
    if path == "/#/tools":
        # The download belongs on the website alone. Check it, then compare
        # the rest of the account page at identical vertical positions.
        site, phone = pages
        install = site.locator("#hub-tools-body .v3-getapp")
        install.wait_for(state="visible")
        assert install.count() == 1
        link = install.get_by_role("link", name="Open the App Store")
        assert link.is_visible()
        assert link.get_attribute("href") == "https://apps.apple.com/us/app/prop-grader/id6849933534"
        assert phone.locator(".v3-getapp").count() == 0
        install.evaluate("el => el.style.display = 'none'")
    same(*pages, path)
    assert not pages[1].errors


def test_sheets_the_card_and_more_are_the_sites_own(app):
    site, p = both(app)
    steps = [("views", ".rx-explore"), ("sports", ".rx-sport-list"), ("apps", ".rx-book-list"), ("filters", '.rx-actions [data-rx="filters"]')]
    for what, button in steps:
        for q in (site, p):
            q.locator(button).click()
            q.locator("dialog[open], #hub-filter-pop:not([hidden])").first.wait_for(state="visible")
            q.evaluate("document.activeElement.blur()")
        same(site, p, what)
        for q in (site, p):
            q.keyboard.press("Escape")
            q.wait_for_function("!document.querySelector('dialog[open]')")
    for q in (site, p):
        q.locator('.sc-v3-tabs [data-v3="more"]').click()
        q.locator("#sc-v3-more .sc-more__a").first.wait_for(state="visible")
        q.evaluate("document.activeElement.blur()")
    same(site, p, "more")
    for q in (site, p):
        q.evaluate("document.querySelector('.sc-v3-scrim:not([hidden])').click()")
        q.wait_for_function("document.querySelector('#sc-v3-more').hidden")
        q.locator(ROW + " .h-player").first.click()
        q.wait_for_selector("#hub-detail > .v3p-tabs3")
        q.evaluate("document.activeElement.blur()")
    same(site, p, "card")
    p.go_back()                                                  # the edge swipe of the iPhone
    p.wait_for_function("document.querySelector('#hub-card').hidden")
    check_market_row(p)
    assert not p.errors


def test_help_and_theme_stand_in_the_brand_bar(app):
    p = app()
    before = p.evaluate("document.documentElement.getAttribute('data-theme')")
    p.locator('.sc-v3-bar [data-v3="theme"]').click()
    assert p.evaluate("document.documentElement.getAttribute('data-theme')") != before
    p.locator(".sc-v3-bar [data-v3-help]").click()
    p.locator("#sc-help").wait_for(state="visible")
    assert p.locator("#sc-v3-more [data-af]").count() == 0 and not p.errors


def test_what_the_native_shell_holds_on_to_still_works(app):
    """ios/Grader/Member.swift and Board.swift press and extend these parts of the page by id and class."""
    p = app()
    with p.expect_request("**/api/upgrade/board**"):                                 # its pull to refresh
        p.evaluate("""document.querySelector('#u-hub .h-refresh[data-hub="refresh"]').click()""")
    p.wait_for_timeout(500)
    p.locator('.sc-v3-tabs [data-v3="more"]').tap()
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
    assert p.evaluate("""document.querySelector('#hub-detail > .v3p-tabs3').getBoundingClientRect().top - document.querySelector('.sc-v3-bar').getBoundingClientRect().bottom""") >= 0      # the card's tabs, with its Line Lab button, stop under the brand bar
    p.evaluate("""document.querySelector('.sc-v3-tabs [data-v3-nav="edge"]').click()""")      # a notification's way to Edge
    p.wait_for_function("document.querySelector('#hub-card').hidden && document.querySelector('#hub-board-section').hidden")
    assert not p.errors


def test_the_waiting_board_has_its_final_head(app):
    held, free = [], []
    hold = lambda page: page.route("**/api/upgrade/board**", lambda route: route.fallback() if free else held.append(route))  # noqa: E731
    p = app(setup=hold, wait=False)
    p.wait_for_selector("#sc-bd-skel .k")
    p.wait_for_timeout(300)
    places = """() => [".sc-v3-bar", ".rx-bar", '.rx-tabs [data-rid="board"]', '.rx-tabs [data-rid="community"]', '[data-rx="use-view"]', '.rx-actions [data-rx="filters"]', ".pg-board-tools", ".sc-v3-tabs"].map(q => {
        const r = document.querySelector(q).getBoundingClientRect(); return [q, Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]; })"""
    early = p.evaluate(places)
    free.append(1)
    for route in held:
        route.continue_()
    p.wait_for_selector(ROW, timeout=20000)
    p.wait_for_timeout(500)
    check_market_row(p)
    assert p.evaluate(places) == early and not p.errors


def test_the_classic_page_is_the_sites_own_too(app):
    pages = both(app, path="/?view=classic", wait=False)
    for p in pages:
        p.wait_for_selector(".sc-v3-bar .sc-brand")
        p.wait_for_timeout(800)
    bar = "[...document.querySelectorAll('.sc-v3-bar *, .sc-v3-tabs *, .u-tray-btn')].filter(n => n.getClientRects().length).map(n => { const r = n.getBoundingClientRect(); return [n.tagName, r.left, r.top, r.width, r.height].join(' ') })"
    assert pages[0].evaluate(bar) == pages[1].evaluate(bar) and not pages[1].errors


def test_a_browser_tab_is_untouched(app, monkeypatch):
    p = app(ua=SAFARI)
    assert not p.evaluate("document.documentElement.hasAttribute('data-app-feel')")
    assert p.evaluate("document.querySelectorAll('[class*=\"af-\"], [data-af]').length") == 0
    here = look(p)
    monkeypatch.setenv("SCOUT_APP_FEEL", "0")
    assert look(app(ua=SAFARI)) == here
    assert not p.errors


def _check_app_rules(css, sheet):
    # ui_v3.APP_MARK and board.js reserve data-pg-iphone for PropGraderApp/1.0.
    # app-feel.js adds data-fe-fit only on its compact viewport.
    roots = ("html[data-app-feel]",)
    if sheet == "app-feel.css":
        roots += ("html[data-pg-iphone][data-fe-fit]",)
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(r"@keyframes [\w-]+\s*\{(?:[^{}]*\{[^{}]*\})*\s*\}", "", re.sub(r'url\("[^"]*"\)', "url()", css))
    scoped, rules = [False], 0
    for header, brace in re.findall(r"([^{}]*)([{}])", css):
        if brace == "}":
            assert len(scoped) > 1
            scoped.pop()
            continue
        # Nested selectors may follow declarations. A media/container query
        # carries its parent's scope but cannot establish one by itself.
        group = header.rsplit(";", 1)[-1].strip()
        if group.startswith(("@media", "@container")):
            scoped.append(scoped[-1])
            continue
        depth, parts, last = 0, [], 0
        for i, c in enumerate(group):
            depth += (c in "([") - (c in ")]")
            if c == "," and not depth:
                parts.append(group[last:i])
                last = i + 1
        for part in [*parts, group[last:]]:
            selector = part.strip()
            assert selector.startswith(roots) or (scoped[-1] and selector.startswith("&")), part
        scoped.append(True)
        rules += 1
    assert scoped == [False]
    return rules


@pytest.mark.parametrize("sheet", ["app-feel.css", "app-like.css", "app-live.css"])
def test_every_rule_needs_the_app_mark(sheet):
    assert _check_app_rules((V3 / sheet).read_text(encoding="utf-8"), sheet) > 5


@pytest.mark.parametrize("selector", ["body", "html[data-fe-fit]", "& .card", "html[data-app-feel] .a, .b"])
def test_unscoped_rules_after_a_nested_card_are_rejected(selector):
    card = "html[data-pg-iphone][data-fe-fit] .card { @media (width < 600px) { & button { color:red } } }"
    assert _check_app_rules(card, "app-feel.css") == 2
    with pytest.raises(AssertionError):
        _check_app_rules(card + "@media (width < 600px) {" + selector + "{color:red}}", "app-feel.css")


def test_the_apps_own_header_is_gone_for_good():
    import ui_v3
    parts = [f for name in ui_v3.APP_PARTS for f in ui_v3.app_parts(name)]
    assert not list(V3.glob("app-frame.*")) and all((V3 / f).is_file() for f in parts) and ui_v3.app_feel_on()
