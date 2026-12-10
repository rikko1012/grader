"""qa-health-1210 in a real browser at 1440 and 390 (real Handler + fixtures, no network).

health-4  the Record page never asks for a Dota record (the server keeps none: a 404 and a Retry that could never work)
health-6  an extra book reads only the sport tab on screen (a DraftKings click on NFL also pulled the 16.5 MB NBA board)
health-1  a book whose lines are past their freshness limit says since when ("Sleeper · checked N min ago"), never an empty tab
"""
import json
import time

import pytest

from tests.test_phase4_browser import sleeper, page, lines_read  # noqa: F401
from tests.test_upgrade_browser import in_sheet, close_sheet, browser, env, context, open_page, DESK, PHONE  # noqa: F401


def _dota_board(monkeypatch):
    from tests.test_workspace_dota import feed
    import workspace_dota as dota
    monkeypatch.setenv('SCOUT_DOTA_ENABLED', '1')
    records = dota.normalize(feed(), time.time())
    body = json.dumps({'sport': 'dota', 'records': records, 'feeds': {}, 'platforms': {'prizepicks': {'label': 'PrizePicks', 'kind': 'pickem'}}}).encode()
    snap = {'at': time.time(), 'body': body, 'index': {('prizepicks', r['offer']['offer_id']): r for r in records}, 'histories': {}}
    dota._SNAP = snap
    monkeypatch.setattr(dota, 'snapshot', lambda *a: snap)


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_record_never_asks_for_a_dota_record(browser, env, monkeypatch, size):
    _dota_board(monkeypatch)
    c = context(browser, env, size)
    try:
        p = open_page(c, env, '/#all-sports', size)
        asked, bad = [], []
        p.on('request', lambda r: asked.append(r.url) if '/api/upgrade/results' in r.url or '/api/upgrade/stated' in r.url else None)
        p.on('response', lambda r: bad.append((r.status, r.url)) if '/api/upgrade/' in r.url and r.status >= 400 else None)
        p.locator('[data-hub="sport"][data-id="dota"]').wait_for(timeout=30000)          # Dota is one of this member's sports
        p.locator(('.h-tabbar' if size == PHONE else '.h-sidebar') + ' [data-id=record]').click()
        p.wait_for_selector('.h-record-card', timeout=30000)
        p.wait_for_function("!document.querySelector('#hub-record-body').textContent.includes('Loading the saved record')", timeout=30000)
        body = p.locator('#hub-record-body').inner_text()
        assert 'Record unavailable' not in body and 'Dota' not in body
        assert not [u for u in asked if 'sport=dota' in u]
        assert not [b for b in bad if 'results' in b[1]], bad
        opts = p.locator('#hub-record-sport option').evaluate_all('os=>os.map(o=>o.value)')
        assert 'dota' not in opts and 'soccer' not in opts and 'tennis' not in opts and 'cs2' in opts
        assert ' 1 picks' not in body
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_extra_book_reads_only_the_sport_on_screen(browser, env, sleeper, size):  # noqa: F811
    c = context(browser, env, size)
    try:
        p = page(c, env)
        boards = []
        p.on('request', lambda r: boards.append(r.url) if '/api/upgrade/book-board' in r.url else None)
        lines_read(p, '/')                                                            # the CS2 tab
        in_sheet(p, '#hub-platform [data-hub="book"][data-id="sleeper"]').click(); close_sheet(p)
        p.wait_for_function("[...document.querySelectorAll('#hub-rows tr[data-record]')].length===2", timeout=20000)
        assert boards and all('sport=cs2' in u for u in boards), boards              # not LoL (Sleeper lists it, no count yet)
        assert 'vargo' in p.locator('#hub-rows').inner_text()
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_stale_book_says_since_when(browser, env, sleeper, size):  # noqa: F811
    import server
    c = context(browser, env, size)
    try:
        p = page(c, env)
        lines_read(p, '/')                                                            # a good count first: the chip shows
        sleeper['at'] = time.time() - 1800                                            # then its feed goes past its limit (900 s)
        server._RESULTS.clear()
        in_sheet(p, '#hub-platform [data-hub="book"][data-id="sleeper"]').click(); close_sheet(p)
        # rel-1210b: said once - on the empty tab (boards-3 / books-3), the banner above steps aside while the board is empty
        p.wait_for_function("document.querySelector('#hub-empty') && !document.querySelector('#hub-empty').hidden && document.querySelector('#hub-empty').textContent.includes('freshness limit')", timeout=20000)
        text = p.locator('#hub-empty').inner_text()
        assert 'freshness limit' not in p.locator('#hub-health').inner_text()
        assert 'Sleeper · checked 30 min ago' in text or 'Sleeper · checked 31 min ago' in text, text   # a slow CI page may cross a minute
        assert 'until the next good read' in text
        assert not any(w in text for w in ('undefined', 'NaN', 'null')), text
        assert not any(w in text.lower() for w in ('unconfirmed', 'beta', 'coming soon', 'line moved')), text
        assert p.locator('#hub-rows tr[data-record]').count() == 0
        assert not p.errors
    finally:
        c.close()
