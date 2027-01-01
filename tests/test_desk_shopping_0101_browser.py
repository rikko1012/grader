"""Member Pick'em line comparisons and payout checks on both browser layouts."""
import json
import time
from urllib.parse import urlsplit

import pytest

from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_upgrade_browser import context, env, sync_api  # noqa: F401


def sheet_data(now):
    records = []
    for i in (1, 2, 3):
        for book, value in [('prizepicks', 21.5), ('sleeper', 20.5), ('dabble', 20.5)]:
            records.append(line(
                i, now, game='game'+str(i), event__id_kind='canonical', player__opponent='B',
                period='full_game', ln=value, book=book, player__id=f'nba:player:espn:{i}',
                offer__revision='r1', offer__revision_kind='exact', comparison_only=book!='prizepicks',
                offer__price_kind='multiplier' if book!='dabble' else 'display',
                offer__over={'offered':True,'payout':{'prizepicks':1,'sleeper':1.84,'dabble':1.71}[book]},
                offer__under={'offered':True,'payout':1},
            ))
    chance = line(4, now, game='game4', event__id_kind='canonical', event__teams=['A','B'],
                  player__opponent='B', period='full_game', ln=9.5, book='splash',
                  player__id='nba:player:espn:4', offer__revision='s1', offer__revision_kind='exact',
                  offer__source_period='full_game', offer__price_kind='chance', offer__expires_at=stamp(now+360),
                  comparison_only=True, offer__over={'offered':True,'price':.48},
                  offer__under={'offered':True,'price':.52})
    return json.loads(board_of(records, board_at=stamp(now), comparison_rows=[chance]))


@pytest.mark.parametrize("engine,width", [("chromium", 1440), ("webkit", 320)])
def test_payout_comparison_only_manual_terms_and_refresh(env, monkeypatch, engine, width):  # noqa: F811
    monkeypatch.setenv('SCOUT_UI_V3', '1')
    monkeypatch.setenv('SCOUT_TOOLS_NEW', '1')
    monkeypatch.setenv('SCOUT_BOARD_FIRST', '0')
    data = sheet_data(int(time.time()))

    def local(route):
        if not route.request.url.startswith(env.url + '/'):
            return route.abort()
        path = urlsplit(route.request.url).path
        if path == '/api/upgrade/desk-prices':
            return route.fulfill(json={'sport':'nba','v':1,'groups':[]})
        if path == '/api/upgrade/board' and 'sport=nba' in route.request.url:
            return route.fulfill(json=data)
        return route.continue_()

    with sync_api.sync_playwright() as pw:
        try:
            browser = getattr(pw, engine).launch(timeout=20000)
        except sync_api.Error as exc:
            pytest.skip(f'{engine} missing: {exc}')
        c = context(browser, env, {'width':width,'height':844})
        try:
            c.route('**/*', local)
            c.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch{}")
            p = c.new_page()
            errors = []
            p.on('pageerror', lambda exc: errors.append(str(exc)))
            p.set_default_timeout(9000)
            p.goto(env.url+'/#/tools?v3=markets&panel=pickem&lg=nba')
            get = p.locator

            def fits():
                assert not p.evaluate("""() => [...document.querySelectorAll(
                   '.pgd-spot,.pgd-spot-pair,.pgd-app-sides,.pgd-app-offer,.pgd-user-return,.pgd-shop-mode,.pgd-shop-tabs,.pgd-shop-compare,.pgd-tier-inputs,.pgd-worksheet,.pgd-shop-brands,.pgd-worksheet button,.pgd-shop-compare button,.pgd-app-sides button'
                )].filter(x=>x.clientWidth&&x.scrollWidth>x.clientWidth+2).map(x=>[x.className,x.clientWidth,x.scrollWidth])""")
                assert p.evaluate('document.documentElement.scrollWidth <= innerWidth+1')

            get('[data-field=plan]').wait_for()
            get('[data-desk=auto-shop]').wait_for()
            fits()
            get('[data-desk=auto-shop]').click()
            assert 'Lower Over 20.5' in get('.pgd-shop-compare').inner_text()
            assert 'Higher Under 21.5' in get('.pgd-shop-compare').inner_text()
            assert get('.pgd-market-row').first.evaluate("el => el.classList.contains('is-selected')")
            assert 'Prizepicks' in get('.pgd-shop-ladder').inner_text()
            get('.pgd-shop-ladder [data-desk=shop-line]').filter(has_text='21.5').click()
            assert get('.pgd-market-row').first.evaluate("el => el.classList.contains('is-selected')")
            get('.pgd-shop-compare [data-desk=shop-line]').filter(has_text='20.5').click()
            assert '1.71' not in get('.pgd-focus').inner_text()
            assert '0U' in get('.pgd-focus').inner_text()
            fits()
            if width<900:
                get('.pgd-sheet-top [data-desk=hide]').click()
            app = get('[data-field=app-list]')
            app.select_option('sleeper')
            assert get('.pgd-market-row').count()==3
            for i in (1, 2, 3):
                get('.pgd-market-row').filter(has_text=f'Player {i}').click()
                get('[data-desk=sheet-pick]').filter(has_text='Over 1.84').click()
                assert get('[data-desk=sheet-drop]').count()==i
            top = get('[data-field=tier0]')
            top.fill('3.5')
            assert '65.9%' in get('.pgd-user-return').inner_text()
            assert top.evaluate('el => document.activeElement===el')
            assert 'ROI' not in get('.pgd-worksheet').inner_text()
            get('[data-desk=schedule][data-key=flex]').click()
            assert top.input_value()==''
            for j, val in enumerate(('3','1','0','0')):
                assert not get('.pgd-shop-summary').count()
                get(f'[data-field=tier{j}]').fill(val)
            assert 'Break-even' in get('.pgd-user-return').inner_text()
            fits()
            data['version'] = 'new'
            for r in data['records']:
                if r['offer']['platform']=='sleeper' and r['player']['key']=='p2':
                    r['offer']['revision']='r2'
            get('[data-desk=refresh]').click()
            get('[data-desk=sheet-drop]').nth(2).wait_for(state='detached')
            assert get('[data-desk=sheet-drop]').count()==2
            assert top.input_value()==''
            assert not get('.pgd-shop-summary').count()
            app.select_option('dabble')
            assert not get('.pgd-worksheet').count()
            app.select_option('splash')
            get('.pgd-market-row').first.click()
            source = get('.pgd-app-offer').inner_text()
            assert 'Splash implied chance' in source and '48.0%' in source and '52.0%' in source
            assert '×' not in source and '0U' in source
            assert not get('.pgd-app-offer [data-desk=sheet-pick]').count()
            fits()
            assert not errors
        finally:
            c.close()
            browser.close()
