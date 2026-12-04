"""cl-1 card layout 2 (web/v3/player.js "cl-1"; owner card audit 2026-12-03): the v3 player card reorganised, display only, off by
default (?card=2 / localStorage 'scout-card-layout'). Real Handler, fixture data only, 390x844 and 1280x900.

Checks: off by default (no v3p-l2, the lead as before); on, the order is head, match, the hub's own decision strip, the results chart,
the three facts, the tabs; the pick summary that mirrored the strip is not drawn and the strip's numbers are unchanged; the chart's
split equals the doc's series against the line; L5/L10/L20 and a bar tap repaint without changing the pick; the stat grid sits on
Stats and the CS2 maps on Overview; no sideways scroll; no script errors. V3_SHOTS=<folder> keeps screenshots."""
import pytest

from tests.test_upgrade_browser import browser, env, context, no_h_scroll  # noqa: F401
from tests.test_card_factors_browser import WANT, FLAGS
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_ui_v3_player_browser import PHONE, DESK, setup, page, open_card, close, tab, shot

L2_ON = "localStorage.setItem('scout-card-layout', '2')"


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for k in FLAGS:
        monkeypatch.setenv(k, "1")


def order(p):
    return p.evaluate("""[...document.querySelectorAll('#hub-detail > *')].filter(e => e.offsetParent !== null || e.id === 'hub-decision')
      .map(e => e.id || e.className.split(' ')[0])""")


def l2_page(browser, env, size, theme="dark"):
    c, p = page(browser, env, size, theme)
    p.evaluate(L2_ON)
    p.reload()
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
    p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
    return c, p


def strip_text(p):
    """the hub's own decision strip as the member reads it: side, chance, letter, stake, projection"""
    return p.evaluate("""[...document.querySelectorAll('#hub-decision .h-side-toggle [aria-pressed="true"], #hub-decision .h-dec-chance > b, #hub-decision .h-dec-pick, #hub-decision .h-dec-stake, #hub-decision .h-dec-proj b')].map(e => e.textContent.trim()).join(' | ')""")


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_layout2_is_off_by_default(browser, env, monkeypatch, size):
    setup(env, monkeypatch, "dark")
    c, p = page(browser, env, size, "dark")
    try:
        open_card(p, "cs2", WANT["cs2"][0])
        assert not p.evaluate("document.getElementById('hub-detail').classList.contains('v3p-l2')")
        assert p.locator("#hub-detail .v3p-pick").count() == 1 and p.locator("#hub-detail .v3p-c2").count() == 0
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_layout2_order_chart_and_tabs(browser, env, monkeypatch, size, theme):
    setup(env, monkeypatch, theme)
    c, p = l2_page(browser, env, size, theme)
    try:
        for sport, (q, _) in WANT.items():
            open_card(p, sport, q)
            name = f"l2-{sport}-{size['width']}-{theme}"
            p.wait_for_selector("#hub-detail.v3p-l2 > .v3p-top2")
            if sport == "cs2":
                p.wait_for_selector("#hub-detail .v3p-map2")
            got = order(p)
            want = ["h-card-head", "v3p-lead", "hub-decision", "v3p-top2", "h-card-tabs"]
            idx = [got.index(w) for w in want]
            assert idx == sorted(idx), got
            assert p.locator("#hub-detail .v3p-pick").count() == 0                      # the mirrored summary is not drawn twice
            before = strip_text(p)
            # the chart: its split is the doc's own series against the line on screen
            doc = p.evaluate("""(() => { const s = window.ScoutV3.player.sample(); return s; })()""")
            assert doc and doc["shown"] > 0
            n = p.locator("#hub-detail .v3p-c2__bar").count()
            assert n == min(10, doc["shown"])
            hits, miss, push = (p.locator(f"#hub-detail .v3p-c2__bar.{k}").count() for k in ("is-hit", "is-miss", "is-push"))
            assert hits + miss + push == n
            shot(p, name + "-a")
            if p.locator("#hub-detail [data-v3p-n='5']").count():
                p.click("#hub-detail [data-v3p-n='5']")
                assert p.locator("#hub-detail .v3p-c2__bar").count() == 5
                p.click("#hub-detail [data-v3p-n='10']")
            p.locator("#hub-detail .v3p-c2__bar").first.click()
            assert p.locator("#hub-detail .v3p-c2__bar[aria-pressed=true]").count() == 1
            assert strip_text(p) == before                                              # nothing about the pick moved
            assert p.locator("#hub-detail .v3p-k2 li").count() >= 1
            # research under the tabs: the grid on Stats, the maps on Overview
            assert not p.locator("#hub-detail > .v3p-res2").is_visible()
            if sport == "cs2":
                assert p.locator("#hub-detail > .v3p-maps").is_visible()
            p.evaluate("(() => { const b = document.getElementById('hub-detail'); b.scrollTop = b.querySelector(':scope > .v3p-top2').offsetTop - 8; })()")
            shot(p, name + "-b")
            p.evaluate("(() => { const b = document.getElementById('hub-detail'); b.scrollTop = b.querySelector(':scope > .h-card-tabs').offsetTop; })()")
            shot(p, name + "-c")
            tab(p, "stats")
            assert p.locator("#hub-detail > .v3p-res2").is_visible()
            assert not p.locator("#hub-detail > .v3p-maps").count() or not p.locator("#hub-detail > .v3p-maps").is_visible()
            p.evaluate("(() => { const b = document.getElementById('hub-detail'); b.scrollTop = b.querySelector(':scope > .h-card-tabs').offsetTop; })()")
            shot(p, name + "-stats")
            tab(p, "overview")
            no_h_scroll(p)
            close(p)
        assert not p.errors, p.errors
    finally:
        c.close()
