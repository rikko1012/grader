"""The installed app behaves like an app (owner 2026-12-23: "make sure the app behaves like a app and not like a site"): loaded again by the phone
it stands where it was, nothing zooms, its own pages stay in it, no word about pages or browsers. SCOUT_APP_LIKE=0 = as before.
WebKit with the iPhone app's user agent, the real page over the local fixture; nothing leaves this computer."""
import re

import pytest

from tests.test_app_frame_1222_browser import APP, ROW, SAFARI, app, env, webkit  # noqa: F401
from tests.workspace_other_fixture import big_nba_board

SPOT = "JSON.parse(sessionStorage.getItem('scout-app-spot') || 'null')"
TOP_ROW = """() => { const l = document.querySelector('#hub-center').getBoundingClientRect().top;
  for (const r of document.querySelectorAll('#hub-rows>tr[data-record]')) { const b = r.getBoundingClientRect(); if (b.height && b.bottom > l + 1) return [r.dataset.record, Math.round(b.top - l)]; } }"""


def deep(p):
    """the list is moved as a finger leaves it, and rests"""
    p.evaluate("document.querySelector('#hub-center').scrollTop = 330")
    p.wait_for_timeout(500)
    return p.evaluate(TOP_ROW)


def test_only_outgoing_board_reads_stop_during_reload(app):  # noqa: F811
    # A cancelled settings read can start a chain of new reads before
    # WebKit sends pagehide. Exercise the interval without racing a server.
    seen = []

    def setup(p):
        def serve(route):
            seen.append((route.request.method, route.request.url.split("probe=")[-1]))
            route.fulfill(status=200, content_type="application/json", body="{}")
        p.route("**/*?probe=*", serve)

    p = app(path="/#/board?sport=nba", setup=setup)
    calls = p.evaluate("""async () => {
      const probe = (name, options, path='/api/upgrade/state') =>
        fetch(path+'?probe='+name, options).then(r => r.status, e => e.name);
      dispatchEvent(new Event('beforeunload', {cancelable:true}));
      const tests = [
        probe('retry'),
        probe('face', {}, location.origin+'/img/index/cs2.json'),
        probe('draft', {method:'POST', body:'{}', keepalive:true}),
        probe('ordinary', {method:'POST', body:'{}'}),
        probe('outside', {}, '/site.webmanifest')
      ];
      dispatchEvent(new PageTransitionEvent('pagehide', {persisted:true}));
      tests.push(probe('old'));
      dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}));
      tests.push(probe('returned'));
      return await Promise.all(tests);
    }""")
    assert calls == ["AbortError", "AbortError", 200, 200, 200, "AbortError", 200]
    assert sorted(seen) == [("GET", "outside"), ("GET", "returned"), ("POST", "draft"), ("POST", "ordinary")]
    # Navigating away can be cancelled without ever firing pagehide or pageshow.
    p.evaluate("dispatchEvent(new Event('beforeunload', {cancelable:true}))")
    p.wait_for_timeout(650)
    assert p.evaluate("fetch('/api/upgrade/state?probe=stayed').then(r=>r.status)") == 200
    assert not p.errors


def test_loaded_again_by_the_phone_the_list_stands_where_it_was(app):  # noqa: F811
    p = app(path="/#/board?sport=nba")
    row = deep(p)
    p.reload()                                                               # Member.swift webViewWebContentProcessDidTerminate
    p.wait_for_selector(ROW, timeout=20000)
    p.wait_for_function("document.querySelector('#hub-center').scrollTop > 100")
    p.wait_for_timeout(700)
    now = p.evaluate(TOP_ROW)
    assert now[0] == row[0] and abs(now[1] - row[1]) <= 2 and not p.errors


def test_loaded_again_with_a_card_open_the_card_is_open(app):  # noqa: F811
    p = app(path="/#/board?sport=nba")
    p.locator(ROW + " .h-player").nth(1).click()
    p.wait_for_selector("#hub-detail > .v3p-tabs3")
    was = p.evaluate("document.querySelector('#hub-detail').dataset.id")
    p.reload()
    p.wait_for_selector("#hub-detail > .v3p-tabs3", timeout=20000)
    assert p.evaluate("document.querySelector('#hub-detail').dataset.id") == was
    p.go_back()                                                              # and Back closes it, as before
    p.wait_for_function("document.querySelector('#hub-card').hidden")
    assert p.locator(ROW).first.is_visible() and not [e for e in p.errors if "/api/upgrade/live?" not in e]      # WebKit names a question that the reload cut off


def test_a_new_opening_starts_at_the_top_and_a_changed_address_is_left_alone(app, env):  # noqa: F811
    p = app(path="/#/board?sport=nba")
    deep(p)
    p.goto("about:blank")
    p.goto(env.url + "/#/board?sport=nba")                                # opened again, not loaded again
    p.wait_for_selector(ROW, timeout=20000)
    p.wait_for_timeout(900)
    assert p.evaluate("document.querySelector('#hub-center').scrollTop") == 0 and not p.errors


def test_another_page_keeps_its_place_too(app):  # noqa: F811
    p = app(path="/#/slips?tab=build", wait=False)
    p.wait_for_selector("#hub-build-modes .bm-b", timeout=20000)
    p.wait_for_timeout(600)
    p.evaluate("document.querySelector('#hub-center').scrollTop = 400")
    p.wait_for_timeout(200)
    p.reload()
    p.wait_for_selector("#hub-build-modes .bm-b", timeout=20000)
    p.wait_for_function("Math.abs(document.querySelector('#hub-center').scrollTop - 400) < 3")
    assert not p.errors


def test_nothing_zooms(app):  # noqa: F811
    p = app()
    assert re.search(r"initial-scale=0\.75, minimum-scale=0\.75, maximum-scale=0\.75, user-scalable=no$", p.evaluate("document.querySelector('meta[name=viewport]').content"))
    assert p.evaluate("getComputedStyle(document.querySelector('#hub-center')).touchAction") == "pan-y"
    assert p.evaluate("(() => { const e = new Event('gesturestart', {bubbles: true, cancelable: true}); document.body.dispatchEvent(e); return e.defaultPrevented; })()")
    site = app(ua=SAFARI)                                                    # a browser keeps its own zoom
    assert "user-scalable" not in site.evaluate("document.querySelector('meta[name=viewport]').content")


def test_our_own_pages_are_a_sheet_over_the_board_and_no_page_is_loaded(app):  # noqa: F811
    p = app(path="/#/board?sport=nba")
    loads = []
    p.on("request", lambda r: loads.append(r.url) if r.resource_type == "document" and r.frame == p.main_frame else None)
    p.evaluate("document.querySelector('#hub-center').scrollTop = 300")
    p.wait_for_timeout(300)
    for href, name, back in (("/terms", "Terms of Service", False), ("/privacy", "Privacy Policy", True)):
        p.locator('.sc-v3-tabs [data-v3="more"]').tap()
        p.locator(f'#sc-v3-more a[href="{href}"]').tap()
        p.wait_for_selector(".al-page iframe.is-in")
        assert p.locator("#al-title").inner_text() == name and p.locator("#sc-v3-more").is_hidden()
        inside = p.frame_locator(".al-page iframe")
        assert inside.locator("main > header").is_hidden() and inside.locator("main h2").first.is_visible()      # no "Sign in" of a website
        if back:
            p.go_back()                                                      # the edge swipe
        else:
            p.locator('.al-page [data-rx="close"]').tap()
        p.wait_for_function("!document.querySelector('dialog[open]')")
        p.wait_for_timeout(300)
        assert p.evaluate("[location.pathname, document.querySelector('#hub-center').scrollTop]") == ["/", 300]
    # links in it: another page of ours stays in the sheet, "Open Prop Grader" goes back to the app, anything else is opened outside
    p.locator('.sc-v3-tabs [data-v3="more"]').tap()
    p.locator('#sc-v3-more a[href="/terms"]').tap()
    inside = p.frame_locator(".al-page iframe")
    inside.locator('footer a[href="/privacy"]').click()
    p.wait_for_function("document.querySelector('#al-title').textContent === 'Privacy Policy'")
    assert inside.locator("body").evaluate("""b => { const a = b.ownerDocument.querySelector('a[href^="tel:"]'); a.addEventListener('click', e => e.preventDefault()); a.click(); return a.target; }""") == "_blank"
    inside.locator("body").evaluate("""b => { const a = b.ownerDocument.createElement('a'); a.href = '/'; b.append(a); a.click(); }""")
    p.wait_for_function("!document.querySelector('dialog[open]')")
    assert loads == [] and not p.errors


def test_a_sheet_that_does_not_load_says_so(app):  # noqa: F811
    p = app()
    p.route("**/terms", lambda route: route.abort())
    p.locator('.sc-v3-tabs [data-v3="more"]').tap()
    p.locator('#sc-v3-more a[href="/terms"]').tap()
    p.locator('.al-page [data-al="again"]').wait_for(state="visible", timeout=18000)
    p.unroute("**/terms")
    p.locator('.al-page [data-al="again"]').tap()
    p.wait_for_selector(".al-page iframe.is-in")


def test_a_page_that_may_not_stand_in_a_frame_is_a_page_as_before(app, monkeypatch):  # noqa: F811
    p = app()                                                                # (the policy also stops Playwright's own waiting, so it comes after)
    monkeypatch.setenv("SCOUT_CSP", "yes")
    monkeypatch.setenv("SCOUT_FRAME_ANCESTORS", "https://whop.com")
    p.locator('.sc-v3-tabs [data-v3="more"]').tap()
    p.locator('#sc-v3-more a[href="/terms"]').tap()
    p.wait_for_url("**/terms")
    assert p.locator("h1").inner_text() == "Terms of Service"


def test_a_link_of_ours_never_asks_for_a_browser(app):  # noqa: F811
    p = app()
    go = """href => { const a = document.createElement('a'); a.href = href; a.target = '_blank'; a.textContent = 'x'; document.body.append(a);
      a.addEventListener('click', e => e.preventDefault()); a.click(); const t = a.target; a.remove(); return t; }"""
    assert p.evaluate(go, "/lol") == "" and p.evaluate(go, "https://example.com/") == "_blank"


def test_props_stands_where_it_was_after_community(app):  # noqa: F811
    p = app(path="/#/board?sport=nba")
    row = deep(p)
    for view in ("community", "board"):
        p.locator(f'.rx-tabs [data-rid="{view}"]').evaluate("n => n.click()")       # (the head has scrolled away: pressed as by VoiceOver)
        p.wait_for_function(f"document.querySelector('#hub-board-section').dataset.rxMode === '{view}'")
        p.wait_for_timeout(500)
    now = p.evaluate(TOP_ROW)
    assert now[0] == row[0] and abs(now[1] - row[1]) <= 2 and not p.errors


def test_the_ended_sign_in_speaks_of_the_phone_not_of_a_browser(app):  # noqa: F811
    for ua, word in ((APP, "phone"), (SAFARI, "browser")):
        p = app(ua=ua)
        p.route("**/auth/me", lambda route: route.fulfill(json={"required": True, "signed_in": False, "member": None}))
        p.route(re.compile(r"/api/upgrade/(board|live)"), lambda route: route.fulfill(status=401, json={"error": "sign_in"}))
        p.evaluate("""document.querySelector('#u-hub .h-refresh[data-hub="refresh"]').click()""")
        p.locator("#u-session").wait_for(state="visible")
        assert f"kept on this {word}." in p.locator("#u-session").inner_text() and ("this page" in p.locator("#u-session").inner_text()) == (word == "browser")


TAB = "document.querySelector('#hub-studio-section .h-studio-tabs [aria-selected=\"true\"]').dataset.id"
Y = "Math.round(document.querySelector('#hub-center').scrollTop)"


def slips(p):
    p.locator('.sc-v3-tabs [data-v3-nav="slips"]').tap()
    p.wait_for_selector("#hub-studio-section", state="visible")
    p.wait_for_timeout(500)


def board(p):
    p.locator('.sc-v3-tabs [data-v3-nav="board"]').tap()
    p.wait_for_selector(ROW, state="visible")
    p.wait_for_timeout(300)


def on_auto_build(p):
    slips(p)
    p.locator('.h-studio-tabs [data-id="build"]').tap()
    p.wait_for_selector("#hub-build-modes .bm-b", state="visible")
    p.evaluate("document.querySelector('#hub-center').scrollTop = 400")
    p.wait_for_timeout(300)


def test_slips_stands_where_it_was_after_a_look_at_the_board(app):  # noqa: F811
    p = app(path="/#/board?sport=nba")
    on_auto_build(p)
    board(p)
    slips(p)
    assert p.evaluate(TAB) == "build" and abs(p.evaluate(Y) - 400) < 3
    # a pick added on the board is what the member comes to see: My slip, from its top
    board(p)
    p.locator("#hub-rows .h-add").first.tap()
    p.wait_for_function("document.querySelector('#hub-slip-count').textContent === '1'")
    slips(p)
    assert p.evaluate(TAB) == "slip" and p.evaluate(Y) == 0
    # and Auto-build still stands where it was left; seen once, the pick opens My slip no second time
    p.locator('.h-studio-tabs [data-id="build"]').tap()
    p.wait_for_function(f"Math.abs({Y} - 400) < 3")
    board(p)
    slips(p)
    assert p.evaluate(TAB) == "build" and abs(p.evaluate(Y) - 400) < 3 and not p.errors


def test_slips_loaded_again_is_on_its_tab(app):  # noqa: F811
    p = app(path="/#/board?sport=nba")
    on_auto_build(p)
    p.reload()
    p.wait_for_selector("#hub-build-modes .bm-b", state="visible", timeout=20000)
    p.wait_for_function(f"Math.abs({Y} - 400) < 3")
    assert p.evaluate(TAB) == "build" and not p.errors


def test_what_was_typed_on_another_page_is_back(app):  # noqa: F811
    p = app(path="/#/ev", wait=False)
    p.wait_for_selector("#ev-q", state="attached", timeout=20000)
    p.evaluate("document.querySelectorAll('#hub-ev-section details').forEach(d => d.open = true)")      # the search sits in "Search and filters"
    p.locator("#ev-q").fill("Karl")
    p.wait_for_timeout(300)
    p.reload()
    p.wait_for_function("(document.querySelector('#ev-q') || {}).value === 'Karl'", timeout=20000)
    assert "Karl" in p.locator("#hub-ev-body .ev-chips").inner_text()        # and it is said in the open that the list is searched
    assert not p.errors


SHOWN = "document.querySelector('#hub-pagination span').textContent"


def second_page(p):
    first = p.evaluate(SHOWN)
    p.locator('#hub-pagination [data-id="1"]').evaluate("n => n.click()")
    p.wait_for_function(f"was => {SHOWN} !== was", arg=first)
    p.evaluate("document.querySelector('#hub-center').scrollTop = 900")
    p.wait_for_timeout(500)
    return p.evaluate(SHOWN), p.evaluate(TOP_ROW)


def test_board_loaded_before_iphone_controls_still_recovers_page_two(app, env):  # noqa: F811
    # A cached board can finish before the phone script. Hold only that section of
    # the actual bundle so the board always mounts first, even on fast machines.
    env.sports.boards["nba"] = big_nba_board(120)

    def setup(p):
        def delay(route):
            response = route.fetch()
            script = response.text()
            start = script.index("/* ---- web/v3/app-like.js */")
            end = script.index("/* ---- web/v3/app-live.js */", start)
            route.fulfill(response=response, body=script[:start] + "window.finishPlace = () => {\n" + script[start:end] + "\n};\n" + script[end:])
        p.route("**/v3/member.js*", delay, times=1)

    p = app(path="/#/board?sport=nba", setup=setup)
    assert p.evaluate("!window.AppPlace && typeof window.finishPlace === 'function'")
    p.evaluate("window.finishPlace()")
    assert p.evaluate("typeof AppPlace.page === 'function' && typeof AppPlace.go === 'function'")
    shown, row = second_page(p)
    assert p.evaluate("AppPlace.page()") == 1
    p.reload()
    p.wait_for_function(f"was => document.querySelector('#hub-pagination span') && {SHOWN} === was", arg=shown, timeout=20000)
    p.wait_for_function("document.querySelector('#hub-center').scrollTop > 100")
    p.wait_for_timeout(500)
    now = p.evaluate(TOP_ROW)
    assert now[0] == row[0] and abs(now[1] - row[1]) <= 2 and not p.errors


def test_loaded_again_on_the_second_page_it_is_the_second_page(app, env):  # noqa: F811
    env.sports.boards["nba"] = big_nba_board(120)
    p = app(path="/#/board?sport=nba")
    shown, row = second_page(p)
    p.reload()
    p.wait_for_function(f"was => document.querySelector('#hub-pagination span') && {SHOWN} === was", arg=shown, timeout=20000)
    p.wait_for_timeout(700)
    now = p.evaluate(TOP_ROW)
    assert now[0] == row[0] and abs(now[1] - row[1]) <= 2
    # a card opened there is open again
    p.evaluate("id => document.querySelector(`#hub-rows>tr[data-record=\"${CSS.escape(id)}\"] .h-player`).click()", row[0])
    p.wait_for_selector("#hub-detail > .v3p-tabs3")
    was = p.evaluate("document.querySelector('#hub-detail').dataset.id")
    p.reload()
    p.wait_for_selector("#hub-detail > .v3p-tabs3", timeout=20000)
    assert p.evaluate("document.querySelector('#hub-detail').dataset.id") == was and p.evaluate(SHOWN) == shown and not p.errors


def test_a_row_that_is_gone_is_not_replaced_by_a_strangers(app, env):  # noqa: F811
    env.sports.boards["nba"] = big_nba_board(120)
    p = app(path="/#/board?sport=nba")
    second_page(p)
    p.add_init_script("""try { const s = JSON.parse(sessionStorage.getItem('scout-app-spot')); if (s && s.row) { s.row[0] = 'nba|gone|1'; sessionStorage.setItem('scout-app-spot', JSON.stringify(s)); } } catch (e) {}""")
    p.reload()
    p.wait_for_selector(ROW, timeout=20000)
    p.wait_for_timeout(1500)
    assert p.evaluate(Y) == 0 and not p.errors


def test_a_card_that_comes_back_has_no_frame_round_the_name(app):  # noqa: F811
    p = app(path="/#/board?sport=nba")
    p.locator(ROW + " .h-player").nth(1).tap()
    p.wait_for_selector("#hub-detail > .v3p-tabs3")
    p.reload()
    p.wait_for_selector("#hub-detail > .v3p-tabs3", timeout=20000)
    p.wait_for_timeout(400)
    ring = p.evaluate("(() => { const n = document.activeElement, s = getComputedStyle(n); return [n.id, s.outlineStyle, s.outlineColor, s.outlineWidth]; })()")
    assert ring[0] == "hub-card-title" and (ring[1] == "none" or ring[2] in ("transparent", "rgba(0, 0, 0, 0)")), ring


def test_a_card_that_was_closed_stays_closed(app):  # noqa: F811
    p = app(path="/#/board?sport=nba")
    p.locator(ROW + " .h-player").nth(1).tap()
    p.wait_for_selector("#hub-detail > .v3p-tabs3")
    p.evaluate("""() => { Object.defineProperty(document, 'hidden', {configurable: true, get: () => window.away}); window.away = true; document.dispatchEvent(new Event('visibilitychange'));
      window.away = false; document.dispatchEvent(new Event('visibilitychange')); }""")
    assert p.evaluate(SPOT)["card"]
    p.go_back()
    p.wait_for_function("document.querySelector('#hub-card').hidden")
    p.wait_for_function(f"!({SPOT} || {{}}).card")                          # the phone may take the page away without a word


@pytest.mark.parametrize("close", ["back", "x"])
def test_a_link_in_a_sheet_adds_no_step_back(app, close):  # noqa: F811
    p = app(path="/#/board?sport=nba")
    slips(p)
    p.locator('.sc-v3-tabs [data-v3-nav="picks"]').tap()
    p.wait_for_selector("#hub-picks-section", state="visible")
    p.locator('.sc-v3-tabs [data-v3="more"]').tap()
    p.locator('#sc-v3-more a[href="/terms"]').tap()
    p.wait_for_selector(".al-page iframe.is-in")
    p.wait_for_timeout(400)
    n = p.evaluate("history.length")
    for href, name in (("/privacy", "Privacy Policy"), ("/contact", "Contact")):
        p.frame_locator(".al-page iframe").locator(f'footer a[href="{href}"]').click()
        p.wait_for_function("name => document.querySelector('#al-title').textContent === name", arg=name)
    p.wait_for_timeout(300)
    assert p.evaluate("history.length") == n
    if close == "back":
        p.go_back()
    else:
        p.locator('.al-page [data-rx="close"]').tap()
    p.wait_for_function("!document.querySelector('dialog[open]')")
    p.wait_for_timeout(500)
    assert p.evaluate("location.hash") == "#/picks"
    p.go_back()                                                              # one press, one place
    p.wait_for_selector("#hub-studio-section", state="visible")
    assert p.evaluate("location.hash") == "#/slips" and not p.errors


def test_a_sheet_in_the_light_theme_is_light_all_the_way(app):  # noqa: F811
    p = app(theme="light")
    p.locator('.sc-v3-tabs [data-v3="more"]').tap()
    p.locator('#sc-v3-more a[href="/terms"]').tap()
    p.wait_for_selector(".al-page iframe.is-in")
    paper, ink = p.frame_locator(".al-page iframe").locator("main p").nth(1).evaluate("n => [getComputedStyle(n.ownerDocument.documentElement).backgroundColor, getComputedStyle(n).color]")
    light = lambda c: sum(float(x) for x in re.findall(r"[\d.]+", c)[:3])  # noqa: E731
    assert light(paper) > 690 and light(ink) < 380, (paper, ink)


def test_the_switch(app, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_APP_LIKE", "0")
    monkeypatch.setenv("SCOUT_APP_SCALE", "1")                            # the size (ui_v3.app_scale) is a switch of its own
    p = app()
    deep(p)
    p.reload()
    p.wait_for_selector(ROW, timeout=20000)
    p.wait_for_timeout(900)
    assert p.evaluate(SPOT) is None and p.evaluate("document.querySelector('#hub-center').scrollTop") == 0
    assert "user-scalable" not in p.evaluate("document.querySelector('meta[name=viewport]').content") and not p.errors
    on_auto_build(p)
    board(p)
    slips(p)
    assert p.evaluate(TAB) == "slip"
