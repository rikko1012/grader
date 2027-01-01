/* Narrow the live Top picks pool. No interpolated lines, model fields or unchecked pasted picks. */
(function (W) {
  'use strict';
  const M=W.ScoutMetrics;
  const apps={prizepicks:'PrizePicks',underdog:'Underdog'};
  function create({env,dlg,button,openSheet,e,unavailable,spName,category,preference=()=>0}) {
    const {H,R,C}=env;
    const supported=()=>R.me?.features?.view_build;
    const allows=mode=>Array.isArray(supported())&&supported().length&&['form','board','gaps','community','signals'].includes(mode);
    /* gen-1: Auto-build uses the board's own grades in the newer sports (C.autoBlocked) */
    const newer=r=>R.me?.features?.gen_all===true&&!!R.me.features.new_sports?.[r.sport]&&C.layerLeg?.(r);
    const blocked=r=>(r.slip_ok===false&&!newer(r)&&!C.boardGen?.(r)&&!C.priceZero?.(r))||!!(C.genBlocked||C.autoBlocked||C.gaBlocked)?.(r);
    const choice=(k,v)=>'<option value="'+e(k)+'">'+e(v)+'</option>';
    const select=(title,k,items)=>'<label>'+e(title)+'<select data-pool="'+k+'">'+items.map(([v,t])=>choice(v,t)).join('')+'</select></label>';
    function open(mode,label,offers){
      if(!allows(mode))return;
      const byApp={prizepicks:new Map(),underdog:new Map()};
      for(const r of offers){
        const {offer:o,scout:s,sport}=r,side=M.pick(r), app=o?.platform;
        if(!Object.hasOwn(byApp,app)||!supported().includes(sport)||unavailable(r)||category(r)!=='standard'||
          !side||s.hold||s.chance_withheld||s.letter_held||blocked(r)||!s.read_rev||!o.revision||
          M.chance(r,side,C.serverNow())==null||!Number.isFinite(o.line))continue;
        byApp[app].set(JSON.stringify([sport,o.offer_id]),[sport,o.offer_id,o.revision,s.read_rev,side,o.line]);
      }
      const ids=Object.keys(apps).filter(id=>byApp[id].size>0)
        .sort((a,b)=>Number(b===H.book)-Number(a===H.book)||preference(a)-preference(b)||byApp[b].size-byApp[a].size);
      const title='<h2 id="rx-title">Build from this view</h2><p>'+e(label)+' · '+offers.length+' lines before eligibility checks</p>';
      if(!ids.length){
        openSheet(title+'<p>No open, graded standard lines on PrizePicks or Underdog in this view. Choose a supported sport or adjust your filters.</p>',
          button('close','Back to board','','class="rx-primary"'),'pool');
        return;
      }
      const PRESETS=[
        {id:'2p',label:'2-Pick Power',ud:'2-Pick Std',sub:'All picks hit',size:'2',count:'4',entry:'power'},
        {id:'3f',label:'3-Pick Flex',ud:'3-Pick Flex',sub:'Balanced',size:'3',count:'4',entry:'flex'},
        {id:'4f',label:'4-Pick Flex',ud:'4-Pick Flex',sub:'Higher payout',size:'4',count:'4',entry:'flex'},
        {id:'6f',label:'6-Pick Max',ud:'6-Pick Max',sub:'Big upside',size:'6',count:'2',entry:'flex'}
      ];
      const presetsHtml='<div class="rx-pool-presets" role="group" aria-label="Quick slip presets">'+PRESETS.map(p=>
        '<button type="button" class="rx-pool-preset" data-rx-preset="'+p.id+'" aria-pressed="false"><b>'+e(p.label)+'</b><small>'+e(p.sub)+'</small></button>').join('')+'</div>';
      const body='<div class="rx-pool"><div class="rx-pool-apps">'+ids.map(id=>button('pool-app',e(apps[id])+'<small>'+byApp[id].size+' lines</small>',id)).join('')+
        '</div><p data-pool="sports"></p>'+presetsHtml+'<div class="rx-pool-opts">'+select('Picks per slip','size',[2,3,4,5,6].map(n=>[n,n]))+
        select('Slips','count',[1,2,3,4,5,6,7,8,9,10,11,12].map(n=>[n,n]))+select('Entry','type',[])+
        select('Repeats','repeat',[['none','No repeat props'],['players','No repeat players'],['allow','Allow repeats']])+'</div>'+
        '<div class="rx-pool-detail"><strong>Only lines in this view</strong><p>Uses Grader’s side on standard lines across all pages. One pick per game.<span data-pool="awp"></span> Every slip gets a final check.</p>'+
        '<p>Generated slips replace your last batch. Your open slip stays separate.</p></div><p role="status" data-pool="note"></p></div>';
      openSheet(title+body,button('close','Cancel')+button('pool-run','Generate slips','','class="rx-primary"'),'pool');
      const box=dlg.querySelector('.rx-pool'), run=dlg.querySelector('[data-rx="pool-run"]');
      const el=k=>box.querySelector('[data-pool="'+k+'"]');
      let app,rows,sports,pending=false;
      const present=()=>dlg.open&&box.isConnected;
      function syncPresets(){
        const sz=el('size').value, ct=el('count').value, ty=el('type').value;
        box.querySelectorAll('.rx-pool-preset').forEach(b=>{
          const p=PRESETS.find(x=>x.id===b.dataset.rxPreset);if(!p)return;
          const wantType=p.entry==='power'?(app==='prizepicks'?'power':'standard'):'flex';
          b.setAttribute('aria-pressed',String(sz===p.size&&ct===p.count&&ty===wantType));
          const lbl=b.querySelector('b'), wantLbl=app==='underdog'?p.ud:p.label;
          if(lbl&&lbl.textContent!==wantLbl)lbl.textContent=wantLbl;
        });
      }
      function change(){
        const types=el('type'), previous=types.value;
        const base=(app==='prizepicks'?['power','Power']:['standard','Standard']);
        types.innerHTML=choice(...base)+(+el('size').value>=3?choice('flex','Flex'):'');
        if(previous==='flex'&&types.options.length===2)types.value='flex';
        const tooBig=rows.length>1500||new TextEncoder().encode(JSON.stringify({rows})).length>128*1024;
        const issue=tooBig?'This view is too broad. Refine by sport, grade or stat first.':
          rows.length<+el('size').value?'Too few lines for this slip size. Try fewer picks or a wider view.':'';
        el('note').textContent=issue;run.disabled=!!issue;
        syncPresets();
      }
      function choose(id){
        app=id;rows=[...byApp[app].values()];sports=[...new Set(rows.map(row=>row[0]))];
        box.querySelectorAll('[data-rx="pool-app"]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.rid===app)));
        el('sports').textContent=sports.map(spName).join(' · ');
        el('awp').textContent=sports.includes('cs2')?' Excludes AWPer headshots.':'';
        change();
      }
      box.addEventListener('change',()=>{if(!pending)change();});
      box.addEventListener('click',ev=>{
        if(pending)return;
        const pre=ev.target.closest('.rx-pool-preset');
        if(pre){
          const p=PRESETS.find(x=>x.id===pre.dataset.rxPreset);if(!p)return;
          el('size').value=p.size;el('count').value=p.count;
          change();
          const wantType=p.entry==='power'?(app==='prizepicks'?'power':'standard'):'flex';
          if(el('type').querySelector('option[value="'+wantType+'"]'))el('type').value=wantType;
          syncPresets();
          if(W.ScoutV3&&W.ScoutV3.tick)W.ScoutV3.tick('light');
          return;
        }
        const id=ev.target.closest('[data-rx="pool-app"]')?.dataset.rid;
        if(ids.includes(id))choose(id);
      });
      choose(ids[0]);
      run.addEventListener('click',async()=>{
        if(pending||run.disabled||!present())return;
        const opts={platform:app,count:+el('count').value,size:+el('size').value,entryType:el('type').value,
          mix:'any',games:'spread',noRepeatProps:el('repeat').value!=='allow',noRepeatPlayers:el('repeat').value==='players',
          lines:'standard',research:sports.some(s=>s==='nba'||s==='nfl'),side:'any',awpHs:'out',sports};
        const progress=message=>{if(present())el('note').textContent=message;};
        const busy=on=>{
          pending=on;run.disabled=on;
          box.querySelectorAll('select,button').forEach(b=>b.disabled=on);
          run.textContent=on?'Checking lines…':'Generate slips';
        };
        busy(true);
        try{
          if(await env.buildView(rows,opts,progress,present,label)&&present())dlg.close();
        }catch(err){
          progress(err.status===429?'Too many builds in a minute. Try again shortly.':
            err.status||/Error$/.test(err.name)&&err.name!=='Error'?'Could not verify the lines. Your draft was kept.':err.message);
        }finally{busy(false);}
      });
    }
    return {open,allows};
  }
  W.ScoutResearchBuild={create};
})(window);
