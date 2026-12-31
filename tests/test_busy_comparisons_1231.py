"""The All tab should not start a fourth expensive read behind two active boards."""
import pytest

from tests.test_member_price_retry_1226 import ENGINE
from tests.test_page_restart_1223 import NODE, run

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")

SETUP = """
let waitingSport=null;
H.book="all";
const stop={},starts=[];
const block=s=>{starts.push(s);return new Promise(r=>stop[s]=r);};
const board=s=>R.readBoard(s,()=>block(s));
const price=s=>readPrice(s,()=>block(s));
"""


def test_comparison_follows_a_spare_board_slot_without_polling(tmp_path):
    run(ENGINE+SETUP+"""
(async()=>{
  const b=[board('nba'),board('nfl'),board('nhl')];
  const p=[price('tennis'),price('cs2'),price('soccer')];
  await flush();assert.deepEqual(starts,['nba','nfl','tennis']);
  stop.nba();await flush();assert.deepEqual(starts,['nba','nfl','tennis','nhl']);
  stop.nfl();await flush();assert.equal(starts[4],'cs2');
  stop.cs2();await flush();assert.equal(starts[5],'soccer');
  stop.soccer();stop.tennis();stop.nhl();await Promise.all([...b,...p]);
  assert.equal(timers.size,0);
})();
""", tmp_path)


@pytest.mark.parametrize("focus", ["H.q='a'", "H.book='prizepicks'", "H.detail='cs2|app|id'", "H.sport='cs2'"])
def test_a_focused_request_keeps_priority(tmp_path, focus):
    run(ENGINE+SETUP+"""
(async()=>{
  const x=[board('nba'),board('nfl'),price('tennis'),price('cs2')];
  await flush();assert.deepEqual(starts,['nba','nfl','tennis']);
  FOCUS;readPrice.drain();await flush();assert.equal(starts[3],'cs2');
  Object.values(stop).forEach(fn=>fn());await Promise.all(x);
})();
""".replace("FOCUS",focus), tmp_path)


def test_each_price_can_still_finish_while_both_boards_are_slow(tmp_path):
    run(ENGINE+SETUP+"""
(async()=>{
  const b=[board('nba'),board('nfl')];
  const p=[price('tennis'),price('cs2')];
  await flush();assert.equal(starts.length,3);
  stop.tennis();await flush();assert.equal(starts[3],'cs2');
  stop.cs2();await Promise.all(p);
  stop.nfl();stop.nba();await Promise.all(b);
  assert.equal(timers.size,0);
})();
""", tmp_path)


def test_server_backoff_is_not_bypassed_when_a_board_finishes(tmp_path):
    run(ENGINE+SETUP+"""
(async()=>{
  const b=[board('nba'),board('nfl')];
  const p=[price('tennis'),price('cs2')];
  await flush();readPrice.busy({status:503,retryAt:now+3000});
  stop.nba();await step(2999);assert.equal(starts.length,3);
  await step(1);assert.equal(starts[3],'cs2');
  stop.tennis();stop.cs2();stop.nfl();await Promise.all([...b,...p]);
})();
""", tmp_path)
