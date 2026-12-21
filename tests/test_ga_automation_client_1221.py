"""Execute production client helpers against stale grade-only and unoffered offers."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")


def test_live_automation_rechecks():
    script = r"""
const fs = require('node:fs'), assert = require('node:assert/strict');
const source = path => fs.readFileSync(path,'utf8').replaceAll('\r\n','\n');
const up = source('web/upgrade.js'), bell = source('web/v3/bell.js'), hubsrc = source('web/upgrade-hub.js');
function section(src,a,b) {
  const start = src.indexOf(a), end = src.indexOf(b,start+1);
  assert(start>=0 && end>start, a);
  return src.slice(start,end);
}
const R={me:{features:{ga_guards:true}},boards:{nba:{recs:new Map()}}};
const rec = {id:'a',event:{id:'evt'},scout:{grade:'A',units:1,side:'under'},offer:{over:{offered:true},under:{offered:false}}};
const manual={id:'manual',book:'underdog'}, auto={id:'auto',book:'prizepicks',sport:'nba',event_id:'evt',side:'under'};
const slip={legs:[auto],platform:'prizepicks'};
const api=async (path,body)=>body, idem=()=>1, wireLeg=l=>l, checkResult=(slip,doc)=>doc;
const started=()=>false, offerKey=()=>rec.id, T={legs:[manual],advice:{sig:'x',legs:{manual:{replacement:{sport:'nba',side:'under'}}}}};
const sig=()=>'x', loadBoard=async()=>{}, say=msg=>messages.push(msg),messages=[];
R.boards.nba.recs.set('a',rec);
const {buildable,gaBlocked,replaceLeg,recheckSlip,batchStatus}=eval('(()=>{'+
  section(up,'  const gaGuards','  function addRefusal')+
  section(up,'  const buildable =','  function legWithheld')+
  section(up,'  async function replaceLeg','  const onSlip')+
  section(up,'  async function recheckSlip','  const refusal =')+
  section(up,'  const CURRENT_MS =','  async function useGenerated')+
  'return {buildable,gaBlocked,replaceLeg,recheckSlip,batchStatus};})()');
(async()=>{
  assert.equal((await recheckSlip(slip,[auto],{})).automated,true);
  assert.deepEqual((await recheckSlip(slip,[manual,auto],{})).automated,['auto']);
  assert.equal(buildable(rec),false);
  await replaceLeg('manual');
  rec.offer.under.offered=true;
  assert.equal(buildable(rec),true);
  rec.scout.ga='ga-1';
  assert.equal(buildable(rec),false);
  await replaceLeg('manual');
  assert.equal(messages.length,2);
  assert.deepEqual(T.legs,[manual]);
  const result=batchStatus({slips:[slip]},Date.now(),[{legs:{auto:{state:'unchanged'}}}]);
  assert.equal(result.legs.auto.state,'refused');
  const H={records:[rec],ga:gaBlocked,key:r=>r.id,unavailable:()=>false,notices:[{id:'a'}],alerts:[]};
  const C={gaBlocked},paintAlerts=()=>{},key=H.key;
  eval(section(hubsrc,'  function checkAlerts()', '  /* line alerts:')+'checkAlerts()');
  assert.equal(H.notices.length,0);
  const S={items:[{go:{key:'a'}},{go:{key:'other'}}]},hub=()=>H,save=()=>{};
  R.doc={drops:[{keys:['a'],best:[{player:'Blocked',key:'a'}]}]};
  const drops=eval(section(bell,'  function collect()', '  function newsItems()')+'collect(); dropItems()');
  assert.equal(drops[0].best,'');
  assert.deepEqual(S.items,[{go:{key:'other'}}]);
})().catch(e=>{console.error(e);process.exitCode=1;});
"""
    result = subprocess.run([NODE, "-e", script], cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
