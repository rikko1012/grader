"""Codex 2026-12-03 decisions 2 and 3 on the member page: a fresh, empty PrizePicks Dota feed shows no 'Source updates' line (a stale
one still does), and a fantasy-point card says 'History unavailable for this scoring format' instead of the saved-summary sentence
(a kills card keeps today's sentence). Real Handler, fixture data only, board built by workspace_dota._build under fakes."""
import json
import time

import pytest

import server
import workspace_dota as dota
import dota_underdog as du
from tests.test_upgrade_browser import browser, env, context, DESK, PHONE  # noqa: F401
from tests.test_workspace_dota import feed
from tests.test_workspace_dota_ud import isolated, join_ud_threads, one_line, ud_loaded  # noqa: F401
from tests.test_workspace_dota_feed import empty_pp, saved_board, UNAVAILABLE

OLD = 'The counts above come from its saved board summary.'


def serve(monkeypatch, build=True):
    if build:
        dota._build()
        join_ud_threads()
        dota._build()
    snap = dota._SNAP
    monkeypatch.setattr(dota, 'snapshot', lambda *a: snap)
    return snap


def page_for(browser, env, size, ui_next=False):
    c = context(browser, env, size)
    if ui_next:
        c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": env.url}])
    page = c.new_page()
    page.goto(env.url + '/#/board?sport=dota')
    page.locator('[data-hub="sport"][data-id="dota"]').wait_for(timeout=15000)
    page.locator('[data-hub="sport"][data-id="dota"]').click()
    return c, page


def sources(page):
    page.wait_for_timeout(600)
    return page.evaluate("(document.getElementById('hub-sources')||{}).innerText||''") + ' | ' + page.locator('body').inner_text()


@pytest.mark.parametrize('ui_next', [False, True], ids=['legacy', 'next'])
@pytest.mark.parametrize('size', [DESK, PHONE], ids=['desk', 'phone'])
def test_fresh_empty_prizepicks_beside_underdog_shows_no_source_banner(browser, env, monkeypatch, size, ui_next):
    monkeypatch.setenv('SCOUT_DOTA_ENABLED', '1')
    saved_board(monkeypatch, empty_pp(), age_min=5)
    ud_loaded(one_line(name='UdGamer'))
    snap = serve(monkeypatch)
    assert json.loads(snap['body'])['feeds']['prizepicks']['state'] == 'ok'
    c, page = page_for(browser, env, size, ui_next)
    try:
        page.locator('.h-player').filter(has_text='UdGamer').first.wait_for(timeout=10000)
        text = sources(page)
        assert 'Source updates' not in text and 'did not complete' not in text, text[:400]
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE], ids=['desk', 'phone'])
def test_fresh_empty_prizepicks_only_board_is_not_an_error(browser, env, monkeypatch, size):
    monkeypatch.setenv('SCOUT_DOTA_ENABLED', '1')
    monkeypatch.setenv('SCOUT_DOTA_UD', '0')
    saved_board(monkeypatch, empty_pp(), age_min=5)
    serve(monkeypatch)
    # An empty verified tab now returns to All. Exercise the direct link rather
    # than waiting for a tab that must disappear once the request completes.
    c = context(browser, env, size)
    page = c.new_page()
    try:
        with page.expect_response(lambda r: '/api/upgrade/board?' in r.url and 'sport=dota' in r.url, timeout=15000) as data:
            page.goto(env.url + '/#/board?sport=dota')
        assert data.value.status == 200 and data.value.json()['records'] == []
        page.wait_for_function("!location.hash.includes('sport=dota')", timeout=15000)
        page.locator('[data-hub="sport"][data-id="all"]').wait_for(timeout=10000)
        assert page.locator('[data-hub="sport"][data-id="dota"]:visible').count() == 0
        text = sources(page)
        assert 'Source updates' not in text and 'did not complete' not in text and 'could not' not in text, text[:400]
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK], ids=['desk'])
def test_stale_empty_prizepicks_still_shows_the_source_banner(browser, env, monkeypatch, size):
    monkeypatch.setenv('SCOUT_DOTA_ENABLED', '1')
    saved_board(monkeypatch, empty_pp(), age_min=45)
    ud_loaded(one_line(name='UdGamer'))
    serve(monkeypatch)
    c, page = page_for(browser, env, size)
    try:
        page.locator('.h-player').filter(has_text='UdGamer').first.wait_for(timeout=10000)
        text = sources(page)
        assert 'Source updates' in text and 'PrizePicks' in text, text[:400]
    finally:
        c.close()


def _card(page, name, stat):
    page.locator('#hub-table tr[data-record]').filter(has_text=name).filter(has_text=stat).locator('.h-player').first.click()
    page.locator('#hub-card-title').wait_for(timeout=10000)
    page.wait_for_timeout(600)
    return page.locator('#hub-card').inner_text()


@pytest.mark.parametrize('ui_next', [False, True], ids=['legacy', 'next'])
@pytest.mark.parametrize('size', [DESK, PHONE], ids=['desk', 'phone'])
def test_fantasy_card_says_history_unavailable_and_kills_card_is_unchanged(browser, env, monkeypatch, size, ui_next):
    # dota-cards-1203: Underdog's fantasy scoring is now owner-confirmed, so its card shows a real history with SCOUT_DOTA_CARD_DATA
    # on (tests/test_dota_cards_browser.py). This test keeps the card before that release: SCOUT_DOTA_CARD_DATA=0.
    monkeypatch.setenv('SCOUT_DOTA_CARD_DATA', '0')
    monkeypatch.setenv('SCOUT_DOTA_ENABLED', '1')
    saved_board(monkeypatch, feed(), age_min=5)
    ud_loaded(one_line(name='FanGuy', stat=('fantasy_points_on_games_1_2', 'Fantasy Points in Games 1+2')))
    serve(monkeypatch)
    c, page = page_for(browser, env, size, ui_next)
    try:
        page.locator('.h-player').filter(has_text='FanGuy').first.wait_for(timeout=10000)
        card = _card(page, 'FanGuy', 'Fantasy Points')
        assert 'Fantasy Points' in page.locator('#hub-card-title').inner_text()
        assert UNAVAILABLE in card and OLD not in card, card[:900]
        assert 'undefined' not in card and 'NaN' not in card
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+2')
        page.goto(env.url + '/#/board?sport=dota')
        page.reload()
        page.locator('[data-hub="sport"][data-id="dota"]').wait_for(timeout=15000)
        page.locator('[data-hub="sport"][data-id="dota"]').click()
        page.locator('.h-player').filter(has_text='Player').first.wait_for(timeout=10000)
        card = _card(page, 'Player', 'Kills')                    # the PrizePicks kills row, no matched history: today's sentence
        assert OLD in card and UNAVAILABLE not in card, card[:900]
    finally:
        c.close()
