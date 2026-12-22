"""A reopened card with an exact cached revision should paint once, without a loading flash."""
import pytest

from tests.test_upgrade_browser import browser, env  # noqa: F401
from tests.test_ui_v3_card_layout3_browser import l3_page, ready3, open3, WANT, flags  # noqa: F401
from tests.test_ui_v3_player_browser import PHONE, setup
from tests.test_card_speed_1204_browser import _lines


@pytest.mark.parametrize("sport", ["nba", "cs2"])
def test_exact_cached_card_skips_placeholder(browser, env, monkeypatch, sport):
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    setup(env, monkeypatch, "dark")
    c, p = l3_page(browser, env, PHONE)
    try:
        open3(p, sport, WANT[sport][0])
        rid = p.locator("#hub-detail").get_attribute("data-id")
        p.locator('#hub-card [data-hub="card-close"]').first.click()
        p.wait_for_timeout(300)
        before = _lines(p)
        p.evaluate("""() => {
          window.loads = 0;
          new MutationObserver(ms => ms.forEach(m => m.addedNodes.forEach(node => {
            if (node.querySelector?.('.h-detail-loading')) window.loads++;
          }))).observe(document.querySelector('#hub-detail'), {childList:true});
        }""")
        p.locator(f'#hub-rows tr[data-record="{rid}"] .h-player').click()
        ready3(p)
        assert p.locator("#hub-detail").get_attribute("data-id") == rid
        assert _lines(p) == before
        assert p.evaluate("window.loads") == 0
        assert p.evaluate("document.activeElement?.id") == "hub-card-title"
    finally:
        c.close()
