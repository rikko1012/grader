"""dock-1222 (owner 2026-12-22: "i need these player cards floating pills to be fixed it looks terrible"): the phone card's bottom bar.

One solid row, 56px, standing on the tab bar with nothing showing round it: the pick, the slip with its count, one Add. It is there only
once the card's own Add has scrolled away, never covers the last content, keeps the reader's place when a pick is added, and a line with
nothing to add has no bar. The two market rows rest on the start of a chip, and a tap never leaves a keyboard focus ring behind.
Real Handler, fixture data only."""
import pytest

from tests.test_upgrade_browser import browser, env, OWNER  # noqa: F401
from tests.test_card_factors_browser import WANT
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_ui_v3_player_browser import search
from tests.test_ui_v3_card_layout3_browser import ready3
from tests.test_ui_qol_1216_browser import member_flags, pick_sport, ROW  # noqa: F401
import whop_auth

GEO = """() => { const $ = s => document.querySelector(s), R = e => { const r = e.getBoundingClientRect(); return {l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height}; };
  const d = $('#hub-detail'), k = $('#hub-detail > .v3p-dock'), cs = getComputedStyle(k), pick = k.querySelector('.v3p-dock-pick > span'), box = R(k.querySelector('.sc-dock__ctx'));
  return {seen: cs.visibility === 'visible' && !k.classList.contains('is-view'), view: k.classList.contains('is-view'), bar: R(k), tabs: R($('.sc-v3-tabs')).t, w: innerWidth, bg: cs.backgroundColor, tabBg: getComputedStyle($('.sc-v3-tabs')).backgroundColor,
    radius: cs.borderTopLeftRadius, pick: pick ? pick.textContent.trim() : '', pickCut: !!pick && [...pick.children].some(e => { const r = R(e); return r.r > box.r + 1 || r.b > R(k).b || r.t < R(k).t; }), pickH: pick ? R(pick).h : 0, small: [...k.querySelectorAll('.v3p-dock-pick b, .v3p-dock-pick i, .v3p-dock-s, .v3p-dock-n:not([hidden])')].map(e => parseFloat(getComputedStyle(e).fontSize)),
    btns: [...k.querySelectorAll('button')].filter(b => b.getClientRects().length).map(b => [b.dataset.v3p, R(b).w, R(b).h]), top: d.scrollTop, add: !!$('#hub-decision [data-hub="detail-add"]'), gone: ($('#hub-decision [data-hub="detail-add"]') || $('#hub-decision')).getBoundingClientRect().bottom < 64}; }"""
LAST = """() => { const d = document.getElementById('hub-detail'), k = d.querySelector(':scope > .v3p-dock');
  return Math.max(...[...d.querySelectorAll('*')].filter(x => !k.contains(x) && x !== k && x.getClientRects().length && getComputedStyle(x).visibility !== 'hidden' && !x.closest('details:not([open]) > :not(summary)') && (x.matches('button,a,select,input,svg') || (!x.children.length && x.textContent.trim()))).map(x => x.getBoundingClientRect().bottom)); }"""


def phone(browser, env, width, theme="dark"):  # noqa: F811
    c = browser.new_context(viewport={"width": width, "height": 800}, has_touch=True, is_mobile=True, color_scheme=theme)
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.route("https://a.espncdn.com/**", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
    c.add_init_script(f"try{{localStorage.setItem('scout-theme','{theme}')}}catch(e){{}}")
    p = c.new_page()
    p.set_default_timeout(25000)
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.goto(env.url + "/#all-sports")
    p.wait_for_selector(ROW, timeout=30000)
    p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
    p.wait_for_timeout(500)
    return c, p


def open_card(p, sport, key=False, tab=None):
    """tab: the research tab the card opens on when the member left this card on another one than Results (whose chart ready3 waits for)"""
    search(p, "")
    pick_sport(p, sport)
    search(p, WANT[sport][0])
    p.wait_for_timeout(400)
    who = p.locator(f"{ROW} .h-player").first
    if key:
        who.focus()
        p.keyboard.press("Enter")
    else:
        who.tap()
    if tab:
        p.wait_for_function("t => { const d = document.querySelector('#hub-card:not([hidden]) #hub-detail.v3p-l3'), c = d && d.querySelector('.v3p-c2');"
                            " return !!c && !c.classList.contains('is-loading') && d.dataset.v3tab === t; }", arg=tab, timeout=20000)
        assert p.locator(f'#hub-detail .v3p-tabs3 [data-v3p-tab="{tab}"]').get_attribute("aria-selected") == "true"
    else:
        ready3(p)
    p.wait_for_timeout(700)


def scroll(p, y):
    p.evaluate("(y) => { document.getElementById('hub-detail').scrollTop = y; }", y)
    p.wait_for_timeout(500)


def past_add(p):
    scroll(p, p.evaluate("(() => { const d = document.getElementById('hub-detail'), a = document.querySelector('#hub-decision'); return d.scrollTop + a.getBoundingClientRect().bottom - 20; })()"))


@pytest.mark.parametrize("width,theme", [(320, "light"), (402, "dark"), (430, "light")], ids=["320-light", "402-dark", "430-light"])
def test_the_bar_is_one_slim_row_on_the_tab_bar(browser, env, expansion, width, theme):  # noqa: F811
    c, p = phone(browser, env, width, theme)
    seen = 0
    try:
        for sport in ("cs2", "lol", "nba", "nfl"):
            open_card(p, sport)
            g = p.evaluate(GEO)
            assert not g["seen"], (sport, g)                                        # the card's own Add is on screen: no bar
            past_add(p)
            g = p.evaluate(GEO)
            assert g["seen"] == (g["gone"] and not g["view"]) and (g["add"] or g["view"]), (sport, g)     # a short card may keep its Add on screen
            if g["seen"]:
                seen += 1
                b = g["bar"]
                assert b["h"] <= 56.5 and abs(b["b"] - g["tabs"]) <= 1 and b["l"] <= 0.5 and b["r"] >= g["w"] - 0.5, (sport, g)
                assert g["radius"] == "0px" and g["bg"] == g["tabBg"] and "/" not in g["bg"] and g["bg"].count(",") == 2, (sport, g)
                assert g["pick"].split()[0] in ("Over", "Under") and not g["pickCut"] and g["pickH"] <= 52, (sport, g)
                assert min(g["small"]) >= 11, (sport, g)
                assert [x[0] for x in g["btns"]] == ["slip", "add"] and all(w >= 43.5 and h >= 43.5 for _, w, h in g["btns"]), (sport, g)
            scroll(p, 1e6)
            scroll(p, 1e6)
            g, last = p.evaluate(GEO), p.evaluate(LAST)
            assert last <= (g["bar"]["t"] if g["seen"] else g["tabs"]) + 1, (sport, last, g)     # the end of the card is never under it
            scroll(p, 0)
            assert not p.evaluate(GEO)["seen"], sport
            assert p.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0
            p.locator("#hub-detail [data-hub=card-close]").first.tap()
            p.wait_for_function("document.getElementById('hub-card').hidden")
        assert seen >= 2 and not p.errors, (seen, p.errors)
    finally:
        c.close()


def test_add_from_the_bar_keeps_the_place_and_says_added(browser, env):  # noqa: F811
    c, p = phone(browser, env, 402)
    try:
        open_card(p, "cs2")
        past_add(p)
        scroll(p, p.evaluate("document.getElementById('hub-detail').scrollTop") + 220)
        before = p.evaluate(GEO)
        assert before["seen"] and p.locator(".v3p-dock-n").is_hidden(), before
        p.locator("#hub-detail > .v3p-dock [data-v3p=add]").tap()
        p.wait_for_function("document.querySelector('#hub-detail > .v3p-dock .v3p-dock-add').classList.contains('is-on')")
        p.wait_for_timeout(500)
        after = p.evaluate(GEO)
        assert after["seen"] and abs(after["top"] - before["top"]) <= 2, (before["top"], after["top"])
        assert p.locator(".v3p-dock-add .v3p-dock-s").inner_text().strip() == "On slip" and p.locator(".v3p-dock-n").inner_text() == "1"
        t = p.locator("#u-toast").bounding_box()                                   # the message with Undo stands on the bar, not over it
        assert t["y"] + t["height"] <= after["bar"]["t"] + 1, (t, after["bar"])
        p.locator("#u-toast .u-toast-undo").tap()
        p.wait_for_function("!document.querySelector('#hub-detail > .v3p-dock .v3p-dock-add').classList.contains('is-on')")
        p.wait_for_timeout(300)
        assert p.locator(".v3p-dock-n").is_hidden()
        assert not p.errors, p.errors
    finally:
        c.close()


def test_a_line_with_nothing_to_add_has_no_bar(browser, env):  # noqa: F811
    c, p = phone(browser, env, 402)
    try:
        open_card(p, "nba")
        # the card's own Add gives way to its explanation, as a view-only line draws it
        p.evaluate("document.querySelector('#hub-decision .h-dec-act').outerHTML = '<div class=\"h-dec-act h-dec-view\"><small>View only.</small></div>'")
        p.wait_for_timeout(400)
        past_add(p)
        g = p.evaluate(GEO)
        assert g["view"] and not g["seen"] and not g["btns"], g
        assert "View only." in p.locator("#hub-decision").inner_text()
        scroll(p, 1e6)
        g, last = p.evaluate(GEO), p.evaluate(LAST)
        assert last <= g["tabs"] + 1 and g["tabs"] - last <= 80, (last, g["tabs"])          # and no empty space is held for it
        assert not p.errors, p.errors
    finally:
        c.close()


def test_market_rows_rest_on_a_chip_and_a_tap_leaves_no_ring(browser, env):  # noqa: F811
    ring = "(() => { const e = document.activeElement, cs = getComputedStyle(e); return [e.id, e.matches(':focus-visible') && cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth) > 0]; })()"
    c, p = phone(browser, env, 402)
    try:
        open_card(p, "nba")
        assert p.evaluate(ring) == ["hub-card-title", False]
        # the row as the hub draws it for a player with many markets (upgrade-hub.js paintDetail), the open one in the middle
        p.evaluate("""() => { const b = (s, l, on) => `<button data-hub="player-market" data-id="x-${s}" aria-pressed="${on}">${s} <b>${l}</b><small>Full game</small></button>`;
          document.querySelector('#hub-detail > .h-card-head').insertAdjacentHTML('afterend', '<nav class="h-player-markets" aria-label="Player markets">'
            + b('Blocked Shots', 0.5, false) + b('Points', 5.5, false) + b('Pts+Rebs+Asts', 12.5, false) + b('Rebounds', 6.5, true) + b('Power Play Points', 0.5, false) + b('Anytime Goal', 0.5, false) + b('Steals', 1.5, false) + '</nav>'); }""")
        p.wait_for_timeout(500)
        assert p.evaluate("document.querySelector('.h-player-markets [aria-pressed=true]').getBoundingClientRect().left") == pytest.approx(16, abs=1.5)
        rails = p.evaluate("""[...document.querySelectorAll('#hub-detail :is(.h-player-markets,.rx-markets)')].filter(e => e.getClientRects().length).map(e => { const o = e.getBoundingClientRect(), cs = getComputedStyle(e);
          return {l: o.left, r: o.right, mask: (cs.maskImage || cs.webkitMaskImage) !== 'none', end: e.scrollLeft >= e.scrollWidth - e.clientWidth - 1,
                  starts: [...e.children].map(b => Math.abs(b.getBoundingClientRect().left - o.left - 16) < 1.5)}; })""")
        assert rails
        for x in rails:
            assert x["l"] <= 0.5 and x["r"] >= 401.5 and x["mask"] and (x["end"] or any(x["starts"])), rails
        second = p.locator("#hub-detail .v3p-tabs3 [role=tab]").nth(1)
        tab = second.get_attribute("data-v3p-tab")
        second.tap()
        p.wait_for_timeout(600)
        assert p.evaluate(ring)[1] is False
        p.locator("#hub-detail [data-hub=card-close]").first.tap()
        p.wait_for_function("document.getElementById('hub-card').hidden")
        open_card(p, "nba", key=True, tab=tab)                                     # the card opens on the tab it was left on
        assert p.evaluate(ring) == ["hub-card-title", True]                        # opened from the keyboard: the ring is there
        assert not p.errors, p.errors
    finally:
        c.close()
