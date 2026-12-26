"""Direct a target to one real card, with no delivery changes or global filters."""
import os
from pathlib import Path

from tests.test_ui_v3_card_layout3_browser import PHONE, l3_page, open3, tab3, tabs3
from tests.test_ui_v3_player_browser import setup
from tests.test_upgrade_browser import browser, env  # noqa: F401


def shot(p, name):
    folder=os.environ.get('AUDIT_SHOTS')
    if folder:
        Path(folder).mkdir(parents=True,exist_ok=True)
        p.screenshot(path=str(Path(folder)/f'{name}.png'))


def test_card_targets_follow_only_the_same_offered_side(browser,env,monkeypatch):
    monkeypatch.setenv('SCOUT_CARD_LAYOUT','3')
    setup(env,monkeypatch,'dark')
    c,p=l3_page(browser,env,PHONE)
    errors=[]
    p.on("pageerror", lambda e: errors.append(str(e)))
    try:
        open3(p,"cs2","vargo")
        assert 'lines' in dict(tabs3(p)), tabs3(p)
        tab3(p,'lines')
        trigger=p.locator('#hub-detail .h-target-open')
        shot(p,'lines')
        assert trigger.count()==1, errors
        assert trigger.bounding_box()["height"]>=44
        trigger.click(timeout=3000)
        dlg=p.locator('#hub-save-dialog')
        dlg.wait_for(timeout=4000)
        assert 'vargo' in dlg.inner_text()
        assert dlg.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        assert p.locator('#hub-save-confirm').bounding_box()['height']>=44
        for w,h in [(320,620),(390,844),(1280,900)]:
            p.set_viewport_size({'width':w,'height':h})
            p.wait_for_timeout(120)
            assert dlg.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
            assert p.locator('#hub-save-confirm').bounding_box()['y']+44<=h
            shot(p,'target-'+str(w))
        p.set_viewport_size({'width':390,'height':844})
        shot(p,'dialog')
        line=p.locator('#hub-target-limit')
        side=p.locator('#hub-target-side')
        assert side.input_value() in ('over','under')
        side.select_option('over')
        line.fill('37.5')
        assert 'Over at 37.5 or lower' in dlg.inner_text()
        side.select_option('under')
        line.fill('39.5')
        assert 'Line at or above' in dlg.inner_text()
        assert 'Under at 39.5 or higher' in dlg.inner_text()
        confirm=p.locator('#hub-save-confirm')
        with p.expect_response(lambda x: '/api/upgrade/state' in x.url and x.request.method=='POST', timeout=7000) as sent:
            confirm.click()
        assert sent.value.ok
        p.wait_for_function("window.GraderBell().alerts.some(a=>a.filters.lineTarget)",timeout=3000)
        alert=p.evaluate("GraderBell().alerts.find(a=>a.filters.lineTarget)")
        assert alert['filters']['lineTarget']['limit']==39.5
        assert alert['filters']['sport']=='cs2' and alert['filters']['side']=='under'
        assert not alert['filters'].get('q')
        trigger.click()
        side.select_option('under')
        line.fill('39.5')
        assert confirm.is_disabled()
        line.fill('38.5')
        assert confirm.is_enabled()
        p.keyboard.press("Escape")
        dlg.wait_for(state='hidden')
        assert p.evaluate("GraderBell().alerts.length")==1
        assert p.evaluate("""f=>{
            const h=GraderBell(),r=h.records.find(x=>x.offer.platform===f.book&&x.player.key===f.lineTarget.player&&x.market.stat==='kills'&&x.market.period===f.lineTarget.period&&x.market.line_type==='standard');
            const q=JSON.parse(JSON.stringify(r));
            q.scout.side='under'; q.offer.line=39.5; q.offer.offer_id='reissued';
            if(!h.matches(q,f))return false;
            q.offer.line=39;
            if(h.matches(q,f))return false;
            q.offer.line=40;
            q.offer.under.offered=false;
            if(h.matches(q,f))return false;
            q.offer.under.offered=true;
            q.market.period='map1';
            if(h.matches(q,f))return false;
            q.market.period=f.lineTarget.period;
            q.offer.expires_at='2000-01-01T00:00:00Z';
            return !h.matches(q,f);
        }""",alert['filters'])
        p.reload()
        p.wait_for_function("window.GraderBell?.().alerts.some(a=>a.filters.lineTarget)",timeout=10000)
        assert p.evaluate("GraderBell().alerts.find(a=>a.filters.lineTarget)")==alert
        assert not errors
    finally:
        c.close()
