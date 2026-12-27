"""A deferred sportsbook-only read keeps its remaining attempts across a pause."""
import pytest

from tests.test_page_restart_1223 import HUB, NODE, cut, run

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")

PAGE = """
let now=1800000000000, calls=0, paints=0, boards=0, waiting=[];
Date.now=()=>now; Math.random=()=>0;
const H={section:'board',sport:'nfl',book:'all',extraRecs:[{id:'kept'}],polledAt:{nfl:now,nba:now}};
const R={me:{member:'one',features:{more_props:['nba','nfl']}},boards:{nfl:{},nba:{}}};
const events={},document={hidden:false},window={addEventListener:(k,f)=>events[k]=f};
const isOpen=()=>true,isMore=()=>true,paintBoard=()=>paints++,load=()=>boards++;
const visibleSports=()=>[H.sport],boardStarting=()=>false,boardRequests=new Map();
const warmingSports=new Map(),hintFailures=new Map(),resumeDiscovery=()=>{},refreshHints=()=>{};
const route=()=>{},resumeExpiries=()=>{},discoverSports=()=>{},setInterval=()=>{};
const setTimeout=(fn,ms)=>{waiting.push({fn,at:now+ms});};
const settle=()=>new Promise(done=>setImmediate(done));
async function tick(ms){
  now+=ms;
  for(const t of waiting.splice(0))if(t.at<=now)t.fn();else waiting.push(t);
  await settle();
}
const unavailable=()=>{throw {status:503,doc:{error:'more_props_unavailable'}}};
const warming=()=>({sport:'nfl',warming:true,retry_s:4});
const good=()=>({sport:'nfl',records:[{id:'fresh'}]});
let answer=unavailable;
const api=async path=>{
  assert.equal(document.hidden,false);assert.equal(H.section,'board');
  assert.equal(path,'more-props?sport=nfl');calls++;
  return answer();
};
""" + cut(HUB, '  const moreAt=', '  async function loadExtra()') + cut(
    HUB, '  const POLL_MS=', "  document.addEventListener('visibilitychange',resumeBoards)") + cut(
    HUB, "  window.addEventListener('pageshow',e=>{if(e.persisted){resumeExpiries()", '  function route()') + """
function section(name){const from=H.section;
""" + cut(HUB, "    H.section=name;", "    const games=name==='board'") + """
}
"""


@pytest.mark.parametrize("wake", ["resumeBoards()", "events.pageshow({persisted:true})", "section('board')"])
def test_due_more_read_wakes_without_a_new_board(tmp_path, wake):
    cover = "H.section='studio'" if wake.startswith("section") else "document.hidden=true"
    run(PAGE + """
(async()=>{
  const read=loadMore();await settle();
  """ + cover + """;
  await tick(4000);await read;
  assert.equal(calls,1);assert.equal(paints,0);assert.equal(moreLoading.size,0);
  assert.deepEqual(H.extraRecs,[{id:'kept'}]);
  answer=good;document.hidden=false;
  """ + wake + ";" + wake + """;
  await settle();resumeBoards();await settle();
  assert.equal(calls,2);assert.equal(boards,0);assert.equal(paints,1);
  assert.deepEqual(H.extraRecs,[{id:'fresh'}]);
  assert.equal(waiting.length,0);
})();
""", tmp_path)


def test_hidden_503_and_202_keep_the_original_three_waits(tmp_path):
    run(PAGE + """
(async()=>{
  let release;
  answer=()=>new Promise((_,reject)=>{release=()=>reject({status:503})});
  loadMore();await settle();document.hidden=true;release();await settle();answer=warming;
  for(const [i,ms] of [4000,10000,20000].entries()){
    assert.equal(waiting.length,1);assert.equal(waiting[0].at-now,ms);
    await tick(ms-1);document.hidden=false;resumeBoards();await settle();assert.equal(calls,i+1);
    document.hidden=true;await tick(1);assert.equal(calls,i+1);
    document.hidden=false;resumeBoards();resumeBoards();await settle();
    assert.equal(calls,i+2);
    document.hidden=true;
  }
  document.hidden=false;resumeBoards();await tick(40000);resumeBoards();await settle();
  assert.equal(calls,4);assert.equal(paints,0);assert.equal(boards,0);assert.equal(waiting.length,0);
  assert.deepEqual(H.extraRecs,[{id:'kept'}]);
})();
""", tmp_path)


@pytest.mark.parametrize("change", ["R.me.member='two'", "H.sport='nba'", "H.book='other'",
                                    "R.me.features.more_props=[]", "boardRequests.set('nfl',true)"])
def test_paused_read_cannot_cross_an_account_tab_or_board_read(tmp_path, change):
    run(PAGE + """
(async()=>{
  const first=loadMore();await settle();document.hidden=true;await tick(4000);await first;
  answer=good;
  """ + change + """;
  document.hidden=false;resumeBoards();events.pageshow({persisted:true});await settle();
  assert.equal(calls,1);assert.equal(paints,0);assert.equal(boards,0);
})();
""", tmp_path)


def test_initial_success_arriving_under_a_cover_gets_one_fresh_read_on_return(tmp_path):
    run(PAGE + """
(async()=>{
  let finish;
  answer=()=>new Promise(resolve=>{finish=resolve;});
  loadMore();await settle();
  document.hidden=true;finish(good());await settle();
  await tick(4000);
  assert.equal(calls,1);assert.equal(paints,0);
  answer=good;document.hidden=false;resumeBoards();resumeBoards();await settle();
  assert.equal(calls,2);assert.equal(paints,1);assert.equal(boards,0);
  assert.deepEqual(H.extraRecs,[{id:'fresh'}]);
})();
""", tmp_path)


def test_interrupted_success_does_not_replay_hidden_quotes(tmp_path):
    run(PAGE + """
(async()=>{
  let finish;
  loadMore();await settle();answer=()=>new Promise(resolve=>{finish=resolve;});
  await tick(4000);assert.equal(calls,2);
  document.hidden=true;finish({sport:'nfl',records:[{id:'unseen'}]});await settle();
  await tick(10000);assert.equal(calls,2);assert.equal(paints,0);
  assert.deepEqual(H.extraRecs,[{id:'kept'}]);
  answer=good;document.hidden=false;resumeBoards();await settle();
  assert.equal(calls,3);assert.equal(paints,1);assert.deepEqual(H.extraRecs,[{id:'fresh'}]);
})();
""", tmp_path)


def test_no_retry_after_a_refused_read(tmp_path):
    run(PAGE + """
(async()=>{
  for(const status of [401,403,404,429]){
    answer=()=>{throw {status}};
    await loadMore();await settle();
  }
  const n=calls;assert.equal(n,4);
  document.hidden=true;await tick(30000);document.hidden=false;resumeBoards();await settle();
  assert.equal(calls,n);assert.equal(waiting.length,0);assert.equal(paints,0);
})();
""", tmp_path)
