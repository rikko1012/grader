"""Run the member GET path and sport queues on a deterministic clock with delayed responses."""
import pytest

from tests.test_member_boot_retry_1226 import check
from tests.test_page_restart_1223 import NODE

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")

SETUP = """
  const calls=sport=>seen.filter(([path])=>path==='sport-lines?sport='+sport).map(([,at])=>at);
  const good=sport=>reply(200,{sport,books:['underdog']});
  const inFlight=new Map();
  send=path=>new Promise(resolve=>inFlight.set(path.split('=')[1],resolve));
  const finish=async(sport,response=good(sport))=>{
    const resolve=inFlight.get(sport);assert.ok(resolve,sport);
    inFlight.delete(sport);resolve(response);await flush();
  };
  R.boards={nba:{at:now},nfl:{},nhl:{}};
"""


@pytest.mark.parametrize("prewarmed", [False, True])
def test_hint_pressure_keeps_one_cold_check_moving_and_honors_the_full_deadline(tmp_path, prewarmed):
    check(tmp_path, SETUP + ("R.boards.nba.at=0;" if not prewarmed else "") + """
  R.boards.soccer={};R.boards.tennis={};
  const last={at:now-61000,books:['prizepicks']};
  slateHints.set('nfl',last);
  refreshHints();await flush();
  assert.equal(seen.length,R.boards.nba.at?2:1);
  await finish('nfl',reply(503,{error:'temporarily_busy'},'5'));
  R.boards.nba.at=now;readHint.drain();await flush();
  assert.deepEqual([...inFlight.keys()],['nhl']);
  assert.equal(hintFailures.get('nfl').deferred,true);
  assert.strictEqual(slateHints.get('nfl'),last);
  await advance(500);await finish('nhl');
  assert.deepEqual([...inFlight.keys()],['soccer']);
  await advance(3499);assert.deepEqual(calls('tennis'),[]);
  await advance(1);assert.deepEqual(calls('tennis'),[4000]);
  await finish('soccer');await finish('tennis');
  await advance(999);refreshHints();await flush();
  assert.deepEqual(calls('nfl'),[0]);
  await advance(21);assert.deepEqual(calls('nfl'),[0,5020]);
  await finish('nfl');
  assert.deepEqual(slateHints.get('nfl'),{books:['underdog'],at:now});
  assert.equal(hintAttempts.size+hintBusy.size+hintFailures.size,0);
""", hints=True)


@pytest.mark.parametrize("prior", ["{at:now-61000}", "{at:now-45000,error:true}"])
def test_old_or_failed_full_boards_still_obey_explicit_hint_pressure(tmp_path, prior):
    check(tmp_path, SETUP + f"R.boards.soccer={prior};" + """
  R.boards.nfl.at=R.boards.nhl.at=now-61000;
  R.boards.tennis={at:now-500};
  H.sport='all';refreshHints();await flush();assert.equal(seen.length,0);
  H.sport='nba';refreshHints();await flush();assert.equal(seen.length,2);
  await finish('nfl',reply(503,{error:'temporarily_busy'},'1'));
  await advance(999);assert.deepEqual(calls('soccer'),[]);
  await advance(1);assert.deepEqual(calls('soccer'),[1000]);
  await finish('nhl');await finish('soccer');
  // Both hints retain the time they were queued, even if one waited.
  assert.deepEqual(slateHints.get('nhl'),{books:['underdog'],at:start});
  assert.deepEqual(slateHints.get('soccer'),{books:['underdog'],at:start});
  await advance(2520);await finish('nfl');
  assert.deepEqual(calls('nfl'),[0,3520]);
  assert.deepEqual(calls('tennis'),[]);
""", hints=True)


def test_unavailable_is_local_and_staggered_timers_cannot_reopen_an_exhausted_sport(tmp_path):
    check(tmp_path, SETUP + """
  R.boards.soccer={};refreshHints();await flush();
  const unavailable=reply(503,{error:'board_unavailable'});
  await finish('nfl',unavailable);assert.deepEqual(calls('soccer'),[0]);
  await finish('soccer');await advance(1000);await finish('nhl',unavailable);
  send=()=>unavailable;await advance(40000);
  assert.deepEqual(calls('nfl'),[0,3520,13540,36560]);
  assert.deepEqual(calls('nhl'),[0,4520,14540,37560]);
  assert.equal(pending.size,0);
  // Normal visible refresh still checks both, and a good response resets the budget.
  send=path=>good(path.split('=')[1]);refreshHints();await flush();
  assert.equal(seen.length,11);assert.equal(slateHints.size,3);
  assert.equal(hintAttempts.size+hintBusy.size+hintFailures.size,0);
""", hints=True)


def test_a_warmup_timer_only_rechecks_its_own_inventory(tmp_path):
    check(tmp_path, SETUP + """
  globalThis.visibleSports=()=>['nba'];
  hintAttempts.set('nfl',3);refreshHints();await flush();
  await finish('nfl',reply(503,{error:'board_unavailable'}));
  await finish('nhl',{...reply(202,{sport:'nhl',warming:true},'5'),ok:true});
  await advance(5300);assert.deepEqual(calls('nhl'),[0,5300]);
  assert.deepEqual(calls('nfl'),[0]);await finish('nhl');
  assert.deepEqual(slateHints.get('nhl').books,['underdog']);
""", hints=True)


def test_late_board_failure_starts_only_its_own_check(tmp_path):
    check(tmp_path, SETUP + """
  let complete;
  const board=R.boards.nhl;
  board.busy=new Promise(resolve=>complete=resolve);
  hintAttempts.set('nfl',3);
  refreshHints();refreshHints();await flush();
  await finish('nfl',reply(503,{error:'board_unavailable'}));
  Object.assign(board,{busy:null,error:true,retry:true,at:now-45000});
  complete();await flush();assert.deepEqual(calls('nhl'),[0]);
  assert.deepEqual(calls('nfl'),[0]);await finish('nhl');
""", hints=True)


def test_hidden_tab_resumes_queued_check_and_due_retry_once_each(tmp_path):
    check(tmp_path, SETUP + """
  R.boards.soccer={};refreshHints();await flush();
  await finish('nfl',reply(503,{error:'temporarily_busy'},'5'));
  document.hidden=true;await advance(5020);await finish('nhl');
  assert.deepEqual(calls('soccer'),[]);assert.deepEqual(calls('nfl'),[0]);
  document.hidden=false;refreshHints();refreshHints();await flush();
  assert.deepEqual(calls('soccer'),[5020]);assert.deepEqual(calls('nfl'),[0,5020]);
  await finish('soccer');await finish('nfl');
  assert.equal(hintBusy.size+hintFailures.size,0);
""", hints=True)


def test_direct_selection_and_search_can_run_during_hint_pressure(tmp_path):
    check(tmp_path, SETUP + """
  R.boards.soccer={};refreshHints();await flush();
  await finish('nfl',reply(503,{error:'temporarily_busy'},'5'));
  H.sport='soccer';H.q='player';
  const direct=[];
  await Promise.all([R.readBoard('soccer',()=>direct.push('tap')),
    readPrice('soccer',()=>direct.push('search')),readPrice('nhl',()=>direct.push('search'))]);
  assert.deepEqual(direct,['tap','search','search']);
  await finish('nhl');assert.deepEqual(calls('soccer'),[]);
  await advance(5020);await finish('nfl');assert.deepEqual(calls('nfl'),[0,5020]);
  assert.equal(hintBusy.size,0);
""", hints=True)
