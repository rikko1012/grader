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
