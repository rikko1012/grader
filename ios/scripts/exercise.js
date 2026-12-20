// UI test harness only. No access to this script is included in the iPhone release.
(() => {
  if(location.origin !== "http://127.0.0.1:8764")return;
  const scenario=new URLSearchParams(location.search).get("screen")||"board";
  const wait=n=>new Promise(r=>setTimeout(r,n));
  const mark=tag=>fetch("/teststate?mark="+scenario+"-"+tag).catch(()=>{});
  const visible=n=>n && n.getClientRects().length>0;
  async function find(s,txt) {
    for(let i=0;i<90;i++){
      const b=[...document.querySelectorAll(s)].find(n=>visible(n)&&(!txt||n.textContent.includes(txt)));
      if(b)return b;
      await wait(100);
    }
    throw new Error(s);
  }
  async function exercise(){
    try {
      await find(".sc-v3-tabs");
      await find("[data-hub='expand']");
      await mark("rows");
      const nav=document.querySelector('.sc-v3-tabs');
      if(['Board','Slips','Edge','My picks','More'].every(label=>nav.innerText.includes(label)))await mark('navigation');
      if(['card','lines','compact','lab','maps','nfl'].includes(scenario)){
        const row=await find("[data-hub='expand']",scenario==='maps'?'salazar':scenario==='nfl'?'Ladd McConkey':'LeBron James');
        row.click();
        await find('#hub-card-title',scenario==='maps'?'salazar':scenario==='nfl'?'Ladd McConkey':'LeBron James');
        await mark('panel');
        await wait(550);
        if(scenario==='lines'||scenario==='maps') (await find('#hub-detail button[data-v3p-tab]',scenario==='lines'?'Lines':'Maps')).click();
        if(scenario==='lines'||scenario==='maps'){
          await wait(400);
          (await find('#hub-detail .v3p-tabs3')).scrollIntoView({block:'start',behavior:'instant'});
        }
        if(scenario==='lab'){
          const study=await find('#hub-detail button[data-pg-ios]', 'Line Lab');
          study.click();
          await wait(470);
        }
        if(scenario==='compact'){
          const tab=await find('#hub-detail [data-v3p-tab="results"]');
          tab.click();await wait(200);tab.scrollIntoView({block:'start',behavior:'instant'});await wait(350);document.querySelector('#hub-detail').scrollBy(0,58);
        }
      }else if(['more','slips','edge','picks'].includes(scenario)){
        (await find('.sc-v3-tabs ['+(scenario==='more'?'data-v3':'data-v3-nav')+'="'+scenario+'"]')).click();
        if(scenario==='slips') {
          (await find('[data-hub="studio-tab"][data-id="build"]')).click();
          await find('[data-studio-panel="build"]');
          await mark('auto');
        }
        if(scenario==='more')await find('#sc-v3-more .sc-more__a');
      }else if(scenario==='tools'||scenario==='potd'){
        location.hash=scenario==='tools'?'#/tools':'#/tools?v3=potd';
      }
      await wait(650);
      if(document.activeElement?.matches('button,a,#hub-card-title'))document.activeElement.blur();
      if(!document.querySelector('.sc-brand__mark img')?.naturalWidth) throw Error('App logo');
      if(document.documentElement.scrollWidth>window.innerWidth+2) throw Error('Page overflow');
      await mark("ready");
    }catch(e){await mark("failed");console.warn("Test did not find",e.message);}
  }
  window.addEventListener('load',exercise,{once:true});
})();
