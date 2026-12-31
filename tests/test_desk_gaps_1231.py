"""Pick'em numbers compare only where the two identified offers overlap."""
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]

PRELUDE = r"""
const assert = require('node:assert/strict');
const D = require('./web/v3/desk-data.js'), G = require('./web/v3/desk-gaps.js');
assert.equal(globalThis.PGDeskGaps,G);
const now = Date.parse('2030-02-01T00:00:00Z'), start = now + 3600000;
const iso = n => new Date(n).toISOString();
const cfg = {sport:'nba',now,maxAgeMs:1800000};
function offer(book,line,side = 'both',age = 1000) {
  const value = dir => ({offered:side === 'both' || side === dir,payout:book === 'underdog' ? 1 : null});
  return {sport:'nba',state:{kind:'ok'},research_only:true,
    event:{id:'nba:espn:123',id_kind:'canonical',status:'scheduled',start_utc:iso(start),
      label:'CHA at SA',lock_utc:iso(start),teams:['SAS','CHA']},
    player:{id:'nba:player:espn:555',key:'nbaplayerespn555',team:'SA',opponent:'CHA',name:'Sample Guard',role:'PG'},
    market:{stat:'points',period:'full_game',stat_label:'Points',period_label:'Full game',line_type:'standard'},
    offer:{line,platform:book,platform_label:book,offer_id:book+':'+line,revision:'r1',seen_at:iso(now-age),
      over:value('over'),under:value('under')},
    scout:{projection:18,side:'over',p_over:.58,p_under:.42,p_push:0,units:0,model_version:'test-v1'}};
}
const pp = (line=21.5,side,age) => offer('prizepicks',line,side,age);
const ud = (line=22.5,side,age) => offer('underdog',line,side,age);
const build = (records,extra={},c=cfg) => D.build({records,...extra},c);
const gaps = (...records) => G.rows(build(records),now);
const pair = ({side,gap,better,other}) => [side,gap,better.q.book,better.line,other.q.book,other.line];
const both = [['over',1,'prizepicks',21.5,'underdog',22.5],['under',1,'underdog',22.5,'prizepicks',21.5]];
"""


def check(js):
    node = shutil.which('node')
    if not node:
        pytest.skip('Requires Node')
    process = subprocess.run(
        [node, '-'], input=PRELUDE + js, cwd=ROOT, text=True, encoding='utf-8',
        capture_output=True, timeout=20,
    )
    assert process.returncode == 0, process.stderr


def test_research_both_directions_held_and_adjustments_no_stake():
    check(r"""
    const a = pp(), b = ud();
    b.offer.over.payout=1.1;
    const data = build([a,b]), before = JSON.stringify(data);
    const rows = G.rows(data,now);
    assert.deepEqual(rows.map(pair),both);
    assert.equal(rows[0].adjusted,true);
    assert.equal(rows[1].adjusted,false);
    assert.ok(rows.every(x=>x.held && !x.whole && x.until === now + cfg.maxAgeMs - 1000));
    assert.ok(rows.every(x=>!('units' in x || 'stake' in x || 'edge' in x || 'ev' in x)));
    assert.equal(rows[0].better.q.row,a);
    assert.equal(rows[0].other.q.row,b);
    assert.equal(rows[0].better.g.id,data.groups[0].id);
    assert.equal(rows[0].better.g,rows[1].other.g);
    assert.equal(rows[0].pid,a.player.id);
    assert.equal(rows[0].player,a.player.key);
    assert.equal(rows[0].event,a.event.id);
    assert.equal(rows[0].periodLabel,'Full game');
    assert.notEqual(rows[0].id,rows[1].id);
    assert.equal(JSON.stringify(data),before);
    assert.deepEqual(G.rows(build([b,a])).map(x=>x.id),rows.map(x=>x.id));
    assert.equal(gaps(pp(21),ud()).every(x=>x.whole),true);
    assert.deepEqual(gaps(pp(),ud(21.5)),[]);
    assert.deepEqual(G.rows({...data,groups:[data.groups[0]]}),[]);
    """)


def test_extrema_and_ties_resolved_per_offered_side_without_crossing_apps():
    check(r"""
    assert.deepEqual(gaps(pp(),ud(22.5,'over')).map(pair),[both[0]]);
    assert.deepEqual(gaps(pp(21.5,'under'),ud()).map(pair),[both[1]]);
    assert.deepEqual(gaps(pp(21.5,'over'),ud(22.5,'under')),[]);
    const a=pp(), b=ud(), c=offer('sleeper',24.5,'over'), d=offer('dabble',24.5,'over',500);
    assert.deepEqual(gaps(a,b,c,d).map(pair),[['over',3,'prizepicks',21.5,'dabble',24.5],both[1]]);
    assert.deepEqual(gaps(a,b,c,d).map(pair),gaps(d,c,b,a).map(pair));
    for (const [book,alias] of [['underdog','underdogfantasy'],['betr','betr_picks'],['draftkings_pick6','pick6']])
      assert.deepEqual(gaps(offer(book,22.5),offer(alias,19.5)),[]);
    assert.deepEqual(gaps(pp(),ud(),ud(23.5)),[]); // multiple standards at exactly the same time
    assert.deepEqual(gaps(pp(),ud(),ud(23.5,'over',50)).map(pair),[['over',2,'prizepicks',21.5,'underdog',23.5]]);
    assert.deepEqual(gaps(pp(),offer('fanduel',24.5),offer('polymarket',25.5)),[]);
    const many=[pp(),ud(),offer('sleeper',24.5)];
    const other=many.slice(0,2).map(r=>({...r,player:{...r.player,id:'p42',key:'p42',name:'Sample Center'}}));
    assert.deepEqual(gaps(...other,...many).map(r=>r.gap),[3,3,1,1]);
    """)


def test_fails_closed_on_different_identity_period_start_and_unknown_terms():
    check(r"""
    for (const edit of [
      b => b.event.id_kind='provider', b => b.event.id='nba:espn:124',
      b => b.event.teams=['SAS','POR'], b => b.event.start_utc=iso(start+1),
      b => b.player.id='nba:player:espn:556', b => b.player.key='other', b=>b.player.id_kind='provider',
      b => b.player.opponent='PHX', b => b.player.team='NYK', b => b.player.name='Sample Guard Jr.',
      b => b.market.period='first_half', b => b.market.stat='assists', b => b.offer.source_period='q1',
      b => b.offer.revision=null, b => b.offer.offer_id=null, b => b.offer.line=21.75,
      b => b.market.overtime='excluded', b => b.offer.settlement={dnp:'lose'}, b=>b.market.scoring='other',
      b => b.offer.push='lose', b => b.market.variant='alternate', b=>b.event.unconfirmed=true,
      b => b.market.stat_label='Fantasy points', b => b.offer.promotional=true,
      b => b.market.line_type='goblin', b => b.market.line_type='demon',
      b => b.market.line_type='alternate', b => b.market.line_type=null, b => b.market.is_combo=true
    ]) {
      const b=ud(); edit(b); assert.deepEqual(gaps(pp(),b),[],String(edit));
    }
    for (const edit of [r=>delete r.player.id,r=>r.player.name='Player A + Player B',
      r=>r.market.stat='fantasy_score', r=>r.market.stat='payout_points',r=>r.market.stat='pp_double_combo',
      r=>r.market.period='custom', r=>r.event.id_kind='prizepicks']) {
      const a=pp(), b=ud(); edit(a); edit(b); assert.deepEqual(gaps(a,b),[],String(edit));
    }
    const a=pp(), b=ud();
    a.market.stat=b.market.stat='pra'; a.market.stat_label=b.market.stat_label='Points + rebounds + assists';
    b.player.team='SAS';
    assert.deepEqual(gaps(a,b).map(pair),both);
    b.market.components=['points','rebounds'];
    assert.deepEqual(gaps(a,b),[]);
    """)


def test_expiry_source_age_and_latest_confirmation_per_quote():
    check(r"""
    const a=pp(), b=ud();
    b.event.lock_utc=iso(now+500);
    b.offer.lock_utc=iso(now+300);
    b.inventory_until=iso(now+200);
    b.offer.under.expires_at=iso(now+100);
    const d=build([a,b]);
    assert.deepEqual(G.rows(d,now).map(x=>x.until),[now+200,now+100]);
    assert.deepEqual(G.rows(d,now+100).map(pair),[both[0]]);
    assert.deepEqual(G.rows(d,now+200),[]);
    assert.deepEqual(G.rows(d,now-1),[]);
    assert.deepEqual(G.rows(d,NaN),[]);
    assert.deepEqual(gaps(pp(),ud(22.5,'both',-1)),[]);
    assert.deepEqual(gaps(pp(),ud(22.5,'both',cfg.maxAgeMs)),[]);
    const closed=ud(22.5,'both',100); closed.offer.closed=true;
    assert.deepEqual(gaps(pp(),ud(),closed),[]);
    assert.deepEqual(G.rows(build([pp(),ud()],{feeds:{underdog:{state:'offline'}}})),[]);
    const pending=build([pp(),ud()],{},{...cfg,receipts:{pending:true}});
    assert.deepEqual(G.rows(pending,now).map(pair),both);
    pending.groups[1].quotes[0].unconfirmed=true;
    assert.deepEqual(G.rows(pending,now),[]);
    for (const edit of [
      q=>q.until=now,q=>q.seen=now+1,q=>q.open=false,q=>q.stale=true,q=>q.row.offer.suspended=true,
      q=>q.row.offer.expires_at='invalid',q=>q.row.event.status='in_progress',q=>q.row.event.cancelled=true,
      q=>q.row.event.lock_utc=iso(now),q=>q.row.market.stat='assists',q=>q.row.offer.revision='r2',
      q=>q.row.offer.offer_id='changed',q=>q.row.offer.platform='sleeper',q=>q.row.offer.line=28,
      q=>q.row.player.id='wrong',q=>q.row.player.name='Different',q=>delete q.row
    ]) {
      const x=build([pp(),ud()]);edit(x.groups[1].quotes[0]);assert.deepEqual(G.rows(x,now),[],String(edit));
    }
    const extra=ud(23.5,'both',100); extra.offer.expires_at=iso(now+5);
    const expiry=build([pp(),ud(),extra]);
    assert.deepEqual(G.rows(expiry,now+5),[]); // expired newest must not revive the older number
    const newer=ud(25.5,'both',50); newer.event.lock_utc=iso(now+10);
    const locked=build([pp(),ud(),newer]);
    assert.deepEqual(G.rows(locked,now+10),[]);
    for (const edit of [s=>s.open=false,s=>s.withdrawn=true,s=>s.payout=0,s=>s.settlement_rule='other']) {
      const er=ud();edit(er.offer.over);assert.deepEqual(gaps(pp(),er).map(pair),[both[1]]);
    }
    """)


def test_browser_exports_without_network_or_load_order_and_cs_identity():
    check(r"""
    const fs=require('node:fs'),vm=require('node:vm'),browser=vm.createContext({});
    vm.runInContext(fs.readFileSync('./web/v3/desk-gaps.js','utf8'),browser);
    assert.equal(browser.PGDeskGaps.rows(build([pp(),ud()]),now).length,0);
    vm.runInContext(fs.readFileSync('./web/v3/desk-data.js','utf8'),browser);
    const records=[pp(),ud()];
    for (const r of records) {
      r.sport='cs2';r.player.id=1234;r.player.key='hltv1234';r.event.id='hltv:123';
      r.player.team='Falcons';r.player.opponent='Spirit';r.event.teams=['Spirit','Falcons'];
      r.market.period='maps12';r.market.stat='headshots';r.market.stat_label='Headshots';
    }
    function board(){return browser.PGDeskData.build({records},{...cfg,sport:'cs2'});}
    assert.equal(browser.PGDeskGaps.rows(board(),now).length,2);
    records[1].market.period='map1';
    assert.equal(browser.PGDeskGaps.rows(board(),now).length,0);
    records[1].market.period='maps12';records[1].player.id=4321;
    assert.equal(browser.PGDeskGaps.rows(board(),now).length,0);
    """)


def test_expired_standard_stays_withdrawn_through_board_rebuild():
    check(r"""
    const later = ud(30.5,'both',10);
    const before = ud(21.5,'both',50);
    later.offer.expires_at = iso(now+10);
    assert.equal(gaps(pp(20.5),before,later)[0].better.line,20.5);
    const t=now+15;
    const next=build([pp(20.5),before,later],{},{...cfg,now:t});
    assert.deepEqual(G.rows(next,t),[]);
    const onlyOver=ud(22.5,'both',5);
    onlyOver.offer.under.expires_at = iso(now+10);
    const openBoth=build([pp(),onlyOver]);
    assert.equal(openBoth.expires,now+10);
    assert.equal(G.rows(openBoth,now).length,2);
    const rebuilt=build([pp(),onlyOver],{},{...cfg,now:t});
    assert.deepEqual(G.rows(rebuilt,t).map(x=>x.side),['over']);
    for (const patch of [{locked:true},{available:false},{status:'suspended'},{closed:true},{withdrawn:true},{stale:true}]) {
      const one=ud();
      Object.assign(one.offer.over,patch);
      assert.deepEqual(gaps(pp(),one).map(x=>x.side),['under']);
    }
    """)
