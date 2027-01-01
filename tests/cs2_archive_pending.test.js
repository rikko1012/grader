// node --test tests/cs2_archive_pending.test.js
// Use the same local Playwright installation as the Python browser suite.
'use strict';
const {test,before,after}=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const driver=require('node:child_process').execFileSync(process.env.PYTHON||'python',
  ['-c',"from pathlib import Path; import playwright; print(Path(playwright.__file__).parent/'driver'/'package')"],{encoding:'utf8'}).trim();
const {chromium,webkit}=require(driver);
const focus=require('../web/v3/research-focus.js');

let browser;
before(async()=>{browser=await (process.env.ARCHIVE_WEBKIT==='1'?webkit:chromium).launch();});
after(()=>browser?.close());

async function archivePage(t){
  const page=await browser.newPage({viewport:{width:320,height:650}});
  t.after(()=>page.close());
  await page.route('**/*',route=>route.abort());
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.setContent('<main id="hub-detail" data-v3tab="matchup" style="height:600px;overflow:auto;overflow-anchor:none"><header></header><section></section></main>');
  await page.addStyleTag({path:path.resolve(__dirname,'../web/v3/research.css')});
  await page.evaluate(()=>{window.ScoutV3={};});
  await page.addScriptTag({path:path.resolve(__dirname,'../web/v3/research-focus.js')});
  const r={sport:'cs2',player:{team:'A',opponent:'B',key:'x'},market:{stat:'hs',period:'maps12'},
    offer:{platform:'underdog',offer_id:'offer',line:16.5,revision:'r1'},event:{id:'event',start_utc:'2027-01-02T13:00:00Z'}};
  const start=(pending=true,lines=0,size=35,sport='cs2',filter='',priced=size)=>page.evaluate(({r,anchor,pending,lines,size,filter,priced})=>{
    const rows=Array.from({length:size},(_,i)=>({player:'P'+i,team:'C',date:'2026-12-01',value:i,spot:3,win_p:i<priced ? .65 : null}));
    window.reply=(count,pending=false)=>({tab:'similar',anchor,data:{archive_pending:pending,
      rows:rows.map((x,i)=>i<count?{...x,line:10,projection:11,book:'underdog'}:{...x})}});
    // Give every other row a saved price. Filling the gaps later must
    // insert rows between those in view, not simply append a suffix.
    window.initial=()=>{
      const doc=reply(lines,pending);
      if(filter)doc.data.rows.forEach((x,i)=>{
        if(i%2===0)return;
        if(filter==='odds')delete x.win_p;
        else {delete x.line;delete x.book;delete x.projection;}
      });
      return doc;
    };
    window.jobs=[];window.calls=[];
    let id=0;
    window.setTimeout=(fn,ms)=>{jobs.push({fn,ms,id:++id});return id;};
    window.clearTimeout=id=>{window.jobs=jobs.filter(j=>j.id!==id);};
    const head=document.querySelector('header'),doc={record:r};
    const header=head.__v3Card={features:{focus_tools:true},member:'member',doc,api:async q=>{
      calls.push(q);if(calls.length===1)return initial();
      return new Promise((resolve,reject)=>{window.answer=resolve;window.busy=()=>reject({status:503});});
    }};
    window.build=()=>ScoutV3.matchFocus({header,doc,head,r,peerFallback:'<p>Fallback</p>'});
    document.querySelector('section').innerHTML=build();
  },{r:{...r,sport},anchor:focus.identity({...r,sport}),pending,lines,size,filter,priced});
  const schedule=()=>page.evaluate(()=>jobs.map(x=>x.ms));
  const panel=page.locator('[data-rf-panel]');
  return {page,errors,start,schedule,panel};
}

test('CS2 archive retries leave the verified table usable',async t=>{
  const {page,errors,start,schedule,panel}=await archivePage(t);
  await start(false);
  assert.deepEqual(await schedule(),[]);
  assert.equal(await panel.locator('.rfo-check').count(),0);
  await start(false,29,51);
  await page.evaluate(()=>{
    document.querySelector('header').__v3Card.now=()=>Date.now()+240000;
    build();build();
  });
  assert.equal(await page.evaluate(()=>calls.length),1);
  assert.match(await panel.innerText(),/29 saved lines/);
  assert.deepEqual(await schedule(),[]);
  await start('true');
  assert.deepEqual(await schedule(),[]);
  await start(true,0,35,'lol');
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
    assert.deepEqual(await schedule(),[15000]);
    assert.equal(await page.evaluate(()=>calls.length===3&&new Set(calls).size===1),true);
  }
  // The manual option and line filter open after the two short checks.
  // A repaint must not start a second timer, and a press takes priority.
  await page.evaluate(()=>{build();build();});
  assert.deepEqual(await schedule(),[15000]);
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
  assert.deepEqual(await schedule(),[15000]);
  assert.match(await panel.locator('.rfo-notes').innerText(),/17 saved projections/);
  await panel.locator('[data-rf=archive]').evaluate(b=>b.click());
  assert.deepEqual(await schedule(),[0]);
  await page.evaluate(()=>{jobs.shift().fn();answer(reply(29));});
  assert.equal(await panel.locator('[data-rf=archive]').count(),0);
  assert.equal(await priced.getAttribute('aria-pressed'),'true');
  assert.match(await panel.locator('.rfo-summary').innerText(),/Avg. of 29/);
  assert.match(await panel.innerText(),/29 saved lines/);
  assert.match(await panel.locator('.rfo-summary').innerText(),/1 push\b/);
  assert.match(await panel.locator('.rfo-notes').innerText(),/29 saved projections/);
  assert.doesNotMatch(await panel.innerText(),/17 saved projections/);
  assert.deepEqual(await schedule(),[]);
  // A cold read may repeatedly omit all prices after the same card already
  // showed 29. Never accept that downgrade or start a second request.
  await start(true,0,51);
  for(const [delay,count] of [[1500,29],[3000,0],[15000,29],[30000,0],[60000,29],
                            [75000,29],[120000,0],[255000,29]]){
    assert.deepEqual(await schedule(),[delay]);
    await page.evaluate(()=>{
      document.querySelector('header').__v3Card.now=()=>Date.now()+240000;
      jobs.shift().fn();build();build();
    });
    assert.deepEqual(await schedule(),[]);
    await page.evaluate(count=>answer(reply(count,true)),count);
    assert.match(await panel.innerText(),/29 saved lines/);
    assert.doesNotMatch(await panel.innerText(),/Loading|Fallback/);
  }
  await page.evaluate(()=>{build();build();});
  assert.equal(await page.evaluate(()=>calls.length===9&&new Set(calls).size===1),true);
  assert.deepEqual(await schedule(),[]);
  await panel.locator('[data-rf=archive]').evaluate(b=>b.click());
  assert.deepEqual(await schedule(),[0]);
  await page.evaluate(()=>{jobs.shift().fn();answer(reply(51));});
  assert.match(await panel.innerText(),/51 saved lines/);
  assert.deepEqual(await schedule(),[]);
  // While a filter is active, hold the larger answer for a deliberate
  // press. Preserve the rank picker, expanded list and scroll position.
  await start(true,17,51);
  await page.evaluate(()=>{
    // Add prices at the end of the verified sample first.
    window.tail=()=>{const d=reply(48,true);d.data.rows.slice(17,29).forEach(x=>{delete x.line;delete x.book;delete x.projection;});return d;};
    jobs.shift().fn();answer(tail());
  });
  await page.evaluate(()=>{jobs.shift().fn();answer(tail());});
  await page.evaluate(()=>{
    const el=document.querySelector('.rf-panel'), rank=el.querySelector('[data-rf-opt=spot]');
    rank.value='3';rank.dispatchEvent(new Event('change',{bubbles:true}));
    el.querySelector('[data-rf=lines]').click();
    el.querySelector('[data-rf=more]').click();
    el.querySelector('[data-rf=more]').click();
    window.saved=el.querySelector('[data-rf-opt=spot]');
    window.row=el.querySelectorAll('tbody tr')[20];
    saved.focus({preventScroll:true});
    row.scrollIntoView({block:'start'});window.before=row.getBoundingClientRect().top;
    Object.defineProperty(document,'hidden',{configurable:true,value:true});
    jobs.shift().fn();build();
  });
  assert.equal(await page.evaluate(()=>calls.length),3);
  await page.evaluate(()=>{
    delete document.hidden;
    window.dispatchEvent(new Event('pageshow'));
    document.dispatchEvent(new Event('visibilitychange'));
    build();
  });
  assert.equal(await page.evaluate(()=>calls.length),4);
  await page.evaluate(()=>answer(reply(48,true)));
  assert.equal(await page.evaluate(()=>document.activeElement===saved&&saved.value==='3'&&row.isConnected&&
    Math.abs(row.getBoundingClientRect().top-before)<=1),true);
  assert.equal(await priced.getAttribute('aria-pressed'),'true');
  assert.equal(await panel.locator('tbody tr').count(),36);
  assert.equal(await panel.locator('[data-rf=more]').count(),0);
  assert.deepEqual(await schedule(),[30000]);
  await page.evaluate(()=>{document.querySelector('main').dataset.v3tab='role';jobs.shift().fn();});
  assert.equal(await page.evaluate(()=>calls.length),4);
  assert.deepEqual(await schedule(),[]);
  await page.evaluate(()=>{document.querySelector('main').dataset.v3tab='matchup';build();build();});
  assert.deepEqual(await schedule(),[30000]);
  await page.evaluate(()=>{document.querySelector('header').__v3Card.features.focus_tools=false;jobs.shift().fn();});
  assert.equal(await page.evaluate(()=>calls.length),4);
  assert.deepEqual(await schedule(),[]);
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

test('CS2 result-only rows give the player the spare space and keep real zeros',async t=>{
  const {page}=await archivePage(t);
  await page.addStyleTag({path:path.resolve(__dirname,'../web/v3/player3.css')});
  await page.evaluate(()=>{
    document.body.id='u-hub';
    const row={player:'Polbandana',team:'C',date:'2026-12-01',win_p:0,value:0};
    const panel=document.querySelector('section');
    panel.className='rf-panel';
    panel.innerHTML=ScoutV3.matchFocus.cs2Log({market:{stat:'hs',period:'maps12'}},
      [row,{...row,line:0},{...row,projection:0}]);
  });
  for(const width of [320,390]){
    await page.setViewportSize({width,height:650});
    const rows=await page.locator('.rf-opponent-log tbody tr').evaluateAll(list=>list.map(tr=>({
      player:tr.cells[0].getBoundingClientRect().width,
      columns:getComputedStyle(tr.cells[2]).gridTemplateColumns.split(' ').length,
      comparison:tr.querySelector('.rfo-compare')?.textContent||null,
      result:tr.querySelector('.rfo-result b').textContent,
      chance:tr.querySelector('.rfo-price b').textContent
    })));
    assert.deepEqual(rows.map(r=>r.columns),[1,2,2]);
    assert.deepEqual(rows.map(r=>r.comparison),[null,'Push 0','Proj 0']);
    assert.ok(rows[0].player>rows[1].player&&rows.every(r=>r.result==='0 HS'&&r.chance==='0.0%'));
  }
});

test('a cold CS2 archive adds lines then team prices after the first five checks',async t=>{
  const {page,errors,start,schedule,panel}=await archivePage(t);
  await start(true,0,105,'cs2','',0);
  const check=async (ms,count,complete=false)=>{
    assert.deepEqual(await schedule(),[ms]);
    await page.evaluate(()=>{jobs.shift().fn();build();build();});
    assert.deepEqual(await schedule(),[]);
    await page.evaluate(({count,complete})=>{
      const doc=reply(count,true);
      if(complete){
        delete doc.data.archive_pending;
        doc.data.rows.slice(0,70).forEach(row=>row.win_p=.65);
      }
      answer(doc);
    },{count,complete});
  };
  for(const ms of [1500,3000,15000,30000,60000])await check(ms,ms===60000?29:0);
  assert.match(await panel.innerText(),/29 saved lines/);
  const before=await page.evaluate(()=>{
    const box=document.querySelector('main');
    window.rank=box.querySelector('[data-rf-opt=spot]');
    rank.value='3';rank.dispatchEvent(new Event('change',{bubbles:true}));
    window.region=box.querySelector('.rx-scroll');
    window.watched=box.querySelectorAll('tbody tr')[6];
    region.focus({preventScroll:true});
    box.scrollTop+=watched.getBoundingClientRect().top-box.getBoundingClientRect().top-5;
    return watched.getBoundingClientRect().top;
  });
  await check(75000,51);
  assert.match(await panel.innerText(),/51 saved lines/);
  assert.equal(await panel.locator('[data-rf-opt=odds]').count(),0);
  await check(8000,51); // borrow one check while the new receipt is still warm
  await check(367000,51,true); // give back the time, last check still at 559.5 s
  assert.equal(await panel.locator('[data-rf-opt=odds]').count(),1);
  assert.equal(await page.evaluate(y=>document.activeElement===region&&rank.value==='3'&&
    watched.isConnected&&Math.abs(watched.getBoundingClientRect().top-y)<=1,before),true);
  assert.equal(await panel.locator('[data-rf=archive]').count(),0);
  await page.evaluate(()=>{build();build();});
  assert.deepEqual(await schedule(),[]);
  assert.equal(await page.evaluate(()=>calls.length),9);
  assert.deepEqual(errors,[]);
});

test('CS2 saved lines wait for a reader using a filter',async t=>{
  const {page,errors,start,schedule,panel}=await archivePage(t);
  await page.setViewportSize({width:402,height:778});
  await page.evaluate(()=>{document.body.id='u-hub';});
  await page.addStyleTag({path:path.resolve(__dirname,'../web/v3/player3.css')});
  const check=panel.locator('[data-rf=archive]');
  const press=()=>check.evaluate(b=>b.click());
  const view=()=>page.evaluate(()=>{
    const box=document.querySelector('main'), rows=[...box.querySelectorAll('tbody tr')];
    const top=box.getBoundingClientRect().top;
    return {ids:rows.map(row=>row.querySelector('[data-rfo-row]').dataset.rfoRow),
      scroll:box.scrollTop,first:rows[0].getBoundingClientRect().top-top,
      watched:watched.getBoundingClientRect().top-top,connected:watched.isConnected};
  });
  const modes=['first','scrolled','in flight'];
  for(const filter of ['lines','odds'])for(const mode of filter==='lines'?[...modes,'staged success','staged failure']:modes){
    await t.test(filter+' / '+mode,async()=>{
      await start(true,19,20,'cs2',filter);
      for(const delay of [1500,3000]){
        assert.deepEqual(await schedule(),[delay]);
        await page.evaluate(()=>{jobs.shift().fn();answer(initial());});
      }
      await page.evaluate(({filter,mode})=>{
        const box=document.querySelector('main');
        if(filter==='lines')box.querySelector('[data-rf=lines]').click();
        else {
          const odds=box.querySelector('[data-rf-opt=odds]');
          odds.value='fav';odds.dispatchEvent(new Event('change',{bubbles:true}));
        }
        const rows=box.querySelectorAll('tbody tr');
        window.watched=rows[mode==='first'?1:5];
        const bounds=box.getBoundingClientRect(), rect=watched.getBoundingClientRect();
        box.scrollTop+=rect.top+rect.height/2-bounds.top-bounds.height/2;
        const current=watched.getBoundingClientRect();
        if(current.top<=bounds.top||current.bottom>=bounds.bottom||
           !watched.contains(document.elementFromPoint(current.left+current.width/2,current.top+current.height/2)))
          throw Error('watched row is not visible in the scrolling card');
      },{filter,mode});
      const before=await view();
      assert.equal(before.ids.length,10);
      assert.equal(before.first>=0,mode==='first',JSON.stringify(before));
      assert.ok(before.watched>100&&before.watched<400,JSON.stringify(before));
      assert.deepEqual(await schedule(),[15000]);
      await page.evaluate(()=>jobs.shift().fn());
      assert.equal(await page.evaluate(()=>calls.length),4);
      const staged=mode.startsWith('staged'), running=staged||mode==='in flight';
      if(staged){
        // A fourth check is in flight with four new lines already staged.
        // One press waits for the best verified answer, even on failure.
        await page.evaluate(()=>{
          const partial=initial();
          partial.data.rows.splice(0,8,...reply(19).data.rows.slice(0,8));
          answer(partial);
        });
        assert.deepEqual(await view(),before);
        assert.deepEqual(await schedule(),[30000]);
        await page.evaluate(()=>jobs.shift().fn());
        assert.equal(await page.evaluate(()=>calls.length),5);
      }
      if(running){
        await press();
        assert.match(await check.innerText(),/Checking saved lines/);
        assert.equal(await check.isDisabled(),true);
        assert.deepEqual(await schedule(),[]);
        assert.deepEqual(await view(),before);
      }
      if(mode==='staged failure'){
        await page.evaluate(()=>busy());
        assert.deepEqual((await view()).ids,['0','1','2','3','4','5','6','7','8','10','12','14','16','18']);
        assert.match(await panel.locator('.rfo-summary').innerText(),/Avg. of 14/);
        assert.equal(await check.innerText(),'Check saved lines');
        assert.equal(await check.isEnabled(),true);
        assert.equal(await page.evaluate(()=>calls.length),5);
        assert.deepEqual(await schedule(),[60000]);
        return;
      }
      await page.evaluate(()=>answer(reply(19)));
      if(!running){
        assert.deepEqual(await view(),before);
        assert.match(await check.innerText(),/Check saved lines/);
        await press();
      }
      assert.deepEqual((await view()).ids,Array.from({length:15},(_,i)=>String(i)));
      assert.match(await panel.locator('.rfo-summary').innerText(),filter==='lines'?/Avg. of 19/:/Avg. of 20/);
      if(filter==='lines')assert.equal(await panel.locator('[data-rf=lines]').getAttribute('aria-pressed'),'true');
      else assert.equal(await panel.locator('[data-rf-opt=odds]').inputValue(),'fav');
      assert.equal(await check.count(),0);
      assert.deepEqual(await schedule(),[]);
      assert.equal(await page.evaluate(()=>calls.length),staged?5:4);
    });
  }
  assert.deepEqual(errors,[]);
});
