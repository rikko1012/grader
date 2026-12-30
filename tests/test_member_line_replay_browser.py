"""Line Replay inside the real member card, with deterministic local results."""
import pytest

from tests import test_player_splits_browser as split
from tests.test_player_splits_browser import (  # noqa: F401
    DESK, PHONE, browser, env, fit, open_fixture, shot, switches, tab3,
)

NARROW = {"width": 320, "height": 670}
PANEL = '#hub-detail [data-line-replay]'
DATA = r"""
    const base=Math.floor(line);
    const games=[1,-2,0,2,-1,1,-1,4,2,3];
    out.series=games.map((v,i)=>({value:base+v,opponent:'Rivals '+(i+1),
      date:'2026-05-'+String(19-i).padStart(2,'0')}));
    if (r.sport==='cs2') out.series.forEach(g=>{
      g.maps=r.market.period==='map1'?['Ancient']:['Ancient','Mirage'];
      g.values=g.maps.length===1?[g.value]:[18,g.value-18];
    });
    const copy=q=>JSON.parse(JSON.stringify(q));
    const alt=(book,label,offset)=>{
      const q=copy(r);
      Object.assign(q.offer,{offer_id:'fixture-'+book,platform:book,platform_label:label,line:base+offset,revision:'r-'+book});
      return q;
    };
    const pp=alt('prizepicks','PrizePicks',2), dk=alt('draftkings','DraftKings',1);
    window.lrCase={h,r,side,pp,dk,out,copy,base};
    h.offers=[r,pp,dk];
    h.markets=h.offers;
    window.lrUpdate=()=>document.querySelector('#hub-detail>.h-card-head').append(document.createComment('local fixture'));
"""


def open_replay(browser, env, monkeypatch, size=PHONE, theme="dark", sport="cs2", extra=""):
    marker = "if (window.qaCase==='slow')"
    assert marker in split.FIXTURE
    monkeypatch.setattr(split, "FIXTURE", split.FIXTURE.replace(marker, DATA + extra + "\n    " + marker))
    c, p = open_fixture(browser, env, monkeypatch, size, theme, sport=sport)
    tab3(p, 'history')
    return c, p, p.locator(PANEL)


def check_fit(p, panel):
    fit(p)
    # Include the native select, which the base card also themes.
    assert panel.evaluate("""node=>{
        function lum(col) {
          return col.match(/[0-9.]+/g).slice(0,3).map(v=>v/255)
            .map(v=>v<=.04045?v/12.92:Math.pow((v+.055)/1.055,2.4))
            .reduce((sum,v,i)=>sum+[.2126,.7152,.0722][i]*v,.05);
        }
        return [...node.querySelectorAll('select')].every(el=>{
          const style=getComputedStyle(el), a=lum(style.color),b=lum(style.backgroundColor);
          return Math.max(a,b)/Math.min(a,b)>=4.5;
        });
    }""")
    assert panel.evaluate("""node=>[node,...node.querySelectorAll('table,td,th,.lr-offer,button')].filter(
        e=>e.clientWidth && e.scrollWidth>e.clientWidth+1).map(e=>[e.outerHTML.slice(0,90),e.clientWidth,e.scrollWidth])""") == []
    assert panel.evaluate("""node=>[...node.querySelectorAll('button,select')].filter(e=>
        e.getBoundingClientRect().width<43.5||e.getBoundingClientRect().height<43.5).map(e=>e.outerHTML)""") == []


@pytest.mark.parametrize("size,theme", [(NARROW, "dark"), (PHONE, "light"), (DESK, "dark")], ids=["320","390","desktop"])
def test_compare_and_isolate(browser, env, monkeypatch, size, theme):
    c, p, panel = open_replay(browser, env, monkeypatch, size, theme)
    try:
        panel.wait_for()
        panel.evaluate("el=>el.scrollIntoView({block:'start'})")
        check_fit(p,panel)
        shot(p, f"line-replay-{size['width']}-{theme}")
        assert panel.count() == 1
        assert "4 of 10 results change" in panel.inner_text()
        assert panel.locator('.lr-heading span').inner_text() == '10 series'
        assert 'Maps 1-2' in panel.locator('.lr-stat').inner_text()
        assert panel.locator('thead th').first.inner_text() == 'Series'
        assert panel.locator('.lr-offer strong').all_text_contents() == ['Underdog','PrizePicks']
        icons=panel.locator('.lr-offer .pg-book-logo')
        assert icons.evaluate_all("els=>els.map(el=>el.dataset.book)") == ['underdog','prizepicks']
        assert icons.evaluate_all("""els=>els.every(el=>el.getAttribute('aria-hidden')==='true' &&
            el.clientWidth>=16 && el.clientHeight===el.clientWidth && getComputedStyle(el).backgroundImage!=='none')""")
        assert panel.locator('.lr-offer>b').all_text_contents() == ['Over 38.5', 'Over 40.0']
        assert panel.locator('.lr-offer>span').all_text_contents() == ['6/10 over · 0 tied', '2/10 over · 2 tied']
        before = p.evaluate("""()=>[JSON.stringify(lrCase.r),JSON.stringify(lrCase.h.offers),
            document.querySelector('#hub-decision').innerText,document.querySelector('#hub-card-line').value,
            reads,JSON.stringify(localStorage)]""")
        calls=[]
        p.on('request',lambda req:calls.append(req.method+' '+req.url.split('?')[0]))
        picker = panel.locator('select').element_handle()
        swap_button = panel.locator('[data-lr=swap]').element_handle()
        panel.locator('[data-lr=isolate]').click()
        assert panel.locator('tbody tr').count() == panel.locator('tr[data-changed]').count() == 4
        assert panel.locator('time').evaluate_all('els=>els.map(e=>e.dateTime)') == [
            '2026-05-19','2026-05-16','2026-05-14','2026-05-11']
        assert panel.locator('tbody tr:first-child td').all_text_contents() == ['39','Over','Under']
        assert panel.locator('tbody tr:nth-child(2) td').all_text_contents() == ['40','Over','Tied']
        assert 'Rivals 4' in panel.inner_text()
        check_fit(p,panel)
        shot(p, f"line-replay-{size['width']}-{theme}-isolated")
        swap = panel.locator('[data-lr=swap]')
        for i in range(4):
            swap.press('Enter')
            assert swap.evaluate('el=>document.activeElement===el')
            assert icons.first.get_attribute('data-book') == ('prizepicks' if not i % 2 else 'underdog')
            assert panel.locator('tbody tr:first-child td').all_text_contents() == (
                ['39','Under','Over'] if not i % 2 else ['39','Over','Under'])
        panel.locator('[data-lr=isolate]').press('Space')
        assert panel.locator('tbody tr').count() == 10
        choice = panel.locator('select')
        for index in ['1','0','1']:
            choice.select_option(index)
            assert choice.input_value() == index
            assert picker.evaluate("n => n.isConnected")
            assert swap_button.evaluate("n => n.isConnected")
            assert ('2 of 10' if index=='1' else '4 of 10') in panel.inner_text()
        assert panel.locator('tbody tr:first-child td').all_text_contents() == ['39','Over','Tied']
        assert not [req for req in calls if req.startswith('POST') or '/api/upgrade/' in req]
        assert before == p.evaluate("""()=>[JSON.stringify(lrCase.r),JSON.stringify(lrCase.h.offers),
            document.querySelector('#hub-decision').innerText,document.querySelector('#hub-card-line').value,
            reads,JSON.stringify(localStorage)]""")
        tab3(p,'results')
        tab3(p,'history')
        assert choice.input_value()=='1'
        assert p.evaluate('reads')==1
        check_fit(p,panel)
    finally:
        c.close()


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_grade_disabled_research_respects_chosen_side(browser, env, monkeypatch, sport):
    c, p, panel = open_replay(browser, env, monkeypatch, sport=sport)
    try:
        panel.wait_for()
        assert p.evaluate("lrCase.r.scout.hold.short") in ["Letters switched off","No grade yet"]
        side = p.evaluate("lrCase.side")
        assert panel.locator(".lr-offer>b").first.inner_text().lower().startswith(side+' ')
        assert p.evaluate("lrCase.r.offer[lrCase.side].offered && lrCase.pp.offer[lrCase.side].offered")
        assert not set(panel.inner_text().lower().split()) & {"model","chance","odds","stake","grade","bet","units"}
        assert panel.locator('thead th').first.inner_text() == 'Game'
        assert panel.locator('.lr-heading span').inner_text() == '10 games'
        assert panel.locator("[data-hub],a").count()==0
        assert panel.locator("tbody tr:nth-child(4) td").all_text_contents()[1:] == ["Over","Tied"]
        check_fit(p,panel)
        p.evaluate("""()=>{lrCase.h.offers=[lrCase.r,lrCase.pp];
          lrCase.pp.scout.hold.short='Ruled out';lrUpdate()}""")
        panel.wait_for(state="detached")
        assert not p.errors
    finally:
        c.close()


def test_lines_beside_the_standard_one_are_compared_without_a_letter(browser, env, monkeypatch):
    """only the standard line is graded since Dec 23 (hold std_line on every other one): its past results are still a comparison"""
    held = "for (const q of [pp,dk]) q.scout.hold={code:'std_line',label:'Model estimate',short:'Graded at '+base+' \u00b7 B'};"
    c, p, panel = open_replay(browser, env, monkeypatch, sport="nba", extra=held)
    try:
        panel.wait_for()
        assert panel.locator("[data-lr=alt] option").count() == 2
        assert "DraftKings" in panel.locator("[data-lr=alt] option:checked").inner_text()          # base + 1, not PrizePicks at base + 2
        words = panel.inner_text()
        assert "Graded" not in words and "%" not in words and not set(words.lower().split()) & {"model", "chance", "grade", "stake", "units", "lean"}
        check_fit(p, panel)
        p.evaluate("""()=>{lrCase.h.offers=[lrCase.r,lrCase.pp,lrCase.dk];
          for(const q of [lrCase.pp,lrCase.dk])q.scout.hold={code:'out',short:'Ruled out'};lrUpdate()}""")
        panel.wait_for(state="detached")
        assert not p.errors
    finally:
        c.close()


def test_single_map_scope_one_observation_per_series_and_no_art_fallback(browser, env, monkeypatch):
    marker = "const fake = JSON.parse(JSON.stringify(r));"
    monkeypatch.setattr(split, "FIXTURE", split.FIXTURE.replace(marker,
        "Object.assign(r.market,{period:'map1',period_label:'Map 1'});" + marker))
    c,p,panel=open_replay(browser,env,monkeypatch,extra="""
      h.offers=[r,pp];
      Object.assign(pp.offer,{platform:'fixturebook',platform_label:'Fixture Sports'});
    """)
    try:
        panel.wait_for()
        assert panel.locator('.lr-stat').inner_text()=='Kills · Map 1'
        assert panel.locator('.lr-heading span').inner_text()=='10 series'
        assert panel.locator('.lr-offer strong').last.inner_text()=='Fixture Sports'
        assert panel.locator('.lr-offer .pg-book-logo').count()==1
        panel.get_by_role('button',name='Show all 10 series').click()
        assert panel.locator('tbody tr').count()==10
        assert 'game' not in panel.inner_text().lower()
        check_fit(p,panel)
    finally:
        c.close()


def test_exact_match_or_omit(browser, env, monkeypatch):
    """Drive many independent mismatches through the actual Lines tab."""
    c, p, panel = open_replay(browser, env, monkeypatch)
    try:
        panel.wait_for()
        failures = p.evaluate("""async()=>{
          const {h,r,pp,copy,side}=lrCase, orig=copy(pp), expires=t=>new Date(h.now()+t).toISOString();
          const tests=[
            ['same book',q=>q.offer.platform=r.offer.platform],
            ['same line',q=>q.offer.line=r.offer.line],
            ['other event',q=>q.event.id='hltv:888'],
            ['rescheduled',q=>q.event.start_utc=expires(7200000)],
            ['other date',q=>q.event.date='2026-04-08'],
            ['uncertain event',q=>q.event.id_kind='derived'],
            ['other format',q=>q.event.best_of=5],
            ['name only',q=>q.player.key=null],
            ['different player ID',q=>q.player.id=1002],
            ['team conflict',q=>q.player.team='First'],
            ['opponent conflict',q=>q.player.opponent='Different'],
            ['same player another sport',q=>q.sport='cod'],
            ['another stat',q=>q.market.stat='hs'],
            ['another period',q=>q.market.period='map1'],
            ['subtype',q=>q.market.metric_subtype='first_kill'],
            ['different metric',q=>q.market.metric='opening'],
            ['another unit',q=>q.market.unit='percent'],
            ['missing side',q=>delete q.offer[side]],
            ['not offered',q=>q.offer[side].offered=false],
            ['held',q=>q.scout.hold={short:'Ruled out'}],
            ['withheld',q=>q.scout.chance_withheld=true],
            ['letter held',q=>q.scout.letter_held=true],
            ['conflict',q=>q.scout.offer_fact={actionable:false}],
            ['state held',q=>q.state.kind='held'],
            ['unknown amount',q=>q.offer.line=null],
            ['numeric string',q=>q.offer.line='39'],
            ['unknown revision',q=>q.offer.revision=''],
            ['missing observed',q=>q.offer.seen_at=null],
            ['expired quote',q=>q.offer.expires_at=expires(-100)],
            ['stale quote',q=>q.offer.seen_at=expires(-1805000)],
            ['future quote',q=>q.offer.seen_at=expires(1805000)],
            ['locked',q=>q.event.lock_utc=expires(-100)],
            ['removed',q=>q.offer.withdrawn=true],
            ['suspended',q=>q.offer[side].suspended=true],
            ['started',q=>q.event.status='started'],
            ['on hold',q=>q.forecast_pending=true],
            ['reference only',q=>q.extra={reference_only:true}],
            ['wrong base revision',(q,b)=>b.offer.revision='different'],
            ['wrong base line',(q,b)=>b.offer.line=11.5],
            ['inactive base',(q,b)=>b.offer[side].offered=false],
            ['no base',(q,b,rows)=>rows.shift()],
            ['duplicate offer with conflict',(q,b,rows)=>rows.push({...q,offer:{...q.offer,line:70}})]
          ];
          const failures=[];
          for(const [name,change] of tests){
            const q=copy(orig),b=copy(r);
            h.offers=[b,q];change(q,b,h.offers);
            lrUpdate();
            await new Promise(res=>requestAnimationFrame(()=>requestAnimationFrame(res)));
            if(document.querySelector('#hub-detail [data-line-replay]'))failures.push(name);
          }
          h.offers=[r,orig];lrUpdate();
          return failures;
        }""")
        assert failures==[]
        panel.wait_for()
        assert panel.locator("select").count()==0
        assert 'Over 40.0' in panel.inner_text()
        assert not p.errors
    finally:
        c.close()


def test_history_exclusions_unknowns_and_zero_switches(browser, env, monkeypatch):
    extra = """
      h.offers=[r,pp];
      const g=out.series;
      g[0].dnp=true;g[1].forfeit=true;g[2].void=true;g[3].opponent='Unknown';g[4].date='2026-02-31';
      g[5].period='map3';g[6].stat='hs';g[8].completed=false;
      g[7].opponent='Rivals <img onerror=alert(1)>';
    """
    c,p,panel = open_replay(browser, env, monkeypatch, extra=extra)
    try:
        panel.wait_for()
        assert "0 of 2 results change" in panel.inner_text()
        assert panel.locator('tbody tr').count() == 2
        assert panel.locator('[data-lr=isolate], img').count() == 0
        assert "Rivals <img" in panel.inner_text()
        assert panel.locator('tbody tr:first-child td').all_text_contents() == ['42','Over','Over']
        check_fit(p,panel)
    finally:
        c.close()


def test_no_comparable_history_no_panel(browser, env, monkeypatch):
    c,p,panel = open_replay(browser,env,monkeypatch)
    try:
        panel.wait_for()
        # Inject at the playerExtras boundary. Empty series in the optional
        # provider alone would correctly fall back to the accepted card.
        assert p.evaluate("""async()=>{
          const V=window.ScoutV3, paint=V.lineReplay;
          const row={date:'2026-05-01', opponent:'Rivals', value:39};
          const missing=[null, {comparable:true,rows:[]}, {comparable:false,rows:[row]},
             {comparable:true,rows:[row,{...row,value:40}]},
             {comparable:true,rows:[{...row,value:null},{...row,value:NaN},{...row,value:'39'}]},
             {comparable:true,rows:[{...row,dnp:true},{...row,forfeit:true},{...row,void:true}]},
             {comparable:true,rows:[{...row,date:'unknown'},{...row,opponent:null}]}];
          const failed=[];
          for(const [i,sample] of missing.entries()){
            V.lineReplay=ctx=>paint({...ctx,sample});lrUpdate();
            await new Promise(res=>requestAnimationFrame(()=>requestAnimationFrame(res)));
            if(document.querySelector('[data-line-replay],.rx-runback'))failed.push(i);
          }
          V.lineReplay=paint;lrUpdate();return failed;
        }""")==[]
        panel.wait_for()
        assert p.evaluate("reads")==1
        assert not p.errors
    finally:
        c.close()


def test_optional_history_preserves_shared_tabs_and_native_picker(browser, env, monkeypatch):
    c, p, panel = open_replay(browser, env, monkeypatch)
    try:
        panel.wait_for()
        tab3(p, 'results')
        p.evaluate("""() => {
          const V = window.ScoutV3, original = V.playerExtras;
          const box = document.querySelector('#hub-detail');
          window.tabRail = box.querySelector('.v3p-tabs3__in');
          window.nativeTabs = box.querySelector('.v3p-picker3 select');
          window.sharedTabs = [...tabRail.children].filter(b => b.dataset.v3pTab !== 'history');
          V.playerExtras = ctx => ({...original(ctx),history:''});
          window.bringHistoryBack = () => { V.playerExtras = original; lrUpdate(); };
          lrUpdate();
        }""")
        for visible in (False, True):
            if visible:
                p.evaluate('bringHistoryBack()')
            p.wait_for_function("""visible => !!document.querySelector('#hub-detail [data-v3p-tab="history"]') === visible""", arg=visible)
            assert p.evaluate("""() => tabRail.isConnected && nativeTabs.isConnected &&
              sharedTabs.every(b => b.parentNode === tabRail) && nativeTabs.value === 'results' &&
              JSON.stringify([...nativeTabs.options].map(o=>o.value)) ===
              JSON.stringify([...tabRail.children].map(b=>b.dataset.v3pTab))""")
        p.locator('#hub-detail .v3p-picker3 select').select_option('history', force=True)
        panel.wait_for()
        assert p.evaluate('reads') == 1
        assert not p.errors
    finally:
        c.close()


def test_withdrawal_and_expiry_never_replace_selected_line(browser, env, monkeypatch):
    c,p,panel = open_replay(browser,env,monkeypatch)
    try:
        panel.wait_for()
        panel.locator('select').select_option("1")
        assert 'Over 39.0' in panel.inner_text()
        p.evaluate("""()=>{lrCase.h.offers=[lrCase.r,qaOffer];lrUpdate()}""")
        panel.wait_for(state='detached')
        assert p.locator('#hub-detail .rx-runback').count()==0
        p.evaluate("""()=>{const {r,h,pp,dk}=lrCase;
          dk.offer.expires_at=new Date(h.now()+1500).toISOString();h.offers=[r,pp,dk];lrUpdate()}""")
        panel.wait_for()
        assert 'Over 39.0' in panel.inner_text()
        panel.wait_for(state="hidden",timeout=4000)
        assert p.evaluate('reads')==1
        assert not p.errors
    finally:
        c.close()
