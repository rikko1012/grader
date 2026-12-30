"""Queue a real comparison read, change the search, then control its server and local clocks."""
import pytest

from tests.test_member_price_retry_1226 import ENGINE
from tests.test_page_restart_1223 import NODE, run

pytestmark = pytest.mark.skipif(NODE is None, reason='node is needed')

COLD = ENGINE + """
H.book='all';H.q='nobody';
R.boards.nba.recs.set('active',{sport:'nba'});
response=s=>Promise.resolve(doc(s));
"""


@pytest.mark.parametrize('selection', [
    "H.detail='nba|book|card'", "H.sport='nba'", "H.book='draftkings'",
    "R.boards.nba.recs=new Map([['replacement',{}]])",
])
def test_new_edition_card_or_direct_selection_cannot_be_hidden_by_a_previous_search(tmp_path, selection):
    run(COLD + """
(async()=>{
  priceSearch([]);edgeIfStale();await flush();
  assert.deepEqual(calls,[]);assert.ok(mxDeferred.has('nba'));
  SELECT;
  edgeIfStale(['nba']);await flush();
  assert.deepEqual(calls,['nba']);assert.equal(mxDeferred.size,0);
  assert.equal(mxDoc({sport:'nba'}).sport,'nba');
})();
""".replace('SELECT', selection), tmp_path)


@pytest.mark.parametrize('demand', [
    "H.research={active:()=>true}", "H.view='games'", "H.shown=[{}]",
    "R.boards.nba.comparisonRows=[{}]", "R.boards.nba.exchangeRows=[{}]", "R.boards.nba.novigRows=[{}]",
])
def test_partial_or_price_dependent_results_cannot_suppress_a_comparison(tmp_path, demand):
    run(COLD + """
(async()=>{
  DEMAND;
  priceSearch([]);edgeIfStale();await flush();
  assert.deepEqual(calls,['nba']);assert.equal(mxDeferred.size,0);
})();
""".replace('DEMAND', demand), tmp_path)


def test_forced_check_obeys_original_busy_deadline_and_does_not_retry_a_refusal(tmp_path):
    run(COLD + """
(async()=>{
  priceSearch([]);edgeIfStale();await flush();assert.deepEqual(calls,[]);
  response=()=>busy(503,now+12000);edgeIfStale(['nba'],true);await flush();
  assert.deepEqual(calls,['nba']);
  H.q='';priceSearch([{sport:'nba'}]);edgeIfStale();resumePrices();await step(11999);
  assert.deepEqual(calls,['nba']);assert.equal(mxDeferred.size,0);
  response=()=>busy(401);await step(1);
  H.q='nobody';priceSearch([]);H.q='';priceSearch([{sport:'nba'}]);resumePrices();await step(60000);
  assert.deepEqual(calls,['nba','nba']);assert.equal(mxDoc({sport:'nba'}),null);
})();
""", tmp_path)
