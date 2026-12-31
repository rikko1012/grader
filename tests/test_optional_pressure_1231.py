"""Exercise the actual hub queues and retry timers without a live server."""
import pytest

from tests.test_member_boot_retry_1226 import check
from tests.test_member_price_retry_1226 import ENGINE
from tests.test_page_restart_1223 import NODE, run

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")


def prices(tmp_path, body, engine=ENGINE):
    js = engine + """
    (async()=>{
      H.book='all';
      const sports=['nba','nfl','nhl','cbb'];
      for(const s of sports)R.boards[s]={at:now,recs:new Map([['active',{}]])};
      const refused=()=>Promise.reject({status:503,retryAt:now+4000,doc:{error:'market_edge_unavailable'}});
      const ok=s=>Promise.resolve(doc(s));
      response=s=>calls.length<=2?refused():ok(s);
    """ + body + """
      assert.equal(mxQueued.size+mxBusy.size,0);
      console.log('true');
    })().catch(e=>{console.error(e);process.exitCode=1});
    """
    assert run(js, tmp_path) is True


@pytest.mark.parametrize("random,delay", [(0, 450), (0.999, 749)])
def test_two_busy_sports_pause_once_without_spending_retries(tmp_path, random, delay):
    prices(tmp_path, f"Math.random=()=>{random};const delay={delay};" + """
      response=s=>calls.length<=4?refused():ok(s);
      const work=loadMarketEdge(sports);
      await flush();assert.deepEqual(calls,['nba','nfl']);
      await step(delay-1);readPrice.drain();await flush();
      assert.deepEqual(calls,['nba','nfl']);
      await step(1);await work;
      assert.deepEqual(calls,sports);
      assert.equal(mxRetry.size,4);
      await step(5000-delay-1);assert.equal(calls.length,4);
      await step(501);await step(delay);
      assert.deepEqual(calls,[...sports,...sports]);
      assert.equal(mxRetry.size+timers.size,0);
    """)


@pytest.mark.parametrize("action", [
    "H.q='player';readPrice.drain()",
    "H.sport='nhl';readPrice.drain()",
    "H.detail='nhl|app|id';readPrice.drain()",
    "H.book='prizepicks';readPrice.drain()",
    "loadMarketEdge(['nhl'],true)",
])
def test_focus_and_manual_refresh_interrupt_pause(tmp_path, action):
    prices(tmp_path, """
      const work=loadMarketEdge(sports.slice(0,3));
      await flush();assert.equal(calls.length,2);
      await step(50);
    """ + action + """
      await flush();assert.deepEqual(calls,['nba','nfl','nhl']);
      await work;await step(1000);assert.equal(calls.length,3);
      assert.equal(timers.size,2);
    """)


@pytest.mark.parametrize("leave", ["document.hidden=true", "H.section='studio'", "R.boards.nhl.recs.clear()"])
def test_paused_work_rechecks_visibility_at_dispatch(tmp_path, leave):
    prices(tmp_path, """
      const work=loadMarketEdge(sports.slice(0,3));
      await flush();assert.equal(calls.length,2);
    """ + leave + """
      await step(450);await work;
      assert.deepEqual(calls,['nba','nfl']);
      document.hidden=true;await step(10000);
      assert.equal(calls.length,2);assert.equal(timers.size,0);
    """)


def test_disabled_edge_does_no_work(tmp_path):
    prices(tmp_path, """
      await loadMarketEdge(sports);await loadMarketEdge(sports,true);await step(10000);
      assert.equal(calls.length+timers.size,0);
    """, ENGINE.replace("MX=true", "MX=false"))


def test_separate_inventory_pause_leaves_direct_reads_and_each_deadline_intact(tmp_path):
    check(tmp_path, """
      R.boards={nba:{at:now},nfl:{},nhl:{},cbb:{},cfb:{}};
      send=path=>seen.length<=2?reply(503,{error:'temporarily_busy'},'5'):
        reply(200,{sport:path.split('=')[1],books:['underdog']});
      refreshHints();await advance(449);assert.equal(seen.length,2);
      const direct=[];
      await Promise.all([R.readBoard('nba',()=>direct.push('board')),
        readPrice('nba',()=>direct.push('edge'))]);
      assert.deepEqual(direct,['board','edge']);
      await advance(1);assert.deepEqual(seen[2],['sport-lines?sport=cbb',450,'GET']);
      await advance(4569);assert.equal(seen.length,4);
      await advance(1);assert.deepEqual(seen.map(x=>x[1]),[0,0,450,450,5020,5020]);
      assert.equal(hintFailures.size+hintBusy.size,0);
    """, hints=True)
