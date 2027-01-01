"""Only an identical published contest may recover a member's build choices."""
import pytest

from tests.test_dfs_slate_retry_0101 import NODE, START, check

pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")


RECOVER = START + r"""
// Two disjoint legal lineups let the actual optimizer enforce a 50% cap.
const reserves=players.map((p,i)=>({...p,id:'123-'+(90+i),name:'Reserve '+i}));
for(const [i,p] of reserves.entries()){
  rows.push(...rows.filter(r=>r.player.name===players[i].name).map(r=>({...r,
    player:{...r.player,id:'nba:player:espn:'+(900+i),name:p.name},
    offer:{...r.offer,offer_id:'reserve-'+r.offer.offer_id}})));
}
const same=()=>({...published(300000),players:[...players,...reserves]});
answers.push(same());
await update();
assert(hook.current());
function configure(){
  dfs.field('set-count','2');
  dfs.field('set-unique','3');
  dfs.field('set-exposure','50');
}
function portfolio(){
  const job=sent.at(-1);
  assert.deepEqual([job.count,job.minUnique,job.maxExposure],[2,3,50]);
  assert(hook.current());
  assert.equal(hook.items().length,2);
  assert.equal(new Set(hook.items().flatMap(x=>x.ids)).size,18);
}
async function lapse(board){
  if(board){
    S.data=S.cfg=S.board=null;
    dfs.boardOutage();
  }else{
    clock+=75000;
    answers.push(new TypeError('offline'));
    dfs.expire(clock);await flush();
    clock=dfs.expiry();
  }
  assert(!hook.current());assert(!hook.allowed());
  assert(!hook.player(first));assert.equal(hook.items().length,0);
  S.board={records:rows};
  rows[0].scout.projection=33;
  for(const r of rows)r.offer.seen_at=iso(clock);
}
"""


@pytest.mark.parametrize("board", ["true", "false"])
def test_rebuild_uses_fresh_players_and_original_set_controls(board):
    check(RECOVER + """
configure();dfs.act('solve');portfolio();
const old=sent.at(-1).players.find(p=>p.id===first).points;
await lapse(""" + board + r""");
answers.push(same());await update();
portfolio();
assert.notEqual(sent.at(-1).players.find(p=>p.id===first).points,old);
""")


@pytest.mark.parametrize("board", ["true", "false"])
def test_disabled_auto_build_never_runs_until_a_fresh_press(board):
    check(RECOVER + """
dfs.act('auto-solve');
const n=sent.length;
await lapse(""" + board + r""");
answers.push(same());await update();
assert(hook.player(first));
assert.equal(sent.length,n);assert(!hook.current());
dfs.act('solve');
assert.equal(sent.length,n+1);assert(hook.current());
""")


def test_pending_control_edits_stay_paused_until_a_manual_build():
    check(RECOVER + r"""
configure();
const n=sent.length;
await lapse(true);
answers.push(same());await update();
assert.equal(sent.length,n);assert(!hook.current());
dfs.act('solve');portfolio();
""")


@pytest.mark.parametrize("reset", ["dfs.release(true)", "dfs.release(false)",
                                   "S.panel='odds';dfs.activate();S.panel='dfs'"])
def test_member_switch_or_departure_discards_all_parked_options(reset):
    check(RECOVER + """
configure();dfs.act('solve');portfolio();dfs.act('auto-solve');
await lapse(false);
""" + reset + r""";
answers.push(same());await update();
assert(hook.current());assert.equal(hook.items().length,1);
assert.equal(sent.at(-1).count,1);
""")


@pytest.mark.parametrize("reply", ["{available:false}", "{...same(),revision:'b'.repeat(32)}",
                                   "{...same(),slate:{...slate,id:'other'}}"])
def test_changed_or_removed_publication_never_resumes_a_saved_build(reply):
    check(RECOVER + """
configure();dfs.act('solve');portfolio();
const n=sent.length;
await lapse(false);
answers.push(""" + reply + r""");await update();
assert.equal(sent.length,n);assert(!hook.current());assert(!hook.player(first));
""")


def test_recovery_never_restores_approved_averages_or_a_closed_lock():
    check(RECOVER + r"""
const id=reserves[0].id;
for(const r of rows)if(r.player.name===reserves[0].name)r.offer.closed=true;
answers.push(same());await update();
dfs.act('approve',id);dfs.act('lock',first);
dfs.field('set-count','2');dfs.act('solve');
assert(sent.at(-1).players.some(p=>p.id===id));
assert.deepEqual(sent.at(-1).lock,[first]);
const n=sent.length;
await lapse(true);
rows[0].player.lock_utc=iso(clock);
answers.push(same());await update();
assert.equal(sent.length,n);assert(!hook.current());
dfs.act('solve');
assert.equal(sent.at(-1).count,2);
assert.deepEqual(sent.at(-1).lock,[]);
assert(!sent.at(-1).players.some(p=>p.id===first||p.id===id));
""")
