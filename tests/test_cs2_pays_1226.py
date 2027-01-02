"""Run the shipped CS2 board, open card, tray and generated slip renderers offline."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest


PROBE = r"""
const fs=require('node:fs'), assert=require('node:assert/strict');
const data=JSON.parse(fs.readFileSync(0,'utf8'));
const load=name=>fs.readFileSync('web/'+name+'.js','utf8').replace(/\r\n/g,'\n');
const up=load('upgrade'),hub=load('upgrade-hub');
function block(src,start,end){
  const i=src.indexOf(start),j=src.indexOf(end,i);
  assert(i>=0&&j>i,start);return src.slice(i,j+end.length);
}
const fn=(src,n)=>block(src,'  function '+n+'(','\n  }\n');
const real=[
  block(up,'  const sizesOn = ',';\n'),
  block(hub,'  const SZ={','\n'),
  block(hub,'  const spareOf=r=>','\n'),
  ...['esc','cap','isNum','offerKey','chanceOf','shownBasis','printedChanceOf','legId','lineKind','lineKindHtml'].map(n=>block(up,'  const '+n+' = ',';\n')),
  ...['cs2Pays','makeLeg','layerShown','legWithheld','legLabel','legPrinted','draftInfo','legHtml','batchStatus'].map(n=>fn(up,n)),
  // Include the entire arrow body. genRec and batchReads contain indented statements.
  ...['genRec','cardPrice','priceRow','legPay','batchReads'].map(n=>{
    const start=hub.indexOf('  const '+n+'=');
    assert(start>=0,n);
    return hub.slice(start).match(/^[\s\S]*?;\n(?=  [^\s}])/)[0];
  }),
  block(hub,'  const isExchange = ',';\n'),
  ...['contractLife','retiredContract'].map(n=>block(hub,'  const '+n+'=',';\n')),
  ...['displayStake','contractEnd','expiredOffer','visibleSiblings','quoteSide','bookPriceSummary','cardBooks','tennisBase','decisionHtml','readRow','legRead1209','paintBatch','slipAnswer'].map(n=>fn(hub,n))
].join('\n');
eval('('+check.toString().replace('function check(){',()=> 'function check(){\n'+real+'\n')+')()');
function check(){
  const SKEW=0,CURRENT_MS=600000,now=Date.parse(data.at),serverNow=()=>now,freshCheck=()=>null;
  const R={boards:{},me:{features:{}}},T={legs:[]}, H={batchCheck:{},batchMsg:{},detailState:'ready',research:{}};
  const C={cs2Pays,offerKey,legWithheld,batchStatus,printedChanceOf,siblings:r=>[r],started:()=>false,onSlip:()=>false,
    oneSided:()=>false,chanceNote:()=>'',PLATFORMS:{underdog:{label:'Underdog'}}};
  const exchanges=new Map();
  const SPORTS={cs2:'CS2'}, FACE_LG={}, HUB={noteDeadline:t=>assert(t>now)}, X_ICON='', BOOK_SHORT={},PICKEM=['underdog'];
  const ageCut=null,compareCell=()=>'<button class="h-compare"><b>1 app</b></button>',bestOf=()=>null,
        nfSide=r=>r.scout.side,age=()=>'',emOf=x=>x.length*.5;
  const window={},document={documentElement:{dataset:{uiV3:'1'}}},box={dataset:{},innerHTML:'',addEventListener(){}},$=()=>box;
  const num=isNum,sideWord=cap,pct=String,verdictText=(r,sd)=>cap(sd),when=()=>'',layerLeg=()=>true,boardGen=()=>true;
  const legNotes=()=>[],launched=()=>false,legFace=()=>'',safeBookLink=()=>false,U9A=()=>true,offFact=()=>false,bumpHtml=()=>'',qol=()=>false;
  const myBooks=x=>x,unavailableReason=()=>'',pairedForm=()=>null,historyProjection=()=>'',gradeChip=()=>'',notOffered=()=>false,
    key=r=>r.offer.offer_id,kindOf=()=>'',estimateBand=()=>false,belowChip=()=>'',P=()=>false,bookOnly=()=>false,BM=()=>false,rotationHtml=()=>'';
  const typeLabel=()=>'',batchWhy=()=>'',statsText=()=>'',exposureHtml=()=>'',teamNotice=()=>'',bmPairsHtml=()=>'',paintGenCounts=()=>{},
    eligibilityHtml=()=>'',BATCH_STATE={},setTimeout=()=>0;
  let verified=0,blocked=0,ordinary=0;
  for(const base of data.rows) for(const sd of ['over','under']){
    const r=structuredClone(base),o=r.offer,k=offerKey(o.platform,o.offer_id), other=sd==='over'?'under':'over';
    const b=R.boards.cs2={at:now,feeds:{underdog:{state:'ok'}},recs:new Map([[k,r]])};
    H.histSide=sd;
    const l=makeLeg(r,sd),tray=()=>legHtml(l,'running',null,1);
    const card=()=>decisionHtml(r),phone=()=>cardBooks(r),desktop=()=>bookPriceSummary(r);
    // Invalid or expired CS2 terms must not become unlabeled decimal odds
    // in the phone footer after the guarded multiplier formatter declined.
    const noPhonePrice=x=>{if(!cs2Pays(x,x.scout.side)){const html=cardBooks(x);assert(!html.includes('<em>'),html);}};
    const m=o[sd].payout, expected='Pays '+Number(m).toFixed(2)+'x';
    if(!m||m===1){
      assert(![card(),tray(),phone(),desktop()].join('').includes('Pays '));noPhonePrice(r);ordinary++;continue;
    }
    assert(card().includes(expected));assert(tray().includes(expected));
    assert(!card().includes('Pays '+o[other].payout.toFixed(2)+'x'));
    const cur={row_id:l.row_id,line:l.line,rev:l.rev,read_rev:l.read_rev};
    T.check={legs:{[l.id]:{ok:true,current:cur}}};
    const checked=()=>legHtml(l,'fresh',null,1);
    assert(checked().includes(expected));
    for(const field of Object.keys(cur)){
      T.check.legs[l.id].current={...cur,[field]:'wrong'};assert(!checked().includes('Pays '));
    }
    T.check.legs[l.id]={ok:false,problems:[],current:cur};assert(!checked().includes('Pays '));
    // Both automatic expiry and explicit Retry enter running. Retry also clears T.check.
    T.checkSig='checked';assert(!tray().includes('Pays '));
    T.check=null;assert(!tray().includes('Pays '));
    T.check={legs:{}};assert(!checked().includes('Pays '));
    T.check.legs[l.id]={ok:true,current:{...cur,rev:'changed'}};assert(!checked().includes('Pays '));
    T.check.legs[l.id]={ok:true,current:cur};assert(checked().includes(expected));
    T.check=null;T.checkSig='';
    H.detailReload='changed';assert(!card().includes('Pays '));H.detailReload=null;
    H.detailState='error';assert(!card().includes('Pays '));H.detailState='ready';assert(card().includes(expected));
    assert(!cs2Pays(r,other,l));assert(!cs2Pays(r,sd,{...l,side:other}));
    assert(!legHtml(l,'down',null,1).includes('Pays '));
    // Exercise both possible model sides in the generated renderer, without sending a pick.
    r.scout.side=sd;
    const gen={...makeLeg(r,sd),gen:{line_type:'standard'}};
    H.batch={built_at:new Date(now).toISOString(),slips:[{legs:[gen],platform:'underdog'}]};
    const generated=()=>{paintBatch();return box.innerHTML;};
    assert(phone().includes(expected));assert(desktop().includes(expected));assert(generated().includes(expected));
    // The same pick may recur. A later slip must not overwrite the first slip's retry.
    H.batch.slips.push(structuredClone(H.batch.slips[0]));
    H.batchCheck={0:{legs:{[gen.id]:{state:'retry'}}}};
    const [first,second]=generated().split('</article>');
    assert(!first.includes('Pays '));assert(second.includes(expected));
    H.batch.slips.pop();H.batchCheck={};
    // A clean one-sided feed may still quote a non-standard active price.
    const paused=structuredClone(r);
    paused.offer[other]={offered:false,price:null,payout:null};
    if(paused.payout?.multiplier)delete paused.payout.multiplier[other];
    paused.offer.revision+='-paused';
    b.recs.set(k,paused);
    assert.strictEqual(cs2Pays(paused,sd),expected);
    assert.strictEqual(cs2Pays(paused,other),'');
    assert(!tray().includes('Pays ')&&!generated().includes('Pays '));
    assert(cs2Pays(paused,sd,makeLeg(paused,sd))===expected);
    paused.offer[other].price=1.9;
    assert.strictEqual(cs2Pays(paused,sd),'');
    b.recs.set(k,r);
    for(const state of ['moved','withdrawn','side','refused','retry']){
      H.batchCheck={0:{legs:{[gen.id]:{state}}}};
      assert(!generated().includes('Pays '));
      slipAnswer(0,{check:{transport:true}});assert(!generated().includes('Pays '));
    }
    H.batchCheck={0:{legs:{[gen.id]:{state:'unchanged'}}}};assert(generated().includes(expected));H.batchCheck={};
    for(const mutate of [
      x=>x.offer.revision+='moved',x=>x.offer.line++,x=>x.offer.offer_id+='moved',x=>x.scout.read_rev+='moved',
      x=>x.event.id+='changed',x=>x.market.period+='changed',x=>x.market.stat+='changed',x=>x.player.key+='changed',
      x=>x.offer[sd].offered=false,x=>x.offer[sd].payout=0,x=>x.offer[sd].payout=null,x=>x.offer[other].offered=false,
      x=>x.offer[other].status='suspended',x=>x.offer[other].line=0,x=>x.offer[other].revision='wrong',
      x=>x.offer[sd].payout=.77,x=>x.offer[sd].locked=true,x=>x.offer[other].suspended=true,
      x=>x.offer.status='suspended',x=>x.inventory_until=now/1000,x=>x.offer.closed=true,x=>x.offer.promotional=true,
      x=>x.offer.suspended=true,x=>x.event.status='started',x=>x.state.kind='held',x=>x.scout.chance_withheld=true,
      x=>x.offer.seen_at=new Date(now-900000).toISOString(),x=>x.offer.seen_at=new Date(now+1000).toISOString(),
      x=>x.offer.expires_at='invalid',x=>x.event.lock_utc=new Date(now).toISOString()
    ]){
      const row=structuredClone(r);mutate(row);b.recs.set(k,row);
      assert(!tray().includes('Pays ')&&!generated().includes('Pays '),String(mutate));noPhonePrice(row);blocked++;
    }
    b.recs.set(k,r);
    for(const state of [{refreshFailed:true},{error:true},{early:true},{at:now-240000},{feeds:{underdog:{state:'stale'}}},{recs:new Map()}]){
      R.boards.cs2={...b,...state};
      assert(![tray(),card(),desktop(),phone(),generated()].join('').includes('Pays '));noPhonePrice(r);blocked++;
    }
    assert(!cs2Pays({...r,sport:'nba'},sd));
    verified++;
  }
  console.log(JSON.stringify({verified,blocked,ordinary}));
}
"""


def render(rows, at):
    if not shutil.which("node"):
        pytest.skip("Node is required for browser component checks")
    p = subprocess.run(["node", "-e", PROBE], cwd=Path(__file__).resolve().parents[1],
                       input=json.dumps({"rows": rows, "at": at}), capture_output=True, encoding="utf8", timeout=20)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_only_exact_current_cs2_pick_shows_its_own_multiplier():
    import workspace_api as ws

    data = dict(book="underdog", id="a", player="Player", team="A", opponent="B", prop="hs",
                scope="12", match_id="42", line=17.5, price_higher=1.80, price_lower=2.03,
                start="2099-01-01T04:00:00Z", seen_at=4070908800)
    rows = [ws.record_of(dict(data, higher=h, lower=l)) for h, l in [(.91, 1.05), (.90, 1.07), (1., 1.)]]
    for r in rows:
        r["scout"].update(side="over", grade="B", units=.5, p_over=.51, p_under=.49)
        r["payout"] = {"multiplier": {s: r["offer"][s]["payout"] for s in ("over", "under")}}
    assert render(rows, "2099-01-01T00:00:00Z") == {"verified": 4, "blocked": 144, "ordinary": 2}
