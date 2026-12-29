"""A verified comparison can end while the original NHL card is still open."""

from copy import deepcopy
import re

import pytest

import grade_every as ge
import workspace_newsports as web
from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_nhl_linked_games_1229 import slate  # noqa: F401
from tests.test_price_form_1228_browser import render, snap
from tests.test_upgrade_browser import no_h_scroll


@pytest.mark.parametrize("market,width", [(0, 320), (1, 390), (2, 390)])
def test_display_history_can_expire_without_losing_the_grade(phone, monkeypatch, slate, market, width):
    _, clock, select, snapshot, key = slate
    select(market)
    board = snapshot()
    raw = board["index"][key]["rec"]
    shown = ge.view(raw, now=clock[0])
    end = int(shown["history_until"] * 1000)
    detail = web.line_doc(None, "nhl", *key, board)[1]
    detail["record"] = deepcopy(shown)
    assert detail["history"]["series"] and shown["history"]["nhl_linked_games"]
    page = render(phone, monkeypatch, shown, detail, int(clock[0] * 1000), width)
    row = page.locator('#hub-rows tr[data-record^="nhl|underdog|"]').first
    row.wait_for(timeout=8000)
    name = shown["player"]["name"]
    odds = f'{shown["scout"]["p_side"] * 100:.1f}%'
    tally = re.compile(r"[23]\s*/\s*5")
    assert name in row.inner_text() and odds in row.inner_text(), row.inner_text()
    assert tally.search(row.inner_text()), row.inner_text()
    snap(page, f"linked-row-{market}-{width}")
    for sel in (".h-player", ".pc-name", ".h-c-player"):
        if row.locator(sel).first.is_visible():
            row.locator(sel).first.tap()
            break
    else:
        row.tap()
    card = page.locator("#hub-decision")
    card.wait_for(timeout=8000)
    page.wait_for_load_state("networkidle", timeout=8000)
    snap(page, f"linked-open-{market}-{width}")
    panel = page.locator("#hub-detail")
    for offset in (-1, 0, 1):
        page.evaluate("at => window.afterDeadline(at)", end + offset)
        page.wait_for_timeout(120)
        assert page.evaluate("scoutNow()") == end + offset
        assert bool(tally.search(row.inner_text())) == (offset < 0), row.inner_text()
        for place in (row, card):
            assert odds in place.inner_text(), place.inner_text()
            assert "expired" not in place.inner_text().lower()
        assert card.is_visible() and name in panel.inner_text()
        assert bool(tally.search(panel.inner_text())) == (offset < 0), panel.inner_text()
        assert shown["scout"]["grade"] in card.inner_text().splitlines()
        assert "0U" in card.inner_text()
        assert not card.locator('[data-hub="build-around"]').count()
        no_h_scroll(page)
    assert "NHL game log" not in panel.inner_text()
    assert not page.errors, page.errors
