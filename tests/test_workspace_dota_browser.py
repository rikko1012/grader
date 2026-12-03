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
        assert 'Underdog 15.5' in card and 'Line available' in card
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
