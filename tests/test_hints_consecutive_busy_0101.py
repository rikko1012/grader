"""Run the hub's real optional inventory queue against a timed cold start."""
import pytest

from tests.test_member_boot_retry_1226 import check
from tests.test_page_restart_1223 import NODE

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")

SETUP = """
  const tabs=['nfl','nhl','cbb','cfb','soccer','tennis','wnba','mlb','cod','valorant'];
  const openTabs=n=>{
    R.boards={nba:{at:now}};
    for(const s of tabs.slice(0,n))R.boards[s]={};
  };
  const busy=()=>reply(503,{error:'temporarily_busy'},'5');
  const live=path=>reply(200,{sport:path.split('=')[1],books:['underdog']});
  const calls=s=>seen.filter(([path])=>path==='sport-lines?sport='+s).map(([,t])=>t);
"""


@pytest.mark.parametrize("jitter,delay", [(0, 450), (.999, 749)])
def test_second_pair_of_refusals_leaves_room_for_recovery(tmp_path, jitter, delay):
    check(tmp_path, SETUP + f"Math.random=()=>{jitter};const delay={delay};" + """
      openTabs(8);
      const known={at:now-61000,books:['prizepicks']};
      slateHints.set('nfl',known);
      send=path=>now-start<2*delay?busy():live(path);
      refreshHints();await advance(2*delay-1);
      assert.deepEqual(seen.map(x=>x[1]),[0,0,delay,delay]);
      assert.strictEqual(slateHints.get('nfl'),known);
      assert.equal(hintAttempts.size,4);
      const direct=[];
      await Promise.all([R.readBoard('nba',()=>direct.push('board')),
        readPrice('nba',()=>direct.push('price'))]);
      assert.deepEqual(direct,['board','price']);
      await advance(1);
      for(const s of tabs.slice(4,8)){
        assert.deepEqual(calls(s),[2*delay]);
        assert.equal(slateHints.get(s).at,start); // no new clock for a queued check
      }
      await advance(10000);
      for(const s of tabs.slice(0,4)){
        const times=calls(s);
        assert.equal(times.length,2);
        assert.ok(times[1]-times[0]>=5020&&times[1]-times[0]<5720);
      }
      assert.equal(seen.length,12);
      assert.equal(hintAttempts.size+hintFailures.size+hintBusy.size,0);
    """, hints=True)


def test_persistent_pressure_is_bounded_and_never_rearms_a_spent_retry(tmp_path):
    check(tmp_path, SETUP + """
      openTabs(10);send=busy;
      refreshHints();await advance(1350);
      assert.deepEqual(seen.map(x=>x[1]),[0,0,450,450,900,900,1350,1350,1350,1350]);
      await advance(90000);
      for(const s of tabs){
        const times=calls(s);
        assert.deepEqual(times.map(t=>t-times[0]),[0,5020,15040,38060]);
        assert.equal(hintAttempts.get(s),3);
      }
      assert.equal(hintBusy.size+slateHints.size,0);
    """, hints=True)


def test_hidden_page_drops_queued_reads_and_selection_skips_its_own_hint(tmp_path):
    check(tmp_path, SETUP + """
      openTabs(8);send=path=>now-start<500?busy():live(path);
      refreshHints();await advance(500);
      assert.equal(seen.length,4);
      document.hidden=true;await advance(500);
      assert.equal(seen.length,4);assert.equal(hintBusy.size,0);
      H.sport='soccer';document.hidden=false;
      refreshHints();refreshHints();await advance(0);
      assert.equal(seen.length,7);assert.deepEqual(calls('soccer'),[]);
      await advance(6000);
      assert.equal(seen.length,11);
      assert.equal(hintBusy.size+hintFailures.size+hintAttempts.size,0);
    """, hints=True)


def test_search_interrupts_the_second_pause(tmp_path):
    check(tmp_path, SETUP + """
      openTabs(8);send=path=>now-start<500?busy():live(path);
      refreshHints();await advance(500);assert.equal(seen.length,4);
      H.q='player';readHint.drain();await advance(0);
      assert.deepEqual(seen.slice(4).map(x=>x[1]),[500,500,500,500]);
      await advance(6000);assert.equal(seen.length,12);
    """, hints=True)


@pytest.mark.parametrize("n,failures", [(8, []), (5, [1, 2, 3, 4]), (8, [1, 2, 3, 5])])
def test_success_breaks_the_pair_and_a_single_remaining_tab_never_waits(tmp_path, n, failures):
    check(tmp_path, SETUP + f"openTabs({n});const rejected={failures};" + """
      send=path=>rejected.includes(seen.length)?busy():live(path);
      refreshHints();await advance(rejected.length?450:0);
      assert.equal(seen.length,Object.keys(R.boards).length-1);
      await advance(6000);
      assert.equal(seen.length,slateHints.size+rejected.length);
    """, hints=True)
