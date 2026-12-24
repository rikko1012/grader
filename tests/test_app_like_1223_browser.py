"""The installed app behaves like an app (owner 2026-12-23: "make sure the app behaves like a app and not like a site"): loaded again by the phone
it stands where it was, nothing zooms, its own pages stay in it, no word about pages or browsers. SCOUT_APP_LIKE=0 = as before.
WebKit with the iPhone app's user agent, the real page over the local fixture; nothing leaves this computer."""
import re

from tests.test_app_frame_1222_browser import APP, ROW, SAFARI, app, env, webkit  # noqa: F401

SPOT = "JSON.parse(sessionStorage.getItem('scout-app-spot') || 'null')"
TOP_ROW = """() => { const l = document.querySelector('#hub-center').getBoundingClientRect().top;
  for (const r of document.querySelectorAll('#hub-rows>tr[data-record]')) { const b = r.getBoundingClientRect(); if (b.height && b.bottom > l + 1) return [r.dataset.record, Math.round(b.top - l)]; } }"""


def deep(p):
    """the list is moved as a finger leaves it, and rests"""
    p.evaluate("document.querySelector('#hub-center').scrollTop = 330")
    p.wait_for_timeout(500)
    return p.evaluate(TOP_ROW)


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
    assert p.locator(ROW).first.is_visible() and not p.errors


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
    assert re.search(r"maximum-scale=1, user-scalable=no$", p.evaluate("document.querySelector('meta[name=viewport]').content"))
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
        p.route("**/api/upgrade/board**", lambda route: route.fulfill(status=401, json={"error": "sign_in"}))
        p.evaluate("""document.querySelector('#u-hub .h-refresh[data-hub="refresh"]').click()""")
        p.locator("#u-session").wait_for(state="visible")
        assert f"kept on this {word}." in p.locator("#u-session").inner_text() and ("this page" in p.locator("#u-session").inner_text()) == (word == "browser")


def test_the_switch(app, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_APP_LIKE", "0")
    p = app()
    deep(p)
    p.reload()
    p.wait_for_selector(ROW, timeout=20000)
    p.wait_for_timeout(900)
    assert p.evaluate(SPOT) is None and p.evaluate("document.querySelector('#hub-center').scrollTop") == 0
    assert "user-scalable" not in p.evaluate("document.querySelector('meta[name=viewport]').content") and not p.errors
