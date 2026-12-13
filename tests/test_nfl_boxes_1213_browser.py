"""Member board and player card with real web renderer and synthetic role data."""
import time

import pytest

from tests.test_nfl_boxes_ui_1213 import source, lists
from tests.test_upgrade_browser import browser, env, context, no_h_scroll  # noqa: F401
from tests.test_ui_v3_player_browser import PHONE, DESK, setup
from tests.test_ui_v3_card_layout3_browser import l3_page, open3, flags  # noqa: F401


@pytest.mark.parametrize("size,theme", [(PHONE, 'dark'),(DESK, 'light')])
def test_official_components_on_member_card(browser,env,monkeypatch,size,theme):
    monkeypatch.setenv("SCOUT_CARD_LAYOUT","3")
    setup(env,monkeypatch,theme)
    now=int(time.time())
    view=lists.build("nfl",None,source(now),now)
    monkeypatch.setattr(lists,"view",lambda srv,lg,snap: view if lg=="nfl" else None)
    c,p = l3_page(browser,env,size,theme)
    errors=[]
    p.on("pageerror", lambda exc: errors.append(str(exc)))
    try:
        p.set_default_timeout(8000)
        open3(p,'nfl','Sam Game')
        panel=p.locator("#hub-detail .v3p-source-log")
        panel.wait_for()
        assert '1 vs DAL' in panel.inner_text()
        assert '311' in panel.inner_text()
        assert panel.locator("tbody tr.same-opp").first.inner_text().endswith("20")
        panel.locator("summary").click()
        assert "INT thrown" in panel.inner_text()
        assert panel.locator("table").last.is_visible()
        assert panel.evaluate("e => e.scrollWidth <= e.clientWidth+1")
        no_h_scroll(p)
        assert not errors
    finally:
        c.close()
