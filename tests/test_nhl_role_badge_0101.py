"""Only a verified same-event offer can make an NHL F badge more specific."""
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not shutil.which("node"), reason="JavaScript runtime unavailable")
def test_nhl_position_badge_identity_clock_and_scope():
    result = subprocess.run(["node", "-"], input=r"""
const strict = require('node:assert/strict');
const js = name => require('node:fs').readFileSync('web/'+name+'.js','utf8');
const code = js('upgrade');
const R={boards:{}}, window={}, offerKey = (book,id)=>book+'|'+id;
const t = Date.parse('2027-01-01T10:00:00Z'), SKEW=0, serverNow=()=>now;
let now=t, timer=Infinity, scans=0;
const HUB={noteDeadline(d){timer=Math.min(timer,d)}};
eval(code.slice(code.indexOf('  const positionBoards ='),code.indexOf('  const startWord =')));
const pos=globalThis.scoutCardPosition, time=ms=>new Date(t+ms).toISOString();
const copy=a=>JSON.parse(JSON.stringify(a));
function row(book, id, role){
  return {sport:'nhl', state:{kind:'ok'},
    player:{id:'nhl:nhl:1234567', key:'nhl:nhl:1234567', name:'Example', team:'A', opponent:'B', role},
    event:{id:'nhl:nhl:2026000001',id_kind:'canonical',competition:'NHL',teams:['A','B'],
      start_utc:time(1000000),lock_utc:time(950000),status:'scheduled'},
    offer:{platform:book,offer_id:id,revision_kind:'exact',revision:'b'.repeat(64),over:{offered:true},
      seen_at:time(-30000),expires_at:time(270000)}};
}
const forward=row('prizepicks','a','F'), winger=row('underdog','b','RW');
function accept(...rows){
  const recs=new Map(rows.map(r=>[offerKey(r.offer.platform,r.offer.offer_id),r]));
  recs.values=()=>{scans++;return Map.prototype.values.call(recs)};
  R.boards.nhl={recs,feeds:{prizepicks:{state:'ok'},underdog:{state:'ok'},other:{state:'ok'}},at:t};
  scans=0; now=t; timer=Infinity;
  return R.boards.nhl;
}
for (const label of ['C','LW','RW']) {
  const target=copy(winger);target.player.role=label;target.offer.expires_at=time(50000);
  for (const group of [[forward,target],[target,forward]]) {
    const before=JSON.stringify(group);
    accept(...group);
    strict.equal(pos(target),label);
    strict.equal(pos(copy(forward)),label);
    for(let i=0;i<20;i++) strict.equal(pos(forward),label);
    strict.equal(timer,t+50000);strict.equal(scans,1);
    strict.equal(JSON.stringify(group),before);
    now=timer;strict.equal(pos(forward),'F');
  }
}
accept(forward);strict.equal(pos(forward),'F');
for (const edit of [
    r=>r.player.id=r.player.key='nhl:nhl:1234568',r=>r.player.key='wrong',
    r=>r.event.id='nhl:nhl:2026000002',r=>r.event.id_kind='source',r=>r.event.start_utc=time(999999),
    r=>r.event.status='cancelled',r=>r.event.teams.pop(),
    r=>r.event.started=true,r=>r.event.lock_utc=time(0),r=>r.player.team='B',
    r=>r.player.opponent='C',r=>r.offer.platform='prizepicks',r=>r.state.kind='held',
    r=>r.offer.withdrawn=true,r=>r.offer.over.offered=false,r=>r.sport='nba',r=>r.extra=true,
    r=>r.offer.revision_kind='inferred',r=>r.offer.revision='',r=>r.offer.expires_at=null,
    r=>r.offer.seen_at='n/a',r=>r.offer.expires_at=time(0),r=>r.exchange_only=true
]) {
  const candidate=copy(winger);edit(candidate);accept(forward,candidate);
  strict.equal(pos(forward),'F',String(edit));
}
for (const label of ['D','G','C','LW','unknown']){
  const third=row('other','c',label);third.offer.expires_at=time(2500);
  accept(forward,winger,third);
  strict.equal(pos(forward),'F');strict.equal(pos(third),label);
  now+=2500;strict.equal(pos(forward),'RW');
}
const late=copy(winger);late.offer.seen_at=time(10);
accept(late,forward);strict.equal(pos(forward),'F');
now+=10;strict.equal(pos(forward),'RW');
now=t+240000;strict.equal(pos(forward),'F');
const clone=copy(forward);clone.offer.revision='c'.repeat(64);
accept(forward,winger);strict.equal(pos(clone),'F');
for (const flag of ['early','refreshFailed','error']) {
  const b=accept(forward,winger);b[flag]=true;strict.equal(pos(forward),'F');
}
accept(forward,winger).feeds.underdog.state='stale';strict.equal(pos(forward),'F');
for(const sport of ['nba','nfl','soccer','cs2','tennis']) strict.equal(pos({...forward,sport}),'F');
accept(forward,winger);strict.equal(pos(forward),'RW');
delete R.boards.nhl;strict.equal(pos(forward),'F');
""", cwd=ROOT, text=True, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr
