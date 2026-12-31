"""A 404 from /line for an s- row that the board, read again just now, still lists: the card reads it once more and opens. Anything that
changed, a board that did not come, or a second 404 leaves the card on its Retry. Plus the page's rule for asking a sport again."""
import json
import shutil

import pytest

from tests.test_ui_race_guards_1221 import _node, _slice, _src
from tests.test_virtual_404_1229 import _program

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")

ROW = {"sport": "nba", "event": {"id": "nba:espn:11", "start_utc": "2026-12-30T00:00:00Z", "lock_utc": "2026-12-30T00:00:00Z", "status": "scheduled"},
       "player": {"name": "Test Player", "key": "same", "id": "nba:player:espn:1", "team": "CHA", "opponent": "ORL"},
       "market": {"stat": "points", "period": "full_game", "line_type": "standard"},
       "offer": {"platform": "prizepicks", "offer_id": "s-" + "a" * 24, "line": 7.5, "revision": "v1", "seen_at": "2026-12-29T12:38:15Z",
                 "over": {"offered": True}, "under": {"offered": True}},
       "state": {"kind": "ok"}, "scout": {"side": "over", "units": 0, "grade": "B", "read_rev": "r1", "projection": 9.53}, "history": {}}


def test_an_s_row_still_on_the_renewed_board_is_read_once_more(tmp_path):
    js = _program({"before": ROW, "after": ROW, "doc": {"record": ROW}})
    js = js[:js.index("(async()=>{\n  let checked=0;")]
    old = "  if(mode==='forbidden')throw {status:403};\n  throw missing;\n"
    assert js.count(old) == 1
    js = js.replace(old, """  if(mode==='forbidden')throw {status:403};
  if(calls.filter(x=>x==='line').length===1||mode==='twice')throw missing;
  if(mode==='busy')throw {status:503,doc:{error:'busy'}};
  if(mode.startsWith('during-'))race[mode.slice(7)]();
  const doc=clone(detail);
  if(mode.startsWith('reply-'))changes[mode.slice(6)](doc.record);
  return doc;
""")
    js += """
Object.assign(changes,{read:q=>q.scout.read_rev='r2',unusable:q=>q.state={kind:'expired'}});
(async()=>{
  let n=0;
  async function run(name,again,opened=false){
    mode=name;now=base;calls=[];document.hidden=false;navigator.onLine=true;open=true;
    const r=clone(initial);
    b={at:now-27000,error:false,etag:'old',feeds,recs:new Map([[offerKey(r.offer.platform,r.offer.offer_id),r]])};
    R={boards:{nba:b},lines:{},me:{member:'test'}};
    H={expanded:id,detailSeq:0,book:'all',histSide:'over',cardTab:'overview'};
    if(name==='held')b.retryAt=now+60000;
    if(name==='secondary')H.cardRecs=new Map([[id,r]]);
    await selectDetail(id);
    assert.equal(calls.filter(x=>x==='line').length,again?2:1,name+' '+calls);
    assert.ok(calls.filter(x=>x==='board').length<=1,name);
    assert.ok(!calls.includes('confirm'),name);
    assert.equal(H.detailState==='ready',opened,name);
    assert.equal(!!H.detailDoc,opened,name);
    if(!opened&&open)assert.equal(H.detailState,'error',name);
    n++;
  }
  await run('renewed',true,true);
  await run('304',true,true);
  await run('twice',true);
  await run('busy',true);
  for(const name of ['withdrawn','failed','held','retry-at','secondary','forbidden'])await run(name,false);
  for(const name of ['price','revision','read','unusable'])await run('change-'+name,false);
  for(const name of ['price','revision','read','stat'])await run('reply-'+name,true);
  for(const name of ['other','closed','hidden','stale'])await run('during-'+name,true);
  for(const name of ['hidden','closed','other','stale','switched'])await run('before-'+name,false);
  console.log(JSON.stringify({n}));
})().catch(e=>{console.error(e);process.exit(1);});
"""
    assert _node(js, tmp_path)["n"] == 27


def test_a_sport_never_opened_is_asked_again_only_without_a_check_that_showed_lines(tmp_path):
    rule = _slice(_src("upgrade-hub.js"), "      const revived=", "      const changed=")
    cases = {
        "never opened, never checked": ({"at": 0, "recs": 0}, None, True),
        "never opened, last check empty": ({"at": 0, "recs": 0}, [], True),
        "never opened, last check has lines": ({"at": 0, "recs": 0}, ["prizepicks"], False),
        "opened, empty": ({"at": 5, "recs": 0}, ["prizepicks"], True),
        "opened, lines": ({"at": 5, "recs": 3}, None, False),
        "failed": ({"at": 5, "recs": 3, "error": True}, ["prizepicks"], True),
        "being read": ({"at": 0, "recs": 0, "busy": True}, None, False),
    }
    js = """const out={};for(const [name,[b,books]] of Object.entries(%s)){
  const next={features:{new_sports:{nhl:1}},sports:{nhl:true}},R={boards:{nhl:{...b,recs:{size:b.recs}}}};
  const slateHints=new Map(books?[['nhl',{books,at:1}]]:[]);
  %s
  out[name]=revived.length===1;}
console.log(JSON.stringify(out));""" % (json.dumps({k: v[:2] for k, v in cases.items()}), rule)
    assert _node(js, tmp_path) == {k: v[2] for k, v in cases.items()}
