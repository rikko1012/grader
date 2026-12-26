"""Member Results interactions preserve the live line and the screen position."""
import pytest

from tests.test_line_inspector_browser import clean, flags, journey, rail  # noqa: F401
from tests.test_upgrade_browser import browser, env  # noqa: F401


@pytest.mark.parametrize('width,theme', [(320, 'light'), (390, 'dark'), (1440, 'dark')])
def test_same_chart_and_real_window(browser, env, monkeypatch, width, theme):
    c, p, panel = journey(browser, env, monkeypatch, 'nba', {'width':width,'height':844}, theme)
    try:
        before = rail(p)
        box = p.locator('#hub-detail .v3p-top2').first
        bar = box.locator('[data-v3p-bar="1"]').first
        # The tap, the adjacent game, and a local exclusion must not reload history.
        reads = []
        p.on("request", lambda req: reads.append(req.url) if "/api/upgrade/line?" in req.url else None)
        bar.evaluate("""el => {
            el.scrollIntoView({block:'center',behavior:'instant'});
            el.dataset.keep = 'selected';
        }""")
        p.wait_for_timeout(150)
        y = bar.bounding_box()["y"]
        bar.click()
        assert bar.get_attribute("data-keep") == 'selected'
        assert bar.bounding_box()["y"] == pytest.approx(y, abs=3)
        nav = box.locator('.v3s-browse')
        assert '18 Points' in nav.inner_text()
        assert nav.evaluate("""el => {
            const strip=el.parentElement.querySelector('.v3p-support-strip,.v3p-parlay-strip');
            return !strip || !!(el.compareDocumentPosition(strip) & Node.DOCUMENT_POSITION_FOLLOWING);
        }""")
        if width == 390:
            row = box.locator('.v3s-row').first
            assert row.evaluate('e => e.getBoundingClientRect().height < 60')
        panel.locator('summary').press('Enter')
        impact = panel.locator('.li-impact')
        impact.evaluate("node => node.scrollIntoView({block:'center',behavior:'instant'})")
        p.wait_for_timeout(180)
        assert '18 Points' in impact.inner_text()
        assert '4/9 Under' in impact.inner_text()
        assert 'Average moves above 20.5' in impact.inner_text()
        assert '20.56' in impact.inner_text()
        for label,expected,record in [('Highest','19.67','5/9 Under'), ('Lowest','20.89','4/9 Under')]:
            btn = impact.get_by_role('button', name=label)
            btn.press('Space')
            assert btn.evaluate('e => e===document.activeElement')
            assert btn.get_attribute('aria-pressed') == 'true'
            assert impact.locator('[data-impact-panel]:visible').count() == 1
            assert expected in impact.inner_text() and record in impact.inner_text()
            assert impact.evaluate("e => [e,...e.querySelectorAll('dd,button')].every(n=>n.scrollWidth<=n.clientWidth+1)")
        assert '18 Points' in nav.inner_text()
        nav.locator('[data-split-action="newer"]').click()
        assert '24 Points' in nav.inner_text()
        assert nav.locator('[data-split-action="newer"]').get_attribute("aria-disabled") == 'true'
        assert '24 Points' in impact.inner_text() and '19.89' in impact.inner_text()
        nav.locator('[data-split-action="older"]').click()
        assert '18 Points' in impact.inner_text()
        assert bar.get_attribute("data-keep") == 'selected'
        assert rail(p) == before
        assert not reads
        box.locator('[data-v3p-n="5"]').first.click()
        assert 'All 5' in impact.inner_text()
        assert 'All 10' not in impact.inner_text()
        clean(p)
    finally:
        c.close()
