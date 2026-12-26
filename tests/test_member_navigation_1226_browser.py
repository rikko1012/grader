"""A member switches apps, leagues and tabs. Only local test data is served."""
import re
import time
from urllib.parse import parse_qs, urlsplit

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_ui_v3_board_browser import ROW


def prepare(p):
    now = time.time()
    data = {
        'nba': [
            line(1, now, stat='pp_f', market__stat_label='Fantasy Score', book='prizepicks'),
            line(2, now, stat='ud_f', market__stat_label='Fantasy Points'),
            line(3, now, stat='points', book='prizepicks'),
            line(4, now, stat='points'),
        ],
        'cfb': [
            line(5, now, 'cfb', stat='rush', player__team='North'),
            line(6, now, 'cfb', stat='rush', player__team='South'),
        ],
        'soccer': [
            line(7, now, 'soccer', stat='saves', player__team='Home'),
            line(8, now, 'soccer', stat='shots', player__team='Away'),
        ],
        'cs2': [
            line(9, now, 'cs2', stat='kills', player='Nine', period='maps12'),
            line(10, now, 'cs2', stat='hs', player='Nine', period='maps12', market__stat_label='Headshots'),
        ],
    }

    def serve(route):
        url = urlsplit(route.request.url)
        key = url.path.rsplit('/', 1)[-1]
        sport = parse_qs(url.query).get('sport', ['cs2'])[0]
        if key == 'me':
            me = route.fetch().json()
            me['sports'] = dict.fromkeys(data, True)
            me['features']['new_sports'] = {'cfb': 'CFB'}
            route.fulfill(json=me)
        elif key == 'sport-lines' and sport in data:
            route.fulfill(json={'sport': sport, 'books': sorted({r['offer']['platform'] for r in data[sport]})})
        elif key == 'board' and sport in data:
            route.fulfill(content_type='application/json', body=board_of(data[sport], sport, board_at=stamp(now)))
        else:
            route.fallback()

    p.route(re.compile(r'/api/upgrade/(?:me|board|sport-lines)(?:[?]|$)'), serve)


def sport(p, name):
    p.locator('.rx-sport-list').click()
    p.locator(f'dialog[open] [data-rid="{name}"]').click()
    p.locator(f'#hub-sports [data-id="{name}"][aria-pressed=true]').wait_for(state='attached')
    p.locator(f'{ROW}[data-record^="{name}|"]').first.wait_for()


def app(p, name):
    p.locator('.rx-book-list').click()
    p.locator(f'dialog[open] .rx-book-menu [data-rid="{name}"]').click()
    p.locator(f'#hub-platform [data-id="{name}"][aria-pressed=true]').wait_for(state='attached')


def test_app_switch_clears_only_an_unlisted_market(phone, monkeypatch):
    monkeypatch.setenv('SCOUT_BOARD_FIRST', '0')
    p = phone(path='/#/board?sport=nba', setup=prepare)
    rail = p.locator('.rx-markets-nav')
    rail.locator('.rx-markets-open').click()
    p.locator('dialog[open] .rx-market-results [data-rid="nba|pp_f"]').click()
    assert p.locator('#hub-stat').input_value() == 'nba|pp_f'
    app(p, 'underdog')
    assert p.locator('#hub-stat').input_value() == 'all'
    assert p.locator(ROW).count() == 2
    rail.locator('[data-rid="nba|points"]').click()
    app(p, 'prizepicks')
    assert p.locator('#hub-stat').input_value() == 'nba|points'
    assert p.locator(ROW).count() == 1 and 'Points' in p.locator(ROW).inner_text()
    assert not p.errors


def test_team_filter_does_not_cross_a_sport_link_and_same_sport_retains_headshots(phone, env, monkeypatch):  # noqa: F811
    monkeypatch.setenv('SCOUT_BOARD_FIRST', '0')
    p = phone(path='/#/board?sport=all', setup=prepare)
    p.wait_for_selector('#hub-sports [data-id="cfb"] span:not(.h-n-wait)')
    sport(p, 'cfb')
    p.locator('.rx-actions [data-rx=filters]').click()
    modal = p.locator('dialog[open]')
    modal.locator('summary').filter(has_text='Teams').first.click()
    modal.locator('input[name=teams]').first.check()
    modal.locator('[data-rx=apply]').click()
    assert p.locator(ROW).count() == 1
    assert p.locator('#hub-sports [data-id="cfb"] span').inner_text() == '1'
    p.goto(env.url + '/#/board?sport=soccer')
    p.locator(f'{ROW}[data-record^="soccer|"]').first.wait_for()
    assert p.locator(ROW).count() == 2 and not p.locator('#hub-chips .rx-clear').count()
    sport(p, 'cs2')
    p.locator('.rx-markets-nav [data-rid="cs2|hs"]').click()
    p.locator('.sc-v3-tabs [data-v3-nav="slips"]').click()
    p.locator('.sc-v3-tabs [data-v3-nav="slips"][aria-current=page]').wait_for()
    p.locator('.sc-v3-tabs [data-v3-nav="board"]').click()
    p.locator(ROW).first.wait_for()
    assert p.locator('#hub-stat').input_value() == 'cs2|hs'
    assert 'Headshots' in p.locator(ROW).inner_text()
    sport(p, 'soccer')
    assert p.locator('#hub-stat').input_value() == 'all'
    assert p.locator(ROW).count() == 2 and not p.errors
