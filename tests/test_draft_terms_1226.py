"""Selected-side display against a changing board. No operator or payment requests."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

import workspace_api as ws

ROOT = Path(__file__).resolve().parents[1]
ROW = dict(book="underdog", id="example", line=12.5, higher=.91, lower=1.05,
           price_higher=1.8, price_lower=2.03, scope="12", player="Example",
           team="One", opponent="Two", prop="hs", match_id="123",
           start="2099-01-01T04:00:00Z", seen_at=4070908800)


def test_hits_bind_to_the_exact_offer_with_no_new_fields_on_rollback(monkeypatch):
    monkeypatch.setenv("SCOUT_BOARD_H2H", "0")
    monkeypatch.setattr(ws, "_history", lambda *_a, **_k: {"ser": [{"value": 13}]})
    snap = {"index": {("underdog", ROW["id"]): dict(ROW)}}

    def read():
        return json.loads(ws._hits_doc(None, snap))["rows"]["underdog|example"]

    ws.reset()
    try:
        monkeypatch.delenv("SCOUT_DRAFT_TERMS", raising=False)
        old = read()
        assert not ws.draft_terms_on() and "revision" not in old
        monkeypatch.setenv("SCOUT_DRAFT_TERMS", "1")
        r = ws.record_of(ROW)
        current = read()
        assert current == dict(old, revision=r["offer"]["revision"], event=r["event"]["id"],
                               player=r["player"]["key"], stat=r["market"]["stat"], period=r["market"]["period"])
        snap["index"][("underdog", ROW["id"])]["higher"] = .90
        assert read()["revision"] != current["revision"]
        monkeypatch.setenv("SCOUT_DRAFT_TERMS", "0")
        assert read() == old
    finally:
        ws.reset()


# Read the actual functions from all three layers. In particular, the V3 decoration
# pass must never repopulate the stake from a reused and now unrelated row ID.
PROBE = r"""
const fs=require('node:fs'), assert=require('node:assert/strict');
const load=file=>fs.readFileSync('web/'+file+'.js','utf8').replace(/\r\n/g,'\n');
const up=load('upgrade'), hub=load('upgrade-hub'), v3=load('v3/slips');
function block(src,start,end){
  const i=src.indexOf(start),j=src.indexOf(end,i);
  assert(i>=0 && j>i,start);return src.slice(i,j+end.length);
}
const fn=(name,src=up)=>block(src,'  function '+name+'(', '\n  }\n');
const one=name=>block(up,'  const '+name+' = ',';\n');
const real=[
  block(up,'  const sizesOn = ',';\n'),
  block(hub,'  const SZ={','\n'),
  block(hub,'  const spareOf=r=>','\n'),
  ...['esc','cap','isNum','offerKey','chanceOf','shownBasis','printedChanceOf','legId','wireLeg','lineKind','lineKindHtml'].map(one),
  ...['sameHits','pickMultiplier','priceText','cs2Pays','draftInfo','makeLeg','legWithheld','legPrinted','legLabel','layerShown','legHtml','batchStatus'].map(n=>fn(n)),
  block(hub,'  const legPay=l=>',';\n'),
  block(up,'  const tallies = (rec)', '\n  };\n'),
  block(hub,'  const genRec=l=>{', '\n  };\n'),
  ...['readRow','legRead1209','appOdds','teamExposure','teamNotice','paintBatch'].map(n=>fn(n,hub)), fn('legStake',v3)
].join('\n');
const data=JSON.parse(fs.readFileSync(0,'utf8'));
eval('('+check.toString().replace('function check(){',()=> 'function check(){\n'+real+'\n')+')()');
function check(){
  const SKEW=0,CURRENT_MS=600000, now=Date.parse(data.at), serverNow=()=>now, freshCheck=()=>null;
  const R={me:{features:{draft_terms:true}}, boards:{},hits:{}},T={};
  const C={offerKey,draftInfo,pickMultiplier,legWithheld,batchStatus,cs2Pays,PLATFORMS:{underdog:{label:'Underdog'}}}, PLATFORMS={}, SPORTS={cs2:'CS2'}, FACE_LG={}, HUB=null, X_ICON='';
  const H={batchCheck:{},batchMsg:{}}, box={dataset:{},innerHTML:''}, $=()=>box;
  const typeLabel=()=>'',batchWhy=()=>'',when=()=>'',statsText=()=>'',exposureHtml=()=>'',bmPairsHtml=()=>'';
  const batchReads=()=>'',paintGenCounts=()=>{},eligibilityHtml=()=>'',BATCH_STATE={},setTimeout=()=>0;
  T.legs=[];
  C.SPORTS=SPORTS;
  const num=isNum,sideWord=cap,U9A=()=>true,offFact=()=>false,bumpHtml=()=>'',hltvL10=()=>true;
  const decimalOf=(r,side)=>r.offer[side].price, pct=p=>p*100+'%', verdictText=(r,side)=>cap(side);
  const layerLeg=()=>true, boardGen=()=>true, legNotes=()=>[],launched=()=>false,legFace=()=>'',safeBookLink=()=>false;
  const window={},document={documentElement:{dataset:{uiV3:'1'}}};
  const V={stakeOf:()=>{throw Error('price from unrelated board index');}},fmtLock=()=>null;
  const legIndex=()=>{throw Error('must not read the stale V3 map');};
  const tray=l=>legHtml(l,'running',null,1);
  let verified=0, blocked=0;
  for(const sample of data.rows) for(const sd of ['over','under']){
    const r=structuredClone(sample.row),o=r.offer,k=offerKey(o.platform,o.offer_id);
    const expected=sample.terms[sd],term=expected+'× pick';
    assert.equal(o[sd].payout, expected);
    // Hypothetical model read for a component test, never submitted for checking.
    Object.assign(r.scout,{side:sd,p_over:.5,p_under:.5,units:.25,grade:'B',hold:null});
    const b=R.boards.cs2={at:now,feeds:{underdog:{state:'ok'}},recs:new Map([[k,r]])};
    const l=makeLeg(r,sd); l.gen={research:true};
    const batch={built_at:new Date(now).toISOString(),slips:[{legs:[l]}]};
    const status=()=>batchStatus(batch,now,[{legs:{[l.id]:{state:'unchanged'}}}]);
    const render=()=>legRead1209(l,legWithheld(l));
    assert(legRead1209(l,false,true).includes('Pick stake 0.25U'));
    assert(!legRead1209(l,true,true).includes('× pick'));
    assert.equal(status().state,'current'); assert.equal(l.pick_multiplier,expected);
    assert(!('pick_multiplier' in wireLeg(l)));
    assert.equal(priceText(r,sd),term); assert.equal(appOdds(r).text,term);
    // The CS2 price belongs to the checked line tag. A second, less strict
    // price under the grade would reappear after the quote was withdrawn.
    const pay='Pays '+expected.toFixed(2)+'x';
    assert.equal(legPay(l),pay);
    assert(!render().includes(term));assert(render().includes('Stake 0.25U'));
    H.batch={...batch,slips:[{...batch.slips[0],platform:l.book,payout:{multiple:11},ev:{ev:.67},
      decision:{kind:'research',units_final:0}}]};
    paintBatch();
    assert(box.innerHTML.includes('0U for this entry') && box.innerHTML.includes('Pick stake 0.25U'));
    assert.equal(box.innerHTML.split(pay).length,2);
    assert(!box.innerHTML.includes(term) && !box.innerHTML.includes('11×') && !box.innerHTML.includes('Expected return'));
    H.batchCheck[0]={legs:{[l.id]:{state:'moved',text:'Offer changed'}}};
    paintBatch();assert(!box.innerHTML.includes(pay)&&!box.innerHTML.includes(term)&&!box.innerHTML.includes('Pick stake 0.25U'));
    H.batchCheck={};
    assert(tray(l).includes('data-stake="0.25"')); assert(tray(l).includes(pay));
    assert(!tray(l).includes(o[sd].price.toFixed(2)+'×'));
    const prior={...l};delete prior.pick_multiplier;
    assert.equal(draftInfo(prior).term,term); // saved before the feature
    assert.equal(draftInfo({...l,side:sd==='under'?'over':'under'}).term,'');
    assert.equal(draftInfo({...l,pick_multiplier:77}).term,'');
    const opposite=makeLeg(r,sd==='under'?'over':'under');
    assert.equal(draftInfo(opposite).stake,null);
    assert.equal(draftInfo(opposite).term,sample.terms[opposite.side]+'× pick');
    assert(!tray(opposite).includes('data-stake='));
    assert(tray(opposite).includes('Pays '+sample.terms[opposite.side].toFixed(2)+'x'));
    const saved={line:o.line,revision:o.revision,event:r.event.id,player:r.player.key,stat:r.market.stat,period:r.market.period,l10:{over:4}};
    R.hits[k]=saved; assert.equal(tallies(r).l10.over,4);
    for(const key of ['line','revision','event','player','stat','period']){
      R.hits[k]={...saved,[key]:'wrong'};assert.equal(tallies(r).l10,null,key);
    }
    const changed=[
      x=>x.offer.revision+='2', x=>x.offer.line+=1, x=>x.offer[sd].payout=.8,
      x=>x.offer[sd].offered=false,x=>x.offer[sd].payout=null,x=>x.offer[sd].payout=0,
      x=>x.scout.side=opposite.side, x=>x.scout.read_rev='changed', x=>x.event.id='another',
      x=>x.player.key='another', x=>x.market.stat='another', x=>x.market.period='another',
      x=>x.inventory_until=now/1000,x=>x.offer.expires_at='bad time',x=>x.event.status='started',
      x=>x.state.kind='held',x=>x.scout.chance_withheld=true,
      x=>x.offer[opposite.side].offered=false, x=>x.offer[opposite.side].payout=null,
      x=>x.offer[opposite.side].status='suspended', x=>x.offer[opposite.side].line=x.offer.line+1,
      x=>x.offer.seen_at=new Date(now-900001).toISOString(), x=>x.offer.seen_at=new Date(now+1000).toISOString(),
      x=>x.offer.closed=true, x=>x.offer.promotional=true, x=>x.inventory_only=true,
      x=>x.offer[opposite.side].revision='conflict'
    ];
    for(const change of changed){
      const row=structuredClone(r);change(row);b.recs.set(k,row);
      assert.equal(legWithheld(l),true,change.toString()); assert.equal(legPrinted(l),null);
      assert.equal(render(),'');assert(!tray(l).includes('× pick'));assert(!tray(l).includes('Pays '));assert(!tray(l).includes('data-stake='));
      assert.notEqual(status().state,'current',change.toString());blocked++;
    }
    b.recs.set(k,r);
    for(const current of [{rev:'moved'},{line:l.line+1},{read_rev:'old'},{shown:{side:opposite.side}}]){
      T.check={legs:{[l.id]:{ok:true,current}}};
      const changed=legHtml(l,'fresh',null,1);
      assert(!changed.includes('data-stake=')&&!changed.includes('× pick')&&!changed.includes('Pays '), JSON.stringify(current));
    }
    T.check={legs:{[l.id]:{ok:false,current:null,problems:[]}}};
    const rejected=legHtml(l,'fresh',null,1);
    assert(!rejected.includes('data-stake=')&&!rejected.includes('× pick')&&!rejected.includes('Pays '));
    T.check=null;
    for(const field of ['refreshFailed','error','early']){
      b[field]=true;assert.equal(render(),'');assert(!tray(l).includes('data-stake='));b[field]=false;
    }
    assert.equal(draftInfo(l,now+240000).row,null);
    assert.equal(status().recheck_in,240000);
    b.recs.clear();assert.equal(render(),'');assert(!tray(l).includes(term));b.recs.set(k,r);
    R.me.features.draft_terms=false;assert.equal(draftInfo(l),null);
    assert.equal(priceText(r,sd),o[sd].price.toFixed(2));assert(!tray(l).includes('data-draft-terms'));
    R.me.features.draft_terms=true;verified++;
  }
  let removed=0;
  const stale={innerHTML:'old stake',remove:()=>removed++}, read={querySelector:()=>stale};
  const leg={dataset:{draftTerms:'1'},querySelector:q=>q==='.sb-read'?read:q.includes('leg-x')?{}:null};
  legStake(leg);assert.equal(removed,1);
  leg.dataset.stake='0.25';legStake(leg);assert.equal(stale.innerHTML,'Stake <b>0.25U</b>');
  console.log(JSON.stringify({verified,blocked}));
}
"""


def render(rows, at):
    if not shutil.which("node"):
        pytest.skip("Node required for JS checks")
    p = subprocess.run(["node", "-e", PROBE], cwd=ROOT, input=json.dumps({"rows": rows, "at": at}),
                       encoding="utf-8", capture_output=True, timeout=30)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_changed_offer_cannot_inherit_a_stake_or_side_multiplier():
    rows = [{"row": ws.record_of(dict(ROW, higher=h, lower=l)), "terms": {"over": h, "under": l}}
            for h, l in [(.91, 1.05), (.9, 1.07)]]
    assert render(rows, "2099-01-01T00:00:00Z") == {"verified": 4, "blocked": 108}

def test_research_prices_stay_paired_and_expire_with_the_app(monkeypatch, tmp_path):
    import copy
    from datetime import datetime, timezone

    import workspace_market_research as research
    from tests.test_pickem_ev import rec
    from tests.test_ui_race_guards_1221 import NODE, _node, _slice, _src

    now = 4070908800

    def utc(t):
        return datetime.fromtimestamp(now + t, timezone.utc).isoformat()

    row = rec("home", 12.5, app="underdog", stat="fantasy_score", start=utc(7200))
    row["offer"].update(seen_at=utc(-60), expires_at=utc(15))
    row["offer"]["over"].update(payout=.92, price=1.81)
    row["offer"]["under"].update(payout=1.063, price=2.02)
    row.update(inventory_only=True, inventory_until=now + 120)
    monkeypatch.setenv("SCOUT_DRAFT_TERMS", "0")
    assert research.pick_terms(row, now) is None
    monkeypatch.setenv("SCOUT_DRAFT_TERMS", "1")
    terms = [.92, 1.063]
    assert research.pick_terms(row, now) == terms
    assert research.pick_terms(row, now + 15) is None
    for fragment, changes in (
        ("offer", {"promotional": True}), ("offer", {"revision": ""}),
        ("market", {"period": None}), ("market", {"stat": None}), ("event", {"id": ""}),
        ("offer", {"seen_at": utc(1)}), ("offer", {"seen_at": utc(-1800)}),
        ("under", {"status": "suspended"}), ("under", {"offered": False}),
        ("over", {"payout": None}), ("over", {"payout": True}), ("over", {"payout": float("nan")}),
        ("over", {"line": 13.5}), ("under", {"revision": "another"}),
    ):
        changed = copy.deepcopy(row)
        target = changed["offer"] if fragment in ("over", "under") else changed
        target[fragment].update(changes)
        assert research.pick_terms(changed, now) is None, changes

    cards = {("underdog", row["offer"]["offer_id"]): (json.dumps(row),)}
    at = research._inventory("nba", cards, now, 1800)["underdog"][0]
    assert at["pick_terms"] == terms and research.wb._ts(at["offer_until"]) == now + 15
    assert {"ev", "p_market", "basis", "key", "stake"}.isdisjoint(at)
    assert research._inventory("nba", cards, now + 15, 1800) == {}
    draft = dict(sport="nba", player="Current", app="underdog", _pick_terms=terms, offer_until=utc(15))
    assert research.reference(draft, {}, {}, now, {})["pick_terms"] == terms
    assert "pick_terms" not in research.reference(draft, {}, {}, now, {}, now=now + 15)
    if not NODE:
        pytest.skip("Node unavailable for UI checks")
    source = _src("upgrade-ev.js")
    values = _node("""
const C={SPORTS:{nba:'NBA'},when:x=>x},esc=String,appName=()=> 'Underdog';
let clock=4070908800000;
const nowMs=()=>clock,S={f:{sport:'nba',lo:'',hi:'',evOnly:true}};
""" + _slice(source, "const pct =", "function play(")
        + _slice(source, "function legOdds(", "function addBtn(")
        + _slice(source, "function offerDeadline(", "const legKey =")
        + _slice(source, "let browseMarket =", "function priceTools(")
        + "\nconst row=" + json.dumps(at) + ";\n" + """
const page=r=>lineResearch({research_lines:[r]},[],[],false);
const live=page(row),one=page({...row,pick_terms:[.92,null]}),wrong=page({...row,app:'prizepicks'});
clock+=15000;
console.log(JSON.stringify({live,one,wrong,expired:page(row)}));
""", tmp_path)
    assert "UD picks · Over 0.92× · Under 1.063×" in values["live"]
    assert "1.81" not in values["live"] and "2.02" not in values["live"]
    assert "data-ev=\"add\"" not in values["live"] and "vs base" not in values["live"]
    assert "UD picks" not in values["one"] + values["wrong"] and not values["expired"]
