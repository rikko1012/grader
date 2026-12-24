"""tools-new-1224 in Safari's engine: what the reviewers found on an iPhone SE's 320 px."""
import pytest

from tests.test_tools_nba_browser import CLOCK, SMALL, Api, filters, rows
from tests.test_upgrade_browser import context, env, sync_api  # noqa: F401 (fixture)


@pytest.fixture(scope="module")
def webkit():
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.webkit.launch()
        except sync_api.Error as e:
            pytest.skip(f"webkit missing: {e}")
        yield b
        b.close()


@pytest.mark.parametrize("sheet", ["prizepicks", "underdog"])
def test_the_filters_and_the_pick_fit_at_320(webkit, env, monkeypatch, sheet):  # noqa: F811
    """a long choice of a select pushed the page sideways; and the pick stands beside the line, nothing to slide first"""
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c = context(webkit, env, SMALL)
    try:
        c.add_init_script(CLOCK)
        a = Api()
        c.route("**/api/sports/**", a.handle)
        c.route("**/api/upgrade/board?*", a.handle)
        p = c.new_page()
        p.goto(f"{env.url}/#/tools?v3=sheets&lg=nba&sheet={sheet}")
        rows(p)
        edge = p.evaluate("Math.max(...[...document.querySelectorAll('.vt-sheet tbody .c-pick')].flatMap(e => [...e.querySelectorAll('.vt-l,.vt-side,small')]).filter(e => e.offsetParent).map(e => e.getBoundingClientRect().right))")
        filters(p)
        over = p.evaluate("(()=>{const c=document.getElementById('hub-center');return Math.max(c.scrollWidth-c.clientWidth,document.documentElement.scrollWidth-innerWidth)})()")
    finally:
        c.close()
    assert over <= 1 and 0 < edge <= 309, (over, edge)
