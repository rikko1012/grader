"""Member sheet verifies the price is usable while the comparison never becomes a pick."""
import os
from pathlib import Path

import pytest

from tests.test_exchange_filters_1221_browser import choose, isolate_prices, nba  # noqa: F401
from tests.test_iphone_welcome_member_browser import ROW, phone, settled  # noqa: F401
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401


@pytest.mark.parametrize("width", (390, 1280))
@pytest.mark.usefixtures("isolate_prices")
def test_graded_comparison_is_still_only_a_price(phone, env, monkeypatch, width):  # noqa: F811
    nba(env, monkeypatch)

    def overlay(route):
        res = route.fetch()
        payload = res.json()
        for r in payload.get("novig_rows") or []:
            r["market"]["line_type"] = "standard"
            r["research_only"] = True
            r["scout"].update(ga="ga-1", side="over", grade="B+", units=0, p_side=.62,
                              no_stake="entry_price", sizing={"priced": False})
        route.fulfill(response=res, json=payload)

    p = phone("/#/board?sport=nba", width=width,
              setup=lambda page: page.route("**/api/upgrade/board?sport=nba*", overlay))
    settled(p, "nba")
    choose(p, "novig")
    row = p.locator(ROW)
    assert row.count() == 1 and "51.5¢" in row.inner_text() and "50.5¢" in row.inner_text()
    assert "B+" not in row.inner_text() and not row.locator(".h-add:not(.h-add-info):not([disabled])").count()
    if os.getenv("GENIE_SHOTS"):
        shots = Path(os.environ["GENIE_SHOTS"])
        shots.mkdir(parents=True, exist_ok=True)
        p.wait_for_selector("dialog.rx-sheet", state="hidden")
        p.screenshot(path=str(shots / f"comparison-board-{width}.png"))
    row.locator(".h-player").click()
    panel = p.locator('dialog[open][data-kind="contract"]')
    panel.wait_for()
    assert "before fees" in panel.inner_text() and "View only" in panel.inner_text()
    assert not panel.locator("[data-hub=add]").count() and not p.errors
    no_h_scroll(p)
    if os.getenv("GENIE_SHOTS"):
        shots = Path(os.environ["GENIE_SHOTS"])
        shots.mkdir(parents=True, exist_ok=True)
        p.screenshot(path=str(shots / f"comparison-grade-{width}.png"))
