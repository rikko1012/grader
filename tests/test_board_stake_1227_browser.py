"""Only a funded board pick gets the Board stake label, never the entry."""
import time

import pytest

from tests.test_app_native_1223_browser import phone, webkit  # noqa: F401
from tests.test_every_track_1223_browser import env  # noqa: F401
from tests.test_gen_board_letters_1224 import OWN, get, put, rows
from tests.test_gen_board_letters_1224_browser import nba  # noqa: F401
from tests.test_gen_sports_1223_browser import build, tick
from tests.test_upgrade_browser import env as page_env, no_h_scroll  # noqa: F401


def install_slip_clock(page):
    # Advance elapsed time and wall time together. A wall-only jump over 60s
    # looks like a device clock correction when a foreground read completes.
    page.add_init_script("""{
      const origin = Date.now();
      Object.defineProperty(performance, 'now', {
        configurable: true, value: () => Date.now() - origin
      });
      window.advanceTo = at => {
        let wall = Date.now();
        Date.now = () => wall;
        wall += at - window.scoutNow();
        document.dispatchEvent(new Event('visibilitychange'));
        return window.scoutNow();
      };
    }""")


@pytest.mark.parametrize("draft_terms", ["0", "1"])
@pytest.mark.parametrize("open_slip", [False, True], ids=["generated", "my-slip"])
def test_generated_board_stake_and_research_entry_remain_distinct(phone, nba, monkeypatch, open_slip, draft_terms):
    monkeypatch.setenv("SCOUT_DRAFT_TERMS", draft_terms)
    monkeypatch.setenv("SCOUT_UNITS_ALL", "0")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "1")
    put(nba, rows(8, x=dict(OWN, pl=.72, ga="ga-1")))
    doc, view = nba.sports.boards["nba"]
    for market in doc["markets"]:
        view["rows"][market["k"]] = {"lines": {"7.5": [7, 3, 0, 10, 4, 1, 0, 5]}, "played": 10}
    status, data = get(nba, "board?sport=nba")
    assert status == 200 and data["records"]
    # Shorten only the allocation deadline, leaving the exact quote open.
    end = int(time.time()) + 90
    for row in data["records"]:
        scout = row["scout"]
        assert scout["stake_basis"] == "board" and scout["units_model"] == 0 and scout["units"] == 1
        assert scout["stake_until"] > end
        scout["stake_until"] = end

    def setup(page):
        page.route("**/api/upgrade/board?sport=nba*", lambda route: route.fulfill(json=data))
        install_slip_clock(page)

    page = phone("/#/slips?tab=build", w=320, setup=setup, wait='.sb-seg[data-for="hub-generation-book"]')
    tick(page, "nba")
    status = build(page)
    assert "slips generated and rechecked" in status, status
    made = page.locator("#hub-generated .h-generated-card").first
    assert made.locator(".h-gen-stake").all_inner_texts() == ["Board stake 1U"] * 2
    assert "0U for this entry" in made.inner_text()
    no_h_scroll(page)
    if open_slip:
        made.locator("[data-hub=use-generated]").tap()
        page.locator("[role=tab][data-hub=studio-tab][data-id=slip]").tap()
        page.locator("#hub-studio-body .u-entry.ready .sb-stake").first.wait_for()
        picks = page.locator("#hub-studio-body .u-leg")
        stakes = picks.locator(".sb-stake")
    else:
        picks = made.locator("li")
        stakes = picks.locator(".h-gen-stake")
    page.wait_for_load_state("networkidle")
    assert page.evaluate("at => advanceTo(at)", end * 1000 - 1) == end * 1000 - 1
    assert stakes.all_inner_texts() == ["Board stake 1U"] * 2
    assert page.evaluate("at => advanceTo(at)", end * 1000) == end * 1000
    assert not stakes.count(), picks.all_inner_texts()
    assert picks.count() == 2
    assert not any("1U" in text for text in picks.all_inner_texts())
    no_h_scroll(page)
    assert not page.errors
