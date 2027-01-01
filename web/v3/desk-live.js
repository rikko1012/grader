/* In-play is independent of the pregame board. Provider event, clock and
   settlement are a unit. No cross-book bets or inferred chances. */
(function(w){
  'use strict';
  const U=w.PGDeskUI;
  const {e,icon,button,toggle,select,when,sportLabel,empty,search,odds,num,short}=U;
  const titles={polymarket:'Polymarket',kalshi:'Kalshi'};
  const categories={winner:'Winner',player:'Player props',spread:'Spreads',total:'Totals',other:'More markets'};
  const cash=p=>Number((p*100).toFixed(2))+'¢';
  const key=g=>[g.source,g.id].join('/');
  const quoteKey=(g,m)=>JSON.stringify([key(g),g.start,m.id,m.title,m.kind,...m.sides.map(x=>x.label)]);
  const validClock=n=>Number.isSafeInteger(n)&&n>0;
  const safe=(s,max=175)=>typeof s==='string'&&s.trim()&&s.length<=max;
  const source=(g)=>e(titles[g.source]);
  const receipt=(t,zone)=>e(when(t,zone,'clock'));
  const cleanScore=s=>e(s.replace(/^(\d+)\s*[-:]\s*(\d+)$/,'$1 : $2'));
  const side=s=>safe(s?.label)&&Number.isFinite(s?.ask)&&Number.isFinite(s?.bid)&&0<s.bid&&s.bid<s.ask&&s.ask<1&&Number.isFinite(s.size)&&s.size>0;
  function validMarket(m,g,t) {
    return m&&safe(m.id)&&safe(m.title)&&Object.hasOwn(categories,m.kind)&&
      validClock(m.seen)&&validClock(m.until)&&m.seen<=t+4000&&m.seen>=g.start&&
      m.until>t&&m.until>m.seen&&m.until<=g.until&&m.until-m.seen<=(g.source==='kalshi'?12000:25000)&&
      Array.isArray(m.sides)&&m.sides.length===2&&m.sides.every(side)&&m.sides[0].label!==m.sides[1].label;
  }
  function validGame(g,t,id){
    return g&&g.source===id&&safe(g.title)&&safe(g.id)&&safe(g.score,100)&&Array.isArray(g.markets)&&
      validClock(g.start)&&g.start<=t&&validClock(g.stamp)&&g.start<=g.stamp&&g.stamp<=t+4000&&validClock(g.until)&&g.until>t&&
      g.until>=g.stamp&&g.until-g.stamp<=(id==='kalshi'?45000:90000);
  }
  function verified(sources,t){
    const seen=new Set(),games=[];
    for(const src of sources){
      if(src.state==='failed')continue;
      for(const g of src.games){
        if(!validGame(g,t,src.source)||seen.has(key(g)))continue;
        seen.add(key(g));
        const ids=new Set(),markets=[];
        for(const m of g.markets){
          if(validMarket(m,g,t)&&!ids.has(m.id)){
            markets.push(m);ids.add(m.id);
          }
        }
        games.push({...g,markets});
      }
    }
    return games;
  }
  function fresh(body,sport,offset,batch) {
    if(!body||body.v!==1||body.sport!==sport||body.offset!==offset||body.batch!==batch||
        !validClock(body.now)||!Array.isArray(body.sources)||!body.sources.length||body.sources.length>2||
        new Set(body.sources.map(a=>a?.source)).size!==body.sources.length)return false;
    return body.sources.every(a=>a&&Object.hasOwn(titles,a.source)&&['checking','waiting','ready','failed'].includes(a.state)&&
      Number.isSafeInteger(a.pages)&&a.pages>0&&a.pages<=24&&(a.after===null||(Number.isInteger(a.after)&&a.after>offset&&a.after<=160))&&
      validClock(a.retry)&&Array.isArray(a.games)&&a.games.length<=64&&a.games.every(g=>Array.isArray(g?.markets)&&g.markets.length<=100));
  }
  w.PGDeskLive=function(C) {
    const {S,now,draw,refresh}=C;
    let provider='',type='',query='',only='',offset=0,batch=0,past=[],limit=22,sources=[],games=[],selected=[],highlight='';
    let inflight=0,failed=0,next=Infinity,observation=0,automatic=true,emphasis='',error='',shown=[];
    let previous=new Map(),movement=new Map();
    const opts=()=>S.settings;
    const checking=()=>sources.some(x=>x.state==='checking'||x.state==='waiting');
    const token=()=>'?sport='+encodeURIComponent(S.sport)+'&desk_mode=live&offset='+offset+'&batch='+batch;
    function clear(){
      sources=[];games=[];previous.clear();movement.clear();selected=[];shown=[];
      inflight=0;failed=0;next=Infinity;observation=0;limit=22;error='';highlight=emphasis='';
    }
    function release(){
      clear();provider=type=query=only='';offset=batch=0;past=[];automatic=true;
    }
    function prune(t){
      games=verified(sources,t);
      const active=new Set();
      for(const game of games)for(const m of game.markets)active.add(quoteKey(game,m));
      for(const k of previous.keys())if(!active.has(k)){previous.delete(k);movement.delete(k);}
      if(highlight&&!active.has(highlight))highlight='';
      if(only&&!games.some(g=>key(g)===only)){
        // Keep a filtered event explicit after it ends. Never replace it
        // with a different fixture under a member's cursor.
        emphasis='That game has left this live window.';
      }else emphasis='';
    }
    function install(body,t){
      if(!fresh(body,S.sport,offset,batch))throw Error('Invalid live reply');
      // Compare server receipts for this query only. Local time and network
      // latency advance expiry, but never decide the order of two replies.
      if(body.now<observation)throw Error('Outdated live reply');
      const old=previous;
      sources=body.sources;observation=body.now;
      games=verified(sources,t);
      const last=new Map(),diff=new Map();
      for(const game of games)for(const m of game.markets){
        const id=quoteKey(game,m),prior=old.get(id);
        if(prior&&m.seen>prior.seen&&prior.until>m.seen&&prior.until>t){
          const changes=m.sides.map((s,i)=>s.ask-prior.sides[i].ask);
          if(changes.some(n=>Math.abs(n)>.00001))diff.set(id,changes);
        }else if(prior&&m.seen===prior.seen&&movement.has(id))diff.set(id,movement.get(id));
        last.set(id,m);
      }
      previous=last;movement=diff;
      prune(t);
      error='';failed=0;
      inflight=checking()?inflight+1:0;
      const pending=sources.filter(s=>s.state==='waiting'||s.state==='checking');
      const checks=automatic?sources:pending;
      next=(checks.length&&(inflight<10||automatic))?
        Math.max(t+(inflight>=10?7000:1000),Math.min(...checks.map(x=>x.retry))):Infinity;
    }
    function failedRead(err){
      failed++;inflight=0;
      // Keep the last accepted timestamp through failed checks so a repeated
      // older reply cannot reinstate a withdrawn price. clear() resets on navigation.
      sources=[];games=[];selected=[];previous.clear();movement.clear();highlight='';
      if([401,403,409].includes(err?.status)){
        error='Check your sign-in to see live markets.';next=Infinity;
      }else if(err?.status===404){
        error='Live data is unavailable for this league.';next=Infinity;
      }else{
        error='Could not verify the latest quotes. The last prices have been cleared.';
        next=automatic?now()+(err?.status===429?61000:Math.min(60000,5000*failed)):Infinity;
      }
    }
    function expiry(){
      let end=S.loading?Infinity:next;
      for(const g of games){
        end=Math.min(end,g.until);
        for(const m of g.markets)end=Math.min(end,m.until);
      }
      return end;
    }
    function tick(t){
      prune(t);
      if(!S.loading&&next<=t)refresh(true);
      else draw();
    }
    function nav(){
      if(!['odds','live'].includes(S.panel))return '';
      return '<div class="pgd-live-mode"><div class="pgd-seg" role="group" aria-label="Game timing">'+
        toggle('timing','Pregame',S.panel==='odds','View pregame markets','odds')+
        toggle('timing','<i class="pgl-dot"></i>In play',S.panel==='live','View in-play markets','live')+'</div>'+
        (S.panel==='live'?toggle('live-auto',icon('refresh',14)+(automatic?'Auto check':'Manual'),automatic,'Automatically check live markets','','pgd-live-auto'):'')+'</div>';
    }
    function mark(src,t){
      const count=games.reduce((n,g)=>n+(g.source===src.source?g.markets.length:0),0);
      const note=src.state==='failed'?'Check failed':src.delayed?'Prices delayed':
        src.state==='waiting'?'Queued':src.state==='checking'?'Checking':count?count+' market'+(count===1?'':'s'):'No live prices';
      return '<div class="pgl-source"><i class="pgl-dot '+(count?'is-ready':'')+'"></i><b>'+e(titles[src.source])+'</b><span>'+
        e(note)+'</span>'+(src.checked?'<time>'+receipt(src.checked,opts().zone)+'</time>':'')+'</div>';
    }
    function wallet(p) {
      return opts().format==='cents'?cash(p):odds(1/p,opts().format);
    }
    function match(g,index){
      return toggle('live-event','<span class="pgl-scoretop"><b>'+source(g)+'</b><span>'+e([g.period,g.clock].filter(Boolean).join('  '))+'</span></span>'+
        '<strong>'+e(g.title)+'</strong><span class="pgl-scorebot"><b>'+cleanScore(g.score)+'</b><small>'+g.markets.length+' market'+
        (g.markets.length===1?'':'s')+'</small></span>',key(g)===only,'Filter '+g.title+' · '+titles[g.source],index,'pgl-score');
    }
    function ask(g,m,index) {
      const id=quoteKey(g,m),moves=movement.get(id),open=highlight===id;
      const halves=m.sides.map((s,i)=>{
        const move=moves?.[i]||0;
        const shown=Math.abs(move)>.00001?'<span class="pgl-delta">'+(move>0?'↑':'↓')+' '+cash(Math.abs(move))+'</span>':'';
        return '<span class="pgl-outcome"><span>'+e(s.label)+'</span><b>'+e(wallet(s.ask))+'</b>'+shown+'</span>';
      }).join('');
      const more=open?'<div class="pgl-detail">'+
        '<div class="pgl-level"><b>Outcome</b><span>Bid</span><span>Ask</span><span>At ask</span></div>'+
        m.sides.map(s=>'<div class="pgl-level"><b>'+e(s.label)+'</b><span>'+cash(s.bid)+'</span><span>'+cash(s.ask)+'</span><span>'+short(s.size)+'</span></div>').join('')+
        '<p class="pgd-note">Size in contracts at the best ask. Fees and fills can change the final cost.</p>'+
        '<p class="pgd-note">Score '+receipt(g.stamp,opts().zone)+' · Price '+receipt(m.seen,opts().zone)+' · Expires '+receipt(m.until,opts().zone)+'</p></div>':'';
      const title=m.kind==='winner'&&m.title===g.title?'Game winner':m.title;
      return '<article class="pgl-card">'+button('live-row',
        '<span class="pgl-by"><span>'+source(g)+' · '+e(categories[m.kind])+'</span><time>'+receipt(m.seen,opts().zone)+'</time></span>'+
        '<span class="pgl-market">'+e(title)+icon('down',14)+'</span><span class="pgl-pair">'+halves+'</span>'+
        '<span class="pgl-context"><span>'+e(g.title)+'</span><b>'+cleanScore(g.score)+'</b></span>',
        '',index,'pgl-quote','aria-expanded="'+open+'"')+more+'</article>';
    }

    function comparison(rows,t){
      if(provider||only||type&&type!=='winner'||sources.length!==2||
         sources.some(src=>src.state==='failed'||src.delayed||src.games.some(g=>g?.source!==src.source)))return '';
      const visible=new Set(rows.map(r=>quoteKey(r.g,r.m)));
      // Let the stricter matcher see duplicates before the board's display
      // deduplication. Never store a comparison past either quote's deadline.
      const pairs=w.PGDeskLivePairs.compare(S.sport,sources.flatMap(src=>src.games),t).filter(pair=>[pair.a,pair.b].every(x=>
        visible.has(quoteKey(x.game,x.market))));
      if(!pairs.length)return '';
      const head='<div class="pgl-match-head"><b>Game winner</b><span>Polymarket</span><span>Kalshi</span></div>';
      const body=pairs.map(({a,b,sides})=>{
        const detail=sides.map(({a,b,label,lower,gapCents})=>{
          const amount=(x,book)=>'<b'+(book===lower?' class="pgl-cheaper"':'')+'>'+cash(x)+'</b>';
          const rounded=Number(gapCents.toFixed(2));
          const gap=gapCents<.01?'&lt;0.01':(rounded===gapCents?'':'≈')+rounded;
          const precise=lower&&cash(a.ask)===cash(b.ask)?' before rounding':'';
          const read=lower?'<strong>'+gap+'¢ lower</strong> on '+e(titles[lower])+precise:'Same ask';
          return '<div class="pgl-compare-row"><span>'+e(label)+'</span>'+amount(a.ask,'polymarket')+
            amount(b.ask,'kalshi')+'<small class="pgl-gap">'+read+'</small></div>';
        }).join('');
        const until=Math.min(a.market.until,b.market.until);
        return '<div class="pgl-compare-pair" data-until="'+until+'">'+head+detail+
          '<div class="pgl-match-foot"><span>'+cleanScore(a.game.score)+'</span><time>'+receipt(a.market.seen,opts().zone)+'</time><time>'+
          receipt(b.market.seen,opts().zone)+'</time></div><small class="pgl-until">Comparison expires '+
          receipt(until,opts().zone)+'</small></div>';
      }).join('');
      return '<section aria-label="Game winner price comparisons" class="pgl-matched"><div class="pgl-match-title"><h3>Same game, both exchanges</h3>'+
        (pairs.length>1?'<small>Widest gap first</small>':'')+'</div><div class="pgl-compare-grid">'+body+
        '</div><p class="pgd-note">Asks per contract before fees. Settlement rules can differ.</p></section>';
    }
    function pages(){
      const poly=sources.find(x=>x.source==='polymarket');
      if(!poly)return '';
      const back=past.length?button('live-back',icon('back',15)+'Earlier games','Previous Polymarket games','','pgd-soft'):'';
      const ahead=poly.after?button('live-next','More games'+icon('go',15),'More Polymarket games','','pgd-soft'):'';
      const groups=Array.from({length:poly.pages},(_,i)=>[i,'Group '+(i+1)+(poly.pages>1?' of '+poly.pages:'')]);
      if(batch>=poly.pages){
        const pending=poly.state==='waiting'||poly.state==='checking';
        groups.push([batch,pending?'Checking group '+(batch+1):'Group '+(batch+1)+' unavailable',true]);
      }
      const choices=groups.length>1?select('live-batch',groups,batch,'Polymarket group'):'';
      const base=offset||batch?button('live-home','First page','Return to first live page','','pgd-text'):'';
      if(!choices&&!back&&!ahead&&!base)return '';
      return '<div class="pgl-pages"><span>Polymarket</span>'+back+choices+ahead+base+'</div>';
    }
    function view(){
      if(error)return empty(automatic&&Number.isFinite(next)?'Rechecking live prices':'In-play updates paused',error,button('refresh','Check again','','','pgd-primary'));
      if(!sources.length)return '<section class="pgd-loading" role="status"><span>Checking live '+e(sportLabel(S.sport))+' markets…</span><i></i><i></i><i></i></section>';
      const t=now();prune(t);
      const busy=checking();
      selected=games.filter(g=>!provider||g.source===provider);
      const term=query.toLowerCase().trim();
      const sourcePills='<div class="pgl-status">'+sources.map(x=>mark(x,t)).join('')+'</div>';
      const headline='<div class="pgl-intro"><div><h2>'+e(sportLabel(S.sport))+' in play</h2>'+
        '<p>Tap a score to narrow the board. Open a price to check depth.</p></div>'+sourcePills+'</div>';
      const sport=e(sportLabel(S.sport));
      const detail='<details class="pgd-why pgl-guide"><summary>How to read these prices'+icon('down',16)+'</summary>'+
        '<p>Each card shows one exchange’s score and current asks. The two sides keep that market’s own settlement terms. Times use your desk setting.</p>'+
        '<p>American, decimal and percent views convert the ask before fees. A price change compares two consecutive checks of the same outcome. No model or stake uses this feed.</p>'+
        '<p>Auto check runs while this view is visible. Pausing it still clears expired prices. A game can stay visible while its market is suspended.</p></details>';
      let rows=[];
      for(const g of selected)if(!only||key(g)===only){
        for(const m of g.markets){
          if(type&&type!==m.kind||term&&![m.title,g.title,...m.sides.map(s=>s.label)].join(' ').toLowerCase().includes(term))continue;
          rows.push({g,m});
        }
      }
      const rank={winner:0,player:1,total:2,spread:3,other:4};
      rows.sort((a,b)=>rank[a.m.kind]-rank[b.m.kind]||a.g.title.localeCompare(b.g.title)||a.m.title.localeCompare(b.m.title,'en',{numeric:true}));
      shown=rows.slice(0,limit);
      const total=games.reduce((n,g)=>n+g.markets.length,0);
      const controls='<div class="pgl-tools">'+search('live-find',query,'Player, team or market')+
        select('live-source',[['','All sources'],...sources.map(a=>[a.source,titles[a.source]])],provider,'Live source')+
        select('live-category',[['','All markets'],...Object.entries(categories)],type,'Live market type')+'</div>';
      const focus=query||type||only||provider?button('live-clear','Clear filters','Clear in-play filters','','pgd-text'):'';
      const scores=selected.length?'<div class="pgl-scores" data-scroll="live-scores" role="group" aria-label="Source scoreboards">'+selected.map(match).join('')+'</div>':'';
      const results='<div class="pgd-line pgl-count"><b>'+rows.length+' of '+total+' markets on this page</b>'+focus+'</div>';
      const message=busy&&!observation?'Checking for live scores':!games.length&&busy?'Checking '+sport+' games':
        !games.length&&sources.every(x=>x.state==='failed')?'Live check unavailable':
        !games.length?'No verified '+sport+' games on this page':emphasis||(!total?'Waiting for current prices':'No markets match these filters');
      const help=!games.length&&!busy?'Open pregame for upcoming matchups or check again shortly.':
        !games.length?'Waiting for current game status and prices.':
        !total?'Check again when play resumes. Only open, two-sided quotes appear.':'Change filters or explore another group of markets.';
      const grid=shown.length?'<div class="pgl-grid">'+shown.map(({g,m},i)=>ask(g,m,i)).join('')+'</div>'+
        (rows.length>shown.length?button('live-more','Show more markets','','','pgd-soft pgl-more'):''):
        empty(message,help,!games.length&&!busy?button('timing','Open pregame','','odds','pgd-primary'):'');
      return '<section class="pgl">'+headline+scores+comparison(rows,t)+controls+results+grid+pages()+detail+'</section>';
    }
    function go(start,n){
      if(S.loading)return;
      offset=start;batch=n;provider=only='';clear();refresh(false);
    }
    function count(){return games.reduce((n,g)=>n+g.markets.length,0);}
    function act(k,v){
      const i=Number(v),poly=sources.find(x=>x.source==='polymarket');
      if(k==='live-auto'){
        automatic=!automatic;
        if(automatic){next=now();return refresh(true);}
        if(!checking())next=Infinity;
      }else if(k==='live-event'&&selected[i]){
        only=key(selected[i])===only?'':key(selected[i]);limit=22;highlight='';
      }else if(k==='live-row'&&shown[i]){
        const {g,m}=shown[i],id=quoteKey(g,m);
        if(validMarket(m,g,now())&&validGame(g,now(),g.source))highlight=highlight===id?'':id;
      }else if(k==='live-more')limit+=22;
      else if(k==='live-clear'){query=type=only=provider=highlight='';limit=22;}
      else if(k==='live-home'&&!S.loading){past=[];return go(0,0);}
      else if(k==='live-back'&&past.length&&!S.loading)return go(past.pop(),0);
      else if(k==='live-next'&&poly?.after&&!S.loading){past.push(offset);return go(poly.after,0);}
      draw();
    }
    function field(k,v){
      if(k==='live-find')query=v.slice(0,90);
      else if(k==='live-category'&&(!v||Object.hasOwn(categories,v)))type=v;
      else if(k==='live-source'&&(!v||Object.hasOwn(titles,v))){provider=v;only='';}
      else if(k==='live-batch'&&/^\d+$/.test(v)&&Number(v)<(sources.find(x=>x.source==='polymarket')?.pages||1))return go(offset,Number(v));
      else return;
      limit=22;highlight='';draw();
    }
    return {view,nav,install,failedRead,act,field,expiry,tick,release,token,count};
  };
})(window);
