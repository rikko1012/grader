"""Exercise the actual secondary reader, board promise and completion dispatch together."""
import pytest

from tests.test_page_restart_1223 import HUB, NODE, cut, run

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")

PAGE = """
let now=1800000000000, waits=[], calls=[], pending={}, extraRead=0, paints=0;
Date.now=()=>now;Math.random=()=>0;
const H={sport:'cbb',book:'all',section:'board',polledAt:{},extraRecs:[{id:'kept'}]};
const R={me:{member:'one',features:{more_props:['cbb']}},boards:{cbb:{at:now},nfl:{}},readBoard:{drain(){}}};
const boardRequests=new Map(),slateHints=new Map(),document={hidden:false},readPrice={drain(){}};
const C={loadBoard:s=>new Promise((resolve,reject)=>{pending[s]={resolve,reject}})};
const allowed=()=>['cbb','nfl'],visibleSports=()=>H.sport==='all'?allowed():[H.sport];
const isMore=()=>true,isOpen=()=>true,isExtra=b=>b==='other',rec=()=>null,collectBoards=()=>true;
const BF=false,FAST=false,paintBoard=()=>paints++,setBoardBusy=()=>{},openPending=()=>{},checkAlerts=()=>{};
const observeWarmup=()=>{},retryBoard=()=>{},askPartial=()=>{},refreshHints=()=>{},edgeIfStale=()=>{},loadBookLines=()=>{};
const setTimeout=(fn,ms)=>{if(fn!==refreshHints)waits.push({fn,at:now+ms})};
const settle=()=>new Promise(r=>setImmediate(r));
async function tick(ms){
  now+=ms;
  for(const w of waits.splice(0))if(w.at<=now)w.fn();else waits.push(w);
  await settle();
}
const good=()=>({sport:'cbb',records:[{id:'fresh'}]});
let answer=good;
const api=async path=>{
  assert.equal(path,'more-props?sport=cbb');
  calls.push({now,busy:boardRequests.has('cbb')});
  return answer();
};
""" + cut(HUB, "  const moreAt=", "  async function loadExtra()") + cut(
    HUB, "  function requestBoard(s,force)", "  /* gen-1: Slips opened") + cut(
    HUB, "  async function load(force=false,", "  // SCOUT_BACKGROUND_ALERTS deep link")


def check(tmp_path, body):
    # A pending Promise alone cannot keep Node alive. Require explicit completion.
    assert run(PAGE + "(async()=>{" + body + """
      assert.equal(calls.some(x=>x.busy),false);
      assert.equal(moreLoading.size,0);assert.equal(moreDue,null);
      assert.equal(boardRequests.size,0);assert.equal(waits.length,0);
      console.log('true');
    })().catch(e=>{console.error(e);process.exitCode=1});
    """, tmp_path) is True


@pytest.mark.parametrize("finish", ["resolve", "reject"])
@pytest.mark.parametrize("response", ["good", "()=>({sport:'cbb',records:[]})"])
def test_taps_return_immediately_and_settlement_does_not_double_send(tmp_path, finish, response):
    check(tmp_path, """
      const board=load();await settle();answer=RESPONSE;
      await Promise.all([loadMore(),loadMore()]);resumeMore();await settle();
      assert.equal(calls.length,0);assert.equal(moreDue.next,0);assert.equal(moreLoading.size,0);
      assert.deepEqual(H.extraRecs,[{id:'kept'}]);
      pending.cbb.FINISH();await board;await settle();resumeMore();await settle();
      assert.equal(calls.length,1);assert.deepEqual(H.extraRecs,answer().records);
    """.replace("FINISH", finish).replace("RESPONSE", response))


@pytest.mark.parametrize("response", [
    "()=>{throw {status:503}}", "()=>({sport:'cbb',warming:true,retry_s:4})",
])
def test_timer_during_each_board_reload_preserves_the_four_attempt_limit(tmp_path, response):
    check(tmp_path, """
      answer=RESPONSE;
      loadMore();assert.equal(calls.length,1);await settle();
      for(const [i,ms] of [4000,10000,20000].entries()){
        const board=load();await tick(ms-1);assert.equal(calls.length,i+1);
        await tick(1);assert.equal(calls.length,i+1);assert.equal(moreDue.next,i+1);
        assert.equal(moreLoading.size,0);assert.equal(waits.length,0);
        resumeMore();await loadMore();pending.cbb.resolve();await board;await settle();
        assert.equal(calls.length,i+2);
      }
      resumeMore();await tick(40000);
      assert.deepEqual(calls.map(x=>x.now-calls[0].now),[0,4000,14000,34000]);
      assert.deepEqual(H.extraRecs,[{id:'kept'}]);
    """.replace("RESPONSE", response))


@pytest.mark.parametrize("leave", ["R.me.member='two'", "H.sport='nfl'", "H.book='other'", "R.me.features.more_props=[]"])
def test_an_old_board_cannot_resume_across_an_account_or_selection_change(tmp_path, leave):
    check(tmp_path, """
      const board=requestBoard('cbb');await settle();await loadMore();LEAVE;
      pending.cbb.resolve();await board;await settle();
      assert.equal(calls.length,0);assert.deepEqual(H.extraRecs,[{id:'kept'}]);
    """.replace("LEAVE", leave))


def test_retry_from_an_older_all_load_never_waits_for_an_unrelated_board(tmp_path):
    check(tmp_path, """
      H.sport='all';const all=load();await settle();
      H.sport='cbb';await loadMore();document.hidden=true;
      pending.cbb.resolve();await settle();assert.equal(calls.length,0);
      document.hidden=false;resumeMore();resumeMore();await settle();
      assert.equal(calls.length,1);assert.equal(boardRequests.has('nfl'),true);
      pending.nfl.resolve();await all;await settle();assert.equal(calls.length,1);
    """)


def test_idle_and_unrelated_requests_never_delay_the_first_tap(tmp_path):
    check(tmp_path, """
      const other=requestBoard('nfl');
      const first=loadMore();assert.equal(calls.length,1);await first;
      pending.nfl.resolve();await other;
      assert.deepEqual(H.extraRecs,[{id:'fresh'}]);
    """)


def test_wake_cannot_spin_inside_a_board_reader_or_lose_its_replacement(tmp_path):
    check(tmp_path, """
      boardRequests.set('cbb',Promise.resolve());
      await loadMore();await settle();assert.equal(calls.length,0);
      boardRequests.delete('cbb');
      const first=requestBoard('cbb');
      // A new read can register after the first owner deletes its key,
      // before the first reader's queued callback runs.
      let release;
      const newer=new Promise(resolve=>release=resolve);
      first.then(()=>boardRequests.set('cbb',newer));
      resumeMore();await settle();
      pending.cbb.resolve();await first;await settle();
      assert.equal(calls.length,0);
      boardRequests.delete('cbb');release();await settle();
      assert.equal(calls.length,1);
    """)


def test_confirmed_empty_replacement_releases_the_retry(tmp_path):
    check(tmp_path, """
      H.extraRecs=[];
      const board=load();await settle();await loadMore();
      R.boards.cbb.recs=new Map();pending.cbb.resolve();await board;await settle();
      resumeMore();assert.equal(calls.length,0);
    """)
