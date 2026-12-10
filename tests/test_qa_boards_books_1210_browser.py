"""qa-boards-1210 boards-3 in a real browser (1440 and 390): an extra book whose feed went stale after a good read kept its last count
on the chip ("BV 609") while its tab listed nothing, and the empty tab said "4,101 lines hidden by filters" with Clear filters (the
other apps' lines counted against the book toggle). Now: a kept count is unknown (no chip unless the member chose the book); a chosen
book's empty tab says the feed's own reason once (no filters sentence, no duplicate banner); the chip of the open book counts the
lines its tab lists. Real Handler + isolated fixtures; no network."""
import time

import pytest

from tests.test_phase4_browser import sleeper, page, lines_read, SHOWN_BOOKS  # noqa: F401
from tests.test_upgrade_browser import browser, env, ctx, context, in_sheet, close_sheet, DESK, PHONE  # noqa: F401


def refresh(p):
    with p.expect_response(lambda r: '/api/upgrade/book-lines' in r.url, timeout=30000):
        p.locator('[data-hub="refresh"]').first.click()
    p.wait_for_timeout(400)


def test_kept_count_of_a_stale_book_shows_no_chip(ctx, env, sleeper):  # noqa: F811
    import server
    p = page(ctx, env)
    lines_read(p, '/#all-sports')
    p.wait_for_function(f"{SHOWN_BOOKS}.includes('sleeper')", timeout=20000)        # a good read: the book and its count
    sleeper['at'] = time.time() - 3600                                              # then its feed goes stale
    server._RESULTS.clear()
    refresh(p)
    lines = p.evaluate("fetch('/api/upgrade/book-lines').then(r=>r.json())")
    assert lines['books'].get('sleeper', {}).get('cs2') == 2 and 'cs2' in lines.get('kept', {}).get('sleeper', []), lines   # the count stands, named
    p.wait_for_function(f"!{SHOWN_BOOKS}.includes('sleeper')", timeout=20000)       # ... but no chip offers a tab it cannot fill
    sleeper['at'] = time.time()                                                     # lines return: so does the book
    server._RESULTS.clear()
    refresh(p)
    p.wait_for_function(f"{SHOWN_BOOKS}.includes('sleeper')", timeout=20000)
    assert not p.errors, p.errors


@pytest.mark.parametrize('size', [DESK, PHONE], ids=['1440', '390'])
def test_chosen_book_with_a_stale_feed_says_why_once(browser, env, sleeper, size):  # noqa: F811
    import server
    c = context(browser, env, size)
    try:
        p = page(c, env)
        lines_read(p, '/#all-sports')
        p.wait_for_function(f"{SHOWN_BOOKS}.includes('sleeper')", timeout=20000)
        in_sheet(p, '#hub-platform [data-hub="book"][data-id="sleeper"]').click(); close_sheet(p)
        p.wait_for_function("[...document.querySelectorAll('#hub-rows tr[data-record]')].length===2", timeout=20000)
        sleeper['at'] = time.time() - 3600
        server._RESULTS.clear()
        refresh(p)
        p.wait_for_function("document.querySelectorAll('#hub-rows tr[data-record]').length===0 && !document.getElementById('hub-empty').hidden", timeout=20000)
        assert p.locator('#hub-platform [data-id="sleeper"]').get_attribute('aria-pressed') == 'true'   # never moved off the chosen book
        empty = p.locator('#hub-empty').inner_text()
        assert 'freshness limit' in empty and 'until the next good read' in empty, empty   # rel-1210b: health-1's words, said once
        assert 'hidden by' not in empty and 'Clear filters' not in empty, empty
        assert 'freshness limit' not in p.locator('#hub-health').inner_text()                     # said once
        assert not p.errors, p.errors
    finally:
        c.close()



def test_by_game_on_a_chosen_stale_book_says_why(ctx, env, sleeper):  # noqa: F811
    """rel-1210b review: By game on an extra book's tab said "2 games hidden by filters" (the All board's games) and no reason at all -
    the banner steps aside while the board is empty and #hub-empty is not on screen in By game. Now By game says the book's own reason."""
    import server
    p = page(ctx, env)
    lines_read(p, '/#all-sports')
    p.wait_for_function(f"{SHOWN_BOOKS}.includes('sleeper')", timeout=20000)
    in_sheet(p, '#hub-platform [data-hub="book"][data-id="sleeper"]').click(); close_sheet(p)
    p.wait_for_function("[...document.querySelectorAll('#hub-rows tr[data-record]')].length===2", timeout=20000)
    p.locator('#hub-board-section [data-hub="view"][data-id="games"]').click()
    p.wait_for_function("!document.getElementById('hub-games-body').hidden && document.querySelectorAll('#hub-games-body .h-game-card').length>0", timeout=20000)
    sleeper['at'] = time.time() - 3600
    server._RESULTS.clear()
    refresh(p)
    p.wait_for_function("document.getElementById('hub-games-body').innerText.includes('freshness limit')", timeout=20000)
    body = p.locator('#hub-games-body').inner_text()
    assert 'until the next good read' in body and 'hidden by' not in body and 'Clear filters' not in body, body
    assert 'freshness limit' not in p.locator('#hub-health').inner_text()          # said once
    assert p.locator('#hub-platform [data-id="sleeper"]').get_attribute('aria-pressed') == 'true'
    assert not p.errors, p.errors
