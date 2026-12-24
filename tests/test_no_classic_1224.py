"""Owner, Dec 24 2026: "get rid of the classic board on the site we don't need it anymore" and "site and app". No link leads to it, its old
addresses open the board, the tools on the same old pages stay, and a board that cannot start offers another try instead of the old one."""
import re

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


def test_every_member_page_carries_the_rule_and_the_switch_brings_the_old_board_back(monkeypatch):
    page = server.build_stamp(server.web_file("lol.html"))
    off = server.upgrade_page(page, "lol")
    assert b"data-no-classic" in off and b"},30000)" in off and off.index(b"data-no-classic") < off.index(b"classicForLink")
    assert b"data-no-classic" not in server.upgrade_page(page, "sports-results")
    monkeypatch.setenv("SCOUT_CLASSIC_BOARD", "1")
    on = server.upgrade_page(page, "lol")
    assert b"data-no-classic" not in on and b"setTimeout(window.scoutBootDone,8000)" in on
    assert re.search(rb"<script>\(function\(\)\{\nvar r=document", off)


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
