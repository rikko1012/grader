"""Exercise the shipped EV code with deterministic server time and no network."""
from pathlib import Path
import shutil
import subprocess

import pytest


PROBE = r"""
const assert=require('node:assert/strict');
const vm=require('node:vm'),fs=require('node:fs');
const code=fs.readFileSync('web/upgrade-ev.js','utf8').replace('export function paint(', 'function paint(');
let now=Date.parse('2026-12-26T21:00:00Z'),copies=0,opened=0,adds=0;
const btn={dataset:{ev:'copy-generated',id:'0'}}, chip={textContent:''};
const actions={contains:()=>true,closest:()=>null,isConnected:true,
 querySelectorAll:()=>[{dataset:{id:'underdog'},querySelector:()=>chip}]};
const leg={sport:'nba',book:'prizepicks',line:3,side:'over',row_id:'a',player:'Player A',rev:'R1'};
const slip={platform:'prizepicks',entry_type:'power',legs:[leg,{...leg,row_id:'b',player:'Player B'}]};
const quotes=slip.legs.map(l=>({...l,key:'nba|prizepicks|'+l.row_id,basis:'market',revision:'R1',
 sources:[{kind:'sportsbook',age_s:8}],books:2,ev:.07}));
const doc={app:'prizepicks',entry:'power',n:2,rows:quotes,as_of:new Date(now).toISOString(),
 options:{freshness_s:{sportsbook:10}},plays:{underdog:3},play_expiries:{underdog:[[now/1000+1,2],[now/1000+12,1]]}};
let job,wait=0,expire=false,leave=false,mode='ok',queries=0;
const ctx={assert,URLSearchParams,document:{documentElement:{dataset:{}},hidden:false},
 navigator:{clipboard:{writeText:async()=>{copies++;}}},setTimeout:(f,ms)=>{job=f;wait=ms;return 1;},clearTimeout(){}};
vm.runInNewContext(code+'\n'+
  'render=()=>{};fetchAuto=()=>{};this.view=(context,board,contents,batch,ready)=>{'+
  'C=context;S.doc=board;box=contents;generatedBatch=batch;A.doc=ready;};'+
  'this.test={armExpiry,recheckPrices,autoAct,autoLive,onClick,slipExpiry,rowExpiry,busy:()=>draftBusy,read:()=>draftMessage,autoPart,generation:()=>[!!generatedBatch,generateMessage],setEntry:(n)=>{S.p.entry=\'power\';S.p.n=n;}};',ctx);
const api=async()=>{queries++;return doc;},advance=()=>{if(expire)now+=2100;if(leave)ctx.document.hidden=true;};
const controller={serverNow:()=>now,api,generateEV:async()=>batch,autoSlip:async s=>s,checkEV:async()=>advance(),
 useGenerated:async(s,still)=>{advance();if(still()){adds++;return true;}},
 openEV:async(s,still)=>{advance();if(still()){opened++;return true;}}};
const batch={slips:[slip],options:{evQuery:'app=prizepicks&entry=power&n=2&min_books=2'}};
const ready={ev:{state:'ok',entries:[{app:'prizepicks',slips:[slip]}]}};
ctx.view(controller,doc,actions,batch,ready);
const check=()=>ctx.test.recheckPrices(slip,batch.options.evQuery);
async function click(){ctx.test.onClick({target:{closest:()=>btn}});await new Promise(r=>setImmediate(r));assert(!ctx.test.busy());}
(async()=>{
 const zero=now;
 ctx.test.armExpiry();
 assert.equal(chip.textContent,'3 beat the entry');assert.equal(wait,1050);
 now+=wait;job();assert.equal(chip.textContent,'1 beat the entry');assert.equal(queries,0);
 now=zero;
 assert.equal(await check(),zero+2000);
 doc.n=6;await assert.rejects(check,/different entry/);doc.n=2;
 doc.entry='flex';await assert.rejects(check,/different entry/);doc.entry='power';
 doc.app='underdog';await assert.rejects(check,/different entry/);doc.app='prizepicks';
 const first=doc.rows[0];
 first.revision='R2';await assert.rejects(check,/changed/);first.revision='R1';
 delete first.revision;await check(); // Older records name the same revision in rev.
 delete first.rev;await assert.rejects(check,/changed/);first.revision='R1';
 const sources=first.sources;first.sources=[];await assert.rejects(check,/current book/);first.sources=sources;
 ready.ev.as_of='broken';ready.ev.max_age_s=180;assert.equal(ctx.test.autoPart(),null);
 ready.ev.as_of=doc.as_of;ready.ev.max_age_s=0;assert.equal(ctx.test.autoPart(),null);
 ready.ev.max_age_s=180;assert.equal(ctx.test.autoPart(),ready.ev);
 first.books=null;await assert.rejects(check,/current book/);first.books=2;
 first.sources[0].age_s=-1;await assert.rejects(check,/older than/);first.sources[0].age_s=8;
 assert(!ctx.test.autoLive({...slip,expires_at:'broken'}));
 assert.equal(ctx.test.slipExpiry({...slip,expires_at:'broken'},doc),0);
 await click();assert.equal(copies,1);
 expire=true;await click();assert.equal(copies,1);assert.match(ctx.test.read(),/expired/);
 now=zero;btn.dataset.ev='open-generated';await click();assert.equal(opened,0);
 for(const action of ['auto-add','auto-open','auto-copy']){
  now=zero;await ctx.test.autoAct(action,'0:0');
  assert.equal(copies,1); assert.equal(opened,0);assert.equal(adds,0);
 }
 now=zero;expire=false;leave=true;btn.dataset.ev='copy-generated';await click();
 assert.equal(copies,1);
 ctx.document.hidden=false;leave=false;
 for(const action of ['auto-add','auto-open','auto-copy'])await ctx.test.autoAct(action,'0:0');
 assert.equal(copies,2);assert.equal(opened,1);assert.equal(adds,1);
 btn.dataset.ev='generate';doc.sports=['nba'];doc.n=6;ctx.test.setEntry(6);
 await click();assert.equal(ctx.test.generation()[0],false);assert.match(ctx.test.generation()[1],/does not match/);
 doc.n=2;ctx.test.setEntry(2);await click();
 assert.equal(ctx.test.generation()[0],true);assert.match(ctx.test.generation()[1],/1 slip generated/);
})().catch(e=>{console.error(e);process.exitCode=1;});
"""


def test_clock_tab_and_price_changes_during_an_action():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is not installed")
    subprocess.run([node, "-"], cwd=Path(__file__).resolve().parents[1], text=True, encoding="utf-8",
                   input=PROBE, check=True, timeout=15)
