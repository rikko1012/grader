"""FanDuel multi-day lists must never silently bridge game dates."""
from tests.test_dfs_join_1231 import check, pytestmark  # noqa: F401

SETUP = """
const {game,slate,player,row,board}=make('nfl');
const DAY=86400000, second=start+3*DAY;
const late={id:'BUF@NYJ',home:'NYJ',away:'BUF',start:null};
const early={...game,id:'BAL@CIN',start:null};
const contest={...slate,id:'77111',site:'fanduel',format:'classic',games:[early,late]};
const a={...player,game:early.id,id:'77111-1'};
const b={...player,game:late.id,id:'77111-2',name:'Alex River',team:'BUF',opponent:'NYJ'};
const open=row('rush_yds');
const later=(time=second,id='nfl:espn:999',args={})=>row('rush_yds',{fixture:{id,start_utc:time},
  name:b.name,pid:'nfl:player:espn:502',offer:{offer_id:'second'+id},source:{team:'BUF',opponent:'NYJ'},...args});
function read(records=[open,later()],csv=[a,b],source=contest,confirmed=new Set(),at=now){
  return desk.match(board(records,at),csv,source,confirmed);
}
function confirm(v){return new Set(v.dates.map(r=>r.proof));}
"""


def test_date_review_is_opt_in_and_separate_from_confirmed_import_times():
    check(SETUP+"""
const off=read(), proofs=confirm(off);
assert.equal(off.dates.length,1);
assert.equal(off.dates[0].id,late.id);
assert.equal(off.dates[0].start,second);
assert(!off.dates[0].confirmed);
assert.equal(off.matched.size,1);
assert.equal(off.starts.size,1);
assert.equal(off.starts.get(a.game),start);
const yes=read(undefined,undefined,undefined,proofs);
assert(yes.dates[0].confirmed);
assert.equal(yes.matched.get(a.id).pid,'nfl:player:espn:501');
assert.equal(yes.matched.get(b.id).pid,'nfl:player:espn:502');
assert.equal(yes.starts.get(b.game),second);
assert(!read().starts.has(b.game));
assert.equal(late.start,null);
const known=read(undefined,undefined,{...contest,games:[early,{...late,start:second}]});
assert.equal(known.dates.length,0);
assert.equal(known.matched.size,2);
const immediate=read([open,later(start+DAY-1)]);
assert.equal(immediate.matched.size,2);
assert(!immediate.dates.length);
const tomorrow=read([open,later(start+DAY)]);
assert.equal(tomorrow.dates.length,1);
assert.equal(tomorrow.matched.size,1);
""")


def test_a_moved_withdrawn_or_conflicting_football_game_cannot_keep_approval():
    check(SETUP+"""
const proofs=confirm(read());
for(const records of [[open],[later()],[open,later(second+60000)],[open,later(second,'nfl:espn:88')],
  [open,later(),later(second+DAY,'nfl:espn:9000')],[open,later(),later(second,'nfl:espn:9000')],
  [open,later(second,undefined,{role:'QB'})],[open,later(second,undefined,{comparison_only:true})],
  [open,later(second,undefined,{scout:{donor_until:now}})],
  [open,later(second,undefined,{name:'Alex Rivers'})],[open,later(second,undefined,{pid:'nfl:prizepicks:123'})],
  [open,later(second,undefined,{offer:{over:{offered:false},under:{offered:false}}})]]){
  const r=read(records,undefined,contest,proofs);
  assert(!r.starts.has(b.game));assert(!r.matched.has(b.id));
}
for(const changed of [{id:'99112'},{site:'draftkings'},{format:'showdown'},{start:start+60000}]){
  const r=read(undefined,undefined,{...contest,...changed},proofs);
  assert(!r.starts.has(b.game));assert(!r.matched.has(b.id));
}
const duplicate=read(undefined,[a,b,{...b,id:b.id+'0'}],contest,proofs);
assert(!duplicate.dates.length);
assert(!duplicate.starts.has(b.game));
const locked=read(undefined,undefined,contest,proofs,start);
assert(!locked.matched.size&&!locked.starts.size);
""")


def test_later_kickoff_needs_the_exact_first_lock_and_a_single_matching_fixture():
    check(SETUP+"""
for(const r of [read([later()]),read([open,later(start+7*DAY)]),
  read([open,later(),later(second+DAY,'nfl:espn:678')]),
  read([open,later()], [b]),read(undefined,[a,{...b,out:true}]),
  read(undefined,undefined,{...contest,start:start-60000}),
  read(undefined,undefined,{...contest,site:'draftkings'}),
  read(undefined,undefined,{...contest,format:'showdown'})]){
  assert(!r.dates.length);assert(!r.starts.has(b.game));assert(!r.matched.has(b.id));
}
""")
