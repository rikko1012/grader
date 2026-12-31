// node --test tests/cs2_archive_pending.test.js
// Use the same local Playwright installation as the Python browser suite.
'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const driver=require('node:child_process').execFileSync(process.env.PYTHON||'python',
  ['-c',"from pathlib import Path; import playwright; print(Path(playwright.__file__).parent/'driver'/'package')"],{encoding:'utf8'}).trim();
const {chromium}=require(driver);
const focus=require('../web/v3/research-focus.js');

test('CS2 archive retries leave the verified table usable',async t=>{
  const browser=await chromium.launch();
  t.after(()=>browser.close());
  const page=await browser.newPage({viewport:{width:320,height:650}});
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.setContent('<main id="hub-detail" data-v3tab="matchup" style="height:600px;overflow:auto;overflow-anchor:none"><header></header><section></section></main>');
  await page.addStyleTag({path:path.resolve(__dirname,'../web/v3/research.css')});
  await page.evaluate(()=>{window.ScoutV3={};});
  await page.addScriptTag({path:path.resolve(__dirname,'../web/v3/research-focus.js')});
  const r={sport:'cs2',player:{team:'A',opponent:'B',key:'x'},market:{stat:'hs',period:'maps12'},
    offer:{platform:'underdog',offer_id:'offer',line:16.5,revision:'r1'},event:{id:'event',start_utc:'2027-01-02T13:00:00Z'}};
  const start=(pending=true,lines=0)=>page.evaluate(({r,anchor,pending,lines})=>{
    const rows=Array.from({length:35},(_,i)=>({player:'P'+i,team:'C',date:'2026-12-01',value:i,spot:3,win_p:.65}));
    window.reply=(count,pending=false)=>({tab:'similar',anchor,data:{archive_pending:pending,
      rows:rows.map((x,i)=>i<count?{...x,line:10,projection:11,book:'underdog'}:x)}});
    window.jobs=[];window.calls=[];
    window.setTimeout=(fn,ms)=>jobs.push({fn,ms});
    const head=document.querySelector('header'),doc={record:r};
    const header=head.__v3Card={features:{focus_tools:true},member:'member',doc,api:async q=>{
      calls.push(q);if(calls.length===1)return reply(lines,pending);
      return new Promise((resolve,reject)=>{window.answer=resolve;window.busy=()=>reject({status:503});});
    }};
    window.build=()=>ScoutV3.matchFocus({header,doc,head,r,peerFallback:'<p>Fallback</p>'});
    document.querySelector('section').innerHTML=build();
  },{r,anchor:focus.identity(r),pending,lines});
  const schedule=()=>page.evaluate(()=>jobs.map(x=>x.ms));
  const panel=page.locator('[data-rf-panel]');
  await start(false);
  assert.deepEqual(await schedule(),[]);
  assert.equal(await panel.locator('.rfo-check').count(),0);
  await start('true');
  assert.deepEqual(await schedule(),[]);
  await start();
  await page.evaluate(()=>{build();build();});
  assert.deepEqual(await schedule(),[1500]);
  assert.equal(await panel.getByRole('status').innerText(),'Checking lines…');
  const y=await page.evaluate(()=>{
    const el=document.querySelector('.rf-panel');
    el.querySelector('[data-rf=more]').click();
    window.region=el.querySelector('.rx-scroll');
    window.row=region.querySelectorAll('tbody tr')[18];
    region.focus({preventScroll:true});
    document.querySelector('main').scrollTop=row.getBoundingClientRect().top;
    jobs.shift().fn();
    return row.getBoundingClientRect().top;
  });
  assert.equal(await panel.locator('tbody tr').count(),30);
  assert.doesNotMatch(await panel.innerText(),/Loading|Fallback/);
  await page.evaluate(()=>answer(reply(29)));
  assert.equal(await panel.locator('table').count(),1);
  assert.equal(await panel.locator('.rfo-check').count(),0);
  assert.equal(await panel.locator('table.rf-opponent-log tbody tr').count(),30);
  assert.match(await panel.innerText(),/29 saved lines/);
  assert.ok(await page.evaluate(y=>document.activeElement===region&&row.isConnected&&Math.abs(row.getBoundingClientRect().top-y)<=1,y));
  assert.deepEqual(await schedule(),[]);
  // A successful archive can also supply previously missing team prices.
  // It may add information but never reprice a result already on screen.
  await start(true,17);
  await page.evaluate(()=>{
    jobs.shift().fn();
    const next=reply(29);
    next.data.rows[0].line=9.5;
    answer(next);
  });
  assert.match(await panel.innerText(),/17 saved lines/);
  assert.deepEqual(await schedule(),[3000]);
  for(const mode of ['stale','empty','partial','busy','odds','book','projection']){
    await start(true,17);
    await page.evaluate(mode=>{
      jobs.shift().fn();
      const next=reply(mode==='partial'?1:29);
      if(mode==='stale')next.anchor={...next.anchor,revision:'stale'};
      if(mode==='empty')next.data.rows=[];
      if(mode==='odds')next.data.rows[0].win_p=.5;
      if(mode==='book')next.data.rows[0].book='prizepicks';
      if(mode==='projection')next.data.rows[0].projection=18;
      if(mode==='busy')busy();else answer(next);
    },mode);
    assert.match(await panel.innerText(),/17 saved lines/);
    assert.deepEqual(await schedule(),[3000]);
    await page.evaluate(()=>{jobs.shift().fn();answer(reply(17,true));});
    assert.deepEqual(await schedule(),[]);
    assert.equal(await page.evaluate(()=>calls.length===3&&new Set(calls).size===1),true);
  }
  // Exhaustion leaves an explicit check, never an extra automatic request.
  await page.evaluate(()=>{build();build();});
  assert.deepEqual(await schedule(),[]);
  assert.equal(await panel.locator('.rfo-check').count(),0);
  const priced=panel.getByRole('button',{name:'With lines only'});
  // This fixture takes control of the page clock. Hit the visible center
  // directly without using that same clock for an actionability wait.
  await priced.evaluate(b=>b.scrollIntoView({block:'center'}));
  const box=await priced.boundingBox();
  assert.ok(box&&box.width>0&&box.height>0,JSON.stringify(box));
  await page.mouse.click(box.x+box.width/2,box.y+box.height/2);
  assert.equal(await priced.getAttribute('aria-pressed'),'true');
  assert.match(await panel.locator('.rfo-summary').innerText(),/Avg. of 17/);
  assert.deepEqual(await schedule(),[]);
  assert.match(await panel.locator('.rfo-notes').innerText(),/17 saved projections/);
  await panel.locator('[data-rf=archive]').click();
  assert.deepEqual(await schedule(),[0]);
  await page.evaluate(()=>{jobs.shift().fn();answer(reply(29));});
  assert.equal(await panel.locator('[data-rf=archive]').count(),0);
  assert.equal(await priced.getAttribute('aria-pressed'),'true');
  assert.match(await panel.locator('.rfo-summary').innerText(),/Avg. of 29/);
  assert.match(await panel.innerText(),/29 saved lines/);
  assert.match(await panel.locator('.rfo-summary').innerText(),/1 push\b/);
  assert.match(await panel.locator('.rfo-notes').innerText(),/29 saved projections/);
  assert.doesNotMatch(await panel.innerText(),/17 saved projections/);
  for(const mode of ['tab','hidden','reopen','member','revision']){
    await start(true,17);
    await page.evaluate(()=>{jobs.shift().fn();answer(reply(17,true));});
    await page.evaluate(mode=>{
      jobs.shift().fn();
      const head=document.querySelector('header').__v3Card;
      if(mode==='tab')document.querySelector('main').dataset.v3tab='role';
      if(mode==='hidden')Object.defineProperty(document,'hidden',{configurable:true,value:true});
      if(mode==='member')head.member='another';
      if(mode==='revision')head.doc.record.offer.revision='r2';
      if(mode==='reopen')build();
      answer(reply(29));
    },mode);
    if(mode!=='reopen')assert.match(await panel.innerText(),/17 saved lines/);
    if(mode==='hidden')await page.evaluate(()=>{delete document.hidden;document.dispatchEvent(new Event('visibilitychange'));});
    if(mode==='tab')await page.evaluate(()=>{document.querySelector('main').dataset.v3tab='matchup';build();});
    if(!['member','revision'].includes(mode))assert.match(await panel.innerText(),/29 saved lines/);
    assert.deepEqual(await schedule(),[]);
    assert.equal(await page.evaluate(()=>calls.length),3);
  }
  await start();
  await page.evaluate(()=>{document.querySelector('main').dataset.v3tab='role';jobs.shift().fn();});
  assert.equal(await page.evaluate(()=>calls.length),1);
  assert.deepEqual(errors,[]);
});
