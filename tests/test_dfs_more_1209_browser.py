"""dfs-2 in a real browser at 1440 and 390: the Splash tab's same-line row shows the Underdog row's letter and stake; a row whose
Grader side Splash itself prices above 65% shows cap-3's hold (no letter, no stake); the banner states the hold; nothing reaches a
slip. Real Handler + fixtures (the test board is CS2, so Splash lists CS2 here); no network. PHASE4_SHOTS=<folder> keeps shots."""
import time

import pytest

import book_providers as bp
import workspace_books as wb
from tests.test_phase4_browser import hub, shot  # noqa: F401
from tests.test_upgrade_browser import in_sheet, close_sheet, browser, env, ctx, context, open_page, no_h_scroll, DESK, PHONE  # noqa: F401


def offer(name, team, line, over, under, sid):
    now = time.time()
    return {"provider": "splash", "book": "splash", "sport": "cs2", "raw_stat": "kills", "stat": "kills", "period": "maps12", "subject_id": sid,
            "player": name, "player_norm": bp.norm(name), "team": team, "team_norm": bp.norm(team), "game_id": "g", "line": line,
            "over": {"offered": True, "payout": None, "price": over}, "under": {"offered": True, "payout": None, "price": under},
            "source_at": None, "observed_at": now}


@pytest.fixture
def splash(monkeypatch):
    bp.reset(); wb.reset()
    monkeypatch.setattr(bp, 'start', lambda d: False)
    for k in ('SCOUT_BOOK_SPLASH', 'SCOUT_DFS_SPLASH'):
        monkeypatch.setenv(k, '1')
    p = bp.providers()['splash']
    monkeypatch.setitem(p, 'sports', ['cs2', 'nba', 'nfl'])
    monkeypatch.setitem(p, 'match', None)
    st = bp.state('splash')
    # vargo: near even (graded); brandr: both sides priced 70% by Splash itself (held whatever Grader's side)
    st.update(at=time.time(), offers=[offer('vargo', 'Halcyon', 38.5, 0.5, 0.5, '1'), offer('brandr', 'Norrland', 33.5, 0.7, 0.7, '2')])
    yield st
    bp.reset()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_splash_tab_grades_same_line_rows_and_holds_a_side_priced_past_65(browser, env, splash, size):
    c = context(browser, env, size)
    try:
        p = hub(c, env, size)
        board = p.evaluate("fetch('/api/upgrade/board?sport=cs2').then(r=>r.json())")
        ud = {r['player']['name']: r['scout'] for r in board['records'] if r['offer']['platform'] == 'underdog'}
        in_sheet(p, '#hub-platform [data-hub="book"][data-id="splash"]').click(); close_sheet(p)
        p.wait_for_function("[...document.querySelectorAll('#hub-rows tr[data-record]')].length===2", timeout=20000)
        health = p.locator('#hub-health').text_content().lower()
        assert 'graded with the same model' in health and 'more than a 65% chance gets no letter or stake' in health
        v = p.locator('#hub-rows tr[data-record]', has_text='vargo').first.inner_text()
        assert ud['vargo']['grade'] and ud['vargo']['grade'] in v
        b = p.locator('#hub-rows tr[data-record]', has_text='brandr').first
        if ud['brandr'].get('grade'):
            assert ud['brandr']['grade'] not in b.inner_text().split('\n')
        b.locator('.h-add').click()
        p.wait_for_selector('#hub-card:not([hidden]) #hub-detail .h-extra-detail')
        dec = p.locator('#hub-decision').inner_text()
        assert 'Stake' not in dec and p.locator('#hub-decision [data-hub="detail-add"]').count() == 0
        assert p.locator('#hub-slip-count').inner_text() == '0'
        no_h_scroll(p)
        shot(p, 'board_splash_held', size)
        assert not p.errors
    finally:
        c.close()


@pytest.fixture
def epick(monkeypatch):
    bp.reset(); wb.reset()
    monkeypatch.setattr(bp, 'start', lambda d: False)
    for k in ('SCOUT_BOOK_EPICK', 'SCOUT_DFS_EPICK'):
        monkeypatch.setenv(k, '1')
    p = bp.providers()['epick']
    monkeypatch.setitem(p, 'sports', ['cs2', 'nba', 'nfl'])
    monkeypatch.setitem(p, 'match', None)
    st = bp.state('epick')
    # vargo: both sides listed with NO price after ProphetX's fee (held); brandr: after-fee prices near even (graded)
    v, b = offer('vargo', 'Halcyon', 38.5, None, None, '1'), offer('brandr', 'Norrland', 33.5, 1.9, 1.9, '2')
    for o in (v, b):
        o.update(provider='epick', book='epick')
    st.update(at=time.time(), offers=[v, b])
    yield st
    bp.reset()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_epick_side_listed_without_an_after_fee_price_is_held_and_prints_no_null(browser, env, epick, size):
    """Review fix (2026-12-09): an EPICK side the exchange lists with no after-fee price is offered with no price - the tab and
    the card show it as listed, never "null" / "NaN" / "undefined", and its letter is held."""
    c = context(browser, env, size)
    try:
        p = hub(c, env, size)
        board = p.evaluate("fetch('/api/upgrade/board?sport=cs2').then(r=>r.json())")
        ud = {r['player']['name']: r['scout'] for r in board['records'] if r['offer']['platform'] == 'underdog'}
        in_sheet(p, '#hub-platform [data-hub="book"][data-id="epick"]').click(); close_sheet(p)
        p.wait_for_function("[...document.querySelectorAll('#hub-rows tr[data-record]')].length===2", timeout=20000)
        rows = p.locator('#hub-rows').inner_text()
        assert not any(w in rows for w in ('null', 'NaN', 'undefined')), rows
        v = p.locator('#hub-rows tr[data-record]', has_text='vargo').first
        if ud['vargo'].get('grade'):
            assert ud['vargo']['grade'] not in v.inner_text().split('\n')
        v.locator('.h-add').click()
        p.wait_for_selector('#hub-card:not([hidden]) #hub-detail .h-extra-detail')
        card = p.locator('#hub-card').inner_text()
        assert not any(w in card for w in ('null', 'NaN', 'undefined')), card
        assert 'Listed' in card and 'Stake' not in p.locator('#hub-decision').inner_text()
        no_h_scroll(p)
        shot(p, 'board_epick_unpriced', size)
        assert not p.errors
    finally:
        c.close()
