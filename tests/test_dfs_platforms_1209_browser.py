"""Check same-line Sleeper grades on desktop and phone.

The reference can supply a letter. A view-only offer has its own zero stake.
Set PHASE4_SHOTS=<folder> to keep screenshots.
"""
import re

import pytest

from tests.test_phase4_browser import hub, shot, sleeper  # noqa: F401
from tests.test_upgrade_browser import in_sheet, close_sheet, browser, env, ctx, context, no_h_scroll, DESK, PHONE  # noqa: F401


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_sleeper_same_line_keeps_grade_and_zero_stake(browser, env, sleeper, monkeypatch, size):  # noqa: F811 - pytest injects imported fixtures
    monkeypatch.delenv('SCOUT_UNITS_ALL', raising=False)
    monkeypatch.setenv('SCOUT_DFS_SLEEPER', '1')
    c = context(browser, env, size)
    try:
        p = hub(c, env, size)
        board = p.evaluate("fetch('/api/upgrade/board?sport=cs2').then(r=>r.json())")
        ud = next(r['scout'] for r in board['records'] if r['player']['name'] == 'vargo' and r['offer']['platform'] == 'underdog' and r['offer']['line'] == 38.5)
        in_sheet(p, '#hub-platform [data-hub="book"][data-id="sleeper"]').click(); close_sheet(p)
        p.wait_for_function("[...document.querySelectorAll('#hub-rows tr[data-record]')].length===2", timeout=20000)
        v = p.locator('#hub-rows tr[data-record]', has_text='vargo').first
        row = v.inner_text()
        assert ud['grade'] and ud['grade'] in row and 'Chance at this line' not in row
        assert 'graded with the same model' in p.locator('#hub-health').text_content().lower()   # inside the closed details
        assert 'view only' not in p.locator('#hub-health summary').inner_text().lower()
        v.locator('.h-add').click()
        p.wait_for_selector('#hub-card:not([hidden]) #hub-detail .h-extra-detail')
        dec = p.locator('#hub-decision').inner_text()
        # A funded reference makes this catch accidental copying in either direction.
        assert ud['units'] > 0
        # WebKit leaves a native <select>'s text out of innerText: read the chosen option itself
        assert 'Sleeper 38.5' in p.locator('#hub-card-line option:checked').text_content() and 'View only' in dec
        assert ud['grade'] in dec.splitlines()
        assert re.findall(r'\bStake\s+([^\s]+)U\b', dec) == ['0']
        assert not re.search(r'\bStake\s+(?!0(?:\.0+)?U\b)\d', row)
        assert p.locator('#hub-decision [data-hub="detail-add"]').count() == 0     # still never added to a slip
        assert p.locator('#hub-slip-count').inner_text() == '0'
        no_h_scroll(p)
        shot(p, 'board_sleeper_graded', size)
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_sleeper_side_priced_past_65_shows_the_sportsbook_hold(browser, env, sleeper, monkeypatch, size):  # noqa: F811 - pytest injects imported fixtures
    """Sleeper paying 1.35x on both sides (74% implied): the row and card read as a sportsbook cap-3 row - 'Priced far from even',
    no letter, no stake."""
    import time
    from tests.test_phase4_browser import offer
    sleeper.update(at=time.time(), offers=[offer('vargo', 'Halcyon', 38.5, over=1.35, under=1.35),
                                           offer('brandr', 'Norrland', 33.5, sid='2', over=1.35, under=1.35)])
    monkeypatch.setenv('SCOUT_DFS_SLEEPER', '1')
    c = context(browser, env, size)
    try:
        p = hub(c, env, size)
        board = p.evaluate("fetch('/api/upgrade/board?sport=cs2').then(r=>r.json())")
        ud = next(r['scout'] for r in board['records'] if r['player']['name'] == 'vargo' and r['offer']['platform'] == 'underdog' and r['offer']['line'] == 38.5)
        assert ud['grade']                                                         # the Underdog row keeps its letter
        in_sheet(p, '#hub-platform [data-hub="book"][data-id="sleeper"]').click(); close_sheet(p)
        p.wait_for_function("[...document.querySelectorAll('#hub-rows tr[data-record]')].length===2", timeout=20000)
        v = p.locator('#hub-rows tr[data-record]', has_text='vargo').first
        row = v.inner_text()
        # CS2 board reads carry one side's chance only: a held extra-book row's Grader cell is empty, as a cap-3 sportsbook row's
        # (NBA / NFL reads carry both chances: the cell shows them with "Priced far from even")
        assert f">{ud['grade']}<" not in v.inner_html() and 'Stake' not in row and 'Lean' not in row
        v.locator('.h-add').click()
        p.wait_for_selector('#hub-card:not([hidden]) #hub-detail .h-extra-detail')
        dec = p.locator('#hub-decision').inner_text()
        assert 'Stake' not in dec and 'null' not in dec and 'undefined' not in dec
        assert 'Priced far from even' in p.locator('#hub-card').inner_text()
        assert p.locator('#hub-slip-count').inner_text() == '0'
        for w in ('unconfirmed', 'beta', 'pending'):
            assert w not in (row + dec).lower()
        no_h_scroll(p)
        shot(p, 'board_sleeper_held', size)
        assert not p.errors
    finally:
        c.close()
