"""Cold-start GETs share a single attempt budget with the visible league."""
import pytest

from tests.test_member_boot_retry_1226 import check
from tests.test_more_resume_1226 import PAGE, run, NODE


pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")


@pytest.mark.parametrize("status", [502, 503, 504])
def test_retry_header_survives_get_with_no_inner_busy_loop(tmp_path, status):
    check(tmp_path, """
  const code=STATUS;
  send=()=>reply(code,code===503?{error:'busy'}:null,'17');
  await assert.rejects(api('more-props?sport=nfl'),e=>e.status===code&&e.retryAt===start+17000);
  assert.equal(seen.length,1);
  assert.equal(cleared,0);
""".replace("STATUS", str(status)))


@pytest.mark.parametrize("response", [
    "()=>{throw {status:502,retryAt:now+17000}}",
    "()=>{throw {status:503,retryAt:now+17000}}",
    "()=>{throw {status:504,retryAt:now+17000}}",
    "()=>({sport:'nfl',warming:true,retry_s:17})",
])
def test_late_gateway_has_one_resume_without_replacing_the_board(tmp_path, response):
    run(PAGE + """
(async()=>{
  answer=RESPONSE;
  loadMore();await settle();
  assert.equal(calls,1);assert.equal(waiting.length,1);
  await tick(16999);loadMore();await settle();
  assert.equal(calls,1);assert.equal(paints,0);
  document.hidden=true;await tick(1);
  assert.equal(calls,1);assert.equal(paints,0);
  answer=good;document.hidden=false;resumeBoards();resumeBoards();await settle();
  assert.equal(calls,2);assert.equal(paints,1);assert.equal(boards,0);
  assert.deepEqual(H.extraRecs,[{id:'fresh'}]);
  assert.equal(waiting.length,0);
})();
""".replace("RESPONSE", response), tmp_path)


def test_mixed_gateway_and_busy_has_no_fourth_retry(tmp_path):
    run(PAGE + """
(async()=>{
  answer=()=>{throw {status:[502,503,504,503][calls-1]}};
  loadMore();await settle();
  for(const ms of [4000,10000,20000])await tick(ms);
  assert.equal(calls,4);assert.equal(waiting.length,0);
  assert.equal(paints,0);assert.equal(boards,0);
})();
""", tmp_path)
