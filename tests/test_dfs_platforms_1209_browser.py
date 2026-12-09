"""dfs-1 in a real browser at 1440 and 390: with SCOUT_DFS_SLEEPER=1 the Sleeper tab's same-line row shows the Underdog row's letter
and its stake on the card, the banner says how the rows are graded, and nothing reaches a slip. Real Handler + fixtures; no network.
Set PHASE4_SHOTS=<folder> to keep screenshots."""
import pytest

from tests.test_phase4_browser import hub, shot, sleeper  # noqa: F401
from tests.test_upgrade_browser import in_sheet, close_sheet, browser, env, ctx, context, open_page, no_h_scroll, DESK, PHONE  # noqa: F401


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_sleeper_tab_rows_carry_the_pickem_rows_letter_and_stake(browser, env, sleeper, monkeypatch, size):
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
        assert f"Stake {ud['units']:g}U" in dec.replace('.0U', 'U') or f"Stake {ud['units']}U" in dec
        assert p.locator('#hub-decision [data-hub="detail-add"]').count() == 0     # still never added to a slip
        assert p.locator('#hub-slip-count').inner_text() == '0'
        no_h_scroll(p)
        shot(p, 'board_sleeper_graded', size)
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_sleeper_side_priced_past_65_shows_the_sportsbook_hold(browser, env, sleeper, monkeypatch, size):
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
