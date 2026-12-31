"""In-memory line movement records rendered inside the real member card."""
import pytest

from tests import test_player_splits_browser as split
from tests.test_app_frame_1222_browser import APP
from tests.test_player_splits_browser import browser, env, switches, tab3, shot, fit, PHONE, DESK  # noqa: F401

TAPE = r"""
    const now=h.now?.()||Date.now(), at=min=>new Date(now-(360-min)*60000).toISOString();
    const active=r.offer.platform, label=r.offer.platform_label || active;
    const kind=r.market.line_type||'standard', mode=window.tapeCase;
    const first={platform:active, line_type:kind, label, row_id:r.offer.offer_id, selected:true,current:line,
        points:[{at:at(0),line:line-1,kind:'open'},{at:at(45),line,kind:'move'},
          {at:at(110),kind:'payout',line,higher:1.09,lower:.91},{at:at(155),kind:'pulled',line:null},
          {at:at(220),kind:'move',line}]};
    const second={platform:'prizepicks',label:'PrizePicks',line_type:'standard',current:line+.5,
        points:[{at:at(10),line:line-1,kind:'open'},{at:at(90),line:line+.5,kind:'move'},{at:at(100),line,kind:'move'},
          {at:at(290),line:line+.5,kind:'move'}]};
    const last={platform:'third',label:'Third app',current:line+1,
        points:[{at:at(25),line:line-.5,kind:'open'},{at:at(300),line:line+1,kind:'move'}]};
    const chance=[{at:at(15),line:line-1,side:'over',p:.701,grade:'A'},
        {at:at(55),line,side:'over',p:.625,grade:'B'},
        {at:at(105),line,side:'under',p:.516,grade:'C'},
        {at:at(205),line,side:'over',p:.583,grade:'B'}];
    const local=[first,second,last];
    const prop={book:active,id:r.offer.offer_id,player:r.player.name,player_id:r.player.id,stat:r.market.stat,period:r.market.period,
        line,line_type:kind,event_id:r.event.id,start:r.event.start_utc,revision:r.offer.revision};
    const answer={sport:r.sport,version:'arch-1',tab:'line',as_of:at(359),prop,chance_available:true,
      apps:[{...first,full_series:true,chance},{...second,full_series:true,
        chance:[{at:at(90),line:line+.5,side:'under',p:.5}]},{...last,full_series:false},
        {...second,full_series:true,line_type:'goblin',label:'PrizePicks goblin',chance:[],points:[{at:at(18),line:line-3,kind:'open'}]}],
      first_to_move:{platform:active,label,line_type:kind,at:at(45),from:line-1,to:line}};
    if (mode==='mismatch') prop.revision='wrong revision';
    if (mode==='wrong-event') prop.event_id='other';
    if (mode==='wrong-player') prop.player_id='other';
    if (mode==='wrong-line') prop.line+=.5;
    if (mode==='wrong-time') prop.start=at(0);
    if (mode==='tracked') {
      const pick={player:r.player.name,player_key:r.player.key,stat_label:r.market.stat_label,period_label:r.market.period_label,
          line_type:kind,sport:r.sport,platform:active,side:'over',line:line-.5,row_id:r.offer.offer_id,
          start_utc:r.event.start_utc,tracked_at:at(94),event_id:r.event.id};
      h.mine=()=>[pick,...[{event_id:'other'},{platform:'other'},{start_utc:at(340)},{row_id:'other'},
        {player_key:'other'},{period_label:'other'},{sport:'other'},{tracked_at:at(400)}].map(diff=>({...pick,...diff,line:999}))];
    }
    if (mode==='books'||mode==='incomplete') {
      answer.complete=mode!=='incomplete';
      answer.chance_available=answer.complete;
      answer.books={available:true,series:[{kind:'book',platform:'bookA',label:'Sportsbook A',full_series:true,moves:1,points:[
        {at:at(32),line:line-.5,kind:'open',over:{price:-110,format:'american'},under:{price:105,format:'american'}},
        {at:at(70),line,kind:'move'},
        {at:at(117),line,kind:'price',over:{price:1.91,format:'decimal'},under:{price:2.1,format:'decimal'}}]}]};
      answer.apps.push({kind:'exchange',platform:'source',label:'Exchange A',full_series:true,points:[
        {at:at(32),line:line-.5,kind:'open',over:{bid:.6,ask:.64,format:'exchange_yes_no'}}]});
      answer.apps[0].points[2].over={multiplier:1.09};
    }
    if (mode==='cut') {                       // the server read only the newest part: no opening is known (sports/api_archive.py)
      answer.complete=false;
      answer.chance_available=false;
      answer.apps=[first,second].map(a=>({...a,full_series:true,opened:null,
        points:a.points.slice(1).map((x,i)=>i?x:{...x,kind:'seen'})}));
    }
    if (mode==='bad-price') first.points.push({at:'invalid',line:666,kind:'open'},{at:at(400),line:777,kind:'move'});
    if (['empty','summary','no-history'].includes(mode)) {
      local.splice(0);
      r.offer.moved_from=mode==='summary'?line-2:null;
      r.offer.seen_at=at(220);
    }
    if (mode==='usual') {
      h.doc.grade_inputs={...h.doc.grade_inputs,line_vs_usual:{version:'lu-1',line,usual:line-2,n:10,gap:2,dir:'above',weight:0,
        reasons:[{code:'form_up',points:'up',text:'Recorded higher output in recent maps.',source:'Prior fixtures',as_of:at(-7200).slice(0,10)},
          {code:'usage_up',points:'up',text:'Undated reason.'},
          {code:'role_up',points:'up',text:'Undocumented future note.',as_of:'2099-01-01'}]}};
    }
    if (mode==='solo') local.splice(0,local.length,{platform:active,label,points:[{at:at(30),line,kind:'seen'}]});
    h.doc.history ||= {};
    h.doc.history.line_history={apps:local,avg_closing_l10:line-2,closing_n_l10:10};
    h.doc.history.line_timeline=mode==='solo'?null:{version:'lt-1',chance};
    Object.assign(r.scout,{hold:null,chance_withheld:mode==='held',rotation_split:false,offer_fact:{actionable:true}});
    h.features={...h.features,archive_1220:['local','solo','held','bad-price','usual'].includes(mode)?null:{tabs:['line'],sports:[r.sport]}};
    window.archiveRequests=0;
    const memberApi=h.api;
    h.api=async path=>{
      // The card's Lines block reads its own route (card-lines) on every tab; only archive reads belong to the tape.
      if (new URL(path,location.origin+'/api/upgrade/').pathname==='/api/upgrade/card-lines') return memberApi(path);
      ++window.archiveRequests;
      const url=new URL(path,location.origin+'/api/upgrade/'),q=url.searchParams;
      if (url.pathname!=='/api/upgrade/archive'||q.get('tab')!=='line'||q.get('sport')!==r.sport
            ||q.get('id')!==r.offer.offer_id||q.get('book')!==active)throw Error('wrong archive query');
      if (mode==='defer'&&window.archiveRequests===1)await new Promise(resolve=>window.finishTape=resolve);
      if (mode==='stalled'&&window.archiveRequests===1) {
        const read=window.fetch;
        window.fetch=function(input,opts){
          if (new URL(input.url||input,location.href).pathname!=='/api/upgrade/archive')return read.call(this,input,opts);
          window.fetch=read;
          window.observedArchiveSignal=opts.signal;
          return new Promise((resolve,reject)=>opts.signal.addEventListener('abort',()=>reject(new DOMException('timed out','AbortError'))));
        };
        return memberApi(path);
      }
      if (mode==='error'&&window.archiveRequests===1)throw Error('local fixture unavailable');
      if (mode==='empty'||mode==='summary')return {available:false};
      if (mode==='no-history')return {sport:r.sport,tab:'line',available:false,reason:'Line history is not available for this line.'};
      return JSON.parse(JSON.stringify(answer));
    };
"""


def open_tape(browser, env, monkeypatch, mode="local", size=PHONE, theme="light", sport="cs2"):
    key="const r = h.doc.record, line = +r.offer.line;"
    monkeypatch.setattr(split,"FIXTURE","window.tapeCase='%s';"%mode+split.FIXTURE.replace(key,key+TAPE))
    c,p=split.open_fixture(browser,env,monkeypatch,size,theme,sport=sport)
    assert p.evaluate("archiveRequests")==0
    p.evaluate("""()=>{const h=document.querySelector('#hub-detail>.h-card-head').__v3Card;
        // The card opens with every app's lines, so Line Replay is already on one of them and never drops to a same-app
        // comparison by itself: another member with another app's line starts it anew.
        const other=JSON.parse(JSON.stringify(qaOffer));
        Object.assign(other.offer,{platform:'prizepicks',platform_label:'PrizePicks',offer_id:'synthetic-other',revision:'synthetic-other'});
        h.member='tape-account';h.offers=[h.doc.record,qaOffer,other]}""")
    tab3(p,'history')
    panel=p.locator('#hub-detail .rt-panel')
    panel.wait_for()
    panel.evaluate("e=>e.scrollIntoView({block:'start'})")
    return c,p,panel


def check_fit(p,panel):
    fit(p)
    assert panel.evaluate("""node=>[node,...node.querySelectorAll('.rt-read,.rt-log li,.rt-chart,.rt-controls')]
      .filter(el=>el.clientWidth && el.scrollWidth>el.clientWidth+1).map(el=>el.className)""")==[]
    assert panel.evaluate("""el=>[...el.querySelectorAll('button,select')].filter(b=>b.offsetWidth>0 &&
      (b.getBoundingClientRect().width<43.5||b.getBoundingClientRect().height<43.5)).map(b=>b.outerHTML)""")==[]
    assert panel.evaluate("""el=>[...el.querySelectorAll('.rt-apps small')].every(node=>node.offsetHeight<28)""")


@pytest.mark.parametrize("size,theme",[(PHONE,"light"),(DESK,"dark")],ids=['390','1280'])
def test_local_tape_tracks_time_pulls_payouts_and_forecasts(browser,env,monkeypatch,size,theme):
    c,p,panel=open_tape(browser,env,monkeypatch,size=size,theme=theme)
    try:
        suffix=str(size["width"])+'-'+theme
        assert panel.locator('.rt-apps button').count()==3
        assert p.evaluate("archiveRequests")==0
        assert panel.locator('.rt-prices path').count()==2
        assert panel.locator('.rt-prices .rt-c0').first.get_attribute('d').count("M")==2
        assert panel.locator('.rt-band .rt-dot').count()>=4
        assert panel.locator('.rt-band .is-now').count()==1
        assert panel.locator('.rt-band .is-now.is-selected').count()==1
        assert panel.locator('.rt-caption').evaluate("""key=>{
          const top=key.previousElementSibling.getBoundingClientRect(), box=key.getBoundingClientRect(),
            bottom=key.nextElementSibling.getBoundingClientRect();
          return top.bottom<=box.top && box.bottom<=bottom.top;
        }""")
        assert p.locator('.rx-runback').is_visible()
        check_fit(p,panel)
        shot(p,'line-history-'+suffix)
        cursor=panel.get_by_role('slider')
        cursor.press("Home")
        assert cursor.get_attribute("aria-valuenow")=="1"
        assert panel.locator('.rt-prices .is-start.is-selected').count()==1
        assert not panel.locator('.rt-band .is-selected').count()
        assert "Opened at" in panel.locator(".rt-read").inner_text()
        cursor.press("ArrowRight")
        assert 'PrizePicks' in cursor.get_attribute('aria-valuetext')
        cursor.press("ArrowRight")
        assert '70.1%' in cursor.get_attribute('aria-valuetext')
        first=panel.locator('.rt-hair').evaluate('el=>el.style.left')
        cursor.press("End")
        assert 'Current card' in cursor.get_attribute('aria-valuetext')
        cursor.click(position={'x':3,'y':30})
        assert cursor.get_attribute('aria-valuenow')=='1'
        rect=cursor.bounding_box()
        p.mouse.move(rect["x"]+3,rect["y"]+12)
        p.mouse.down()
        p.mouse.move(rect["x"]+rect["width"]-3,rect["y"]+12,steps=5)
        assert 'Current card' in cursor.get_attribute('aria-valuetext')
        p.mouse.move(rect["x"]+3,rect["y"]+12,steps=5)
        p.mouse.up()
        assert cursor.get_attribute('aria-valuenow')=='1'
        panel.locator('[data-rt=next]').click()
        panel.locator('[data-rt=next]').click()
        assert panel.locator('.rt-hair').evaluate('el=>el.style.left')==first
        assert p.locator('#hub-detail').get_attribute('data-v3tab')=='history'
        panel.locator('[data-rt=list]').click()
        log=panel.locator('.rt-log')
        assert all(x in log.inner_text() for x in ['Removed','Listed again','Payout changed','Over 1.09×','Under 0.91×'])
        times=log.locator('time').evaluate_all("els=>els.map(t=>Date.parse(t.dateTime))")
        assert times==sorted(times,reverse=True)
        check_fit(p,panel)
        shot(p,'line-log-'+suffix)
        panel.locator('[data-rt=app]').first.click()
        assert 'Payout changed' not in log.inner_text()
        panel.locator('[data-rt=chart]').click()
        assert not panel.locator('.rt-band').count()
        assert p.evaluate('archiveRequests')==0
        fit(p)
    finally:
        c.close()


@pytest.mark.parametrize('mode',['archive','error','defer'])
def test_archive_active_card_only_and_fallback(browser,env,monkeypatch,mode):
    c,p,panel=open_tape(browser,env,monkeypatch,mode=mode)
    try:
        if mode=='defer':
            assert panel.locator('.rt-apps button').count()==3
            tab3(p,'results')
            p.evaluate("finishTape()")
            assert not panel.count()
            tab3(p,'history')
        if mode=='error':
            assert panel.locator('.rt-apps button').count()==3
            panel.locator('[data-rt=retry]').click()
        panel.locator('.rt-first').wait_for()
        assert panel.locator('.rt-apps button').count()==4
        assert 'First recorded move' in panel.inner_text()
        panel.locator('[data-rt-source]').select_option('1')
        assert panel.locator('.rt-band .rt-dot').count()==1
        shot(p,'archived-'+mode+'-390')
        assert p.evaluate('archiveRequests')==(1 if mode=='archive' else 2)
        tab3(p,'results')
        tab3(p,'history')
        assert p.evaluate('archiveRequests')==(1 if mode=='archive' else 2)
        assert panel.locator('[data-rt-source]').input_value()=='1'
        check_fit(p,panel)
    finally:
        c.close()


def test_stalled_archive_keeps_local_prices_and_can_retry(browser,env,monkeypatch):
    c,p,panel=open_tape(browser,env,monkeypatch,mode='stalled')
    try:
        assert panel.locator('.rt-apps button').count()==3
        panel.locator('[data-rt=list]').click()
        assert 'Payout changed' in panel.locator('.rt-log').inner_text()
        panel.locator('[data-rt=retry]').wait_for(timeout=22000)
        assert p.evaluate("observedArchiveSignal.aborted")
        assert 'Payout changed' in panel.locator('.rt-log').inner_text()
        panel.locator('[data-rt=retry]').click()
        assert panel.locator('.rt-apps button').count()==4
        assert panel.locator('.rt-log').is_visible()
        assert p.evaluate("archiveRequests")==2
        check_fit(p,panel)
    finally:
        c.close()


def test_track_pin_requires_exact_offer_and_event(browser,env,monkeypatch):
    c,p,panel=open_tape(browser,env,monkeypatch,mode='tracked')
    try:
        assert panel.locator('.is-pin').count()==1
        assert 'diamond marks' in panel.inner_text()
        panel.locator('[data-rt=list]').click()
        log=panel.locator('.rt-log').inner_text()
        assert log.count('You tracked')==1 and '999' not in log
        panel.locator('[data-rt=app]').first.click()
        assert 'You tracked' not in panel.inner_text()
        check_fit(p,panel)
    finally:
        c.close()


@pytest.mark.parametrize('sport,mode',[('nba','books'),('nfl','incomplete')])
def test_sportsbook_prices_and_verified_chance(browser,env,monkeypatch,sport,mode):
    c,p,panel=open_tape(browser,env,monkeypatch,mode=mode,sport=sport,theme='dark')
    try:
        assert panel.get_by_role('group',name='Filter sportsbooks').is_visible()
        assert panel.get_by_role('group',name='Filter exchanges').is_visible()
        if mode=='incomplete':
            assert 'Only part of the archive' in panel.inner_text()
            assert not panel.locator('.rt-band,.rt-first').count()
        else:
            assert panel.locator('.rt-band .rt-dot').count()>=4
            assert panel.locator('.rt-first').is_visible()
        check_fit(p,panel)
        shot(p,'line-prices-'+sport)
        panel.locator('[data-rt=list]').click()
        log=panel.locator('.rt-log').inner_text()
        assert all(x in log for x in ['Over -110','Under +105','Over 1.91 decimal','Price changed','bid 0.6 / ask 0.64'])
        panel.get_by_role('button',name='Sportsbook A').click()
        assert 'Over -110' not in panel.inner_text()
        check_fit(p,panel)
    finally:
        c.close()


def test_a_part_of_the_history_names_no_opening_and_no_full_count(browser,env,monkeypatch):
    c,p,panel=open_tape(browser,env,monkeypatch,mode='cut',sport='nfl')
    try:
        panel.get_by_text('Only part of the archive is available for this offer.').wait_for()
        rows=panel.locator('.rt-openings>div')
        assert rows.count()==2
        for text in rows.all_inner_texts():
            assert 'Opening unknown' in text and 'Partial record' in text and '(' not in text
        assert 'Partial record · 2 moves' in rows.nth(1).inner_text()
        cursor=panel.get_by_role('slider')
        cursor.press('Home')
        assert 'Recorded at' in cursor.get_attribute('aria-valuetext')
        assert 'Opened' not in panel.evaluate('el=>el.outerHTML')
        check_fit(p,panel)
        shot(p,'line-part-nfl')
        panel.locator('[data-rt=list]').click()
        assert 'Recorded at' in panel.locator('.rt-log').inner_text()
        assert 'Opened' not in panel.evaluate('el=>el.outerHTML')
        check_fit(p,panel)
    finally:
        c.close()


@pytest.mark.parametrize('mode',['mismatch','wrong-line','wrong-event','wrong-player','wrong-time','held','solo','bad-price','empty','no-history','summary','usual'])
def test_archive_guard_conditions(browser,env,monkeypatch,mode):
    c,p,panel=open_tape(browser,env,monkeypatch,mode=mode)
    try:
        assert 'PrizePicks goblin' not in panel.inner_text()
        if mode=='held':
            assert panel.locator('.rt-band').count()==0
        elif mode=='solo':
            assert 'Opening unknown' in panel.inner_text()
            assert panel.locator('.rt-prices .rt-dot').count()==1
        elif mode=='bad-price':
            panel.locator('[data-rt=list]').click()
            assert '666' not in panel.inner_text() and '777' not in panel.inner_text()
        elif mode=='empty':
            assert 'No earlier line readings' in panel.inner_text()
        elif mode=='no-history':                       # speed-01: the server's own reason, never "there is none", nothing to retry
            assert 'Line history is not available for this line.' in panel.inner_text()
            assert 'No earlier' not in panel.inner_text() and not panel.locator('[data-rt=retry]').count()
            assert p.evaluate('archiveRequests')==1
        elif mode=='summary':
            assert 'Opened 36.5' in panel.inner_text() and 'Last 38.5' in panel.inner_text()
            assert not panel.locator('.rt-plot').count()
        elif mode=='usual':
            notes=panel.locator('.rt-usual')
            assert notes.locator('time').count()==1
            assert 'Recorded higher output' in notes.inner_text() and 'Prior fixtures' in notes.inner_text()
            assert 'Undated reason' not in notes.inner_text() and 'future note' not in notes.inner_text()
            assert 'no effect on the grade' in notes.inner_text()
            panel.locator('[data-rt=app]').first.click()
            assert not notes.count()
        else:
            assert panel.locator('[data-rt=retry]').is_visible()
            assert panel.locator('.rt-apps button').count()==3
        check_fit(p,panel)
    finally:
        c.close()


def test_short_phone_reserves_room_for_selected_price(browser, env, monkeypatch):
    c, p, panel = open_tape(browser, env, monkeypatch, mode="solo", size={"width": 320, "height": 568})
    try:
        trace = panel.locator('.rt-prices.is-flat')
        assert 30 <= trace.bounding_box()['height'] <= 44
        assert trace.locator('.rt-dot').count() == 1
        assert panel.locator('.rt-read').bounding_box()['height'] >= 44
        check_fit(p, panel)
        p.set_viewport_size({"width": 390, "height": 844})
        assert trace.bounding_box()['height'] >= 80
    finally:
        c.close()


def test_installed_short_phone_keeps_a_44_point_time_slider(browser, env, monkeypatch):
    make = browser.new_context
    monkeypatch.setattr(browser, "new_context", lambda **kw: make(user_agent=APP, is_mobile=True, has_touch=True, device_scale_factor=2, **kw))
    monkeypatch.setenv("SCOUT_APP_FEEL", "1")
    monkeypatch.setenv("SCOUT_APP_SCALE", "0.75")
    c, p, panel = open_tape(browser, env, monkeypatch, mode="solo", size={"width": 320, "height": 568})
    try:
        p.wait_for_selector("html[data-app-feel][data-fe-fit]")
        assert abs(p.evaluate("visualViewport.scale") - .75) < .01 and panel.locator('.rt-prices.is-flat').count() == 1
        slider = panel.get_by_role('slider').evaluate("""s=>{ const r=s.getBoundingClientRect(), x=r.x+r.width/2, y=r.y+r.height/2, z=visualViewport.scale;
          const hit=d=>s.contains(document.elementFromPoint(x,y+d/z)); return {points:r.height*z, hit:[0,-21.9,21.9].every(hit)}; }""")
        assert slider["points"] >= 44 and slider["hit"], slider
        assert panel.locator('.rt-read').evaluate("e=>e.getBoundingClientRect().bottom") <= p.locator('#hub-detail > .v3p-dock').evaluate("e=>e.getBoundingClientRect().top")
    finally:
        c.close()


def test_short_phone_keeps_full_height_for_line_moves(browser, env, monkeypatch):
    c, p, panel = open_tape(browser, env, monkeypatch, size={"width": 320, "height": 568})
    try:
        assert panel.locator('.rt-prices:not(.is-flat)').bounding_box()['height'] >= 140
        check_fit(p, panel)
    finally:
        c.close()


@pytest.mark.parametrize('width,zoom',[(320,1),(375,1.25),(390,1.5)])
def test_compact_and_magnified_tape(browser,env,monkeypatch,width,zoom):
    size={"width":width,"height":740}
    c,p,panel=open_tape(browser,env,monkeypatch,mode='books',size=size,theme='light',sport='nba')
    try:
        panel.evaluate("(node,z)=>node.style.zoom=z",zoom)
        panel.evaluate("e=>e.scrollIntoView({block:'start'})")
        check_fit(p,panel)
        shot(p,'line-narrow-'+str(width))
        rail=panel.locator('.rt-apps').first
        rail.evaluate("el=>el.scrollLeft=el.scrollWidth")
        offset=rail.evaluate("el=>el.scrollLeft")
        rail.locator('button').last.click()
        assert abs(rail.evaluate("el=>el.scrollLeft")-offset)<2
        panel.locator('[data-rt=list]').click()
        check_fit(p,panel)
    finally:
        c.close()
