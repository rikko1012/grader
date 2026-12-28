"""Follow the current compact layout of reference and single-side cards."""
import os
from pathlib import Path

import pytest

from tests.test_card_parity_1222_browser import _one_side, env, phone, settled, dk, browser, choose  # noqa: F401
from tests.test_upgrade_browser import no_h_scroll


@pytest.mark.parametrize('action', ['reference', 'one_side'])
@pytest.mark.parametrize('width', [320, 390, 430])
def test_price_disclosure(phone, dk, width, action):  # noqa: F811
    def setup(page):
        page.add_init_script("localStorage.setItem('scout-tour-v1','seen')")
        if action == 'one_side':
            page.route("**/api/upgrade/board?sport=nba*", _one_side)
    p = phone('/#/board?sport=nba', width=width, setup=setup)
    settled(p, 'nba')
    if action == 'reference':
        choose(p, 'draftkings')
        row = p.locator('#hub-rows tr[data-record*="draftkings"]:has(.h-reported-odds)').first
        row.wait_for(state="visible", timeout=5000)
        assert "side not supplied" in row.inner_text().lower()
        assert "-" in row.locator(".h-reported-odds").inner_text().replace("−", "-")
        assert row.locator(".pc-reference").evaluate("t => t.scrollWidth <= t.clientWidth + 1")
    else:
        row = p.locator("#hub-rows tr[data-record]").first
        assert "Over only" in row.inner_text()
        assert "Info" in row.inner_text()
        assert row.locator(".h-reported-odds").count() == 0
    if os.environ.get('SHOTS'):
        p.screenshot(path=str(Path(os.environ['SHOTS']) / f"{action}-{width}.png"))
    no_h_scroll(p)
    assert not p.errors
