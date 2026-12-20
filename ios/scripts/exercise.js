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
  async function cardLab(player) {
    const lab=await find('#hub-detail > .v3p-tabs3 > button[data-pg-ios]','Line Lab');
    const tabs=lab.previousElementSibling, rect=lab.getBoundingClientRect();
    if(!tabs?.matches('.v3p-tabs3__in[role="tablist"]') || tabs.querySelector('[data-pg-ios]') ||
       lab.parentElement.querySelectorAll('button[data-pg-ios]').length!==1 ||
       !lab.getAttribute('aria-label')?.includes(player) || lab.hasAttribute('role') ||
       rect.width<44 || rect.height<44 || rect.right>innerWidth+1 || tabs.getBoundingClientRect().right>rect.left+1)
      throw Error('Line Lab placement or accessible name');
    if(tabs.scrollWidth>tabs.clientWidth+1){
      const left=tabs.scrollLeft;
      tabs.scrollLeft=tabs.scrollWidth;
      const end=tabs.lastElementChild.getBoundingClientRect();
      const fixed=Math.abs(lab.getBoundingClientRect().left-rect.left)<1;
      tabs.scrollLeft=left;
      if(!fixed || end.right>rect.left+1)throw Error('Last research tab is covered');
    }
    return lab;
  }
  async function phoneMenu() {
    const group=await find('#sc-v3-more > .sc-more__g[role="group"][aria-label="On this iPhone"]');
    const buttons=group.querySelectorAll('.sc-more__list > button.sc-more__a[data-pg-ios]');
    if(buttons.length!==2 || !['Line Lab','iPhone options'].every((label,i)=>
      buttons[i].querySelector(':scope > svg[aria-hidden="true"] + span')?.textContent===label &&
      buttons[i].getBoundingClientRect().height>=44)) throw Error('More phone actions');
    return find('.sc-v3-scrim:not([hidden])');
  }
  async function exercise(){
    try {
      await find(".sc-v3-tabs");
      await find("[data-hub='expand']");
      await mark("rows");
      // Edge first appears when the hub's feature flags have reached the tab bar.
      await find('.sc-v3-tabs [data-v3-nav="edge"]','Edge');
      const nav=document.querySelector('.sc-v3-tabs');
      if(['Board','Slips','Edge','My picks','More'].every(label=>nav.innerText.includes(label)))await mark('navigation');
      if(['card','lines','compact','lab','maps','nfl'].includes(scenario)){
        const player=scenario==='maps'?'salazar':scenario==='nfl'?'Ladd McConkey':'LeBron James';
        const row=await find("[data-hub='expand']",player);
        row.click();
        await find('#hub-card-title',player);
        await mark('panel');
        await wait(550);
        if(scenario==='lines'||scenario==='maps') (await find('#hub-detail button[data-v3p-tab]',scenario==='lines'?'Lines':'Maps')).click();
        if(scenario==='lines'||scenario==='maps'){
          await wait(400);
          (await find('#hub-detail .v3p-tabs3')).scrollIntoView({block:'start',behavior:'instant'});
        }
        if(scenario==='compact'){
          const tab=await find('#hub-detail [data-v3p-tab="results"]');
          tab.click();await wait(200);tab.scrollIntoView({block:'start',behavior:'instant'});await wait(350);document.querySelector('#hub-detail').scrollBy(0,6);
        }
        const study=await cardLab(player);
        if(scenario==='lab'){
          study.click();
          await wait(470);
        }
      }else if(['more','slips','edge','picks'].includes(scenario)){
        (await find('.sc-v3-tabs ['+(scenario==='more'?'data-v3':'data-v3-nav')+'="'+scenario+'"]')).click();
        if(scenario==='slips') {
          (await find('[data-hub="studio-tab"][data-id="build"]')).click();
          await find('[data-studio-panel="build"]');
          await mark('auto');
        }
        if(scenario==='more'){
          const scrim=await phoneMenu();
          scrim.click();
          const trigger=await find('.sc-v3-tabs [data-v3="more"]');
          if(visible(scrim) || visible(document.querySelector('#sc-v3-more')) || trigger.getAttribute('aria-expanded')!=='false')
            throw Error('More dismissal');
          trigger.click();
          await phoneMenu();
        }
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
