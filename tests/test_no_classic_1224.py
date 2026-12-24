"""Owner, Dec 24 2026: "get rid of the classic board on the site we don't need it anymore" and "site and app". No link leads to it, its old
addresses open the board, the tools on the same old pages stay, and a board that cannot start offers another try instead of the old one."""
import re
import time

import pytest

import server
from tests.test_upgrade_browser import browser, context, env  # noqa: F401 (fixtures)

PHONE, DESK = {"width": 402, "height": 778}, {"width": 1440, "height": 900}


@pytest.fixture(autouse=True)
def gone(monkeypatch):
    monkeypatch.setenv("SCOUT_CLASSIC_BOARD", "0")
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "0")            # these read the old tool pages; tests/test_cs2_tools_1224_browser.py has the new ones


def _open(browser, env, size, path):
    c = context(browser, env, size)
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.goto(env.url + path)
    return c, p


@pytest.mark.parametrize("old, new", [("/?view=classic", "/#/board?sport=cs2"), ("/?view=classic#board/prizepicks", "/#/board?sport=cs2"),
                                      ("/?bv=1&side=More#board/all", "/#/board?sport=cs2"), ("/?view=classic#moneylines", "/#/tools?v3=moneylines"),
                                      ("/?view=classic#slips", "/#/slips")])
def test_an_old_address_opens_the_board(browser, env, old, new):
    c, p = _open(browser, env, PHONE, old)
    try:
        p.wait_for_selector("#u-hub:not([hidden])", timeout=30000)
        assert "view=classic" not in p.url and p.url.split("?")[0].split("#")[0] == env.url + "/" and new.split("?")[0].lstrip("/") in p.url, p.url
        assert p.locator("#blist").count() == 0 and p.locator("#u-no-board").count() == 0 and not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["402", "1440"])
def test_no_link_says_classic_board(browser, env, size):
    c, p = _open(browser, env, size, "/#/tools")
    try:
        p.wait_for_selector("#hub-tools-body .h-tool-grid", state="attached", timeout=30000)
        words = p.evaluate("[...document.querySelectorAll('a,button')].map(e => e.textContent + ' ' + (e.getAttribute('aria-label') || '')).filter(t => /classic/i.test(t))")
        assert words == [], words
        assert p.locator("#hub-tools-body a[href='/?view=classic#one']").count() == 1 and p.locator("#hub-tools-body a[href='/?view=classic#matches']").count() == 1
        if size is PHONE:
            p.locator("[data-v3=more]:visible").first.click()
            p.wait_for_timeout(400)
            assert "classic" not in p.locator("body").inner_text().lower()
    finally:
        c.close()


@pytest.mark.parametrize("tool, seen", [("one", "#one"), ("matches", "#board")])
def test_the_tools_on_the_old_page_stay_and_lead_back_to_the_board(browser, env, tool, seen):
    c, p = _open(browser, env, DESK, "/?view=classic#" + tool)
    try:
        p.wait_for_selector("#mode button[data-v=board]", state="attached", timeout=30000)
        p.wait_for_timeout(2200)
        assert p.url.endswith("/?view=classic#" + tool) or "#" + tool in p.url, p.url
        assert p.locator("#u-no-board").count() == 0
        p.evaluate("document.querySelector('#mode button[data-v=board]').click()")
        p.wait_for_selector("#u-hub:not([hidden])", timeout=30000)
        assert "view=classic" not in p.url and "#/board" in p.url, p.url
    finally:
        c.close()


def test_a_board_that_cannot_start_offers_another_try(browser, env):
    c = context(browser, env, PHONE)
    c.route("**/upgrade/hub.js*", lambda r: r.fulfill(status=200, content_type="text/javascript", body="export function mount(){throw new Error('broken')}"))
    p = c.new_page()
    try:
        p.goto(env.url + "/")
        p.wait_for_selector("#u-no-board", timeout=30000)
        assert p.locator("#u-no-board").inner_text().split("\n")[0] == "The board did not load."
        box = p.get_by_role("button", name="Try again").bounding_box()
        assert box["height"] >= 44 and p.locator("#blist").count() == 0
        c.unroute("**/upgrade/hub.js*")
        p.get_by_role("button", name="Try again").click()
        p.wait_for_selector("#u-hub:not([hidden])", timeout=30000)
        assert p.locator("#u-no-board").count() == 0
    finally:
        c.close()


UNKNOWN = ["/#/unknown", "/#scout/nothing", "/#/player/12", "/?utm=x#/settings/plan", "/lol#/made-up"]


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("path", [*UNKNOWN, "app:/#/unknown"])
def test_an_unknown_address_opens_the_board(browser, env, path, theme):
    """launch-1225 4.6: a wrong or old link leads to the board within three seconds of the page being there, never to "did not load"."""
    c = context(browser, env, PHONE)
    if path.startswith("app:"):                                           # the installed app's page
        path = path[4:]
        c.add_init_script("try{localStorage.setItem('scout-app-place','{\"at\":\"slips\",\"sport\":\"cs2\"}')}catch(e){}")      # the app's own last place is not what a wrong link opens
        c.add_init_script("Object.defineProperty(navigator, 'userAgent', {get: () => 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 PropGraderApp/1.0'})")
        c.set_extra_http_headers({"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 PropGraderApp/1.0"})
    c.add_init_script("try{localStorage.setItem('scout-theme','%s')}catch(e){};window.__cover=0;new MutationObserver(()=>{if(document.getElementById('u-no-board'))window.__cover++}).observe(document,{childList:true,subtree:true})" % theme)
    p, errors = c.new_page(), []
    p.on("pageerror", lambda e: errors.append(str(e)))
    try:
        p.goto(env.url + path)
        p.wait_for_selector("#u-hub", state="attached", timeout=30000)
        p.wait_for_selector("#u-hub:not([hidden]) #hub-board-section:not([hidden])", timeout=3000)
        p.wait_for_selector("#hub-rows>tr[data-record]", timeout=30000)
        assert "#/board" in p.url and ("sport=lol" in p.url) == path.startswith("/lol"), p.url
        p.evaluate("location.hash = '#/no-such-page'")                  # and again from a page that already stands
        p.wait_for_function("location.hash.startsWith('#/board') && !!document.querySelector('#u-hub:not([hidden]) #hub-board-section:not([hidden])')", timeout=3000)
        p.wait_for_timeout(2000)
        assert p.evaluate("window.__cover") == 0 and p.locator("#u-no-board").count() == 0 and not errors, errors
    finally:
        c.close()


def test_the_message_goes_as_soon_as_a_page_stands(browser, env):
    c, p = _open(browser, env, PHONE, "/#/board")
    try:
        p.wait_for_selector("#u-hub:not([hidden])", timeout=30000)
        p.evaluate("document.getElementById('u-hub').hidden = true; window.scoutNoBoard()")
        p.wait_for_timeout(500)
        assert p.locator("#u-no-board").count() == 1                       # nothing stands: it stays
        p.evaluate("document.getElementById('u-hub').hidden = false")
        p.wait_for_selector("#u-no-board", state="detached", timeout=1000)
    finally:
        c.close()


@pytest.mark.parametrize("slow", ["me", "hub"])
@pytest.mark.parametrize("path", ["/#/unknown", "/#unknown", "/lol#/made-up"])
def test_a_slow_start_at_an_unknown_address_never_says_it_failed(browser, env, path, slow):
    """launch-1225 4.6: the loading screen stands, as at the board's own address, then the board. Never "did not load" in between."""
    c = context(browser, env, PHONE)
    c.add_init_script("window.__cover=window.__veil=0;new MutationObserver(()=>{if(document.getElementById('u-no-board'))window.__cover++;if(document.documentElement.classList.contains('scout-boot'))window.__veil++}).observe(document,{childList:true,subtree:true})")
    if slow == "me":
        c.add_init_script("{const ask=window.fetch;window.fetch=async function(u){if(String(u&&u.url||u).includes('/api/upgrade/me'))await new Promise(r=>setTimeout(r,2500));return ask.apply(this,arguments)}}")
    else:
        def late(r):
            time.sleep(3)
            r.continue_()
        c.route("**/upgrade/hub.js*", late)
    p = c.new_page()
    try:
        p.goto(env.url + path, wait_until="commit")
        p.wait_for_selector("#u-hub:not([hidden]) #hub-board-section:not([hidden])", timeout=30000)
        p.wait_for_timeout(1800)
        assert p.evaluate("window.__cover") == 0 and p.evaluate("window.__veil") > 0 and "#/board" in p.url, p.url
    finally:
        c.close()


@pytest.mark.parametrize("path, stays, section", [("/#/unknown", "#/board", "board"), ("/#/slips", "#/slips", "studio"), ("/#/picks", "#/picks", "picks"), ("/#scout/tools", "#scout/tools", "tools")])
def test_a_real_failure_still_says_so_on_any_address(browser, env, path, stays, section):
    """... and a member's own page keeps its address, so "Try again" opens that page and not the board."""
    c = context(browser, env, PHONE)
    c.route("**/upgrade/hub.js*", lambda r: r.fulfill(status=200, content_type="text/javascript",                    # the hub is there, and dead
                                                      body="export function mount(){const h=document.createElement('div');h.id='u-hub';h.hidden=true;document.body.append(h);throw new Error('broken')}"))
    p = c.new_page()
    try:
        p.goto(env.url + path)
        p.wait_for_selector("#u-no-board", timeout=30000)
        p.wait_for_timeout(1500)
        assert p.locator("#u-no-board").inner_text().startswith("The board did not load.") and stays in p.url, p.url
        c.unroute("**/upgrade/hub.js*")
        p.get_by_role("button", name="Try again").click()
        p.wait_for_selector(f"#u-hub:not([hidden]) #hub-{section}-section:not([hidden])", timeout=30000)
        assert stays in p.url, p.url
    finally:
        c.close()


def test_every_member_page_carries_the_rule_and_the_switch_brings_the_old_board_back(monkeypatch):
    page = server.build_stamp(server.web_file("lol.html"))
    off = server.upgrade_page(page, "lol")
    assert b"data-no-classic" in off and b"},30000)" in off and off.index(b"data-no-classic") < off.index(b"classicForLink")
    assert b"data-no-classic" not in server.upgrade_page(page, "sports-results")
    monkeypatch.setenv("SCOUT_CLASSIC_BOARD", "1")
    on = server.upgrade_page(page, "lol")
    assert b"data-no-classic" not in on and b"setTimeout(window.scoutBootDone,8000)" in on
    assert re.search(rb"<script>\(function\(\)\{\nvar r=document", off)


def test_a_wrong_address_is_the_boards_before_anything_reads_it_and_only_with_the_mark(browser, monkeypatch):  # noqa: F811
    """The first script of the page, alone: which addresses it moves. Without the mark "app" it is not in the page at all."""
    page = server.build_stamp(server.web_file("index.html"))
    monkeypatch.delenv("SCOUT_LAUNCH_ON", raising=False)
    monkeypatch.delenv("SCOUT_LAUNCH_OFF", raising=False)
    on = server.upgrade_page(page, "cs2")
    assert 0 < on.index(server.LOST_HEAD) < on.index(b"scout-boot")
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "app")
    assert server.LOST_HEAD not in server.upgrade_page(page, "cs2")
    same = ["", "#/slips?tab=build", "#slips", "#/tools?v3=grader", "#/board?sport=nba", "#board/prizepicks", "#scout/studio", "#all-sports", "#/ev", "#one", "#matches", "#results", "#moneylines", "#slate/all"]
    moves = {"#/unknown": "#/board?sport=all", "#scout/nothing": "#/board?sport=all", "#/slips/abc": "#/board?sport=all", "#unknown": "#/board?sport=cs2"}
    c = browser.new_context()
    p = c.new_page()
    c.route("**/*", lambda r: r.fulfill(content_type="text/html", body=f'<!doctype html><html data-ui-v3="1" data-upgrade="cs2"><head>{server.LOST_HEAD.decode()}</head><body></body></html>'))
    try:
        for i, (old, new) in enumerate([*((h, h) for h in same), *moves.items(), ("&player=x#unknown", "#unknown"), ("&view=classic#/unknown", "#/unknown")]):
            p.goto(f"http://pg.test/?n={i}{old}")
            assert p.evaluate("location.hash") == new, old
    finally:
        c.close()


@pytest.mark.parametrize("name, old, new", [
    ("lol", "/lol?view=classic", "/#/board?sport=lol"), ("lol", "/lol?view=classic&line=a1", "/#/board?sport=lol"), ("lol", "/lol", None), ("lol", "/lol#/board?sport=lol", None),
    ("sports", "/sports?view=classic#/board", "/#/board?sport=nba"), ("sports", "/sports?view=classic#/board?lg=nfl", "/#/board?sport=nfl"), ("sports", "/sports?view=classic", "/#/board?sport=nba"),
    ("sports", "/sports?view=classic#/sheets?lg=nfl", None), ("sports", "/sports?view=classic#/compare?lg=nba", None), ("sports", "/sports?view=classic#/player/5?lg=nba&stat=points", None),
    ("sports", "/sports#/board?sport=nfl", None), ("cs2", "/?slip=abc", None), ("cs2", "/?p=ZywOo&l=27.5&t=kills", None), ("cs2", "/#/board?sport=nba", None),
    ("cs2", "/#board/prizepicks", None), ("cs2", "/#matches", None), ("cs2", "/#results", "/#/results"), ("cs2", "/?view=classic#slate", None)])
def test_which_addresses_move(browser, name, old, new):  # noqa: F811
    """The rule alone on an empty page, for the three old pages: boards move, tools, shared slips and the board's own addresses stay."""
    c = browser.new_context()
    p = c.new_page()
    empty = f'<!doctype html><html data-upgrade="{name}"><head>{server.NO_CLASSIC_HEAD.decode()}</head><body></body></html>'
    c.route("**/*", lambda r: r.fulfill(content_type="text/html", body=empty if r.request.url.split("#")[0] == "http://pg.test" + old.split("#")[0] else "<p>new</p>"))
    try:
        p.goto("http://pg.test" + old)
        p.wait_for_timeout(250)
        assert p.url == "http://pg.test" + (new or old)
    finally:
        c.close()
