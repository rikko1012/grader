"""Exercise the actual V3 queues while a phone or desktop board changes under delayed reads."""
import time
from collections import Counter, defaultdict
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_cards_1223_browser import odds, v3  # noqa: F401
from tests.test_member_fetch_1226_browser import until
from tests.test_upgrade_browser import browser, context, env  # noqa: F401

SPORTS = ('cs2', 'lol', 'nba', 'nfl')
ROWS = '#hub-rows tr[data-record]'


@pytest.fixture
def board(browser, v3, monkeypatch, request):
    for flag in ('SCOUT_MARKET_EDGE', 'SCOUT_BOARD_FIRST', 'SCOUT_FAST_PAGES', 'SCOUT_WORKSPACE_V2',
                 'SCOUT_RESEARCH_1220', 'UI_NEXT'):
        monkeypatch.setenv(flag, '1')
    ctx = context(browser, v3, {'width': getattr(request, 'param', 390), 'height': 844})
    ctx.route('**/*', lambda r: r.continue_() if r.request.url.startswith(v3.url + '/') else r.abort())
    page = ctx.new_page()
    page.errors = []
    page.on('pageerror', lambda e: page.errors.append(str(e)))
    now = time.time()
    boards = {}
    for i, sport in enumerate(SPORTS, 1):
        player = line(i, now, sport, game='g' + sport, event__teams=['A', 'B'], player__opponent='B',
                      offer__revision='rev' + sport, player=sport + 'name')
        boards[sport] = board_of([player], sport, board_at=stamp(now))
    calls, pending = defaultdict(list), defaultdict(list)
    held = {'market-edge', 'team-odds', 'market-tools'}

    def serve(route):
        url = urlsplit(route.request.url)
        name = url.path.rsplit('/', 1)[-1]
        sp = parse_qs(url.query).get('sport', ['cs2'])[0]
        calls[name].append(sp)
        if name == 'me':
            me = route.fetch().json()
            me['sports'] = dict.fromkeys(SPORTS, True)
            me['features'].update(card_lines=True, new_sports={}, market_tools=True)
            return route.fulfill(json=me)
        if name == 'board-first':
            return route.fulfill(json={'first': None, 'sport': sp})
        if name == 'hits':
            return route.fulfill(json={'complete': True, 'rows': {}})
        if name == 'board':
            return route.fulfill(content_type='application/json', body=boards[sp])
        if name == 'market-edge':
            offer = 'underdog|u' + str(SPORTS.index(sp) + 1)
            fav = {'side': 'over', 'p': .561, 'edge': .026, 'books': ['FanDuel', 'BetRivers']}
            doc = {'sport': sp, 'as_of': stamp(time.time() - 1), 'rows': {offer: {'fav': fav}}, 'props': {}}
        elif name == 'team-odds':
            event = next(iter(odds()['events'].values()))
            event['teams'] = ['A', 'B']
            doc = {'sport': sp, 'events': {'g' + sp: event}}
        elif name == 'research-index':
            doc = {'sport': sp, 'at': now, 'players': [], 'defense': []}
        elif name == 'market-tools':
            doc = {'as_of': stamp(now), 'sports': {}}
        elif name == 'sport-lines':
            doc = {'sport': sp, 'books': ['underdog']}
        elif name == 'more-props':
            doc = {'sport': sp, 'records': []}
        elif name == 'book-lines':
            doc = {'books': {}}
        else:
            return route.fallback()

        def finish(busy=False):
            if busy:
                return route.fulfill(status=503, json={'error': 'market_edge_unavailable'},
                                     headers={'Retry-After': '4'})
            route.fulfill(json=doc, headers={'X-Served-At': stamp(time.time())})

        if name in held:
            pending[name].append(finish)
        else:
            finish()

    def release(*names):
        for name in names:
            held.remove(name)
            while pending[name]:
                pending[name].pop()()

    def one(busy=False):
        pending["market-edge"].pop(0)(busy)
    release.price = one

    page.route('**/api/upgrade/**', serve)
    try:
        page.goto(v3.url + '/sports#/board?sport=all', wait_until='domcontentloaded')
        until(page, lambda: page.locator(ROWS).count() == 4 and len(pending['market-edge']) == 2)
        yield page, calls, release
    finally:
        ctx.close()


def search(page, text):
    page.locator('#hub-q').evaluate("""(el,value)=>{
        el.value=value;el.dispatchEvent(new Event('input',{bubbles:true}));
    }""", text)
    until(page, lambda: page.locator(ROWS).count() == (1 if text else 4))


def test_phone_narrows_while_both_queues_wait_and_restores_every_price(board):
    p, calls, release = board
    until(p, lambda: len(calls['team-odds']) == 1)
    first = calls['team-odds'][0]
    started = list(calls['market-edge'])
    search(p, first + 'name')
    release('team-odds', 'market-edge')
    until(p, lambda: '58.0%' in p.locator(ROWS).inner_text())
    if first in started:
        until(p, lambda: '56.1%' in p.locator(ROWS).inner_text())
    p.wait_for_timeout(240)
    assert calls['team-odds'] == calls['research-index'] == [first]
    assert calls['market-edge'] == started
    assert not calls['market-tools']

    # A newly matching sport can be served without having to clear the query.
    another = next(s for s in SPORTS if s not in started and s != first)
    search(p, another + 'name')
    until(p, lambda: another + 'name' in p.locator(ROWS).inner_text() and '58.0%' in p.locator(ROWS).inner_text())
    until(p, lambda: another in calls['market-edge'])
    until(p, lambda: '56.1%' in p.locator(ROWS).inner_text())
    assert calls['team-odds'] == [first, another]
    assert calls['market-edge'] == started + [another]

    search(p, '')
    until(p, lambda: p.locator('#hub-rows').inner_text().count('58.0%') == 4)
    until(p, lambda: p.locator('#hub-rows').inner_text().count('56.1%') == 4)
    for endpoint in ('board', 'market-edge', 'team-odds', 'research-index'):
        assert Counter(calls[endpoint]) == Counter(SPORTS)
    assert not calls['market-tools'] and not p.errors


def test_price_pressure_keeps_one_all_read_and_restores_every_sport(board):
    p, calls, release = board
    edge = calls["market-edge"]
    first = edge[0]
    release.price(busy=True)
    p.wait_for_timeout(300)
    assert len(edge) == 2
    release.price()
    until(p, lambda: len(edge) == 3)
    p.wait_for_timeout(200)
    assert len(edge) == 3
    release('market-edge', 'team-odds')
    until(p, lambda: len(edge) == 4)
    assert Counter(edge) == Counter(SPORTS)
    p.wait_for_function("() => document.querySelector('#hub-rows').innerText.split('56.1%').length === 5",
                        timeout=10000)
    assert Counter(edge) == Counter([*SPORTS, first])
    assert not p.errors


def test_member_search_skips_the_optional_price_pause(board):
    p, calls, release = board
    edge = calls["market-edge"]
    chosen = next(s for s in SPORTS if s not in edge)
    release.price(busy=True)
    p.wait_for_timeout(200)
    assert len(edge) == 2
    start = time.monotonic()
    search(p, chosen + 'name')
    until(p, lambda: chosen in edge)
    assert time.monotonic() - start < 2.3
    release('market-edge', 'team-odds')
    until(p, lambda: '56.1%' in p.locator(ROWS).inner_text())
    assert not p.errors


def test_team_filter_still_reads_the_full_pool_before_any_price_qualifies(board):
    p, calls, release = board
    until(p, lambda: len(calls['team-odds']) == 1)
    p.locator('.rx-actions [data-rx=filters]').first.evaluate('b=>b.click()')
    p.locator('dialog[open] [aria-label="Team price"]').select_option('favorite', timeout=4000)
    p.locator('dialog[open] [data-rx=apply]').click(timeout=4000)
    until(p, lambda: not p.locator(ROWS).count())
    release('team-odds', 'market-edge')
    until(p, lambda: p.locator('#hub-rows').inner_text().count('58.0%') == 4)
    for endpoint in ('board', 'market-edge', 'team-odds', 'research-index'):
        assert Counter(calls[endpoint]) == Counter(SPORTS)
    assert not p.errors


@pytest.mark.parametrize('board', [1280], indirect=True)
def test_desktop_board_does_not_ask_for_team_or_tool_prices_until_needed(board):
    p, calls, release = board
    release('market-edge')
    until(p, lambda: len(calls['market-edge']) == 4)
    assert Counter(calls['market-edge']) == Counter(SPORTS)
    assert not calls['team-odds'] and not calls['market-tools']
    p.evaluate("location.hash='#/ev'")
    until(p, lambda: len(calls['market-tools']) == 1)
    p.evaluate("location.hash='#/arb'")
    p.wait_for_selector('#hub-arb-section', timeout=5000)
    release('market-tools')
    p.wait_for_timeout(220)
    assert len(calls['market-tools']) == 1 and not p.errors
