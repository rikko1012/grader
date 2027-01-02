// Offline integration of the web's real board index, Fresh filter, buttons,
// card action, line verification and v3 HLTV transform. Input is the member API shape.
const assert=require('node:assert/strict'), fs=require('node:fs'), path=require('node:path');
const read=name=>fs.readFileSync(path.resolve(__dirname,'../web',name+'.js'),'utf8').replace(/\r/g,'');
const H=read('upgrade-hub'), U=read('upgrade'), V=read('v3/player');
const input=JSON.parse(fs.readFileSync(0,'utf8'));
const line=(src,match)=>{const l=src.split('\n').find(t=>t.trimStart().startsWith(match));assert(l,match);return l+'\n'};
const span=(src,a,b)=>{const start=src.indexOf(a),end=src.indexOf(b,start+a.length);assert(start>=0&&end>start,a);return src.slice(start,end+b.length)+'\n'};
const fn=(src,name)=>span(src,(src.includes('async function '+name+'(')?'async ':'')+'function '+name+'(','\n  }');
const lines=(src,...names)=>names.map(name=>line(src,'const '+name+' ')).join('');
const web=new Function('env',String.raw`
const {document,$,api,serverNow,R,C,now,DESKTOP,H}=env,FAST=true,window=env,locks=new WeakMap(),MAIN={underdog:1},PLATFORMS={},esc=String;
const CLASSIC=false,own=()=>true,sportKey=(...p)=>p.join('|'),isExchange=()=>false,disp=s=>s,num=Number.isFinite;
let nextGameExpiry=Infinity, nextPriceExpiry=Infinity; const armExpiry=()=>{};
const afterFrame=()=>{};const markOpen=()=>true,paintDetail=()=>{},clearPendingLine=()=>{},hubTitle=()=>{},noteDeadline=()=>{},setTimeout=()=>{},offFact=()=>false,layerLeg=()=>false,notOffered=()=>false;
const cardsReady=()=>true,BOARD_KEEP=10000,HOLD_SHORT_OF={},CARD_TABS=[['overview','Overview']];
${fn(U,'stakeExpired')}
${lines(U,'offerKey','propKey','gaGuards','gaRow','gaBlocked','newerGen','adviceBlocked','autoBlocked')}
${span(U,'const boardGen =','; };')}
${span(U,'const started = ({event}) => {','\n  };')}
${fn(U,'indexBoard')+fn(U,'addRefusal')+fn(U,'formExpiry')}
${span(U,'const rowSig = (r)', 'return doc;\n  }')}
${line(H,'const spareOf')+line(H,'const SZ=')+line(H,'const contractLife=')+line(H,'const retiredContract=')}
${lines(H,'key','playerKey','holdText','holdChip','sideWord','cardOpen','detailRev')}
${fn(H,'noteGameClocks')+fn(H,'openLines')+line(H,'const waitingHistory=')+line(H,'const askWithTap=')+line(H,'function myBooks(')}
${span(H,'const rec = id => {','get(id);};')}
${span(H,'const infoOnly=', ';\n')}
${span(H,'const unavailableReason = r => {','\n  };')}
${['expiredOffer','tennisBase','scoutCell','displayStake','cardStake','cardSeal','addControl','openCard','selectDetail','cardRead','decisionHtml','researchIssue'].map(n=>fn(H,n)).join('')}
${fn(H,'visibleSiblings')}
${fn(H,'altCheck')}
${line(H,'const leanRow=')}
${['hmUrlOf','hmUrl','hltvOnly','tallyOf'].map(n=>fn(V,n)).join('')}
${line(V,'function series(')}
const isBo3Band=()=>true;
const actions={${line(H,'add(id){')}${line(H,"'detail-add'(){")}};
Object.assign(C,{started,researchDoc,cachedResearch});
return {clockEnds:()=>[nextGameExpiry,nextPriceExpiry],actions,key,indexBoard,openLines,cardSeal,addControl,decisionHtml,gaBlocked,autoBlocked,addRefusal,hmUrlOf,hmUrl,hltvOnly,series};
`);
(async()=>{
  for (const desktop of [true,false]){
    const R={lines:{},boards:{cs2:{feeds:input.board.feeds}},me:{features:{ga_guards:false,gen_board:true}}};
    global.history={state:null,pushState(){}};global.location={href:"/"};const state={watch:[],detailSeq:0,book:'all',extraRecs:[]}, nodes={}, seen=[];
    let clock=Date.parse(input.cards[0].record.offer.seen_at)-1;
    const C={serverNow:()=>clock,siblings:r=>[r],onSlip:()=>false,oneSided:()=>false,say:()=>{},addLeg:()=>assert.fail('held selection')};
    const page=web({C,R,H:state,DESKTOP:{matches:desktop},document:{},history:null,serverNow:C.serverNow,
      $:id=>nodes[id]??={hidden:true,classList:{add(){}},focus(){},setAttribute(){},dataset:{}},
      api:async url=>{
        const q=new URL(url,'https://example.invalid/').searchParams;
        assert.equal(q.get('book'),'underdog'); assert.equal(q.get('facts'),'1');
        assert.equal(page.hmUrlOf(url),null); seen.push(q.get('id'));
        const doc=structuredClone(input.cards.find(d=>d.record.offer.offer_id===q.get('id')));
        assert.equal(page.hmUrl(doc.record),null);return page.hltvOnly(doc,null);
      }});
    const idx=page.indexBoard('cs2',input.board);
    assert.equal(idx.invalid,0);state.records=[...idx.recs.values()];
    const held=state.records.filter(r=>r.cs2_research_only);
    assert.equal(held.length,input.cards.length);
    assert.equal(page.openLines(held).length,0);
    clock+=1001;
    assert.deepEqual(page.openLines(held),held);
    const earliest=Math.min(...held.flatMap(r=>[r.event.start_utc,r.event.lock_utc]).filter(Boolean).map(Date.parse));
    assert.deepEqual(page.clockEnds(),[earliest,earliest]);
    for(const r of held){
      assert(page.gaBlocked(r)&&page.autoBlocked(r)&&page.addRefusal(r,'over')&&page.addRefusal(r,'under'));
      const button=page.addControl(r), seal=page.cardSeal(r).html;
      assert.match(button,/Info/);assert.doesNotMatch(button,/Choose a side|to slip/);
      assert.match(seal,/No grade/);assert.doesNotMatch(seal.replace(/style="[^"]*"/g,''),/Stake|Model probabilit|[0-9]%/);
      await page.actions.add(page.key(r));
      assert.equal(state.detailState,'ready');assert.equal(state.detail,page.key(r));
      const doc=state.detailDoc;
      assert(doc.hltv_only);assert.equal(page.series(doc).length,1);
      assert.equal(page.series(doc)[0].value,input.cards.find(c=>c.record.offer.offer_id===r.offer.offer_id).history.series[0].value);
      page.actions['detail-add']();
      const html=page.decisionHtml(r);
      assert(html.includes(r.scout.hold.reason));assert.match(html,/No grade/);
      assert.doesNotMatch(html,/detail-add|Stake|model estimate|h-dec-proj|h-dec-chance/i);
    }
    const bad=structuredClone(held[0]);
    bad.scout.hold.code='other';assert.equal(page.openLines([bad]).length,0);
    R.boards.cs2.feeds.underdog.state='stale';assert.equal(page.openLines(held).length,0);
    R.boards.cs2.feeds.underdog.state='ok';
    clock=Date.parse(held[0].offer.expires_at);assert.equal(page.openLines(held).length,0);
    await page.actions.add(page.key(held[0]));
    assert.equal(seen.length,held.length);
    console.log(JSON.stringify({desktop,rows:state.records.length,opened:seen.length}));
  }
})().catch(e=>{console.error(e);process.exitCode=1});
