"""Visit summaries use only the board and already loaded, pending picks."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from tests.test_research_prices_1220 import NOW, offer


ROOT = Path(__file__).resolve().parents[1]


def probe(js):
    if not shutil.which("node"):
        pytest.skip("Node is unavailable")
    code = """
    const data=JSON.parse(require('fs').readFileSync(0,'utf8'));
    const p=require('./web/v3/research-updates.js');
    globalThis.ScoutMetrics=require('./web/v3/research-metrics.js');
    const row=data.row, now=data.now*1000;
    const board={at:Date.now(),feeds:{prizepicks:{state:'ok'}},recs:new Map()};
    const env={allowed:()=>['nba'],R:{boards:{nba:board}},C:{T:{}},H:{watch:[]}};
    const make=(name,grade='B',line=5,at=now)=>{
      const r=JSON.parse(JSON.stringify(row));
      r.player={key:name,name:name+' Demo',team:'Example Team'};
      r.event.label='Fixture event';
      Object.assign(r.market,{stat_label:'Points',period_label:'Full game'});
      Object.assign(r.offer,{offer_id:name+'-offer',line,seen_at:new Date(at).toISOString()});
      r.scout.grade=grade;
      return r;
    };
    async function scan(rows,prior={},time=now){
      board.recs=new Map(rows.map((r,i)=>[i,r]));
      return p.scan(env,prior,time);
    }
    (async()=>{""" + js + """
    })().then(x=>process.stdout.write(JSON.stringify(x))).catch(err=>{console.error(err);process.exitCode=1});
    """
    data = json.dumps({"row": offer(), "now": NOW})
    run = subprocess.run(["node", "-e", code], cwd=ROOT, input=data, capture_output=True, text=True,
                         encoding="utf-8", timeout=20)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def test_healthy_visit_new_a_watch_and_pending_move_keep_only_public_values():
    data = probe("""
    const previous=await scan([make('a'),make('b'),make('c'),make('same','A-')]);
    env.H.watch=['nba|watched'];
    env.C.T={mineState:'ok',mine:{receipts:[{id:'DoNotStoreReceipt',status:'pending',line:12345,
      player:'c Demo',team:'Example Team',sport:'nba',matchup:'Fixture event',platform:'prizepicks',
      stat_label:'Points',period_label:'Full game',start_utc:row.event.start_utc}]}};
    const moved=make('c','B',7);moved.offer.offer_id='replacement';moved.offer.revision='new';
    const future=await scan([make('a','A-'),make('b','C'),moved,make('same','A-'),
      make('watched'),make('new','A'),make('unrelated')],previous.cuts,now+60000);
    return {items:future.changes.map(x=>[x.r.player.key,x.tags,x.before?.line]),snapshot:JSON.stringify(future.cuts),
        noPrior:previous.changes.length};
    """)
    assert data["noPrior"] == 0
    assert dict((r[0], r[1]) for r in data["items"]) == {
        "c": ["Tracked line moved"], "a": ["New A-"], "b": ["Grade change"],
        "new": ["New A"], "watched": ["Watchlist post"]}
    assert data["items"][0][0] == "c" and data["items"][0][2] == 5
    assert all(x not in data["snapshot"] for x in ("DoNotStoreReceipt", "Demo", "Fixture event", "Example Team", "replacement"))


def test_no_guessing_across_keys_incomplete_cuts_or_ambiguous_alternates():
    data = probe("""
    env.H.watch=['nba|one'];
    const before=(await scan([make('one')])).cuts;
    const absent=[];
    for(const [part,key,value] of [['event','id','next-game'],['player','key','other-person'],
        ['market','period','half'],['market','stat','rebounds'],['market','line_type','demon'],
        ['offer','platform','underdog']]){
      const r=make('one','C',6);r[part][key]=value;
      const result=await scan([r],before,now+500);
      absent.push(...result.changes.flatMap(q=>q.tags.filter(tag=>tag!=='Watchlist post')));
    }
    const a=make('one','A',6), b=make('one','A',9);
    absent.push(...(await scan([a,b],before)).changes);
    const duplicate=(await scan([a,b])).cuts;
    absent.push(...(await scan([b],duplicate)).changes);
    const held=make('one');held.scout.hold=true;
    const prev=(await scan([held,make('two')])).cuts;
    absent.push(...(await scan([a],prev)).changes);
    board.omitted={prizepicks:40};
    absent.push(...(await scan([make('other','A')],before)).changes);
    const partial=(await scan([make('other')])).cuts;board.omitted=null;
    absent.push(...(await scan([a],partial)).changes);
    return absent;
    """)
    assert data == []


def test_started_hidden_stale_blocked_or_withheld_records_do_not_return():
    data = probe("""
    const old=(await scan([make('one')])).cuts;
    const stack=[];
    for(const mutate of [r=>r.scout.hold=true,r=>r.scout.letter_held=true,r=>r.scout.chance_withheld=true,
      r=>r.event.started=true,r=>r.event.status='cancelled',r=>r.offer.over.offered=false,
      r=>r.offer.seen_at=new Date(now-1800001).toISOString(),r=>r.event.lock_utc=new Date(now).toISOString(),
      r=>r.scout.offer_fact={actionable:false},r=>r.scout.offer_fact={actionable:true,valid_until:now/1000-1},
      r=>r.state.kind='held',r=>r.view_only=true,r=>r.inventory_only=true]){
      const test=make('one','A');mutate(test);
      const result=await scan([test],old);
      stack.push(result.changes.length+Object.keys(result.cuts).length);
    }
    for(const field of ['refreshFailed','retry','invalid','error']){
      board[field]=true;stack.push((await scan([make('one','A')],old)).changes.length);
      board[field]=false;
    }
    env.H.research={apps:()=>({hide:['prizepicks']})};
    stack.push((await scan([make('one','A')],old)).changes.length);
    env.H.research=null;env.unavailableReason=()=> 'unavailable';
    stack.push((await scan([make('one','A')],old)).changes.length);
    env.unavailableReason=()=>null;board.feeds.prizepicks.state='stale';
    stack.push((await scan([make('one','A')],old)).changes.length);
    return stack;
    """)
    assert not any(data)


def test_large_slate_bounded_and_no_repeated_announcements():
    data = probe("""
    const all=Array.from({length:4200},(_,i)=>make('long-player-key-'+i,i%2?'A':'B'));
    const saved=(await scan(all)).cuts;
    const result=await scan([...all].reverse(),saved,now+8000);
    return {size:JSON.stringify(saved).length,n:saved.nba.rows.length,count:result.changes.length};
    """)
    assert data["size"] < 9000 and data["n"] <= 128 and data["count"] == 0


def test_unloaded_or_closed_picks_never_label_a_line_as_tracked():
    data = probe("""
    const before=(await scan([make('one')])).cuts;
    const receipt={status:'pending',player:'one Demo',team:'Example Team',sport:'nba',
      matchup:'Fixture event',platform:'prizepicks',stat_label:'Points',period_label:'Full game',start_utc:row.event.start_utc};
    const found=[];
    for(const change of [{status:'hit'},{team:'Other'},{platform:'underdog'},{period_label:'Quarter'},
      {start_utc:new Date(now+10000).toISOString()},{player:'Other'},{sport:'nfl'},{stat_label:'Assists'}]){
      env.C.T={mineState:'ok',mine:{receipts:[{...receipt,...change}]}};
      found.push(...(await scan([make('one','B',9)],before)).changes);
    }
    env.C.T={mineState:'stale',mine:{receipts:[receipt]}};
    found.push(...(await scan([make('one','B',9)],before)).changes);
    return found;
    """)
    assert data == []
