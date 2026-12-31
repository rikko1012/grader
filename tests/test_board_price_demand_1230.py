"""Exercise the actual hub dispatch code with no network or live prices."""
import pytest

from tests.test_member_price_retry_1226 import ENGINE
from tests.test_more_resume_1226 import PAGE
from tests.test_page_restart_1223 import HUB, NODE, cut, run

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")


def test_all_does_not_send_empty_sports_but_refill_and_open_card_still_work(tmp_path):
    run(ENGINE + """
(async()=>{
  H.book='all';R.boards.nba.recs.set('on',{});R.boards.cbb={at:0,recs:new Map()};
  response=s=>Promise.resolve(doc(s));
  edgeIfStale();await flush();resumePrices();await flush();
  assert.deepEqual(calls,['nba']);assert.equal(mxQueued.size,0);
  H.detail='nfl|app|id';edgeIfStale(['nfl']);await flush();
  assert.deepEqual(calls,['nba','nfl']);
  H.detail=null;R.boards.cbb.at=now;R.boards.cbb.recs=new Map([['arrived',{}]]);
  edgeIfStale();await flush();assert.deepEqual(calls,['nba','nfl','cbb']);
  H.book='draftkings';R.boards.nfl.at++;edgeIfStale();await flush();
  assert.deepEqual(calls,['nba','nfl','cbb','nfl']);
})();
""", tmp_path)


def test_empty_while_waiting_for_price_slot_spares_request_and_retry_budget(tmp_path):
    run(ENGINE + """
(async()=>{
  H.book='all';R.boards.nhl={at:now,recs:new Map()};
  for(const b of Object.values(R.boards))b.recs.set('active',{});
  const release={};response=s=>new Promise(resolve=>release[s]=()=>resolve(doc(s)));
  edgeIfStale();await flush();assert.deepEqual(calls,['nba','nfl']);
  R.boards.nhl.recs=new Map();release.nba();release.nfl();await flush();
  assert.deepEqual(calls,['nba','nfl']);assert.equal(mxQueued.size,0);assert.equal(mxRetry.size,0);
  R.boards.nhl.first={recs:new Map([['early',{}]]),until:now+5000};
  edgeIfStale();await flush();release.nhl();await flush();
  assert.deepEqual(calls,['nba','nfl','nhl']);
  await step(5000);assert.equal(mxDoc({sport:'nhl'}),null);
})();
""", tmp_path)


def test_expired_prices_deleted_while_empty_do_not_delay_a_returning_sport(tmp_path):
    run(ENGINE + """
(async()=>{
  H.book='all';const b=R.boards.nba;b.recs.set('active',{});
  response=s=>Promise.resolve({...doc(s),expires_at:new Date(now+1000).toISOString()});
  edgeIfStale();await flush();assert.deepEqual(calls,['nba']);
  b.recs=new Map();await step(1000);expireMarketPrices();await flush();
  assert.deepEqual(calls,['nba']);assert.equal(H.mx.nba,undefined);
  // A board and price clock can coincide. A spent document cannot count
  // as a recent read when its sport is back on the board.
  b.recs=new Map([['back',{}]]);
  edgeIfStale();edgeIfStale();await flush();assert.deepEqual(calls,['nba','nba']);
  assert.equal(mxDoc({sport:'nba'}).sport,'nba');
  response=()=>busy(401);await loadMarketEdge(['nba']);edgeIfStale();await step(5000);
  assert.equal(mxDoc({sport:'nba'}),null);assert.deepEqual(calls,['nba','nba','nba']);
})();
""", tmp_path)


def test_supplemental_only_and_direct_sport_remain_eligible(tmp_path):
    run(ENGINE + """
(async()=>{
  H.book='all';R.boards.nfl.comparisonRows=[{}];response=s=>Promise.resolve(doc(s));
  edgeIfStale();await flush();assert.deepEqual(calls,['nfl']);
  H.sport='nba';edgeIfStale();await flush();assert.deepEqual(calls,['nfl','nba']);
})();
""", tmp_path)


def test_empty_main_board_does_not_request_props_that_require_a_main_player(tmp_path):
    run(PAGE + """
(async()=>{
  H.extraRecs=[];answer=good;
  const b=R.boards.nfl={at:now,recs:new Map(),error:false,refreshFailed:false};
  await loadMore();assert.equal(calls,0);assert.equal(moreAt.nfl,undefined);
  b.recs=new Map([['live',{}]]);await loadMore();assert.equal(calls,1);
  assert.deepEqual(H.extraRecs,[{id:'fresh'}]);assert.equal(paints,1);
})();
""", tmp_path)


@pytest.mark.parametrize("state", ["{refreshFailed:true}", "{retry:true}", "{comparisonRows:[{}]}", "{first:{}}", "{}"])
def test_uncertain_empty_or_existing_more_rows_still_refresh(tmp_path, state):
    run(PAGE + """
(async()=>{
  answer=good;R.boards.nfl={at:now,recs:new Map(),...STATE};
  if(Object.keys(STATE).length)H.extraRecs=[];
  await loadMore();assert.equal(calls,1);assert.deepEqual(H.extraRecs,[{id:'fresh'}]);
})();
""".replace("STATE", state), tmp_path)


LOAD = """
let extraRead=0,more=0;
let drained=0;
const readPrice={drain(){drained++}};
const H={sport:'nba',book:'all',section:'board',polledAt:{}};
const R={boards:{nba:{at:1},nfl:{at:2}},readBoard:{drain(){}}};
const isOpen=()=>true,allowed=()=>['nba','nfl'],visibleSports=()=>H.sport==='all'?allowed():[H.sport];
const BF=false,FAST=false,paintBoard=()=>{},setBoardBusy=()=>{},setTimeout=()=>{},refreshHints=()=>{};
const collectBoards=()=>true,checkAlerts=()=>{},openPending=()=>{},edgeIfStale=()=>{},loadBookLines=()=>{};
const isExtra=b=>b==='book',rec=()=>null,loadMore=()=>more++,loadExtra=()=>++extraRead;
const pending=new Map(),requestBoard=s=>new Promise(resolve=>pending.set(s,resolve));
""" + cut(HUB, "  async function load(force=false,", "  // SCOUT_BACKGROUND_ALERTS deep link")


def test_old_board_completion_cannot_trigger_unrelated_sport_prices(tmp_path):
    run(LOAD + """
(async()=>{
  const stale=load();H.sport='nfl';
  const live=load();pending.get('nfl')();await live;
  pending.get('nba')();await stale;assert.equal(more,1);assert.equal(drained,2);
  H.book='book';
  const unrelated=load(true,['nba']);pending.get('nba')();await unrelated;
  assert.equal(extraRead,0);
})();
""", tmp_path)


def test_book_open_does_not_restart_its_own_request_after_main_board(tmp_path):
    run(LOAD + """
const sportsbookCounts=()=>[{id:'book',by:[['nba',10]]}],section=()=>{},scrollTop=()=>{};
const actions={
""" + cut(HUB, "    'book-open'(id)", "    'mt-jump'()") + """
};
(async()=>{
  actions['book-open']('book');assert.equal(extraRead,1);
  pending.get('nba')();await new Promise(done=>setImmediate(done));assert.equal(extraRead,1);
  const manual=load(true);pending.get('nba')();await manual;assert.equal(extraRead,2);
})();
""", tmp_path)
