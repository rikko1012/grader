"""A long board repair uses the ordinary visible poll after the three fast retries."""
import pytest

from tests.test_cold_board_queue_1226 import JS
from tests.test_page_restart_1223 import HUB, NODE, cut, run

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")

PAGE = JS + """
let tick, open=true;
const setInterval=(fn,ms)=>{assert.equal(ms,30000);assert.equal(tick,undefined);tick=fn;};
Math.random=()=>0;
const C={loadBoard}, slateHints=new Map(), warmingSports=new Map();
const boardRequests=new Map(), retryBoards=new Map();
const refreshHints=()=>{}, observeWarmup=()=>{}, setBoardBusy=()=>{}, discoverSports=()=>{};
const resumeDiscovery=()=>{}, resumeMore=()=>{}, isOpen=()=>open;
const load=(force,sports)=>{assert.ok(force);return Promise.all(sports.map(s=>requestBoard(s,force)));};
H.polledAt=Object.fromEntries(names.map(s=>[s,now]));
""" + cut(HUB, "  const visibleSports =", "  /* QOL") + cut(
    HUB, "  function retryBoard(s){", "  /* gen-1: Slips opened before") + cut(
    HUB, "  const POLL_MS=", "  document.addEventListener('visibilitychange',resumeBoards)")


def test_repairs_longer_than_all_fast_retries_recover_then_return_to_normal_polling(tmp_path):
    run(PAGE + """
(async()=>{
  H.sport='nba';
  requestBoard('nba',true);await flush();
  const b=R.boards.nba;
  for(const delay of [2500,4000,7000,0]){
    await advance(9000);
    await answer('nba','board_starting');
    if(delay)await advance(delay);
  }
  assert.equal(calls.length,4);
  assert.deepEqual([b.starting,b.retry,b.refreshFailed,retryBoards.size],[4,false,true,0]);
  // 49.5 s into a repair. The 60 s poll is too soon, the 90 s poll can recover.
  await advance(10500);tick();await flush();assert.equal(calls.length,4);
  await advance(30000);tick();await flush();assert.equal(calls.length,5);
  tick();resumeBoards();await flush();assert.equal(calls.length,5);
  await answer('nba');
  assert.deepEqual([b.starting,b.retry,b.refreshFailed,b.error],[0,false,false,false]);
  for(let i=0;i<3;i++){await advance(30000);tick();await flush();}
  assert.equal(calls.length,5);
  await advance(30000);tick();await flush();assert.equal(calls.length,6);
  await answer('nba');
})();
""", tmp_path)


def test_all_respects_visibility_active_requests_and_the_server_deadline(tmp_path):
    run(PAGE + """
(async()=>{
  for(const s of names)Object.assign(R.boards[s],{starting:4,refreshFailed:true,retry:false});
  R.boards.nfl.retryAt=now+60000;
  boardRequests.set('nhl',Promise.resolve());
  await advance(30000);
  assert.deepEqual(pollDue(),['nba','soccer','cfb']);  // cbb disabled
  document.hidden=true;tick();resumeBoards();
  document.hidden=false;H.section='studio';tick();resumeBoards();
  H.section='board';open=false;tick();resumeBoards();
  await flush();assert.equal(calls.length,0);
  open=true;
  H.sport='nfl';resumeBoards();await flush();assert.equal(calls.length,0);
  await advance(29999);tick();await flush();assert.equal(calls.length,0);
  await advance(1);resumeBoards();await flush();assert.deepEqual(calls,['nfl']);
  await answer('nfl');
  boardRequests.delete('nhl');
  H.sport='all';assert.deepEqual(pollDue(),['nba','nhl','soccer','cfb']);
  H.sport='nhl';tick();await flush();await answer('nhl');
  await advance(30000);tick();await flush();assert.deepEqual(calls,['nfl','nhl']);
  await advance(30000);tick();await flush();assert.deepEqual(calls,['nfl','nhl','nhl']);
  await answer('nhl');
})();
""", tmp_path)


def test_recovery_poll_never_forces_a_followup_on_a_pending_card_read(tmp_path):
    run(PAGE + """
(async()=>{
  H.sport='nba';
  const b=R.boards.nba;
  Object.assign(b,{starting:4,refreshFailed:true,retry:false});
  await advance(30000);
  // Another UI action can be awaiting the same board outside boardRequests.
  const other=loadBoard('nba',true);await flush();
  assert.equal(boardRequests.size,0);assert.ok(b.busy);
  tick();resumeBoards();await flush();
  assert.equal(b.follow,false);
  await answer('nba');
  assert.deepEqual(calls,['nba']);
  await other;
  assert.deepEqual([b.starting,b.retry,b.refreshFailed],[0,false,false]);
})();
""", tmp_path)
