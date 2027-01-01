"""Exercise the CS2 quick filters against the actual hub and research functions in Node."""
from pathlib import Path
import json
import shutil
import subprocess

import pytest


PROBE = r"""
const fs=require('node:fs'),assert=require('node:assert/strict');
const load=f=>fs.readFileSync('web/'+f+'.js','utf8').replace(/\r\n/g,'\n');
const rows=JSON.parse(fs.readFileSync(0,'utf8')), hub=load('upgrade-hub'),rx=load('v3/research');
function part(s,a,b){const i=s.indexOf(a),j=s.indexOf(b,i+1);assert(i>=0&&j>i,a);return s.slice(i,j);}
const shared=part(hub,'  const fold=s=>','\n')+ '\n'+part(hub,'  const SEARCH_TEXT=','  const supplemental=');
const playerAlternate=new Function(load('upgrade-lines').replace(/^export /gm,'')+'\nreturn playerAlternate;')();
const visible=new Function('H','pool','f','matches','playerAlternate','includeAlternates',
  part(hub,'    const include=includeAlternates();\n    let alternates=','    const sort=SORT_KEYS.includes')+'return list;');
const real=part(rx,' function button(action',' const text=')+part(rx,'   const marketNav=','   bar.className=')+
  part(rx,'   const boardScope=','   let quickExpiry=')+
  part(rx,'   const includeAlternates=','   function sorted(')+
  part(rx,'   let directory=', '   function marketOptions(')+part(rx,'   function selectMarket(', '   function drawBar(');
const M=require('./web/v3/research-metrics.js'),category=M.lineTypes(rows);
const R={boards:{}};
const H={sport:'cs2',stat:'all',book:'all',side:'all',q:'',view:'list'};
let page=3,list=[],updates=0,notice='',hide=[],pool=[],f={},active=false,pane='board',exps=false;
let periodBook='',quickExpiry,priceIndex,classify,currentTime,memo;
const inlineLook='apps',fetchColumns=()=>{},meta=()=>assert.fail('unexpected metric lookup');
const e=String,C={say:t=>notice=t,serverNow:Date.now},dlg={open:false},icon=()=>'',display=String,finite=Number.isFinite;
const moreLink=()=>'',moreCount=()=>0;
const document={createElement:()=>({lastElementChild:{},setAttribute(){}})};
const opts=['all','cs2|hs','cs2|kills'];
const field={options:opts.map(value=>({value})),dispatchEvent(evt){
  assert.equal(evt.type,'change');assert(evt.bubbles);H.stat=this.value;updates++;
}};
const $=name=>name==='hub-stat'?field:null, setMarkup=(node,html)=>node.html=html;
const {searchText,fold}=eval(shared+'\n({searchText,fold})');
const env={playerAlternate,boardFilter:()=>H,matches:(r,f)=>r.sport===f.sport&&(f.book==='all'||r.offer.platform===f.book)
  &&(f.stat==='all'||f.stat==='cs2|'+r.market.stat)&&(f.side==='all'||r.scout.side===f.side)
  &&searchText(r).includes(fold(f.q))};
function check(){
  H.research={matches,includeAlternates};
  const draw=(mode='board')=>{
    prepare(rows);
    list=visible(H,pool,env.boardFilter(),env.matches,playerAlternate,includeAlternates);
    const before=JSON.stringify(H);
    drawMarkets(mode);
    assert.equal(JSON.stringify(H),before);
    return marketNav.hidden?'':marketNav.html;
  };
  const count=(html,name,n)=>assert(html.includes(name+' <b>'+n+'</b>'),html);
  const all=draw();
  assert(all.indexOf('Headshots')<all.indexOf('Kills'));
  count(all,'Headshots',2);count(all,'Kills',3);
  assert.equal(H.alternateCount,2);assert(list.every(r=>!playerAlternate(r)));
  assert.equal(updates,0);assert.equal(page,3);
  for(const [stat,label] of [['hs','Headshots'],['kills','Kills']]){
    const n=list.filter(r=>r.market.stat===stat).length;
    count(all,label,n);
    selectMarket('cs2|'+stat);
    assert.equal(page,0);
    const html=draw('form');
    assert.equal(list.length,n);
    assert(html.split('<button').some(btn=>btn.includes('data-rid="cs2|'+stat+'"')&&btn.includes('aria-pressed="true"')));
    selectMarket('cs2|'+stat);assert.equal(H.stat,'all');draw();
  }
  const found=list.filter(r=>r.market.stat==='hs').length;
  for(const q of ['HS','headshots','Head Shots',' head   SHOTS ']){
    H.q=q;draw();assert.equal(list.length,found);assert(list.every(r=>r.market.stat==='hs'));
  }
  assert(!searchText({sport:'nba',player:{name:'A'},market:{stat:'hs',stat_label:'Other'},event:{}}).includes('hs'));
  H.q='';H.stat='cs2|hs';
  for(const show of [false,true,false,true]){
    if(show!==includeAlternates())toggleAlternates();
    const html=draw();
    count(html,'Headshots',show?3:2);count(html,'Kills',show?4:3);
    assert.equal(list.length,show?3:2);
    assert(html.split('<button').some(btn=>btn.includes('include-alts')&&btn.includes('aria-pressed="'+show+'"')));
    selectMarket('cs2|kills');draw('form');
    assert.equal(list.length,show?4:3);assert.equal(list.filter(playerAlternate).length,show?1:0);
    selectMarket('cs2|hs');
  }
  H.side='over';H.book='underdog';
  const selected=draw(),n=rows.filter(r=>r.sport==='cs2'&&r.offer.platform==='underdog'&&r.scout.side==='over'&&r.market.stat==='kills'&&!playerAlternate(r)).length;
  assert.equal(n,2);assert(!includeAlternates());
  count(selected,'Kills',n);selectMarket('cs2|kills');draw();
  assert.equal(list.length,n);assert.equal(H.side,'over');assert.equal(H.book,'underdog');
  selectMarket('all');H.book='all';H.side='all';hide.push('underdog');assert(!draw().includes('Kills'));hide=[];
  H.stat='cs2|hs';H.q='no matching name';const empty=draw();
  assert(!empty.includes('Headshots')&&empty.includes('data-rid="all"'));selectMarket('all');
  assert.equal(H.q,'no matching name');H.q='';draw();
  field.options=field.options.filter(o=>o.value!=='cs2|hs');selectMarket('cs2|hs');assert(notice);assert.equal(H.stat,'all');
  for(const mode of ['games','community','players','signals','gaps','defense'])assert.equal(draw(mode),'');
  H.shown=[rows[0]];R.boards.nba={early:true};assert(draw().includes('cs2|'));R.boards={cs2:{early:true}};const loading=draw();
  assert(loading.includes('rx-market-wait')&&!loading.includes('cs2|'));H.shown=null;R.boards={};assert(draw());
  for(const s of ['all','nba','lol','nfl']){H.sport=s;assert.equal(draw(),'');selectMarket('cs2|kills');assert.equal(H.stat,'all');}
}
eval(real+'\n('+check.toString()+')()');
"""


def exercise(rows):
    if not shutil.which("node"):
        pytest.skip("Node required for JS component checks")
    proc = subprocess.run(["node", "-e", PROBE], cwd=Path(__file__).resolve().parents[1],
                          input=json.dumps(rows), encoding="utf8", capture_output=True, timeout=15)
    assert proc.returncode == 0, proc.stderr


def test_cs2_shortcuts_keep_other_filters_and_ignore_incomplete_boards():
    def line(stat, side="over", player="A", app="underdog", kind="standard"):
        return dict(sport="cs2", player={"name": player}, event={"label": "A vs B"},
                    offer={"platform": app}, scout={"side": side},
                    market={"stat": stat, "stat_label": "Headshots" if stat == "hs" else "Kills", "line_type": kind})
    exercise([line("kills"), line("kills", "under", "B"), line("kills", "over", "C"),
              line("hs"), line("hs", "under", "B", "prizepicks"),
              line("kills", kind="alternate"), line("hs", "under", "B", "prizepicks", "demon")])
