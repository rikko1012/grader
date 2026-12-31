"""Use the real member display functions, without altering model inputs."""
from pathlib import Path
import shutil
import subprocess

import pytest


PROBE = r"""
const fs = require('node:fs'), assert = require('node:assert/strict');
const src = f => fs.readFileSync('web/'+f+'.js','utf8').replace(/\r\n/g,'\n');
const upgrade = src('upgrade'), hub = src('upgrade-hub'), sheets = src('v3/sheets-tool');
const compare = src('v3/compare-tool'), player = src('v3/player-tool');
function cut(txt, start, stop) {
  const i=txt.indexOf(start), j=txt.indexOf(stop,i+1);
  assert(i>=0&&j>i,start); return txt.slice(i,j);
}
const esc=String, pct=String, num=Number.isFinite, isNum=Number.isFinite, cap=String;
const printedChanceOf=()=>.5, chanceNote=()=>'', verdictText=()=>'', displayStake=s=>s;
const HUB=null, PX=()=>({modelWord:String}), C={};
const from=upgrade.includes('  function forecastRange(')?'  function forecastRange(':'  function forecastHtml(';
const forecast=eval(cut(upgrade,from,'  function sidesHtml(')+'\n({forecastHtml, get:typeof forecastRange==="function"?forecastRange:null})');
C.forecastRange=forecast.get;
const html=eval(cut(hub,'  const factText =','  function drawChart(')+'\nstatsHtml');
const cards=eval(src('upgrade-cards').replace(/^export /gm,'').replace(/^if \(typeof window.*$/m,'')+'\npanels')({...C,esc,pct,when:String});
const window={GraderBoard:{...C,look:()=>({kind:'',stake:null})}};
const line=x=>String(Math.round(x*10)/10), nn=Number.isFinite, plain=r=>!r.oneSided;
const S={isBook:()=>true}, R={confidence:r=>r.scout.iv, GAP_PTS:0};
let own=null, sibling=null;
const recOf=()=>own, peer=()=>sibling;
const boardFn=eval(cut(sheets,sheets.includes('  function toolRange(')?'  function toolRange(':'  function board(lg,','  const wait =')+'\nboard');
const col=eval(cut(compare,"['Projection',","['Last 10',").trim().slice(0,-1))[1];
const renderBlock=eval(cut(player,'    function block(r,','    function why(')+'\nblock');
const same=()=>({po:.5,pu:.5}),K={plain,pick:()=>'',canCompare:()=>false};
const m={stat:'yards',stat_label:'yards'}, L={STAT:{}}, book=String, ago=String, why=()=>'';
const make=(sc)=>({sport:'nfl',player:{id:'p'},event:{id:'e'},market:m,offer:{line:5,offer_id:'q'},scout:sc});
function tool(sc,{raw=[4,8],mu=6,other=false}={}) {
  const b=make(sc);
  own=other?null:b; sibling=other?b:null;
  const r={player:'QB',pid:'p',event:'e',stat:'yards',book:'fanduel',line:5,variant:'standard',m,offered:[true,true],mult:[1,1],scout:{iv:raw,mu}};
  const result=boardFn('nfl',r,true);
  assert.deepEqual(result.scout.iv,sc.range80||raw,'raw confidence inputs');
  assert.equal(result.scout.mu,sc.projection);
  return [col(r),renderBlock(r)].map(t=>t.includes('Usually '));
}
function all(range80,more={},shown=true,opts={}) {
  const sc={side:'over',p_over:.5,p_under:.5,projection:6,range80,...more};
  const r=make(sc), before=JSON.stringify(r);
  const doc={record:r,sports_card:{forecast:{interval:range80,mean:6,inputs:[]}}};
  const out=[forecast.forecastHtml(r,'over'),html(r,doc,[]),cards.factors(r,doc)];
  assert.deepEqual(out.map(s=>s.includes('80% range')),Array(3).fill(shown),JSON.stringify(sc));
  assert.deepEqual(tool(sc,opts),[shown,shown],JSON.stringify(sc));
  assert.equal(JSON.stringify(r),before);
}
const mode=process.argv[1];
if(mode==='collapsed') {
  all([174.74,174.74],{},false);
  for (const bad of [[7,4],[],[1],[3,4,8],[3,'4'],[null,3],['2','8'],{},[2,Infinity],[NaN,8]])all(bad,{},false);
  assert.deepEqual(tool({range80:[3.91,3.92],projection:6}),[false,false]);
}
if(mode==='separate') {
  for (const ap of ['books','model+books','form','share','payout','usual','source_hold'])all([2,9],{ap},false);
  all([2,9],{ap:'model',source_hold:'chance_withheld'},false);
  assert.deepEqual(tool({projection:7,range80:[2,9],ap:'model'}),[false,false]);
}
if(mode==='fallback') {
  for (const ap of ['books','model+books',undefined])assert.deepEqual(tool({ap,projection:6,range80:null}),[false,false]);
  assert.deepEqual(tool({projection:6,range80:[2,9]},{other:true}),[false,false]);
  const base=make({projection:6,range80:[2,8]});
  const doc={record:base,sports_card:{forecast:{mean:6,inputs:[]}}};
  assert(!cards.factors(base,doc).includes('80% range'),'no borrowed detail interval');
  doc.sports_card.forecast.interval=[2,8];
  doc.record=make({projection:6,range80:[2,9],ap:'books'});
  assert(!cards.factors(base,doc).includes('80% range'),'no borrowed source interval');
}
if(mode==='native') {
  all([2,9]); all([-3,9]); all([0,9],{chance_withheld:true});
  all([2,9],{ap:'model'}); all([2,9],{ap:'model'},true,{mu:6.0049});
  all([2,9],{hold:{code:'std_line'}});
}
"""


@pytest.mark.parametrize("mode", ["collapsed", "separate", "fallback", "native"])
def test_member_range(mode):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node required for JS rendering")
    result = subprocess.run([node, "-e", PROBE, mode], cwd=Path(__file__).resolve().parents[1],
                            capture_output=True, text=True, encoding="utf8", timeout=10)
    assert result.returncode == 0, result.stderr
