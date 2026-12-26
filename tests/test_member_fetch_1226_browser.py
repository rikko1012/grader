"""Bound the work on a cold visit without sacrificing a selected tab or a manual refresh."""
import time
from collections import Counter, defaultdict
from urllib.parse import parse_qs, urlsplit

from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_upgrade_browser import browser, ctx, env  # noqa: F401

SPORTS = ('cs2', 'lol', 'nba', 'nfl', 'soccer', 'tennis')


def until(p, check):
    deadline = time.monotonic() + 10
    while not check() and time.monotonic() < deadline:
        p.wait_for_timeout(30)
    assert check()


def visit(ctx, env, monkeypatch, selected, hold):
    for flag in ('SCOUT_FAST_PAGES', 'SCOUT_BOARD_FIRST', 'SCOUT_MARKET_EDGE', 'SCOUT_WORKSPACE_V2', 'SCOUT_UI_V3'):
        monkeypatch.setenv(flag, '1')
    now = time.time()
    boards = {s: board_of([line(i, now, s)], s, board_at=stamp(now)) for i, s in enumerate(SPORTS, 1)}
    ctx.route('**/*', lambda r: r.continue_() if r.request.url.startswith(env.url + '/') else r.abort())
    p = ctx.new_page()
    p.errors = []
    p.on('pageerror', lambda e: p.errors.append(str(e)))
    calls, pending = defaultdict(list), defaultdict(list)

    def handle(route):
        url = urlsplit(route.request.url)
        key = url.path.rsplit('/', 1)[-1]
        sport = parse_qs(url.query).get('sport', ['cs2'])[0]
        calls[key].append(sport)
        if key == 'me':
            me = route.fetch().json()
            me['sports'] = dict.fromkeys(SPORTS, True)
            me['features'].update(card_lines=True, new_sports={})
            return route.fulfill(json=me)
        if key == 'board-first':
            return route.fulfill(json={'first': None, 'sport': sport})
        if key == 'hits':
            return route.fulfill(json={'complete': True, 'rows': {}})
        if key == 'board':
            response = dict(content_type='application/json', body=boards[sport])
        elif key == 'market-edge':
            response = dict(json={'sport': sport, 'as_of': stamp(now - 1), 'rows': {}, 'props': {}})
        elif key == 'sport-lines':
            response = dict(json={'sport': sport, 'books': ['underdog']})
        else:
            return route.fallback()
        if key in hold:
            pending[key].append(lambda: route.fulfill(**response))
        else:
            route.fulfill(**response)

    def release(key):
        hold.remove(key)
        while pending[key]:
            pending[key].pop()()

    p.route('**/api/upgrade/**', handle)
    p.goto(env.url + '/#/board?sport=' + selected, wait_until='domcontentloaded')
    return p, calls, pending, release


def test_cold_all_and_manual_refresh(ctx, env, monkeypatch):
    p, calls, pending, release = visit(ctx, env, monkeypatch, 'all', {'board', 'market-edge'})
    until(p, lambda: len(pending['board']) >= 2)
    p.wait_for_timeout(240)
    assert len(calls['board']) == 2 and not calls['market-edge']
    assert calls['board-first'] == ['all']
    release('board')
    until(p, lambda: len(pending['market-edge']) >= 2)
    p.wait_for_timeout(150)
    assert len(calls['market-edge']) == 2
    assert Counter(calls['board']) == Counter(SPORTS)
    release('market-edge')
    until(p, lambda: len(calls['market-edge']) >= len(SPORTS))
    for sport in ('nba', 'soccer', 'all'):
        p.locator(f'#hub-sports [data-id="{sport}"]').evaluate('el=>el.click()')
        p.wait_for_selector(f'#hub-sports [data-id="{sport}"][aria-pressed=true]', state='attached')
    p.wait_for_timeout(180)
    assert Counter(calls['board']) == Counter(calls['market-edge']) == Counter(SPORTS)
    p.locator('#u-hub .h-refresh').first.evaluate('el=>el.click()')
    until(p, lambda: len(calls['market-edge']) >= 2 * len(SPORTS))
    assert Counter(calls['board']) == Counter(calls['market-edge']) == Counter(SPORTS * 2)
    assert not p.errors


def test_direct_link_does_not_wait_for_blocked_all(ctx, env, monkeypatch):
    p, calls, pending, release = visit(ctx, env, monkeypatch, 'all', {'board'})
    until(p, lambda: len(pending['board']) >= 2)
    assert 'soccer' not in calls['board']
    p.evaluate("location.hash='#/board?sport=soccer'")
    until(p, lambda: len(pending['board']) >= 3)
    assert calls['board'][2:] == ['soccer']
    pending['board'].pop()()
    p.wait_for_selector('#hub-rows tr[data-record^="soccer|"]', state='attached')
    assert len(pending['board']) == 2
    release('board')
    until(p, lambda: len(calls['board']) >= len(SPORTS))
    assert Counter(calls['board']) == Counter(SPORTS)
    assert not p.errors


def test_inventory_waiting_for_a_slot_yields_to_all(ctx, env, monkeypatch):
    p, calls, pending, release = visit(ctx, env, monkeypatch, 'nba', {'sport-lines'})
    until(p, lambda: len(pending['sport-lines']) >= 2)
    p.wait_for_selector('#hub-rows tr[data-record^="nba|"]', state='attached')
    assert len(calls['sport-lines']) == 2
    p.evaluate("location.hash='#/board?sport=all'")
    until(p, lambda: len(calls['board']) >= len(SPORTS))
    release('sport-lines')
    p.wait_for_timeout(300)
    assert len(calls['sport-lines']) == 2
    assert Counter(calls['board']) == Counter(calls['market-edge']) == Counter(SPORTS)
    assert not p.errors


def test_temporarily_busy_does_not_block_or_replace_the_player_card(ctx, env, monkeypatch):
    monkeypatch.setenv('SCOUT_MARKET_EDGE', '1')
    ctx.route('**/*', lambda r: r.continue_() if r.request.url.startswith(env.url + '/') else r.abort())
    calls = []

    def edge(route):
        calls.append(time.monotonic())
        if len(calls) == 1:
            return route.fulfill(status=503, headers={'Retry-After': '7'}, json={'error': 'temporarily_busy'})
        return route.continue_()

    ctx.route('**/api/upgrade/market-edge?sport=cs2', edge)
    p = ctx.new_page()
    errors = []
    p.on('pageerror', lambda e: errors.append(str(e)))
    p.goto(env.url + '/#/board?sport=cs2')
    until(p, lambda: bool(calls))
    p.locator('#hub-rows .h-player').first.click()
    p.wait_for_selector('#hub-detail .h-history-chart svg', timeout=15000)
    p.locator('#hub-detail [role=tab][data-id=lines]').click()
    p.wait_for_selector('#hub-detail .h-line-shop table')
    until(p, lambda: len(calls) >= 2)
    p.wait_for_selector('#hub-detail .h-best-lines', timeout=10000)
    p.wait_for_timeout(200)
    assert len(calls) == 2 and calls[1] - calls[0] >= 6.95
    assert p.locator('#hub-detail .h-line-shop table').first.is_visible()
    assert not errors
