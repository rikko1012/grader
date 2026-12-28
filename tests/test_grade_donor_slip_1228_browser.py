"""A borrowed probability can expire while a native offer and its slip stay open."""
import time

import pytest

from tests.test_app_native_1223_browser import phone, webkit  # noqa: F401
from tests.test_every_track_1223_browser import env  # noqa: F401
from tests.test_gen_board_letters_1224 import get, put, rows
from tests.test_gen_board_letters_1224_browser import nba  # noqa: F401
from tests.test_gen_sports_1223_browser import build, tick
from tests.test_upgrade_browser import env as page_env, no_h_scroll  # noqa: F401


@pytest.mark.parametrize("draft_terms", ["0", "1"])
@pytest.mark.parametrize("open_slip", [False, True])
def test_shared_chance_and_stake_retire_in_open_slips(phone, nba, monkeypatch, open_slip, draft_terms):
    monkeypatch.setenv("SCOUT_DRAFT_TERMS", draft_terms)
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "1")
    for flag in ("SCOUT_GRADE_EVERY", "SCOUT_ONE_CHANCE", "SCOUT_SELECTION_PRICE"):
        monkeypatch.setenv(flag, "1")
    # Both native sides are qualified, but only the PrizePicks model says 72%.
    board = rows(8, own=8)
    for market in board[0]:
        ud, _ = market["q"]
        ud["x"]["pl"] = .69
        board[2][ud["f"]].update(po=.69, pu=.31)
    put(nba, board)
    doc, view = nba.sports.boards["nba"]
    for market in doc["markets"]:
        view["rows"][market["k"]] = {"lines": {"7.5": [7, 3, 0, 10, 4, 1, 0, 5]}, "played": 10}
    status, data = get(nba, "board?sport=nba")
    assert status == 200 and data["records"]
    # Shorten only the inherited deadline on the browser fixture. Keep the target open.
    end = int(time.time()) + 90
    for row in data["records"]:
        scout = row["scout"]
        if row["offer"]["platform"] == "underdog":
            assert scout["p_side"] == .72 and scout["donor_until"] > end and scout["units"] == 1
            assert "stake_basis" not in scout
            scout["donor_until"] = end

    def setup(page):
        page.route("**/api/upgrade/board?sport=nba*", lambda route: route.fulfill(json=data))
        page.add_init_script("""window.advanceTo = at => {
          const t = Date.now() + at - window.scoutNow();
          Date.now = () => t;
          document.dispatchEvent(new Event('visibilitychange'));
        }""")

    page = phone("/#/slips?tab=build", w=320, setup=setup, wait='.sb-seg[data-for="hub-generation-book"]')
    tick(page, "nba")
    page.locator('.sb-seg[data-for="hub-generation-book"] [data-v="underdog"]').first.tap()
    status = build(page)
    assert "slips generated and rechecked" in status, status
    made = page.locator("#hub-generated .h-generated-card").first
    assert len(made.locator(".h-gen-stake").all_inner_texts()) == 2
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
    page.evaluate("at => advanceTo(at)", end * 1000 - 1)
    assert stakes.count() == 2 and all("1U" in text for text in stakes.all_inner_texts())
    assert "72.0%" in picks.first.inner_text()
    page.evaluate("at => advanceTo(at)", end * 1000)
    assert not stakes.count(), picks.all_inner_texts()
    assert picks.count() == 2
    assert not any("72.0%" in text or "1U" in text for text in picks.all_inner_texts())
    no_h_scroll(page)
    assert not page.errors
