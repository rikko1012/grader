"""Verified first-half starts must survive zero-game placeholders at actual card sizes."""
import re
import time

import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_board_first_1222 import board_of, stamp
from tests.test_ui_v3_board_browser import ROW
from tests.test_soccer_first_half_card_1226 import facts  # noqa: F401
from tests.test_soccer_starter_windows_1229 import checked
import workspace_expansion as view


@pytest.mark.parametrize("width", [320,390,1101,1440])
def test_visible_half_goal_sample_is_labeled_without_a_grade_change(phone, expansion, facts, width):
    row, item, k, feeds, now = checked(facts)
    row["player"]["name"] = "Test Striker"
    row["offer"]["platform_label"] = "Underdog"
    row["scout"].update(side="under", p_over=.32, p_under=.68, grade="A", p_side=.68)
    shown, _ = view._board_samples([row], {k:item}, feeds, now)
    assert shown[0]["research_sample"]["l5"]["n"] == 2

    def setup(p):
        def send(route):
            if "sport=soccer" not in route.request.url:
                return route.fallback()
            route.fulfill(status=200, body=board_of(shown, sport="soccer", board_at=stamp(int(time.time()))),
                          content_type="application/json")
        p.route(re.compile(r"/api/upgrade/board\?"), send)

    p = phone(w=width, h=820, theme="dark", path="/#/board?sport=soccer", setup=setup, wait=None)
    block = p.locator(ROW).filter(has_text="Test Striker").first
    block.wait_for(state="visible", timeout=10000)
    # A board refresh may replace the row between reading its text and labels.
    rendered = p.wait_for_function("""selector => {
      const tr=[...document.querySelectorAll(selector)].find(row=>row.innerText.includes('Test Striker'));
      return tr && [...tr.querySelectorAll('[title]')].some(n=>n.getClientRects().length &&
          n.title.includes('First half in verified starts only')) && tr.innerText;
    }""", arg=ROW, timeout=6000).json_value()
    if width < 1000:
        assert "1H starts" in rendered
    assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert not p.errors
