"""Delayed Genie answers belong to the original member and current card."""
import pytest

from tests.test_genie_busy_race import DRAWER_STUBS, HUB_STUBS
from tests.test_page_restart_1223 import ERR, HUB, NODE, UP, cut, run

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")

API = """
const SESSION={},API='',TOKEN='',noteServerTime=()=>{},firstClear=()=>{cleared++};
let cleared=0;
const sessionError=()=>new ApiError(401,{}),accountChanged=sessionError;
let release, calls=0;
const fetch=async path=>({ok:true,status:200,json:async()=>{
  calls++;
  return new Promise(resolve=>release=resolve);
}});
""" + cut(UP, "  async function apiOnce(", "  /* board-first-1222: the first read of the account") + cut(
    UP, "  async function api(path,", "  /* journey 2026-11-30:")


@pytest.mark.parametrize("hub", [True, False], ids=["hub", "drawer"])
@pytest.mark.parametrize("change", ["same", "logout", "member", "changed", "switch", "explicit", "newer"])
def test_pending_question_uses_the_original_member_and_card(tmp_path, hub, change):
    if hub:
        view = ERR + HUB_STUBS + cut(HUB, "const detailRev = r =>", "\n") + "\n" + cut(
            HUB, "const G={key:null", "function tabHtml(")
        paint, switch = "askHtml(rec(H.detail))", "H.detail='B';RECS.B={...RECS.A,offer:{...RECS.A.offer,offer_id:'o2'}}"
    else:
        view = DRAWER_STUBS.replace("class ApiError extends Error {}", ERR) + cut(
            UP, "const G = { key: null", "function genieHtml(")
        paint, switch = "askHtml(P.rec)", "P.rec={...P.rec,key:'B',offer:{...P.rec.offer,offer_id:'o2'}}"
    run(view + API + """
(async()=>{
  const change='""" + change + """';
  R.me.member='one';R.me.features.genie_ai='no';
  const paint=()=>""" + paint + """;
  paint();
  const authLost=['logout','changed','member'].includes(change);
  if(authLost){
    G.context={line:0};
    G.turns=[{q:'private question',reply:['private reply']}];
  }
  const task=change==='newer'?genieSwitch(true):genieAsk('What is the projection?',change==='explicit'?true:undefined);
  await new Promise(r=>setImmediate(r));assert.equal(calls,1);
  const first=release;
  if(change==='logout')SESSION.ended={};
  if(change==='changed')SESSION.changed=true;
  if(change==='member')R.me={...R.me,member:'two',features:{...R.me.features}};
  if(change==='switch'||change==='explicit'||change==='newer'){""" + switch + """;paint();}
  if(change==='newer'){
    const latest=genieSwitch(false);
    await new Promise(r=>setImmediate(r));assert.equal(calls,2);
    release({ai_permission:'no'});await latest;
  }
  first({sentences:['Original result'],context:{line:1},ai_permission:'yes'});
  await task;
  assert.equal(cleared,change==='changed'?1:0);
  if(authLost){
    assert.equal(G.turns.length,0);assert.equal(G.q,'');assert.equal(G.asked,'');
    assert.equal(paint().includes('private reply'),false);
    assert.match(G.err,/account/i);
  }
  assert.equal(paint().includes('Original result'),change==='same');
  assert.equal(!!G.context,change==='same');
  assert.equal(R.me.features.genie_ai,change==='same'||change==='explicit'?'yes':'no');
  assert.equal(G.busy,false);assert.equal(calls,change==='newer'?2:1);
})();
""", tmp_path)


@pytest.mark.parametrize("path", ["genie-ask", "genie-slip"])
def test_ended_session_rejects_late_board_and_slip_answers(tmp_path, path):
    run(ERR + "const R={me:{member:'one'}};\n" + API + """
(async()=>{
  const query=api('""" + path + """',{question:'one'});
  await new Promise(r=>setImmediate(r));assert.equal(calls,1);
  SESSION.ended={};release({sentences:['Original result']});
  await assert.rejects(query,ApiError);assert.equal(calls,1);
})();
""", tmp_path)
