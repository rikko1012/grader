"""The research queue may outlive the board that asked for an All-sports read."""
import pytest

from tests.test_team_queue_1226 import WARM
from tests.test_team_retry_1226 import NODE, RESEARCH, cut, run

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")

ALL = WARM.replace("allowed=()=>['nba']", "allowed=()=>sports") + cut(
    RESEARCH, "   function fetchTeam()", "   let refreshPrice="
) + """
const sports=['nba','nfl','nhl','cfb','dota','cs2','soccer','lol','tennis'];
pool.push(...sports.slice(1).map(sport=>({sport})));
H.sport='all';fetchTeam();
const drain=async()=>{
  for(const sport of sports)if(release.has(sport))await finish(sport);
  assert.equal(pending.size,0);
  assert.equal(queue.length,0);
  assert.equal(jobs,0);
  assert.equal(toQueue.size,0);
};
"""


def test_departed_board_does_not_start_leftover_background_work(tmp_path):
    run(ALL + """
(async()=>{
  assert.deepEqual(asked(),['nba']);
  H.section='account';
  await drain();
  // NFL was picked up by the research queue, but the shared phone loader
  // had not sent it yet. Abandon both levels without a negative cache entry.
  assert.deepEqual(asked(),['nba']);
  assert.equal(cache.has(oddsPath('nfl')),false);
  assert.equal(cache.has(oddsPath('nhl')),false);
  H.section='board';H.sport='nhl';fetchTeam();
  assert.deepEqual(asked(),['nba','nhl']);
  await finish('nhl');
  assert.equal(cache.get(oddsPath('nhl')).data.sport,'nhl');
})();
""", tmp_path)


def test_keep_new_tab_and_any_card_joining_the_queue(tmp_path):
    run(ALL + """
(async()=>{
  H.sport='tennis';fetchTeam();
  request(oddsPath('cs2'),240000);
  await drain();
  assert.deepEqual(asked(),['nba','cs2','tennis']);
  assert.equal(cache.has(oddsPath('nfl')),false);
  assert.equal(cache.get(oddsPath('cs2')).data.sport,'cs2');
  assert.equal(cache.get(oddsPath('tennis')).data.sport,'tennis');
})();
""", tmp_path)


def test_card_can_join_after_dispatch_to_the_second_queue(tmp_path):
    run(ALL + """
(async()=>{
  assert.deepEqual(asked(),['nba']);
  assert.ok(toQueue.has('nfl'));
  H.section='account';
  request(oddsPath('nfl'),240000);
  await drain();
  assert.deepEqual(asked(),['nba','nfl']);
  assert.equal(cache.get(oddsPath('nfl')).data.sport,'nfl');
})();
""", tmp_path)


def test_same_view_and_server_retry_time_survive_a_tab_change(tmp_path):
    run(ALL + """
(async()=>{
  await drain();
  assert.deepEqual(asked(),sports);
  await step(60000);H.sport='nba';
  reply=()=>busy(9500);fetchTeam();await flush();
  assert.equal(calls.length,sports.length+1);
  reply=s=>Promise.resolve(answer(s));
  await step(9499);assert.equal(calls.length,sports.length+1);
  await step(1);assert.equal(calls.length,sports.length+2);
  assert.equal(cache.get(oddsPath('nba')).data.sport,'nba');
})();
""", tmp_path)
