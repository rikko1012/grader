"""Isolated player split checks using the real member card and deterministic synthetic results."""
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from tests.test_upgrade_browser import browser, env, context, no_h_scroll  # noqa: F401
from tests.test_ui_v3_player_browser import setup, PHONE, DESK
from tests.test_ui_v3_card_layout3_browser import open3, ready3, tab3, tabs3
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.workspace_other_fixture import games
from tests.test_card_factors_browser import FLAGS, WANT

SHOTS = Path(os.environ.get("SPLIT_SHOTS", ""))


@pytest.fixture(autouse=True)
def switches(monkeypatch):
    for name in FLAGS:
        monkeypatch.setenv(name, "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_WHOP_PIXEL", "0")


FIXTURE = r"""
(() => {
  const original = window.fetch;
  window.reads = 0;
  // cards-1222: the read leaves with the tap, beside the card's own, and the answer below is made from the card. It waits for that card,
  // and is told before the card is first drawn (this observer is the page's first), so what it puts on the card is there from the start.
  const waiting = [], cardOf = id => { const h = document.querySelector('#hub-detail > .h-card-head')?.__v3Card; return h?.doc && String(h.doc.record.offer.offer_id) === id ? h : null; };
  new MutationObserver(() => { for (const w of waiting.slice()) if (cardOf(w.id)) { waiting.splice(waiting.indexOf(w), 1); w.done(); } }).observe(document, {childList: true, subtree: true});
  window.fetch = async function(input,...rest) {
    const url = new URL(input.url || input, location.href);
    if (url.pathname.endsWith('/api/upgrade/team-odds') && url.searchParams.get('sport')==='soccer' && window.qaCase!=='details') {
      return new Response(JSON.stringify({sport:'soccer',events:{}}),{headers:{'Content-Type':'application/json'}});
    }
    if (!url.pathname.endsWith('/api/upgrade/player-research')) return original.call(this,input,...rest);
    ++window.reads;
    if (!cardOf(url.searchParams.get('id'))) await new Promise(done => waiting.push({id: url.searchParams.get('id'), done}));
    const h = document.querySelector('#hub-detail > .h-card-head').__v3Card;
    const r = h.doc.record, line = +r.offer.line;
    if (url.searchParams.get('id')!==String(r.offer.offer_id)||url.searchParams.get('book')!==r.offer.platform||url.searchParams.get('sport')!==r.sport) throw Error('wrong query');
    h.member = 'fixture-account';
    const fake = JSON.parse(JSON.stringify(r));
    fake.offer.line = line + .5;
    fake.offer.offer_id = 'synthetic-alt';
    const side = document.querySelector('#hub-decision .h-side-toggle [aria-pressed=true]')?.dataset.id || r.scout.side || 'over';
    fake.scout = {side,grade:'B+',p_side:.65,['p_'+side]:.65};
    fake.state = {kind:'ready'};
    fake.offer[side] = {offered:true};
    window.qaOffer=fake;
    h.offers = [fake];
    const id = {sport:r.sport,book:r.offer.platform,id:r.offer.offer_id,revision:r.offer.revision,
      stat:r.market.stat,period:r.market.period,player:r.player.key,event_id:r.event.id};
    const rows = Array.from({length:24},(_,i)=>{
      const value = i % 4 === 1 ? line : i % 4 === 2 ? Math.max(0, line - 4.5) : line + 3.5;
      const parts = [Math.floor(value*.56),value-Math.floor(value*.56)];
      const maps = i%2?['Ancient','Nuke']:['Mirage','Inferno'];
      const common={value,date:'2026-11-'+String(27-i).padStart(2,'0'),opponent:'Fixture '+String(i+1).padStart(2,'0'),
        team:'First',event:i%2?'Open':'Finals',win_pct:[0,19.9,20,30,40,59.9,60,79,80,100][i%10],opponent_rank:1+i,
        result:i%3?'W':'L',season:2026,stats:{assists:i%9}};
      if (r.sport==='cs2') return {...common,lan:i===23?undefined:i%2===0,maps,values:parts,best_of:i%3?3:5,maps_played:2,
        maps_won:i%3,high_round:i%6===0,blowout:i%7===0,share_pct:12+i,finish:1+i%5,rounds:30+i,
        stats:{kills:value,deaths:19+i,hs:12,assists:i%9,rating:1+i/50},map_details:maps.map((name,j)=>({name,kills:parts[j],rounds:15+i/2}))};
      if (r.sport==='lol') return {...common,champs:i%2?['Z','C']:['Q'],role:i%2?'Top':'Mid'};
      return {...common,home:i%2===0,starter:i%4!==0,roof:i%2?'Open':'Closed',with_teammates:i%2?['First']:[],
        without_teammates:i%4===0?['First']:[],stats:{minutes:15+i,usage_pct:27+i/2,spread:i-12,qb_rating:96+i}};
    });
    if (window.qaCase==='map-labels') rows.forEach((g,i)=>{
      const names=[['Mirage','Inferno'],['Nuke','Mirage'],['Ancient','Dust2'],['Ancient','Nuke'],['Inferno','Dust2']];
      const scores=[[24,18],[15,22],[23,22],[14,15],[21,22],[20,16],[13,18],[16,24],[24,22],[18,16]];
      g.maps=names[i%names.length];g.values=scores[i%scores.length];g.value=g.stats.kills=g.values[0]+g.values[1];
      g.map_details=g.maps.map((name,j)=>({n:j+1,name,kills:g.values[j],rounds:Math.floor(g.rounds/2)+(j?g.rounds%2:0)}));
      if(i===20)g.value+=1; // A contradictory row must not draw the stack.
    });
    const out = {identity:id,series:rows,source:r.sport==='cs2'?'HLTV':'Saved game logs',
      comparable:true,history_scope:r.market.period,matchup:{},tonight:{opponent_rank:8,lan:true,best_of:3,
      role:r.sport==='cs2'?'Entry':'',maps:r.sport==='cs2'?['Mirage']:undefined,win_pct:67,odds_expires_at:new Date(Date.now()+900000).toISOString()}};
    if (r.sport==='cs2') out.teammates=[r.player.name,'Bravo','Charlie','Delta','Echo'].map((name,i)=>({name,share_pct:22-i,maps:10,kills:220-i*10}));
    if (['details','limited','expired-match','no-details','live-price'].includes(window.qaCase)) {
      const meta={as_of:'2026-11-20T18:30:00Z',source:'Fixture sports data'}, limited=window.qaCase==='limited';
      const shooting={games:14,days:120,zones:['At rim','Short midrange','Long midrange','Corner three']
        .map((name,i)=>({name,made:[21,13,6,0][i],attempts:[33,24,19,5][i],opp_allowed_pct:56-i*7,opp_rank:i+2,teams:30,opp_attempts:220+i})),
        tracking:[{label:'Pull-up attempts',value:8.25,n:12,unit:'per game'},{label:'Assisted makes',value:3.4,n:11,unit:'per game'}]};
      const weather={...meta,venue:'North Stadium',city:'Madison',state:'WI',temperature_f:0,wind_mph:12,precipitation_pct:0,
        sky:'Clear',indoor:false,surface:'Natural grass',forecast_for:'2026-11-20T20:00:00Z'};
      const tennis={...meta,surface:'Clay',court:'Court 2',round:'Quarterfinals',best_of:3,players:[
        {name:'Verified Player',rank:13,points:3250,seed:5,h2h:'1–2',last10:'7–3',streak:'W3',season:'25–17',surface:'Clay',season_surface:'5–3'},
        {name:'Test Opponent',rank:9,points:4289,seed:3,h2h:'2–1',last10:'6–4',streak:'W1',season:'31–15',surface:'Clay',season_surface:'9–2'}]};
      const soccer={...meta,lineup:['GK','DF','DF','DF','DF','MF','MF','MF','FW','FW','FW','FW']
        .map((role,i)=>({role,name:['A. Taylor','B. Harper','C. Green','D. Ward','E. Flores','F. Brooks','G. Hayes','H. James','I. Prince','J. Kent','K. Gray','L. López'][i],
          team:'Example FC',starter:i<11})), team_form:[{label:'Example FC · Shots for / against · last 5',value:'10.2 / 7.8'}]};
      if (r.sport==='soccer') {
        out.comparable=false;
        out.history_scope='regulation';
        out.tonight={...out.tonight,win_pct:37.17,opponent_pct:33.79,draw_pct:29.04,market_quotes:{team:150,draw:220,opponent:175},
          odds_kind:'american',odds_source:'Fixture market'};
      }
      if (r.sport==='tennis') out.tonight.surface='Clay';
      rows.forEach((g,i)=>{
        if(r.sport==='tennis')Object.assign(g,{surface:i%2?'Hard':'Clay',best_of:i%3?3:5,stats:{sets_played:2+i%2}});
        if(r.sport==='soccer'){
          g.value=2+i%3;
          g.stats=limited||window.qaCase==='no-details'?{}:{
            possession:i<8?49+i%10:undefined,opponent_possession:i<7?51-i%10:undefined,
            shots:g.value, shots_on_target:i===0?0:i===1?12:i<14?i%3:undefined};
        }
        if(r.sport==='lol'){
          g.stats.damage=100000;
          g.map_details=i%2?[{n:1,champion:'Z',damage:18000},{n:2,champion:'C',damage:25000}]:
            [{n:1,champion:'Q',damage:i<8?12000:undefined}];
          if(i<10)g.map_details[0].won=i%2===0;
          if(i===10)g.map_details[0].won='false';
          if(i===11){g.map_details[0].won=false;g.map_details.push({n:1,won:true});}
          if(i===12)g.map_details=[{n:2,won:true}];
          if(i>12)g.result='W';
        }
        if(r.sport==='nfl')Object.assign(g.stats,{wind_mph:4+i,temperature_f:16+i,red_zone_targets:i%5,red_zone_carries:i%4,
          pass_td:i%4,pass_int:i%2,rush_att:i%7,pass_yds:120+i*8,longest_completion:25+i});
        if(r.sport==='nba')Object.assign(g.stats,{shot_attempts:7+i,game_total:210+i,rest_days:i%5});
      });
      if (limited) {
        shooting.zones=[{name:'At rim',made:7,attempts:3}];
        delete weather.temperature_f;weather.precipitation_pct=102;weather.indoor=true;
        soccer.lineup=soccer.lineup.slice(0,3);soccer.lineup[0].name='<script>throw Error(1)</script>';
        delete out.tonight.market_quotes;
        tennis.players[1]={name:'Test Opponent',rank:9};
      }
      if (window.qaCase==='expired-match') out.tonight.odds_expires_at=new Date(Date.now()-360000).toISOString();
      if (window.qaCase==='live-price') out.tonight.odds_expires_at=new Date(Date.now()+4200).toISOString();
      if (window.qaCase!=='no-details') out.details={shooting,weather,tennis,soccer};
      else delete out.tonight.market_quotes;
    }
    if (window.qaCase==='stale') out.identity.revision='old';
    if (window.qaCase==='bad-source') out.source='unverified';
    if (window.qaCase==='invalid') out.series[0].value=null;
    if (window.qaCase==='expired') out.tonight.odds_expires_at=new Date(Date.now()-360000).toISOString();
    if (window.qaCase==='partial') out.tonight={lan:false,best_of:3,maps:[],opponent_rank:null};
    if (window.qaCase==='no-context') out.tonight={};
    if (window.qaCase==='no-history-field') out.tonight={surface:'Hard',role:'Entry'};
    if (window.qaCase==='odds-only') out.tonight={win_pct:67,odds_expires_at:out.tonight.odds_expires_at};
    if (window.qaCase==='few-prices') rows.forEach((g,i)=>{g.win_pct=i<2?[33,65][i]:null});
    if (window.qaCase==='stale-odds-only') out.tonight={win_pct:67,odds_expires_at:new Date(Date.now()-360000).toISOString()};
    if (window.qaCase==='slow') await new Promise(r=>{window.finish=r});
    return new Response(JSON.stringify(out),{status:window.qaCase==='failed'?503:200,
        headers:{'Content-Type':'application/json'}});
  };
})();
"""


VERIFIED = r"""
(() => {
  const raw=window.fetch;
  let docs, official;
  window.testReads=[];
  window.answer='valid';
  window.fetch=async function(input,...args) {
    const url=new URL(input.url||input,location.href), q=url.searchParams;
    if(url.pathname.endsWith('/api/upgrade/player-research')) {
      docs=await (await raw.call(this,input,...args)).json();
      const r=document.querySelector('.h-card-head').__v3Card.doc.record,s=r.scout;
      if(q.get('rev')!==String(r.offer.revision)) throw Error('missing revision');
      docs.split_market=r.sport==='cs2'?'kills:12':'kills:123';
      docs.series.forEach((g,i)=>{
        const maps=window.qaCase==='verify-seven'&&i===0?3:2, value=Math.round(g.value), part=Math.floor(value/maps);
        const values=Array.from({length:maps},(_,j)=>j===maps-1?value-(maps-1)*part:part);
        Object.assign(g,{research_id:'abcdef01234567.'+i,split_maps:maps,maps_played:maps,value,values,best_of:3,
          map_details:values.map((kills,j)=>({n:j+1,kills,rounds:20}))});
        if(window.qaCase==='verify-seven')g.champs=i<3?['Seven']:['Other'];
      });
      r.offer.over.offered=true;r.offer.under.offered=true;
      Object.assign(s,{letter_held:false,hold:false,chance_withheld:false,offer_fact:{actionable:true},rotation_split:false,line_chance:null});
      official={line:+r.offer.line,side:s.side,p_side:+s['p_'+s.side].toFixed(3)};
      if(window.qaCase==='verify-crossed')docs.series[0].map_details[0].n=3;
      if(window.qaCase==='verify-missing')delete docs.series[0].research_id;
      if(window.qaCase==='verify-held')s.chance_withheld=true;
      return new Response(JSON.stringify(docs),{headers:{'Content-Type':'application/json'}});
    }
    if(!url.pathname.endsWith('/api/upgrade/player-split'))return raw.call(this,input,...args);
    const line=+q.get('line'),ids=q.get('ids').split(','), identity={...docs.identity};
    const got=[...q.keys()].sort().join(',');
    if(got!=='book,id,ids,line,rev,sport'||q.get('sport')!==identity.sport||q.get('id')!==String(identity.id)
      ||q.get('book')!==identity.book||q.get('rev')!==String(identity.revision))throw Error('wrong split query');
    window.testReads.push({line,ids});
    const rows=ids.map(id=>docs.series.find(row=>row.research_id===id));
    const values=rows.map(g=>g.value).sort((a,b)=>a-b),n=values.length,k=Math.floor(n/2);
    const maps=rows.reduce((sum,g)=>sum+g.split_maps,0),avg=values.reduce((sum,v)=>sum+v,0)/n;
    const at=line===official.line?{side:official.side,p_side:official.p_side}:{side:'under',p_side:.564};
    const answer=window.answer;
    const chance={available:true,line,maps,thin:false,official:{...official,at_this_line:at},projection:line+2.6,
      ...(n===docs.series.length?at:{side:'over',p_side:.684}),p_push:Number.isInteger(line)?.035:0};
    const other=1-chance.p_side-(identity.sport==='lol'?chance.p_push:0);
    chance.p_over=chance.side==='over'?chance.p_side:other;
    chance.p_under=chance.side==='under'?chance.p_side:other;
    const out={identity,market:docs.split_market,line,ids:[...ids],n,maps,avg,median:n%2?values[k]:(values[k]+values[k-1])/2,thin:false,
      over:values.filter(v=>v>line).length,under:values.filter(v=>v<line).length,push:values.filter(v=>v===line).length,split_chance:chance};
    if(answer==='unavailable')out.split_chance={available:false,reason:'No verified distribution for this line.'};
    if(answer==='stale')identity.revision='different';
    if(answer==='line')out.line+=1;
    if(answer==='scope')out.market='kills:1';
    if(answer==='wrong-id')out.ids[0]='row-999';
    if(answer==='thin')chance.thin=true;
    if(answer==='maps')chance.maps+=2;
    if(answer==='official')chance.official.p_side=.3;
    if(answer==='mismatch')chance.official.at_this_line.p_side=.87;
    if(answer==='counts')out.over+=1;
    if(answer==='median')out.median+=1;
    if(answer==='defer')await new Promise(resolve=>{window.releaseOld=()=>{window.wasAborted=args[0].signal.aborted;resolve()}});
    return new Response(JSON.stringify(out),{status:answer==='error'?503:200,headers:{'Content-Type':'application/json'}});
  };
})();
"""


def open_fixture(browser, env, monkeypatch, size=PHONE, theme="dark", sport="cs2", mode="ok"):
    expanded = sport in ('soccer', 'tennis')
    if expanded:
        monkeypatch.setenv("SCOUT_UI_V3", "1")
    else:
        setup(env, monkeypatch, theme)
    if mode != 'source':
        # The stand-in answers the card's own research read. A phone that is quick enough has the first cards read ahead of the tap, all in one
        # answer that never passes it: the card then shows the server's games, not these (seen on GitHub's WebKit; five seconds before the tap do it anywhere).
        monkeypatch.setenv("SCOUT_CARDS_READY", "0")
    c = context(browser, env, size)
    # Test the returning member's card. The first-visit coach puts a modal
    # over the board, including the sport buttons selected by open3.
    c.add_init_script("try { localStorage.setItem('scout-tour-v1', 'seen'); } catch (_) {}")
    c.route("**/*", lambda route: route.continue_() if route.request.url.startswith(env.url + "/") else route.abort())
    script = "" if mode == 'source' else FIXTURE
    if mode.startswith('verify'):
        script += VERIFIED
    c.add_init_script("try{localStorage.setItem('scout-theme','%s');localStorage.setItem('scout-card-layout','3')}catch(e){};window.qaCase='%s';" % (theme, mode) + script)
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda error: p.errors.append(str(error)))
    p.set_default_timeout(6000)
    if expanded:
        p.goto(env.url + "/#scout/board?sport=" + sport)
        p.wait_for_selector("#hub-rows .h-player", timeout=30000)
        p.locator("#hub-rows .h-player").first.click()
        ready3(p)
    else:
        p.goto(env.url + "/#all-sports")
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
        open3(p, sport, WANT[sport][0])
    if mode != 'source':
        p.wait_for_selector('.v3s-tools')
    return c,p


def shot(p, name):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True,exist_ok=True)
        p.wait_for_timeout(150)
        p.screenshot(path=str(SHOTS/(name+'.png')))


def action(p, name):
    return p.locator('[data-split-action="%s"]' % name).first


def fit(p):
    no_h_scroll(p)
    assert not p.errors
    assert p.evaluate("""() => [...document.querySelectorAll(".v3s,.v3s-modal,.v3s-content,.v3s-row,.v3p-c2,.v3p-extra,.v3p-top2")]
      .filter(el=>el.offsetWidth && el.scrollWidth > el.clientWidth+1).map(el=>[el.className,el.clientWidth,el.scrollWidth])""") == []
    assert p.evaluate("""() => {
      const ctx = document.createElement('canvas').getContext('2d');
      function luminance(color){
        ctx.fillStyle=color;ctx.fillRect(0,0,1,1);
        return [...ctx.getImageData(0,0,1,1).data].slice(0,3).map(v=>v/255).map(v=>v<.04045?v/12.92:Math.pow((v+.055)/1.055,2.4))
          .reduce((sum,v,i)=>sum+[.2126,.7152,.0722][i]*v,.05);
      }
      return [...document.querySelectorAll('[data-preset-name],[data-split-line],[data-split-metric],[data-rx-trial],.v3s-jump select')].filter(el=>{
        const s=getComputedStyle(el), a=luminance(s.color), b=luminance(s.backgroundColor);
        return el.offsetWidth && Math.max(a,b)/Math.min(a,b)<4.5;
      }).map(el=>el.outerHTML);
    }""") == []


@pytest.mark.parametrize('width,theme', [(320, 'light'), (390, 'dark'), (1280, 'dark')])
def test_player_research_picker_and_role_shortcut(browser, env, monkeypatch, width, theme):
    from urllib.parse import parse_qs, urlsplit
    import research_focus as focus
    from tests.test_research_focus_browser import fake_source

    new_context = browser.new_context
    monkeypatch.setattr(browser, 'new_context', lambda **kw: new_context(has_touch=True, **kw))
    monkeypatch.setattr(focus, 'enabled', lambda: True)
    c, p = open_fixture(browser, env, monkeypatch, {'width': width, 'height': 850}, theme, mode='map-labels')
    try:
        r = p.evaluate("document.querySelector('#hub-detail .h-card-head').__v3Card.doc.record")
        anchor = focus._tag(r, dict(sport=r['sport'], book=r['offer']['platform'],
                                    id=str(r['offer']['offer_id']), revision=r['offer']['revision']))
        assert anchor
        requested = []

        def source(request):
            tab = parse_qs(urlsplit(request.request.url).query)['tab'][0]
            requested.append(tab)
            request.fulfill(json=dict(anchor=anchor, tab=tab, data=fake_source(anchor, tab)))

        p.route('**/research-focus?*', source)
        picker = p.get_by_role('combobox', name='All research tabs')
        strip = p.get_by_role('tablist', name='Research', exact=True)
        picker.wait_for()
        assert strip.get_by_role('combobox').count() == 0
        assert picker.input_value() == 'results'
        assert picker.evaluate("e=>Array.from(e.options,o=>[o.value,o.text])") == tabs3(p)
        assert picker.evaluate("""e=>{
            const b=e.getBoundingClientRect();
            return b.height>=44 && b.width>=44 && b.left>=e.closest('.v3p-tabs3').firstElementChild.getBoundingClientRect().right-1;
        }""")
        p.locator('.v3p-tabs3').evaluate("e=>e.scrollIntoView({block:'start'})")
        shot(p, f'tabs-{width}-{theme}')
        picker.evaluate("e=>e.addEventListener('pointerdown',a=>window.realPickerTap=a.isTrusted&&a.pointerType==='touch',{once:true})")
        picker.tap()
        assert p.evaluate("window.realPickerTap")
        picker.select_option('evidence')
        p.locator('.v3p-evfull3').wait_for()
        assert picker.input_value() == 'evidence'
        p.wait_for_function("""()=> {
          const b=document.querySelector('.v3p-tabs3 [aria-selected="true"]'), x=b.getBoundingClientRect(),
            s=b.parentElement.getBoundingClientRect();
          return b.dataset.v3pTab==='evidence' && x.left>=s.left-1 && x.right<=s.right+1;
        }""")
        picker.select_option('role')
        jump = p.get_by_role('button', name='View role & results in Matchup')
        jump.wait_for()
        shot(p, f'role-jump-{width}-{theme}')
        assert not requested
        slider = p.locator('.rf-panel [data-rf-win]')
        before = strip.bounding_box()['y']
        jump.tap()
        slider.wait_for()
        assert strip.bounding_box()['y'] <= before + 60
        assert requested == ['role']
        assert picker.input_value() == 'matchup'
        assert p.locator('.rf-panel button[value=role]').get_attribute('aria-pressed') == 'true'
        assert p.evaluate("document.querySelector('#hub-detail .h-card-head').__v3Card.doc.record") == r
        shot(p, f'role-results-{width}-{theme}')
        strip.locator('[data-v3p-tab=results]').tap()
        assert picker.input_value() == 'results'
        assert not slider.is_visible()
        fit(p)
    finally:
        c.close()


def test_evidence_line_history_refits_without_changing_its_own_resize_pass(browser, env, monkeypatch):
    c, p = open_fixture(browser, env, monkeypatch, {'width': 390, 'height': 850}, mode='map-labels')
    try:
        picker = p.get_by_role('combobox', name='All research tabs')
        picker.select_option('evidence')
        chart = p.locator('#hub-detail [data-hub-lh]')
        chart.wait_for()
        # The chart was initially drawn in a closed tab. Two frames allow
        # one notification and the next paint, even without a native resize.
        samples = chart.evaluate("""async el => {
            const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
            async function measure() {
                await frame(); await frame();
                const svg = el.querySelector('svg');
                return [el.clientWidth, svg.viewBox.baseVal.width,
                        [...svg.querySelectorAll('.lh-pt title')].map(t => t.textContent)];
            }
            const initial = await measure();
            el.style.width = '310px';
            el.style.width = '300px';
            const narrow = await measure();
            el.style.removeProperty('width');
            return [initial, narrow, await measure()];
        }""")
        initial, narrow, restored = samples
        assert initial == restored and initial[0] > narrow[0] == 300
        assert initial[2] and all(w == view and labels == initial[2] for w, view, labels in samples)
        assert not p.errors, p.errors
    finally:
        c.close()


def test_player_picker_reflows_and_keeps_native_action(browser, env, monkeypatch):
    import research_focus as focus
    monkeypatch.setattr(focus, 'enabled', lambda: False)
    c, p = open_fixture(browser, env, monkeypatch, {'width':320, 'height':850}, 'dark')
    try:
        picker = p.locator('.v3p-picker3 select')
        picker.wait_for()
        picker.select_option('role')
        assert p.locator('[data-v3p-role]').count() == 0
        # iPhone inserts a separate button immediately after the strip. A rebuilt
        # tablist must leave that element, its listener and its 88px slot intact.
        p.locator('.v3p-tabs3__in').evaluate("""strip=>{
           const b=document.createElement('button'); b.dataset.pgIos='1'; b.textContent='Line Lab';
           b.onclick=()=>window.nativeHits=(window.nativeHits||0)+1; strip.after(b);
        }""")
        picker.select_option('maps')
        native = p.locator('.v3p-tabs3 > button[data-pg-ios]')
        native.click()
        assert p.evaluate('window.nativeHits') == 1
        assert native.evaluate("""e=>{
          const b=e.getBoundingClientRect(), tabs=e.parentElement,
            a=tabs.querySelector('.v3p-picker3').getBoundingClientRect(),
            s=tabs.querySelector('.v3p-tabs3__in').getBoundingClientRect();
          return b.width>=88 && b.height>=44 && a.left>=s.right-1 && a.right<=b.left+1 && b.right<=innerWidth;
        }""")
        native.evaluate('e=>e.remove()')
        p.set_viewport_size({'width':1920,'height':920})
        picker.wait_for(state='hidden')
        assert p.locator('.v3p-tabs3__in').evaluate('s=>s.clientWidth>=s.scrollWidth-1')
        p.set_viewport_size({'width':320,'height':850})
        picker.wait_for()
        assert picker.input_value() == 'maps'
        assert p.locator('.v3p-picker3').count() == 1
        fit(p)
    finally:
        c.close()


@pytest.mark.parametrize('width,theme', [(320,'light'),(390,'dark'),(1280,'dark'),(1440,'light')])
def test_map_labels_and_game_log_jump(browser,env,monkeypatch,width,theme):
    c,p=open_fixture(browser,env,monkeypatch,{'width':width,'height':900},theme,mode='map-labels')
    try:
        suffix=f'{width}-{theme}'
        box=p.locator('.v3p-c2')
        box.evaluate("e=>e.scrollIntoView({block:'start'})")
        last=box.locator('[data-v3p-bar="0"]')
        assert last.locator('.v3s-part .v3s-slice strong').all_text_contents()==['24','18']
        assert last.locator('.v3s-part .v3s-slice>span').all_text_contents()==['Mirage','Inferno']
        assert 'M2 Inferno' in last.get_attribute('aria-label')
        if width>=1200:
            assert last.locator('.v3s-slice>span').first.is_visible()
        assert box.locator('.v3s-slice').evaluate_all("""nodes=>nodes.every(el=>
          !el.offsetWidth || (el.offsetWidth<=el.parentElement.clientWidth && el.offsetHeight<=el.parentElement.clientHeight))""")
        assert box.locator('.v3s-scroll').evaluate("""el=>{
          const bounds=el.getBoundingClientRect();
          return [...el.querySelectorAll('[data-v3p-bar] small')].every(t=>getComputedStyle(t).visibility==='hidden' ||
            (t.getBoundingClientRect().left>=bounds.left-1 && t.getBoundingClientRect().right<=bounds.right+1));
        }""")
        shot(p,'map-chart-'+suffix)
        box.locator('[data-v3p-n="5"]').first.click()
        assert last.locator('.v3s-slice strong').first.is_visible()
        box.evaluate("e=>e.scrollIntoView({block:'start'})")
        shot(p,'map-five-'+suffix)
        box.locator('[data-v3p-n="all"]').first.click()
        assert box.locator('[data-v3p-bar="20"] .v3s-part').count()==0
        box.locator('.v3s-log summary').click()
        log=box.locator('.v3s-log')
        log.evaluate("e=>e.scrollIntoView({block:'start'})")
        jump=log.locator('.v3s-jump select')
        jump.wait_for()
        assert jump.evaluate('e=>e.offsetHeight>=44')
        jump.select_option(label='Opponent rank')
        assert log.evaluate("""log=>{
          const left=log.querySelector('td').getBoundingClientRect();
          const target=log.querySelector('[data-field=opponent_rank]').getBoundingClientRect();
          const viewport=log.querySelector('.v3p-c2__scroll');
          return viewport.scrollLeft>0 && Math.abs(viewport.getBoundingClientRect().left-left.left)<2 &&
            target.left>=left.right && target.right<=viewport.getBoundingClientRect().right;
        }""")
        y=log.bounding_box()['y']
        assert log.locator('th').first.evaluate("e=>!['rgba(0, 0, 0, 0)','transparent'].includes(getComputedStyle(e).backgroundColor)")
        log.locator('button[data-field=opponent_rank]').click()
        assert log.locator('th[aria-sort]').get_attribute('aria-sort')=='ascending'
        assert abs(log.bounding_box()['y']-y)<25
        assert log.locator('tbody tr').first.get_attribute('data-v3s-row')=='0'
        # Repeat on the exact target without the test runner scrolling it into
        # view again. Any jump between clicks now misses the button and fails.
        header=log.locator('button[data-field=opponent_rank]').bounding_box()
        point=(header['x']+header['width']/2,header['y']+header['height']/2)
        p.mouse.click(*point)
        assert log.locator('tbody tr').first.get_attribute('data-v3s-row')=='23'
        p.mouse.click(*point)
        assert log.locator('tbody tr').first.get_attribute('data-v3s-row')=='0'
        assert abs(log.bounding_box()['y']-y)<25
        jump.select_option(label='Maps')
        log.evaluate("e=>e.scrollIntoView({block:'start'})")
        shot(p,'map-log-'+suffix)
        jump.select_option(label='Date')
        assert log.locator('.v3p-c2__scroll').evaluate('e=>e.scrollLeft<1')
        fit(p)
    finally:
        c.close()


def test_all_thin_price_bins_give_counts_and_usable_actions(browser,env,monkeypatch):
    c,p=open_fixture(browser,env,monkeypatch,{'width':320,'height':830},'light',mode='few-prices')
    try:
        tab3(p,'odds')
        bins=p.locator('.v3s-buckets.is-counts')
        assert bins.locator('button em').all_inner_texts()==['n=0','n=1','n=0','n=1','n=0']
        assert bins.locator('button i').count()==0
        assert bins.locator('button:enabled').count()==2
        assert 44<=bins.locator('button').first.bounding_box()['height']<90
        fit(p)
        p.locator('.v3s-panel').evaluate("e=>e.scrollIntoView({block:'start'})")
        shot(p,'odds-counts-320-light')
        bins.locator('button:enabled').first.click()
        assert p.locator('.v3p-c2__bar').count()==1
    finally:
        c.close()


@pytest.mark.parametrize('sport,width,theme', [
    ('cs2',320,'light'),('cs2',390,'dark'),('cs2',1280,'light'),('lol',390,'light')
])
def test_verified_rank_coverage_and_thin_price_bins(browser, env, monkeypatch, sport, width, theme):
    marker="if (window.qaCase==='slow')"
    assert marker in FIXTURE
    source="""
      rows.forEach((g,i)=>{
        g.win_pct=i<6?[4,15,23,27,31,64][i]:null;
        g.value=i<5?30:40;
        g.map_details=i===0?[{n:1,kills:15,team_kills:50,share_pct:30,finish:1},
          {n:2,kills:15,team_kills:75,share_pct:20,finish:3}]:[];
        if(i===1)g.map_details=[{n:1,kills:17,team_kills:20,share_pct:85,finish:1},
          {n:1,kills:13,team_kills:20,share_pct:65,finish:1}]; // duplicated map numbers
        if(i===2)g.map_details=[{n:1,kills:17,team_kills:9,share_pct:99,finish:1}];
        if(i===3)g.map_details=[{n:1,kills:17,team_kills:40,share_pct:42.5,finish:8}];
        if(r.sport==='lol'){
          if(i===0)g.map_sides=['Blue','Red'];
          if(i===1){g.map_sides=['Red','Red'];g.map_side='Red';}
          if(i===2){g.map_sides=['Blue'];g.map_side='Blue';}
          if(i===3)g.map_sides=['North'];
        }
      });
    """
    monkeypatch.setattr(sys.modules[__name__],'FIXTURE',FIXTURE.replace(marker,source+marker))
    c,p=open_fixture(browser,env,monkeypatch,{'width':width,'height':830},theme,sport=sport)
    try:
        tab3(p,'role')
        panel=p.locator('.v3s-panel')
        assert panel.locator('.v3s-ranks li').count()==5
        assert '1 of 2 '+('games' if sport=='lol' else 'maps') in panel.inner_text()
        assert '28.5%' in panel.inner_text()
        assert panel.locator('.v3s-ranks li').first.inner_text().startswith('50.0%')
        panel.evaluate("e=>e.scrollIntoView({block:'start'})")
        shot(p,'role-ranks-%s-%s-%s'%(sport,width,theme))
        fit(p)
        tab3(p,'odds')
        buckets=panel.locator('.v3s-buckets button')
        assert buckets.count()==5
        if sport=='cs2':
            assert buckets.nth(0).locator('b').count()==0
            assert 'Actual 30, 30' in buckets.nth(0).get_attribute('aria-label')
            assert 'Actual 40' in buckets.nth(3).get_attribute('aria-label')
            actual=panel.locator('.v3s-odds tbody td.v3s-actual')
            assert actual.count()==2
            assert actual.first.inner_text().split()==['Actual','30,','30']
            assert actual.last.inner_text().split()==['Actual','40']
            assert '—' not in panel.locator('.v3s-odds').inner_text()
            labels=buckets.evaluate_all("bs=>bs.map(b=>b.querySelector('small').getBoundingClientRect().top)")
            assert max(labels)-min(labels)<1
        else:
            assert buckets.nth(0).locator('b').inner_text()=='—'
        assert buckets.nth(0).locator('em').inner_text()=='n=2'
        assert buckets.nth(1).locator('b').inner_text()=='30.0'
        assert buckets.nth(1).locator('em').count()==0
        assert buckets.nth(2).is_disabled()
        assert buckets.nth(2).locator('em').inner_text()=='n=0'
        assert buckets.nth(3).get_attribute('class')=='is-now'
        if sport=='lol':
            assert '—' in buckets.nth(3).inner_text()
        assert panel.locator('.v3s-odds tbody tr').nth(1).locator('td').nth(2).inner_text()=='-20.9%'
        assert buckets.evaluate_all("""bs=>bs.every(b=>b.offsetWidth>=44&&b.offsetHeight>=44&&b.scrollWidth<=b.clientWidth+1)""")
        panel.evaluate("e=>e.scrollIntoView({block:'start'})")
        shot(p,'odds-thin-%s-%s-%s'%(sport,width,theme))
        fit(p)
        buckets.nth(0).click()
        assert p.locator('.v3p-c2__bar').count()==2
        if sport=='lol':
            action(p,'clear').click()
            action(p,'open').click()
            side=p.locator('details[data-group=map_side]')
            assert 'Game side' in side.locator('summary').inner_text()
            if side.get_attribute('open') is None:
                side.locator('summary').click()
            assert 'North' not in side.inner_text()
            side.locator('[data-value="Both sides"]').click()
            action(p,'apply').click()
            assert p.locator('.v3p-c2__bar').count()==1
    finally:
        c.close()


@pytest.mark.parametrize('width,height,theme', [
    (320,568,'light'), (375,812,'dark'), (390,844,'light'), (430,932,'dark'), (768,1024,'light'), (1280,900,'dark')
])
def test_dense_chart_taps_dates_and_keyboard(browser, env, monkeypatch, width, height, theme):
    c,p=open_fixture(browser,env,monkeypatch,{'width':width,'height':height},theme)
    try:
        box=p.locator('.v3p-top2 [data-split-chart]')
        for window in (5,10,15,20):
            p.locator('[data-v3p-n="%s"]' % window).first.click()
            assert box.locator('[data-v3p-bar]').count()==window
            assert box.evaluate("""plot=>{
                const bars=[...plot.querySelectorAll('[data-v3p-bar]')];
                const near=(a,b)=>a.right<=b.left+.5 || a.top>=b.bottom || a.bottom<=b.top;
                const check=selector=>{
                    const r=[...plot.querySelectorAll(selector)].filter(el=>getComputedStyle(el).visibility==='visible')
                        .map(el=>{const t=document.createRange();t.selectNodeContents(el);return t.getBoundingClientRect()});
                    return r.every((rect,i)=>!i||near(r[i-1],rect));
                };
                return bars.every(bar=>bar.getBoundingClientRect().width>=23.5) &&
                    check('[data-v3p-bar] b') && check('[data-v3p-bar] small');
            }"""),(width,window)
            fit(p)
        assert p.locator('.v3s-browse button').evaluate_all("""buttons=>buttons.length===2 &&
            buttons.every(b=>b.getBoundingClientRect().width>=43.5&&b.getBoundingClientRect().height>=43.5)""")
        area=p.locator('.v3s-scroll')
        if width <= 430:
            assert area.evaluate("e=>e.scrollLeft>0 && e.scrollWidth-e.scrollLeft-e.clientWidth<2")
            assert '–20 of 20' in p.locator('.v3s-window').inner_text()
            assert area.evaluate("""e=>{
                const tick=e.querySelector('.v3p-c2__axis i').getBoundingClientRect();
                return Math.abs(e.getBoundingClientRect().left-tick.left)<1;
            }""")
        box.evaluate("e=>e.scrollIntoView({block:'center'})")
        shot(p,'dense-chart-%s-%s'%(width,theme))
        # A change of period preselects the latest game on the host card.
        assert box.locator('[aria-pressed=true]').get_attribute('data-v3p-bar')=='0'
        action(p,'older').click()
        assert box.locator('[aria-pressed=true]').get_attribute('data-v3p-bar')=='1'
        box.locator('[aria-pressed=true]').press("Home")
        assert box.locator('[aria-pressed=true]').get_attribute('data-v3p-bar')=='19'
        assert action(p,'older').get_attribute('aria-disabled')=='true'
        assert area.evaluate('e=>e.scrollLeft<1')
        if width <= 430:
            p.wait_for_function("document.querySelector('.v3s-window').innerText.includes('1–')")
        action(p,'newer').click()
        assert box.locator('[aria-pressed=true]').get_attribute('data-v3p-bar')=='18'
        assert p.evaluate("document.activeElement.dataset.splitAction")=='newer'
        box.locator('[aria-pressed=true]').press("End")
        assert box.locator('[aria-pressed=true]').get_attribute('data-v3p-bar')=='0'
        assert area.evaluate('e=>e.scrollWidth-e.scrollLeft-e.clientWidth<2')
        box.locator('[aria-pressed=true]').press("ArrowLeft")
        assert box.locator('[aria-pressed=true]').get_attribute('data-v3p-bar')=='1'
        assert action(p,'newer').get_attribute('aria-disabled')=='false'
        box.locator('[aria-pressed=true]').press("Home")
        assert box.locator('[aria-pressed=true]').get_attribute('data-v3p-bar')=='19'
        assert area.evaluate('e=>e.scrollLeft<1')
        fit(p)
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390","1280"])
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_splits_chart_presets_and_log(browser, env, monkeypatch, size, theme):
    c,p=open_fixture(browser,env,monkeypatch,size,theme)
    try:
        suffix = str(size["width"]) + "-" + theme
        p.locator('.v3p-c2').evaluate("e=>e.scrollIntoView({block:'start'})")
        shot(p, 'chart-'+suffix)
        fit(p)
        assert {'odds','role','maps','duo'} <= set(dict(tabs3(p)))
        assert p.evaluate("reads") == 1
        original = p.locator('#hub-decision .h-dec-chance>b').first.inner_text()
        for n in [5,15,20,'all',10]:
            p.locator('[data-v3p-n="%s"]' % n).first.click()
            assert p.locator('.v3p-c2__bar').count()==(24 if n=='all' else n)
        assert p.locator('.v3p-c2__bar .v3s-part').count()==20
        assert p.locator('.v3p-c2__bar').last.get_attribute('aria-label').find("Mirage")>=0
        assert '(5/7)' in p.locator('.v3s-readout').inner_text()
        p.evaluate("""()=>{const h=document.querySelector('#hub-detail>.h-card-head').__v3Card;
          h.member='fixture-account'; h.offers=[qaOffer]}""")
        action(p,'raise').click()
        assert "B+" in p.locator('.v3s-offer').inner_text()
        assert "65.0%" in p.locator('.v3s-offer').inner_text()
        assert p.locator('#hub-decision .h-dec-chance>b').first.inner_text()==original
        action(p,'raise').click()
        assert 'No published grade' in p.locator('.v3s-offer').inner_text()
        action(p,'original').click()
        action(p,'open').focus()
        p.keyboard.press("Enter")
        p.wait_for_selector("dialog.v3s-modal[open]")
        assert '24 recorded' in p.locator('.v3s-distribution').inner_text()
        assert p.locator('.v3s-bounds input').evaluate_all("""els=>els.length===2 &&
            els.every(e=>e.offsetHeight>=44 && e.style.getPropertyValue('--bound')!=='')""")
        shot(p,'filters-'+suffix)
        fit(p)
        p.locator('[data-split-metric]').select_option('rounds')
        p.locator('[data-bound="1"]').press("End")
        p.locator('[data-bound="0"]').press("End")
        assert '1 of 24' in p.locator('[data-split-count]').inner_text()
        assert 'Small sample' in p.locator('[data-split-count]').inner_text()
        action(p,'reset').click()
        p.locator('[data-split-action=pick][data-field=lan][data-value=Online]').click()
        assert '11 of 24' in p.locator('[data-split-count]').inner_text()
        action(p,'bookmark').click()
        assert p.evaluate("document.activeElement.hasAttribute('data-preset-name')")
        p.locator('[data-preset-name]').fill('Online <series>')
        p.locator('[data-preset-name]').press('Enter')
        assert action(p,'saved').inner_text()=='Online <series>'
        assert p.locator('.v3s-saved series').count()==0
        action(p,'apply').click()
        assert p.locator('.v3p-c2__bar').count()==11
        action(p,'clear').click()
        action(p,'open').click()
        action(p,'saved').click()
        assert '11 of 24' in p.locator('[data-split-count]').inner_text()
        p.keyboard.press('Escape')
        p.wait_for_selector('.v3s-modal',state='detached')
        assert p.locator('.v3p-c2__bar').count()==24
        action(p,'tonight').click()
        assert p.locator('.v3p-c2__bar').count()==3
        assert 'Small sample' in p.locator('.v3s-readout').inner_text()
        p.locator('.v3p-c2').evaluate("e=>e.scrollIntoView({block:'start'})")
        shot(p,'tonight-'+suffix)
        p.locator('.v3s-log summary').click()
        p.locator('[data-split-action=sort][data-field=value]').click()
        assert p.locator('.v3s-log tbody tr').count()==3
        assert p.locator('.v3s-log th[aria-sort]').get_attribute('aria-sort')=='descending'
        p.locator('.v3s-log').evaluate("e=>e.scrollIntoView({block:'center'})")
        shot(p,'gamelog-'+suffix)
        fit(p)
        tab3(p,'role')
        p.locator('.v3p-extra').evaluate("e=>e.scrollIntoView({block:'start'})")
        assert 'Team kill share' in p.locator('.v3p-extra').inner_text()
        shot(p,'role-'+suffix)
        fit(p)
        tab3(p,'odds')
        p.locator('.v3p-extra').evaluate("e=>e.scrollIntoView({block:'start'})")
        fit(p)
        shot(p,'odds-'+suffix)
        assert p.locator('.v3s-table .is-now').count()==1
        p.locator('[data-split-action=odds][data-split-bin="4"]').last.click()
        assert p.locator('.v3p-c2__bar').count()==4
        assert p.locator('#hub-decision .h-dec-chance>b').first.inner_text()==original
        assert p.evaluate('reads')==1
        fit(p)
    finally:
        c.close()

@pytest.mark.parametrize("sport,key,metric",[("lol","champion","stats.assists"),("nba","with_teammates","stats.usage_pct"),("nfl","home","stats.qb_rating")])
def test_sport_fields(browser, env, monkeypatch, sport, key, metric):
    c,p=open_fixture(browser,env,monkeypatch,sport=sport)
    try:
        action(p,'open').click()
        p.locator('[data-split-metric]').select_option(metric)
        assert p.locator('[data-split-action=pick][data-field=lan]').count()==0
        assert p.locator('[data-group=map_one]').count()==0
        group=p.locator('[data-group="%s"]' % key)
        if not group.evaluate("d=>d.open"):
            group.locator("summary").click()
        group.locator("[data-split-action=pick]").first.click()
        assert "12 of 24" in p.locator("[data-split-count]").inner_text()
        if sport=='nba':
            group=p.locator('[data-group=without_teammates]')
            if not group.evaluate("d=>d.open"):
                group.locator('summary').click()
            group.locator("[data-split-action=pick]").first.click()
            assert "0 of 24" in p.locator("[data-split-count]").inner_text()
            action(p,'apply').click()
            assert p.locator('.v3p-c2__bar').count()==0
            assert 'No results match' in p.locator('.v3p-c2__none').inner_text()
            action(p,'clear').click()
            assert p.locator('.v3p-c2__bar').count()==24
        else:
            action(p,'apply').click()
            assert p.locator('.v3p-c2__bar').count()==12
        fit(p)
    finally:
        c.close()


SPORT_TABS = {'nba': 'shooting', 'nfl': 'weather', 'tennis': 'court', 'soccer': 'lineups'}


@pytest.mark.parametrize("size,theme", [(PHONE,"light"),(DESK,"dark")], ids=["phone","desktop"])
@pytest.mark.parametrize("sport", SPORT_TABS)
def test_sport_details(browser, env, expansion, monkeypatch, size, theme, sport):
    c, p = open_fixture(browser, env, monkeypatch, size, theme, sport=sport, mode='details')
    try:
        active=SPORT_TABS[sport]
        assert set(dict(tabs3(p))) & set(SPORT_TABS.values()) == {active}
        original=p.locator('#hub-decision').inner_text()
        tab3(p, active)
        assert not p.locator("#hub-card-body").is_visible()
        assert not p.locator("#hub-detail > .v3p-top2").is_visible()
        panel=p.locator('.v3p-extra[data-panel="'+active+'"] .v3s-sport')
        assert panel.is_visible()
        panel.evaluate("el=>el.scrollIntoView({block:'start'})")
        shot(p,'sport-'+sport+'-'+str(size['width'])+'-'+theme)
        content=panel.inner_text()
        if sport=='nba':
            assert panel.locator('.v3s-shot').count()==4
            assert panel.locator('.v3s-court text').count()==4
            assert '63.6%' in content and '0 / 5' in content and '#2 of 30' in content
            assert 'Pull-up attempts' in content and '8.3' in content and '12 games' in content
            keys=['shot_attempts','minutes','usage_pct','game_total','spread','rest_days']
        elif sport=='nfl':
            assert all(x in content for x in ['North Stadium','0°F','0%','12 mph','Natural grass','Forecast for'])
            keys=['wind_mph','temperature_f','red_zone_carries','red_zone_targets','qb_rating']
        elif sport=='tennis':
            assert all(x in content for x in ['Verified Player','Test Opponent','Best of 3','1–2','5–3','Clay','Quarterfinals','by opponent rank'])
            keys=['sets_played']
        else:
            assert panel.locator('.v3s-pitch li').count()==11
            assert 'Starting XI' in content and '10.2 / 7.8' in content
            # the match price is in Matchup on this card: said once, not again here
            assert 'Three-way moneyline' not in content and not panel.locator('.v3s-prices').count()
            tab3(p, 'matchup')
            assert p.locator('.v3p-extra h3',has_text='Match price').count()==1
            tab3(p, active)
            assert panel.locator('.v3s-soccer-shots li').count()==10
            assert '13 of 24 matches have both counts' in content
            assert '7 of 24 matches with both teams recorded' in content
            assert panel.locator('.v3s-soccer-shots li').first.locator('strong').text_content()=='0 on target / 2 shots'
            panel.locator('.v3s-soccer-shots').evaluate("el=>el.scrollIntoView({block:'start'})")
            shot(p,'soccer-shots-'+str(size['width'])+'-'+theme)
            panel.locator('summary',has_text='Substitutes').click()
            assert 'L. López' in panel.inner_text()
            keys=['possession','opponent_possession']
        fit(p)
        action(p,'explore').click()
        assert p.locator('[data-split-metric]').input_value()==('opponent_rank' if sport=='tennis' else 'stats.'+keys[0])
        assert all(p.locator('option[value="stats.'+k+'"]').count() for k in keys)
        if sport=='nfl':
            for stat, label in [('pass_td','Passing touchdowns'),('pass_int','Interceptions thrown'),
                                ('rush_att','Rush attempts'),('pass_yds','Passing yards'),('longest_completion','Longest completion')]:
                assert label in p.locator('option[value="stats.'+stat+'"]').first.inner_text()
        if sport=='tennis':
            assert p.locator('[data-group=surface]').count()==1 and p.locator('[data-group=best_of]').count()==1
            assert p.locator('[data-group=handedness],[data-group=opponent_handedness]').count()==0
        action(p,'cancel').click()
        assert p.locator('#hub-detail').get_attribute('data-v3tab')==active
        p.wait_for_function("document.activeElement.dataset.splitAction==='explore'")
        action(p,'explore').click()
        p.locator('[data-bound]').first.press('ArrowRight')
        action(p,'apply').click()
        p.wait_for_function("document.querySelector('#hub-detail').dataset.v3tab==='results'")
        assert p.locator('.v3p-extra').count()==0
        assert action(p,'remove').count()==1
        assert original==p.locator('#hub-decision').inner_text()
        fit(p)
    finally:
        c.close()


@pytest.mark.parametrize("sport", SPORT_TABS)
def test_partial_sport_details(browser, env, expansion, monkeypatch, sport):
    c, p = open_fixture(browser, env, monkeypatch, PHONE, 'dark', sport=sport, mode='limited')
    try:
        active=SPORT_TABS[sport]
        tab3(p, active)
        panel=p.locator('.v3p-extra .v3s-sport')
        panel.evaluate("el=>el.scrollIntoView({block:'start'})")
        shot(p,'limited-'+sport+'-390-dark')
        content=panel.inner_text()
        if sport=='nba':
            assert dict(tabs3(p))[active]=='Tracking'
            assert panel.locator('.v3s-court').count()==0
            assert 'Pull-up attempts' in content and 'At rim' not in content
        elif sport=='nfl':
            assert 'Indoor venue' in content and 'Outdoor conditions' in content
            assert 'Temperature' not in content and 'Precipitation' not in content
        elif sport=='tennis':
            assert panel.locator('.v3s-tennis tbody tr').first.locator('td').last.inner_text()=='#9'
            assert panel.locator('.v3s-tennis tbody tr').nth(1).locator('td').last.inner_text()=='—'
        else:
            assert panel.locator('.v3s-pitch,.v3s-prices,script').count()==0
            assert '3 listed starters' in content and 'Starting XI' not in content
            assert '<script>throw Error(1)</script>' in content
            assert 'Filter by' not in content
        fit(p)
    finally:
        c.close()


@pytest.mark.parametrize("mode", ["expired-match","no-details"])
def test_soccer_prices_require_full_unexpired_record(browser, env, expansion, monkeypatch, mode):
    c, p = open_fixture(browser, env, monkeypatch, sport='soccer', mode=mode)
    try:
        if mode=='expired-match':
            tab3(p, 'lineups')
            assert p.locator('.v3s-pitch').is_visible()
            assert not p.locator('.v3s-prices').count()
        else:
            assert 'lineups' not in dict(tabs3(p))
            assert p.locator('.v3p-game3.is-inline').is_visible()
        fit(p)
    finally:
        c.close()


def test_soccer_prices_expire_while_lineups_stay_open(browser, env, expansion, monkeypatch):
    c, p = open_fixture(browser, env, monkeypatch, sport='soccer', mode='live-price')
    try:
        tab3(p, 'matchup')
        market=p.locator('.v3p-extra .rx-oprice',has_text='Match price')
        assert 'Fixture market' in market.inner_text()
        tab3(p, 'lineups')
        assert not p.locator('.v3s-prices').count()                  # said once, in Matchup
        p.wait_for_timeout(5000)
        assert not p.locator('.v3s-prices').count()
        assert p.locator('#hub-detail').get_attribute('data-v3tab')=='lineups'
        assert p.locator('.v3s-pitch').is_visible()
        fit(p)
    finally:
        c.close()


@pytest.mark.parametrize('sport,expected', [('nba','At rim'),('nfl','North Stadium'),('tennis','4,289'),('soccer','Starting XI')])
def test_sport_details_from_local_source_files(browser, env, expansion, monkeypatch, sport, expected):
    """Exercise the actual API and renderer together without stubbing the research response."""
    now = datetime.now(timezone.utc)
    if sport in ('nba','nfl'):
        pid = 'nba:player:espn:301' if sport=='nba' else 'nfl:player:espn:401'
        eid = sport+':espn:1'
        start = env.sports.boards[sport][0]['events'][eid]['start_utc']
        if sport=='nfl':
            env.sports.history[pid] = dict(games('pass_yds',[265,237,280,267,284,201,219,298],'BUF'),family='football',league='nfl')
        hist = env.sports.history[pid]
        hist['player_id'] = pid
        sidecar = hist['research_context'] = {'event_id':eid,'start_utc':start,'opponent':'BOS' if sport=='nba' else 'BUF'}
        if sport=='nba':
            sidecar['shooting'] = {'as_of':now.isoformat(),'days':120,'games':10,'zones':[
                {'name':'At rim','made':19,'attempts':26,'opp_rank':4,'teams':30,'opp_attempts':300,'opp_allowed_pct':52.4}]}
        else:
            sidecar['weather'] = {'as_of':now.isoformat(),'forecast_for':start,'venue':'North Stadium','indoor':False,
                                  'temperature_f':17,'wind_mph':10,'precipitation_pct':0}
    else:
        doc = expansion[sport]
        start = datetime.fromisoformat(doc['offers'][0]['start'])
        events = doc.setdefault('research_events',{}).setdefault(sport+':event:1',[])
        if sport=='soccer':
            roles = ['Goalkeeper']+['Defender']*4+['Midfielder']*4+['Forward']*2
            xi = [['Player '+str(i+1),role,1] for i, role in enumerate(roles)]
            events.append({'xi':[['Example FC',xi]],'source':'espn','seen':int(now.timestamp()),'start':start.timestamp()})
        else:
            for name, rank in [('Verified Player','13 (3250 pts)'),('Test Opponent','9 (4289 pts)')]:
                events.append({'source':'thescore','group':'Match context','known_at':now.isoformat(),
                               'label':name+' · ATP rank','value':rank})
    c, p = open_fixture(browser, env, monkeypatch, sport=sport, mode='source')
    try:
        tab3(p, SPORT_TABS[sport])
        assert expected in p.locator('.v3p-extra').inner_text()
        if sport=='soccer':
            assert p.locator('.v3s-pitch li').count()==11
        assert not action(p,'retry').count()
        fit(p)
    finally:
        c.close()


@pytest.mark.parametrize("sport,size,theme", [("cs2", PHONE, "light"), ("cs2", DESK, "dark"), ("lol", PHONE, "dark")])
def test_verified_sample_and_line(browser, env, monkeypatch, sport, size, theme):
    c,p = open_fixture(browser, env, monkeypatch, size, theme, sport=sport, mode='verify')
    try:
        before=p.locator('#hub-decision').inner_text()
        assert p.evaluate('testReads')==[]
        action(p,'open').click()
        preview=p.locator('[data-split-estimate=preview]')
        assert preview.locator('.v3s-official').is_visible()
        published=preview.locator('.v3s-official').inner_text()
        for text in p.locator('#hub-decision .h-dec-pick .h-grade:visible,#hub-decision .v3p-sk>b:visible').all_text_contents():
            if text.strip() and text!='—':
                assert text.strip() in published
        group=p.locator('[data-group="%s"]' % ('lan' if sport=='cs2' else 'champion'))
        if not group.evaluate("el=>el.open"):
            group.locator('summary').click()
        group.locator('[data-split-action=pick]').first.click()
        preview.locator('.v3s-verified.is-sample').wait_for()
        assert '68.4%' in preview.inner_text() and 'Sample projection' in preview.inner_text()
        assert ('24 maps' if sport=='cs2' else '24 games') in preview.inner_text()
        p.locator('.v3s-content').evaluate("el=>el.scrollTop=el.scrollHeight")
        assert preview.evaluate("el=>el.getBoundingClientRect().bottom<innerHeight")
        shot(p, 'checked-'+sport+'-'+str(size['width'])+'-sheet')
        fit(p)
        action(p,'apply').click()
        chart=p.locator('[data-split-estimate=chart]')
        chart.locator('.v3s-verified.is-sample').wait_for()
        assert p.evaluate("testReads.length===1&&testReads[0].ids.length===12")
        p.locator('.v3p-c2').evaluate("el=>el.scrollIntoView({block:'start'})")
        shot(p, 'checked-'+sport+'-'+str(size['width'])+'-chart')
        p.locator('[data-v3p-n="5"]').first.click()
        p.wait_for_function("testReads.length===2")
        assert p.evaluate("testReads[1].ids.length===5")
        assert ('10 maps' if sport=='cs2' else '10 games') in chart.inner_text()
        action(p,'clear').click()
        p.wait_for_function("!document.querySelector('[data-split-estimate=chart]').textContent")
        action(p,'raise').click()
        action(p,'raise').click()
        chart.locator('.v3s-verified:not(.is-sample)').wait_for()
        assert '56.4%' in chart.inner_text() and 'Test line estimate' in chart.inner_text()
        assert p.evaluate('testReads.length===3 && testReads[2].ids.length===24')
        assert p.locator('#hub-decision').inner_text()==before
        fit(p)
    finally:
        c.close()


@pytest.mark.parametrize('mode', ['verify-held','verify-missing','verify-crossed'])
def test_verified_sample_requires_permission_and_identified_rows(browser,env,monkeypatch,mode):
    c,p = open_fixture(browser, env, monkeypatch, mode=mode)
    try:
        action(p,'raise').click()
        p.wait_for_timeout(650)
        assert p.evaluate('testReads')==[]
        assert not p.locator('.v3s-verified').count()
        fit(p)
    finally:
        c.close()


def test_verified_sample_withholds_a_thin_cut(browser,env,monkeypatch):
    c,p = open_fixture(browser, env, monkeypatch, mode='verify')
    try:
        action(p,'open').click()
        group=p.locator('[data-group=opponent]')
        if not group.evaluate('el=>el.open'):
            group.locator('summary').click()
        group.locator('[data-split-action=pick]').first.click()
        p.wait_for_timeout(500)
        assert 'An estimate needs at least 8 maps' in p.locator('[data-split-estimate=preview]').inner_text()
        action(p,'apply').click()
        p.wait_for_timeout(600)
        assert '2 maps' in p.locator('[data-split-estimate=chart]').inner_text()
        assert not p.locator('.v3s-verified').count()
        assert p.evaluate('testReads')==[]
        fit(p)
    finally:
        c.close()


def test_verified_sample_rejects_mismatches_and_late_results(browser,env,monkeypatch):
    c,p = open_fixture(browser, env, monkeypatch, mode='verify')
    try:
        chart=p.locator('[data-split-estimate=chart]')
        before=p.locator('#hub-decision').inner_text()
        for index, mode in enumerate(['unavailable','stale','line','scope','wrong-id','thin','maps','official','mismatch','counts','median','error']):
            p.evaluate("mode=>window.answer=mode",mode)
            action(p,'raise').click()
            p.wait_for_function('n=>testReads.length===n',arg=index+1)
            assert chart.locator('.v3s-verified').count()==0, mode
            assert ('No verified distribution' if mode=='unavailable' else 'could not be verified') in chart.inner_text()
        p.evaluate("window.answer='defer'")
        action(p,'raise').click()
        p.wait_for_function("typeof window.releaseOld==='function'")
        p.evaluate("window.answer='unavailable'")
        action(p,'raise').click()
        p.wait_for_function("document.querySelector('[data-split-estimate=chart]').textContent.includes('No verified distribution')")
        p.evaluate("releaseOld()")
        assert p.evaluate("wasAborted")
        assert 'No verified distribution' in chart.inner_text()
        assert not chart.locator('.v3s-verified').count()
        assert p.locator('#hub-decision').inner_text()==before
        fit(p)
    finally:
        c.close()


def test_verified_sample_seven_games_is_below_the_cutoff(browser,env,monkeypatch):
    c,p = open_fixture(browser, env, monkeypatch, sport='lol', mode='verify-seven')
    try:
        action(p,'open').click()
        group=p.locator('[data-group=champion]')
        if not group.evaluate('el=>el.open'):
            group.locator('summary').click()
        group.locator('[data-value=Seven]').click()
        p.wait_for_timeout(600)
        assert '7 games · An estimate needs at least 8 games' in p.locator('[data-split-estimate=preview]').inner_text()
        assert p.evaluate('testReads')==[]
        assert p.locator('.v3s-verified').count()==0
        fit(p)
    finally:
        c.close()


def test_first_game_result_requires_one_explicit_winner(browser, env, monkeypatch):
    c,p=open_fixture(browser,env,monkeypatch,sport='lol',mode='details')
    try:
        before=p.locator('#hub-decision').inner_text()
        action(p,'open').click()
        group=p.locator('[data-group=map_one]')
        assert 'Game 1 result' in group.locator('summary').inner_text()
        if not group.evaluate("d=>d.open"):
            group.locator('summary').click()
        group.locator('[data-value=Loss]').click()
        assert '5 of 24' in p.locator('[data-split-count]').inner_text()
        group.locator('[data-value=Win]').click()
        assert '10 of 24' in p.locator('[data-split-count]').inner_text()
        group.locator('[data-value=Loss]').click()
        action(p,'apply').click()
        assert p.locator('.v3p-c2__bar').count()==5
        assert before==p.locator('#hub-decision').inner_text()
        fit(p)
    finally:
        c.close()


def test_character_damage_uses_only_individual_games(browser, env, monkeypatch):
    c,p = open_fixture(browser, env, monkeypatch, sport='lol', mode='details')
    try:
        tab3(p, 'role')
        panel=p.locator('.v3p-extra')
        assert 'Damage by champion' in panel.inner_text() and '28 recorded games' in panel.inner_text()
        assert 'Healing' not in panel.inner_text()
        table=panel.locator('.v3s-characters')
        assert table.locator('tbody tr').count()==3
        assert table.locator('tr',has_text='Q').locator('td').all_text_contents()[:2]==['4','12,000']
        assert table.locator('tr',has_text='Z').locator('td').all_text_contents()[:2]==['12','18,000']
        table.evaluate("el=>el.scrollIntoView({block:'center'})")
        shot(p,'champion-damage-390-dark')
        fit(p)
        table.locator('[data-value=Q]').click()
        p.wait_for_function("document.querySelector('#hub-detail').dataset.v3tab==='results'")
        assert p.locator('.v3p-c2__bar').count()==12
        assert 'Champion' in action(p,'remove').inner_text()
        fit(p)
    finally:
        c.close()


def test_verified_sample_waits_for_slider_release(browser,env,monkeypatch):
    c,p = open_fixture(browser, env, monkeypatch, mode='verify')
    try:
        action(p,'open').click()
        p.locator('[data-split-metric]').select_option('opponent_rank')
        slider=p.locator('[data-bound]').first
        slider.scroll_into_view_if_needed()
        r=slider.bounding_box()
        p.mouse.move(r['x']+5,r['y']+r['height']/2)
        p.mouse.down()
        p.mouse.move(r['x']+r['width']*.4,r['y']+r['height']/2,steps=5)
        p.wait_for_timeout(600)
        assert p.evaluate("testReads.length")==0
        p.mouse.up()
        p.locator('[data-split-estimate=preview] .v3s-verified').wait_for()
        assert p.evaluate("testReads.length")==1
        fit(p)
    finally:
        c.close()


@pytest.mark.parametrize("mode",["stale","invalid","bad-source","failed"])
def test_validation_and_retry(browser,env,monkeypatch,mode):
    c,p=open_fixture(browser,env,monkeypatch,mode=mode)
    try:
        assert action(p,'retry').is_visible()
        assert '24' not in p.locator('.v3s-readout').inner_text()
        assert p.locator('.v3p-c2__bar').count()>0
        assert 'role' not in dict(tabs3(p))
        p.evaluate("qaCase='ok'")
        action(p,'retry').click()
        p.wait_for_selector('[data-v3p-tab=role]')
        assert p.evaluate('reads')==2
        fit(p)
    finally:
        c.close()


def test_late_response_keeps_tab_and_focus(browser,env,monkeypatch):
    c,p=open_fixture(browser,env,monkeypatch,mode='slow')
    try:
        tab3(p,'maps')
        p.locator('[data-v3p-tab=maps]').focus()
        p.evaluate('finish()')
        p.wait_for_selector('[data-v3p-tab=odds]')
        assert p.locator('#hub-detail').get_attribute('data-v3tab')=='maps'
        assert p.evaluate("document.activeElement.dataset.v3pTab")=='maps'
        assert p.evaluate('reads')==1
        p.locator('[data-v3p-tab=maps]').press('ArrowLeft')
        assert p.locator('#hub-detail').get_attribute('data-v3tab')=='results'
        fit(p)
    finally:
        c.close()


def test_discard_old_request_at_line_change(browser,env,monkeypatch):
    c,p=open_fixture(browser,env,monkeypatch,mode='slow')
    try:
        p.evaluate("qaCase='failed'")
        line = p.locator('#hub-card-line')
        choice = line.locator('option').filter(has_text="34.5").first
        line.select_option(value=choice.get_attribute('value'))
        p.wait_for_selector('[data-split-action=retry]')
        assert p.locator('[data-split-line]').input_value()=='34.5'
        p.evaluate("finish()")
        p.wait_for_timeout(150)
        assert action(p,'retry').is_visible()
        assert 'role' not in dict(tabs3(p))
        assert p.evaluate('reads')==2
        fit(p)
    finally:
        c.close()


def test_expired_odds_and_invalid_offers(browser,env,monkeypatch):
    c,p=open_fixture(browser,env,monkeypatch,mode='expired')
    try:
        tab3(p,'odds')
        assert p.locator('.v3s-table .is-now').count()==0
        assert 'Tonight’s win chance' not in p.locator('.v3p-extra').inner_text()
        tab3(p,'results')
        p.evaluate("""()=>{const card=document.querySelector('#hub-detail>.h-card-head').__v3Card;
          const forged=Array.from({length:11},()=>JSON.parse(JSON.stringify(qaOffer)));
          forged[0].event.id='wrong';
          forged[1].player.key='wrong';
          forged[2].market.period='wrong';
          forged[3].market.stat='wrong';
          forged[4].scout.letter_held=true;
          forged[5].offer[forged[5].scout.side].offered=false;
          forged[6].scout.chance_withheld=true;
          forged[7].scout.offer_fact={actionable:false};
          forged[8].scout.rotation_split=true;
          forged[9].offer.expires_at='2001-01-01T00:00:00Z';
          forged[10].event.start_utc='2001-01-01T00:00:00Z';
          card.offers=forged}""")
        action(p,'raise').click()
        assert 'No published grade' in p.locator('.v3s-offer').inner_text()
        line = p.locator('[data-split-line]')
        line.fill('41.25')
        line.press('Enter')
        assert line.input_value()=='41.25'
        assert 'No published grade' in p.locator('.v3s-offer').inner_text()
        p.evaluate("""()=>{const card=document.querySelector('#hub-detail>.h-card-head').__v3Card;
          qaOffer.scout.shown={basis:'excl_push',p_push:.05,['p_'+qaOffer.scout.side]:.683};
          card.offers=[qaOffer]}""")
        line.fill('39')
        line.press('Enter')
        assert '68.3%' in p.locator('.v3s-offer').inner_text()
        assert 'push 5.0%' in p.locator('.v3s-offer').inner_text()
        assert '65.0%' not in p.locator('.v3s-offer').inner_text()
        fit(p)
    finally:
        c.close()


@pytest.mark.parametrize("mode,fields,count", [
    ("partial", ["lan", "best_of"], 7),   # Explicit false means Online. The row with no LAN flag is excluded.
    ("odds-only", ["odds"], 4),
    ("stale-odds-only", [], 0),
    ("no-context", [], 0),
    ("no-history-field", [], 0),
])
def test_tonight_uses_only_available_facts(browser, env, monkeypatch, mode, fields, count):
    c, p = open_fixture(browser, env, monkeypatch, mode=mode)
    try:
        button = action(p, 'tonight')
        if fields:
            button.click()
            assert p.locator('[data-split-action=remove]').evaluate_all("els => els.map(e => e.dataset.field)") == fields
            assert p.locator('.v3p-c2__bar').count() == count
            if mode == 'partial':
                assert 'Online' in p.locator('.v3s-tools').inner_text()
        else:
            assert button.count() == 0
            action(p, 'open').click()
            assert action(p, 'preview').count() == 0
        fit(p)
    finally:
        c.close()


def test_late_context_preserves_draft_and_focus(browser, env, monkeypatch):
    c, p = open_fixture(browser, env, monkeypatch, mode='slow')
    try:
        action(p, 'open').click()
        p.locator('[data-split-metric]').select_option('value')
        lower = p.locator('[data-bound="0"]')
        lower.press('ArrowRight')
        before = p.locator('[data-split-draft]').inner_text()
        p.evaluate("finish()")
        p.wait_for_function("document.querySelector('.v3s-modal header p').textContent.includes('HLTV')")
        assert p.evaluate("document.activeElement.dataset.bound") == '0'
        assert p.locator('[data-split-draft]').inner_text() == before
        assert p.locator('[data-split-metric]').input_value() == 'value'
        p.keyboard.press("Escape")
        p.wait_for_selector('.v3s-modal', state='detached')
        assert p.locator('[data-split-action=remove]').count() == 0
        assert p.evaluate("reads") == 1
        fit(p)
    finally:
        c.close()


def test_local_presets_are_member_scoped_and_deletable(browser, env, monkeypatch):
    c, p = open_fixture(browser, env, monkeypatch)
    try:
        def member(key):
            p.evaluate("key=>{document.querySelector('#hub-detail>.h-card-head').__v3Card.member=key}", key)
        member('fixture-one')
        action(p, 'open').click()
        p.locator('[data-split-action=pick][data-field=lan][data-value=LAN]').click()
        p.locator('[data-preset-name]').fill('LAN only')
        action(p, 'save').click()
        assert action(p, 'saved').inner_text() == 'LAN only'
        action(p, 'cancel').click()
        member('fixture-two')
        action(p, 'open').click()
        assert action(p, 'saved').count() == 0
        action(p, 'cancel').click()
        member('fixture-one')
        action(p, 'open').click()
        assert action(p, 'saved').inner_text() == 'LAN only'
        action(p, 'forget').click()
        assert action(p, 'saved').count() == 0
        fit(p)
    finally:
        c.close()


def test_held_letter_keeps_one_visible_stake_and_the_accessible_label(browser, env, monkeypatch):
    c, p = open_fixture(browser, env, monkeypatch, size=DESK)
    try:
        rail = p.locator('#hub-decision > .h-dec-chance')
        # The shared live-shaped fixture can either publish or hold a letter.
        # Reproduce gradeChip's held-letter markup independently of that policy.
        rail.evaluate("""node => {
            const grade=node.querySelector('.h-dec-pick');
            grade.innerHTML='<span class="h-grade-text">Lean Over</span><small class="h-grade-tag">0U</small>';
            node.querySelector('.h-dec-stake').textContent='Stake 0U';
        }""")
        rail.locator('.h-dec-pick .h-grade-tag').wait_for(state='hidden')
        assert rail.locator('.h-dec-pick .h-grade-text').inner_text() == 'Lean Over'
        assert rail.locator('.h-dec-pick .h-grade-tag').text_content() == '0U'
        assert rail.locator('.h-dec-pick .h-grade-tag').is_hidden()
        assert rail.locator('.v3p-sk b').is_visible()
        assert rail.locator('.v3p-sk b').inner_text() == '0U'
        assert rail.locator('.v3p-sk').get_attribute('aria-hidden') == 'true'
        assert rail.locator('.h-dec-stake.v3p-sr').text_content() == 'Stake 0U'
        assert rail.locator('.h-dec-stake.v3p-sr').get_attribute('aria-hidden') is None
        shot(p, 'held-letter-stake')
        rail.locator('.h-dec-pick').evaluate("""grade=>{
            grade.innerHTML='<span class="h-grade">B</span><small class="h-grade-tag">Best prop</small>';
        }""")
        assert rail.locator('.h-dec-pick .h-grade-tag').is_visible()
        fit(p)
    finally:
        c.close()


def test_app_action_survives_tab_changes_and_uses_the_selected_offer(browser, env, monkeypatch):
    """Emulate the native button beside the tablist, without introducing a native bridge."""
    c, p = open_fixture(browser, env, monkeypatch)
    try:
        p.evaluate("""() => {
          const row=document.querySelector('#hub-detail>.v3p-tabs3');
          const action=document.createElement('button');
          action.textContent='Line Lab';action.dataset.appAction='fixture';action.type='button';
          action.addEventListener('click',()=>{
            const doc=document.querySelector('#hub-detail>.h-card-head').__v3Card.doc;
            window.labSelection={line:doc.record.offer.line,count:doc.history.series.length};
          });
          row.style.display='flex';row.append(action);
        }""")
        anchor = p.locator('#hub-detail>.v3p-tabs3>[data-app-action=fixture]')
        anchor.click()
        original = p.evaluate('labSelection')
        assert original['line'] == 38.5
        action(p, 'raise').click()
        action(p, 'tonight').click()
        for tab in ('maps', 'role', 'results'):
            tab3(p, tab)
            assert anchor.count() == 1
        p.evaluate("window.labSelection=null")
        anchor.click()
        assert p.evaluate('labSelection') == original
        assert p.locator('[data-split-line]').input_value() == "39"
        assert p.locator('.v3p-c2__bar').count() == 3
        fit(p)
    finally:
        c.close()


@pytest.mark.parametrize("size,theme", [(PHONE,"light"),(DESK,"dark")])
def test_replay_preserves_full_history_when_matchup_filters_the_chart(browser, env, monkeypatch, size, theme):
    # The fixture swaps the card's offers when the research is asked for, and Line Replay rightly shows nothing once the quote it chose is
    # gone: the swap must come before the first paint, so this card asks the old way (a later swap fails with either way of asking).
    monkeypatch.setenv("SCOUT_FAST_PAGES", "0")
    c, p = open_fixture(browser,env,monkeypatch,size,theme,mode='slow')
    try:
        prefix = "panel-"+str(size['width'])+'-'+theme+'-'
        p.evaluate("""()=>{
          const head=document.querySelector('#hub-detail>.h-card-head'),h=head.__v3Card,r=h.doc.record;
          const q=JSON.parse(JSON.stringify(qaOffer)),other=JSON.parse(JSON.stringify(qaOffer));
          q.offer.line=41.5;q.offer.offer_id='qa-2';
          other.offer.offer_id='qa-3';other.market.stat='headshots';other.market.stat_label='Headshots';
          h.offers=[r,qaOffer,q];h.markets=[r,qaOffer,q,other];
          window.beforeLine=r.offer.line;
          head.append(document.createComment('fixture changes'));
        }""")
        p.wait_for_selector('.v3p-market-links .rx-markets')
        assert p.locator('.v3p-market-links [data-hub=player-market]').count()==2
        tab3(p,'history')
        trial=p.locator('[data-rx-trial]').first
        assert trial.is_visible()
        trial.select_option('1')
        p.evaluate('finish()')
        p.wait_for_selector('[data-v3p-tab=matchup]')
        assert p.locator('#hub-detail').get_attribute('data-v3tab')=='history'
        assert trial.input_value()=='1'
        assert p.locator('.rx-replay:visible .rx-tiles').first.locator('i').count()==10
        if size['width'] >= 1024:
            # The selection rail owns the left grid column. All new rows use the right column.
            assert p.evaluate("""()=>{
              const rect=selector=>document.querySelector(selector).getBoundingClientRect();
              const d=rect('#hub-decision');
              return ['.v3p-market-links','.v3p-tabs3','.v3p-extra'].every(s=>rect(s).left>=d.right-1);
            }""")
        p.locator('#hub-detail').evaluate("e=>e.scrollTop=0")
        shot(p,prefix+'markets')
        p.locator('.v3p-extra').evaluate("e=>e.scrollIntoView({block:'start'})")
        shot(p,prefix+'history')
        fit(p)
        tab3(p,'matchup')
        assert '67%' in p.locator('.v3p-extra').inner_text() or '67.0%' in p.locator('.v3p-extra').inner_text()
        p.locator('.v3p-extra').evaluate("e=>e.scrollIntoView({block:'start'})")
        shot(p,prefix+'matchup')
        fit(p)
        p.locator('.v3p-extra [data-split-action=odds]').click()
        assert p.locator('#hub-detail').get_attribute('data-v3tab')=='results'
        assert p.locator('.v3p-c2__bar').count()==4
        tab3(p,'history')
        assert trial.input_value()=='1'
        assert p.locator('.rx-replay:visible .rx-tiles').first.locator('i').count()==10
        assert p.evaluate("document.querySelector('#hub-detail>.h-card-head').__v3Card.doc.record.offer.line===beforeLine")
        assert p.evaluate("reads")==1
        fit(p)
    finally:c.close()


CLASHES = """() => { const seen = [...document.querySelectorAll('#hub-detail .v3p-c2__bar')].map(n => n.querySelector('b')).filter(b => getComputedStyle(b).visibility === 'visible');
  const at = seen.map(b => { const r = document.createRange(); r.selectNodeContents(b); const q = r.getBoundingClientRect(); return [q.left, q.right, q.top, q.bottom]; }).sort((a, b) => a[0] - b[0]);
  return {bars: document.querySelectorAll('#hub-detail .v3p-c2__bar').length, shown: seen.map(b => b.textContent),
    clash: at.slice(1).filter((b, i) => b[0] < at[i][1] - .5 && b[2] < at[i][3] && b[3] > at[i][2]).length}; }"""


@pytest.mark.parametrize("digits", [3, 1])
def test_seventeen_results_on_a_phone_never_print_over_each_other(browser, env, monkeypatch, digits):
    """afterreview-1225: the card without the splits tools printed 17 passing-yards totals over one another at 402 px"""
    import json
    setup(env, monkeypatch, "dark")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    monkeypatch.setenv("SCOUT_CARDS_READY", "0")
    c = context(browser, env, {"width": 402, "height": 874})
    top = 100 if digits == 3 else 1

    def longer(route):
        got = route.fetch()
        try:
            doc = got.json()
        except ValueError:
            return route.fulfill(response=got)
        if isinstance(doc, dict) and isinstance(doc.get("history"), dict) and doc["history"].get("series"):
            one = doc["history"]["series"][0]
            doc["history"]["series"] = [dict(one, value=top * (2 + i % 3) + (i * 7 if digits == 3 else 0), date=f"2026-{12 - i // 3:02d}-{20 - i % 3 * 7:02d}") for i in range(17)]
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(doc))
        route.fulfill(response=got)
    c.route("**/api/upgrade/**", longer)
    c.add_init_script("try{localStorage.setItem('scout-card-layout','3')}catch(e){}")
    p = c.new_page()
    try:
        p.goto(env.url + "/#all-sports")
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
        open3(p, "nfl", WANT["nfl"][0])
        p.locator("#hub-detail [data-v3p-n='20'], #hub-detail [data-v3p-pn='20']").first.click()
        p.wait_for_function("document.querySelectorAll('#hub-detail .v3p-c2__bar').length === 17")
        s = p.evaluate(CLASHES)
        assert s["clash"] == 0 and (len(s["shown"]) <= 1 if digits == 3 else len(s["shown"]) == 17), s     # only a picked bar; one digit has room and stays
        bar = p.locator("#hub-detail .v3p-c2__bar").nth(8)
        bar.click()
        p.wait_for_timeout(200)
        s = p.evaluate(CLASHES)
        assert s["clash"] == 0 and bar.locator("b").inner_text() in s["shown"], s                 # a tapped result shows its number
    finally:
        c.close()
