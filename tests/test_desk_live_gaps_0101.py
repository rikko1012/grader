"""Full-game ask comparisons rendered from local receipts; no external I/O."""
from tests.test_desk_live_pairs_0101 import check


UI = r"""
globalThis.window=globalThis;
const nil=()=>'';
globalThis.PGDeskUI={
 e:x=>String(x),icon:nil,button:nil,toggle:nil,select:nil,when:x=>String(x),
 sportLabel:x=>x,empty:nil,search:nil,odds:nil,num:nil,short:nil,
};
require('./web/v3/desk-live.js');
let t=now;
const live=PGDeskLive({S:{sport:'cfb',settings:{format:'cents'}},now:()=>t,draw:nil,refresh:nil});
function install(rows,modify=nil){
 const body={v:1,sport:'cfb',now:t,offset:0,batch:0,
  sources:['polymarket','kalshi'].map(source=>({
    source,games:rows.filter(g=>g.source===source),pages:1,state:'ready',after:null,
    checked:t,retry:t+60000
  }))};
 modify(body.sources);
 live.install(body,t);
 return live.view();
}
const present=html=>html.includes('class="pgl-matched"');
"""


def test_same_outcome_cents_and_earliest_expiry_in_either_direction():
    check(UI + r"""
for(const first of [0,1]){
  const games=fixture(),[a,b]=games;
  b.markets[0].sides.reverse();
  t=now;
  games[first].markets[0].until=now+1750;
  const [pair]=compare('cfb',games,t);
  assert.deepEqual(pair.sides.map(({label,lower,gapCents})=>[label,lower,gapCents]),
    [['Foxes','polymarket',1],['Owls','kalshi',1]]);
  const html=install(games);
  assert.ok(present(html));
  assert.match(html,/1¢ lower<\x2fstrong> on Polymarket/);
  assert.match(html,/1¢ lower<\x2fstrong> on Kalshi/);
  assert.match(html,/per contract before fees/);
  assert.ok(html.includes('Comparison expires '+(now+1750)));
  assert.equal(live.expiry(),now+1750);
  t=now+1749;
  assert.ok(present(live.view()));
  t++;
  assert.ok(!present(live.view()));
}
""")


def test_tiny_differences_ties_approximation_and_filter_reset():
    check(UI + r"""
const [a,b]=fixture(),p=a.markets[0],q=b.markets[0];
q.sides=structuredClone(p.sides);
let html=install([a,b]);
assert.equal((html.match(/Same ask/g)||[]).length,2);
assert.ok(!html.includes('pgl-cheaper')&&!html.includes('Widest gap first'));
q.sides=[side('Foxes',.481),side('Owls',.52875)];
html=install([a,b]);
assert.ok(html.includes('0.1¢ lower'));
assert.ok(html.includes('≈0.13¢ lower'));
q.sides[0]=side('Foxes',.480025);
html=install([a,b]);
assert.ok(html.includes('&lt;0.01¢ lower')&&html.includes('before rounding')&&!html.includes('>0¢ lower'));
for(const [key,value] of [['live-source','kalshi'],['live-category','total'],['live-find','unmatched']]){
  live.field(key,value);
  assert.ok(!present(live.view()));
  live.field(key,'');
  assert.ok(present(live.view()));
}
""")


def test_sort_largest_verified_outcome_first_without_changing_team_order():
    check(UI + r"""
const games=fixture(),[p,k]=fixture();
p.id='30110'; p.markets[0].id='30111';
k.id=k.markets[0].id=series.cfb+'-26DEC31AAAA';
p.title=p.markets[0].title='Lions vs. Hawks'; k.title='Lions at Hawks';
p.markets[0].sides=[side('Lions',.42),side('Hawks',.61)];
k.markets[0].sides=[side('Lions',.46),side('Hawks',.54)];
games.push(p,k);
const initial=structuredClone(games);
const pairs=compare('cfb',games,now);
assert.equal(pairs.length,2);
assert.deepEqual(pairs[0].sides.map(s=>s.gapCents),[4,7]);
assert.deepEqual(pairs[0].sides.map(s=>s.label),['Lions','Hawks']);
const html=install(games);
assert.ok(html.includes('Widest gap first'));
assert.ok(html.indexOf('7¢ lower')<html.indexOf('1¢ lower'));
assert.deepEqual(games,initial);
k.markets[0].until=now;
const fresh=install(games);
assert.ok(present(fresh)&&!fresh.includes('7¢ lower')&&!fresh.includes('Widest gap first'));
""")


def test_no_comparison_using_display_dedup_delayed_or_withdrawn_sources():
    check(UI + r"""
for(const change of [
 s=>s[1].delayed=true,s=>s[0].state='failed',s=>s[1].games[0].markets[0].sides[1].withdrawn=true,
 s=>s[0].games.push(structuredClone(s[0].games[0])),
 s=>s[1].games[0].markets.push(structuredClone(s[1].games[0].markets[0])),
 s=>s[1].games[0].source='polymarket',s=>s[0].games[0].markets[0].until=now
]){
  assert.ok(present(install(fixture())));
  const html=install(fixture(),change);
  assert.ok(!present(html)&&!html.includes('¢ lower'),String(change));
}
""")


def test_current_group_missing_on_refresh_keeps_only_real_groups_and_a_way_back():
    # Use the shipped select/button renderer so the disabled state is checked.
    ui = UI.replace("require('./web/v3/desk-live.js');",
                    "require('./web/v3/desk-ui.js');require('./web/v3/desk-live.js');")
    check(ui + r"""
install(fixture(),s=>{s[0].pages=6;s[0].after=10});
live.act('live-next','');
const group=(batch,state,pages)=>{
  const src={source:'polymarket',games:[],pages,state,after:null,
    checked:state==='ready'?t:null,retry:t+1350,delayed:state!=='ready'};
  live.install({v:1,sport:'cfb',offset:10,batch,now:t,sources:[src]},t);
  return live.view();
};
assert.match(group(0,'ready',6),/Group 4 of 6/);
live.field('live-batch','3');
assert.equal(live.count(),0);
for(const state of ['waiting','checking','ready','failed']){
  const html=group(3,state,1);
  const label=(state==='checking'||state==='waiting')?'Checking group 4':'Group 4 unavailable';
  assert.ok(html.includes('<option value="3" selected disabled>'+label+'</option>'));
  assert.ok(html.includes('<option value="0">Group 1</option>'));
  assert.ok(html.includes('data-desk="live-home"'));
  assert.ok(!html.includes('Group 4 of 1')&&!html.includes('Group 2 of 1')&&!present(html));
  live.field('live-batch','2');
  assert.match(live.token(),/offset=10&batch=3$/);
}
assert.match(group(3,'ready',5),/<option value="3" selected>Group 4 of 5/);
group(3,'ready',1);
live.field('live-batch','0');
assert.match(live.token(),/offset=10&batch=0$/);
group(0,'ready',1);
live.act('live-home','');
assert.match(live.token(),/offset=0&batch=0$/);
""")


def test_replayed_earlier_receipt_cannot_restore_a_withdrawn_pair_and_refresh_recovers():
    check(UI + r"""
let old;
assert.ok(present(install(fixture(),s=>{old=structuredClone(s)})));
const replay=()=>live.install({v:1,sport:'cfb',offset:0,batch:0,now,sources:old},t);
t=now+200;
assert.ok(!present(install(fixture(),s=>Object.assign(s[0],{
  state:'waiting',checked:null,delayed:true,games:[],after:null,pages:1,retry:t+1350
}))));
assert.equal(live.count(),1);
// Same catch path as liveCheck. Repeated stale documents never reset the guard.
for(let n=1;n<=2;n++){
  t+=50;
  assert.throws(replay,err=>{
    live.failedRead(err);
    return err.message==='Outdated live reply';
  });
  assert.equal(live.count(),0);
  assert.ok(!present(live.view()));
  assert.equal(live.expiry(),t+n*5000);
}
// A fresh response may lag the clock used to filter quotes. Do not compare
// the receipt to that later clock or postpone expiry by the network delay.
t=now+5500;
live.install({v:1,sport:'cfb',offset:0,batch:0,now:now+5100,sources:old},t);
assert.ok(present(live.view()));
t=old[1].games[0].markets[0].until;
live.tick(t);
assert.ok(!present(live.view()));
assert.equal(live.count(),1);
live.release();
t=now;
replay();
assert.ok(present(live.view()));
""")
