"""bugfix-1216: what the page walk found on phones. Every check is the drawn box, on the local member fixtures.
- My slip: "Download lineup image" ran 73px off a 320px phone and 33px off a 360px one (and could not be pressed there in full);
- board toolbar: Refresh dropped to a line of its own from 360px up while the app pills could scroll;
- card: the stake sat 3px off the grade, the comparison title 20px inside its rows, the failed-research box had no padding;
- EV empty state: the title ran into its sentence."""
import pytest

import server
from tests.test_card_factors_browser import FLAGS
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_pickem_ev_browser import ev_on  # noqa: F401
from tests.test_ui_v3_player_browser import setup
from tests.test_upgrade_browser import browser, context, env  # noqa: F401

ROW = "#hub-rows tr[data-record]"
BOX = """s => [...document.querySelectorAll(s)].filter(e => e.offsetParent).map(e => { const r = e.getBoundingClientRect();
  return {l: r.left, t: r.top, r: r.right, b: r.bottom}; })"""


def open_page(browser, env, monkeypatch, width, path="/#all-sports", height=844):
    monkeypatch.delenv("SCOUT_CARD_LAYOUT", raising=False)                     # layout 3, the member default
    for k in {"SCOUT_UI_V3", "UI_NEXT", *server.DEFAULT_ON, *FLAGS} - {"SCOUT_AUTOBUILD_WARM", "SCOUT_ADMIN_COVERAGE", "SCOUT_SEO"}:
        monkeypatch.setenv(k, "1")
    setup(env, monkeypatch, "dark")
    c = context(browser, env, {"width": width, "height": height}, user="the-owner")
    p = c.new_page()
    p.set_default_timeout(25000)
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.goto(env.url + path)
    return c, p


@pytest.mark.parametrize("width", [320, 360, 390, 430])
def test_slip_actions_and_toolbar_stay_on_the_phone(browser, env, expansion, monkeypatch, width):  # noqa: F811
    c, p = open_page(browser, env, monkeypatch, width)
    try:
        p.wait_for_selector(ROW)
        p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
        p.wait_for_timeout(400)
        bar = p.evaluate(BOX, "#hub-board-section .h-toolbar > :is(#hub-platform, .h-pop-wrap, .h-refresh)")
        assert len(bar) == 4 and all(b["r"] <= width for b in bar), bar
        rows = {round((b["t"] + b["b"]) / 2 / 8) for b in bar}
        assert len(rows) == (1 if width >= 360 else 2), bar
        assert bar[0]["r"] - bar[0]["l"] >= 149, bar                          # the app pills keep room (they scroll)
        p.locator(f"{ROW} [data-hub=add]:visible").first.click()
        p.goto(env.url + "/#/slips")
        p.wait_for_selector("#hub-studio-section:not([hidden]) [data-hub=share-card]")
        p.wait_for_timeout(400)
        acts = p.evaluate(BOX, "#hub-studio-section .h-studio-intro > button, #hub-studio-sync")
        assert len(acts) >= 3 and all(0 <= a["l"] and a["r"] <= width - 8 for a in acts), acts
        assert p.evaluate("[...document.querySelectorAll('#hub-studio-section .h-studio-intro > button')].every(b => b.scrollWidth <= b.clientWidth + 1)")
        assert not p.errors
    finally:
        c.close()


def open_card(p):
    p.wait_for_selector(ROW)
    p.locator('#hub-sports [data-id="cs2"]').click()
    p.wait_for_function(f"[...document.querySelectorAll('{ROW}')].every(r => r.dataset.record.startsWith('cs2'))")
    p.locator(f"{ROW} .h-player").first.click()


@pytest.mark.parametrize("width", [390, 1440])
def test_card_rows_line_up_and_the_error_box_has_padding(browser, env, expansion, monkeypatch, width):  # noqa: F811
    c, p = open_page(browser, env, monkeypatch, width)
    try:
        open_card(p)
        p.wait_for_selector("#hub-detail .mp-form")
        p.wait_for_timeout(500)
        one = lambda s: p.evaluate(BOX, s)[0]                                                 # noqa: E731
        gl, sk = one("#hub-decision .v3p-gl"), one("#hub-decision .v3p-sk > span")
        g, s = one("#hub-decision .h-dec-pick .h-grade"), one("#hub-decision .v3p-sk > b")
        assert abs(gl["b"] - sk["b"]) <= 1 and abs(g["t"] - s["t"]) <= 1 and abs(g["b"] - s["b"]) <= 1, (gl, sk, g, s)
        assert abs(one(".mp-form header h4")["l"] - one(".mp-form .mp-windows strong")["l"]) <= 1
        assert not p.errors
        c.close()
        c, p = open_page(browser, env, monkeypatch, width)                               # the same card with its research refused
        p.route("**/api/upgrade/line?*", lambda r: r.fulfill(status=503, json={"error": "board_unavailable"}))
        open_card(p)
        p.wait_for_selector("#hub-detail .h-warning")
        box, btn = one("#hub-detail .h-warning"), one("#hub-detail .h-warning button")
        assert btn["l"] - box["l"] >= 12 and box["b"] - btn["b"] >= 10, (box, btn)
        assert not p.errors
    finally:
        c.close()


def test_ev_empty_title_stands_on_its_own_line(browser, env, ev_on, monkeypatch):  # noqa: F811
    c, p = open_page(browser, env, monkeypatch, 1440, "/#/ev")
    try:
        p.wait_for_selector("#hub-ev-section:not([hidden]) .h-empty-title")
        assert p.evaluate("getComputedStyle(document.querySelector('#hub-ev-section .h-empty-title')).display") == "block"
    finally:
        c.close()
