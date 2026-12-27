"""live5-1227: how an open page takes a step (web/upgrade.js loadBoard). The page's own code runs against steps the journal made: a step goes
through the same commit as a whole board, never marks a board as failed, never brings back what the page's clock took away, and with the
switch off nothing of it happens."""
import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_live_lines_1223 import HEAD, dump, lines, put, row, ver  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")
UP = (ROOT / "web" / "upgrade.js").read_text(encoding="utf-8")


def cut(src, a, b):
    i = src.index(a)
    return src[i:src.index(b, i)]


SETUP = """
const assert=require('node:assert/strict'),fs=require('fs'),J=JSON.parse(fs.readFileSync(process.argv[2]));
globalThis.ScoutLiveSteps=require(process.argv[3]);
let clock=1798340000000;Date.now=()=>clock;
const SESSION={},TOKEN='',API='/api/upgrade/',P={},HUB=null,$=()=>null,isObj=v=>!!v&&typeof v==='object'&&!Array.isArray(v);
const serverNow=()=>Date.now(),noteServerTime=()=>{},firstHold=()=>null,firstValid=()=>false;
const BOARD_KEEP=45000,PLATFORMS={},own=(o,k)=>Object.prototype.hasOwnProperty.call(o,k);
const offerKey=(p,i)=>p+'|'+i,sportKey=(...a)=>a.join('|'),propKey=r=>[r.event.id,r.player.key,r.market.stat,r.market.period].join('|');
const board=()=>({at:0,busy:null,recs:new Map(),props:new Map(),keys:new Map(),feeds:{},error:false});
const R={me:{features:{live_lines:true}},lines:{},boards:{nba:board(),nhl:board()}};
const events=[],said=[];
globalThis.CustomEvent=class{constructor(type,init){this.type=type;this.detail=init&&init.detail;}};
globalThis.document={addEventListener(){},dispatchEvent(e){events.push(e.type);if(e.type==='scout-board-committed')said.push(e.detail);}};
const whole=[],asked=[];let live,board1;
const boardRead=async(path,etag)=>{whole.push([path,etag]);const v=board1;if(v instanceof Error)throw v;return etag&&etag.includes(v.v)?{same:true}:{doc:JSON.parse(v.body),etag:'W/"'+v.v+'-br"'};};
globalThis.fetch=async url=>{asked.push(url);const a=await live(url);if(a instanceof Error)throw a;
  return {ok:!a.status||a.status===200,status:a.status||200,headers:{get:k=>k==='X-Live-Age'?a.age??'0':null},json:async()=>JSON.parse(a.body)};};
"""
END = """
const V=J.v,step=(a,b)=>J.steps[a+'>'+b],sinceOf=u=>/since=([0-9a-f]+)/.exec(u)[1],at=n=>V[n].v;
const plain=b=>JSON.parse(JSON.stringify({recs:[...b.recs.values()],props:[...b.props],keys:[...b.keys.keys()],feeds:b.feeds,coverage:b.coverage}));
const fresh=(sport,body)=>{const d=JSON.parse(body),x=indexBoard(sport,d);return JSON.parse(JSON.stringify({recs:[...x.recs.values()],props:[...x.props],keys:[...x.keys.keys()],feeds:d.feeds||{},coverage:d.coverage||null}));};
const b=R.boards.nba,known=u=>({body:step(sinceOf(u),b.next)}),counts=()=>[asked.length,whole.length,said.length];
"""


def page(tmp_path, lines_, docs, script, key="nba", extra=()):
    """docs: the boards one after another; J.v = their versions and bytes, J.steps['a>b'] = what the route answers to a page on version a."""
    v, steps = [], {}
    for doc in docs:
        body = dump(doc)
        put(key, body)
        v.append({"v": ver(body), "body": body.decode()})
        for a in v[:-1]:
            raw, coding = lines_.delta(key, a["v"], "")
            assert not coding
            steps[f"{a['v']}>{ver(body)}"] = raw.decode()
    (tmp_path / "j.json").write_text(json.dumps({"v": v, "steps": steps, "extra": list(extra)}), encoding="utf-8")
    js = SETUP + next(x for x in UP.splitlines() if "class ApiError extends" in x) + "\n" + cut(UP, "  async function loadBoard(", "  async function loadHits(") + END + "(async()=>{\n" + script + "\nconsole.log('done');})().catch(e=>{console.error(e);process.exit(1);});"
    (tmp_path / "t.js").write_text(js, encoding="utf-8")
    r = subprocess.run([NODE, str(tmp_path / "t.js"), str(tmp_path / "j.json"), str(ROOT / "web" / "v3" / "live-lines.js")],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0 and r.stdout.strip().endswith("done"), r.stderr[-2500:]


def boards(n=3, rows=40):
    rng = random.Random(5)
    out = [dict(HEAD, records=[row(rng, i) for i in range(rows)])]
    for i in range(1, n):
        doc = json.loads(json.dumps(out[-1]))
        r = doc["records"]
        r[i]["offer"].update(line=r[i]["offer"]["line"] + 1, revision=f"m{i}")
        r[i + 5]["scout"].update(grade="A", units=1.5, p_over=.61)
        del r[-1]
        r.insert(3, row(rng, 500 + i))
        out.append(doc)
    return out


def test_a_step_is_committed_like_a_whole_board(lines, tmp_path):
    page(tmp_path, lines, boards(), """
  board1=V[0];await loadBoard('nba',true);
  assert.deepEqual([b.held.v,b.changed,b.etag],[at(0),null,'W/"'+at(0)+'-br"']);
  clock+=5000;live=u=>({body:step(sinceOf(u),at(2)),age:'3.0'});
  await loadBoard('nba',true,true);
  assert.deepEqual(plain(b),fresh('nba',V[2].body));
  assert.deepEqual([b.held.v,b.etag,b.at,b.error,b.refreshFailed],[at(2),'"'+at(2)+'"',clock-3000,false,false]);
  assert.ok(b.changed>0);assert.deepEqual(counts(),[1,1,2]);assert.equal(said[1].records,b.recs);
  // the version worked out here is one the ordinary route knows: a timed read of an unchanged board stays a few bytes
  clock+=60000;live=u=>({body:'{"v":1,"full":true}'});board1=V[2];await loadBoard('nba',true);
  assert.equal(whole.at(-1)[1],'"'+at(2)+'"');assert.equal(b.at,clock);assert.equal(b.held.v,at(2));
""")


def test_nothing_changed_is_as_old_as_the_servers_own_look(lines, tmp_path):
    page(tmp_path, lines, boards(1), """
  board1=V[0];await loadBoard('nba',true);const was=b.recs;
  clock+=60000;live=()=>({body:JSON.stringify({v:1,same:true,to:at(0)}),age:'41.5'});
  await loadBoard('nba',true,true);assert.equal(b.at,clock-41500);assert.equal(b.recs,was);
  clock+=1000;live=()=>({body:JSON.stringify({v:1,same:true,to:at(0)}),age:'90'});
  await loadBoard('nba',true,true);assert.equal(b.at,clock-42500,'an older look never makes the board older again');
  // the Refresh button: "nothing changed" is what the board's own route says
  await loadBoard('nba','sure');assert.deepEqual(whole.at(-1),['board?sport=nba','W/"'+at(0)+'-br"']);assert.equal(b.at,clock);
""")


def test_a_small_question_that_brings_nothing_changes_nothing(lines, tmp_path):
    page(tmp_path, lines, boards(), """
  board1=V[0];await loadBoard('nba',true);const was=JSON.stringify(plain(b)),t=b.at,n=said.length;
  let real=performance.now.bind(performance),ahead=0;performance.now=()=>real()+ahead;
  const quiet=async(a,asks=1)=>{const c=asked.length;live=()=>a;clock+=5000;await loadBoard('nba',true,true);
    assert.equal(asked.length-c,asks);assert.equal(JSON.stringify(plain(b)),was);assert.equal(b.at,t);assert.equal(b.refreshFailed,false);
    assert.equal(b.error,false);assert.equal(said.length,n);assert.equal(whole.length,1);};
  await quiet(new TypeError('Failed to fetch'));await quiet({body:'{}'},0);        // lost: asked again in a few seconds, not at once
  ahead+=20000;await quiet({status:503,body:'{}'});ahead+=60000;
  await quiet({body:'{"v":1,"full":true,"wait":true}'});ahead+=60000;
  await quiet({body:'not json'});ahead+=60000;
  await quiet({body:'{"v":1,"full":true}'});ahead+=600000;await quiet({body:'{}'},0);   // the server cannot lead this version on: the timed read brings the next one
  board1=V[1];await loadBoard('nba',true);assert.equal(b.held.v,at(1));
  live=u=>({body:step(sinceOf(u),at(2))});await loadBoard('nba',true,true);assert.equal(b.held.v,at(2));
  assert.deepEqual(plain(b),fresh('nba',V[2].body));
""")


def test_a_step_that_does_not_fit_or_leads_to_no_board_is_no_failed_read(lines, tmp_path):
    page(tmp_path, lines, boards(), """
  board1=V[0];await loadBoard('nba',true);const recs=b.recs;
  const s=JSON.parse(step(at(0),at(1)));s.steps[0].lists.records.n+=1;live=()=>({body:JSON.stringify(s)});
  await loadBoard('nba',true,true);assert.equal(b.recs,recs);assert.deepEqual([b.refreshFailed,b.error,b.retry,whole.length],[false,false,false,1]);
  board1=V[1];live=()=>{throw new Error('asked again for the same version')};await loadBoard('nba',true);assert.equal(b.held.v,at(1));
  // every row of the worked-out answer is of another sport: the board in hand stays, the timed read asks for the whole one
  const odd=globalThis.ScoutLiveSteps.apply;globalThis.ScoutLiveSteps={apply:(h,st)=>{const n=odd(h,st);n.doc={...n.doc,records:n.doc.records.map(r=>({...r,sport:'x'}))};return n;}};
  live=u=>({body:step(sinceOf(u),at(2))});const kept=b.recs;await loadBoard('nba',true,true);
  assert.equal(b.recs,kept);assert.deepEqual([b.refreshFailed,b.error,b.held.v],[false,false,at(1)]);
  board1=V[2];await loadBoard('nba',true);assert.deepEqual([b.held.v,b.refreshFailed],[at(2),false]);
""")


def test_a_press_during_a_small_question_is_a_whole_read_and_a_small_question_never_queues(lines, tmp_path):
    page(tmp_path, lines, boards(), """
  board1=V[0];await loadBoard('nba',true);
  let go;live=()=>new Promise(r=>{go=()=>r({body:JSON.stringify({v:1,same:true,to:at(0)})});});
  const small=loadBoard('nba',true,true);await 0;const press=loadBoard('nba','sure'),again=loadBoard('nba',true);
  board1=V[1];go();live=()=>({body:JSON.stringify({v:1,same:true,to:at(0)})});await Promise.all([small,press,again]);
  assert.equal(whole.length,2);assert.equal(b.held.v,at(1));assert.deepEqual(plain(b),fresh('nba',V[1].body));
  // the other way round: a whole read is under way, the small question adds nothing to it
  live=()=>({body:'{"v":1,"full":true}'});const read=loadBoard('nba',true),ask=loadBoard('nba',true,true);await Promise.all([read,ask]);
  assert.equal(whole.length,3);assert.equal(b.busy,null);
""")


def test_the_servers_wait_a_404_and_a_lost_sign_in(lines, tmp_path):
    page(tmp_path, lines, boards(), """
  board1=V[0];await loadBoard('nba',true);
  b.retryAt=clock+60000;live=()=>{throw new Error('asked inside the wait')};await loadBoard('nba',true,true);assert.equal(b.retryAt,clock+60000);b.retryAt=0;
  let go;live=()=>new Promise(r=>{go=r;});const p=loadBoard('nba',true,true);await 0;SESSION.ended={};go({body:step(at(0),at(1))});await p;
  assert.equal(b.held.v,at(0));delete SESSION.ended;
  live=()=>({status:404,body:'{}'});await loadBoard('nba',true,true);const n=asked.length;
  await loadBoard('nba',true,true);board1=V[1];await loadBoard('nba',true);assert.equal(asked.length,n);assert.equal(b.held.v,at(1));
""")


def test_what_the_pages_clock_took_away_a_step_does_not_bring_back(lines, tmp_path):
    """A row the page itself changed when its evidence ended (periodHistory) is changed again after a step, and the kept answer never is."""
    rng, end = random.Random(3), 1798340000 + 10
    one = dict(row(rng, 7, "prizepicks"), sport="nhl", history_until=end, price_ladder_only=True, key="e|p|SOG|first_period|1.5",
               history={"scope": "s", "scope_label": "S", "listed_ids": ["L1", "L2"], "l10": {"n": 4}, "recent": [1, 2], "avg": 1.5, "l5": None, "l20": None})
    one["market"]["period"], one["event"]["id"], one["scout"]["validation"] = "first_period", "e", {"kind": "live", "label": "NHL scoring log", "detail": "x"}
    other = dict(row(rng, 8, "underdog"), sport="nhl")
    first = dict(HEAD, sport="nhl", records=[one, other], coverage={"with_history": 1, "pending_history": 0})
    second = json.loads(json.dumps(first))
    second["records"][1]["offer"].update(line=99.5, revision="new")
    page(tmp_path, lines, [first, second], """
  const n=R.boards.nhl;board1=V[0];await loadBoard('nhl',true);const id='prizepicks|'+J.extra[0];
  assert.equal(n.recs.get(id).history.l10.n,4);assert.equal(n.coverage.with_history,1);
  clock+=11000;retireHistory();
  assert.equal(n.recs.get(id).history.l10,null);assert.equal(n.recs.get(id).event.id,'L1');assert.equal(n.coverage.with_history,0);
  assert.equal(n.held.doc.records[0].history.l10.n,4);assert.equal(n.held.doc.records[0].scout.validation.label,'NHL scoring log');assert.equal(n.held.doc.coverage.with_history,1);
  live=u=>({body:step(sinceOf(u),at(1))});await loadBoard('nhl',true,true);
  assert.equal([...n.recs.values()][1].offer.line,99.5);
  assert.equal(n.recs.get(id).history.l10,null);assert.equal(n.recs.get(id).event.id,'L1');assert.equal(n.coverage.with_history,0);
  assert.deepEqual(plain(n),fresh('nhl',V[1].body));assert.equal(n.held.doc.records[0].history.l10.n,4);
""", key="nhl", extra=[one["offer"]["offer_id"]])


def test_switched_off_the_page_holds_nothing_and_asks_nothing(lines, tmp_path):
    page(tmp_path, lines, boards(), """
  delete R.me.features.live_lines;live=()=>{throw new Error('asked')};board1=V[0];await loadBoard('nba',true);
  assert.equal(b.held,null);await loadBoard('nba',true,true);board1=V[1];clock+=60000;await loadBoard('nba');
  assert.deepEqual([asked.length,whole.length,b.held],[0,2,null]);assert.deepEqual(plain(b),fresh('nba',V[1].body));assert.ok(!events.includes('scout-board-live'));
""")


def test_an_error_on_the_board_is_not_healed_by_a_small_answer(lines, tmp_path):
    page(tmp_path, lines, boards(), """
  board1=V[0];await loadBoard('nba',true);board1=new ApiError(502);clock+=300000;live=()=>({body:'{"v":1,"full":true}'});
  await loadBoard('nba',true);assert.equal(b.error,true);const n=asked.length;live=u=>({body:step(sinceOf(u),at(1))});
  await loadBoard('nba',true,true);assert.equal(asked.length,n);assert.equal(b.error,true);
  board1=V[1];await loadBoard('nba',true);assert.deepEqual([b.error,b.held.v],[false,at(1)]);assert.equal(whole.at(-1)[1],null);
""")
