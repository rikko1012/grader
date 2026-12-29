"""Run the actual boot and sport tab GETs through a timed gateway outage, without a browser or network."""
import pytest

from tests.test_page_restart_1223 import ERR, HUB, NODE, UP, cut, run

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")

CLIENT = ERR + """
const start=1800000000000, pending=new Map(), events=new Map(), seen=[], notes=[], earlyReplies=new Map();
let now=start, send, cleared=0, banners=0;
Date.now=()=>now; Math.random=()=>0;
const setTimeout=(fn,ms)=>{pending.set(fn,now+ms);return fn}, clearTimeout=fn=>pending.delete(fn);
const flush=()=>new Promise(resolve=>setImmediate(resolve));
async function advance(ms){
  const end=now+ms;
  for(let n=0;n<60;n++){
    await flush();
    const next=[...pending].sort((a,b)=>a[1]-b[1])[0];
    if(!next||next[1]>end){now=end;return;}
    pending.delete(next[0]);now=next[1];next[0]();
  }
  assert.fail('retry loop');
}
const addEventListener=(key,fn)=>events.set(key,fn),removeEventListener=key=>events.delete(key);
const document={hidden:false,addEventListener,removeEventListener};
const window={scoutFast:true,scoutEarly:path=>{const r=earlyReplies.get(path);earlyReplies.delete(path);return r}};
Object.defineProperty(globalThis,'navigator',{value:{onLine:true},configurable:true});
const SESSION={at:0},TOKEN='',API='',FIRST_ON=false,R={me:null,boards:{}},BOOT={wake:null};
const bootCover=s=>notes.push(s),firstClear=()=>cleared++,noteServerTime=()=>{},sessionBanner=()=>banners++;
const isObj=x=>!!x&&typeof x==='object',isStr=x=>typeof x==='string';
const reply=(status,doc,after=null)=>({status,ok:status===200,
  json:async()=>{if(doc===null)throw new SyntaxError('gateway HTML');return doc},
  headers:{get:key=>key==='Retry-After'?after:null}});
const fetch=async(path,opt)=>{
  seen.push([path,now-start,opt.method||'GET']);
  assert.equal(opt.credentials,'same-origin');
  return send(path);
};
""" + cut(UP, "  function withRetryTime(", "  /* journey 2026-11-30: a sign-in") + cut(
    UP, "  const sessionError =", "  function signInHref(") + cut(
    UP, "  const refused = (e) =>", "  /* the app's own files:") + cut(
    UP, "  async function boardRead(", "  document.addEventListener('scout-board-subscribed'")

HINTS = """
const H={section:'board',sport:'nba'},slateHints=new Map(),hintBusy=new Set(),isOpen=()=>true;
const allowed=()=>Object.keys(R.boards),syncSportTabs=()=>{};
""" + cut(HUB, "  function readQueue(", "  const slateHints=") + cut(
    HUB, "  const warmingSports=", "  function listedSports()")


def check(tmp_path, body, hints=False):
    result = run(CLIENT + (HINTS if hints else "") + "(async()=>{\n" + body + """
  assert.equal(pending.size,0);
  assert.equal(events.size,0);
  console.log('true');
})().catch(e=>{console.error(e);process.exitCode=1});
""", tmp_path)
    assert result is True


def test_twenty_second_gateway_outage_does_not_consume_extra_member_reads_or_sign_out(tmp_path):
    check(tmp_path, """
  earlyReplies.set('me',reply(502,null));
  send=()=>now-start<20000?reply(502,null):reply(200,{member:'same'});
  const waiting=askMe();await advance(20000);
  assert.deepEqual(seen,[1000,4000,12000].map(t=>['me',t,'GET']));
  assert.equal(cleared,0);assert.equal(SESSION.ended,undefined);
  await advance(13000);await advance(6000);
  assert.deepEqual(await waiting,{member:'same'});assert.equal(seen.length,4);
  assert.equal(notes.at(-1),'');
""")


@pytest.mark.parametrize('status', [429, 502, 503, 504])
def test_member_retry_obeys_the_original_deadline_even_on_manual_or_online_wake(tmp_path, status):
    check(tmp_path, f"const status={status};" + """
  const deadline=start+16000;
  earlyReplies.set('me',Object.assign(reply(status,null,new Date(deadline).toUTCString()),{scoutAt:start-4000}));
  send=()=>reply(200,{member:'same'});
  const waiting=askMe();await advance(10000);
  assert.equal(seen.length,0);assert.ok(notes.some(Boolean));
  BOOT.wake();events.get('online')();events.get('visibilitychange')();await advance(5999);
  assert.equal(seen.length,0);await advance(1);
  assert.deepEqual(await waiting,{member:'same'});
  assert.deepEqual(seen,[['me',16000,'GET']]);
""")


def test_hidden_tab_stops_boot_retries_and_one_visible_wake_recovers(tmp_path):
    check(tmp_path, """
  send=()=>seen.length===1?reply(503,null,'5'):reply(200,{member:'same'});
  const waiting=askMe();await advance(0);
  document.hidden=true;await advance(60000);assert.equal(seen.length,1);
  document.hidden=false;events.get('visibilitychange')();events.get('online')();
  await advance(0);assert.deepEqual(await waiting,{member:'same'});
  assert.deepEqual(seen,[['me',0,'GET'],['me',60000,'GET']]);
""")


def test_auth_refusal_and_writes_are_not_retried(tmp_path):
    check(tmp_path, """
  send=()=>reply(503,{error:'busy'},'12');
  await assert.rejects(api('track',{leg:'fixture'}),e=>e.status===503);
  send=path=>path==='/auth/me'?reply(200,{required:true,member:false}):reply(401,{});
  assert.equal(await askMe(),null);
  assert.deepEqual(seen,[['track',0,'POST'],['me',0,'GET'],['/auth/me',0,'GET']]);
  assert.ok(SESSION.ended);assert.equal(cleared,1);assert.equal(banners,1);
""")


def test_unhinted_busy_member_reply_has_one_visible_retry_queue(tmp_path):
    check(tmp_path, """
  send=()=>seen.length===1?reply(503,{error:'busy'}):reply(200,{member:'same'});
  const waiting=askMe();await advance(0);document.hidden=true;
  await advance(6000);assert.equal(seen.length,1);
  document.hidden=false;events.get('visibilitychange')();events.get('online')();
  await advance(0);assert.deepEqual(await waiting,{member:'same'});
  assert.deepEqual(seen,[['me',0,'GET'],['me',6000,'GET']]);
""")


@pytest.mark.parametrize('status', [502, 503, 504])
def test_gateway_board_and_hint_keep_the_real_retry_after(tmp_path, status):
    check(tmp_path, f"const status={status};" + """
  const path='board?sport=nhl';
  earlyReplies.set(path,Object.assign(reply(status,null,'12'),{scoutAt:start-2000}));
  send=()=>reply(status,null,'12');
  await assert.rejects(boardRead(path),e=>e.status===status&&e.retryAt===start+10000);
  assert.equal(seen.length,0);
  R.boards.nhl={};refreshHints();await advance(11999);assert.equal(seen.length,1);
  send=()=>reply(200,{sport:'nhl',books:['underdog']});await advance(21);
  assert.equal(seen.length,2);assert.deepEqual(slateHints.get('nhl').books,['underdog']);
""", hints=True)


def test_three_sport_lines_busy_replies_preserve_last_hint_then_recover(tmp_path):
    check(tmp_path, """
  const known={books:['underdog'],at:now-1000};
  R.boards.nhl={};slateHints.set('nhl',known);
  send=()=>seen.length<=3?reply(503,{error:'temporarily_busy'},'5'):reply(200,{sport:'nhl',books:['prizepicks']});
  refreshHints(['nhl']);await advance(38059);
  assert.equal(seen.length,3);assert.strictEqual(slateHints.get('nhl'),known);
  assert.equal(hintFailures.get('nhl').deferred,true);
  await advance(1);
  assert.deepEqual(seen,[0,5020,15040,38060].map(t=>['sport-lines?sport=nhl',t,'GET']));
  assert.deepEqual(slateHints.get('nhl'),{books:['prizepicks'],at:now});
  assert.equal(hintFailures.size+hintAttempts.size+hintBusy.size,0);
""", hints=True)


def test_three_different_busy_tabs_recover_once_each_in_the_existing_queue(tmp_path):
    check(tmp_path, """
  const sports=['nfl','nhl','soccer'];
  sports.forEach(s=>R.boards[s]={});
  let busy=0,peak=0;
  send=async path=>{
    peak=Math.max(peak,++busy);await Promise.resolve();busy--;
    return now===start?reply(503,{error:'temporarily_busy'},'5')
      :reply(200,{sport:path.split('=')[1],books:['underdog']});
  };
  refreshHints();refreshHints();await advance(4999);
  refreshHints(sports);await flush();
  assert.equal(seen.length,3);assert.equal(slateHints.size,0);
  await advance(21);assert.equal(slateHints.size,3);assert.equal(seen.length,6);
  assert.ok(peak<=2);
  for(const s of sports){
    assert.deepEqual(seen.filter(([path])=>path.endsWith('='+s)).map(x=>x[1]),[0,5020]);
    assert.deepEqual(slateHints.get(s).books,['underdog']);
  }
""", hints=True)


def test_temporary_state_failure_preserves_the_account_draft_for_the_next_read(tmp_path):
    check(tmp_path, """
  const T={legs:[],types:{},ready:false}, DRAFT_MAX_MS=86400000,MAX_LEGS=8;
  const paintTray=()=>{},removeStarted=()=>{},scheduleCheck=()=>{},scheduleAdvice=()=>{};
  let savesDue=0;const saveSoon=()=>savesDue++,cleanLeg=l=>Boolean(l.id);
  const draft=JSON.stringify({legs:[{id:'local'}],base:[],types:{},at:start});
  const localStorage={getItem:key=>key==='scout-workspace-draft:same'?draft:null};
""" + cut(UP, '  const legIds =', '\n') + '\n' + cut(UP, '  function mergeLegs(', '  function adoptRemote(') +
        cut(UP, '  async function loadState(', '  function slipChanged(') + """
  send=path=>path==='me'?reply(200,{member:'same'}):reply(502,null);
  R.me=await askMe();await loadState();
  assert.ok(T.saveFail&&!T.ready);assert.equal(savesDue,0);assert.equal(readDraft().legs[0].id,'local');
  await advance(5000);
  send=()=>reply(200,{member:'same',rev:8,slip:{legs:[{id:'account'}]}});
  await loadState();assert.ok(T.ready&&!T.saveFail);
  assert.deepEqual(T.legs.map(l=>l.id),['local','account']);assert.equal(T.rev,8);
  assert.deepEqual(seen,[['me',0,'GET'],['state',0,'GET'],['state',5000,'GET']]);
  assert.equal(savesDue,1);
""")
