"""Audit 2026-11-05 esports group in a real browser at 1440 and 390 (real Handler + isolated fixtures; no network).
B1: an Underdog row's age is the time since Grader's read. A2/B4: a Sleeper line at a different line shows Grader's chance at that line
(from the saved distribution, no letter), hit rates at its own line, and opens the full research card (Overview, Lines, Stats, Ask).
Set AUDIT_SHOTS=<folder> to keep screenshots."""
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import book_providers as bp
import server
import underdog
import workspace_books as wb
from tests.test_audit_esports_1105 import _cs2_row
from tests.test_phase4_browser import offer, lines_read, page, SHOWN_BOOKS
from tests.test_upgrade_browser import in_sheet, close_sheet, browser, env, context, no_h_scroll, DESK, PHONE  # noqa: F401

SHOTS = Path(os.environ['AUDIT_SHOTS']) if os.environ.get('AUDIT_SHOTS') else None


def shot(p, name, size):
    if SHOTS:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.screenshot(path=str(SHOTS / f"{name}_{size['width']}.png"))


@pytest.fixture
def setup(env, monkeypatch):
    bp.reset(); wb.reset()
    monkeypatch.setattr(bp, 'start', lambda d: False)
    monkeypatch.setenv('SCOUT_UI_V3', '0')  # Preserve the legacy card and table checks below.
    monkeypatch.setenv('SCOUT_BOOK_SLEEPER', '1')
    monkeypatch.setenv('SCOUT_BOARD_H2H', '1')
    row = _cs2_row(41.0, 6.0, 38.5)
    for bk in ('underdog', 'prizepicks'):
        x = env.by('vargo', bk)
        x.update(p=row['p'], side=row['side'], model_outcomes=row['model_outcomes'])
        server.BOARD[x['id']] = {'dist': row['dist'], 'perf_on': True}
    old = (datetime.now(timezone.utc) - timedelta(hours=32)).isoformat(timespec='seconds')
    for r in env.rows:                       # B1: Underdog changed these lines 32 h ago; Grader read them just now
        if r['book'] == 'underdog':
            r['updated_at'] = old
            r['seen_at'] = underdog.stamp()
    bp.state('sleeper').update(at=time.time(), offers=[offer('vargo', 'Halcyon', 37.5), offer('brandr', 'Norrland', 34.5, sid='2')])
    yield env
    bp.reset(); wb.reset()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_underdog_row_age_is_since_scouts_read(browser, setup, size):
    c = context(browser, setup, size)
    try:
        p = page(c, setup)
        lines_read(p, '/')
        in_sheet(p, '#hub-platform [data-hub="book"][data-id="underdog"]').click(); close_sheet(p)
        p.wait_for_function("[...document.querySelectorAll('#hub-rows tr[data-record]')].length>0", timeout=20000)
        chips = p.locator('#hub-rows .h-c-line small').all_inner_texts()
        assert chips and all(t.startswith('UD') for t in chips)
        assert not any('32h' in t for t in chips), chips                      # the read time, not Underdog's change time
        no_h_scroll(p)
        shot(p, 'b1_underdog_board', size)
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_sleeper_line_has_chance_hits_and_the_full_card(browser, setup, size):
    c = context(browser, setup, size)
    try:
        p = page(c, setup)
        lines_read(p, '/')
        p.wait_for_function(f"{SHOWN_BOOKS}.includes('sleeper')", timeout=20000)
        in_sheet(p, '#hub-platform [data-hub="book"][data-id="sleeper"]').click(); close_sheet(p)
        p.wait_for_function("[...document.querySelectorAll('#hub-rows tr[data-record]')].length===2", timeout=20000)
        v = p.locator('#hub-rows tr[data-record]', has_text='vargo').first
        b = p.locator('#hub-rows tr[data-record]', has_text='brandr').first
        p.wait_for_function("""()=>{const r=[...document.querySelectorAll('#hub-rows tr[data-record]')].find(t=>t.innerText.includes('vargo'));
                                    return r&&!r.querySelector('.h-s-l5 .h-hit.empty')&&!r.querySelector('.h-s-l5 .h-hit-wait');}""", timeout=20000)
        vt = v.inner_text()
        assert 'Chance at this line' in vt and 'Lean' not in vt                # Grader's chance at 37.5, no letter
        # follow-up 2026-11-06: the row label is whole (never cut) and the sort menu names the order on screen (no edges here)
        lab = v.locator('.h-line-chance')
        assert lab.evaluate('e => e.scrollWidth <= e.clientWidth + 1 && getComputedStyle(e).textOverflow !== "ellipsis"')
        assert lab.get_attribute('title') == 'Grader’s chance at this line'
        assert p.locator('#hub-sort').input_value() == 'start' and p.locator('#hub-sort-note').inner_text().strip() == ''
        assert v.locator('.h-s-l5 .h-hit').inner_text() != '—' and v.locator('.h-s-l20 .h-hit').inner_text() != '—'
        assert b.locator('.h-s-l5 .h-hit').inner_text() != '—'                 # same-line row: L5 / L20 too, not only the saved L10
        no_h_scroll(p)
        shot(p, 'a2_sleeper_board', size)
        v.locator('.h-add').click()                                             # Info -> the full research card
        p.wait_for_selector('#hub-card:not([hidden]) #hub-detail .h-extra-detail')
        d = p.locator('#hub-detail')
        assert 'Sleeper · 37.5' in d.inner_text() and 'chance at this line' in d.inner_text()
        d.locator('.h-history-chart').wait_for()  # The line may arrive before its game log.
        assert p.locator('#hub-detail [role="tab"]').all_inner_texts()[:1] and d.locator('.h-history-chart').count() == 1
        assert 'View only' in p.locator('#hub-decision').inner_text() and p.locator('#hub-decision [data-hub="detail-add"]').count() == 0
        no_h_scroll(p)
        shot(p, 'a2_sleeper_card', size)
        p.locator('#hub-detail [data-hub="card-tab"][data-id="lines"]').click()
        assert 'Sleeper' in d.inner_text() and 'Underdog' in d.inner_text()
        p.locator('#hub-detail [data-hub="card-tab"][data-id="stats"]').click()
        p.locator('#hub-detail [data-hub="card-tab"][data-id="ask"]').click()
        assert d.locator('form, details, p').count() > 0
        shot(p, 'a2_sleeper_card_ask', size)
        assert p.locator('#hub-slip-count').inner_text() == '0'
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_sleeper_current_card_keeps_its_own_line_through_research(browser, setup, size, monkeypatch):
    """Use the visible member controls. The old tabs still exist for the layout 3 handlers."""
    from tests.test_ui_v3_player_browser import hltv_fixture
    import hltv
    hltv_fixture(monkeypatch)
    # Setting two games to exactly 38 instead of 30 makes an accidental
    # jump to Underdog 38.5 observable. Only Sleeper 37.5 clears 8 of 10.
    for promo in setup.rows:
        if promo.get("odds_type") in ("goblin", "demon"):
            promo.update(grade=None, model_grade=None, units=0., under_available=False)
    recent = hltv.recent_series
    def varied(*args, **kwargs):
        return [dict(game, kills=19) if game["match_id"] in ("hltv-3", "hltv-8") else game
                for game in recent(*args, **kwargs)]
    monkeypatch.setattr(hltv, 'recent_series', varied)
    monkeypatch.setenv('SCOUT_UI_V3', '1')
    monkeypatch.setenv('SCOUT_CARD_LAYOUT', '3')
    monkeypatch.setenv('SCOUT_GENIE', '1')
    monkeypatch.setenv('SCOUT_GENIE_AI', '0')
    c = context(browser, setup, size)
    c.add_init_script("try { localStorage.setItem('scout-tour-v1', 'seen') } catch(e) {}")
    c.route("**/*", lambda r: r.continue_() if r.request.url.startswith(setup.url + '/') else r.abort())
    try:
        p = page(c, setup)
        lines_read(p, '/')
        p.wait_for_function(f"{SHOWN_BOOKS}.includes('sleeper')", timeout=20000)
        pill = p.locator('#hub-platform [data-id="sleeper"]')
        if pill.is_visible():
            pill.click()
        else:
            p.locator('.rx-book-list').click()
            p.locator('dialog[open] .rx-book-menu [data-rid="sleeper"]').click()
        p.wait_for_selector('#hub-platform [data-id="sleeper"][aria-pressed="true"]', state='attached')
        p.wait_for_function("document.querySelectorAll('#hub-rows tr[data-record]').length === 2")
        v = p.locator('#hub-rows tr[data-record]', has_text='vargo').first
        b = p.locator('#hub-rows tr[data-record]', has_text='brandr').first
        for row, win in ((v, 'l5'), (v, 'l20'), (b, 'l5')):
            sample = row.locator(f':is(.h-s-{win},.pc-w-{win}) .h-hit:not(.empty,.h-hit-wait):visible').first
            sample.wait_for()
            assert sample.inner_text() not in ('', '—')
        assert 'Chance at this line' in v.inner_text() and 'Lean' not in v.inner_text()
        no_h_scroll(p)
        shot(p, 'sleeper_current_board', size)
        v.locator('.h-add').click()
        card = p.locator('#hub-card:not([hidden]) #hub-detail.v3p-l3')
        panel = card.locator('#hub-card-body')
        results = card.locator('.v3p-top2 .v3p-c2:not(.is-loading)')
        results.wait_for()
        assert 'Over 37.5' in results.inner_text() and '8/10' in results.inner_text()
        decision = card.locator('#hub-decision')
        assert '72.0%' in decision.inner_text() and 'Sleeper 37.5' in decision.inner_text()
        assert 'View only' in decision.inner_text() and not decision.locator('[data-hub="detail-add"]').count()
        tabs = card.locator('.v3p-tabs3')
        assert tabs.locator('[data-v3p-tab="results"][aria-selected="true"]').is_visible()
        shot(p, 'sleeper_current_open', size)
        for tab in ('lines', 'stats', 'ask', 'results'):
            tabs.locator(f'[data-v3p-tab="{tab}"]').click()
            tabs.locator(f'[data-v3p-tab="{tab}"][aria-selected="true"]').wait_for()
            if tab == 'lines':
                # Check both the comparison above the tabs and the exact selectable offer.
                table = card.locator(':scope > .v3p-lines')
                table.wait_for()
                assert all(s in table.inner_text() for s in ('Sleeper', '37.5', '1.80x', '1.76x', 'Underdog', '38.5'))
                shop = panel.locator('.h-line-shop table[data-books="many"]')
                selected = shop.locator('tr.is-selected')
                selected.locator('[data-hub="detail-line"][aria-pressed="true"]').wait_for()
                assert all(s in selected.inner_text() for s in ('Sleeper', '37.5', '1.80', '1.76', '72.0%'))
                assert '38.5' in shop.locator('tr', has_text='Underdog').inner_text()
                assert shop.evaluate('t=>t.parentElement.scrollWidth <= t.parentElement.clientWidth+1')
                if size['width'] <= 390:
                    assert selected.evaluate("""r => {
                       const [book, over, under, grade, age] = [...r.cells].map(c=>c.getBoundingClientRect());
                       return over.top >= book.bottom && under.left >= over.right &&
                          grade.top >= Math.max(over.bottom,under.bottom) && age.left >= book.right;
                    }""")
            elif tab == 'stats':
                stats = panel.locator('.h-stat-library')
                stats.wait_for()
                assert 'Mirage' in stats.inner_text() and '20.8' in stats.inner_text()
                assert 'HLTV stats did not load' not in panel.inner_text()
            elif tab == 'ask':
                panel.locator('#hub-ask-q').fill('How often did it hit in the last 10?')
                panel.locator('#hub-ask button[type=submit]').click()
                panel.locator('#hub-ask').get_by_text('8 of 10', exact=False).first.wait_for()
                reply = panel.locator('#hub-ask').inner_text()
                assert all(s in reply for s in ('vargo', 'Over 37.5', '8 of 10', 'Sleeper')) and '38.5' not in reply
            else:
                results.wait_for()
                assert 'Over 37.5' in results.inner_text() and '8/10' in results.inner_text()
            assert 'View only' in decision.inner_text() and not decision.locator('[data-hub="detail-add"]').count()
            no_h_scroll(p)
            shot(p, 'sleeper_current_' + tab, size)
        assert p.locator('#hub-slip-count').inner_text() == '0'
        assert not p.errors, p.errors
    finally:
        c.close()
