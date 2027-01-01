/* Optional research modes for the existing board. All actions go through the hub's checked handlers. */
(function(W){
 'use strict';
 const M=W.ScoutMetrics, G=W.ScoutGames, D=W.ScoutDefense, $=id=>document.getElementById(id), finite=Number.isFinite;
 if(!M)return;
 const formWindows=M.ranges.slice(0,6);
 const pct=(p,k=1)=>finite(p)?(100*p).toFixed(k)+'%':'—';
 const fix=(p,k=1)=>finite(p)?p.toFixed(k):'—';
 const plus=(p,k=1)=>finite(p)?(p>0?'+':'')+fix(p,k):'—';
 const sign=x=>x>0?'rx-pos':x<0?'rx-neg':'';
 const human={l5:'Last 5',l10:'Last 10',l15:'Last 15',l20:'Last 20',h2h:'Head-to-head',season:'Season',team:'Team win chance',be:'Entry break-even',book:'Fair price',model:'Grader chance'};
 const kinds={standard:'Standard',adjusted:'Adjusted payout',goblin:'Goblin',demon:'Demon',fixed:'Fixed',single:'One side',exchange:'Exchange',ladder:'Multiple lines',alternate:'Alternate',other:'Other'};
 const orderNames={avg:'L10 average',diff:'Average − line',pct:'Difference %',streak:'Streak length',team:'Team win chance',book:'Fair price',l15:'L15 share',residual:'Model − market',versus:'L10 − break-even'};
 const panes={board:'Props',form:'Form',signals:'Model vs. market',gaps:'Line gaps',games:'Games',players:'Players',defense:'Defense',community:'Community'};
 const labels={board:'All props',form:'Player trends',signals:'Compare model and market',gaps:'Compare different lines',games:'Games and moneylines',players:'Players by sport',defense:'Opponent rankings',community:'Community picks'};
 const summaries={
   board:'All open lines, grades and projections',form:'Averages, streaks and results at each line',
   signals:'Compare the grade to the fair price and entry cost',gaps:'Find where two apps set different lines',
   games:'Match odds, game props and Auto-build',players:'Find and follow a player, even between games',
   defense:'See what each opponent allows',community:'See where tracked picks and the model differ'
 };
 const compact={signals:'Market',gaps:'Line gaps',community:'Crowd'};
 const typeIcon={
   list:'M4 6h1m4 0h11M4 12h1m4 0h11M4 18h1m4 0h11',check:'M4 13l5 5L20 6',
   hoops:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M6 6l12 12M6 18 18 6M3 11a8 8 0 0 1 10 10M11 3a8 8 0 0 0 10 10',
   football:'M3 17Q3 3 17 3h4v4Q21 21 7 21H3zM8 7l9 9M10 14l4-4M5 13l6 6M13 5l6 6',
   pitch:'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0M12 7l4.5 3.5-1.7 5.1H9.2l-1.7-5.1zM12 7V3M16.5 10.5 21 9M7.5 10.5 3 9M9.2 15.6l-2.4 4M14.8 15.6l2.4 4',
   hockey:'M3 10a9 4 0 1 0 18 0 9 4 0 1 0-18 0M3 10v5a9 4 0 1 0 18 0v-5M7 14v3m3-2v3',
   diamond:'M2.5 12 12 2.5l9.5 9.5L12 21.5zM9 11h6v3l-3 2-3-2z',
   racket:'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0M4 7q10 0 14-2M6 19q0-10 14-2M4 7q6 1 9 3',
   reticle:'M19 12a7 7 0 1 1-14 0 7 7 0 1 1 14 0M2 12h6m8 0h6M12 2v6m0 8v6M12 12h.1',
   valor:'M4 4v6l8 10h4L4 4zM20 4 13 13h4l3-4V4z',
   arena:'M4 3l4 1 10 11-3 3L4 7zM13 19l6-6m-2 4 4 4M4 21l4-4m-3-4 6 6M14 7l3-3 4-1-1 4-3 3M6 15l2-2',
   board:'M4 5h16v14H4zM4 10h16M4 14h16M10 10v9',
   form:'M3 18h18M5 15V8m5 7V5m5 10v-4m5 4V7',
   signals:'M3 7h11m4 0h3M3 12h4m4 0h10M3 17h8m4 0h6M14 5h4v4h-4zM7 10h4v4H7zM11 15h4v4h-4z',
   gaps:'M4 7h16l-4-4m4 14H4l4 4M4 11v2m16-2v2',
   games:'M3 5h18v14H3zM12 5v4m0 6v4M3 9h3v6H3m18-6h-3v6h3M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
   players:'M14 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0M3 21v-2a7 6 0 0 1 14 0v2m0-17a4 4 0 0 1 0 7m2 3q3 1 3 6',
   defense:'M12 2 4 5v6q0 7 8 11 8-4 8-11V5zM12 6v12',
   community:'M4 4h16a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1h-9l-6 4v-4H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1M7 9h10M7 13h6',
   filters:'M4 7h8m4 0h4M4 17h4m4 0h8M12 5v4h4V5zM8 15v4h4v-4z',
   link:'M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-2 2M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l2-2',
   explore:'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z',build:'M12 3l9 4.8-9 4.8-9-4.8zM3 12.4l9 4.8 9-4.8M3 17l9 4.8 9-4.8',
   send:'M12 15V4m-4 4 4-4 4 4M5 13v5a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-5',
   periodClock:'M20.5 12a8.5 8.5 0 1 1-17 0 8.5 8.5 0 1 1 17 0M12 7v5l3.5 2',
   marketLens:'M17.2 10.6a6.9 6.9 0 1 1-13.8 0 6.9 6.9 0 1 1 13.8 0M15.5 15.5l5 5',
   close:'M6 6l12 12M18 6L6 18', down:'M5 8l7 7 7-7',arrow:'M5 12h14m-6-6 6 6-6 6',
   chart:'M3 19h18M6 15v-4m6 4V5m6 10V9',star:'M12 2l3.09 6.26L22 9.27l-5 4.88L18.18 21 12 17.75 5.82 21 7 14.15 2 9.27l6.91-1.01z'
 };
 const icon=(k,size=16)=>'<svg width="'+size+'" height="'+size+'" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="'+typeIcon[k]+'"/></svg>';
 const safeEsc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const e=safeEsc;
 // Provider IDs, never artwork URLs or untrusted labels from a quote. Optional
 // decoration only: every name, abbreviation, price and action stays in place.
 const logoIds=new Set(['prizepicks','underdog','sleeper','dabble','splash','epick','hotstreak','draftkings',
   'unibet_au','fanduel','betrivers','hardrockbet','thunderpick','kalshi','polymarket','novig','bovada',
   'betmgm','caesars','fanatics','bet365','thescore']);
 function bookLogo(id){
   if(id==='kalshi_props')id='kalshi'; // The prop feed and the exchange share a brand, not a price type.
   return logoIds.has(id)?'<i class="pg-book-logo" data-book="'+id+'" aria-hidden="true"></i>':'';
 }
 // Game moneylines carry the source name. Only exact known brands qualify.
 const sourceLogo=s=>bookLogo(['Hard Rock Bet','Hard Rock'].includes(s)?'hardrockbet':['Unibet AU','Unibet (AU)'].includes(s)?'unibet_au':String(s).toLowerCase());
 // Only the picker replaces initials. Check once per visible brand on demand
 // and keep the original initials until the local image has actually decoded.
 const pickerImages=new Map();
 function pickerLogos(menu){
   for(const tile of menu.querySelectorAll('.rx-book-mark .pg-book-logo')){
     const id=tile.dataset.book;
     if(!logoIds.has(id))continue;
     let image=pickerImages.get(id);
     if(!image){
       image=new Image();pickerImages.set(id,image);
       image.decoding='async';image.fetchPriority='low';
       image.onload=()=>{
         image.onload=null;
         document.querySelectorAll('.rx-book-mark .pg-book-logo[data-book="'+id+'"]').forEach(el=>el.classList.add('rx-ready'));
       };
       image.src='/book-logos/v1/'+id;
     }
     if(image.complete&&image.naturalWidth)tile.classList.add('rx-ready');
   }
 }
 function button(action,label,id='',attr=''){
   return '<button type="button" data-rx="'+action+'" data-rid="'+e(id)+'" '+attr+'>'+label+'</button>';
 }
 const text=(s,d='',id='')=>'<b>'+e(s)+'</b>'+(d?'<small>'+bookLogo(id)+e(d)+'</small>':'');
 const sel=(action,value,options,title)=>'<select data-rxf="'+action+'" aria-label="'+e(title)+'">'+options.map(([k,l])=>'<option value="'+e(k)+'"'+(value===k?' selected':'')+'>'+e(l)+'</option>').join('')+'</select>';
 function table(headers,body,cls=''){
   return '<div class="rx-scroll '+cls+'" tabindex="0" role="region" aria-label="Results table"><table><thead><tr>'+headers.map(x=>'<th scope="col">'+x+'</th>').join('')+'</tr></thead><tbody>'+body+'</tbody></table></div>';
 }
 function trend(r,hits){
   const h=r.history||{}, more=hits?.[r.offer.platform+'|'+r.offer.offer_id], hltv=r.sport==='cs2'&&!r.extra;
   const src=hltv?(more?.line===r.offer.line?more:{}):h;
   const a=src.trend;
   if(Array.isArray(a)&&a.length===5&&a.every(finite)){
     const [avg10,over,under,n,streak]=a;
     return {avg10,l15:{over,under,n},run:Math.abs(streak),run_side:streak>0?'O':streak<0?'U':''};
   }
   return !hltv&&h.l10?.n&&finite(h.avg)&&r.sport!=='lol'?{avg10:h.avg}:{};
 }
 function create(env){
   const {H,R,C,SPORTS,api,when,key,gameKey,playerKey,mxRow,allowed,refresh,filters,actions,savePreferences}=env;
   // Only count current exchange contracts. Neither a comparison quote nor a
   // midpoint is an ask. Supplemental ladder rungs have a local price sheet.
   const exchangeBoards=new WeakMap();
   let nextExchange=Infinity,exchangeTimer,resumeExchange=false;
   const trading=x=>x&&!x.halted&&!x.suspended&&!x.closed&&!x.expired&&!x.locked&&
     (x.active==null||x.active===true)&&(x.availability==null||x.availability==='open');
   const openQuote=x=>trading(x)&&
     (x.status==null||['open','active','trading'].includes(x.status));
   const hasAsk=x=>openQuote(x)&&x.offered===true&&finite(x.ask)&&x.ask>0&&x.ask<1;
   const quoteKinds={novig:'ask',kalshi:'ask',polymarket:'ask',fanduel:'decimal',betrivers:'decimal',
     bovada:'decimal',unibet_au:'decimal',hardrockbet:'decimal',draftkings:'decimal',epick:'decimal',dabble:'raw',
     splash:'chance',sleeper:'multiplier',hotstreak:'multiplier'};
   const supportedQuote=id=>env.exchanges?.has(id)||(env.EXTRA||[]).some(x=>x.id===id);
   function priced(r,sd){
     const o=r.offer,x=o[sd],kind=o.price_kind||'ask';
     if(!openQuote(x)||x.offered!==true)return false;
     if(kind==='ask')return hasAsk(x)&&x.price==null&&x.payout==null;
     if(x.ask!=null)return false;
     if(kind==='multiplier')return finite(x.payout)&&x.payout>0&&x.price==null;
     return finite(x.price)&&x.price>0&&x.payout==null&&
       (kind==='raw'||(kind==='decimal'&&x.price>1)||(kind==='chance'&&x.price<1));
   }
   function quotePrice(r,sd){
     if(!priced(r,sd))return '';
     const x=r.offer[sd],kind=r.offer.price_kind;
     if(kind==='raw')return x.price.toFixed(2);
     if(kind==='multiplier')return x.payout.toFixed(2)+'x';
     if(kind==='chance')return (x.price*100).toFixed(1)+'%';
     if(kind==='decimal'){
       if(r.offer.platform==='epick')return x.price.toFixed(2);
       const a=x.price>=2?Math.round((x.price-1)*100):-Math.round(100/(x.price-1));
       return (a>0?'+':'')+a;
     }
     return Math.round(x.ask*10000)/100+'¢';
   }
   function quoteUnit(r){
     const o=r.offer;
     if(o.platform==='epick')return 'EPICK decimal price after fees';
     if(o.price_kind==='raw')return 'Dabble price';
     if(o.price_kind==='multiplier')return 'Side multiplier';
     if(o.price_kind==='chance')return 'Implied chance';
     return o.price_kind==='decimal'?'American odds':'Contract asks';
   }
   const comparisonKey=r=>JSON.stringify([r.sport,r.event?.id,r.player?.id,r.player?.key,r.market?.stat,
     r.market?.period,Date.parse(r.event?.start_utc)]);
   function validIdentity(r){
     const p=r.player,t=r.event,m=r.market,o=r.offer;
     if(![p?.key,t?.id,m?.stat,m?.period,o.offer_id,o.revision].every(v=>typeof v==='string'&&v.trim())||
       !(typeof p.id==='string'&&p.id.trim()||Number.isSafeInteger(p.id)&&p.id>0))return false;
     const fixed=r.comparison_only===true;
     // Original NBA / NFL exchange strikes keep the sports adapter's strict format.
     if(!fixed||r.sport==='nba'||r.sport==='nfl'){
       if(!t.id.startsWith(r.sport+':')||typeof p.id!=='string'||!p.id.startsWith(r.sport+':')||
        p.id.toLowerCase().replace(/[^a-z0-9]/g,'')!==p.key)return false;
     }
     const fields=[t.id,p.key,m.stat,m.period,''];
     const prefixes=[[r.sport,...fields].join('.')];
     if(fixed)prefixes.push(fields.join('|'));
     return prefixes.some(pre=>{
       const line=typeof r.key==='string'&&r.key.startsWith(pre)?r.key.slice(pre.length):'';
       return /^-?\d+(?:\.\d+)?$/.test(line)&&Number(line)===o.line;
     });
   }
   function exchangeUntil(r,now){
     const o=r.offer,t=r.event,m=r.market,secondary=r.comparison_only===true;
     if(!(secondary?supportedQuote(o?.platform):env.exchanges?.has(o?.platform))||
        r.extra||r.state?.kind!=='ok'||t?.status!=='scheduled'||t.started||!trading(t)||
        !openQuote(o)||!openQuote(m)||!openQuote(r.state)||!finite(o.line)||o.revision_kind!=='exact'||
        (o.line<0&&!(secondary&&r.sport==='nhl'&&o.platform==='hotstreak'&&m?.stat==='plus_minus'&&m.period==='full_game'&&o.line>=-100))||
        !validIdentity(r))return;
     if(secondary&&(!r.exchange_only||!quoteKinds[o.platform]||o.price_kind!==quoteKinds[o.platform]))return;
     if([o.over,o.under].some(x=>typeof x?.offered!=='boolean'))return;
     if(secondary&&[o.over,o.under].some(x=>!x.offered&&(x.ask!=null||x.price!=null||x.payout!=null)))return;
     const offered=['over','under'].filter(sd=>o[sd].offered);
     if(!offered.length||!offered.every(sd=>secondary?priced(r,sd):hasAsk(o[sd])))return;
     const seen=Date.parse(o.seen_at),limit=M.quoteUntil(r,now);
     if(!limit||!(seen<=now))return;
     if(o.platform==='novig'){
       if(!secondary||Math.abs(o.line%1)!==.5)return;
       // Novig publishes a single resting side only for NHL and soccer. The
       // other side has no price. Never infer it from the displayed ask.
       if(offered.length===1){
         if(!['nhl','soccer'].includes(r.sport))return;
       }else if(o.over.ask+o.under.ask<=1+1e-9)return;
     }
     // novig_quotes.TTL is the outer bound. The offer can expire sooner.
     const life=o.platform==='novig'?300000:(!secondary||o.price_kind==='ask'||o.platform==='dabble'||o.platform==='splash'||o.platform==='sleeper'?900000:1800000);
     const contract=env.contractLife?.(o.platform);
     let end=Math.min(limit,contract?env.contractEnd(r,seen,contract):seen+life);
     for(const x of [o,m,t,r.state,...offered.map(sd=>o[sd])])if(x.expires_at!=null)end=Math.min(end,Date.parse(x.expires_at));
     if(now<end)return end;
   }
   // cards-1222: on a phone the open card covers the whole board. A price that runs out behind it is taken off the board as the card
   // closes, before the board is drawn again, not underneath the member's card. The card checks its own line itself.
   const covered=()=>W.scoutFast===true&&W.scoutCardsReady!==false&&env.cardOpen?.()===true&&!matchMedia('(min-width:1101px)').matches;
   if(W.scoutFast===true&&$('hub-card')&&typeof MutationObserver!=='undefined')
     new MutationObserver(()=>{if(resumeExchange&&!covered())refreshQuotes();}).observe($('hub-card'),{attributes:true,attributeFilter:['hidden']});
   function expireExchanges(until,now){
     env.noteDeadline?.(until);
     if(until>=nextExchange)return;
     nextExchange=until;clearTimeout(exchangeTimer);
     exchangeTimer=setTimeout(()=>{
       nextExchange=Infinity;resumeExchange=document.hidden||covered();
       if(!resumeExchange&&H.section==='board')refresh();
     },Math.max(250,until-now+1));
   }
   // grade_every.tail_body can add a display grade to a comparison row.
   // Only that marked research payload can carry an overlay. The comparison
   // index gets its own neutral copy, with neither a recommendation nor a stake.
   const displayQuote=r=>r?.comparison_only===true&&r.exchange_only===true&&r.research_only===true&&
     r.slip_ok===false&&r.scout?.ga==='ga-1'&&!r.scout.offer_fact&&!r.extra;
   function quoteOnly(r){
     return displayQuote(r)?{...r,scout:{side:null,grade:null,units:null,p_side:null,model_version:null,
       hold:{label:'View only',short:'View only',reason:'Price for comparison only.'}}}:r;
   }
   function ladderQuote(r,sport,platform='kalshi'){
     const o=r?.offer,m=r?.market,s=r?.scout,overlay=displayQuote(r);
     return r?.exchange_only===true&&r.sport===sport&&o?.platform===platform&&r.state?.kind==='ok'&&
       typeof o.offer_id==='string'&&/^s-[a-f0-9]{24}$/.test(o.offer_id)&&
       typeof o.revision==='string'&&/^d-[a-f0-9]{16}$/.test(o.revision)&&
       typeof o.expires_at==='string'&&(m?.line_type==='alternate'||(overlay&&m?.line_type==='standard'))&&
       (m.period==='full_game'||r.comparison_only===true)&&
       typeof r.player?.name==='string'&&r.player.name.trim()&&r.event?.id_kind==='canonical'&&
       typeof r.key==='string'&&r.history&&s&&typeof s==='object'&&!Array.isArray(s)&&
       !r.slip_ok&&r.market_chance==null&&!r.parity&&!r.payout&&!s.offer_fact&&
       (overlay||['side','p_side','p_over','p_under','p_push','projection','grade','units','model_version','stake_reason'].every(k=>s[k]==null));
   }
   function exchangeIndex(sport,now){
     const b=R.boards[sport];
     if(!allowed().includes(sport)||!b?.at||b.error||b.refreshFailed||!b.recs)return;
     // The hub replaces the record map atomically. A tab, counter and saved filter all
     // consult the same cached set until a new response arrives or the first quote expires.
     let index=exchangeBoards.get(b.recs);
     if(index&&index.at<=now&&now<index.until){expireExchanges(index.until,now);return index;}
     index={at:now,until:Infinity,rows:new Set(),counts:new Map(),ladders:new Map()};
     const accept=r=>{
       if(r.sport!==sport||!(r.comparison_only?supportedQuote(r.offer?.platform):env.exchanges?.has(r.offer?.platform))||r.state?.kind!=='ok'||env.unavailableReason(r))return;
       const end=exchangeUntil(r,now);
       if(!end)return;
       index.rows.add(r);
       if(r.exchange_only)index.ladders.set(key(r),r);
       index.counts.set(r.offer.platform,(index.counts.get(r.offer.platform)||0)+1);
       index.until=Math.min(index.until,end);
     };
     const extra=b.exchangeRows||[], seen=new Set(), conflicts=new Set();
     const track=id=>seen.has(id)?conflicts.add(id):seen.add(id);
     for(const r of b.recs.values()){
       if(r.exchange_only||r.comparison_only||r.offer?.platform==='novig')continue;
       if(extra.length&&r.offer.platform==='kalshi'){track(key(r));track(r.key);}
       accept(r);
     }
     if(extra.length&&env.exchanges?.has('kalshi')){
       const candidates=extra.filter(r=>ladderQuote(r,sport));
       for(const r of candidates){track(key(r));track(r.key);}
       for(const r of candidates)if(!conflicts.has(key(r))&&!conflicts.has(r.key))accept(r);
     }
     // Only use comparison-only rows when the same board still carries a
     // canonical anchor for this exact event, player, stat and period.
     const supplemental=[...(b.novigRows||[]).filter(x=>x?.offer?.platform==='novig'),
       ...(b.comparisonRows||[]).filter(x=>x?.offer?.platform!=='novig')];
     if(supplemental.length){
       const anchors=new Map();
       for(const r of b.recs.values()){
         if(r.sport!==sport||r.exchange_only||r.inventory_only||r.view_only||r.event?.id_kind!=='canonical'||
           r.event?.status!=='scheduled'||r.state?.kind!=='ok'||!r.player?.name||env.unavailableReason(r))continue;
         const k=comparisonKey(r), a=anchors.get(k)||[];
         a.push(r);anchors.set(k,a);
       }
       const candidates=supplemental.filter(r=>{
         const id=r?.offer?.platform;
         if(!r?.comparison_only||!supportedQuote(id)||!ladderQuote(r,sport,id))return false;
         const keyPeriod=r.offer.source_period;
         if(keyPeriod!==r.market.period&&!(sport==='soccer'&&keyPeriod==='regulation'&&
           r.market.period==='full_game'&&['eng.1','esp.1','ita.1','ger.1','fra.1'].includes(r.event.competition)))return false;
         return anchors.get(comparisonKey(r))?.some(a=>a.player.name===r.player.name&&
           a.player.team===r.player.team&&a.player.opponent===r.player.opponent&&
           a.market.stat_label===r.market.stat_label&&a.event.competition===r.event.competition&&
           Date.parse(a.event.lock_utc)===Date.parse(r.event.lock_utc));
       });
       const slot=r=>r.offer.platform+'|'+r.key;
       for(const r of candidates){track(key(r));track(slot(r));}
       for(const r of candidates)if(!conflicts.has(key(r))&&!conflicts.has(slot(r)))accept(quoteOnly(r));
     }
     exchangeBoards.set(b.recs,index);
     expireExchanges(index.until,now);
     return index;
   }
   let openQuoteRow=null,quoteReturn=null;
   function localQuote(id){
     if(!supportedQuote(H.book)||typeof id!=='string')return;
     const sport=id.split('|',1)[0];
     if((H.sport!=='all'&&H.sport!==sport)||!allowed().includes(sport))return;
     const row=exchangeIndex(sport,C.serverNow())?.ladders.get(id);
     return row?.offer.platform===H.book?row:undefined;
   }
   function quoteHtml(r){
     const o=r.offer,m=r.market;
     const prices=['over','under'].filter(k=>priced(r,k)).map(k=>
       '<div><span>'+(k==='over'?'Over':'Under')+' '+e(o.line)+'</span><strong>'+e(quotePrice(r,k))+'</strong></div>').join('');
     return '<h2 id="rx-title">'+e(r.player.name)+'</h2><p>'+e(m.stat_label||m.stat)+' · '+
       e(o.source_period==='regulation'?'Regulation time':m.period_label||m.period)+'</p>'+
       '<p>'+e(r.event.label||[r.player.team,r.player.opponent].filter(Boolean).join(' vs '))+' · '+e(when(r.event.start_utc))+'</p>'+
       '<section class="rx-exchange"><h3>'+bookLogo(o.platform)+e(display(o.platform))+' · '+e(quoteUnit(r))+'</h3>'+prices+'</section>'+
       (o.platform==='novig'?'<p>Price per $1 payout before fees. Each ask uses the opposite resting bid.'+
         (o.over.offered&&o.under.offered?'':' Only '+(o.over.offered?'Over':'Under')+' is priced.')+'</p>':'')+
       (o.platform==='dabble'?'<p>Dabble sets the final payout for the complete entry.</p>':'')+
       '<p>Checked '+e(when(o.seen_at))+'. View only. No grade or slip is available for this '+(o.price_kind&&o.price_kind!=='ask'?'line':'contract')+'.</p>';
   }
   function quoteSheet(id){
     const r=localQuote(id);
     if(!r)return false;
     openQuoteRow=r;quoteReturn=document.activeElement;
     openSheet(quoteHtml(r),button('close','Done','','class="rx-primary"'),'contract');
     return true;
   }
   const exchange={
     localQuote,quoteSheet,quotePrice,quoteUnit,bookName:id=>display(id),
     forPlayer(r){
       const q=exchangeIndex(r.sport,C.serverNow());
       if(!q)return [];
       const ident=comparisonKey(r);
       return [...q.ladders.values()].filter(x=>comparisonKey(x)===ident)
         .sort((a,b)=>Math.abs(r.offer.line-a.offer.line)-Math.abs(r.offer.line-b.offer.line)||
           a.offer.platform.localeCompare(b.offer.platform)||a.offer.line-b.offer.line);
     },
     rows(id,sports){
       const now=C.serverNow(),rows=[];
       for(const sport of sports)for(const r of exchangeIndex(sport,now)?.rows||[])if(r.offer.platform===id)rows.push(r);
       return rows;
     },
     count(id,sports){
       const now=C.serverNow();
       return sports.reduce((sum,s)=>sum+(exchangeIndex(s,now)?.counts.get(id)||0),0);
     },
     matches(r,side){
       return exchangeIndex(r.sport,C.serverNow())?.rows.has(r)&&
         (side==='all'||(['over','under'].includes(side)&&priced(r,side)));
     }
   };
   const host=$('hub-board-section'), title=host.querySelector('.h-table-title');
   const bar=document.createElement('nav'), area=document.createElement('div'), dlg=document.createElement('dialog');
   const marketNav=document.createElement('nav');
   marketNav.className='rx-markets-nav';marketNav.setAttribute('aria-label','Browse prop markets');marketNav.hidden=true;
   bar.className='rx-bar';bar.setAttribute('aria-label','Board research');
   area.className='rx-body';area.hidden=true;
   dlg.className='rx-sheet u-dialog';dlg.setAttribute('aria-labelledby','rx-title');
   title.before(bar,marketNav);title.after(area);document.body.appendChild(dlg);
   const updateArea=document.createElement('div');
   updateArea.hidden=true;bar.before(updateArea);
   let updates;
   try{updates=W.ScoutUpdates?.create({...env,container:updateArea});}catch{/* Optional change summary. */}
   let pane='board', f={}, order=[], hide=[], appsEdited=false, pool=[], list=[], memo=new WeakMap();
   const entry=env.welcome;
   const sameMember=()=>entry&&R.me?.member===entry.member&&R.me.scratch===false;
   const sportPriority=visible=>sameMember()?entry.sports.filter(s=>visible.includes(s)):[];
   // A manual selection (including All), browser navigation or card open wins
   // even if the member's preferences or first board response arrive later.
   let discovery=false, focus='';
   function startBoard(){
     if(!entry?.pending||focus||!env.ready())return;
     if(!sameMember()||location.hash!=='#/board'||H.sport!=='all'||H.detail||H.view==='games')return entry.finish();
     const candidates=sportPriority(allowed());
     const checks=new Map(candidates.map(s=>[s,env.boardFilter(s)])), available=new Set();
     if(checks.size)for(const r of env.openBoardLines()){
       const filter=checks.get(r.sport);
       if(filter&&!available.has(r.sport)&&env.matches(r,filter)&&matches(r))available.add(r.sport);
       if(available.size===checks.size)break;
     }
     // A higher priority league may still be in the hub's normal inventory
     // check. Keep All usable meanwhile. A tap cancels the pending switch.
     let first;
     for(const s of entry.sports){
       if(available.has(s)){first=s;break;}
       if(Object.hasOwn(competitions,s)&&!Object.hasOwn(SPORTS,s)&&env.checkingSport(s)){
         discovery=true;return;
       }
     }
     discovery=false;focus=entry.focus;
     return first;
   }
   let currentTime=0, active=false, appliedHash='', mainOrder='', flag='', page=0, gs='edge', matchSort='start', situation='any', chosen='', club='', market='', position='', competition='', search='', exps=false;
   let classify=null, focusDefense='', defenseMatches=new Map();
   let currentPane='', orderDef='soft', jobs=0, timeout=0, generation=0, lastShared='';
   const cache=new Map(), pending=new Set(), queue=[], again=new Map();
   const spName=sp=>SPORTS[sp]||String(sp||'').toUpperCase();
   const activeSp=()=>H.sport!=='all'?H.sport:allowed().includes(chosen)?chosen:list[0]?.sport||allowed()[0];
   const data=k=>cache.get(k)?.data;
   const state=k=>pending.has(k)?'loading':cache.get(k)?.error?'error':data(k)?'ready':'idle';
   const archive=()=>data('research-index?sport='+encodeURIComponent(activeSp()));
   const archiveFor=sp=>data('research-index?sport='+encodeURIComponent(sp));
   function request(path,ttl,force=false){
     enqueue(path,ttl,force);
   }
   function enqueue(path,ttl,force,boardSport){
     if(path.startsWith('team-odds?')&&W.ScoutV3?.teamPrices?.paused())return;
     if(pending.has(path)){
       // A card joining a queued board read still needs the answer after a tab switch.
       if(!boardSport&&(path.startsWith('team-odds?')||path.startsWith('research-index?'))){
         const job=queue.find(q=>q.path===path);
         if(job)job.boardSport=null;
         else if(path.startsWith('team-odds?'))W.ScoutV3?.teamPrices?.retain?.(path.split('=')[1]);
       }
       return;
     }
     if(!force&&(cache.get(path)?.retry||0)>Date.now())return;
     pending.add(path);queue.push({path,ttl,boardSport});pump();
   }
   /* one timer a list, however often it was asked by hand; ten times a minute apart, then every ten minutes. -> the wait, 0 = none */
   function askAgain(path,ttl,missing){
     if(!path.startsWith('research-index?'))return 0;
     const old=again.get(path);clearTimeout(old?.timer);again.delete(path);
     if(!missing)return 0;
     const n=(old?.n||0)+1, wait=n>10?600000:45000+Math.random()*15000;
     again.set(path,{n,timer:setTimeout(()=>{if(H.section==='board'&&!document.hidden&&bar.isConnected)request(path,ttl,true);},wait)});
     return wait;
   }
   function pump(){
     if(jobs>=2)return;
     // All can queue a slate of team prices. Recheck the view before starting each read.
     while(queue[0]?.boardSport&&!watching(queue[0].boardSport))pending.delete(queue.shift().path);
     if(!queue.length)return;
     const {path,ttl,boardSport}=queue.shift();
     jobs++;
     const teamSport=path.startsWith('team-odds?sport=')&&W.scoutTeamRead&&W.ScoutV3?.teamPrices ? path.split('=')[1] : null;
     const read=teamSport ? W.ScoutV3.teamPrices.read(teamSport,boardSport&&(()=>watching(boardSport))) :
       path.startsWith('market-column?')&&W.ScoutConsensus?.load ? W.ScoutConsensus.load(api,path) : api(path);
     read.then(doc=>{
       if(teamSport&&(!doc||W.ScoutV3.teamPrices.get(teamSport)?.doc!==doc))return;
       /* an index not built yet (the service has just started) is asked for again within a minute, also on a board nobody touches */
       const wait=askAgain(path,ttl,!doc?.at);
       cache.set(path,{data:doc,retry:Date.now()+(wait||(doc?.pending?12000:ttl))});
     },err=>{
       const team=teamSport&&W.ScoutV3.teamPrices.get(teamSport);
       if(teamSport&&!team)return;
       if(err?.status!==404)askAgain(path,ttl,true);
       // A sport switch can miss the team's timer. Keep its original deadline
       // for the next visible read, including the cooldown after three retries.
       const transient=err?.status===503||err?.status===429||err?.name==='AbortError';
       const retry=transient&&team&&team.error===err&&Number.isFinite(team.due)?
         team.due:Date.now()+(err?.status===404?300000:30000);
       cache.set(path,{error:true,retry});
     }).finally(()=>{
       jobs--;pending.delete(path);pump();
       clearTimeout(timeout);timeout=setTimeout(()=>{if(H.section==='board'&&!document.hidden&&bar.isConnected)refresh();},80);
     });
   }
   const oddsPath=sp=>'team-odds?sport='+encodeURIComponent(sp);
   // The phone cards use the filtered board. A team filter, sort or games
   // view can need prices to decide which rows qualify in the first place.
   let priceRows=null;
   const watching=sp=>H.section==='board'&&!document.hidden&&bar.isConnected&&allowed().includes(sp)&&
     (H.sport===sp||H.sport==='all'&&(priceRows||pool).some(r=>r.sport===sp));
   if(W.ScoutV3?.teamPrices){
     W.ScoutV3.teamPrices.clear=()=>{
       for(const k of cache.keys())if(k.startsWith('team-odds?'))cache.delete(k);
     };
     W.ScoutV3.teamPrices.retry=sp=>{
       if(watching(sp)&&cache.has(oddsPath(sp)))enqueue(oddsPath(sp),55000,true,sp);
     };
     W.ScoutV3.teamPrices.changed=(sp,e)=>{
       const path=oddsPath(sp);
       if(!cache.has(path)||pending.has(path))return;
       const before=cache.get(path);
       cache.set(path,{data:e.doc,error:!!e.error,retry:e.due});
       // A shared card poll can finish after the board has already painted.
       // Two successful empty answers have no price or loading state to
       // repaint. Still advance the retry clock. A withdrawal, new quote
       // or recovery from an error must repaint as usual.
       const empty=doc=>doc?.sport===sp&&doc.events&&typeof doc.events==='object'&&
         !Array.isArray(doc.events)&&!Object.keys(doc.events).length;
       if(!before?.error&&!e.error&&empty(before?.data)&&empty(e.doc))return;
       if(watching(sp)){clearTimeout(timeout);timeout=setTimeout(()=>{if(watching(sp))refresh();},80);}
     };
   }
   function fetchTeam(){
     priceRows=pool;
     const names=H.sport==='all'?new Set(pool.map(r=>r.sport)):[H.sport];
     for(const sp of names)if(allowed().includes(sp))enqueue(oddsPath(sp),55000,false,sp);
   }
   let refreshPrice=0,nextExpiry=Infinity;
   function recheckAt(until){
     const at=finite(until)?until:Date.parse(until);
     if(!(at>currentTime)||at>=nextExpiry||at-currentTime>16000)return;
     nextExpiry=at;
     clearTimeout(refreshPrice);
     refreshPrice=setTimeout(()=>{nextExpiry=Infinity;refreshQuotes();},Math.max(30,at-currentTime+5));
   }
   const team=r=>{
     const shared=W.ScoutV3?.teamPrices?.get(r.sport);
     const quote=(shared?shared.doc:data(oddsPath(r.sport)))?.events?.[r.event.id];
     if(!quote)return null;
     const now=shared?.at?shared.served+Date.now()-shared.at:Math.max(currentTime,C.serverNow());
     const priced=C.started(r)?null:M.price(quote,now);
     if(priced){quickExpiry=Math.min(quickExpiry,Date.parse(priced.until));recheckAt(priced.until);}
     return priced;
   };
   const unavailable=r=>C.started(r)||!!env.unavailableReason(r);
   const ctx={unavailable,now:()=>currentTime,tally:C.tallies,trend:r=>trend(r,R.hits),team,market:r=>mxRow(r)};
   // The richer contract is optional. A new board, withdrawn quote or unknown
   // settlement basis must never borrow an older estimate for the same nickname.
   const controlledMarkets=new Set();
   const columnPath=sp=>'market-column?sport='+sp;
   const eligibleMarkets=()=>W.ScoutConsensus&&(!document.hidden&&H.section==='board'&&H.view!=='games')&&
     (['form','signals'].includes(pane)||f.book||f.agree||['book','residual'].includes(f.order));
   function fetchColumns(inSheet=false){
     if(!inSheet&&!eligibleMarkets())return;
     for(const sp of ['nba','nfl']){
       if((H.sport==='all'||H.sport===sp)&&pool.some(r=>r.sport===sp)&&allowed().includes(sp))request(columnPath(sp),30000);
     }
   }
   function financials(r,m){
     const adapter=W.ScoutConsensus;
     if(!adapter||!m.side||unavailable(r)||!['nba','nfl'].includes(r.sport))return m;
     const price=adapter.payout(r,m.side,currentTime);
     if(price){
       m.payout=price;
       if(finite(price.until))recheckAt(price.until);
     }
     if(r.payout&&['prizepicks','underdog'].includes(r.offer.platform)&&(!price||price.be==null)){
       m.be=null;m.versus=null;
     }
     const doc=data(columnPath(r.sport));
     // Once a sport has handed off its exact board, a withdrawn or stale price
     // must not fall through to the older, less specific book comparison.
     if(doc?.version==='mcol-1'&&doc.sport===r.sport)controlledMarkets.add(r.sport);
     if(controlledMarkets.has(r.sport)&&['underdog','prizepicks'].includes(r.offer.platform)&&
         r.market.line_type==='standard'&&r.market.period==='full_game'){
       m.book=null;m.residual=null;
     }
     if(!doc)return m;
     const market=adapter.market(r,m.side,doc,currentTime);
     if(market){
       m.consensus=market;
       recheckAt(market.until);
       if(market.fair){
         m.book=market.fair.gap!=null?market.fair.p:null;
         m.residual=m.book!=null?100*market.fair.gap:null;
       }
     }
     return m;
   }
   function priceSources(m){
     const quote=m.consensus, price=m.payout;
     const rows=(quote?.pm||[]).map(item=>'<div><span>'+bookLogo(item.platform)+e(item.label||display(item.platform))+'</span><b>'+pct(item.p)+'</b><small>'+
       (item.held?'Price only':item.gap!=null?plus(item.gap*100)+' pts':'Midpoint')+'</small></div>').join('');
     const source=quote?.fair?.gap!=null?quote.fair:null;
     const sub=source&&Array.isArray(source.books)&&source.books.length?
       '<p>'+source.books.map(x=>bookLogo(x)+e(display(String(x)))).join(' · ')+'</p>':'';
     const note=price?.label&&price.multiplier!=null&&price.multiplier!==1?
       '<p>'+e(price.label)+(price.be!=null?' · '+pct(price.be)+' break-even':'')+'</p>':'';
     if(!rows&&!sub&&!note)return '';
     return '<div class="rx-sources">'+(source?'<span>'+e(Array.isArray(source.families)?source.families.length:source.families)+' independent sources'+
       (source.disagree?' · Model gap ≥ 5 pts':'')+'</span>'+sub:'')+(rows?'<small>Contract midpoints · Model minus price</small>'+rows:'')+note+'</div>';
   }
   function meta(r){
     if(!memo.has(r))memo.set(r,financials(r,M.metrics(r,ctx)));
     return memo.get(r);
   }
   let periodBook='';
   // Removing a filter, an empty app, or a slip shortcut can all change
   // the board without going through its sport and platform buttons.
   const boardScope=()=>H.sport+'|'+H.book;
   let lineScope=boardScope();
   function currentFilters(){
     if(lineScope===boardScope()||f.alts!=='include')return f;
     const {alts,...standard}=f;
     return standard;
   }
   function update(x,restoring=false){
     if(restoring){lineScope=boardScope();exps=false;}
     f=M.clean(x);active=!!Object.keys(f).length;
     if(!f.marketPeriod)periodBook='';
     else if(restoring||!periodBook)periodBook=H.book;
   }
   function prepare(src){
     if(lineScope!==boardScope()){
       const next=currentFilters();
       lineScope=boardScope();exps=false;
       if(next!==f)update(next);
     }
     const p=f.marketPeriod;
     if(p){
       if(p.stat!==H.stat||H.sport!=='all'&&!p.stat.startsWith(H.sport+'|'))update({...f,marketPeriod:null});
       else if(periodBook!==H.book){
         // Only relax an impossible period after the new app supplies this stat.
         let any=false,exact=false;
         for(const r of src)if((H.book==='all'?!hide.includes(r.offer.platform):H.book===r.offer.platform)&&
              p.stat===r.sport+'|'+r.market.stat){
           any=true;
           if(M.periodKey(r.market.period)===p.period){exact=true;break;}
         }
         if(exact)periodBook=H.book;
         else if(any){update({...f,marketPeriod:null});C.say('Showing all periods available for this market.');}
       }
     }
     pool=src;priceRows=null;quickExpiry=Infinity;priceIndex=null;classify=null;currentTime=C.serverNow();memo=new WeakMap();
     fetchColumns();
     if(f.team||f.match||f.order==='team'||H.view==='games'||(pane==='board'&&inlineLook==='form'))fetchTeam();
   }
   // A glance at the *same* market on other apps belongs beside the player.
   // Build the index once per board revision, only if a visible row needs it.
   // It never re-prices the grade and never matches players on name alone.
   let quickExpiry=Infinity,priceIndex,quickReturn=null,quoteKey='',quotePlayer=null;
   let density='standard',inlineLook='apps';
   const labelOf=id=>({prizepicks:'PP',underdog:'UD',fanduel:'FD',betrivers:'BR',draftkings:'DK',
     betmgm:'MGM',bovada:'BOV',fliff:'FL',betr:'Betr',sleeper:'SL',dabble:'DB',thunderpick:'TP',
     hardrockbet:'HR',caesars:'CZR',unibet_au:'UA',pointsbet_au:'PA',splash:'SP',epick:'EP',hotstreak:'HS',novig:'NV'}[id]||(env.EXTRA||[]).find(x=>x.id===id)?.short||env.exchanges?.get(id)||String(display(id)).slice(0,6));
   function currentSiblings(r,now=currentTime){
     if(!r?.player?.key||!r.event.id||!r.market.stat||!r.market.period)return [];
     if(!priceIndex){
       const map=new Map();
       for(const q of pool){
         const id=M.lineKey(q);
         if(!map.has(id))map.set(id,[]);
         map.get(id).push(q);
       }
       priceIndex=map;
     }
     const group=priceIndex.get(M.lineKey(r))||[];
     const visible=ordered(group).filter(q=>!unavailable(q)&&M.quoteUntil(q,now));
     if(!M.consistent([r,...visible]))return [];
     return visible;
   }
   // Public Record publishes letter groups for CS2/LoL and chance bands
   // for NBA/NFL. A link contains just that group, never a player or offer id.
   function gradeLink(r,probability){
     if(!R.me?.features?.public_record||r?.extra||!r?.scout?.side)return null;
     const grade=M.grade(r,r.scout.side,C.serverNow()), sport=r.sport;
     if(!grade||!finite(probability)||probability<.5||probability>1)return null;
     const letters=sport==='cs2'||sport==='lol';
     if(!letters&&sport!=='nba'&&sport!=='nfl')return null;
     if(letters&&!['A+','A','A-','B+','B','B-'].includes(grade))return null;
     const band=letters?grade:probability>=.65?'65%+':probability>=.60?'60-65%':probability>=.55?'55-60%':'50-55%';
     return {url:'/record#'+sport+'/props/'+encodeURIComponent(band),
       label:grade+' · Open '+spName(sport)+' Public Record, '+(letters?'grade '+grade:'chance group '+band)+' in a new tab'};
   }
   function desktopTile(r){
     if(!r||inlineLook==='none'||H.view==='games'||pane!=='board'||unavailable(r))return '';
     const start=finite(Date.parse(r.event.start_utc))?when(r.event.start_utc):'';
     if(inlineLook==='form'){
       const m=meta(r);
       const items=[];
       if(m.avg!=null)items.push(['Avg L10',fix(m.avg)]);
       if(m.streak)items.push(['Run',m.runSide+' × '+m.streak]);
       if(m.versus!=null)items.push(['L10 vs BE',plus(m.versus)+' pts']);
       if(m.team!=null&&items.length<3)items.push(['Team win',pct(m.team,0)]);
       if(!items.length&&m.l10!=null)items.push(['L10',pct(m.l10,0)]);
       if(items.length)return '<span class="rx-inline rx-inline-data">'+items.map(([a,b])=>'<span>'+text(b,a)+'</span>').join('')+'</span>';
     } else {
       const items=currentSiblings(r).filter(q=>category(q)==='standard');
       const apps=new Map();
       for(const q of items){
         const id=q.offer.platform;
         // Two simultaneous observations on one app can point at different prices.
         if(!apps.has(id))apps.set(id,q);else apps.set(id,null);
       }
       const top=Array.from(apps.values()).filter(Boolean).sort((a,b)=>Number(key(b)===key(r))-Number(key(a)===key(r))||
         preference(a.offer.platform)-preference(b.offer.platform)).slice(0,3);
       if(top.length>1)for(const q of top)quickExpiry=Math.min(quickExpiry,M.quoteUntil(q,currentTime)??Infinity);
       if(top.length>1)return '<span class="rx-inline">'+top.map(q=>{
         const o=q.offer, name=o.platform_label||display(o.platform);
         return '<button type="button" data-hub="expand" data-id="'+e(key(q))+'" aria-haspopup="dialog" title="'+
           e(name+' · '+q.market.stat_label+' '+o.line)+'" aria-label="'+e('Open '+r.player.name+' '+o.line+' '+q.market.stat_label+' on '+name)+'"'+
           (key(r)===key(q)?' class="rx-origin"':'')+'>'+text(o.line,labelOf(o.platform),o.platform)+'</button>';
       }).join('')+'</span>';
     }
     return start?'<span class="rx-inline rx-inline-date"><span>'+text(start,'Starts')+'</span></span>':'';
   }
   function fitTilesNow(){
     const t=$('hub-table'),sample=t?.querySelector('tr[data-record] td.h-c-player');
     if(!sample)return;
     const width=sample.getBoundingClientRect().width;
     const mode=width>=390?'wide':width>=312?'pair':'';
     if(t.dataset.quotes!==mode)t.dataset.quotes=mode;
   }
   /* speed-1222 (SCOUT_FAST_PAGES): the width is read once in the next frame, before it is drawn, not inside every board paint
      (each read there laid the whole page out again: 11 times per open). Same rule, same result on screen. */
   let fitQ=0;
   function fitTiles(){
     if(W.scoutFast!==true||typeof requestAnimationFrame!=='function'){fitTilesNow();return;}
     if(fitQ)return;
     fitQ=requestAnimationFrame(()=>{fitQ=0;fitTilesNow();});
     setTimeout(()=>{if(fitQ){cancelAnimationFrame(fitQ);fitQ=0;fitTilesNow();}},400);     /* a hidden tab draws no frame */
   }
   const observeTable=$('hub-table');
   if(observeTable&&typeof ResizeObserver!=='undefined')new ResizeObserver(()=>fitTilesNow()).observe(observeTable);
   const category=r=>(classify||(classify=M.lineTypes(pool)))(r);
   const buildFrom=W.ScoutResearchBuild?.create({env,dlg,button,openSheet,e,unavailable,spName,category,preference:id=>savedPreference(id)});
   let tickets;
   if(W.ScoutTickets){
     for(const [id,selector] of [['slip','#hub-studio-section [data-studio-panel=slip]'],['mine','#hub-picks-section']]){
       const panel=document.querySelector(selector);
       if(!panel||panel.querySelector('[data-scout-tickets]'))continue;
       const el=document.createElement('div');el.dataset.scoutTickets=id;panel.appendChild(el);
     }
     try{tickets=W.ScoutTickets.create(env);}catch{/* Optional research tool. */}
   }
   let selectedForBuild=[];
   // An explicit line-type filter takes precedence over the ordinary board.
   // Keep the general toggle local to this sport and book.
   const includeAlternates=(view=f)=>!!(view.type||view.alts==='alternate'||
     ((view!==f||lineScope===boardScope())&&(view.alts==='include'||(view===f&&pane==='gaps'&&exps))));
   function toggleAlternates(){
     update({...f,alts:f.alts==='include'?'':'include'});
     page=H.page=0;
   }
   function matches(r,view=f){
     return (H.book!=='all'||!hide.includes(r.offer.platform))&&(!active||M.matches(r,view,meta,currentTime,category));
   }
   function sorted(rows){
     // A draft filter in the open sheet may need the entire pool as well.
     if(pane==='board'&&!dlg.open)priceRows??=rows;
     if(!f.order)return false;
     rows.sort((a,b)=>M.order(meta(a)[f.order],meta(b)[f.order],f.asc)||Date.parse(a.event.start_utc)-Date.parse(b.event.start_utc));
     H.sortBy='research';
     return true;
   }
   const ids=()=>[...new Set(['prizepicks','underdog',...(env.EXTRA||[]).map(x=>x.id),...Array.from($('hub-platform')?.querySelectorAll('[data-hub="book"]')||[],b=>b.dataset.id).filter(x=>x!=='all')])];
   const display=id=>({prizepicks:'PrizePicks',underdog:'Underdog',fanduel:'FanDuel',betrivers:'BetRivers',unibet_au:'Unibet AU',hardrockbet:'Hard Rock Bet',kalshi:'Kalshi',polymarket:'Polymarket',novig:'Novig'}[id]||(env.EXTRA||[]).find(x=>x.id===id)?.label||pool.find(r=>r.offer.platform===id)?.offer.platform_label||id);
   function setApps(a){
     if(appsEdited||!a)return;
     order=M.strings(a.order,40).filter(id=>ids().includes(id));
     hide=M.strings(a.hide,40).filter(id=>ids().includes(id));
     if(hide.length>=ids().length)hide=[];
     density=a.density==='compact'?'compact':'standard';
     inlineLook=['none','form'].includes(a.inlineLook)?a.inlineLook:'apps';
   }
   // Order equivalent offers only. An app preference can never replace a price or a grade.
   const savedPreference=id=>{const i=order.indexOf(id);return i<0?order.length:i;};
   const none=[];
   const displayPriority=()=>sameMember()&&env.ready()?entry.apps:none;
   const preference=id=>{
     const front=displayPriority(), i=front.indexOf(id);
     return i<0?front.length+savedPreference(id):i;
   };
   function ordered(rows,keep){
     if(!hide.length&&!order.length&&!displayPriority().length)return rows;
     const visible=rows.filter(q=>q===keep||q.offer.platform===H.book||!hide.includes(q.offer.platform));
     if(keep&&!visible.length)return [keep];
     return visible.sort((l,r)=>preference(l.offer.platform)-preference(r.offer.platform));
   }
   // A second, full-name picker makes the entire list reachable at large text
   // sizes without moving or duplicating the board's authoritative book buttons.
   for(const mode of host.querySelectorAll('.h-viewmode [data-hub="view"]')){
     mode.title=mode.textContent.trim();mode.setAttribute('aria-label',mode.title);
     mode.insertAdjacentHTML('afterbegin',icon(mode.dataset.id==='list'?'list':'games',18));
   }
   // Reflect the board's *resolved* sport tabs. A checking placeholder, a
   // configured league or a stale count alone never creates an active board.
   const sportsBar=$('hub-sports'),sportMenu=document.createElement('button');
   const competitions={
     nba:['NBA','Basketball','hoops'],wnba:['WNBA','Basketball','hoops'],
     cbb:['CBB','College basketball','hoops'],nfl:['NFL','Football','football'],
     cfb:['CFB','College football','football'],mlb:['MLB','Baseball','diamond'],
     soccer:['Soccer','','pitch'],tennis:['Tennis','','racket'],nhl:['NHL','Hockey','hockey'],
     cs2:['CS2','Counter-Strike 2','reticle'],lol:['LoL','League of Legends','arena'],
     valorant:['Valorant','','valor'],dota:['Dota 2','','arena'],cod:['CoD','Call of Duty','reticle']
   };
   const digital=new Set(['cs2','lol','dota','valorant','cod']);
   sportMenu.className='rx-sport-list';sportMenu.type='button';sportMenu.hidden=true;
   sportMenu.setAttribute('aria-haspopup','dialog');
   sportsBar?.before(sportMenu);
   function sportsNow(){
     return Array.from(sportsBar?.querySelectorAll('button[data-hub="sport"][data-id]:not([hidden]):not(:disabled)')||[])
       .map(el=>({id:el.dataset.id,on:el.getAttribute('aria-pressed')==='true',note:el.dataset.inventory,
         amount:el.querySelector('span:not(.h-n-wait)')?.textContent.trim()||''}));
   }
   // While a board or the list of sports is still arriving both numbers climb
  // ("1 sport", "3 sports", "8 sports"). Show the last complete number, or
  // none, until the answer is there. Never wait longer than eight seconds.
  let arrivingSince=0,settleTimer=0,settledSports=null,fewerSince=0,firstSince=0,settledApps=null;
  const settleLater=()=>{if(!settleTimer)settleTimer=setTimeout(()=>{settleTimer=0;paintSports();paintApps();},250);};
  function arriving(){
    if(!H.loading&&!sportsBar?.querySelector('[data-reserving]')){arrivingSince=0;return false;}
    if(!arrivingSince)arrivingSince=Date.now();
    if(Date.now()-arrivingSince>8000)return false;
    settleLater();
    return true;
  }
  let lastSport='', alignFrame=0, stayed=false;
   // A count update is not a request to move the strip. Avoid measuring layout
   // during mutation delivery, especially while a board is still being built.
   function anchorSport(shown,resized=false){
     if(!sportsBar||H.section!=='board'||!matchMedia('(max-width:780px)').matches)return;
     const current=shown.find(x=>x.on);
     if(!current){lastSport='';cancelAnimationFrame(alignFrame);return;}
     const key=current.id+'|'+shown.map(o=>o.id).join('+');
     if(key===lastSport)return;
     // A tapped sport that is already in full view stays under the finger,
     // also when the counts of the other sports arrive a moment later.
     const before=lastSport.split('|')[0];
     if(before&&before!==current.id)stayed=true;
     lastSport=key;
     cancelAnimationFrame(alignFrame);
     // ResizeObserver already runs after layout, before the new width is
     // painted. Waiting a frame here could leave a selected tab under Apps
     // while WebKit finishes building the board. Scrolling changes no sizes.
     if(resized)alignSport();
     else alignFrame=requestAnimationFrame(alignSport);
   }
   function alignSport(){
     if(!sportsBar.isConnected||H.section!=='board'||!sportsBar.clientWidth){lastSport='';return;}
     if(sportsBar.scrollWidth<=sportsBar.clientWidth)return;
     const entries=Array.from(sportsBar.querySelectorAll('button[data-hub=sport][data-id]:not([hidden]):not(:disabled)'))
       .filter(b=>b.getClientRects().length);
     const index=entries.findIndex(b=>b.getAttribute('aria-pressed')==='true');
     if(index<0)return;
     if(stayed){
       const bar=sportsBar.getBoundingClientRect(),tab=entries[index].getBoundingClientRect();
       if(tab.left>=bar.left+9&&tab.right<=bar.right-14)return;
     }
     // Show the selected sport next to its peers. Reserve room for the
     // whole label at either extreme and leave member-initiated scroll alone.
     const bounds=sportsBar.getBoundingClientRect(),selected=entries[index],type=digital.has(selected.dataset.id);
     let first=selected;
     for(let i=index-1;i>=0;i--){
       const b=entries[i];
       if(b.dataset.id!=='all'&&digital.has(b.dataset.id)!==type)break;
       if(selected.getBoundingClientRect().right-b.getBoundingClientRect().left>bounds.width-26)break;
       first=b;
     }
     const margin=first===entries[0]?0:9;
     sportsBar.scrollLeft+=first.getBoundingClientRect().left-bounds.left-margin;
   }
   function paintSports(){
     const all=sportsNow(),rows=all.filter(x=>x.id!=='all');
     const checking=!!sportsBar?.querySelector('[data-reserving]')||rows.some(x=>x.note==='Checking');
     const count=rows.filter(x=>!x.note).length,open=dlg.open&&dlg.dataset.kind==='sports';
     sportMenu.hidden=!open&&!rows.length;
     sportMenu.setAttribute('aria-expanded',String(open));
     const label=count+(count===1?' sport':' sports');
     sportMenu.setAttribute('aria-label','Choose a sport, '+label+' with lines'+(checking?', checking more':''));
     if(!arriving()){
      // A tap on another sport takes one out of the row for a moment. A
      // smaller number counts only once it has stood for two seconds.
      // The very first number waits a second, so the button never says
      // "1 sport" while the other sports are on their way.
      if(settledSports===null&&count){
        if(!firstSince)firstSince=Date.now();
        if(Date.now()-firstSince<1000)settleLater();
        else settledSports=count;
      }else if(count<(settledSports||0)){
        if(!fewerSince)fewerSince=Date.now();
        if(Date.now()-fewerSince<2000)settleLater();
        else{settledSports=count;fewerSince=0;}
      }else{settledSports=count||null;fewerSince=0;}
    }
    const shown=settledSports?settledSports+(settledSports===1?' sport':' sports'):'Sports';
    // The room of the coming number is kept from the start: the row beside it does not move when it is said.
    const content='<span'+(!settledSports&&count?' data-room="'+label+'"':'')+'>'+shown+'</span>'+icon('down',15);
     if(sportMenu.dataset.html!==content){sportMenu.innerHTML=content;sportMenu.dataset.html=content;}
      anchorSport(all);
     if(!open)return;
     const pick=({id,on,amount,note})=>{
       const [title,sub,symbol]=id==='all'?['All sports','','board']:competitions[id]||[SPORTS[id]||id.toUpperCase(),'','board'];
       const total=!note&&/^\d+$/.test(amount)?Number(amount).toLocaleString('en-US'):'';
       return button('chooseSport','<span class="rx-game-icon">'+icon(symbol,21)+'</span><span class="rx-game-name"><strong>'+e(title)+'</strong>'+
         (note||sub?'<small>'+e(note||sub)+'</small>':'')+'</span>'+
         (total?'<span class="rx-game-count">'+e(total)+'</span>':'')+
         (on?'<span class="rx-game-check">'+icon('check',15)+'</span>':''),id,'aria-pressed="'+on+'"');
     };
     const group=(name,items)=>items.length?'<section aria-label="'+name+'"><h3>'+name+'</h3><div>'+items.map(pick).join('')+'</div></section>':'';
     const book=H.book&&H.book!=='all'?display(H.book):'All apps';
     const field=group('Sports',rows.filter(x=>!digital.has(x.id))), arena=group('Esports',rows.filter(x=>digital.has(x.id)));
     const first=sportPriority(rows.map(x=>x.id))[0];
     setMarkup(dlg.querySelector('.rx-sports-menu'),
       '<p>'+e(book)+' · '+label+' with lines'+(checking?' · Checking more…':'')+'</p>'+
       all.filter(row=>row.id==='all').map(pick).join('')+
       (digital.has(first)?arena+field:field+arena));
   }
   if(sportsBar&&typeof MutationObserver!=='undefined'){
     if(typeof ResizeObserver!=='undefined'){
       let lastWidth=-1;
       new ResizeObserver(entries=>{
         const w=entries[0].contentRect.width;
         if(w===lastWidth)return;
         lastWidth=w;lastSport='';
         if(w)anchorSport(sportsNow(),true);
       }).observe(sportsBar);
     }else window.addEventListener('resize',()=>{lastSport='';anchorSport(sportsNow());});
     new MutationObserver(paintSports).observe(sportsBar,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:['disabled','aria-pressed','hidden']});
   }
   sportMenu.addEventListener('click',()=>{
     openSheet('<h2 id="rx-title">Choose a sport</h2><div class="rx-sports-menu"></div>','','sports');
     paintSports();
   });
   const appMenu=document.createElement('button');
   appMenu.type='button';appMenu.className='rx-book-list';appMenu.hidden=true;
   appMenu.setAttribute('aria-haspopup','dialog');
   $('hub-title')?.parentNode?.after(appMenu);
   appMenu.addEventListener('click',()=>{
     openSheet('<h2 id="rx-title">Choose an app</h2><p>See one platform or compare the apps on your board.</p><div class="rx-book-menu"></div>',
       button('manage','Manage apps')+button('close','Done','','class="rx-primary"'),'books');
     paintApps();
   });
   function bookItems(){
     const rows=Array.from($('hub-platform')?.querySelectorAll('[data-hub="book"]:not([hidden]):not(.rx-skip)')||[]);
     return rows.map(el=>({id:el.dataset.id,el,n:el.querySelector('small, .h-count-badge, span')?.textContent.trim()||''}))
        .sort((a,b)=>a.id==='all'?-1:b.id==='all'?1:preference(a.id)-preference(b.id));
   }
   function paintApps(){
     const rows=bookItems(),count=rows.filter(v=>v.id!=='all').length;
     const picked=rows.find(v=>v.id===H.book&&v.id!=='all');
     const label=picked?display(picked.id):'All apps';
     appMenu.hidden=!count&&!hide.length;
     appMenu.setAttribute('aria-expanded',String(dlg.open&&dlg.dataset.kind==='books'));
     appMenu.setAttribute('aria-label','Choose an app, '+label+' selected, '+count+' available');
     if(!arriving())settledApps={sport:H.sport,count};
    // Another sport's number keeps its room but is not shown as this one's.
    const known=settledApps?.sport===H.sport;
    const html=(picked?bookLogo(picked.id)+'<b>'+e(labelOf(picked.id))+'</b>':'Apps <b'+(known?'':' style="visibility:hidden"')+'>'+(settledApps?.count??count)+'</b>')+icon('down',14);
     if(appMenu.dataset.value!==html){appMenu.innerHTML=html;appMenu.dataset.value=html;}
     if(dlg.open&&dlg.dataset.kind==='books'){
       const cells=rows.map(({id,el,n})=>{
         const name=id==='all'?'All apps':display(id);
         const selected=id===H.book;
         return button('book','<span class="rx-book-mark">'+(id==='all'?icon('board',17):bookLogo(id)+e((el.firstChild?.textContent||labelOf(id)).trim().slice(0,5)))+
         '</span><strong>'+e(name)+'</strong>'+(n?'<small>'+e(/^\d+$/.test(n)?Number(n).toLocaleString('en-US'):n)+'</small>':'')+
         '<span class="rx-book-check">'+(selected?icon('check',16):'')+'</span>',id,'aria-pressed="'+selected+'"');
       }).join('');
       const menu=dlg.querySelector('.rx-book-menu');
       setMarkup(menu,cells);pickerLogos(menu);
     }
   }
   const bookBar=$('hub-platform');
   if(bookBar&&allowed().length)for(const [id,short] of env.exchanges||[]){
     const b=document.createElement('button');
     b.type='button';b.dataset.hub='book';b.dataset.id=id;b.hidden=true;b.textContent=short;
     b.setAttribute('aria-pressed','false');b.title=display(id)+' · Exchange contract asks (research only)';
     b.setAttribute('aria-label',b.title);bookBar.appendChild(b);
   }
   if(bookBar&&typeof MutationObserver!=='undefined'){
     let pending=false;
     new MutationObserver(()=>{
       if(pending||H.section!=='board')return;
       pending=true;requestAnimationFrame(()=>{pending=false;paintApps();});
     }).observe(bookBar,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['hidden','aria-pressed']});
   }
   let lastBook='';
   function followBook(){
     if(lastBook===H.book||!bookBar)return;
     lastBook=H.book;
     const selected=bookItems().find(x=>x.id===H.book);
     if(!selected)return;
     const el=selected.el;
     requestAnimationFrame(()=>{
       if(!el.isConnected||el.hidden||H.book!==selected.id)return;
       const bounds=bookBar.getBoundingClientRect(),pos=el.getBoundingClientRect();
       if(pos.left<bounds.left||pos.right>bounds.right-6)
         bookBar.scrollLeft+=pos.left-bounds.left;
     });
   }
   function appOrder(){
     const b=$('hub-platform');if(!b)return;
     const shown=[...new Set([...displayPriority(),...order])];
     for(const el of b.querySelectorAll('[data-hub="book"]')){
       const s=el.dataset.id,i=shown.indexOf(s);
       el.classList.toggle('rx-skip',hide.includes(s)&&s!==H.book);
       el.style.order=s==='all'?'-100':i<0?'':String(i-60);
       // bookItems reads the button's first text node and its count separately.
       if(!el.hidden&&!el.classList.contains('rx-skip')&&logoIds.has(s)&&!el.querySelector('.pg-book-logo'))
         el.insertAdjacentHTML('beforeend',bookLogo(s));
     }
   }
   const allAppIds=()=>[...new Set([...order,...ids()])];
   function removeExtras(){
     host.classList.remove('rx-replace','rx-games','rx-special-sort');area.hidden=true;area.replaceChildren();
     if($('hub-games-body'))$('hub-games-body').classList.remove('rx-skip');
   }
   function home(){pane='board';page=0;removeExtras();}
   function sport(){
     exps=false;
     // The next board can be empty, loading, or have only one market. Retire
     // the old shortcuts synchronously, including the directory behind them.
     rowKept=!marketNav.hidden;
     directory=[];lastMarket='';marketNav.hidden=true;marketNav.replaceChildren();
     page=0;crowdMode='';situation='any';club=market=position=competition=search=chosen='';
     const {games,teams,tiers,rival,role,periods,marketPeriod,...rest}=f;
     if(rest.alts==='include')delete rest.alts;
     focusDefense='';update(rest);
   }
   function clear(){exps=false;update({});page=0;situation='any';crowdMode='';}
   function resetOrder(){const {order,asc,...rest}=f;update(rest);}
   // community-1223: with members' slips on, Community stands beside Props and Form at every width. Off, the row is as it was.
   const front=()=>slips?['board','form','community']:['board','form'];
   const paneIds=()=>[...front(),...Object.keys(panes).filter(id=>!front().includes(id))];
   const paneText=(id,from)=>id==='community'&&slips?'Slips members shared, with their grades':from[id];
   // Every loaded offer, not just a player's first card. A market is always the hub's
   // own sport|stat key, even when two fantasy providers use the same display name.
   let directory=[], marketSearch='',marketTab='all',lastMarket='';
   let rowKept=false;
   // Only a display preference. Store no player, member or betting information.
   try{H.marketRates=localStorage.getItem('pg:market-rates')==='1';}catch{}
   const marketText = s=>String(s||'').toLowerCase().replace(/[^a-z0-9]+/g,'');
   const fantasyMarket = r=>/fantasy/i.test(r.name+' '+r.id+' '+r.alias);
   const shortMarkets={pra:'PRA',pr:'PTS + REB',pa:'PTS + AST',ra:'REB + AST',threes:'3PT made',stocks:'STL + BLK'};
   const longMarkets={pra:'Points rebounds assists',pa:'Points assists',ra:'Rebounds assists',pr:'Points rebounds',threes:'Threes 3pt 3 pointers made',stocks:'Steals blocks',hs:'HS Headshots'};
   function marketMatches(r,q){
     const books=Array.from(r.ids,labelOf);
     // Match words across a sport, one market and its available apps. Keep
     // the previous compact spellings (such as "3ptmade") for short queries.
     const hit=env.searchDirectory?.(r,marketSearch,books);
     if(hit!=null)return hit;
     return [...r.labels,r.short,longMarkets[r.stat],SPORTS[r.sport],r.sport,...r.apps,...books].some(s=>marketText(s).includes(q));
   }
   const marketLogos = ids=>{
     const marks=Array.from(ids).slice(0,2).map(bookLogo).join('');
     return marks?'<span class="rx-market-marks" aria-hidden="true">'+marks+'</span>':'';
   };
   /* the name the row and the card print (upgrade-cards.js statName); the feed's own names stay searchable in labels */
   const printed=r=>String(globalThis.scoutNames?.statName?.(r)||r.market.stat_label||r.market.stat);
   function collectMarket(x,r){
     x.n++;
     if(finite(r.scout?.projection))x.projected++;
     x.apps.add(r.offer.platform_label||display(r.offer.platform));
     x.ids.add(r.offer.platform);
     x.labels.add(r.market.stat_label||x.name);x.labels.add(x.name);
     if(x.name!==r.market.stat_label&&r.market.stat_label)x.alias=r.market.stat_label;
   }
   function loadMarkets(){
     const groups=new Map(), stat=H.stat||'all';
     // Reopening the same family can change its period. Keep every other filter.
     const view=f.marketPeriod?{...f,marketPeriod:null}:f;
     const scope=stat==='all'?null:{...env.boardFilter(),stat:'all'};
     for(const r of scope?pool:list){
       if(scope&&(!env.matches(r,scope)||!matches(r,view)||!includeAlternates(view)&&env.playerAlternate?.(r)))continue;
       const id=r.sport+'|'+r.market.stat;
       let x=groups.get(id);
       if(!x){
         const name=printed(r),pair=String(r.player.name||'').includes(' + ');
         const short=pair?name.replace(/\s*\(combo\)$/i,'')+' duo':shortMarkets[r.market.stat]||name;
         x={id,name,short,pair,stat:r.market.stat,sport:r.sport,n:0,projected:0,apps:new Set(),ids:new Set(),labels:new Set(),alias:''};
         x.periods=new Map();
         groups.set(id,x);
       }
       collectMarket(x,r);
       const period=M.periodKey(r.market.period);
       if(!period)continue;
       let bucket=x.periods.get(period);
       if(!bucket){
         const name=M.familyName(printed(r)||x.name);
         bucket={id,name,short:name,pair:x.pair,stat:x.stat,sport:x.sport,period,period_label:r.market.period_label||r.market.period,
           n:0,projected:0,apps:new Set(),ids:new Set(),labels:new Set(),alias:''};
         x.periods.set(period,bucket);
       }
       collectMarket(bucket,r);
     }
     for(const x of groups.values())if(x.periods.size>1){
       x.name=M.familyName(x.name);x.short=M.familyName(x.short);
     }
     M.labelScopes?.(groups);
     return [...groups.values()].sort((a,b)=>Number(fantasyMarket(b))-Number(fantasyMarket(a))||b.n-a.n||a.id.localeCompare(b.id));
   }
   function drawMarkets(mode){
     if(!['board','form'].includes(mode)){
       marketNav.hidden=true;
       return;
     }
     // H.shown can include a first page for a sport the member just left.
     // Only that sport and All have to wait for its full market directory.
     const early=H.shown&&(H.sport==='all'||R.boards[H.sport]?.early);
     // After a tap on another sport the row that was there holds its place, so
     // the cards do not land lower than their outlines.
     const waiting=rowKept&&!early&&H.loading&&!list.length&&(H.sport==='all'?allowed():[H.sport]).every(s=>!R.boards[s]?.at);
     if(!waiting)rowKept=false;
     if(early||waiting){
       // A first-page packet has no reliable total. Keep the buttons in
       // place. The same delegated first-page handler replays a tap after
       // the complete board arrives, without showing partial markets.
       marketNav.hidden=false;
       setMarkup(marketNav,button('markets',icon('explore',15)+'<span>Markets</span>','',
         'class="rx-markets-open" aria-label="Browse markets" aria-haspopup="dialog"'+(waiting?' disabled':''))+
         '<div class="rx-market-rail"><span class="rx-market-wait" role="status">Loading markets…</span></div>');
       lastMarket='';
       return;
     }
     directory=loadMarkets();
     const current=directory.find(x=>x.id===H.stat);
     const canToggle=!f.type&&(!f.alts||f.alts==='include')&&(H.alternateCount>0||f.alts==='include');
     marketNav.hidden=!canToggle&&directory.length<2&&!(directory[0]?.periods.size>1)&&H.stat==='all'&&!moreCount(H.sport)&&!directory.some(x=>x.id==='cs2|hs');
     if(marketNav.hidden&&marketNav.firstElementChild){lastMarket='';marketNav.replaceChildren();}
     if(!marketNav.hidden){
       const all=button('markets',icon('explore',15)+'<span>Markets</span><b>'+directory.length+'</b>','',
         'class="rx-markets-open" aria-label="Browse '+directory.length+' markets" aria-haspopup="dialog"');
       const fantasy=directory.filter(fantasyMarket);
       const single=H.sport!=='all';
       // Keep the chosen market and All within a thumb's reach. Different
       // scoring systems are separate choices in the provider chooser.
       const options=single?directory.filter(x=>!fantasyMarket(x)&&x!==current):[];
       // Surface Headshots beside All even when kills outnumber them or the player cards are grouped.
       if(H.sport==='cs2')options.sort((a,b)=>Number(b.stat==='hs')-Number(a.stat==='hs'));
       const chip=x=>button('market',(fantasyMarket(x)?marketLogos(x.ids):'')+e(x.short)+(x.id==='cs2|hs'||x.id==='cs2|kills'?' <b>'+x.n+'</b>':''),x.id,'title="'+e(x.name)+'" aria-pressed="'+(x.id===H.stat)+'"');
       let promo='';
       if(fantasy.length&&!(current&&fantasyMarket(current))){
         const ids=new Set(fantasy.flatMap(x=>Array.from(x.ids)));
         promo=fantasy.length===1&&single?chip(fantasy[0]):button('markets',marketLogos(ids)+'Fantasy','fantasy','aria-haspopup="dialog" aria-label="Browse fantasy markets"');
       }
       let rail=moreLink(H.sport)+options.map(chip).join('');
       if(!single&&directory.some(x=>x.pair))rail+=button('markets','Duos','pairs','aria-haspopup="dialog" aria-label="Browse duo markets"');
       const reset=button('market','All','all','aria-label="All markets" aria-pressed="'+(H.stat==='all')+'"');
       const alt=canToggle?button('include-alts','Alt lines','',
         'aria-pressed="'+(f.alts==='include')+'" aria-label="Include alternate lines, Goblins and Demons" title="Include alternate lines, Goblins and Demons"'):'';
       // Don't push Headshots, the chosen stat or a fantasy shortcut off the phone.
       rail=(current?chip(current):'')+promo+(H.sport==='cs2'?rail+alt:alt+rail);
       setMarkup(marketNav,all+'<div class="rx-market-rail">'+reset+rail+'</div>');
       if(lastMarket!==H.sport+'|'+H.stat){
         lastMarket=H.sport+'|'+H.stat;
         marketNav.lastElementChild.scrollLeft=0;
       }
     }
     if(dlg.open&&dlg.dataset.kind==='markets')marketOptions();
   }
   function marketOptions(){
     const results=dlg.querySelector('.rx-market-results');if(!results)return;
     const q=marketText(marketSearch),seen=new Map(),period=dlg.querySelector('[data-rxf=market-period]')?.value;
     const add=x=>{if(!seen.has(x.sport))seen.set(x.sport,[]);seen.get(x.sport).push(x);};
     for(const x of directory){
       if((marketTab==='fantasy'&&!fantasyMarket(x))||(marketTab==='pairs'&&!x.pair))continue;
       if(!period&&(!q||marketMatches(x,q)))add(x);
       else for(const item of x.periods.values()){
         if((!period||period===item.period)&&(!q||marketMatches(item,q)))add(item);
       }
     }
     const countLabel=n=>n.toLocaleString('en-US')+(n===1?' line':' lines');
     const rows=[...seen].map(([sp,items])=>'<section><h3>'+e(SPORTS[sp]||sp.toUpperCase())+
       (items.length>1?'<span>'+countLabel(items.reduce((n,x)=>n+x.n,0))+'</span>':'')+'</h3>'+
       items.map(x=>{
         const tag=(x.pair&&!/combo/i.test(x.name)?' · Duo':'')+(x.period?' · '+x.period_label:'');
         const pressed=x.id===H.stat&&x.period===f.marketPeriod?.period;
         const detail=(x.apps.size===1?[...x.apps][0]:x.apps.size+' apps')+(x.projected?' · '+x.projected.toLocaleString('en-US')+' projected':'');
         return button('market',marketLogos(x.ids)+'<span class="rx-market-copy">'+text(x.name+tag,detail)+'</span><span class="rx-market-size">'+countLabel(x.n)+icon('arrow',15)+'</span>',x.id,(x.period?'data-period="'+e(x.period)+'" ':'')+'aria-pressed="'+pressed+'"');
       }).join('')+'</section>').join('');
     const moreLinks=marketTab==='all'&&!q&&!period?(H.sport==='all'?allowed():[H.sport]).map(moreLink).join(''):'';
     const empty='<p role="status">No matching markets in this view.</p>'+
       (period?button('market-all-periods','Search all periods','','class="rx-remove-period"'):'');
     setMarkup(results,(moreLinks?'<section class="rx-browse-more">'+moreLinks+'</section>':'')+(rows||(!moreLinks?empty:'')));
     const summary=dlg.querySelector('#rx-market-total');
     if(summary){
       const n=results.querySelectorAll('[data-rx=market]').length;
       summary.textContent=n===1?'1 matching market':n+' matching markets';
     }
     for(const b of dlg.querySelectorAll('[data-rx=market-tab]'))b.setAttribute('aria-pressed',String(b.dataset.rid===marketTab));
   }
   // Large slates keep the entire alternate catalog on the server. Search all
   // of it on demand and discard the private rows as soon as this view closes.
   let more=null,moreBack=null,moreTimer,moreExpire;
   const moreTick=()=>W.scoutNow?.()??Date.now();
   const moreCount=sp=>!['all','prizepicks'].includes(H.book)||H.book==='all'&&hide.includes('prizepicks')||
     !allowed().includes(sp)?0:Number(R.boards[sp]?.coverage?.ladder_more)||0;
   function moreLink(sp){
     const n=moreCount(sp);
     if(!n)return '';
     return button('more-lines',marketLogos(['prizepicks'])+'More '+(H.sport==='all'?e(SPORTS[sp]||sp)+' ':'')+'lines',sp,'aria-haspopup="dialog"');
   }
   const moreState=()=>more&&dlg.open&&dlg.dataset.kind==='more-lines'&&allowed().includes(more.sp);
   function dropMore(){
     clearTimeout(moreTimer);clearTimeout(moreExpire);more=null;
   }
   function browseMore(sp,back){
     if(!moreCount(sp)){C.say('The board has changed. Refresh for current lines.');return;}
     dropMore();
     const stat=back?.stat||'',player=back?.player||'';
     more={sp,player,stat,offset:0,rows:new Map(),until:0,number:0};
     openSheet('<h2 id="rx-title">More '+e(SPORTS[sp]||sp)+' lines</h2>'+
       '<p class="rx-group-note">'+bookLogo('prizepicks')+'PrizePicks · Alternate lines only</p>'+
       '<div class="rx-market-tools"><input type="search" data-rxf="more-player" aria-label="Search by player" autocomplete="off" maxlength="80" placeholder="Find a player" value="'+e(player)+'">'+
       '<select aria-label="Stat" data-rxf="more-stat"><option value="">All stats</option></select></div>'+
       '<div class="rx-market-results" aria-live="polite"></div>',
       button('more-prev','Previous','','disabled')+'<span role="status"></span>'+button('more-next','Next','','disabled'),'more-lines');
     requestMore(back?.offset||0,back?.selected);
   }
   async function requestMore(offset=0,focus=null){
     if(!moreState())return;
     clearTimeout(moreTimer);clearTimeout(moreExpire);
     const ctx=more, req=++ctx.number, box=dlg.querySelector('.rx-market-results'),prev=dlg.querySelector('[data-rx=more-prev]'),
       next=dlg.querySelector('[data-rx=more-next]'),status=dlg.querySelector('footer [role=status]'),limit=32;
     const active=()=>moreState()&&more===ctx&&ctx.number===req;
     ctx.rows.clear();ctx.offset=offset;ctx.next=null;prev.disabled=next.disabled=true;
     status.textContent='';box.innerHTML='<p>Checking current lines…</p>';
     const retry=msg=>{
       ctx.rows.clear();box.innerHTML='<p>'+e(msg)+'</p>'+button('more-retry','Refresh lines');
       status.textContent='';prev.disabled=next.disabled=true;
     };
     try{
       const page=await api('market-more?'+new URLSearchParams({sport:ctx.sp,player:ctx.player,stat:ctx.stat,limit,offset}));
       if(!active())return;
       if(!Array.isArray(page?.records)||page.sport!==ctx.sp||!Number.isSafeInteger(page.total))throw Error();
       ctx.until=Date.parse(page.expires_at);
       if(!(ctx.until>moreTick()))return retry('This set of lines has expired.');
       if(offset&&offset>=page.total)return requestMore(0);
       const field=dlg.querySelector('[data-rxf=more-stat]');
       setMarkup(field,'<option value="">All stats</option>'+(page.markets||[]).map(m=>'<option value="'+e(m.stat)+'">'+e(m.label)+'</option>').join(''));
       if(ctx.stat&&![...field.options].some(o=>o.value===ctx.stat)){ctx.stat='';return requestMore(0);}
       field.value=ctx.stat;
       const rows=[];
       for(const r of page.records){
         if(!r?.price_ladder_only||r.sport!==ctx.sp||r.offer?.platform!=='prizepicks'||r.slip_ok||C.started(r)||!finite(r.offer.line))continue;
         const id=key(r), over=r.offer.over?.offered, under=r.offer.under?.offered;
         if(!over&&!under||ctx.rows.has(id))continue;
         ctx.rows.set(id,r);
         const sides=over&&under?'Over / Under':over?'Over':'Under', kind=r.market.line_type==='goblin'?'Goblin':r.market.line_type==='demon'?'Demon':'Alternate';
         const meta=[printed(r),r.market.period_label].filter(Boolean).map(e).join(' · ');
         const options=r.ladder_size>1?r.ladder_size+' lines':kind;
         rows.push(button('more-open','<span class="rx-market-copy"><b>'+e(r.player.name)+'</b><small>'+meta+'</small><small>'+e(r.event.label||'')+'</small></span>'+
           '<span class="rx-more-offer"><small>'+sides+'</small><b>'+e(String(r.offer.line))+'</b><small>'+e(options)+'</small></span>',id));
       }
       ctx.next=page.next_offset;prev.disabled=!offset;next.disabled=ctx.next==null;
       status.textContent=page.total?(offset+1)+' to '+Math.min(offset+limit,page.total)+' of '+page.total.toLocaleString():'';
       box.innerHTML=rows.length?'<section>'+rows.join('')+'</section>':'<p>No current matches. Try another player or stat.</p>';
       dlg.querySelector('.rx-inner').scrollTop=0;
       if(focus){
         const target=[...box.querySelectorAll('button')].find(b=>b.dataset.rid===focus);
         if(target){target.focus({preventScroll:true});target.scrollIntoView({block:'center'});}
       }
       moreExpire=setTimeout(()=>{if(active())retry('These prices have expired.');},Math.max(1,ctx.until-moreTick()));
     }catch(err){if(active())retry('Could not load these lines.');}
   }
   function moreInput(target){
     if(!moreState())return;
     if(target.dataset.rxf==='more-stat'){more.stat=target.value;return requestMore(0);}
     more.player=target.value.trim();more.rows.clear();more.number++;
     clearTimeout(moreTimer);
     dlg.querySelector('.rx-market-results').innerHTML='<p>Searching…</p>';
     moreTimer=setTimeout(()=>requestMore(0),240);
   }
   function moreCard(id){
     if(!moreState())return;
     const r=more.rows.get(id);
     if(!r||moreTick()>=more.until||C.started(r))return requestMore(more.offset);
     const {sp,stat,player,offset}=more;
     moreBack={sp,stat,player,offset,selected:id};
     dlg.close();
     (H.cardRecs||(H.cardRecs=new Map())).set(id,r);
     env.openCard(id,'overview');
   }
   function backToMore(id,restore){
     const back=moreBack;moreBack=null;
     if(!restore||!back||back.selected!==id||H.section!=='board'||!moreCount(back.sp))return false;
     browseMore(back.sp,back);return true;
   }
   function marketSheet(tab){
     marketSearch='';marketTab=tab||'all';
     const periods=new Map();
     for(const x of directory)for(const [key,p]of x.periods)if(!periods.has(key))periods.set(key,p.period_label);
     const tabs=[['all','All'],...(directory.some(fantasyMarket)?[['fantasy','Fantasy']]:[]),...(directory.some(x=>x.pair)?[['pairs','Duos']]:[])];
     openSheet('<h2 id="rx-title">Find a market</h2><div class="rx-market-tools"><label class="rx-market-field">'+icon('marketLens',18)+'<input type="search" aria-label="Search markets" autocomplete="off" autocorrect="off" autocapitalize="off" enterkeyhint="search" aria-controls="rx-market-results" aria-describedby="rx-market-total" placeholder="Stat, period, sport or app" data-rxf="market-search"></label>'+
       (periods.size>1?'<label class="rx-market-field">'+icon('periodClock',18)+
         sel('market-period','',[['','All periods'],...periods],'Market period')+icon('down',15)+'</label>':'')+
       (tabs.length>1?'<div>'+tabs.map(([k,name])=>button('market-tab',name,k)).join('')+'</div>':'')+'</div><span id="rx-market-total" class="u-sr" role="status"></span><div class="rx-market-results" id="rx-market-results"></div>',
       '<div class="rx-market-rates" role="group" aria-label="Past hits on the board"><span>Past hits</span>'+
       button('market-format','Count','count','aria-pressed="'+(!H.marketRates)+'"')+
       button('market-format','%','rate','aria-label="Percentage" aria-pressed="'+!!H.marketRates+'"')+
       '</div>'+button('close','Done','','class="rx-primary"'),'markets');
     marketOptions();
   }
   function selectMarket(id,period){
     const field=$('hub-stat'),family=directory.find(x=>x.id===id),scope=period&&family?.periods.get(period);
     if(id!=='all'&&(!family||period&&!scope)){C.say('This market has closed. Choose another market.');return;}
     // The standard stat filter stays intact for saved views, alerts and Build.
     const next=H.stat===id&&!period&&!f.marketPeriod?'all':id;
     if(![...field.options].some(o=>o.value===next)){C.say('The board changed. Choose a current market.');return;}
     if(dlg.open)dlg.close();
     if(scope||f.marketPeriod)update({...f,marketPeriod:scope?{stat:id,period,label:scope.period_label}:null});
     page=0;field.value=next;field.dispatchEvent(new Event('change',{bubbles:true}));
   }
   function drawBar(){
     const mode=H.view==='games'?'games':pane, near=front().includes(mode), word=near?'Explore':compact[mode]||panes[mode];
     const feed=mode==='community'&&!!slips&&!slips.tracked();       // members' slips: Build and Refine act on board lines, sharing takes their place
     const privateFeed=feed&&R.me?.features?.demo_member===true&&R.me.features.community_demo===true;
     const readOnly=feed&&!privateFeed&&R.me?.features?.community_read_only===true;
     const count=Object.keys(f).filter(x=>!['asc','periods','role','marketPeriod'].includes(x)).length;
     const tabs=paneIds().map(id=>button('pane',panes[id],id,'aria-pressed="'+(id===mode)+'" title="'+paneText(id,labels)+'"')).join('');
     const links=(!feed&&!env.exchanges?.has(H.book)&&!(list.length&&list.every(r=>r.comparison_only))&&buildFrom?.allows(mode)?button('use-view',(slips?'<i class="rx-build-mark">'+icon('build',18)+'</i>':'')+'Build<span> from view</span>','','aria-label="Build from this view" aria-haspopup="dialog" title="Auto-build from these lines"'):'')+(privateFeed?'':button('share',icon('link'),'','aria-label="Copy link to this view" title="Copy link to this view"'));
     const mobile=button('more',(slips?'<i class="rx-explore-mark">'+icon(near?'explore':mode,18)+'</i><span>'+word+'</span>':word)+icon('down',14),'','aria-haspopup="dialog" aria-label="Explore research views" class="rx-explore" aria-expanded="'+(dlg.open&&dlg.dataset.kind==='pages')+'" aria-pressed="'+!near+'"');
     const markup='<div class="rx-tabs">'+tabs+mobile+'</div><div class="rx-actions">'+links+(readOnly?'':feed?button('share-slip',icon('send',16)+'<span>Share<i> my slip</i></span>','','class="rx-share-slip" aria-label="Share my slip" aria-haspopup="dialog"'):button('filters',icon('filters')+(slips?'<span> Refine</span>':' Refine')+(count?'<b>'+count+'</b>':''),'','aria-label="Refine board'+(count?', '+count+' active '+(count===1?'filter':'filters'):'')+'" aria-haspopup="dialog" aria-expanded="'+(dlg.open&&dlg.dataset.kind==='filters')+'"'))+'</div>';
     setMarkup(bar,markup);
     host.classList.toggle('rx-special-sort',!!f.order);
     if(f.order){
       const note=$('hub-sort-note');
       if(note){note.hidden=false;note.textContent=orderNames[f.order]+(f.asc?' ↑':' ↓');}
     }
     const chips=$('hub-chips');
     if(chips){
       chips.querySelectorAll('[data-rx]').forEach(b=>b.remove());
       if(f.marketPeriod)chips.insertAdjacentHTML('beforeend',button('market-period-clear',e(f.marketPeriod.label)+' ×','',
         'class="rx-clear" aria-label="Show all periods for this market"'));
       if(count)chips.insertAdjacentHTML('beforeend',button('reset',e(f.rival?'vs '+f.rival+(f.role?' · '+f.role:''):'Research')+' · '+count+' ×','','class="rx-clear" aria-label="Clear research filters"'));
     }
   }
   function setMarkup(node,html){
     if(node._rx===html&&node.firstElementChild&&(node.id!=='hub-games-body'||node.firstElementChild.matches('.rx-head')))return;
     const on=node.contains(document.activeElement)?document.activeElement:null;
     const name=on?.dataset.rxf, id=on?.dataset.rid, act=on?.dataset.rx;
     const scroll=Array.from(node.querySelectorAll('.rx-scroll,.rx-tabs')).map(o=>o.scrollLeft);
     const left=on?.selectionStart,right=on?.selectionEnd;
     const expanded=new Set(Array.from(node.querySelectorAll('[data-event] [data-persist][open]'),n=>n.closest('[data-event]').dataset.event+'|'+n.dataset.persist));
     node.innerHTML=html;node._rx=html;
     for(const n of node.querySelectorAll('[data-event] [data-persist]')){
       if(expanded.has(n.closest('[data-event]').dataset.event+'|'+n.dataset.persist))n.open=true;
     }
     node.querySelectorAll('.rx-scroll,.rx-tabs').forEach((o,j)=>o.scrollLeft=scroll[j]||0);
     if(!on)return;
     const again=[...node.querySelectorAll('[data-rx],[data-rxf]')].find(o=>name?o.dataset.rxf===name:o.dataset.rx===act&&id===o.dataset.rid);
     again?.focus({preventScroll:true});if(again&&left!=null)again.setSelectionRange?.(left,right);
   }
   function show(mode){
     if(!Object.hasOwn(panes,mode))return;
     page=0;pane=mode==='games'?'board':mode;
     if(mode==='games'||H.view==='games'){H.view=mode==='games'?'games':'list';env.section('board');}
     else refresh();
     const nav=bar.querySelector('.rx-tabs');
     if(nav)nav.scrollLeft=0;
   }
   function decode(x){
     if(!x||x.length>3500)return null;
     try{
       const s=JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(x.replace(/-/g,'+').replace(/_/g,'/')),c=>c.charCodeAt(0))));
       if(!s||s.v!==1||!s.base||typeof s.base!=='object'||Array.isArray(s.base))return null;
       const valid=(v,choices,def='all')=>choices.includes(v)?v:def, b=s.base;
       const clean={book:valid(b.book,['all',...ids()]),sport:valid(b.sport,allowed()),side:valid(b.side,['over','under']),
         sort:valid(b.sort,env.SORT_KEYS,'start'),sortDir:valid(b.sortDir,['asc','desc'],'desc'),minGrade:valid(b.minGrade,env.gradeOrder)};
       for(const k of ['q','stat','league','game'])clean[k]=M.strings([b[k]])[0]||(k==='q'?'':'all');
       for(const k of ['onlyDiff','freshOnly','soonOnly','movedOnly','watched'])clean[k]=b[k]===true;
       return {base:clean,refine:M.clean(s.refine),pane:Object.hasOwn(panes,s.pane)?s.pane:'board'};
     }catch{return null;}
   }
   function route(target){
     if(target!=='board'&&target!=='games')return;
     const x=new URLSearchParams(location.hash.split('?')[1]||'').get('research')||new URLSearchParams(location.search).get('research');
     if(!x){appliedHash='';return;}
     if(x===appliedHash)return;
     appliedHash=x;
     const v=decode(x);if(!v){C.say('This view link is invalid.');return;}
     Object.assign(H,v.base,{page:0,view:v.pane==='games'?'games':'list'});
     H.sortChosen=true;
     update(v.refine,true);pane=v.pane==='games'?'board':v.pane;
   }
   async function share(){
     const opt={v:1,base:filters(),refine:f,pane:H.view==='games'?'games':pane};
     const x=btoa(String.fromCharCode(...new TextEncoder().encode(JSON.stringify(opt)))).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
     if(x.length>3500)return C.say('Select fewer teams or games to share this view.');
     const url=location.origin+'/?research='+x+'#/board?sport='+encodeURIComponent(H.sport);
     try{await navigator.clipboard.writeText(url);C.say('View link copied. Open it on any signed-in device.');}
     catch{openSheet('<h2 id="rx-title">Copy this view</h2><input type="text" readonly aria-label="View link" value="'+e(url)+'">',button('close','Done'));dlg.querySelector('input').select();}
   }
   const empty=(title,copy,action='')=>'<div class="rx-empty"><span class="rx-symbol">'+icon(currentPane||'board',25)+'</span><h3>'+e(title)+'</h3><p>'+e(copy)+'</p>'+action+'</div>';
   const head=(name,copy,tools='')=>'<header class="rx-head"><div><h2><span class="rx-symbol">'+icon(currentPane||'board',19)+'</span>'+e(name)+'</h2><p>'+e(copy)+'</p></div><div class="rx-head-actions">'+tools+'</div></header>';
   const noLines=()=>empty('No lines match this view','Adjust the filters or return to all available props.',button('all','Clear filters'));
   const avatar=(r,size=32)=>{
     const meta=' data-rx-portrait="'+e(r.sport)+'" data-face-id="'+e(r.player.id||'')+'" data-name="'+e(r.player.name)+'"';
     const pic=C.faceHtml?.(r.sport,{id:r.player.id,key:r.player.key,name:r.player.name,team:r.player.team_abbr||r.player.team,size,cls:'h-face'});
     if(pic)return pic.replace('<span ',()=>'<span'+meta+' ');
     const initials=String(r.player.name||'').split(/\s+/).filter(Boolean).slice(0,2).map(x=>x[0]).join('').toUpperCase();
     return '<span class="u-face v3f v3f-new h-face rx-avatar" aria-hidden="true"'+meta+' style="--face:'+size+'px"><i>'+e(initials)+'</i></span>';
   };
   const player=r=>button('open',avatar(r)+'<span>'+text(r.player.name,[spName(r.sport),r.player.team,r.player.opponent?'vs '+r.player.opponent:''].filter(Boolean).join(' · '))+'</span>',key(r),'class="rx-name rx-person"');
   const prop=r=>text(r.market.stat_label||r.market.stat,r.market.period_label||r.market.period);
   const peg=(r,side)=>'<strong>'+e(side==='under'?'Under':'Over')+' '+e(r.offer.line)+'</strong>';
   function paginate(rows,draw,size=32){
     const pages=Math.max(1,Math.ceil(rows.length/size));page=Math.min(Math.max(0,page),pages-1);
     return draw(rows.slice(page*size,(page+1)*size))+(pages===1?'':'<footer class="rx-pager">'+button('prev','Previous','',page?'':'disabled')+'<span>'+(page+1)+' / '+pages+'</span>'+button('next','Next','',page+1<pages?'':'disabled')+'</footer>');
   }

   function rate(r,period){
     const t=period==='l15'?ctx.trend(r).l15:ctx.tally(r)[period], p=meta(r)[period];
     if(p==null)return '—';
     const sd=meta(r).side;
     return '<span class="rx-rate" data-tone="'+(p>=.60?'high':p<.40?'low':'mid')+'" title="'+t[sd]+' of '+t.n+' · '+(t.push??(t.n-t.over-t.under))+' pushes">'+pct(p,0)+'<small>'+t[sd]+'/'+t.n+'</small><i style="width:'+Math.round(100*p)+'%"></i></span>';
   }
   function formModel(r,m){
     const g=M.grade(r,m.side,currentTime), st=stakeNote(r);
     if(m.model!=null){
       const link=g&&gradeLink(r,m.model);
       const sub=[g,st].filter(Boolean).join(' · ');
       return '<b>'+pct(m.model)+'</b>'+(sub?'<small>'+(link?'<a class="rx-grade-link" href="'+e(link.url)+'" target="_blank" rel="noopener noreferrer" aria-label="'+e(link.label)+'">'+e(sub)+'</a>':e(sub))+'</small>':'');
     }
     // A letter-only hold can carry the same research estimate already printed
     // on the CS2 board. Never pass it to metrics, price logic or build controls.
     const s=r.scout;
     if(r.sport==='cs2'&&s?.letter_held===true&&!s.grade&&s.side===m.side&&m.side&&s.units===0&&
       !s.hold&&!s.chance_withheld&&!s.uncalibrated&&!r.extra&&!unavailable(r)&&M.quoteUntil(r,currentTime)){
       const model=C.printedChanceOf?.(r,m.side);
       if(finite(model)&&model>=0&&model<=1&&model===s.p_side)return text(pct(model),W.scoutSize?.on()?'Lean · '+W.scoutSize.of(r)+'U':'Lean · 0U');
     }
     return '—';
   }
   function matchRankIndex(rows,avgOf=r=>meta(r).avg){
     const buckets=new Map();
     for(const r of rows){
       const ev=r.event?.id, st=r.market?.stat, per=r.market?.period, pk=playerKey(r);
       if(!ev||!st||!per||!pk)continue;
       const m={avg:avgOf(r)};
       const val=finite(m.avg)&&m.avg>=0?m.avg:finite(r.scout?.projection)&&r.scout.projection>=0?r.scout.projection:finite(r.offer?.line)&&r.offer.line>=0?r.offer.line:null;
       if(val==null)continue;
       const basis=finite(m.avg)&&m.avg>=0?'L10 avg':finite(r.scout?.projection)&&r.scout.projection>=0?'projection':'line';
       const bk=r.sport+'|'+ev+'|'+st+'|'+per;
       let map=buckets.get(bk);
       if(!map){map=new Map();buckets.set(bk,map);}
       const prev=map.get(pk);
       if(!prev||(basis==='L10 avg'&&prev.basis!=='L10 avg')||(basis===prev.basis&&val>prev.val))
         map.set(pk,{pk,val,basis,team:String(r.player?.team||'').trim().toLowerCase()});
     }
     const out=new Map();
     for(const [bk,map] of buckets){
       if(map.size<2)continue;
       const arr=[...map.values()].sort((a,b)=>b.val-a.val);
       const teamSums=new Map(), teamCounts=new Map();
       for(const x of arr){
         if(!x.team)continue;
         teamSums.set(x.team,(teamSums.get(x.team)||0)+x.val);
         teamCounts.set(x.team,(teamCounts.get(x.team)||0)+1);
       }
       const total=arr.length;
       let rank=1;
       for(let i=0;i<total;i++){
         if(i>0&&arr[i].val<arr[i-1].val)rank=i+1;
         const x=arr[i], ts=x.team?teamSums.get(x.team):0, tc=x.team?teamCounts.get(x.team):0;
         const share=tc>=2&&ts>0?Math.round(100*x.val/ts):null;
         const pct=Math.max(12,Math.round(100*(total-rank+1)/total));
         out.set(bk+'|'+x.pk,{rank,total,share,pct,basis:x.basis,val:x.val});
       }
     }
     return r=>{
       const ev=r.event?.id, st=r.market?.stat, per=r.market?.period, pk=playerKey(r);
       return ev&&st&&per&&pk?out.get(r.sport+'|'+ev+'|'+st+'|'+per+'|'+pk)||null:null;
     };
   }
   /* cards-1223: what the phone board's card prints beside Grader's own numbers - the recent run, what the opponent allows, the team's
      price to win, the player's place in this match. This file's own helpers, so the card and the Form view never disagree. The two
      shared documents are read once per sport on screen, never per card; an index is built once per document or board revision. */
   const CARD_ODDS_MS=240000, CARD_INDEX_MS=1800000, cardSports=new Set(), allowedBy=new WeakMap(), placeBy=new WeakMap();
   const matchKey=r=>r.event?.id+'|'+r.market?.stat+'|'+r.market?.period;
   /* board-first-1222: on a first page the place comes with it, counted by the server over the whole board (board_first._places): the few
      rows here would give another number. CS2 keeps it until its hit rates are read, which the place goes by */
   const PLACE_BASIS=['L10 avg','projection','line'], placeFirst=new WeakMap();
   let placeKept=null;
   function placeOnFirst(r){
     const b=R.boards[r.sport], p=b?.early?b.first:r.sport==='cs2'&&!R.hitsComplete&&placeKept&&Date.now()-placeKept.landed<120000?placeKept:null;
     if(!p)return undefined;
     if(b.early&&r.sport==='cs2')placeKept=p;
     let by=placeFirst.get(p);
     if(!by){
       by=new Map();let i=0;
       for(const q of p.recs.values()){const x=p.f.place?.[i++];if(Array.isArray(x))by.set(matchKey(q)+'|'+playerKey(q),{rank:x[0],total:x[1],share:x[2],basis:PLACE_BASIS[x[3]]});}
       placeFirst.set(p,by);
     }
     return by.get(matchKey(r)+'|'+playerKey(r))||(b.early?null:undefined);
   }
   function placeOf(r){
     const first=placeOnFirst(r);if(first!==undefined)return first;
     const recs=R.boards[r.sport]?.recs;if(!recs)return null;
     let at=placeBy.get(recs);
     if(!at||at.size!==pool.length||at.hits!==R.hitsAt){
       at={size:pool.length,hits:R.hitsAt,rows:new Map(),done:new Map()};
       for(const q of pool){if(q.sport!==r.sport)continue;const id=matchKey(q),group=at.rows.get(id);if(group)group.push(q);else at.rows.set(id,[q]);}
       placeBy.set(recs,at);
     }
     const id=matchKey(r);
     if(!at.done.has(id))at.done.set(id,matchRankIndex(at.rows.get(id)||[],q=>trend(q,R.hits).avg10??null));
     return at.done.get(id)(r);
   }
   function card(r){
     const sp=r.sport;
     if(allowed().includes(sp)&&(H.sport===sp||cardSports.has(sp)||cardSports.size<4)){
       const boardSport=H.detail?.startsWith(sp+'|')?null:sp;
       cardSports.add(sp);enqueue(oddsPath(sp),CARD_ODDS_MS,false,boardSport);
       enqueue('research-index?sport='+encodeURIComponent(sp),CARD_INDEX_MS,false,boardSport);
     }
     const t=trend(r,R.hits), c=archiveFor(sp), out={avg:t.avg10??null,streak:t.run||null,run:t.run_side||'',win:M.win(r,team(r)),match:placeOf(r),allowed:null};
     if(c?.defense){
       let by=allowedBy.get(c);
       if(!by)allowedBy.set(c,by={roles:new Set(c.defense.map(x=>x[8])),read:new Map()});
       const read=role=>{if(!by.roles.has(role))return null;if(!by.read.has(role))by.read.set(role,D.clubIndex(c,role));return by.read.get(role)(r);};
       out.allowed=D.allowedTo(c,r,read);
     }
     return out;
   }
   function formView(){
     if(!list.length)return noLines();
     fetchTeam();
     if(H.sport!=='all')request('research-index?sport='+encodeURIComponent(H.sport),300000);
     else{
       const seenSp=new Set();
       for(const r of list.slice(page*32,(page+1)*32)){
         if(r.sport&&!seenSp.has(r.sport)&&allowed().includes(r.sport)){
           seenSp.add(r.sport);
           if(seenSp.size<=4)request('research-index?sport='+encodeURIComponent(r.sport),300000);
         }
       }
     }
     const sort=(k,t)=>button('order',e(t)+(f.order===k?(f.asc?' ↑':' ↓'):' ↕'),k);
     const headers=['Player','Market','Line','Model',sort('book','Fair'),sort('team','Team'),sort('avg','Avg L10'),sort('diff','Diff'),sort('pct','Diff %'),sort('streak','Run'),'L5','L10',sort('l15','L15'),'L20','H2H','Season',sort('versus','L10 vs BE'),'Allowed','Match rank'];
     const rankBySport=new Map();
     const getRank=r=>{
       const c=H.sport==='all'?archiveFor(r.sport):archive();
       if(!c)return null;
       let fn=rankBySport.get(r.sport);
       if(!fn){fn=D.clubIndex(c);rankBySport.set(r.sport,fn);}
       const rk=fn(r);
       return rk?[rk,c]:null;
     };
     const getMatchRank=matchRankIndex(pool);
     return head('Form at this line','Recent results at each offer, on the side the Grader chose.',
      sel('sortForm',f.order||'',[['','Board order'],...Object.entries(orderNames)],'Order form rows'))+
      paginate(list,rs=>table(headers,rs.map(r=>{
        const m=meta(r), s=m.side, name=['Over','Under'][['over','under'].indexOf(s)]||'', line=r.offer.line;
        const rkPair=getRank(r), rank=rkPair?.[0], cats=rkPair?.[1];
        const mr=getMatchRank(r);
        const gLetter=M.grade(r,m.side,currentTime);
        const gAttr=gLetter?' data-grade="'+e(gLetter[0])+'"':'';
        const state=(m.avg==null&&!m.streak?'rx-no-trend ':'')+(m.book==null&&m.team==null&&!rank&&!mr&&m.versus==null?'rx-no-context':'');
        const td=(cls,val)=>'<td'+(cls?' class="'+cls+'"':'')+'>'+val+'</td>';
        const mrTone=mr?(mr.rank/mr.total<=0.35?'high':mr.rank/mr.total>=0.7?'low':'mid'):'';
        const mrHtml=mr?'<span class="rx-rank" data-tone="'+mrTone+'" title="'+e('Ranked #'+mr.rank+' of '+mr.total+' players in this match by '+mr.basis+(mr.share!=null?' · '+mr.share+'% of team total':''))+'"><b>#'+mr.rank+' / '+mr.total+'</b>'+(mr.share!=null?'<small>'+mr.share+'% team</small>':'<small>in match</small>')+'<i style="width:'+mr.pct+'%"></i></span>':'—';
        return '<tr class="'+state+'"'+gAttr+'><td>'+player(r)+'</td><td>'+prop(r)+'</td><td>'+button('open',text(name+' '+line,r.offer.platform_label,r.offer.platform),key(r))+'</td>'+
        '<td>'+formModel(r,m)+'</td>'+
        td(m.book==null?'rx-empty-cell':'',m.book==null?'—':text(pct(m.book),m.be!=null?'BE '+pct(m.be):''))+
        td(m.team==null?'rx-empty-cell':'',pct(m.team))+
        td(m.avg==null?'rx-empty-cell':'',fix(m.avg))+
        td((m.diff==null?'rx-empty-cell ':sign(m.diff)).trim(),plus(m.diff))+
        td((m.pct==null?'rx-empty-cell ':sign(m.pct)).trim(),m.pct!=null?plus(m.pct)+'%':'—')+
        td(!m.streak?'rx-empty-cell':'',m.streak?m.runSide+' ×'+m.streak:'—')+
        formWindows.map(x=>{const rv=rate(r,x);return td(rv==='—'?'rx-empty-cell':'',rv);}).join('')+
        td((m.versus==null?'rx-empty-cell ':sign(m.versus)).trim(),m.versus!=null?plus(m.versus)+' pts':'—')+
        td(!rank?'rx-empty-cell':'',rank?text('#'+rank[6]+' / '+rank[7],fix(rank[2])+' per '+cats.unit):'—')+
        td(!mr?'rx-empty-cell':'',mrHtml)+'</tr>';
      }).join(''),'rx-form'))+'<p class="rx-foot">Fair is the offered side’s market estimate after removing the margin. BE is the break-even rate for the listed two-pick entry. Match rank shows where this player sits in this match’s stat distribution (by L10 average, else projection or line) and their share of their team’s listed players. The comparison excludes pushes. Runs stop at a push. Diff compares the last 10 available results to this line. Historical percentages include pushes in the sample.</p>';
   }
   function bookEnd(r,sd){
     const p=M.chance(r,sd,currentTime), v=M.entry(r,sd,currentTime), g=M.grade(r,sd,currentTime);
     const source=W.ScoutConsensus?.payout(r,sd,currentTime), cost=r.payout&&W.ScoutConsensus&&['nba','nfl'].includes(r.sport)?source?.be:v?.be;
     if(source?.until)recheckAt(source.until);
     const line=button('open',peg(r,sd)+'<small>'+bookLogo(r.offer.platform)+e(r.offer.platform_label||r.offer.platform)+'</small>',key(r),'class="rx-price"');
     const quoteEnd=M.quoteUntil(r,currentTime);
     if(quoteEnd)recheckAt(quoteEnd);
     const edge=M.payoutGap(r,sd,currentTime);
     const q=r.offer[sd], offer=finite(q.ask)&&q.ask>0&&q.ask<1?fix(100*q.ask,1)+'¢ ask':
       finite(q.price)&&q.price>1?'Decimal '+fix(q.price,2):
       finite(q.payout)&&r.offer.platform==='underdog'?'Payout ×'+fix(q.payout,2):'';
     return line+(offer?'<small>'+e(offer)+'</small>':'')+'<div class="rx-track">'+(g?'<b>'+e([g,stakeNote(r)].filter(Boolean).join(' · '))+'</b> ':'')+(p!=null?pct(p)+' model':offer?'':'Line only')+'</div>'+
       (edge!=null?'<small class="'+sign(edge)+'">'+plus(100*edge)+' pts vs BE</small>':'')+
       (cost!=null?'<small>'+pct(cost)+' BE'+(v?.ev!=null&&Math.abs(v.be-cost)<=.00051?' · '+plus(100*v.ev)+'% EV':'')+'</small>':'')+
       (category(r)==='standard'?'':'<small>'+e(kinds[category(r)])+'</small>');
   }
   function gapRail(lo,hi,diff,diffPct){
     const gap=Number(diff.toFixed(3));
     return '<div class="rx-distance"><b>+'+e(gap)+'</b><i aria-hidden="true"></i><small>'+
       e(diffPct==null?'Gap':fix(diffPct)+'% gap')+'</small></div>';
   }
   function gapPairs(){
     return M.gaps(list.filter(r=>!unavailable(r)&&(exps||f.type||f.alts||category(r)==='standard')),currentTime,savedPreference);
   }
   function gapsView(a=gapPairs()){
     selectedForBuild=a.flatMap(({lo,hi})=>[...(M.pick(lo)==='over'?[lo]:[]),...(M.pick(hi)==='under'?[hi]:[])]);
     const other=gs==='ev'?'edge':'pct';
     a.sort((x,y)=>M.order(x[gs],y[gs],gs==='lock')||M.order(x[other],y[other])||y.diff-x.diff);
     const toggle=f.type||f.alts?'':button('extras',exps?'All line types':'Standard only','','aria-pressed="'+exps+'"');
     const h=head('Line gaps','Lowest Over and highest Under on different apps for the same prop. Compare prices before judging the gap.',
       toggle+sel('sortGap',gs,[['edge','Edge vs break-even'],['ev','Entry EV'],['diff','Largest gap'],['pct','Largest gap %'],['chance','Model chance'],['lock','Starts first']],'Order line gaps'));
     if(!a.length)return h+empty('No cross-app gaps in view','Use All apps to compare two offered sides. A line on just one platform cannot form a gap.',button('all','Show all apps'));
     return h+paginate(a,rows=>'<div class="rx-gaps">'+rows.map(({lo,hi,diff,pct:diffPct,count})=>
       '<article><header>'+player(lo)+'<div>'+prop(lo)+'</div></header>'+
       '<div class="rx-pair"><div>'+bookEnd(lo,'over')+'</div>'+gapRail(lo,hi,diff,diffPct)+'<div>'+bookEnd(hi,'under')+'</div></div>'+
       button('quotes','Compare '+count+' offers '+icon('arrow',15),key(lo),'class="rx-more-quotes" aria-haspopup="dialog"')+'</article>').join('')+'</div>',24)+
       '<p class="rx-foot">Gap % uses the lower line as the base. Edge compares the model to a verified entry break-even (BE). EV uses a published return estimate. Quotes drop out after 30 minutes or sooner when withdrawn or locked.</p>';
   }

   const gamePath=sp=>'research-games?sport='+encodeURIComponent(sp);
   const formatPrice=(q,k)=>k==='american'?(q>0?'+':'')+q:k==='decimal'?q.toFixed(2):pct(q,0);
   const stamp=t=>new Date(t).toLocaleTimeString([],{hour:'numeric',minute:'2-digit'});
   function summary(r){
     const base=team(r);
     if(!base)return {};
     const info=data(gamePath(r.sport))?.events?.[r.event.id], m=M.price(info,currentTime);
     if(!m||m.at!==base.at||m.source!==base.source||m.kind!==base.kind||
       m.quotes.length!==base.quotes.length||m.teams.some((x,i)=>x!==base.teams[i])||m.quotes.some((v,i)=>v!==base.quotes[i]))return {};
     const books=(Array.isArray(info.books)?info.books:[]).filter(x=>{
       const p=M.price(x,currentTime);
       return p&&p.quotes.length===m.quotes.length&&p.teams.every((v,i)=>v===m.teams[i]);
     });
     for(const b of books)recheckAt(b.expires_at);
     recheckAt(info.market_expires_at);recheckAt(info.pick?.expires_at);
     const best=m.quotes.map((_,i)=>{
       const q=books.filter(x=>!x.reference_only&&x.kind!=='chance'&&finite(x.decimal?.[i])&&x.decimal[i]>1);
       return q.sort((a,b)=>b.decimal[i]-a.decimal[i])[0];
     });
     const pc=info.model?.ps;
     const model=Array.isArray(pc)&&pc.length===2&&pc.every(v=>finite(v)&&v>0&&v<1)&&Math.abs(1-pc[0]-pc[1])<.001&&Date.parse(info.model.at)<=currentTime?info.model:null;
     const value=model&&r.sport==='nba'&&Array.isArray(info.value)?info.value.map((v,i)=>{
       if(!finite(v)||!best[i]||!(Date.parse(info.best?.[i]?.expires_at)>currentTime)||info.best[i].source!==best[i].source)return null;
       const fair=model.ps[i]*best[i].decimal[i]-1;
       return Math.abs(fair-v)<.0015?v:null;
     }):[];
     const movement=books.flatMap(q=>q.move||[]).filter(finite).map(Math.abs);
     const pick=info.pick?.version==='winner-research-1'&&base.teams.includes(info.pick.board_team||info.pick.team)&&Array.isArray(info.pick.factors)&&
       Date.parse(info.pick.at)<=currentTime&&currentTime<Date.parse(info.pick.expires_at)?info.pick:null;
     const situations=(Array.isArray(info.situations)?info.situations:[]).filter(x=>x?.kind==='map_pool'&&x.label&&currentTime<Date.parse(x.expires_at));
     return {books,best,model,value,pick,situations,start:info.start,market_id:info.market_id,market_expires_at:info.market_expires_at,scope:typeof info.scope==='string'?info.scope:'',form:Array.isArray(info.form)?info.form:[],movement:movement.length?Math.max(...movement):null,
       bestValue:value.some(finite)?Math.max(...value.filter(finite)):null};
   }
   function moneyBooks(p,books){
     if(!books?.length)return '';
     const teams=p.quotes.map((_,i)=>p.teams[i]||'Draw');
     const cell=(q,i)=>'<td>'+text(formatPrice(i===2?q.draw:q.prices[i],q.kind),finite(q.move?.[i])?plus(100*q.move[i])+' pts':null)+'</td>';
     const columns=teams.length===3?[0,2,1]:[0,1];
     const core=table(['Source',...columns.map(i=>e(teams[i]))],books.map(b=>'<tr><td><b>'+sourceLogo(b.source)+e(b.source)+'</b><small>'+
       e(stamp(b.seen_at)+(b.reference_only?' · midpoint':''))+'</small></td>'+columns.map(i=>cell(b,i)).join('')+'</tr>').join(''),'rx-game-prices');
     const spread=books.filter(x=>x.spread?.lines?.length===2||finite(x.total?.line));
     const lines=spread.map(x=>{
       const s=x.spread,t=x.total;
       return '<div class="rx-market-detail"><b>'+sourceLogo(x.source)+e(x.source)+'</b>'+
         (s?'<span>'+s.lines.map((z,i)=>e(teams[i])+' '+plus(z)+' ('+formatPrice(s.prices[i],'american')+')').join(' · ')+'</span>':'')+
         (t?'<span>Total '+e(t.line)+' · Over '+formatPrice(t.prices[0],'american')+' · Under '+formatPrice(t.prices[1],'american')+'</span>':'')+'</div>';
     }).join('');
     const note=books.some(b=>b.move)?'<p>Changes compare the last two recorded fair chances at that source.</p>':'';
     return '<details class="rx-booklist" data-persist="quotes"><summary>All prices · '+books.length+(lines?' · Spread & total':'')+'</summary>'+core+lines+note+'</details>';
   }
   function margins(p,form){
     if(!form?.some(x=>x?.margins?.length))return '';
     const vals=form.flatMap(x=>x?.margins||[]).filter(finite);
     const max=Math.max(1,...vals.map(Math.abs));
     const label=form.some(d=>d?.unit==='maps')?'Map margins':'Scoring margins';
     const mark=v=>'<i style="--span:'+Math.max(2,Math.round(48*Math.abs(v)/max))+'%" class="'+(v>0?'is-plus':v<0?'is-minus':'is-flat')+'" title="'+e((v>0?'+':'')+v)+'"></i>';
     return '<div class="rx-margins">'+p.teams.map((t,i)=>{
       const d=form[i], a=d?.margins;
       return '<div><strong>'+e(t)+'</strong>'+(a?.length&&a.every(finite)?
         '<div class="rx-spark" role="img" aria-label="'+label+', newest first. '+e(a.join(', '))+'">'+a.map(mark).join('')+'</div>'+
         '<small>'+e(d.streak||'')+(finite(d.rest_days)?' · '+d.rest_days+'d gap':'')+'</small>':'<small>No recent scores</small>')+'</div>';
     }).join('')+'</div><p>'+label+', newest first. Full UTC days since each last recorded game.</p>';
   }
   function whyWinner(d){
     const w=d.pick;
     if(!w)return '';
     const parts=w.factors.map(x=>'<div>'+text(x.label,x.team||'Even')+'<strong>'+pct(x.weight,1)+'</strong></div>').join('');
     return '<details class="rx-winner" data-persist="winner"><summary>Grader pick · '+e(w.team)+'<small>'+e(w.basis)+'</small></summary>'+
       '<p>How much each signal counts toward the pick</p>'+parts+
       '<p>Factor weights, separate from win chances. '+e(w.source)+' · '+stamp(w.at)+'</p></details>';
   }
   function gradePreview(x){
     const r=x.r;
     return button('open',avatar(r,30)+'<span>'+text(r.player.name,[r.offer.platform_label||r.offer.platform,r.market.period_label||r.market.period].filter(Boolean).join(' · '),r.offer.platform)+'</span>'+
        '<strong>'+e(x.side==='under'?'Under':'Over')+' '+e(r.offer.line)+'<small>'+e(r.market.stat_label||r.market.stat)+'</small></strong>'+
        '<b class="rx-grade-seal">'+e(x.letter)+(stakeNote(r)?'<small>'+e(stakeNote(r))+'</small>':'')+'</b>',key(r),'class="rx-leading-prop"');
   }
   function gameCard(k,rs,d,insight){
     const r=rs[0], ev=r.event,p=team(r),apps=[...new Map(rs.map(x=>[x.offer.platform,x.offer.platform_label||x.offer.platform])).entries()];
     const eligible=apps.filter(([id])=>env.canBuild(id,r.sport));
     const cards=p?'<div class="rx-money">'+p.ps.map((v,i)=>{
       const best=d.best?.[i], sd=best?best.source:p.source, amt=best?fix(best.decimal[i],2):formatPrice(p.quotes[i],p.kind);
       const tip=(best?'Best ':'')+amt+' · '+sd;
       const badge=p.teams[i]?'<span aria-hidden="true" class="rx-club" data-rx-sport="'+e(r.sport)+'" data-rx-club="'+e(p.teams[i])+'"></span>':'';
       return '<div>'+badge+text(p.teams[i]||'Draw',tip)+'</div>';
     }).join('')+'</div><div class="rx-meter" aria-hidden="true">'+p.ps.map(v=>'<i style="flex:'+Math.max(.00001,v)+'"></i>').join('')+'</div>'+
       '<div class="rx-novig">'+p.ps.map(v=>'<b>'+pct(v)+'</b>').join('')+'</div><p>'+e(p.source)+' · '+(p.kind==='chance'?'Market midpoints':'Margin removed')+' · '+stamp(p.at)+'</p>':'';
     const other=d.model?'<div class="rx-external"><small>'+e(d.model.source)+' · '+stamp(d.model.at)+'</small>'+
       d.model.ps.map((v,i)=>'<div>'+e(p.teams[i])+' '+pct(v)+(finite(d.value[i])?'<b class="'+sign(d.value[i])+'">'+plus(100*d.value[i])+'% EV</b>':'')+'</div>').join('')+
       (d.value.some(finite)?'<p>Estimated return at the best listed decimal prices, before fees. Uses ESPN’s forecast.</p>':'')+'</div>':'';
     const app=eligible.find(([id])=>id===H.book)||eligible.find(([id])=>id==='prizepicks')||eligible[0];
     const make=app?button('build','Build around game',k,'data-app="'+e(app[0])+'" title="Open Auto-build for '+e(app[1])+'"'):'';
     const players=new Set(rs.map(x=>x.player.key)).size, markets=new Set(rs.map(x=>x.market.stat)).size;
     const {top,graded,tags}=insight;
     const spots=tags.length?'<div class="rx-cues">'+tags.map(x=>'<span>'+e(x)+'</span>').join('')+'</div>':'';
     const preview=top.length?'<div class="rx-leaders" role="group" aria-label="Highest graded props in this view">'+top.map(gradePreview).join('')+'</div>':'';
     const format=[d.scope||((Number.isInteger(ev.best_of)&&ev.best_of>0)?'Bo'+ev.best_of:''),ev.lan===true?'LAN':ev.lan===false?'Online':''].filter(Boolean).join(' · ');
     const info=[players+' player'+(players===1?'':'s'),markets+' market'+(markets===1?'':'s'),graded?graded+' graded':''].filter(Boolean);
     return '<article class="rx-game h-game-card" data-event="'+e(k)+'"><header><span>'+e(spName(r.sport))+(ev.tier?' · '+e(ev.tier):'')+(format?' · '+e(format):'')+'</span>'+
        (p?'<span class="rx-badge">'+(p.ps.length===3?'3-way':'2-way')+'</span>':'')+'<time>'+e(when(ev.start_utc))+'</time></header>'+
        '<h2>'+e(ev.label)+'</h2>'+spots+cards+whyWinner(d)+(tickets?.offer(r,d)||'')+other+(p?margins(p,d.form)+moneyBooks(p,d.books):'')+
        '<p>'+info.join(' · ')+'</p>'+preview+'<div class="rx-game-apps h-game-books">'+apps.slice(0,4).map(([id,label])=>'<span>'+bookLogo(id)+e(label)+'</span>').join('')+(apps.length>4?' +'+(apps.length-4):'')+'</div>'+
        '<footer><button type="button" data-hub="game-board" data-id="'+e(k)+'">'+rs.length+' '+(rs.length===1?'prop':'props')+' '+icon('arrow')+'</button>'+make+'</footer></article>';
   }
   function gamesView(){
     if(!list.length)return '';
     const events=new Map();
     for(const r of list){const k=gameKey(r);if(!events.has(k))events.set(k,[]);events.get(k).push(r);}
     for(const sport of new Set(list.map(x=>x.sport))){
       if(state(oddsPath(sport))==='ready')request(gamePath(sport),45000);
     }
     const games=[...events].map(([k,rs])=>{
       // Use a fixture row, when present, for event odds and team details.
       if(rs[0].board_game)rs.sort((a,b)=>Number(!!a.board_game)-Number(!!b.board_game));
       const r=rs[0], p=team(r), info=summary(r);
       const insight=G.analyze(p,info,rs,currentTime,unavailable);
       return {k,rs,info,insight,graded:insight.graded,grade:insight.grade,at:Date.parse(r.event.start_utc), close:p?Math.abs(p.ps[0]-p.ps[1]):null, move:info.movement,value:info.bestValue,
         strong:p?Math.max(...p.ps.slice(0,2)):null,books:info.books?.length||0,total:rs.length};
     });
     games.sort((a,b)=>M.order(a[matchSort],b[matchSort],matchSort==='close')||a.at-b.at);
     const sorts=Object.entries(G.sorting).filter(([k])=>matchSort===k||games.some(x=>finite(x[k])&&(k!=='graded'||x.graded>0)));
     const totals=new Map();
     for(const x of games)for(const id of x.insight.situations)totals.set(id,(totals.get(id)||0)+1);
     const options=Object.entries(G.modes).filter(([k])=>k===situation||totals.has(k)).map(([k,title])=>[k,title+' · '+(totals.get(k)||0)]);
     const shown=games.filter(x=>x.insight.situations.has(situation));
     return head('Games','Local start times. Compare current prices, then open all props or build around one game.',
       sel('gameSituation',situation,options,'Filter games by situation')+sel('gameSort',matchSort,sorts,'Order games'))+
       (tickets?.panel('games')||'')+(shown.length?paginate(shown,rs=>'<div class="rx-games">'+rs.map(x=>gameCard(x.k,x.rs,x.info,x.insight)).join('')+'</div>',24):
         empty('No games in this situation','Other matchups are still available.',button('resetSituation','Show all games')));
   }
   function headerSport(label,blurb,tools=''){
     return head(label,blurb,(H.sport==='all'?sel('sport',activeSp(),allowed().map(sp=>[sp,spName(sp)]),'Choose sport'):'<span class="rx-sport">'+e(spName(activeSp()))+'</span>')+tools);
   }
   function catalogState(){
     const path='research-index?sport='+encodeURIComponent(activeSp());
     request(path,data(path)?.at?300000:45000);
     return state(path);
   }
   const subNav=(html)=>'<div class="rx-options">'+html+'</div>';
   function playersView(){
     const sp=activeSp(), st=catalogState(), cat=archive(), all=new Map(), pidMap=new Map(), keyMap=new Map();
     for(const r of pool)if(r.sport===sp){
       const source=sp==='dota'?r.player.source_id:r.player.id;
       const id=source!=null?String(source):'', k=playerKey(r);
       let x=all.get(k);
       if(!x){x={key:k,pid:id,name:r.player.name,team:r.player.team,role:r.player.role,rows:[]};all.set(k,x);}
       x.rows.push(r);if(id)pidMap.set(id,x);keyMap.set(k,x);
     }
     const dup=new Set(), known=new Map();
     for(const [pid,k,name,t,role,lg,at,n] of cat?.players||[]){
       const token=k?sp+'|'+k:'';
       if(token&&known.has(token)&&known.get(token)!==pid)dup.add(token);
       if(token)known.set(token,pid);
       const live=pidMap.get(String(pid))||keyMap.get(token);
       if(live&&(!live.pid||!pid||String(pid)===live.pid)){live.played=n;live.last=at;continue;}
       all.set('archive|'+sp+'|'+(pid||k),{key:token,pid,name,team:t,role,played:n,last:at,rows:[],league:lg});
     }
     const q=M.fold(search||H.q), a=[...all.values()], teams=[...new Set(a.map(x=>x.team).filter(Boolean))].sort();
     const filtered=a.filter(x=>(!club||club===x.team)&&(!q||M.fold([x.name,x.team,x.role,x.league].join(' ')).includes(q)));
     filtered.sort((x,y)=>Number(!x.rows.length)-Number(!y.rows.length)||Number(H.watch.includes(y.key))-Number(H.watch.includes(x.key))||String(x.name).localeCompare(String(y.name)));
     const headText=cat?.at?'Open lines and players from the last 120 days. '+e(cat.source)+' through '+new Date(cat.at*1000).toLocaleDateString()+'.':
       st==='loading'?'Loading recent players. Live lines are available now.':'Showing players with open lines. No recent directory is available for this sport yet.';
     const header=headerSport('Players',headText)+subNav('<input data-rxf="search" type="search" aria-label="Search players" placeholder="Search player, team or role" value="'+e(search||H.q)+'">'+
       sel('club',club,[['','All teams'],...teams.map(t=>[t,t])],'Team')+'<span>'+filtered.length.toLocaleString()+' players</span>');
     if(!filtered.length)return header+empty('No players found','Check the spelling or try a different team.',button('resetPlayers','Clear search'));
     return header+paginate(filtered,rows=>'<div class="rx-players">'+rows.map(x=>{
       const r=x.rows.sort((a,b)=>Date.parse(a.event.start_utc)-Date.parse(b.event.start_utc))[0], locked=!x.key||dup.has(x.key);
       const small=[x.team,x.role].filter(Boolean).join(' · ')||x.league;
       const label=r?avatar(r,36)+'<span>'+text(x.name,small)+'</span>':text(x.name,small), watched=H.watch.includes(x.key);
       const follow=locked?'':button('watch',icon('star')+'<span>'+(watched?'Following':'Follow')+'</span>',x.key,'aria-pressed="'+watched+'" aria-label="'+(watched?'Unfollow ':'Follow ')+e(x.name)+'" class="rx-follow"');
       const stamp=r?text(when(r.event.start_utc),x.rows.length+(x.rows.length===1?' line':' lines')+(r.player.opponent?' vs '+r.player.opponent:'')):
         text('No open line',x.last?'Last played '+new Date(x.last*1000).toLocaleDateString():'');
       return '<article>'+(r?button('open',label,key(r),'class="rx-name rx-person"'):'<div>'+label+'</div>')+'<div>'+stamp+'</div>'+follow+'</article>';
     }).join('')+'</div>',40);
   }

   const opponentLabel=x=>{
     if(!x||!finite(x[5])||x[5]===0)return '—';
     const rel=x[2]/x[5]-1;
     return (rel>0?'+':'')+fix(100*rel)+'%';
   };
   function defenseView(){
     const sp=activeSp(), st=catalogState(), c=archive();
     defenseMatches=new Map();
     const pool=(c?.defense||[]).filter(x=>D.comparable(x,c));
     let hint=c?.at?'Per player per '+c.unit+' over 120 days'+(c.scope==='regulation'?', regulation time':'')+' · '+c.source+' · through '+new Date(c.at*1000).toLocaleDateString():'Per-player production allowed in completed '+(digital.has(sp)?'maps':'games')+'.';
     const title=headerSport('Defense',hint);
     if(!pool.length)return title+empty(st==='loading'?'Loading opponent results…':'No comparable teams in this sample','Only complete samples from the same sport, competition and stat can be ranked.',st!=='loading'?button('retryIndex','Check again'):'');
     const opts=a=>[...new Set(a)].sort();
     const leagues=opts(pool.map(x=>x[9]));
     if(!leagues.includes(competition))competition=leagues[0];
     const eligible=pool.filter(x=>x[9]===competition);
     const stats=opts(eligible.map(x=>x[1]));
     if(!stats.includes(market))market=['kills','pts','points','rec_yds','sog','shots'].find(s=>stats.includes(s))||stats[0];
     const positions=opts(eligible.filter(x=>x[1]===market).map(x=>x[8]));
     if(!positions.includes(position))position=positions[0]||'';
     const filters=subNav((leagues.length>1?sel('league',competition,leagues.map(x=>[x,c.labels[x]||x||spName(sp)]),'Competition'):'')+
        sel('stat',market,stats.map(x=>[x,c.labels[x]||x]),'Stat allowed')+
        (positions.length>1?sel('position',position,positions.map(x=>[x,x||'All roles']),'Role'):'')+
        sel('rank',orderDef,[['soft','Most allowed'],['tough','Least allowed'],['today','On this board first']],'Order opponent ranks'));
     const rows=eligible.filter(x=>x[1]===market&&x[8]===position);
     const opponent=D.clubIndex(c,position,true);
     for(const r of list){
       if(r.sport!==sp||unavailable(r))continue;
       const x=opponent(r);
       if(!x||x[9]!==competition||x[1]!==market)continue;
       const id=D.key(x);
       if(!defenseMatches.has(id))defenseMatches.set(id,[]);
       defenseMatches.get(id).push(r);
     }
     const offers=x=>defenseMatches.get(D.key(x))||[];
     rows.sort((x,y)=>(orderDef==='today'?(Number(!!offers(y).length)-Number(!!offers(x).length)):0)||(orderDef==='tough'?y[6]-x[6]:x[6]-y[6]));
     const focus=rows.find(x=>D.key(x)===focusDefense)||rows.find(x=>offers(x).length)||rows[0];
     focusDefense=focus?D.key(focus):'';
     const picture=D.render(c,eligible,focus,offers,{e,fix,button,icon});
     return title+filters+picture+paginate(rows,part=>table(['Rank','Opponent','Allowed','vs. mean','Sample','On this board'],part.map(x=>{
       const [club,,rate,n,g,mean,rk,nTeams]=x, on=offers(x), relative=(nTeams-rk+1)/nTeams;
       return '<tr><td><b>#'+rk+'</b><small>of '+nTeams+'</small></td><td>'+button('lens',e(club),D.key(x),'aria-pressed="'+(focusDefense===D.key(x))+'"')+'</td><td>'+text(fix(rate,2),fix(mean,2)+' mean')+
         '</td><td><span class="rx-rank">'+opponentLabel(x)+'<i style="width:'+fix(100*relative,2)+'%"></i></span></td><td>'+text(g+' '+c.unit+'s',n+' appearances')+
         '</td><td>'+(on.length?button('against',on.length+(on.length===1?' line':' lines')+' '+icon('arrow'),D.key(x)):'—')+'</td></tr>';
     }).join(''),'rx-defense'))+'<p class="rx-foot">Rank 1 allows the most. The mean gives each qualifying team equal weight. Minimum '+e(c.min_games)+' completed '+c.unit+'s across at least '+e(c.min_teams)+' teams. A high rank can matter differently for a positive stat and an error.</p>';
   }
   let crowdMode='',room,slips,crowd={room:'',count:0};
   try{room=W.ScoutRoom?.create({...env,key,root:area});}catch{/* the aggregate works without the optional room */}
   // community-1223: slips members shared (research-community.js). Without that part the Community pane is the tracked view, as before.
   try{slips=W.ScoutCommunity?.create({...env,root:area,icon,avatar,bookLogo,setMarkup,show,pane:()=>H.view==='games'?'games':pane});}catch(x){console.warn('Community slips could not open.');}
   if(slips){bar.dataset.community='';if(slips.opened)pane='community';}
   const showCount=n=>n>50?'≈'+Math.round(n/5)*5:String(n);
   /* the stake the board prints for the line (board.js stakeOf), so one line never shows two stakes */
   const stakeNote=r=>{const u=W.ScoutV3?.stakeOf?.(r);return u!=null?u+'U':W.scoutSize?.on()?'':r?.scout?.units===0||r?.scout?.no_stake?'0U':'';};
   function crowdView(){
     request('community',90000);
     const d=data('community');
     let roomHtml='';
     try{roomHtml=room?.view(pool)||'';}catch{}
     const records=d?.kind==='tracked'&&Number.isInteger(d.at)&&d.at*1000<=currentTime+5000&&
       d.at*1000>currentTime-600000&&Array.isArray(d.rows)?d.rows:[];
     const cutoff=Number.isInteger(d?.minimum)?Math.max(10,d.minimum):10;
     const map=new Map(list.map(r=>[key(r),r])), rows=[],seen=new Set();
     for(const saved of records){
       if(!Array.isArray(saved)||saved.length!==8)continue;
       const [sport,app,id,line,event,kind,over,under]=saved;
       if(!Number.isSafeInteger(over)||!Number.isSafeInteger(under)||over<0||under<0||over+under<cutoff)continue;
       const r=map.get([sport,app,id].join('|'));
       if(!r||seen.has(r)||unavailable(r)||r.offer.line!==line||String(r.event.id)!==String(event)||r.market.line_type!==kind)continue;
       const end=M.quoteUntil(r,currentTime);
       if(!end)continue;
       const side=over===under?null:over>under?'over':'under';
       if(side&&!M.active(r,side))continue;
       seen.add(r);recheckAt(end);
       const p=Math.max(over,under)/(over+under),chance=side&&M.chance(r,side,currentTime), sd=M.pick(r);
       const model=sd&&M.chance(r,sd,currentTime),letter=M.grade(r,sd,currentTime);
       const keyed=r.payout&&['nba','nfl'].includes(r.sport);
       const be=side&&(keyed?W.ScoutConsensus?.payout(r,side,currentTime)?.be:M.entry(r,side,currentTime)?.be);
       const edge=sd&&M.payoutGap(r,sd,currentTime);
       const opposed=!!(side&&sd&&finite(model)&&sd!==side);
       const both=!!(side&&sd&&finite(model)&&sd===side);
       const below=side&&p>=.7&&finite(chance)&&finite(be)&&chance<be;
       rows.push({r,side,sd,n:over+under,p,overPct:over/(over+under),chance,model,letter,edge,opposed,both,below,be});
     }
     const visible=rows.filter(x=>!crowdMode||x[crowdMode]);
     selectedForBuild=visible.map(x=>x.r);
     crowd={room:roomHtml,count:rows.length};
     const title=head(slips?'Most tracked':'Community','Tracked in the past 24 hours. Each member counts once per offer. At least '+cutoff+' members per line.',
       rows.length?sel('crowd',crowdMode,[['','All tracked lines'],['both','Same side'],['opposed','Opposite sides'],['below','Popular side below cost']],'Filter by Grader side'):'');
     const intro=(slips?'':roomHtml)+title;
     if(!rows.length)return intro+empty(state('community')==='loading'?'Reading tracked picks…':state('community')==='error'?'Picks could not load':'No qualifying lines in view',
       'Individual picks stay private. Practice entries and closed lines are excluded.',state('community')==='error'?button('retryHeat','Try again'):button('all','Clear filters'));
     if(!visible.length)return intro+empty('No lines match this comparison','The same privacy minimum applies to every filter.',button('resetCrowd','All tracked lines'));
     // Discover quality among the less tracked half. This never infers a count
     // for a suppressed pick, and it has no effect on a grade or the build pool.
     const midpoint=rows.length>=3?[...rows].map(x=>x.n).sort((a,b)=>a-b)[Math.floor((rows.length-1)/2)]:0;
     const overlooked=visible.filter(x=>x.n<=midpoint&&x.letter&&finite(x.edge)&&x.edge>0&&x.n<rows[0].n)
       .sort((a,b)=>b.edge-a.edge||a.n-b.n).slice(0,3);
     const spotlight=!overlooked.length?'':'<section class="rx-discovery"><header><h3>Quieter lines</h3><p>Fewer members tracked these lines. The model is above break-even for the listed two-pick entry.</p></header>'+
       '<div>'+overlooked.map(({r,sd,edge,letter})=>button('open',avatar(r)+'<span>'+text(r.player.name,(sd==='over'?'Over ':'Under ')+r.offer.line+' · '+r.market.stat_label)+'</span><span>'+
       text(plus(100*edge)+' pts',[letter,stakeNote(r)].filter(Boolean).join(' · '))+'</span>',key(r))).join('')+'</div></section>';
     return intro+spotlight+paginate(visible,xs=>'<div class="rx-heat">'+xs.map(({r,n,sd,side,model,letter,overPct,p,be,below,opposed,both,chance})=>{
       let badge='';
       try{badge=room?.badge(r)||'';}catch{}
       const status=opposed?'Opposite sides':both?'Same side':side?'':'Even split';
       const note=below?'<p>'+e(side==='over'?'Over':'Under')+' is below cost at this entry. Model '+pct(chance)+' · break-even '+pct(be)+'.</p>':'';
       const link=gradeLink(r,model);
       const grade=link?'<a href="'+e(link.url)+'" class="rx-grade-link" target="_blank" rel="noopener noreferrer" aria-label="'+e(link.label)+'">'+e(letter)+'</a>':e(letter||'');
       const units=stakeNote(r);
       return '<article><header>'+player(r)+badge+'<small>'+bookLogo(r.offer.platform)+e(r.offer.platform_label||display(r.offer.platform))+'</small></header>'+
         '<div class="rx-subject">'+prop(r)+'<strong>'+e(r.offer.line)+'</strong></div>'+
         '<div class="rx-crowd-track"><span>Over '+pct(overPct,0)+'</span><span>'+e(showCount(n))+' members</span><span>Under '+pct(1-overPct,0)+'</span>'+
         '<div><i style="width:'+100*overPct+'%"></i></div></div>'+
         '<footer><div><small>Members</small><strong>'+(side?(side==='over'?'Over ':'Under ')+pct(p,0):'Even')+'</strong></div>'+
         (status?'<span class="'+(opposed?'rx-opposed':'')+'">'+status+'</span>':'')+
         '<div><small>Grader'+(units?' · '+units:'')+'</small><strong>'+(sd&&finite(model)?(sd==='over'?'Over ':'Under ')+pct(model)+' '+grade:'—')+'</strong></div></footer>'+note+'</article>';
     }).join('')+'</div>',18)+'<p class="rx-foot">Each bar shows the share tracked on each side. Counts above 50 round to the nearest five. The model stays independent of tracking activity. Auto-build checks the Grader’s side only.</p>';
   }

   function signalView(){
     const results=list.map(r=>[r,meta(r)]).filter(([,x])=>x.model!=null&&(x.book!=null||x.consensus?.pm?.length));
     const eligible=results.filter(([,x])=>x.be!=null&&x.book!=null);
     const selected=results.filter(([,x])=>flag==='both'?x.be!=null&&x.model>x.be&&x.book>x.be:
       flag==='split'?x.be!=null&&x.book!=null&&(x.model>x.be)!==(x.book>x.be):
       flag==='contracts'?x.consensus?.pm?.length:flag==='wide'?Math.abs(x.residual)>=5:true);
     selectedForBuild=selected.map(([r])=>r);
     selected.sort(([,a],[,b])=>Math.abs(b.residual)-Math.abs(a.residual));
     const top=head('Model vs. market','Compare the same side at the exact line. A gap can indicate a changing role or missing context. Open the player to check the evidence.',
       sel('signals',flag,[['','All comparisons'],['both','Both above cost'],['split','Disagree on value'],['wide','Gap of 5+ pts'],['contracts','Contract prices']],'Compare signals'));
     if(!selected.length&&['nba','nfl'].some(sp=>pending.has(columnPath(sp))))return top+empty('Checking current prices','Matching the player, period, line and side across sources.');
     if(!selected.length&&flag)return top+empty('No comparisons match this filter','Choose All comparisons to see every verified pair in view.',button('resetSignal','All comparisons'));
     if(!selected.length)return top+empty('No matching price pairs','A comparison needs a current model and an independent two-sided market for this exact line. Narrower views also need a verified entry break-even.',button('all','Clear filters'));
     const kpi='<div class="rx-kpis"><div>'+text(results.length,'Matched lines')+'</div><div>'+text(eligible.filter(([,x])=>x.model>x.be&&x.book>x.be).length,'Both above cost')+'</div><div>'+text(eligible.filter(([,x])=>(x.model>x.be)!==(x.book>x.be)).length,'Disagree on value')+'</div></div>';
     return top+kpi+paginate(selected,rows=>'<div class="rx-signals">'+rows.map(([r,x])=>{
       const need=x.book==null?'Contract price only':x.be==null?'No entry price':x.model>x.be&&x.book>x.be?'Both above cost':x.model>x.be?'Model only above cost':x.book>x.be?'Market only above cost':'Both at or below cost';
       const marks=[['Model',x.model],['Market',x.book],['Entry',x.be]].filter(([,v])=>v!=null).map(([l,v])=>'<div data-axis="'+l+'"><span>'+l+'</span><span class="rx-lane"><i style="width:'+(v==null?0:100*v)+'%"></i>'+(x.be!=null?'<u style="left:'+x.be*100+'%"></u>':'')+'</span><b>'+pct(v)+'</b></div>').join('');
       return '<article><header>'+player(r)+'<div>'+text((x.side==='over'?'Over ':'Under ')+r.offer.line+' '+r.market.stat_label,r.offer.platform_label+' · '+r.market.period_label)+'</div></header><div class="rx-chart">'+marks+'</div>'+priceSources(x)+'<footer>'+(x.residual!=null?'<div class="rx-gap-val">'+text(plus(x.residual)+' pts','Model − market')+'</div>':'')+
         '<span>'+need+'</span>'+button('open','Evidence '+icon('arrow'),key(r))+'</footer></article>';
     }).join('')+'</div>',24)+'<p class="rx-foot">Entry is the break-even chance from the listed payout. Every comparison keeps the original grade, stake and restrictions.</p>';
   }
   function paint(shown){
     list=shown;selectedForBuild=env.exchanges?.has(H.book)?[]:shown.filter(r=>!r.comparison_only);
     if(dlg.open&&dlg.dataset.kind==='contract'&&openQuoteRow&&localQuote(key(openQuoteRow))!==openQuoteRow){
       const box=dlg.querySelector('.rx-inner'),next=localQuote(key(openQuoteRow));
       if(box)box.innerHTML=next?quoteHtml(next):'<h2 id="rx-title">Quote unavailable</h2><p role="status">Check the current lines on the board.</p>';
       openQuoteRow=next||null;
     }
     let initialGaps;
     if(entry?.pending&&focus){
       if(sameMember()&&location.hash==='#/board'&&list.length){
         if(focus==='form'&&list.some(r=>{
           const m=meta(r);
           return finite(m.avg)||m.streak>0||formWindows.some(k=>finite(m[k]));
         })){pane='form';fetchColumns();}
         if(focus==='gaps'&&(initialGaps=gapPairs()).length)pane='gaps';
       }
       if(focus!=='form'||pane==='form'||R.hitsAt||!list.some(r=>C.hitsPending(r)))entry.finish();
     }
     const mode=H.view==='games'?'games':pane;
     if(mode!==currentPane){page=0;currentPane=mode;}
     drawBar();appOrder();paintSports();paintApps();followBook();
     drawMarkets(mode);
     try{updates?.paint();}catch{updateArea.hidden=true;}
     const special=mode!=='board'&&(mode!=='games'||list.length);
     host.classList.toggle('rx-replace',!!special);
     host.dataset.rxMode=mode;
     if(mode!=='community'||!slips)host.removeAttribute('data-cs-feed');
     host.dataset.rxDensity=density;
     draftCount();
     if(mode==='board')fitTiles();
     if(dlg.open&&dlg.dataset.kind==='quotes')priceTable();
     const games=$('hub-games-body');
     games?.classList.toggle('rx-body',mode==='games'&&!!special);
     area.hidden=!special||mode==='games';
     if(!special){if(area.firstChild)area.replaceChildren();return;}
     if(mode==='community'&&slips){
       try{
         const tracked=crowdView();
         setMarkup(area,slips.frame);
         slips.paint({room:crowd.room,tracked,count:crowd.count});
         return;
       }catch(x){slips=null;delete bar.dataset.community;host.removeAttribute('data-cs-feed');console.warn('Community slips could not be drawn.');drawBar();}
     }
     const output=({form:formView,gaps:gapsView,players:playersView,games:gamesView,defense:defenseView,community:crowdView,signals:signalView})[mode]?.(initialGaps)||'';
     if(output)setMarkup(mode==='games'?games:area,output);else removeExtras();
   }
   const field=(label,value)=>'<label><span>'+e(label)+'</span>'+value+'</label>';
   function menu(){
     const mode=H.view==='games'?'games':pane;
     const pick=paneIds().map(k=>button('pane','<span class="rx-symbol">'+icon(k,20)+'</span><span>'+text(panes[k],paneText(k,summaries))+'</span>'+icon('arrow'),k,'aria-pressed="'+(mode===k)+'"')).join('');
     openSheet('<h2 id="rx-title">Explore the board</h2><div class="rx-menu">'+pick+'</div>',button('share',icon('link')+' Copy current view')+button('close','Done','','class="rx-primary"'),'pages');
   }
   function openSheet(content,foot,kind='filters'){
     dlg.dataset.kind=kind;
     dlg.innerHTML='<div class="rx-x">'+button('close',icon('close',20),'','aria-label="Close"')+'</div><div class="rx-inner">'+content+'</div><footer>'+foot+'</footer>';
     if(!dlg.open)dlg.showModal();drawBar();
   }
   const check=(k,id,label,checked)=>'<label><input type="checkbox" name="'+k+'" value="'+e(id)+'"'+(checked?' checked':'')+'><span>'+(k==='app'?bookLogo(id):'')+e(label)+'</span></label>';
   function checks(k,items,label){
     const opts=[...items].sort((a,b)=>String(a[1]).localeCompare(String(b[1])));
     return opts.length?'<details><summary>'+e(label)+'<span>'+(f[k]?.length||'All')+'</span></summary><div class="rx-checks">'+opts.map(([id,n])=>check(k,id,n,f[k]?.includes(id))).join('')+'</div></details>':'';
   }
   const rangeGroup=(title,keys)=>'<details '+(keys.some(k=>f[k])?'open':'')+'><summary>'+title+'<small> %</small></summary><div class="rx-ranges">'+keys.map(k=>{
     const [low,high]=f[k]||[0,100];
     return '<div data-range="'+k+'"><span>'+human[k]+'</span><input type="number" value="'+low+'" min="0" max="100" step="any" aria-label="'+human[k]+' minimum"><div class="rx-slider"><input type="range" min="0" max="100" value="'+low+'" aria-label="'+human[k]+' lower handle"><input type="range" min="0" max="100" value="'+high+'" aria-label="'+human[k]+' upper handle"></div><input type="number" value="'+high+'" min="0" max="100" step="any" aria-label="'+human[k]+' maximum"></div>';
   }).join('')+'</div></details>';
   let draftApps=[];
   function renderApps(){
     const dst=dlg.querySelector('.rx-applist');if(!dst)return;
     dst.innerHTML=draftApps.map((x,i)=>'<div draggable="true" data-idx="'+i+'">'+check('app',x.id,x.label,x.on)+
       button('up','↑',i,'aria-label="Move '+e(x.label)+' up"'+(i===0?' disabled':''))+button('down','↓',i,'aria-label="Move '+e(x.label)+' down"'+(i===draftApps.length-1?' disabled':''))+'</div>').join('');
   }
   function layoutKit(){
     return '<details><summary>Board layout<span>Account preference</span></summary>'+
       '<div class="rx-fields">'+field('Row height',sel('rowMode',density,[['standard','Comfortable'],['compact','Compact']],'Row height'))+
       field('Beside player names',sel('inlineLook',inlineLook,[['apps','App lines'],['form','Recent form'],['none','Nothing']],'Beside player names'))+
       '</div><p>The extra columns appear when the window is wide enough. App lines use two-sided standard offers only.</p></details>';
   }
   function readyRows(){
     if(!quotePlayer||M.lineKey(quotePlayer)!==quoteKey)return [];
     const eligible=currentSiblings(quotePlayer,C.serverNow());
     const arr=eligible.filter(x=>list.includes(x)&&(exps||f.type||f.alts||category(x)==='standard'));
     return arr.sort((a,b)=>a.offer.line-b.offer.line||preference(a.offer.platform)-preference(b.offer.platform)||
       String(a.offer.platform_label||a.offer.platform).localeCompare(String(b.offer.platform_label||b.offer.platform)));
   }
   function priceTable(){
     const dst=dlg.querySelector('.rx-drawer');
     if(!dst||!quotePlayer)return;
     const rows=readyRows();
     function sideCell(q,k){
       const x=q.offer[k];
       if(!M.active(q,k))return '<span aria-label="Unavailable">—</span>';
       if(finite(x.ask)&&x.ask>0&&x.ask<1)return e(fix(100*x.ask,1))+'¢';
       if(finite(x.price)&&x.price>1)return e(x.price.toFixed(2));
       if(finite(x.payout)&&x.payout>0&&q.offer.platform==='underdog')return e(fix(x.payout,2))+'×';
       return 'Offered';
     }
     const platforms=new Set(rows.map(r=>r.offer.platform));
     const pre=rows.length?'<p>'+platforms.size+(platforms.size===1?' app':' apps')+' · '+rows.length+
       (rows.length===1?' offer':' offers')+' in view. Tap any line for that exact card.</p>':'<p role="status">These offers are no longer on this board.</p>';
     const names='<div class="rx-colnames"><span>App</span><span>Line</span><span>Over</span><span>Under</span></div>';
     const cells=rows.map(q=>{
       const o=q.offer,k=key(q),sd=M.pick(q),grade=M.grade(q,sd,currentTime),val=M.chance(q,sd,currentTime),kind=category(q);
       const name=o.platform_label||display(o.platform);
       const tag=kind==='standard'?'':(M.kind(q)==='standard'?'Multiple lines':C.lineLabel?.(q)||kind);
       const md=val!=null?(sd==='over'?'Over ':'Under ')+pct(val)+(grade?' · '+grade+(stakeNote(q)?' · '+stakeNote(q):''):''):'';
       const checked=Date.parse(o.seen_at), recency=finite(checked)&&currentTime>=checked?stamp(o.seen_at):'';
       const sub=[tag,md,recency?'Checked '+recency:''].filter(Boolean).join(' · ');
       return button('open','<span>'+bookLogo(o.platform)+e(name)+'</span><b>'+e(o.line)+'</b><span>'+sideCell(q,'over')+'</span><span>'+sideCell(q,'under')+
         '</span>'+(sub?'<small>'+e(sub)+'</small>':''),k,'class="rx-offer"');
     }).join('');
     setMarkup(dst,pre+(rows.length?names+cells+'<p>Sportsbook prices are decimal. A × shows an app multiplier and ¢ shows a contract ask. A dash means that side is unavailable.</p>':''));
   }
   function showPrices(r,btn){
     if(!r)return;
     quotePlayer=r;quoteKey=M.lineKey(r);quickReturn=btn;
     const title=[r.market.stat_label,r.market.period_label,r.event.label].filter(Boolean).join(' · ');
     openSheet('<h2 id="rx-title">'+e(r.player.name)+'</h2><p>'+e(title)+'</p><div class="rx-drawer"></div>',
       button('close','Back to gaps','','class="rx-primary"'),'quotes');
     priceTable();
   }
   function refine(){
     const games=new Map(),teams=new Map(),types=new Set(),tiers=new Map();
     const data=pool.filter(r=>H.sport==='all'||H.sport===r.sport);
     data.forEach(r=>{
       if(!r.board_game||!games.has(gameKey(r)))games.set(gameKey(r),[r.event.label,when(r.event.start_utc)].join(' · '));
       if(r.player.team)teams.set(r.sport+'|'+r.player.team,r.player.team+' · '+spName(r.sport));
       types.add(category(r));if(r.event.tier)tiers.set(String(r.event.tier),String(r.event.tier));
     });
     if(f.type)types.add(f.type);
     draftApps=allAppIds().map(id=>({id,label:display(id),on:!hide.includes(id)}));
     const dayKind=f.date&&/^\d/.test(f.date)?'calendar':f.date||'';
     const menus='<div class="rx-fields">'+field('When',sel('when',dayKind,[['','All dates'],['today','Today'],['next','Tomorrow'],['weekend','This weekend'],['calendar','Choose a date']],'Date'))+
       '<label '+(dayKind==='calendar'?'':'hidden')+' id="rx-calendar"><span>Local date</span><input type="date" value="'+e(dayKind==='calendar'?f.date:M.day(currentTime))+'"></label>'+
       field('Team',sel('match',f.match||'',[['','Either side'],['favorite','Favorite'],['dog','Underdog']],'Team price'))+
       field('Line type',sel('type',f.type||'',[['','Every type'],...[...types].map(x=>[x,kinds[x]])],'Line type'))+
       field('Alternates',sel('alts',f.alts||'',[['','Main lines'],['include','Include all'],['primary','Standard only'],['alternate','Other lines']],'Alternates'))+
       field('Order',sel('order',f.order||'',[['','Use board order'],...Object.entries(orderNames)],'Order'))+field('Direction',sel('dir',f.asc?'asc':'desc',[['desc','High to low'],['asc','Low to high']],'Direction'))+'</div>';
     openSheet('<h2 id="rx-title">Refine the board</h2><p>Results use the exact line on the Grader’s side. Missing values drop out only when you set a range.</p>'+menus+
       rangeGroup('Recent results',['l5','l10','l15','l20','h2h','season'])+
       rangeGroup('Market and model',['team','book','be','model'])+
       '<div class="rx-switches">'+check('above','yes','Last 10 above entry break-even',f.above)+check('agree','yes','Model and market both above break-even',f.agree)+'</div>'+
       checks('games',games,'Games')+checks('teams',teams,'Teams')+checks('tiers',tiers,'Event tiers')+
       layoutKit()+'<details><summary>My apps<span>Account preference</span></summary><p>Show the apps you use and move favorites to the top. This order stays on your account.</p>'+button('selectAll','Show all')+'<div class="rx-applist"></div></details><p role="alert" id="rx-problem"></p>',
       button('resetSheet','Reset filters')+button('apply','Apply filters<small aria-live="polite"></small>','','class="rx-primary"'));
     renderApps();
     dlg.querySelectorAll('[data-range]').forEach(fillSliders);
     draftCount();
   }

   let countTimer=0;
   function draftCount(){
     clearTimeout(countTimer);
     if(!dlg.open||dlg.dataset.kind!=='filters')return;
     countTimer=setTimeout(()=>{
       if(!dlg.open||dlg.dataset.kind!=='filters')return;
       const node=dlg.querySelector('button[data-rx=apply] small');
       if(!node)return;
       const draft=readSheet(true);
       if(!draft){node.textContent='';return;}
       const {next,newHide}=draft, chosen=M.clean(next), base=env.boardFilter();
       if(newHide.includes(base.book))base.book='all';
       const needBooks=!!(chosen.book||chosen.agree||['residual','book'].includes(chosen.order));
       const needTeam=!!(chosen.team||chosen.match||chosen.order==='team');
       if(needBooks)fetchColumns(true);
       if(needTeam)fetchTeam();
       const loading=(needTeam||needBooks)&&[...pending].some(k=>needTeam&&k.startsWith('team-odds?')||needBooks&&k.startsWith('market-column?'));
       if(loading){node.textContent='Checking prices…';return;}
       let n=0,found=0;
       for(const r of pool){
         if(!env.matches(r,base)||(base.book==='all'&&newHide.includes(r.offer.platform)))continue;
         n++;
         if((includeAlternates(chosen)||!env.playerAlternate?.(r))&&M.matches(r,chosen,meta,currentTime,category))found++;
       }
       const phrase=found.toLocaleString()+' of '+n.toLocaleString()+' '+(n===1?'line':'lines');
       if(node.textContent!==phrase)node.textContent=phrase;
     },150);
   }
   function fillSliders(row){
     const [a,l,h,b]=row.querySelectorAll('input');
     const bar=row.querySelector('.rx-slider'),lo=Number(l.value),hi=Number(h.value);
     bar.style.setProperty('--low',lo+'%');
     bar.style.setProperty('--high',hi+'%');
     bar.classList.toggle('rx-invalid',lo>hi);
     l.style.zIndex=lo>95||l===document.activeElement?'3':'1';
     h.style.zIndex=h===document.activeElement?'4':'2';
   }
   function readSheet(quiet=false){
     const val=k=>dlg.querySelector('[data-rxf="'+k+'"]')?.value||'';
     const next={match:val('match'),date:val('when'),alts:val('alts'),type:val('type'),order:val('order'),asc:val('dir')==='asc'};
     if(next.date==='calendar')next.date=$('rx-calendar').querySelector('input').value;
     const fail=msg=>{if(quiet)return null;$('rx-problem').textContent=msg;$('rx-problem').scrollIntoView({block:'nearest'});};
     for(const el of dlg.querySelectorAll('[data-range]')){
       const [a,b]=el.querySelectorAll('input[type=number]');
       const lo=a.value===''?0:a.valueAsNumber, hi=b.value===''?100:b.valueAsNumber;
       if(!finite(lo)||!finite(hi)||lo<0||hi>100||lo>hi)return fail('Check the minimum and maximum for '+human[el.dataset.range]+'.');
       next[el.dataset.range]=[lo,hi];
     }
     for(const k of ['games','teams','tiers']){
       next[k]=Array.from(dlg.querySelectorAll('input[name='+k+']:checked'),i=>i.value);
       if(next[k].length>24)return fail('Choose up to 24 '+k+' or leave the group clear for all.');
     }
     if(f.marketPeriod)next.marketPeriod=f.marketPeriod;
     if(f.rival&&next.games.length){next.rival=f.rival;next.role=f.role;next.periods=f.periods;}
     for(const k of ['above','agree'])next[k]=dlg.querySelector('input[name='+k+']').checked;
     if(!draftApps.some(x=>x.on))return fail('Keep at least one app visible.');
     if(next.type&&next.alts&&next.alts!=='include'&&((next.type==='standard')!==(next.alts==='primary')))return fail('Choose a line type included by the alternates filter.');
     const newHide=draftApps.filter(x=>!x.on).map(x=>x.id), newOrder=draftApps.map(x=>x.id);
     const height=val('rowMode')==='compact'?'compact':'standard', beside=['form','none'].includes(val('inlineLook'))?val('inlineLook'):'apps';
     return {next,newHide,newOrder,height,beside};
   }
   function apply(){
     const draft=readSheet();
     if(!draft)return;
     const {next,newHide,newOrder,height,beside}=draft;
     const reordered=newOrder.join()!==allAppIds().join();
     if(height!==density||beside!==inlineLook||newHide.join()!==hide.join()||reordered){
       if(reordered&&entry)entry.apps=[];
       density=height;inlineLook=beside;
       appsEdited=true;order=newOrder;hide=newHide;
       if(hide.includes(H.book))H.book='all';
       savePreferences();
     }
     update(next);page=H.page=0;dlg.close();refresh();
   }
   function move(a,b){
     if(!Number.isInteger(a)||!draftApps[a]||!draftApps[b]||a===b)return;
     draftApps.splice(b,0,...draftApps.splice(a,1));renderApps();
     dlg.querySelector('[data-idx="'+b+'"] input')?.focus();
   }
   let dragging=null;
   dlg.addEventListener('dragstart',ev=>{const node=ev.target.closest('[data-idx]');if(node){dragging=Number(node.dataset.idx);ev.dataTransfer.setData('text/plain',node.dataset.idx);}});
   dlg.addEventListener('dragend',()=>dragging=null);
   dlg.addEventListener('dragover',ev=>{if(dragging!=null&&ev.target.closest('[data-idx]'))ev.preventDefault();});
   dlg.addEventListener('drop',ev=>{const dest=ev.target.closest('[data-idx]');if(dest&&dragging!=null){ev.preventDefault();move(dragging,Number(dest.dataset.idx));dragging=null;}});
   dlg.addEventListener('keydown',ev=>{
     if(dlg.dataset.kind!=='markets'||ev.isComposing||ev.ctrlKey||ev.altKey||ev.metaKey||ev.shiftKey)return;
     const field=dlg.querySelector('[data-rxf=market-search]');
     if(!field||!field.value.trim()||!['ArrowDown','ArrowUp','Enter'].includes(ev.key))return;
     const rows=dlg.querySelectorAll('.rx-market-results [data-rx=market]');
     if(!rows.length)return;
     if(ev.target===field&&ev.key==='Enter'&&rows.length===1){
       ev.preventDefault();
       if(rows[0].dataset.rid===H.stat&&rows[0].dataset.period===f.marketPeriod?.period)dlg.close();
       else selectMarket(rows[0].dataset.rid,rows[0].dataset.period);
     }else if(ev.target===field&&ev.key==='ArrowDown'){
       ev.preventDefault();rows[0].focus();
     }else if(ev.target===rows[0]&&ev.key==='ArrowUp'){
       ev.preventDefault();field.focus();
     }
   });
   dlg.addEventListener('change',ev=>{if(ev.target.dataset.rxf==='market-period')marketOptions();});
   dlg.addEventListener('input',ev=>{
     const target=ev.target;
     if(target.dataset.rxf==='more-player'||target.dataset.rxf==='more-stat'){moreInput(target);return;}
     if(target.dataset.rxf==='market-search'){marketSearch=target.value;marketOptions();return;}
     if(target.dataset.rxf==='when')$('rx-calendar').hidden=target.value!=='calendar';
     if(target.name==='app'){const app=draftApps.find(v=>v.id===target.value);if(app)app.on=target.checked;}
     draftCount();
     const row=target.closest('[data-range]');if(!row)return;
     const [a,l,h,b]=row.querySelectorAll('input');
     if(target===l){if(+l.value>+h.value)l.value=h.value;a.value=l.value;}
     if(target===h){if(+h.value<+l.value)h.value=l.value;b.value=h.value;}
     if(target===a)l.value=a.value||'0';if(target===b)h.value=b.value||'100';
     fillSliders(row);
   });
   dlg.addEventListener('close',()=>{
     if(dlg.dataset.kind==='more-lines'){
       if(dlg.open)return;
       dropMore();
       if(!env.cardOpen())marketNav.querySelector('.rx-markets-open')?.focus({preventScroll:true});
       return;
     }
     if(dlg.dataset.kind==='contract'){
       if(dlg.open)return;
       const target=quoteReturn;
       openQuoteRow=quoteReturn=null;
       (target?.isConnected?target:appMenu).focus({preventScroll:true});
       return;
     }
     if(dlg.dataset.kind==='quotes'){
       const target=quickReturn;
       quoteKey='';quotePlayer=quickReturn=null;
       if(!env.cardOpen())(target?.isConnected?target:bar.querySelector('[aria-pressed="true"]'))?.focus({preventScroll:true});
       return;
     }
     if(dlg.dataset.kind==='sports'){paintSports();(sportMenu.hidden?appMenu:sportMenu).focus({preventScroll:true});return;}
     if(dlg.dataset.kind==='books'){paintApps();appMenu.focus({preventScroll:true});return;}
     if(dlg.dataset.kind==='markets'){marketNav.querySelector('.rx-markets-open')?.focus({preventScroll:true});return;}
     const dest=dlg.dataset.kind==='pages'?'more':'filters';
     drawBar();bar.querySelector('[data-rx='+dest+']')?.focus({preventScroll:true});
   });
   function click(ev){
     const btn=ev.target.closest('[data-rx]');
     if(!btn||btn.disabled||!ev.currentTarget.contains(btn))return;
     const id=btn.dataset.rid, action=btn.dataset.rx;
     switch(action){
       case 'include-alts':toggleAlternates();break;
       case 'markets':marketSheet(id);return;
       case 'market':selectMarket(id,btn.dataset.period);return;
       case 'market-all-periods':{
         const field=dlg.querySelector('[data-rxf=market-period]');
         if(field){field.value='';marketOptions();field.focus();}
         return;
       }
       case 'market-period-clear':update({...f,marketPeriod:null});page=H.page=0;break;
       case 'market-tab':marketTab=id;marketOptions();return;
       case 'more-lines':browseMore(id);return;
       case 'more-prev':if(moreState())requestMore(Math.max(0,more.offset-32));return;
       case 'more-next':if(moreState()&&more.next!=null)requestMore(more.next);return;
       case 'more-retry':if(moreState())requestMore(0);return;
       case 'more-open':moreCard(id);return;
       case 'market-format':{
         H.marketRates=id==='rate';
         try{localStorage.setItem('pg:market-rates',H.marketRates?'1':'0');}catch{}
         for(const b of dlg.querySelectorAll('[data-rx=market-format]'))b.setAttribute('aria-pressed',String(b.dataset.rid===id));
         env.refresh();
         return;
       }
       case 'pane':if(dlg.open)dlg.close();show(id);return;
       case 'more':menu();return;
       case 'chooseSport':{
         const selected=sportsNow().find(x=>x.id===id);
         if(!selected){paintSports();C.say('Available sports changed. Choose another sport.');return;}
         dlg.close();if(!selected.on)actions.sport(id);return;
       }
       case 'book':{
         const entry=bookItems().find(x=>x.id===id);
         if(!entry){paintApps();C.say('App availability changed. Choose another app.');return;}
         dlg.close();actions.book(entry.id);return;
       }
       case 'manage':{
         refine();paintApps();
         const section=dlg.querySelector('[data-rx="selectAll"]')?.closest('details');
         if(section){section.open=true;section.querySelector('summary').focus();section.scrollIntoView({block:'start'});}
         return;
       }
       case 'use-view':if(!env.exchanges?.has(H.book))buildFrom?.open(pane,panes[pane],selectedForBuild);return;
       case 'filters':refine();return;
       case 'share-slip':slips?.compose(btn);return;
       case 'share':if(dlg.open)dlg.close();share();return;
       case 'apply':apply();return;
       case 'close':dlg.close();return;
       case 'selectAll':draftApps.forEach(x=>x.on=true);renderApps();draftCount();return;
       case 'up':move(+id,+id-1);return;
       case 'down':move(+id,+id+1);return;
       case 'resetSheet':{const saved=f;f={};refine();f=saved;return;}
       case 'quotes':showPrices(list.find(r=>key(r)===id),btn);return;
       case 'open':if(dlg.open&&dlg.dataset.kind==='quotes'&&!readyRows().some(q=>key(q)===id)){
         priceTable();C.say('That offer changed. Choose a current line.');return;
       }
       if(dlg.open)dlg.close();if(list.some(r=>key(r)===id)||pool.some(r=>key(r)===id))env.openCard(id,'overview');return;
       case 'game':actions['game-board'](id);return;
       case 'build':{
         const offer=list.find(x=>gameKey(x)===id&&x.offer.platform===btn.dataset.app);
         if(offer&&env.canBuild(btn.dataset.app,offer.sport))env.build(id,btn.dataset.app,offer.sport);
         return;
       }
       case 'lens':{
         focusDefense=id;refresh();
         area.querySelector('.rx-compare')?.scrollIntoView({block:'center'});return;
       }
       case 'spoke':market=id;page=0;break;
       case 'against':{
         const found=defenseMatches.get(id)||[];
         if(!found.length||!archive()||found[0].sport!==activeSp())return;
         const games=[...new Set(found.map(gameKey))];
         if(games.length>24){C.say('Choose a date to narrow these matchups.');return;}
         update({...f,games,rival:found[0].player.opponent,role:position,periods:found.map(r=>r.market.period)});
         H.stat=found[0].sport+'|'+found[0].market.stat;H.sport=found[0].sport;H.page=0;show('form');return;
       }
       case 'watch':
         if(!id||id.length>180||!allowed().some(s=>id.startsWith(s+'|')))return;
         H.watch=H.watch.includes(id)?H.watch.filter(x=>x!==id):[...H.watch,id].slice(-100);savePreferences();break;
       case 'extras':exps=!exps;page=0;break;
       case 'order':update({...f,order:id,asc:f.order===id&&!f.asc});page=H.page=0;break;
       case 'reset':clear();H.page=0;break;
       case 'resetSituation':situation='any';page=0;break;
       case 'resetSignal':flag='';page=0;refresh();return;
       case 'all':flag='';actions['clear-filters']();return;
       case 'resetPlayers':club=search=H.q='';page=0;break;
       case 'resetCrowd':crowdMode='';page=0;refresh();return;
       case 'retryHeat':request('community',90000,true);break;
       case 'retryIndex':request('research-index?sport='+encodeURIComponent(activeSp()),45000,true);break;
       case 'prev':case 'next':page+=action==='next'?1:-1;refresh();bar.scrollIntoView({block:'nearest'});return;
       default:return;
     }
     refresh();
   }
   [bar,marketNav,area,dlg,$('hub-chips'),$('hub-games-body')].filter(Boolean).forEach(n=>n.addEventListener('click',click));
   $('hub-games-body').addEventListener('change',ev=>{
     const el=ev.target;
     if(el.dataset.rxf==='gameSort')matchSort=G.sort(el.value);
     else if(el.dataset.rxf==='gameSituation')situation=G.situation(el.value);
     else return;
     page=0;refresh();
   });
   area.addEventListener('change',ev=>{
     const el=ev.target,x=el.value;
     switch(el.dataset.rxf){
       case 'sport':if(allowed().includes(x)){chosen=x;club=market=position=competition='';}break;
       case 'stat':market=x;break;
       case 'position':position=x;break;
       case 'rank':orderDef=x;break;
       case 'league':competition=x;break;
       case 'club':club=x;break;
       case 'sortGap':gs=x;break;
       case 'gameSort':matchSort=G.sort(x);break;
       case 'gameSituation':situation=G.situation(x);break;
       case 'signals':flag=x;break;
       case 'crowd':crowdMode=x;break;
       case 'sortForm':resetOrder();update({...f,order:x});H.page=0;break;
       default:return;
     }
     page=0;refresh();
   });
   area.addEventListener('input',ev=>{
     if(ev.target.dataset.rxf==='search'){search=ev.target.value;page=0;if(H.q){H.q='';$('hub-q').value='';}refresh();}
   });
   // Holding the page open cannot keep quoting an expired price. Never refresh a hidden tab.
   function refreshQuotes(){
     if(document.hidden||H.section!=='board')return;
     if(covered()&&nextExchange<=C.serverNow())resumeExchange=true;
     if(!covered()&&(resumeExchange||nextExchange<=C.serverNow())){
       clearTimeout(exchangeTimer);nextExchange=Infinity;resumeExchange=false;refresh();return;
     }
     if(['players','defense'].includes(pane)&&H.view!=='games'){
       const path='research-index?sport='+encodeURIComponent(activeSp());
       if((cache.get(path)?.retry||0)<=Date.now())request(path,300000);
       return;
     }
     if((pane==='board'&&quickExpiry<=C.serverNow()+16)||H.view==='games'||f.team||f.match||f.book||f.model||f.agree||['book','team','residual'].includes(f.order)||
        ['form','gaps','community','signals'].includes(pane)){if(covered())resumeExchange=true;else refresh();}
   }
   document.addEventListener('visibilitychange',refreshQuotes);
   setInterval(refreshQuotes,15000);
   // launch-1225: the player card reads the board card's own facts (opponent allows, place in the match, win) through this
   if(W.ScoutV3)W.ScoutV3.matchFacts=card;
   return {matches,prepare,includeAlternates,toggleAlternates,sorted,paint,home,sport,route,clear,resetOrder,exchange,bookLogo,backToMore,clean:M.clean,resetUI:removeExtras,active:()=>active,
     snapshot:()=>M.clean(currentFilters()),restore:x=>{update(x,true);page=0;},apps:()=>({order,hide,density,inlineLook}),desktopTile,
     tileLabel:()=>inlineLook==='none'?'':'<span class="rx-inline-title">'+(inlineLook==='form'?'Recent form':'Lines · Start')+'</span>',
     setApps,ordered,preference,gradeLink,card,startBoard,sportPriority,awaitingDiscovery:()=>discovery&&entry.pending,
     sportLabel:s=>Object.hasOwn(competitions,s)?competitions[s][0]:'',pane:()=>pane};
 }
 // Register the optional mark with the shared shell. Its base board also ships without research.
 if (W.ScoutV3) W.ScoutV3.bookLogo=bookLogo;
 W.ScoutResearch={create,bookLogo};
 W.dispatchEvent(new Event('scout:research-ready'));
})(window);
