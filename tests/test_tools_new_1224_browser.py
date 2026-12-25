"""tools-new-1224: all six tools in one page. No link or button leads to an old page, every old address opens its new section with its parameters,
and opening one half never changes how the other looks."""
import re

import pytest

import server
from tests.test_tools_nba_browser import DESK, PHONE, PLAYER, browser, env, go, rows  # noqa: F401 (fixtures)

OLD = re.compile(r"view=classic|^/sports|^/\?(?!account=delete$)|#one$|#matches$|#slate$|#moneylines$")
SECTIONS = {"sheets": ("/#/tools?v3=sheets&lg=nba", ".vt-sheet tbody th"), "compare": ("/#/tools?v3=compare&lg=nba", ".vt-none0"), "player": (PLAYER, ".vt-id h1"),
            "grader": ("/#/tools?v3=grader", "#c2-player"), "slate": ("/#/tools?v3=slate", "#c2-text"), "matches": ("/#/tools?v3=matches", ".c2-game, .c2-note")}


@pytest.fixture(autouse=True)
def live(monkeypatch):
    monkeypatch.setenv("SCOUT_CLASSIC_BOARD", "0")


def _hrefs(p):
    return p.evaluate("[...document.querySelectorAll('a[href]')].map(a => a.getAttribute('href'))")


def _to(p, key):
    """as a member goes: a link in the page"""
    href, seen = SECTIONS[key]
    p.evaluate("h=>{const a=document.createElement('a');a.href=h;document.getElementById('u-hub').append(a);a.click();a.remove()}", href)
    p.wait_for_selector(f"#v3-tool-section :is({seen}):visible")


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["402", "1440"])
def test_no_link_or_button_leads_to_an_old_page(go, size):  # noqa: F811
    p = go("/#/tools", size)
    p.wait_for_selector("#hub-tools-body .h-tool-grid")
    p.evaluate("window.__same = 1")
    p.locator("[data-v3=more]:visible").first.click()
    p.wait_for_selector("#sc-v3-more .sc-more__a")
    more = p.locator("#sc-v3-more").inner_text()
    for word in ("Moneylines", "Sheets", "Compare props", "Single prop grader", "Slate", "Match research"):
        assert more.count(word) <= 1 and (word in more or (word == "Moneylines" and size is DESK)), (word, more)
    assert "↗" not in more and "lassic" not in more
    p.keyboard.press("Escape")
    seen = [h for h in _hrefs(p) if OLD.search(h)]
    for key in SECTIONS:
        _to(p, key)
        seen += [h for h in _hrefs(p) if OLD.search(h)]
    assert not seen and p.locator("#u-hub [data-hub=close]").count() == 0, seen
    assert p.evaluate("window.__same") == 1                                                    # one page all the way
    for word, key in (("Open moneylines", "moneylines"), ("Open grader", "grader"), ("Grade a slate", "slate"), ("Open match research", "matches"), ("NBA sheets", "sheets"), ("NBA compare", "compare")):
        assert f"v3={key}" in p.locator("#hub-tools-body a", has_text=word).get_attribute("href")


LOOK = """sel=>{const e=[...document.querySelectorAll('#v3-tool-section '+sel)].find(x=>x.offsetParent);if(!e)return null;const g=getComputedStyle(e),b=e.getBoundingClientRect();
    return [Math.round(b.x),Math.round(b.y),Math.round(b.height),g.font,g.color,g.backgroundColor,g.margin,g.padding,g.borderRadius,g.boxShadow]}"""
PARTS = {"grader": ("h1", ".c2-head p", ".c2-tabs>[aria-current]", ".c2-tabs>:not([aria-current])", "#c2-player", "select", ".c2-btn.is-main", ".c2-seg button"),
         "sheets": ("h1", ".vt-head p", ".vt-tabs>[aria-current]", ".vt-tabs>:not([aria-current])", ".vt-search input", ".vt-fbtn", ".vt-seg>[aria-current]", ".vt-table tbody th")}


def _look(p, key):
    p.evaluate("document.activeElement && document.activeElement.blur()")
    p.wait_for_timeout(300)
    return {s: p.evaluate(LOOK, s) for s in PARTS[key]}


def test_one_half_never_changes_the_other_and_both_have_one_head(go):  # noqa: F811
    a = go(SECTIONS["grader"][0])
    a.wait_for_selector("#c2-player")
    grader = _look(a, "grader")
    _to(a, "sheets")
    rows(a)
    sheets = _look(a, "sheets")
    _to(a, "grader")
    assert _look(a, "grader") == grader
    b = go(SECTIONS["sheets"][0])
    rows(b)
    assert _look(b, "sheets") == sheets
    _to(b, "grader")
    assert _look(b, "grader") == grader
    assert all(grader.values()) and all(sheets.values()), (grader, sheets)
    assert grader["h1"][:6] == sheets["h1"][:6]                                                # place, height, letters, colour
    assert grader[".c2-head p"][1:5] == sheets[".vt-head p"][1:5] and grader[".c2-tabs>[aria-current]"] == sheets[".vt-tabs>[aria-current]"]
    field, search = grader["#c2-player"], sheets[".vt-search input"]
    assert (field[2], field[3][:5], field[4:6]) == (search[2], search[3][:5], search[4:6]) and all(x[2] >= 44 for x in (grader["select"], grader[".c2-seg button"], sheets[".vt-fbtn"]))


NEW = [("cs2", "/?view=classic#one", "/#/tools?v3=grader"), ("cs2", "/#one", "/#/tools?v3=grader"), ("cs2", "/?view=classic#slate", "/#/tools?v3=slate"), ("cs2", "/#slate", "/#/tools?v3=slate"),
       ("cs2", "/?view=classic#matches", "/#/tools?v3=matches"), ("cs2", "/#matches", "/#/tools?v3=matches"), ("cs2", "/?view=classic#matches/prizepicks", "/#/tools?v3=matches&bk=prizepicks"),
       ("cs2", "/?p=ZywOo&l=27.5&t=hs&lt=goblin&sc=123", "/#/tools?v3=grader&p=ZywOo&l=27.5&t=hs&lt=goblin&sc=123"), ("cs2", "/?view=classic&p=a%26b&l=9.5#one", "/#/tools?v3=grader&p=a%26b&l=9.5"),
       ("sports", "/sports?view=classic#/sheets?lg=nfl", "/#/tools?v3=sheets&lg=nfl"), ("sports", "/sports#/sheets/underdog?lg=nba", "/#/tools?v3=sheets&sheet=underdog&lg=nba"),
       ("sports", "/sports?view=classic#/compare?lg=nba&c=x", "/#/tools?v3=compare&lg=nba&c=x"), ("sports", "/sports?view=classic#/player/5?lg=nba&stat=points", "/#/tools?v3=player&id=5&lg=nba&stat=points")]
STAY = [("cs2", "/?slip=abc#one", None), ("cs2", "/#/board?sport=nba", None), ("cs2", "/#/tools?v3=grader&p=x", None), ("cs2", "/?p=x&l=1#/board", None), ("sports", "/sports#/board?sport=nfl", None),
        ("cs2", "/?view=classic#moneylines", "/#/tools?v3=moneylines"), ("cs2", "/?view=classic", "/#/board?sport=cs2"), ("sports", "/sports?view=classic", "/#/board?sport=nba")]


def _served(address, page):
    return lambda r: r.fulfill(content_type="text/html", body=page if r.request.url.split("#")[0] == address else "<p>new</p>")


@pytest.mark.parametrize("switch", ["1", "0"])
def test_which_old_addresses_open_a_new_tool(browser, monkeypatch, switch):  # noqa: F811
    """the heads as the server puts them in, on an empty page. Off: a tool's old address stays where it was, a board's goes to the board"""
    monkeypatch.setenv("SCOUT_TOOLS_NEW", switch)
    c = browser.new_context()
    p = c.new_page()
    bad = []
    try:
        for name, old, new in NEW + STAY:
            page = server.upgrade_page(f'<html data-ui-v3="1"><head></head><body><i>{name}</i></body></html>'.encode(), name)
            heads = b"".join(x for x in (server.TOOLS_NEW_HEAD[name], server.NO_CLASSIC_HEAD) if x in page)
            assert (server.TOOLS_NEW_HEAD[name] in page) == (switch == "1") and page.find(server.TOOLS_NEW_HEAD[name]) < page.index(server.NO_CLASSIC_HEAD)
            c.unroute_all()
            c.route("**/*", _served("http://pg.test" + old.split("#")[0], f'<!doctype html><html data-ui-v3="1" data-upgrade="{name}"><head>{heads.decode()}</head><body></body></html>'))
            p.goto("about:blank")
            p.goto("http://pg.test" + old)
            p.wait_for_timeout(150)
            want = "http://pg.test" + ((new if switch == "1" or (name, old, new) in STAY else None) or old)
            if p.url != want:
                bad.append((old, p.url, want))
    finally:
        c.close()
    assert not bad, bad


@pytest.mark.parametrize("switch", ["1", "0"])
def test_a_page_without_the_board_points_at_the_same_places(go, monkeypatch, switch):  # noqa: F811
    """the More sheet's plain links, for a page whose board did not load. Off: the addresses and the mark of before"""
    monkeypatch.setenv("SCOUT_TOOLS_NEW", switch)
    p = go("/#/board")
    p.context.route("**/upgrade/hub.js*", lambda r: r.abort())
    p.reload()
    p.wait_for_selector("[data-v3=more]", state="attached")
    assert p.locator("#u-hub").count() == 0
    p.evaluate("document.querySelector('[data-v3=more]').click()")
    p.wait_for_selector("#sc-v3-more .sc-more__a", state="attached")
    got = {x[0]: x[1:] for x in p.evaluate("[...document.querySelectorAll('#sc-v3-more .sc-more__a')].map(a=>[a.textContent.trim(),a.getAttribute('href'),a.querySelectorAll('svg').length])")}
    want = {"Moneylines": ("moneylines", "moneylines"), "Single prop grader": ("grader", "one"), "Match research": ("matches", "matches")}
    for word, (new, old) in want.items():
        assert got[word] == (["/#/tools?v3=" + new, 1] if switch == "1" else ["/?view=classic#" + old, 2]), (word, got)
