import json
import time
import pytest
from tests.test_upgrade_browser import browser, env, context, DESK, PHONE
from tests.test_workspace_dota import feed
import workspace_dota as dota


@pytest.mark.parametrize('size',[DESK,PHONE])
def test_dota_tab_and_card(browser,env,monkeypatch,size):
    monkeypatch.setenv('SCOUT_DOTA_ENABLED','1')
    records=dota.normalize(feed(),time.time())
    body=json.dumps({'sport':'dota','records':records,'feeds':{},'platforms':{'prizepicks':{'label':'PrizePicks','kind':'pickem'}}}).encode()
    snap={'at':time.time(),'body':body,'index':{('prizepicks',r['offer']['offer_id']):r for r in records},'histories':{}}
    dota._SNAP=snap
    monkeypatch.setattr(dota,'snapshot',lambda *a:snap)
    c=context(browser,env,size)
    try:
        page=c.new_page()
        page.goto(env.url+'/#/board?sport=dota')
        page.locator('[data-hub="sport"][data-id="dota"]').wait_for(timeout=15000)
        page.locator('[data-hub="sport"][data-id="dota"]').click()
        page.locator('.h-player').filter(has_text='Player').first.wait_for(timeout=10000)
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+2')
        page.locator('.h-player').filter(has_text='Player').first.click()
        page.locator('#hub-card-title').wait_for(timeout=10000)
        assert 'Maps 1-2' in page.locator('#hub-card-title').inner_text()
        assert 'undefined' not in page.locator('#hub-card').inner_text()
    finally:
        c.close()


@pytest.mark.parametrize('size',[DESK,PHONE])
def test_dota_underdog_row_over_only(browser,env,monkeypatch,size):
    """An Underdog Dota line next to a PrizePicks one: the UD platform chip, the row, and a card that offers the Over only (Underdog
    lists no Under on it) with no 'Open in Underdog' link (Dota lines are view only)."""
    from tests.test_workspace_dota_ud import one_line
    import dota_underdog as du
    monkeypatch.setenv('SCOUT_DOTA_ENABLED','1')
    now=time.time()
    records=dota.normalize(feed(),now)+dota.ud_normalize(du.parse(one_line(name='UdGamer'),now),du.stamp(now))
    platforms={'prizepicks':{'label':'PrizePicks','kind':'pickem'},'underdog':{'label':'Underdog','kind':'pickem'}}
    feeds={p:{'state':'ok','at':du.stamp(now),'error':None} for p in platforms}
    body=json.dumps({'sport':'dota','records':records,'feeds':feeds,'platforms':platforms}).encode()
    snap={'at':now,'body':body,'index':{(r['offer']['platform'],r['offer']['offer_id']):r for r in records},'histories':{},'feeds':feeds}
    dota._SNAP=snap
    monkeypatch.setattr(dota,'snapshot',lambda *a:snap)
    c=context(browser,env,size)
    try:
        page=c.new_page()
        page.goto(env.url+'/#/board?sport=dota')
        page.locator('[data-hub="sport"][data-id="dota"]').wait_for(timeout=15000)
        page.locator('[data-hub="sport"][data-id="dota"]').click()
        page.locator('.h-player').filter(has_text='UdGamer').first.wait_for(timeout=10000)
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+2')
        ud=page.locator('#hub-platform [data-hub="book"][data-id="underdog"]')
        assert ud.count()==1 and not ud.is_hidden()
        ud.click()
        page.wait_for_timeout(300)
        row=page.locator('tr').filter(has_text='UdGamer').first.inner_text()
        assert 'UdGamer' in row and 'undefined' not in row and 'NaN' not in row
        assert page.locator('.h-player').filter(has_text='Player').count()==0   # the UD chip shows Underdog lines only
        page.locator('.h-player').filter(has_text='UdGamer').first.click()
        page.locator('#hub-card-title').wait_for(timeout=10000)
        card=page.locator('#hub-card').inner_text()
        assert 'Maps 1-2' in page.locator('#hub-card-title').inner_text()
        assert 'Underdog 15.5' in card and 'No forecast' in card    # dw-1211: main's sports words for a row with no forecast
        assert 'not published' not in card and 'Player research' not in card and 'still building' not in card
        assert 'undefined' not in card and 'Open in Underdog' not in card and 'NaN' not in card
        # view only, like the PrizePicks Dota rows: no add button for either side and no app link (never a wrong link)
        assert page.locator('#hub-card [data-hub="open-line"]').count()==0
        assert page.locator('#hub-card [data-hub="detail-add"], #hub-card [data-hub="detail-add-other"]').count()==0
        assert 'Add Under' not in card and 'Add Over' not in card
        # the record offers the Over only (Underdog lists no Under on this line)
        ud_rec=[r for r in records if r['offer']['platform']=='underdog'][0]
        assert ud_rec['offer']['over']['offered'] and not ud_rec['offer']['under']['offered']
    finally:
        c.close()


def _compare_by_player(page, names=('Player','UdGamer')):
    """{player name: [(compare label, compare tooltip), ...]} for every board row (desktop and phone render the same button)."""
    rows=page.evaluate('''()=>{const o={};for(const tr of document.querySelectorAll('#hub-table tr[data-record]')){
        const n=tr.querySelector('.h-player'),b=tr.querySelector('.h-compare');if(!n||!b)continue;
        const k=n.textContent.trim();(o[k]=o[k]||[]).push([b.querySelector('b').textContent.trim(),b.getAttribute('title')||'']);}return o;}''')
    out={}
    for text,v in rows.items():
        name=[n for n in names if text.startswith(n)]
        assert len(name)==1,(text,rows)
        out.setdefault(name[0],[]).extend(v)
    return out


@pytest.mark.parametrize('size',[DESK,PHONE])
def test_dota_compare_never_says_only_when_the_other_app_lists_the_player(browser,env,monkeypatch,size):
    """Review dota-ud-1203 major: a PrizePicks and an Underdog row for the same nickname, stat and period are not linked (no exact
    proof), so the Compare button must not claim 'PP only' / 'UD only' on either. A player listed on one app keeps 'UD only'."""
    from tests.test_workspace_dota_ud import one_line
    import dota_underdog as du
    monkeypatch.setenv('SCOUT_DOTA_ENABLED','1')
    now=time.time()
    pp=dota.normalize(feed(),now)                                         # PrizePicks 'Player' MAPS 1-2 Kills 15.5
    both=one_line(name='Player')
    lone=one_line(name='UdGamer')
    lone['over_under_lines'][0]['id']='L9'
    lone['appearances'][0].update(id='A9',player_id='P9')
    lone['players'][0]['id']='P9'
    lone['over_under_lines'][0]['over_under']['appearance_stat']['appearance_id']='A9'
    for k in ('over_under_lines','appearances','players'):
        both[k]+=lone[k]
    ud=dota.ud_normalize(du.parse(both,now),du.stamp(now))
    assert sorted(r['player']['name'] for r in ud)==['Player','UdGamer']
    records=pp+ud
    platforms={'prizepicks':{'label':'PrizePicks','kind':'pickem'},'underdog':{'label':'Underdog','kind':'pickem'}}
    feeds={p:{'state':'ok','at':du.stamp(now),'error':None} for p in platforms}
    body=json.dumps({'sport':'dota','records':records,'feeds':feeds,'platforms':platforms}).encode()
    snap={'at':now,'body':body,'index':{(r['offer']['platform'],r['offer']['offer_id']):r for r in records},'histories':{},'feeds':feeds}
    dota._SNAP=snap
    monkeypatch.setattr(dota,'snapshot',lambda *a:snap)
    c=context(browser,env,size)
    try:
        page=c.new_page()
        page.goto(env.url+'/#/board?sport=dota')
        page.locator('[data-hub="sport"][data-id="dota"]').wait_for(timeout=15000)
        page.locator('[data-hub="sport"][data-id="dota"]').click()
        page.locator('.h-player').filter(has_text='UdGamer').first.wait_for(timeout=10000)
        got=_compare_by_player(page)
        assert len(got.get('Player',[]))==2, got                          # one PrizePicks row and one Underdog row, not linked
        for label,title in got['Player']:
            assert 'only' not in label and 'only' not in title, got
        assert sorted(label for label,_ in got['Player'])==['PP','UD'], got
        assert [label for label,_ in got['UdGamer']]==['UD only'], got   # nobody else lists UdGamer: the plain fact stays
        # what the button opens (the card's Lines view) claims no single app either
        page.locator('#hub-table tr[data-record]').filter(has_text='Player').locator('.h-compare').first.click()
        page.locator('#hub-card').wait_for(timeout=10000)
        page.wait_for_timeout(300)
        card=page.locator('#hub-card').inner_text()
        assert 'Player' in card and 'Books and lines' in card, card[:600]
        for claim in ('PP only','UD only','PrizePicks only','Underdog only','Across 1 book'):
            assert claim not in card, (claim, card[:600])
    finally:
        c.close()


@pytest.mark.parametrize('size',[DESK])
def test_dota_prizepicks_only_board_still_says_pp_only(browser,env,monkeypatch,size):
    monkeypatch.setenv('SCOUT_DOTA_ENABLED','1')
    records=dota.normalize(feed(),time.time())
    body=json.dumps({'sport':'dota','records':records,'feeds':{},'platforms':{'prizepicks':{'label':'PrizePicks','kind':'pickem'}}}).encode()
    snap={'at':time.time(),'body':body,'index':{('prizepicks',r['offer']['offer_id']):r for r in records},'histories':{}}
    dota._SNAP=snap
    monkeypatch.setattr(dota,'snapshot',lambda *a:snap)
    c=context(browser,env,size)
    try:
        page=c.new_page()
        page.goto(env.url+'/#/board?sport=dota')
        page.locator('[data-hub="sport"][data-id="dota"]').wait_for(timeout=15000)
        page.locator('[data-hub="sport"][data-id="dota"]').click()
        page.locator('.h-player').filter(has_text='Player').first.wait_for(timeout=10000)
        assert [label for label,_ in _compare_by_player(page)['Player']]==['PP only']
    finally:
        c.close()


# ------------------------------------------------------------------------------------------- Dota model estimates (SHOW flag)

from tests.test_dota_forecast_show import journal, EXPLANATION   # noqa: E402,F401 (module fixture: one real engine pass)


def _player_data(rec):
    """The card's player data from the real dota_player_data.card (rows, team 10:00 values and lanes in its read shapes)."""
    from datetime import datetime, timedelta, timezone
    import dota_player_data as pdata
    from tests.test_dota_player_data import series_rows
    now = datetime.now(timezone.utc)
    early = [{'ended_at': now - timedelta(days=k + 1), 'gold_lead': 900 - 120 * k, 'kills': 3 + k % 2, 'opponent_kills': 2}
             for k in range(12)]
    lanes = [{'ended_at': now - timedelta(days=k + 1), 'available': now - timedelta(days=k + 1), 'date': (now - timedelta(days=k + 1)).date().isoformat(),
              'lane': 'safe', 'gold_diff10': 400 - 150 * k, 'opponents': ['23', '24']} for k in range(6)]
    entry = {'id': 11, 'role': 1, 'rows': series_rows(30, start=now - timedelta(days=1), role=1, pid=11), 'team_id': 1,
             'window': '12 months', 'cap': 600, 'early': early, 'lanes': lanes}
    return pdata.card(rec, entry, [1, 2])


@pytest.mark.parametrize('size', [DESK, PHONE])
def test_dota_model_estimate_on_the_board_and_the_card(browser, env, monkeypatch, size, journal):
    """SCOUT_DOTA_FORECAST_SHOW=1, a real frozen forecast: the board row shows the offered side's chance with "Model estimate" (no
    letter, no Lean, no stake, no add); the card shows the estimate, the exact explanation, measured reasons, the lane matchup and
    the player data (main's Dota card data, dota-cards-1203); no validation numbers anywhere; no horizontal scroll at 390 px or on
    desktop."""
    import dota_estimates as est
    import dota_history
    import dota_underdog as du
    monkeypatch.setenv('SCOUT_DOTA_ENABLED', '1')
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_SHOW', '1')
    monkeypatch.setenv('DOTA_FORECAST_DIR', str(journal['dir']))
    index, _ = est.load(journal['dir'] / 'forecasts.db')
    monkeypatch.setattr(est, 'current', lambda now=None: (index, False))
    now = time.time()
    records = dota.ud_normalize(du.parse(journal['body'], now), du.stamp(now))
    dota._pest().clear()
    dota._apply_estimates(records)
    assert sum('dota_estimate' in r for r in records) == 2
    monkeypatch.setattr(dota_history, 'card', lambda rec, saved: _player_data(rec))
    platforms = {'underdog': {'label': 'Underdog', 'kind': 'pickem'}}
    feeds = {'underdog': {'state': 'ok', 'at': du.stamp(now), 'error': None}}
    body = json.dumps({'sport': 'dota', 'records': records, 'feeds': feeds, 'platforms': platforms}).encode()
    snap = {'at': now, 'body': body, 'index': {(r['offer']['platform'], r['offer']['offer_id']): r for r in records},
            'histories': {}, 'feeds': feeds, 'estimates': dict(dota._pest()), 'player_src': {}}
    dota._SNAP = snap
    monkeypatch.setattr(dota, 'snapshot', lambda *a: snap)
    c = context(browser, env, size)
    try:
        page = c.new_page()
        page.goto(env.url + '/#/board?sport=dota')
        page.locator('[data-hub="sport"][data-id="dota"]').wait_for(timeout=15000)
        page.locator('[data-hub="sport"][data-id="dota"]').click()
        page.locator('.h-player').filter(has_text='11').first.wait_for(timeout=10000)
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+2')
        row = page.locator('tr').filter(has_text='11').first.inner_text()
        assert 'Model estimate' in row and 'Over' in row and '%' in row
        assert 'Lean' not in row and 'undefined' not in row and 'NaN' not in row
        assert page.locator('.h-dota-cell').count() >= 1
        assert 'Under ' not in page.locator('tr').filter(has_text='11').first.locator('.h-dota-cell').inner_text()   # Over-only line
        # the chance and the "Model estimate" label never touch (the shared gap:0 rule glued them at 390 px)
        gaps = page.evaluate('''() => [...document.querySelectorAll('.h-dota-cell')].filter(c => c.getBoundingClientRect().width > 0).map(c => {
            const a = c.querySelector('.h-direction-options').getBoundingClientRect(), b = c.querySelector('.h-scout-grade').getBoundingClientRect();
            return {gap: b.top >= a.bottom - 1 ? 99 : b.left - a.right, text: c.innerText}; })''')
        assert gaps and all(g['gap'] >= 3 for g in gaps), gaps          # every visible cell (a hidden one measures nothing)
        # board and card agree: the PROJ column shows the estimate's average, as the card does
        proj = page.locator('tr').filter(has_text='11').first.locator('.h-c-proj')
        if proj.count():
            assert proj.first.inner_text().strip() not in ('', '—')
        page.locator('.h-player').filter(has_text='11').first.click()
        page.locator('#hub-card-title').wait_for(timeout=10000)
        page.locator('.h-dota-est').first.wait_for(timeout=10000)
        page.locator('.h-dota-games').first.wait_for(timeout=10000)
        card = page.locator('#hub-card').inner_text()
        assert EXPLANATION in card and 'Model estimate' in card
        # UI lens: no 'not a predicted chance' note on top of a predicted chance; one plain view-only note; no lane hedge;
        # the reasons footnote states the sign it shows
        assert 'Historical results at this line, not a predicted chance.' not in card
        assert 'Model estimate · view only' not in card and 'View only.' in card
        assert 'the draft can change lanes' not in card and 'Lanes from listed positions.' in card
        assert 'how much this input moves the estimate compared with a typical value for it' in card
        est_text = page.locator('.h-dota-est').first.inner_text()
        assert '100.0%' not in est_text and not __import__('re').search(r'(?<![\d.])0\.0%', est_text)
        for words in ('What moved this estimate most', 'Lane matchup', 'Lane partner', 'Opposite lane', 'Recent games',
                      'Kill share and assist participation', 'Lane results', 'Team early game', 'Average',
                      'Not used in this estimate', '80% range'):
            assert words.lower() in card.lower(), words           # group headings are upper-cased by CSS
        for banned in ('undefined', 'NaN', 'Stake', 'Add Over', 'Add Under', 'Lean Over', 'threshold', 'Brier', 'log loss',
                       'Validation', 'validated', 'unvalidated', 'not evaluable'):
            assert banned.lower() not in card.replace(EXPLANATION, '').lower(), banned   # ('stakes' is in the explanation)
        assert page.locator('#hub-card [data-hub="detail-add"]').count() == 0
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+2')
        page.locator('[data-hub="dota-games"]').first.click()          # Show all games
        page.wait_for_timeout(200)
        assert page.locator('.h-dota-games tbody tr').count() > 10
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+2')
        shot = __import__('os').environ.get('DOTA_SHOW_SHOTS')
        if shot:                                              # optional review screenshots (never in CI)
            page.locator('#hub-card').screenshot(path=f"{shot}/dota_card_{size['width']}.png")
            page.locator('.h-dota-est').first.screenshot(path=f"{shot}/dota_est_{size['width']}.png")
            page.locator('.h-dota-games').first.screenshot(path=f"{shot}/dota_player_{size['width']}.png")
            page.locator('.h-dota-cell').first.screenshot(path=f"{shot}/dota_cell_{size['width']}.png")
    finally:
        c.close()


def test_dota_card_without_an_estimate_is_mains_card(browser, env, monkeypatch, journal):
    """UI lens major 2: with SHOW on, a row with no forecast (a fantasy line, a new revision) used to get a 'Model estimate' heading
    with 'No model estimate for this line.' Now nothing is added: the board row and the card are main's."""
    import copy
    import dota_estimates as est
    import dota_history
    import dota_underdog as du
    monkeypatch.setenv('SCOUT_DOTA_ENABLED', '1')
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_SHOW', '1')
    index, _ = est.load(journal['dir'] / 'forecasts.db')
    monkeypatch.setattr(est, 'current', lambda now=None: (index, False))
    now = time.time()
    body = copy.deepcopy(journal['body'])
    for ln in body['over_under_lines']:
        ln['stat_value'] = '9.5'                                   # every line moved: new revisions, no forecast for any
    records = dota.ud_normalize(du.parse(body, now), du.stamp(now))
    dota._pest().clear()
    dota._apply_estimates(records)
    assert not any('dota_estimate' in r for r in records)
    monkeypatch.setattr(dota_history, 'card', lambda rec, saved: _player_data(rec))
    platforms = {'underdog': {'label': 'Underdog', 'kind': 'pickem'}}
    feeds = {'underdog': {'state': 'ok', 'at': du.stamp(now), 'error': None}}
    raw = json.dumps({'sport': 'dota', 'records': records, 'feeds': feeds, 'platforms': platforms}).encode()
    snap = {'at': now, 'body': raw, 'index': {(r['offer']['platform'], r['offer']['offer_id']): r for r in records},
            'histories': {}, 'feeds': feeds, 'player_src': {}}
    dota._SNAP = snap
    monkeypatch.setattr(dota, 'snapshot', lambda *a: snap)
    c = context(browser, env, PHONE)
    try:
        page = c.new_page()
        page.goto(env.url + '/#/board?sport=dota')
        page.locator('[data-hub="sport"][data-id="dota"]').wait_for(timeout=15000)
        page.locator('[data-hub="sport"][data-id="dota"]').click()
        page.locator('.h-player').filter(has_text='11').first.wait_for(timeout=10000)
        assert page.locator('.h-dota-cell').count() == 0
        page.locator('.h-player').filter(has_text='11').first.click()
        page.locator('#hub-card-title').wait_for(timeout=10000)
        page.locator('.h-dota-games').first.wait_for(timeout=10000)
        card = page.locator('#hub-card').inner_text()
        assert page.locator('.h-dota-est').count() == 0
        assert 'No model estimate' not in card and 'undefined' not in card
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+2')
    finally:
        c.close()


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
