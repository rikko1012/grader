"""Synthetic, member-scoped histories inside the real player card. Never leaves the local fixture."""
import pytest

from tests import test_player_splits_browser as split
from tests.test_player_splits_browser import browser, env, switches, tab3, shot, fit, action, PHONE, DESK  # noqa: F401


FEATURE = r"""
    if (url.pathname==='/api/upgrade/me') {
      const reply=await original.call(this,input,...rest);
      if(!reply.ok)return reply;
      const me=await reply.json();
      me.features={...me.features,public_record:window.callMode!=='no-grades',
        archive_1220:window.callMode==='disabled'?null:{sports:['cs2','nba','nfl'],tabs:['calls']}};
      return new Response(JSON.stringify(me),{headers:{'Content-Type':'application/json'}});
    }
"""


CALLS = r"""
    const mode=window.callMode, time=Date.now(), isCS=r.sport==='cs2';
    const scope=isCS?{map1:'1',maps12:'12',maps13:'123'}[r.market.period]:r.market.period;
    const type=r.market.line_type||'standard', otherSide=side==='over'?'under':'over';
    const until=i=>time-(i+2)*86400000, iso=t=>new Date(t).toISOString();
    const event=i=>isCS?String(7000000+i):r.sport+':espn:'+(7000000+i);
    rows.forEach((g,i)=>{
      g.series_id=event(i);
      g.value=(isCS?34:18)+i%9;
      g.date=iso(until(i)).slice(0,10);
      if(isCS){g.values=[Math.floor(g.value/2),Math.ceil(g.value/2)];g.stats.kills=g.value;}
    });
    const fixture=(i,adjust={})=>{
      const t=until(i), actual=rows[i].value, saved=i===1?actual:line-1+(i%3);
      const status=actual===saved?'push':actual>saved?'over':'under';
      return {start:iso(t),logged_at:iso(t-5800000),match:'hltv-'+event(i),player_id:r.player.id,player_source:'hltv',
        opponent:'Fixture '+(i+1),book:r.offer.platform,line_type:type,stat:r.market.stat,scope,
        line:saved,actual,grader_side_won:status==='push'?null:side===status,result:status,
        forecast_id:80000+i,pick_id:70000+i,counted:i!==2,call:{side,p:i===2?.532:.665-i*.003,
          grade:i===0?'B+':'A+',grade_saved:i===0},...adjust};
    };
    const valid=[0,1,2,3,4,5,7,9,10,12,14,17].map(i=>fixture(i));
    const badCall=(i,extras)=>fixture(i,{opponent:'Filtered out',...extras});
    const first=valid[0];
    let archive={
      sport:r.sport,tab:'calls',version:'arch-1',player:{id:r.player.id,name:r.player.name},rule:.57,
      calls:[...valid,badCall(6,{player_id:'8499999'}),badCall(6,{player_source:'unknown'}),
        badCall(6,{line_type:'goblin'}),badCall(6,{scope:'1'}),badCall(6,{scope:null}),
        badCall(6,{book:'other'}),badCall(6,{stat:'hs'}),badCall(6,{call:{side:otherSide,p:.72}}),
        badCall(6,{player_id:null}),badCall(6,{logged_at:iso(time+10000)}),badCall(6,{match:'weak-event'}),
        badCall(6,{start:iso(time+123456)}),badCall(6,{actual:null}),badCall(6,{result:'bad'}),
        badCall(6,{call:{side,p:1.1}}),badCall(8,{}),badCall(8,{forecast_id:91919})],
      summary:{calls:999,avg_line:999},summary_min:5};
    const privatePick=(i,extra={})=>{
      const c=fixture(i);
      return {id:'saved-'+i,...(isCS?{forecast_id:c.forecast_id,pick_id:c.pick_id}:{}),platform:c.book,
          sport:r.sport,line_type:type,nick:isCS?r.player.name:r.player.key,player:r.player.name,
          match_slug:isCS?c.match:event(i),scope:c.scope,prop:c.stat,opponent:c.opponent,
          side,start_utc:c.start,tracked_at:iso(until(i)-3600000),line:c.line,final:c.actual,
          status:c.result==='push'?'push':c.grader_side_won?'hit':'miss',...extra};
    };
    const exclusions=[{member:'other'},{platform:'other'},{side:otherSide},{prop:'other'},{scope:'other'},
      {line_type:'other'},{tracked_at:iso(time+50000)},{status:'push'},
      ...(isCS?[{forecast_id:12},{pick_id:11},{line:line-9},{match_slug:'hltv-112'},{start_utc:first.logged_at},
        {forecast_id:undefined,pick_id:undefined}]:[{nick:r.player.name},{nick:r.player.key+'3'},{match_slug:'old'}])];
    window.savedPicks=[privatePick(0),...exclusions.map((diff,i)=>privatePick(0,{...diff,id:'excluded-'+i,opponent:'Private rejected'}))];
    if(!isCS)window.savedPicks.push(privatePick(2,{corrected:true}),privatePick(3,{status:'pending',final:null}));
    if(mode==='few')archive.calls=valid.slice(0,6);
    if(mode==='partial')archive.trimmed=20;
    if(mode==='missing-keys'){
      archive.calls=valid.map(c=>({...c,player_source:undefined,line_type:undefined,player_id:undefined,logged_at:undefined}));
    }
    if(mode==='no-grades')archive.calls=valid.map(c=>({...c,call:{...c.call,grade_saved:false}}));
    if(mode==='wrong-player')archive.player.id=9999;
    if(mode==='wrong-tab')archive.tab='odds';
    if(mode==='wrong-sport')archive.sport='nfl';
    if(mode==='no-data')archive={available:false};
    if(mode==='wrong-chart')rows[0].value+=5;
    if(mode==='duplicate-chart')rows[23].series_id=rows[0].series_id;
    h.features={...h.features,archive_1220:mode==='disabled'?null:{sports:['cs2','nba','nfl'],tabs:['calls']}};
    window.requestsForCalls=0;
    window.requestsForPicks=0;
    window.canSeePicks=false;
    h.mine=()=>window.canSeePicks?window.savedPicks:[];
    h.ensureMine=async()=>{window.requestsForPicks++;window.canSeePicks=true;};
    h.api=async path=>{
      const url=new URL(path,location.origin+'/api/upgrade/'),q=url.searchParams;
      if (url.pathname!=='/api/upgrade/archive'||q.get('tab')!=='calls'||q.get('sport')!==r.sport
          ||q.get('book')!==r.offer.platform||q.get('id')!==r.offer.offer_id||!isCS)throw Error('Unexpected archive call');
      window.requestsForCalls++;
      if(mode==='defer'&&window.requestsForCalls===1)await new Promise(resolve=>window.releaseCalls=resolve);
      if(mode==='error'&&window.requestsForCalls===1)throw Error('Fixture unavailable');
      return JSON.parse(JSON.stringify(archive));
    };
"""


def open_calls(browser, env, monkeypatch, mode='normal', size=PHONE, theme='light', sport='cs2'):
    marker="const out = {identity:id,series:rows"
    assert marker in split.FIXTURE
    # The native L5/L20 buttons repaint the whole hub header. Keep the actual
    # fixture member and advertise the same feature on every /me response.
    feature="if (url.pathname.endsWith('/api/upgrade/team-odds')"
    assert feature in split.FIXTURE
    script="window.callMode='%s';"%mode + split.FIXTURE.replace(marker,CALLS+marker)
    script=script.replace("h.member = 'fixture-account';","").replace(feature,FEATURE+feature)
    monkeypatch.setattr(split,'FIXTURE',script)
    c,p=split.open_fixture(browser,env,monkeypatch,size,theme,sport=sport)
    assert p.evaluate('[requestsForCalls,requestsForPicks]')==[0,0]
    assert not p.locator('[data-rc-mark]').count()
    if mode=='disabled':
        return c,p,None
    tab3(p,'history')
    panel=p.locator('#hub-detail .rc-panel')
    panel.wait_for()
    panel.evaluate("e=>e.scrollIntoView({block:'start'})")
    return c,p,panel


def check_fit(p,panel):
    fit(p)
    assert panel.evaluate("""el=>[el,...el.querySelectorAll('table,tr,td,.rc-mode,.rc-summary')]
       .filter(n=>n.clientWidth&&n.scrollWidth>n.clientWidth+1).map(n=>[n.className,n.clientWidth,n.scrollWidth])""")==[]
    assert panel.evaluate("""el=>[...el.querySelectorAll('button,select,a')].filter(b=>b.offsetWidth>0 &&
      (b.getBoundingClientRect().width<43.5||b.getBoundingClientRect().height<43.5)).map(b=>b.outerHTML)""")==[]


@pytest.mark.parametrize("size,theme",[(PHONE,"light"),(DESK,"dark")],ids=['390','1280'])
def test_scoped_calls_preserve_saved_lines_and_isolate_receipts(browser,env,monkeypatch,size,theme):
    c,p,panel=open_calls(browser,env,monkeypatch,size=size,theme=theme)
    try:
        suffix=str(size['width'])+'-'+theme
        assert p.evaluate('[requestsForCalls,requestsForPicks]')==[1,1]
        assert panel.locator('[data-rc-action=calls]').inner_text()=='Calls · 12'
        assert panel.locator('[data-rc-action=picks]').inner_text()=='My picks · 1'
        summary=panel.locator('.rc-summary').inner_text()
        assert 'of 10' in summary and '999' not in summary
        txt=panel.inner_text()
        for value in ['You · Over 37.5','66.5%','Grade B+','Estimate','Push','1 push excluded']:
            assert value in txt
        assert 'A+' not in txt and 'Filtered out' not in txt and 'Private rejected' not in txt
        assert panel.locator('a').get_attribute('href')=='/record'
        assert panel.locator('.rc-result.is-push').first.inner_text().endswith('Push')
        assert panel.locator('.rc-result.is-miss').first.inner_text().endswith('Miss')
        check_fit(p,panel)
        shot(p,'saved-calls-'+suffix)
        if size['width']<500:
            panel.locator('[data-rc-sort]').select_option('line/1')
        else:
            button=panel.locator('[data-key=line]')
            button.click()
            button.press('Enter')
            assert button.locator('..').get_attribute('aria-sort')=='ascending'
        panel.locator('[data-rc-action=more]').click()
        vals=panel.locator('tr:not(.rc-yours)>td:nth-child(2) b').evaluate_all("bs=>bs.map(b=>parseFloat(b.textContent.split(' ')[1]))")
        assert vals==sorted(vals) and len(vals)==12
        panel.locator('[data-rc-action=picks]').click()
        assert 'Private' in panel.inner_text() and 'Private rejected' not in panel.inner_text()
        assert '66.5%' not in panel.inner_text()
        check_fit(p,panel)
        shot(p,'saved-picks-'+suffix)
        # Keep the old unstamped objects around to exercise a stale /mine read.
        p.evaluate("""()=>{const h=document.querySelector('#hub-detail>.h-card-head');
          h.__v3Card.member='second-account';h.append(document.createComment('new account'));}""")
        p.wait_for_function("document.querySelector('.rc-panel table') && !document.querySelector('.rc-yours')")
        assert not panel.locator('[data-rc-action=picks]').count()
        assert 'Private' not in panel.inner_text()
        assert p.evaluate('requestsForCalls')==2
        check_fit(p,panel)
    finally:
        c.close()


@pytest.mark.parametrize('mode',['few','partial','missing-keys','no-data','no-grades','wrong-player','wrong-tab',
                                 'wrong-sport','disabled','error','defer'])
def test_past_call_guards(browser,env,monkeypatch,mode):
    c,p,panel=open_calls(browser,env,monkeypatch,mode=mode)
    try:
        if mode=='no-grades':
            assert not panel.locator('a[href^="/record"]').count()
        if mode=='disabled':
            tab3(p,'history')
            assert p.evaluate('[requestsForCalls,requestsForPicks]')==[0,0]
            assert not p.locator('.rc-panel').count()
            return
        if mode=='defer':
            assert panel.locator('[role=status]').is_visible()
            tab3(p,'results')
            p.evaluate('releaseCalls()')
            assert not p.locator('.rc-panel,[data-rc-mark],.rc-legend').count()
            tab3(p,'history')
            panel.locator('table').wait_for()
            assert p.evaluate('requestsForCalls')==2
        elif mode=='error':
            assert not panel.locator('table').count()
            panel.locator('[data-rc-action=retry]').click()
            panel.locator('table').wait_for()
            assert p.evaluate('requestsForCalls')==2
        elif mode in ['wrong-player','wrong-tab','wrong-sport']:
            assert panel.locator('[data-rc-action=retry]').is_visible()
            assert not panel.locator('table,.rc-yours').count()
        elif mode in ['few','partial']:
            assert not panel.locator('.rc-summary').count()
            assert panel.locator('table').is_visible()
            assert ('Only part' in panel.inner_text())==(mode=='partial')
        elif mode=='no-grades':
            assert 'Grade B+' not in panel.inner_text() and '66.5%' in panel.inner_text()
        else:
            assert 'No verified calls' in panel.inner_text()
            assert not panel.locator('table,.rc-yours').count()
        check_fit(p,panel)
    finally:
        c.close()


def marks(p):
    return p.locator('[data-rc-mark]').evaluate_all("bs=>bs.map(b=>+b.dataset.v3pBar).sort((a,b)=>a-b)")


@pytest.mark.parametrize('size,theme',[(PHONE,'dark'),(DESK,'light')],ids=['390','1280'])
def test_marks_follow_filtered_results_and_larger_windows(browser,env,monkeypatch,size,theme):
    c,p,panel=open_calls(browser,env,monkeypatch,size=size,theme=theme)
    try:
        tab3(p,'results')
        p.locator('[data-v3p-n="10"]').click()
        p.locator('.rc-legend').wait_for()
        assert marks(p)==[0,1,2,3,4,5,7,9]
        before=p.locator('#hub-decision').inner_text()
        bar=p.locator('[data-v3p-bar="0"]')
        assert 'Over 37.5' in bar.get_attribute('aria-description')
        assert p.locator('[data-v3p-bar="1"]').get_attribute('data-rc-mark')=='='
        assert p.locator('[data-v3p-bar="2"]').get_attribute('data-rc-mark')=='E'
        bar.click()
        assert 'Over 37.5' in p.locator('.rc-legend').inner_text()
        plot=p.locator('.v3p-top2 .v3p-c2__plot')
        plot.evaluate("el=>el.scrollIntoView({block:'center'})")
        assert plot.evaluate("""el=>getComputedStyle(el.querySelector('[data-rc-mark]'),'::after').content!=='none'""")
        shot(p,'record-marks-'+str(size['width'])+'-'+theme)
        p.locator('[data-v3p-n="all"]').click()
        assert marks(p)==[0,1,2,3,4,5,7,9,10,12,14,17]
        p.locator('.v3s-scroll').evaluate("el=>el.scrollLeft=0")
        assert not p.locator('[data-v3p-bar="23"]').get_attribute('data-rc-mark')
        action(p,'open').click()
        group=p.locator('[data-group=lan]')
        if not group.evaluate("el=>el.open"):
            group.locator('summary').click()
        group.locator('[data-value=Online]').click()
        action(p,'apply').click()
        p.wait_for_function("document.querySelectorAll('[data-v3p-bar]').length===11")
        assert marks(p)==[0,1,2,3,4,8]
        assert p.locator('[data-v3p-bar="0"]').get_attribute('data-rc-mark')=='='
        assert 'Over 35' in p.locator('[data-v3p-bar="0"]').get_attribute('aria-description')
        assert p.locator('#hub-decision').inner_text()==before
        assert p.evaluate('requestsForCalls')==1
        fit(p)
        action(p,'clear').click()
        p.locator('[data-v3p-n="5"]').click()
        assert marks(p)==[0,1,2,3,4]
        p.evaluate("""()=>{const head=document.querySelector('#hub-detail>.h-card-head');
          head.__v3Card.member='second-account';window.savedPicks=[];head.append(document.createComment('switch'));}""")
        p.wait_for_function("!document.querySelector('.rc-legend,[data-rc-mark]')")
        assert not p.locator('[data-v3p-bar][aria-description]').count()
        fit(p)
    finally:
        c.close()


@pytest.mark.parametrize('mode',['wrong-chart','duplicate-chart'])
def test_bar_join_requires_unique_provider_event_and_matching_actual(browser,env,monkeypatch,mode):
    c,p,panel=open_calls(browser,env,monkeypatch,mode=mode)
    try:
        tab3(p,'results')
        assert 0 not in marks(p) and 1 in marks(p)
        assert not p.locator('[data-v3p-bar="0"]').get_attribute('aria-description')
        fit(p)
    finally:
        c.close()


@pytest.mark.parametrize('sport',['nba','nfl'])
def test_verified_sports_receipts_no_public_or_nickname_join(browser,env,monkeypatch,sport):
    c,p,panel=open_calls(browser,env,monkeypatch,sport=sport,theme='dark')
    try:
        assert p.evaluate('[requestsForCalls,requestsForPicks]')==[0,1]
        assert 'My past picks' in panel.inner_text() and 'Corrected' in panel.inner_text()
        assert 'Pending' in panel.inner_text() and 'Private rejected' not in panel.inner_text()
        assert panel.locator('tbody tr').count()==3
        assert not panel.locator('.rc-summary').count()
        check_fit(p,panel)
        shot(p,'private-picks-'+sport)
        tab3(p,'results')
        assert marks(p)==[0,2]
        assert 'You tracked' in p.locator('[data-v3p-bar="0"]').get_attribute('aria-description')
        fit(p)
    finally:
        c.close()


@pytest.mark.parametrize('width,zoom',[(320,1),(390,1.5)])
def test_responsive_call_cards_and_offer_revision_guard(browser,env,monkeypatch,width,zoom):
    c,p,panel=open_calls(browser,env,monkeypatch,size={'width':width,'height':740})
    try:
        panel.evaluate('(el,z)=>el.style.zoom=z',zoom)
        panel.evaluate("el=>el.scrollIntoView({block:'start'})")
        check_fit(p,panel)
        shot(p,'saved-compact-'+str(width))
        panel.locator('[data-rc-action=picks]').click()
        check_fit(p,panel)
        tab3(p,'results')
        assert marks(p)
        p.evaluate("""()=>{
          const head=document.querySelector('#hub-detail>.h-card-head');
          head.__v3Card.doc.record.offer.revision='different-version';
          head.append(document.createComment('updated offer'));
        }""")
        p.wait_for_function("!document.querySelector('[data-rc-mark],[data-rc-full],.rc-legend')")
        assert p.evaluate('requestsForCalls')==1
        fit(p)
    finally:
        c.close()
