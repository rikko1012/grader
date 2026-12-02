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
