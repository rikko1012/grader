"""New-version notice for open tabs (owner point 6, 2026-11-30) in a real browser on the live flag set (upgrade + v3 hub, the real
Handler and the four-sport fixtures). A page served under one build sees an answer from the next: the notice shows without
interrupting typing, is remembered when dismissed, and Refresh keeps the drafts and the #route. VNOTICE_SHOTS=<folder> keeps
screenshots (desktop + phone)."""
import os
from pathlib import Path

import pytest

import server
from tests.test_upgrade_browser import browser, env, ctx, context, open_page, DESK, PHONE  # noqa: F401
from tests.test_research_hub_browser import add_first

SHOTS = Path(os.environ.get("VNOTICE_SHOTS") or "")


@pytest.fixture(autouse=True)
def live_design(monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")                              # the live default (tests/conftest.py pins it off)
NOTE = "#scout-bn:not([hidden])"


def shot(p, name):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(300)
        p.screenshot(path=str(SHOTS / f"{name}-{p.viewport_size['width']}.png"))


def hub(c, env, size=None):
    p = open_page(c, env, "/#all-sports", size)
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
    return p


def deploy(monkeypatch, build):
    """The next build answers: the same process stands in for the new one (headers and freshly served pages carry `build`)."""
    monkeypatch.setattr(server, "BUILD_ID", build)


def overlaps(p):
    """Visible controls in fixed / sticky bars that the notice covers (the notice itself excluded)."""
    return p.evaluate("""() => { const n = document.querySelector('#scout-bn').getBoundingClientRect(), out = [];
      const fixedUp = e => { for (let x = e; x && x !== document.body; x = x.parentElement) { const s = getComputedStyle(x).position;
        if (s === 'fixed' || s === 'sticky') return x.getBoundingClientRect().height < innerHeight * 0.9; } return false; };
      document.querySelectorAll('a[href],button,input,select,textarea,[role=button],[role=tab]').forEach(e => {
        if (e.closest('#scout-bn')) return; const r = e.getBoundingClientRect();
        if (!r.width || !r.height || getComputedStyle(e).visibility === 'hidden' || !fixedUp(e)) return;
        if (r.left < n.right && r.right > n.left && r.top < n.bottom && r.bottom > n.top) out.push(e.outerHTML.slice(0, 90)); });
      return out; }""")


def test_notice_on_a_new_build_keeps_typing_and_remembers_dismissal(ctx, env, monkeypatch):
    deploy(monkeypatch, "aaa111")
    p = hub(ctx, env)
    assert p.evaluate("document.querySelector('meta[name=scout-build]').content") == "aaa111"
    assert p.evaluate("window.scoutBuild.base") == "aaa111"
    p.evaluate("fetch('/api/upgrade/state').then(r => r.status)")       # same build: nothing shows
    p.wait_for_timeout(200)
    assert p.locator(NOTE).count() == 0
    q = p.locator("#hub-q")
    q.click()
    p.keyboard.type("var", delay=20)
    deploy(monkeypatch, "bbb222")
    p.evaluate("fetch('/api/upgrade/state')")                           # the page's next read of its own data
    p.wait_for_selector(NOTE)
    p.keyboard.type("go", delay=20)                                     # typing carries on in the same box
    assert q.input_value() == "vargo"
    assert p.evaluate("document.activeElement.id") == "hub-q"
    note = p.locator("#scout-bn")
    assert note.inner_text().startswith("The Grader was updated. Refresh to get the latest version.")
    assert note.get_attribute("role") == "status" and note.get_attribute("data-build") == "bbb222"
    assert not overlaps(p)
    shot(p, "vnotice-desktop")
    p.locator("#scout-bn .bn-x").click()
    assert p.locator(NOTE).count() == 0
    assert p.evaluate("localStorage.getItem('scout.build.dismissed')") == "bbb222"
    p.evaluate("fetch('/api/upgrade/state')")
    p.wait_for_timeout(250)
    assert p.locator(NOTE).count() == 0                                 # remembered for this build
    deploy(monkeypatch, "ccc333")
    p.evaluate("fetch('/api/upgrade/state')")
    p.wait_for_selector(NOTE)                                           # a newer build shows again
    assert p.locator("#scout-bn").get_attribute("data-build") == "ccc333"
    assert not p.errors


def test_refresh_keeps_the_draft_slip_fields_hooks_and_route(ctx, env, monkeypatch):
    deploy(monkeypatch, "aaa111")
    p = hub(ctx, env)
    add_first(p)
    p.wait_for_function("document.querySelector('#hub-slip-count').textContent === '1'")
    p.locator("#hub-q").fill("vargo")
    p.evaluate("location.hash = '#all-sports'")
    p.evaluate("window.scoutBuild.onBeforeRefresh(save => save('test.draft', {legs: 2, note: 'kept'}))")
    deploy(monkeypatch, "bbb222")
    p.evaluate("fetch('/api/upgrade/state')")
    p.wait_for_selector(NOTE)
    assert p.evaluate("location.hash") == "#all-sports"
    with p.expect_navigation():
        p.locator("#scout-bn .bn-go").click()
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
    assert p.evaluate("window.scoutBuild.base") == "bbb222"             # the reloaded page is the new build: no notice
    assert p.locator(NOTE).count() == 0
    assert p.evaluate("location.hash") == "#all-sports"
    p.wait_for_function("document.querySelector('#hub-q').value === 'vargo'", timeout=15000)
    p.wait_for_function("document.querySelector('#hub-slip-count').textContent === '1'", timeout=15000)
    assert p.evaluate("JSON.stringify(window.scoutBuild.takeDraft('test.draft'))") == '{"legs":2,"note":"kept"}'
    assert p.evaluate("window.scoutBuild.takeDraft('test.draft') === undefined")      # one shot
    assert p.evaluate("sessionStorage.getItem('scout.build.drafts')") is None
    assert not p.errors


def test_refresh_keeps_unsaved_form_fields_on_the_classic_page(ctx, env, monkeypatch):
    """Fields no page keeps by itself (the grading form, the board search): written by Refresh, put back after the reload, once."""
    deploy(monkeypatch, "aaa111")
    p = open_page(ctx, env, "/?view=classic#board")
    p.wait_for_selector("#boardout .brow2.crow", timeout=20000)
    p.locator("#bsearch").fill("halcyon")
    p.evaluate("document.querySelector('#player').value = 'ZywOo'; document.querySelector('#line').value = '27.5'")
    deploy(monkeypatch, "bbb222")
    p.evaluate("fetch('/auth/me')")
    p.wait_for_selector(NOTE)
    route = p.evaluate("location.hash")
    assert route.startswith("#board")
    with p.expect_navigation():
        p.locator("#scout-bn .bn-go").click()
    p.wait_for_selector("#boardout .brow2.crow", timeout=20000)
    assert p.evaluate("location.hash") == route and "view=classic" in p.url
    p.wait_for_function("document.querySelector('#bsearch').value === 'halcyon'", timeout=15000)
    assert p.evaluate("[document.querySelector('#player').value, document.querySelector('#line').value]") == ["ZywOo", "27.5"]
    p.reload()                                                          # a plain reload later never re-applies the copy
    p.wait_for_selector("#boardout .brow2.crow", timeout=20000)
    p.wait_for_timeout(400)
    assert p.evaluate("[document.querySelector('#player').value, document.querySelector('#line').value]") == ["", ""]   # (the board
    # search is the page's own: it keeps that one per visit by itself)
    assert not p.errors


def test_phone_390_reduced_motion_and_the_304_path(browser, env, monkeypatch):
    c = browser.new_context(viewport=PHONE, reduced_motion="reduce")
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.route("https://a.espncdn.com/**", lambda r: r.abort())
    c.add_cookies([{"name": server.whop_auth.COOKIE, "value": "good-the-owner", "url": env.url}])
    try:
        deploy(monkeypatch, "aaa111")
        p = hub(c, env)
        assert p.evaluate("document.documentElement.dataset.uiV3") == "1"          # the live design (v3 over the upgraded hub)
        add_first(p)                                                    # a leg on the slip: the phone's slip bar shows too
        p.wait_for_function("document.querySelector('#hub-slip-count').textContent === '1'")
        tag = p.evaluate("fetch('/scout-ui.css').then(r => r.headers.get('ETag'))")
        before = server.STATS.get("not_modified", 0)
        deploy(monkeypatch, "bbb222")
        # Playwright turns the HTTP cache off once a context routes requests, so the revalidation is sent by hand: a 304 from the
        # next build carries its id and the page reads it from the 304 itself
        assert p.evaluate("t => fetch('/scout-ui.css', {headers: {'If-None-Match': t}}).then(r => r.status)", tag) == 304
        assert server.STATS.get("not_modified", 0) > before
        p.wait_for_selector(NOTE)
        assert p.evaluate("getComputedStyle(document.querySelector('#scout-bn')).animationName") == "none"
        box = p.locator("#scout-bn").bounding_box()
        assert box["x"] >= 8 and box["x"] + box["width"] <= 390 - 8 and box["y"] + box["height"] <= 844
        assert not overlaps(p)
        assert p.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")
        shot(p, "vnotice-phone")
        assert covered_in_flow(p) == []                                 # the end of the board can still be scrolled clear of it
        assert not p.errors
    finally:
        c.close()


def test_motion_allowed_animates_once(browser, env, monkeypatch):
    c = context(browser, env)
    try:
        deploy(monkeypatch, "aaa111")
        p = hub(c, env)
        deploy(monkeypatch, "bbb222")
        p.evaluate("fetch('/api/upgrade/state')")
        p.wait_for_selector(NOTE)
        assert p.evaluate("getComputedStyle(document.querySelector('#scout-bn')).animationName") == "scout-bn-in"
    finally:
        c.close()


def test_failed_asset_after_a_deploy_shows_the_notice(ctx, env, monkeypatch):
    deploy(monkeypatch, "aaa111")
    p = hub(ctx, env)
    p.evaluate("document.head.appendChild(Object.assign(document.createElement('script'), {src: '/upgrade/missing-asset.js'}))")
    p.wait_for_timeout(500)
    assert p.locator(NOTE).count() == 0                                 # same build: a failed asset alone says nothing
    p2 = ctx.new_page()
    p2.goto(env.url + "/#all-sports")
    p2.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
    deploy(monkeypatch, "bbb222")
    p2.evaluate("document.head.appendChild(Object.assign(document.createElement('script'), {src: '/upgrade/missing-asset.js'}))")
    p2.wait_for_selector(NOTE)


@pytest.mark.parametrize("path,ready", [("/lol", "body"), ("/sports#/board", "body"), ("/?view=classic#board", "body")])
def test_every_member_page_carries_the_build(ctx, env, monkeypatch, path, ready):
    deploy(monkeypatch, "aaa111")
    p = open_page(ctx, env, path)
    p.wait_for_selector(ready)
    assert p.evaluate("document.querySelector('meta[name=scout-build]').content") == "aaa111"
    assert p.evaluate("typeof window.scoutBuild.onBeforeRefresh") == "function"
    deploy(monkeypatch, "bbb222")
    p.evaluate("fetch('/auth/me')")
    p.wait_for_selector(NOTE)
    assert not p.errors


def test_an_open_dialog_keeps_focus_and_the_notice_waits_behind_it(ctx, env, monkeypatch):
    deploy(monkeypatch, "aaa111")
    p = hub(ctx, env)
    p.evaluate("""() => { const d = document.createElement('dialog'); d.id = 'probe-dlg';
      d.innerHTML = '<label>Total <input id="probe-in" value=""></label><button id="probe-close">Close</button>';
      document.body.appendChild(d); d.showModal(); document.querySelector('#probe-in').focus(); }""")
    p.keyboard.type("12", delay=20)
    deploy(monkeypatch, "bbb222")
    p.evaluate("fetch('/api/upgrade/state')")
    p.wait_for_selector("#scout-bn:not([hidden])", state="attached")
    p.keyboard.type("5", delay=20)
    assert p.evaluate("[document.activeElement.id, document.querySelector('#probe-in').value]") == ["probe-in", "125"]
    assert p.evaluate("document.querySelector('#probe-dlg').open")     # nothing closed it, nothing asked
    p.evaluate("document.querySelector('#probe-dlg').close()")
    assert p.locator("#scout-bn").is_visible()
    assert not p.errors


def refresh_to(p, monkeypatch, build="bbb222"):
    """The next build answers one of the page's reads; Refresh on the notice; the reloaded page is that build."""
    deploy(monkeypatch, build)
    p.evaluate("fetch('/auth/me')")
    p.wait_for_selector(NOTE)
    route = p.evaluate("location.hash")
    with p.expect_navigation():
        p.locator("#scout-bn .bn-go").click()
    assert p.evaluate("location.hash") == route
    return route


def test_refresh_keeps_price_check_search_and_stake(ctx, env, monkeypatch):
    from tests.test_hub_shell_browser import market_doc, mt_page
    monkeypatch.setenv("SCOUT_MARKET_TOOLS", "1")
    deploy(monkeypatch, "aaa111")
    p = mt_page(ctx, env, market_doc(), path="/#/arb")
    p.wait_for_selector("#hub-mt-stake")
    p.locator("#hub-mt-stake").fill("250")
    p.locator("#hub-mt-q").fill("zz")
    p.locator(".h-mt-more > summary").click()
    p.locator("#hub-mt-alt").click()                                    # a switch drawn from page state (aria-pressed, no field)
    assert p.locator("#hub-mt-alt").get_attribute("aria-pressed") == "true"
    refresh_to(p, monkeypatch)
    p.wait_for_selector("#hub-market-filters .h-market-filters")
    p.wait_for_function("document.querySelector('#hub-mt-q') && document.querySelector('#hub-mt-q').value === 'zz'", timeout=15000)
    p.locator("#hub-mt-q").fill("")
    p.wait_for_selector("#hub-mt-stake")
    assert p.locator("#hub-mt-stake").input_value() == "250"
    assert p.locator("#hub-mt-alt").get_attribute("aria-pressed") == "true"
    assert not p.errors


def test_refresh_keeps_ev_filters_without_writing_the_saved_view(ctx, env, monkeypatch):
    monkeypatch.setenv("SCOUT_PICKEM_EV", "1")
    deploy(monkeypatch, "aaa111")
    p = open_page(ctx, env, "/#scout/ev")
    p.wait_for_selector("#hub-ev-body #ev-entry", timeout=30000)
    p.evaluate("()=>{const s=document.getElementById('ev-min_books');s.value='1';s.dispatchEvent(new Event('change',{bubbles:true}))}")
    p.wait_for_selector("#hub-ev-body #ev-q")
    p.locator("#ev-q").fill("Coverage")
    refresh_to(p, monkeypatch)
    p.wait_for_selector("#hub-ev-body #ev-entry", timeout=30000)
    p.wait_for_function("document.querySelector('#ev-q') && document.querySelector('#ev-q').value === 'Coverage'", timeout=15000)
    assert p.evaluate("document.querySelector('#ev-min_books').value") == "1"
    assert p.evaluate("localStorage.getItem('scout-ev-view')") is None    # the member's saved view is never written by Refresh
    assert not p.errors


def test_refresh_keeps_auto_build_settings_and_my_picks_filters(ctx, env, monkeypatch):
    deploy(monkeypatch, "aaa111")
    p = open_page(ctx, env, "/#/slips?tab=build")
    p.wait_for_selector("[role=tab][data-hub=studio-tab][data-id=build][aria-selected=true]", timeout=30000)
    p.wait_for_selector("#hub-generation-slips", state="attached")                # v3 draws a segmented control over it
    set_ = "([id,v])=>{const s=document.getElementById(id);s.value=v;s.dispatchEvent(new Event('change',{bubbles:true}))}"
    p.evaluate(set_, ["hub-generation-slips", "12"])
    p.evaluate(set_, ["hub-generation-repeats", "none"])
    p.evaluate("()=>{const c=document.querySelector('#hub-generation-sports input[value=lol]');c.checked=false;c.dispatchEvent(new Event('change',{bubbles:true}))}")
    refresh_to(p, monkeypatch)
    p.wait_for_selector("[role=tab][data-hub=studio-tab][data-id=build][aria-selected=true]", timeout=30000)
    p.wait_for_function("""() => { const g = id => document.getElementById(id);
      return g('hub-generation-slips') && g('hub-generation-slips').value === '12' && g('hub-generation-repeats').value === 'none'
        && !document.querySelector('#hub-generation-sports input[value=lol]').checked; }""", timeout=15000)
    p.goto(env.url + "/#/picks")                                        # My Picks: its filters
    p.wait_for_selector("#hub-pick-status", state="attached")                    # v3 draws its own chips over it
    pick = p.evaluate("[...document.querySelector('#hub-pick-status').options].map(o => o.value).find(v => v !== 'all')")
    p.evaluate(set_, ["hub-pick-status", pick])
    refresh_to(p, monkeypatch, "ccc333")
    p.wait_for_function("v => document.querySelector('#hub-pick-status') && document.querySelector('#hub-pick-status').value === v",
                        arg=pick, timeout=15000)
    assert not p.errors


# Review 2026-11-30: at 390 px the notice sat over the board's in-flow Previous / Next once the page was scrolled to the end (no fixed
# layer to lift over, and nothing left to scroll). While it shows, every scroller under it gets the notice's height as extra bottom
# room, so whatever sits at the very end can still be scrolled clear of it.
TO_END = """() => { const all = [document.scrollingElement, ...document.querySelectorAll('*')];
  for (let k = 0; k < 3; k++) all.forEach(e => { if (e && e.scrollHeight > e.clientHeight + 1) e.scrollTop = e.scrollHeight; }); }"""


def covered_in_flow(p):
    """Controls a tap inside the notice's box would reach if the notice were not there (topmost element at each point, so a page
    behind a whole-screen layer never counts), with every scroller scrolled to its end."""
    p.evaluate(TO_END)
    p.wait_for_timeout(250)
    p.evaluate(TO_END)
    return p.evaluate("""() => { const b = document.querySelector('#scout-bn'), n = b.getBoundingClientRect(), out = new Set();
      const sel = 'a[href],button,input,select,textarea,[role=button],[role=tab]';
      b.style.visibility = 'hidden';
      try { for (let x = n.left + 2; x < n.right; x += 8) for (let y = n.top + 2; y < n.bottom; y += 6) {
        const e = document.elementFromPoint(x, y), c = e && e.closest(sel); if (c) out.add(c.outerHTML.slice(0, 90)); } }
      finally { b.style.visibility = ''; }
      return [...out]; }""")


@pytest.mark.parametrize("path,ready", [("/#all-sports", "#hub-rows tr[data-record]"), ("/lol", "body"), ("/sports#/board", "body"),
                                        ("/?view=classic#board", "#boardout .brow2.crow")])
def test_phone_390_notice_leaves_the_last_controls_reachable(browser, env, monkeypatch, path, ready):
    c = context(browser, env, PHONE)
    try:
        deploy(monkeypatch, "aaa111")
        p = open_page(c, env, path)
        p.wait_for_selector(ready, timeout=30000)
        p.wait_for_timeout(600)
        deploy(monkeypatch, "bbb222")
        p.evaluate("fetch('/api/upgrade/state')")
        p.wait_for_selector(NOTE)
        assert covered_in_flow(p) == []
        assert not overlaps(p)
        assert p.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")
        shot(p, "vnotice-phone-end-" + (path.strip("/#?").split("#")[0].split("=")[-1] or "hub"))
        p.locator("#scout-bn .bn-x").click()                            # dismissed: the extra room goes again
        assert p.evaluate("document.querySelectorAll('[data-scout-bn-room]').length") == 0
        assert not p.errors
    finally:
        c.close()


CLEAR_OF_FIXED = """() => { const n = document.querySelector('#scout-bn').getBoundingClientRect(), out = [];
  document.querySelectorAll('a[href],button,[role=button]').forEach(e => {
    if (e.closest('#scout-bn')) return; const r = e.getBoundingClientRect();
    if (!r.width || !r.height || getComputedStyle(e).visibility === 'hidden' || getComputedStyle(e).position !== 'fixed') return;
    if (r.left < n.right && r.right > n.left && r.top < n.bottom + 8 && r.bottom > n.top) out.push([e.id || e.className, r.top, n.bottom]); });
  return out; }"""


# CI 2026-11-30 (ubuntu, 390 px classic page): the notice was placed while Back to top was still hidden (it shows after 600 px of
# scroll), so at the end of the board the button sat flush under the notice's bottom edge and a tap there reached it. Windows
# passed only because its row fell 0 px clear of the hit points. Checked here for any font: the button shows after the scroll, the
# notice is placed again and keeps the same 8 px gap it keeps from the bars - also with the button made taller than on any host.
@pytest.mark.parametrize("taller", [0, 24])
def test_phone_390_notice_clears_back_to_top_after_scrolling(browser, env, monkeypatch, taller):
    c = context(browser, env, PHONE)
    try:
        deploy(monkeypatch, "aaa111")
        p = open_page(c, env, "/?view=classic#board")
        p.wait_for_selector("#boardout .brow2.crow", timeout=30000)
        if taller:
            p.add_style_tag(content=f"#scout-top{{padding-top:{taller}px!important}}")
        p.wait_for_timeout(600)
        deploy(monkeypatch, "bbb222")
        p.evaluate("fetch('/api/upgrade/state')")
        p.wait_for_selector(NOTE)
        assert p.evaluate("document.querySelector('#scout-top').hidden")             # placed before Back to top shows
        assert covered_in_flow(p) == []
        assert p.evaluate("!document.querySelector('#scout-top').hidden")            # it shows at the end of the board
        assert p.evaluate(CLEAR_OF_FIXED) == []
        p.evaluate("window.scrollTo(0, 0)")                                          # back up: the button hides, the notice drops back
        p.wait_for_function("document.querySelector('#scout-top').hidden")
        p.wait_for_timeout(400)
        assert p.evaluate(CLEAR_OF_FIXED) == []
        assert not p.errors
    finally:
        c.close()


# Review 2026-11-30: a phone's larger text setting makes the notice taller (112 px at 320 x 640 with 15 px text, 148 px at 390 x 844
# with 21 px), and the point rows place() used to probe fell either side of the 46 px Slip tray, so the notice sat over the tray as
# soon as it showed, and over the tray and Back to top at the end of the board. Fixed controls are now found by their boxes, whatever
# the notice's height; the default text size is checked here too, with the entrance animation running (a box measured mid-animation
# is drawn 8 px low and sat flush on the tray).
@pytest.mark.parametrize("size,font", [((320, 640), None), ((320, 640), 15), ((320, 640), 17), ((320, 640), 21),
                                       ((390, 844), None), ((390, 844), 21)])
def test_phone_taller_notice_clears_the_slip_tray_and_back_to_top(browser, env, monkeypatch, size, font):
    c = context(browser, env, {"width": size[0], "height": size[1]})
    try:
        deploy(monkeypatch, "aaa111")
        p = open_page(c, env, "/?view=classic#board")
        p.wait_for_selector("#boardout .brow2.crow", timeout=30000)
        if font:
            p.add_style_tag(content=f"#scout-bn p{{font-size:{font}px;line-height:1.5}}")
        p.wait_for_timeout(600)
        assert p.evaluate("!document.querySelector('#u-tray-btn').hidden")        # the Slip tray floats at the bottom
        deploy(monkeypatch, "bbb222")
        p.evaluate("fetch('/api/upgrade/state')")
        p.wait_for_selector(NOTE)
        p.wait_for_timeout(400)                                                    # the entrance animation has ended
        if font:
            assert p.evaluate("document.querySelector('#scout-bn').getBoundingClientRect().height") > 90
        assert overlaps(p) == [] and p.evaluate(CLEAR_OF_FIXED) == []              # as soon as it shows
        assert covered_in_flow(p) == []
        assert p.evaluate("!document.querySelector('#scout-top').hidden")
        p.wait_for_timeout(400)
        assert overlaps(p) == [] and p.evaluate(CLEAR_OF_FIXED) == []              # at the end of the board, Back to top showing
        assert not p.errors
    finally:
        c.close()


# Review 2026-11-30 (also on main before this branch): on phones and tablets the floating Slip tray button (z-index 96) sat over the
# classic page's Back to top (z-index 35) and took every tap on it. Back to top now sits above the tray wherever the tray floats.
@pytest.mark.parametrize("v3", ["1", "0"])
@pytest.mark.parametrize("w,h", [(320, 640), (390, 844), (700, 900), (900, 900), (1440, 900)])
def test_back_to_top_can_be_tapped_with_the_slip_tray_showing(browser, env, monkeypatch, v3, w, h):
    monkeypatch.setenv("SCOUT_UI_V3", v3)
    c = context(browser, env, {"width": w, "height": h})
    try:
        p = open_page(c, env, "/?view=classic#board")
        p.wait_for_selector("#boardout .brow2.crow", timeout=30000)
        p.wait_for_timeout(600)
        assert p.evaluate("!document.querySelector('#u-tray-btn').hidden")
        p.evaluate("window.scrollTo(0, document.scrollingElement.scrollHeight)")
        p.wait_for_function("!document.querySelector('#scout-top').hidden")
        p.wait_for_timeout(200)
        assert p.evaluate("""() => { const a = document.querySelector('#u-tray-btn').getBoundingClientRect(),
          b = document.querySelector('#scout-top').getBoundingClientRect();
          return !(a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top); }""")
        p.locator("#scout-top").click(timeout=5000)                    # fails by itself if anything takes the tap
        p.wait_for_function("window.scrollY === 0", timeout=5000)
        assert not p.errors
    finally:
        c.close()


def probe_says(p, build):
    """Only the notice script's one check (/scout-ui.css) answers as the next build: every other read stays on the page's build, so
    the notice can only come from the failed-module path."""
    def handle(route):
        r = route.fetch()
        route.fulfill(response=r, headers={**r.headers, "x-scout-build": build})
    p.route("**/scout-ui.css*", handle)


def test_failed_lazy_module_after_a_deploy_shows_the_notice(ctx, env, monkeypatch):
    """A rejected import() fires no 'error' event (review 2026-11-30): an uncaught one is seen by its message and checked once."""
    deploy(monkeypatch, "aaa111")
    p = hub(ctx, env)
    probe_says(p, "bbb222")
    p.evaluate("import('/upgrade/missing-module.js').catch(() => {})")      # caught by the page itself: nothing to say
    p.wait_for_timeout(400)
    assert p.locator(NOTE).count() == 0
    p.evaluate("setTimeout(() => import('/upgrade/missing-module.js'), 0)")    # nobody catches it
    p.wait_for_selector(NOTE, timeout=5000)
    assert p.locator("#scout-bn").get_attribute("data-build") == "bbb222"


def test_ev_module_gone_after_a_deploy_shows_the_notice(ctx, env, monkeypatch):
    """The EV view's own catch tells the notice script, so a missing module after a deploy shows the notice, not just a dead section."""
    monkeypatch.setenv("SCOUT_PICKEM_EV", "1")
    deploy(monkeypatch, "aaa111")
    p = hub(ctx, env)
    probe_says(p, "bbb222")
    p.route("**/upgrade/ev.js*", lambda r: r.fulfill(status=404, body="gone"))
    p.evaluate("location.hash = '#scout/ev'")
    p.wait_for_selector("#hub-ev-body .h-mt-state", timeout=20000)
    p.wait_for_selector(NOTE, timeout=5000)
    assert p.locator("#scout-bn").get_attribute("data-build") == "bbb222"


@pytest.fixture
def keeping(browser, env):
    """A phone whose browser keeps what it may keep (Playwright turns that off as soon as a context routes requests); no name but ours resolves."""
    from tests.test_app_frame_1222_browser import SAFARI
    b = browser.browser_type.launch(args=["--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"])
    c = b.new_context(viewport={"width": 402, "height": 700}, has_touch=True, is_mobile=True, user_agent=SAFARI)
    c.add_cookies([{"name": server.whop_auth.COOKIE, "value": "good-the-owner", "url": env.url}])
    yield c
    b.close()


ART = "fetch('/v3/art/dust2.svg').then(r => r.headers.get('X-Scout-Build'))"


def test_refresh_ends_the_notice_although_the_phone_kept_older_files(keeping, env, monkeypatch):
    """Owner, Dec 24: "This refresh button never works". Art kept for a week still carries the old stamp after the reload."""
    deploy(monkeypatch, "aaa111")
    p = keeping.new_page()
    p.goto(env.url + "/#/board?sport=cs2")
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
    assert p.evaluate(ART) == "aaa111"
    deploy(monkeypatch, "bbb222")
    p.evaluate("fetch('/api/upgrade/state', {cache: 'no-store'})")
    p.wait_for_selector(NOTE)
    with p.expect_navigation():
        p.locator("#scout-bn .bn-go").tap()
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
    assert p.evaluate("window.scoutBuild.base") == "bbb222"
    assert p.evaluate(ART) == "aaa111"                                 # the kept copy, as on the owner's phone
    p.wait_for_timeout(900)
    assert p.locator(NOTE).count() == 0
    deploy(monkeypatch, "ccc333")                                       # a real new version still says so
    p.evaluate("fetch('/api/upgrade/state', {cache: 'no-store'})")
    p.wait_for_selector(NOTE)
    assert p.locator("#scout-bn").get_attribute("data-build") == "ccc333"


def test_a_tap_during_a_restart_waits_for_the_site(ctx, env, monkeypatch):
    deploy(monkeypatch, "aaa111")
    p = hub(ctx, env)
    deploy(monkeypatch, "bbb222")
    p.evaluate("fetch('/api/upgrade/state')")
    p.wait_for_selector(NOTE)
    down = []

    def page(route):
        if route.request.resource_type == "fetch" and len(down) < 2:
            down.append(1)
            return route.fulfill(status=502, body="Bad Gateway")
        route.fallback()
    p.route(lambda u: u.split("#")[0].rstrip("/") == env.url.rstrip("/"), page)
    with p.expect_navigation(timeout=15000):
        p.locator("#scout-bn .bn-go").click()
        assert p.locator("#scout-bn .bn-go").text_content() == "Refreshing…"
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
    assert len(down) == 2 and p.evaluate("window.scoutBuild.base") == "bbb222"
