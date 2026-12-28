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
  function fitsTouch(el) {
    const r=el.getBoundingClientRect(), scale=window.visualViewport?.scale||1;
    return Math.min(r.width,r.height)*scale>=44;
  }
  // Report only a fixed check name and numeric geometry to the local test
  // service. No page text or script errors are copied to the CI logs.
  function measured(code,b) {
    const {width,height}=b.getBoundingClientRect(), scale=visualViewport?.scale||1;
    return code+'-'+Math.round(width*scale*10)+'-'+Math.round(height*scale*10);
  }
  async function settledCard() {
    // Scrolling can replace the sticky controls. Measure the current row once
    // the first layout and the two following paint cycles have finished.
    await document.fonts.ready;
    await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
  }
  async function cardLab(player) {
    const lab=await find('#hub-detail > .v3p-tabs3 > button[data-pg-ios]','Line Lab');
    const tabs=lab.previousElementSibling, rect=lab.getBoundingClientRect();
    if(!tabs?.matches('.v3p-tabs3__in[role="tablist"]') || tabs.querySelector('[data-pg-ios]') ||
       lab.parentElement.querySelectorAll('button[data-pg-ios]').length!==1)throw Error('lab-position');
    if(!lab.getAttribute('aria-label')?.includes(player) || lab.hasAttribute('role'))throw Error('lab-name');
    if(!fitsTouch(lab))throw Error(measured('lab-hit',lab));
    if(rect.right>innerWidth+1 || tabs.getBoundingClientRect().right>rect.left+1)throw Error('lab-overlap');
    for(const b of document.querySelectorAll(`#hub-detail .v3p-tabs3__in button,
            #hub-detail .v3p-c2__seg button, #hub-detail .v3p-dock button,
            #hub-detail .v3s-step button, #hub-detail .v3s-step label, #hub-card .v3p-foldbar.is-on button,
            #hub-detail .v3p-picker3 select, #hub-detail [data-hub="detail-line"], #hub-detail [data-hub="open-line"],
            #hub-detail [data-hub="line-target"]`)) {
      if(visible(b) && !fitsTouch(b)) {
        const part=b.closest('.v3p-tabs3__in')?'tab':b.closest('.v3p-c2__seg')?'history':
          b.closest('.v3p-dock')?'dock':b.closest('.v3s-step')?'step':b.closest('.v3p-foldbar')?'fold':
          b.closest('.v3p-picker3')?'picker':'line';
        throw Error(measured(part+'-hit',b));
      }
    }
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
      fitsTouch(buttons[i]))) throw Error('More phone actions');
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
      if(!document.documentElement.hasAttribute('data-app-feel'))throw Error('Web client is not in iPhone mode');
      if([...nav.querySelectorAll('a')].some(b=>visible(b)&&!fitsTouch(b)))throw Error('Small navigation');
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
        await settledCard();
        const study=await cardLab(player);
        await mark('card-controls');
        if(scenario==='lab'){
          study.click();
          await wait(470);
        }
      }else if(scenario==='options'){
        (await find('.sc-v3-tabs [data-v3="more"]')).click();
        await phoneMenu();
        (await find('#sc-v3-more button[data-pg-ios]','iPhone options')).click();
        await wait(550);
        if(document.querySelector('#sc-v3-more')?.hidden!==true)throw Error('Covered iPhone options');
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
          // A real sheet stays mounted during dismissal. It must still close,
          // clear aria-expanded, and reopen with both phone actions present.
          // Observe the transition after the app's mutation observer has
          // made its closing sheet visible for the last few animation frames.
          await new Promise(resolve=>requestAnimationFrame(resolve));
          for(let n=0;n<45 && (visible(scrim)||visible(document.querySelector('#sc-v3-more')));n++)await wait(30);
          const trigger=await find('.sc-v3-tabs [data-v3="more"]');
          if(visible(scrim) || visible(document.querySelector('#sc-v3-more')) || trigger.getAttribute('aria-expanded')!=='false')
            throw Error('More dismissal '+[scrim.hidden,visible(scrim),document.querySelector('#sc-v3-more')?.hidden,trigger.getAttribute('aria-expanded')]);
          trigger.click();
          await phoneMenu();
        }
      }else if(scenario==='tools'||scenario==='potd'){
        location.hash=scenario==='tools'?'#/tools':'#/tools?v3=potd';
      }
      await wait(650);
      const dock=document.querySelector('html.v3p-dock-on #hub-detail>.v3p-dock:not(.is-view)');
      if(visible(dock)){
        const r=dock.getBoundingClientRect();
        for(const button of dock.querySelectorAll('button')){
          if(!visible(button))continue;
          const b=button.getBoundingClientRect();
          if(b.top<r.top-1 || b.bottom>r.bottom+1 || b.right>r.right+1 || b.left<r.left-1)
            throw Error('Player action cut off by dock');
        }
      }
      if(document.activeElement?.matches('button,a,#hub-card-title'))document.activeElement.blur();
      if(!document.querySelector('.sc-brand__mark img')?.naturalWidth) throw Error('App logo');
      if(document.documentElement.scrollWidth>window.innerWidth+2) throw Error('Page overflow');
      await mark("ready");
    }catch(e){
      const msg=String(e.message);
      const fixed={'Last research tab is covered':'research-tab','Player action cut off by dock':'dock-clip',
                   'App logo':'logo','Page overflow':'overflow','Small navigation':'nav-hit'};
      const problem=/^(?:lab-(?:name|overlap|position)|(?:lab|tab|history|dock|step|fold|picker|line)-hit-\d+-\d+)$/.test(msg)
        ?msg:(Object.prototype.hasOwnProperty.call(fixed,msg)?fixed[msg]:'element');
      await mark('error-'+problem);
      await mark("failed");console.warn("Test did not find",msg);
    }
  }
  window.addEventListener('load',exercise,{once:true});
})();
