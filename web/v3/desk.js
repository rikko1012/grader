/* Single open sport. The hub owns board scheduling and member permissions. */
(function(w,d){
  'use strict';
  const T=w.ScoutV3?.tools,B=w.GraderBoard,U=w.PGDeskUI;
  if(!T||!B||!U||!w.PGDeskMarkets||!w.PGDeskDFS)return;
  const {e,icon,button,toggle,select,sportLabel,empty,when}=U;
  const names={odds:'Odds',arbs:'Arbitrage',outliers:'Outliers',pickem:'Pick’em',dfs:'DFS',changes:'Changes'};
  const labels=Object.keys(names),dfsSports=['nba','nfl','nhl','cbb','cfb'];
  const preferences={format:['us','decimal','implied','cents'],zone:['local','America/New_York','America/Chicago','America/Denver','America/Los_Angeles','UTC'],
    method:['multiplicative','additive','power','shin','worst'],refresh:['60','30','15','0']};
  const settings=Object.fromEntries(Object.entries(preferences).map(([key,values])=>{
    let old;
    try{old=localStorage.getItem('pgdesk.v1.'+key);}catch{}
    return [key,values.includes(old)?old:values[0]];
  }));
  const S={panel:'odds',sport:null,data:null,cfg:null,settings,notice:'',error:'',pop:'',loading:false,initial:true,
    sports:[],request:0,games:null,gameStatus:'',panelOpen:false,nextRefresh:0,board:null,closing:false};
  const watch=w.PGDeskWatch.create();
  let sec,root,lastRoute,sequence=0,timer=0,noticeTimer=0,abort,delta=0,anchorTime=0,anchorWall=0;
  const active=()=>!!root?.isConnected&&sec&&!sec.hidden&&root===sec.firstElementChild&&!S.closing;
  function now(){return anchorTime?Math.max(Date.now()+delta,anchorTime+(performance.now()-anchorWall)):Date.now();}
  const url=(p,s)=>'/#/tools?v3='+(p==='dfs'?'dfs':'markets&panel='+p)+'&lg='+encodeURIComponent(s);
  const ctx={S,now,active,draw,navigate,refresh,notify,next,loadGames,gameCheck,checkGames,
    openURL(href,replace=false){T.open(href,replace);},showCard,showDrawer,hideDrawer,fragment,changePanel,
    deny(){stop();M.release(true);F.release(true);S.retry=4;S.error='Access could not be confirmed. Check your sign-in and retry.';draw();},
    patch(changed){Object.assign(S,changed);draw();}};
  const M=w.PGDeskMarkets(ctx),F=w.PGDeskDFS(ctx),L=w.PGDeskLive(ctx);
  const inPlay=()=>S.panel==='live';
  const allowedPanel=p=>p==='live'||labels.includes(p);
  function notify(message){
    S.notice=message;
    const box=root?.querySelector('.pgd-alert');
    if(box)box.textContent=message;
    clearTimeout(noticeTimer);
    noticeTimer=setTimeout(()=>{S.notice='';const b=root?.querySelector('.pgd-alert');if(b)b.textContent='';},4700);
  }
  function showCard(key,rev){
    if(!active()||!S.data||!rev||!B.deskOpen(key,rev)){notify('The offer changed. Refresh to see its latest line.');return;}
    hideDrawer();
  }
  function changePanel(id){if(labels.includes(id))navigate(id,S.sport);}
  function navigate(p,s,replace=false){
    if(!allowedPanel(p)||!S.sports.includes(s))return;
    const selected=p==='dfs'&&!dfsSports.includes(s)?dfsSports.find(x=>S.sports.includes(x)):s;
    if(selected)T.open(url(p,selected),replace);
  }
  function fragment(selector,html){const target=root?.querySelector(selector);if(target)target.innerHTML=html;}
  let beforeDrawer=null;
  function hideDrawer(redraw=true){
    S.panelOpen=false;
    if(redraw)draw();
    if(beforeDrawer&&active()){
      const target=Array.from(root.querySelectorAll('[data-desk]')).find(el=>el.dataset.desk===beforeDrawer[0]&&el.dataset.key===beforeDrawer[1]);
      target?.focus({preventScroll:true});
    }
    beforeDrawer=null;
  }
  function showDrawer(act,key){
    beforeDrawer=[act,String(key)];
    S.panelOpen=true;S.pop='';draw();
    const view=root?.querySelector('.pgd-overlay');
    if(view){const focusBox=view.querySelector('.pgd-focus');if(focusBox)focusBox.scrollTop=0;view.querySelector('.pgd-sheet-top [data-desk="hide"]')?.focus({preventScroll:true});}
  }
  function nav(){
    const opts=S.sports.filter(s=>S.panel!=='dfs'||dfsSports.includes(s));
    return '<header class="pgd-header"><div class="pgd-title"><h1>Market Desk</h1>'+
      (S.data?'<small class="pgd-updated" title="Last successful board check"><span class="pgd-signal'+(S.error?' is-old':'')+'"></span>'+
         (S.loading?'Checking':S.error?'Check failed':e(when(S.data.now,settings.zone,'clock')))+'</small>':'')+
      '</div><div class="pgd-quick">'+select('sport',opts.map(s=>[s,sportLabel(s)]),S.sport,'Sport','pgd-sport')+
      button('refresh',icon('refresh',18),'Refresh '+sportLabel(S.sport)+' prices','','pgd-icon'+(S.loading?' is-spinning':''),S.loading?'disabled':'')+
      toggle('settings',icon('gear',18),S.pop==='settings','Desk settings','','pgd-icon')+'</div></header>'+
      '<nav class="pgd-nav" aria-label="Market Desk">'+labels.filter(k=>k!=='dfs'||S.sports.some(s=>dfsSports.includes(s))).map(p=>
      '<a href="'+e(url(p,p==='dfs'&&!dfsSports.includes(S.sport)?dfsSports.find(s=>S.sports.includes(s)):S.sport))+'" data-tab="'+p+'"'+(p===S.panel||(p==='odds'&&inPlay())?' aria-current="page"':'')+'>'+icon(p,16)+e(names[p])+'</a>').join('')+'</nav>';
  }
  function sources(){
    if(!S.data)return '';
    const t=now(),books=new Map();
    for(const g of S.data.groups)for(const q of g.quotes){
      if(q.until<=t)continue;
      let x=books.get(q.book);
      if(!x){x={q,count:0,latest:0,recent:0};books.set(q.book,x);}
      x.count++;
      if(!q.unconfirmed){
        x.latest=Math.max(x.latest,q.seen);
        if(t-q.seen<S.cfg.arbMs)x.recent++;
      }
    }
    const rows=[...books.values()].sort((a,b)=>b.count-a.count||a.q.label.localeCompare(b.q.label));
    if(!rows.length)return '';
    const list=rows.map(({q,count,latest,recent})=>{
      const kind=q.kind==='pickem'?'Pick’em':q.kind==='exchange'?'Exchange':S.cfg.books[q.book]?.compareOnly?'Reference':'Sportsbook';
      return '<div class="pgd-audit-line"><div>'+U.bookmaker(q)+'<small>'+kind+'</small></div>'+
        '<b>'+U.num(count,0)+'</b><b>'+U.num(recent,0)+'</b><span>'+e(latest?U.ago(t,latest):'Pending')+'</span></div>';
    }).join('');
    return '<details class="pgd-sources"><summary>Sources for '+e(sportLabel(S.sport))+' · '+rows.length+' '+icon('down')+'</summary>'+
      '<div class="pgd-audit-line"><span>Provider</span><span>Lines</span><span>Under '+U.num(S.cfg.arbMs/60000,0)+'m</span><span>Latest</span></div>'+list+
      '<p class="pgd-note">One line per app, player, stat, period and number before filters. A recent check on one line doesn’t renew the rest. Exchanges show asks. Arbitrage also requires matching rules and independent books.</p></details>';
  }
  function options(){
    const sel=(k,label,rows)=>'<div class="pgd-setting"><span>'+label+'</span>'+select(k,rows,settings[k],label)+'</div>';
    return '<section class="pgd-settings pgd-card"><div class="pgd-line"><h2>Desk settings</h2>'+button('settings',icon('close'),'Close settings','','pgd-icon')+'</div>'+
      '<div class="pgd-settings-grid">'+sel('format','Odds format',[['us','American'],['decimal','Decimal'],['implied','Implied %'],['cents','Implied cents']])+
      sel('zone','Times',preferences.zone.map((z,i)=>[z,['Device time','Eastern','Central','Mountain','Pacific','UTC'][i]]))+
      sel('method','Remove margin',[['multiplicative','Proportional'],['additive','Additive'],['shin','Shin'],['power','Power'],['worst','Worst case']])+
      sel('refresh','Check board',[['60','Every minute'],['30','Every 30 seconds'],['15','Every 15 seconds'],['0','Manually']])+'</div>'+
      '<p class="pgd-note">Settings stay on this device. Refresh checks the selected sport. Every price keeps its own source time and expires independently.</p>'+sources()+'</section>';
  }
  function keepSearch(input,html){
    // Removing a focused field closes the iOS keyboard and cancels IME
    // composition. Patch around the field, never detach its ancestor chain.
    if(input?.type!=='search'||S.panelOpen)return false;
    const shell=d.createElement('template');
    shell.innerHTML=html;
    const next=shell.content.querySelector('input[type=search]');
    if(!next||next.dataset.field!==input.dataset.field||next.value!==input.value||
        next.placeholder!==input.placeholder)return false;
    return keepPath(input.closest('.pgd-search'),next.closest('.pgd-search'),shell);
  }
  // A native chooser holds the actual input while an earlier build can
  // finish and redraw. Keep only this enabled salary picker in this context.
  // Refresh its siblings normally, including expiries and disabled exports.
  function keepSalaryPicker(html){
    if(S.panel!=='dfs'||!html.includes('data-picker='))return false;
    const selector='.pgd-import input[type=file][data-field=file][data-picker]:enabled';
    const input=root.querySelector(selector);
    if(!input)return false;
    const shell=d.createElement('template');
    shell.innerHTML=html;
    const next=shell.content.querySelector(selector);
    if(!next||next.dataset.picker!==input.dataset.picker)return false;
    return keepPath(input,next,shell);
  }
  function keepPath(a,b,shell){
    const chain=[];
    while(a&&b&&a!==root&&b!==shell.content){
      if(a.tagName!==b.tagName||a.className!==b.className)return false;
      chain.push([a,b]);a=a.parentNode;b=b.parentNode;
    }
    if(a!==root||b!==shell.content)return false;
    for(const [live,newer] of chain){
      const before=[],after=[];
      for(let node=newer.previousSibling;node;node=node.previousSibling)before.unshift(node);
      for(let node=newer.nextSibling;node;node=node.nextSibling)after.push(node);
      while(live.previousSibling)live.previousSibling.remove();
      while(live.nextSibling)live.nextSibling.remove();
      live.before(...before);live.after(...after);
    }
    return true;
  }
  function draw(){
    if(!active())return;
    const old=root.contains(d.activeElement)?d.activeElement:null;
    const previousForm=root.querySelector('.pgd-custom');
    const expanded=Array.from(root.querySelectorAll('details[open]'),el=>el.querySelector('summary')?.textContent);
    const focus=old&&[old.dataset.field,old.dataset.desk,old.dataset.key],cursor=old&&old.tagName==='INPUT'?[old.selectionStart,old.selectionEnd]:null;
    const offsets=new Map(Array.from(root.querySelectorAll('[data-scroll]'),el=>[el.dataset.scroll,[el.scrollLeft,el.scrollTop]]));
    const t=now();
    if(S.cfg)S.cfg.now=t;
    const has=!!S.data;
    let content;
    if(inPlay())content=L.view();
    else if(has)content=(S.panel==='dfs'?F:M).view();
    else if(S.error)content=empty('Board unavailable',S.error,button('refresh','Try again','','','pgd-primary'));
    else content='<section class="pgd-loading" role="status"><span>Checking '+e(sportLabel(S.sport))+' lines…</span>'+('<i></i>'.repeat(5))+'</section>';
    // WebKit drops the scroll position synchronously when a long view is replaced.
    const host=root.closest('#hub-center'),hostY=host?.scrollTop;
    const html=nav()+L.nav()+(S.pop==='settings'?options():'')+(has&&S.error?'<p class="pgd-warn" role="status">'+e(S.error)+'</p>':'')+
      '<div class="pgd-alert" role="status">'+e(S.notice)+'</div>'+content;
    const kept=keepSearch(old,html);
    if(!kept&&!keepSalaryPicker(html))root.innerHTML=html;
    const newForm=root.querySelector('.pgd-custom');
    if(previousForm&&newForm&&previousForm.parentElement?.dataset.slate===newForm.parentElement?.dataset.slate){
      for(const el of newForm.querySelectorAll('input[name]')){
        const source=previousForm.elements.namedItem(el.name);
        if(source)el.value=source.value;
        if(old===source){el.focus({preventScroll:true});if(cursor?.[0]!=null&&el.setSelectionRange)el.setSelectionRange(...cursor);}
      }
    }
    if(expanded.length)for(const el of root.querySelectorAll('details'))if(expanded.includes(el.querySelector('summary')?.textContent))el.open=true;
    if(host&&host.scrollTop!==hostY)host.scrollTop=hostY;
    for(const el of root.querySelectorAll('[data-scroll]')){
      const off=offsets.get(el.dataset.scroll);
      if(off){el.scrollLeft=off[0];el.scrollTop=off[1];}
    }
    const navTab=root.querySelector('.pgd-nav a[aria-current]'),navBox=navTab?.parentElement;
    if(navTab&&navBox)navBox.scrollLeft=Math.max(0,navTab.offsetLeft-navBox.offsetLeft-(navBox.clientWidth-navTab.clientWidth)/2);
    const rung=root.querySelector('.pgd-rung.is-on'),track=rung?.parentElement;
    if(track&&track.clientWidth&&track.scrollWidth>track.clientWidth){
      const a=track.getBoundingClientRect(),b=rung.getBoundingClientRect();
      if(b.left<a.left||b.right>a.right)track.scrollLeft+=(b.left+b.right-a.left-a.right)/2;
    }
    if(!kept&&focus&&(focus[0]||focus[1])){
      const next=Array.from(root.querySelectorAll('[data-field],[data-desk]')).find(el=>el.dataset.field===focus[0]&&el.dataset.desk===focus[1]&&el.dataset.key===focus[2]);
      if(next){
        next.focus({preventScroll:true});
        if(cursor&&cursor[0]!=null&&next.setSelectionRange)try{next.setSelectionRange(...cursor);}catch{}
      }
    }
  }
  function next(){
    clearTimeout(timer);
    if(!active()||d.hidden)return;
    const t=now(),auto=S.nextRefresh>0&&!S.loading?S.nextRefresh:Infinity;
    const until=inPlay()?L.expiry():Math.min(S.data?.expires??Infinity,F.expiry(),M.expiry(),S.gameUntil??Infinity,auto,emptyPriceCheck(t));
    if(Number.isFinite(until))timer=setTimeout(tick,Math.max(80,Math.min(until-t+5,60000)));
  }
  function tick(){
    if(!active()||d.hidden)return;
    const t=now();
    if(inPlay()){L.tick(t);next();return;}
    if(S.data&&Math.min(S.data.expires,S.gameUntil||Infinity,F.expiry(),M.expiry())<=t){
      if(S.data.expires<=t)install(S.board,S.cfg,t,false);
      if(S.gameUntil<=t)readGames(t);
      M.expire(t);F.expire(t);draw();
    }
    if(S.nextRefresh>0&&S.nextRefresh<=t&&!S.loading)refresh(true);
    else if(emptyPriceCheck(t)<=t){emptyAt=Infinity;checkGames();}
    else next();
  }
  function install(board,cfg,t,fresh){
    cfg.now=t;
    const data=w.PGDeskData.build(board,cfg);
    if(fresh){
      if(['nba','nfl'].includes(cfg.sport)&&(!Array.isArray(cfg.receipts?.groups)||cfg.receipts?.pending)){
        // Never interpret failed or skipped reads as thousands of price moves.
        watch.clear();S.changes=null;
      }else S.changes=watch.update(data.groups,t,data.paused,data.sport);
    }
    else data.now=S.data.now;
    S.cfg=cfg;S.data=data;S.board=board;
    M.reconcile(fresh);F.reconcile(fresh);
  }
  function readGames(t){
    S.games=w.PGDeskGames.data(S.sport,S.gameRaw,t,[...S.board.recs.values()]).games;
    let end=Infinity;
    for(const g of S.games)for(const m of g.markets)for(const q of m.quotes)if(q.until>t)end=Math.min(end,q.until,g.start);
    S.gameUntil=end;
  }
  let gameSeq=0;
  // A persistent, visible Games view may ask the same queue used by a
  // player card for one missing receipt. Wait through quick tab changes,
  // obey manual mode and retain the shared two-minute cooldown.
  let emptyAt=Infinity;
  function emptyPriceCheck(t){
    if(S.settings.refresh==='0'||S.panel!=='odds'||!S.data?.games?.size||d.hidden||S.pop||
       S.panelOpen||gameCheck()!==0)return emptyAt=Infinity;
    if(!Number.isFinite(emptyAt))emptyAt=t+4000;
    return emptyAt;
  }
  const checkAgain=new Map();
  let checking=0;
  function gameCheck(){
    const shared=w.ScoutV3?.teamPrices,s=S.sport;
    if(!active()||S.loading||!M.wantsGames()||S.gameStatus!=='ready'||S.games?.length||
       S.gameRaw?.sport!==s||!S.gameRaw.events||Array.isArray(S.gameRaw.events)||
       typeof S.gameRaw.events!=='object'||S.gameRaw.error||
       w.PGDeskGames.path(s)!=='/api/upgrade/research-games?sport='+s||
       !w.scoutTeamRead||!shared?.read||shared.paused()||!B.sports().includes(s))return null;
    if(checking)return Infinity;
    const retry=checkAgain.get(s)||0;
    return retry>now()?retry:0;
  }
  async function checkGames(){
    if(d.hidden||S.loading||gameCheck()!==0)return;
    const seq=++gameSeq,s=S.sport,shared=w.ScoutV3.teamPrices;
    const wanted=()=>seq===gameSeq&&active()&&!d.hidden&&M.wantsGames()&&S.sport===s&&
      !shared.paused()&&B.sports().includes(s);
    emptyAt=Infinity;checking=seq;checkAgain.set(s,now()+120000);
    S.gameStatus='loading';draw();
    try{
      const doc=await shared.read(s,wanted);
      if(!wanted())return;
      if(!doc||doc.sport!==s||shared.get(s)?.doc!==doc)throw Error('Team prices');
      S.gameRaw=doc;readGames(now());S.gameStatus='ready';
    }catch{
      if(wanted()){S.gameRaw=null;S.games=[];S.gameUntil=Infinity;S.gameStatus='failed';}
    }finally{
      if(checking===seq)checking=0;
      if(seq===gameSeq&&S.gameStatus==='loading')S.gameStatus='ready';
      if(active()&&M.wantsGames()){draw();next();}
    }
  }
  async function loadGames(){
    if(!active()||!S.board||S.gameStatus==='loading')return;
    const seq=++gameSeq,path=w.PGDeskGames.path(S.sport);
    if(!path){S.gameStatus='ready';S.games=[];draw();return;}
    S.gameStatus='loading';draw();
    let tm;
    try{
      let body;
      if(path.startsWith('/api/upgrade/'))body=await B.deskGames(path);
      else{
        if(!/^\/api\/(?:moneyline-games\?league=(?:lol|soccer|tennis)|moneylines)$/.test(path))throw Error('Invalid path');
        const controller=new AbortController();abort=controller;
        tm=setTimeout(()=>controller.abort(),12000);
        const res=await fetch(path,{credentials:'same-origin',redirect:'error',cache:'no-store',signal:controller.signal});
        if(!res.ok)throw Error('Game prices');
        body=await res.json();
      }
      if(seq!==gameSeq||!active())return;
      S.gameRaw=body;readGames(now());S.gameStatus='ready';
    }catch{
      if(seq!==gameSeq||!active())return;
      S.gameStatus='failed';S.gameRaw=null;S.games=[];S.gameUntil=Infinity;
    }finally{
      clearTimeout(tm);
      if(seq===gameSeq&&active()){draw();next();}
    }
  }
  function syncClock(stamp,sent,wallSent){
    const wall=Date.now(),elapsed=Math.max(performance.now()-sent,wall-wallSent);
    const estimate=stamp+elapsed,site=w.scoutNow?.();
    // Before its first valid Date header, scoutNow can be device time.
    // Require agreement with the signed-in clock, never rewind it.
    const t=Math.max(anchorTime?now():0,estimate,Number.isFinite(site)&&Math.abs(site-estimate)<=2000?site:0);
    anchorTime=t;delta=t-wall;anchorWall=performance.now();
    return t;
  }
  async function liveCheck(){
    const seq=++sequence, query=L.token();
    S.loading=true;draw();next();
    const sent=performance.now(),wallSent=Date.now();
    try{
      const body=await B.deskGames('/api/upgrade/desk'+query);
      if(!active()||seq!==sequence||!inPlay()||query!==L.token())return;
      if(!Number.isSafeInteger(body?.now)||body.now<1||body.sport!==S.sport)throw Error('No clock');
      L.install(body,syncClock(body.now,sent,wallSent));
    }catch(err){
      if(!active()||seq!==sequence||!inPlay())return;
      if([401,403,409].includes(err.status)){M.release(true);F.release(true);L.release();}
      L.failedRead(err);
    }finally{
      if(active()&&seq===sequence&&inPlay()){S.loading=false;draw();next();}
    }
  }
  async function refresh(force=false){
    if(!active()||S.loading||!S.sport)return;
    if(inPlay())return liveCheck();
    const seq=++sequence,s=S.sport;S.loading=true;
    let retryWait=0,previewTimer;
    draw();
    try{
      // Start before either request. A slow board or delayed settings reply
      // must not extend a price past its original deadline.
      const sent=performance.now(),wallSent=Date.now();
      const [board,cfg]=await Promise.all([B.desk(s,force),B.deskRules(s)]);
      if(!active()||seq!==sequence)return;
      if(cfg.sport!==s||!Number.isFinite(cfg.now)||!(board.recs instanceof Map))throw Error('Board');
      if(['nba','nfl'].includes(s)&&!M.wantsGames()){
        // On an initial slow sportsbook response, the authenticated board
        // already contains the pick'em and player research. Display it while
        // the receipt queue runs. Never publish a quote move from a
        // provisional generation or discard a previous good generation here.
        if(!S.data&&(S.panel==='dfs'||S.panel==='pickem'))previewTimer=setTimeout(()=>{
          if(!active()||seq!==sequence||S.data||!S.loading||d.hidden||
              !['dfs','pickem'].includes(S.panel))return;
          const early={...cfg,receipts:{pending:true}};
          const t=syncClock(cfg.now,sent,wallSent);
          try{
            install(board,early,t,true);
            draw();next();
          }catch{ /* A complete receipt is still underway. */ }
        },230);
        try{
          const data=await B.deskGames('/api/upgrade/desk-prices?sport='+s);
          cfg.receipts=data?.v===1&&data.sport===s?data:{pending:true};
        }catch(err){
          if([401,403,409].includes(err.status))throw err;
          cfg.receipts={pending:true};
        }
        if(!active()||seq!==sequence)return;
      }
      const t=syncClock(cfg.now,sent,wallSent);
      S.error='';S.retry=0;
      install(board,cfg,t,true);
      if(M.wantsGames())loadGames();
    }catch(err){
      if(!active()||seq!==sequence)return;
      S.retry=Math.min(12,(S.retry||0)+1);
      // A transient outage is not a reason to strand an open screen. Stop
      // at a minute between visible retries, and never retry auth or a
      // permanent unsupported route. HTTP 429 gets at least one minute.
      const transient=!err.status||[408,425,429].includes(err.status)||err.status>=500;
      if(transient&&(S.retry<=3||settings.refresh!=='0')){
        retryWait=err.status===429?60000:Math.min(60000,2000*2**(S.retry-1));
        if(S.retry>1)retryWait+=Math.round(Math.random()*700);
      }
      S.error=retryWait?'Rechecking the board automatically.':'The board is unavailable. Check again shortly.';
      if([401,403,409].includes(err.status)){
        // The shell alone decides whether the member changed or signed out.
        // A route-specific denial must clear all private state but be recoverable.
        S.data=S.board=S.games=S.gameRaw=S.changes=S.cfg=null;
        S.gameStatus='';S.gameUntil=Infinity;gameSeq++;abort?.abort();watch.clear();
        S.pop=S.notice='';S.panelOpen=false;beforeDrawer=null;
        M.release(true);F.release(true);
        S.error='Access could not be confirmed. Check your sign-in and retry.';
        S.retry=4;return;
      }
      if(S.data){
        S.error=retryWait?'Prices cleared. Rechecking automatically.':'Refresh failed. Recheck the board before comparing prices.';
        S.data=S.board=S.games=S.gameRaw=S.changes=S.cfg=null;
        S.gameUntil=Infinity;S.gameStatus='';gameSeq++;abort?.abort();watch.clear();
        S.panelOpen=false;beforeDrawer=null;M.release();
        if(transient&&S.panel==='dfs')F.boardOutage();
        else F.release(false);
      }
    }finally{
      clearTimeout(previewTimer);
      if(seq===sequence&&active()){
        S.loading=false;
        S.nextRefresh=S.error?(retryWait?now()+retryWait:0):settings.refresh!=='0'?now()+Number(settings.refresh)*1000:0;
        draw();next();
      }
    }
  }
  function click(ev){
    const el=ev.target.closest('[data-desk]');
    if(!active()||!el||!root.contains(el)||el.disabled)return;
    if(S.notice){S.notice='';clearTimeout(noticeTimer);const n=root.querySelector('.pgd-alert');if(n)n.textContent='';}
    const k=el.dataset.desk,key=el.dataset.key;
    if(k==='timing'&&['live','odds'].includes(key))return navigate(key,S.sport);
    if(k==='refresh')return refresh(true);
    if(k==='hide')return hideDrawer();
    if(k==='settings'){S.pop=S.pop==='settings'?'':'settings';S.panelOpen=false;draw();return;}
    if(inPlay()){L.act(k,key);next();return;}
    if(S.data){
      const t=now();S.cfg.now=t;
      if(Math.min(S.data.expires,F.expiry(),M.expiry(),S.gameUntil??Infinity)<=t){
        tick();notify('Prices just updated. Check the current row.');return;
      }
      (S.panel==='dfs'?F:M).act(k,key,el);next();
    }
  }
  function change(ev){
    const el=ev.target,k=el.dataset.field;
    if(!k||!active())return;
    if(k==='sport')return navigate(S.panel,el.value);
    if(Object.hasOwn(preferences,k)&&preferences[k].includes(el.value)){
      settings[k]=el.value;
      try{localStorage.setItem('pgdesk.v1.'+k,el.value);}catch{}
      if(k==='refresh')S.nextRefresh=el.value!=='0'?now()+Number(el.value)*1000:0;
      draw();next();return;
    }
    if(inPlay()){L.field(k,el.value);next();return;}
    if(S.data){(S.panel==='dfs'?F:M).field(k,el.value,el);next();}
  }
  function input(ev){
    if(active()&&inPlay()&&ev.target.dataset.field==='live-find')return change(ev);
    if(!active()||!ev.target.dataset.field||!S.data)return;
    if(S.panel==='pickem'&&/^(?:gross|tier[0-8])$/.test(ev.target.dataset.field))return change(ev);
    if(ev.target.dataset.field==='fdTime'&&S.panel==='dfs')return F.field('fdTime',ev.target.value,ev.target);
    if(ev.target.type!=='search')return;
    (S.panel==='dfs'?F:M).field(ev.target.dataset.field,ev.target.value,ev.target);
  }
  function keyboard(ev){
    if(ev.key==='Escape'){
      if(S.panelOpen)hideDrawer();else if(S.pop){S.pop='';draw();}
    }else if(ev.key==='Tab'&&S.panelOpen){
      const items=Array.from(root.querySelectorAll('.pgd-overlay :is(button:not(:disabled),select,input,a[href])')).filter(el=>el.tabIndex>=0&&el.getClientRects().length>0);
      const first=items[0],last=items[items.length-1];
      if(first&&last&&((ev.shiftKey&&d.activeElement===first)||(!ev.shiftKey&&d.activeElement===last))){
        ev.preventDefault();(ev.shiftKey?last:first).focus();
      }
    }
  }
  function stop(){
    emptyAt=Infinity;sequence++;gameSeq++;abort?.abort();clearTimeout(timer);clearTimeout(noticeTimer);watch.clear();
    S.board=S.data=S.games=S.gameRaw=S.cfg=null;S.loading=false;S.pop=S.error=S.gameStatus=S.notice='';
    S.gameUntil=Infinity;S.retry=0;S.panelOpen=false;S.nextRefresh=0;S.changes=null;beforeDrawer=null;
    M.release();F.release(false);L.release();lastRoute='';
  }
  function leave(){
    if(!root)return;
    stop();root.remove();root=null;sec=null;
  }
  function end(){S.closing=true;leave();F.release(true);M.release(true);}
  function open(target,q){
    if(S.closing)return;
    const p=q.get('v3')==='dfs'?'dfs':allowedPanel(q.get('panel'))?q.get('panel'):'odds';
    const allowed=B.sports(),sports=Object.keys(U.sportNames).filter(k=>allowed.includes(k));
    const list=p==='dfs'?sports.filter(s=>dfsSports.includes(s)):sports;
    const league=B.deskSport?.();
    const sport=list.includes(q.get('lg'))?q.get('lg'):list.includes(league)?league:list.includes(S.sport)?S.sport:list[0];
    if(!sport){leave();target.innerHTML=empty('No eligible sport','Go back to the board to see available leagues.');return;}
    const explicit=q.getAll('lg').length===1&&q.get('lg')===sport&&q.getAll('event').length===1&&q.getAll('start').length===1;
    if(!q.has('lg')&&!q.has('event')){
      q.set('lg',sport);
      history.replaceState(history.state,'',location.pathname+location.search+'#/tools?'+q.toString());
    }
    const route=p!=='odds'?null:q.has('event')?{event:q.get('event'),start:q.get('start'),explicit}:q.get('scope')==='games'?{games:true}:{};
    const mark=JSON.stringify([p,sport,route]);
    if(active()&&lastRoute===mark)return;
    if(!root?.isConnected||sec!==target){
      if(root)leave();sec=target;root=d.createElement('div');root.className='pgd';
      target.replaceChildren(root);
      root.addEventListener('submit',ev=>{
        ev.preventDefault();
        if(!active()||S.panel!=='dfs'||!S.data||!ev.target.matches('form.pgd-custom'))return;
        F.custom(new FormData(ev.target));next();
      });
      root.addEventListener('click',click);root.addEventListener('change',change);root.addEventListener('input',input);root.addEventListener('keydown',keyboard);
    }
    const reset=S.sport!==sport||!S.data||p==='live'||inPlay();
    if(reset)stop();
    S.sports=sports;S.sport=sport;S.panel=p;lastRoute=mark;S.pop='';S.panelOpen=false;
    M.route(route);
    if(!reset){const host=root.closest('#hub-center');if(host)host.scrollTop=0;}
    if(reset)refresh(false);
    else{
      M.activate();F.activate();draw();tick();
      if(!M.wantsGames()&&['nba','nfl'].includes(sport)&&!S.cfg?.receipts)refresh(false);
    }
  }
  T.markets=T.dfs=open;T.leaveDesk=leave;
  d.addEventListener('scout:session-ended',end);
  d.addEventListener('scout:account-changed',end);
  d.addEventListener('visibilitychange',()=>{
    if(!active())return;
    if(d.hidden){emptyAt=Infinity;clearTimeout(timer);return;}
    tick();
    if(S.panel==='dfs'&&S.data&&!S.loading)F.resume();
  });
  w.addEventListener('pagehide',ev=>{if(root)leave();if(!ev.persisted)F.release(true);});
  w.addEventListener('pageshow',ev=>{if(ev.persisted&&!S.closing)T.sync();});
})(window,document);
