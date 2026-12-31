/* Inside player cards only. Historical what-if summaries never become offers or picks. */
(function(){
 'use strict';
 const V=window.ScoutV3,M=window.ScoutMetrics;
 if(!V||!M)return;
 const n=Number.isFinite,arr=a=>Array.isArray(a)?a:[],num=(v,k=1)=>n(v)?v.toFixed(k):'—';
 const e=x=>V.esc(String(x??'')), frac=x=>n(x)?num(100*x)+'%':'—', pct=x=>n(x)?num(x,0)+'%':'—';
 const id=r=>[r.sport,r.offer.platform,r.offer.offer_id].join('|');
 const label=r=>r.offer.platform_label||r.offer.platform;
 const stat=r=>window.scoutNames?.statName?.(r)||r.market.stat_label||r.market.stat||'';
 const word=s=>s==='over'?'Over':'Under', marker=(s,d='')=>'<b>'+e(s)+'</b>'+(d?'<small>'+e(d)+'</small>':'');
 const table=(labels,rows)=>'<div class="rx-scroll" tabindex="0" role="region" aria-label="'+e(labels.join(', '))+'"><table><thead><tr>'+labels.map(l=>'<th scope="col">'+e(l)+'</th>').join('')+'</tr></thead><tbody>'+rows.join('')+'</tbody></table></div>';
 const row=(...items)=>'<tr><td>'+items.join('</td><td>')+'</td></tr>';
 const day=x=>{const d=typeof x==='string'&&x.length===10?new Date(x+'T12:00:00'):new Date(x);return x&&Number.isFinite(+d)?d.toLocaleDateString([],{month:'short',day:'numeric'}):'—';};
 const clock=x=>x&&n(Date.parse(x))?new Date(x).toLocaleTimeString([],{hour:'numeric',minute:'2-digit'}):'—';
 /* cardswitch-1223: the row keeps its order while the card is open: it put the picked prop first, so every tap moved every button */
 const placed=new WeakMap(), SWITCH=document.documentElement.getAttribute('data-pg-switch')==='1';
 const markets=(r,all,now,head)=>{
   const groups=new Map();
   for(const q of all){
     if(!(M.active(q,'over')||M.active(q,'under'))||q.event.id!==r.event.id||q.player.key!==r.player.key||r.sport!==q.sport)continue;
     const k=M.lineKey(q);if(!groups.has(k))groups.set(k,[]);groups.get(k).push(q);
   }
   if(groups.size<2)return '';
   const order=['A+','A','A-','B+','B','B-','C+','C','C-','D','F'];
   function rank(q){const i=order.indexOf(M.grade(q,q.scout?.side,now));return i>=0?i:100;}
   const place=SWITCH&&head?placed.get(head)||[]:[], where=k=>{const i=place.indexOf(k);return i<0?place.length:i;};
   const row=[...groups].sort(([a],[b])=>where(a)-where(b)||(place.length?0:Number(b===M.lineKey(r))-Number(a===M.lineKey(r))));
   if(SWITCH&&head)placed.set(head,row.map(x=>x[0]));
   const buttons=row.map(([k,rs])=>{
     const here=k===M.lineKey(r);
     const same=x=>x.offer.platform===r.offer.platform;
     const ordered=rs.slice().sort((a,b)=>rank(a)-rank(b)||Number(same(b))-Number(same(a))||Number(M.kind(b)==='standard')-Number(M.kind(a)==='standard'));
     const q=here?r:ordered[0], best=ordered[0], grade=here?M.grade(r,r.scout?.side,now):M.grade(best,best.scout?.side,now);
     const name=stat(q)+' · '+q.market.period_label;
     const gradeNote=grade?(here?' · Grade '+grade:' · Top grade '+grade+' on '+label(best)+' '+word(best.scout.side)+' '+best.offer.line):'';
     const title=rs.length+(rs.length===1?' offer':' offers')+gradeNote;
     const badge=grade?(here?' · Grade <b>'+e(grade)+'</b>':' · Highest grade <b>'+e(grade)+'</b>'):'';
     return '<button type="button" data-hub="player-market" data-id="'+e(id(q))+'" aria-pressed="'+here+'" title="'+e(title)+'" aria-label="'+e(name+'. '+title)+'"><span>'+e(name)+'</span><small>'+rs.length+(rs.length===1?' offer':' offers')+badge+'</small></button>';
   });
   return '<nav class="rx-detail rx-markets" aria-label="Other markets for this player">'+buttons.join('')+'</nav>';
 };
 const panel=(title,desc,body,cls='')=>'<section class="rx-panel '+cls+'"><h3>'+e(title)+'</h3>'+(desc?'<p>'+e(desc)+'</p>':'')+body+'</section>';
 const details=(name,body,open=false)=>'<details class="rx-fold"'+(open?' open':'')+'><summary>'+e(name)+'</summary>'+body+'</details>';
 const metric=(a,b)=>'<div>'+marker(a,b)+'</div>';
 const result=a=>'<span class="rx-run" data-res="'+(a==='W'?'W':a==='L'?'L':'D')+'">'+e(a)+'</span>';
 function gameLog(games){
   return table(['Date','Opponent','Score','Maps or sets'],games.map(g=>row(marker(day(g.date),[Number.isInteger(g.best_of)&&g.best_of>0?'Bo'+g.best_of:'',typeof g.lan==='boolean'?g.lan?'LAN':'Online':''].filter(Boolean).join(' · ')),marker(g.opponent,g.event),result(g.result)+' '+(n(g.score)&&n(g.against)?e(g.score+'–'+g.against):''),
     arr(g.maps).map(m=>e(m.name)+' '+e(m.score)+'–'+e(m.against)).join('<br>')||'—')));
 }
 function teamForm(m){
   const a=arr(m.form).filter(t=>t.team&&arr(t.games).length);
   if(!a.length)return '';
   return panel('Team form','Newest first. Open either team for opponents and scores.',
     '<div class="rx-formteams">'+a.map(t=>{
       const g=t.games.slice(0,10), nWon=g.filter(x=>x.result==='W').length, diff=t.previous_rank-t.rank;
       const cur=arr(g[0]?.roster), prior=arr(g[1]?.roster), changes=cur.length===5&&prior.length===5?cur.filter(x=>!prior.includes(x)):[];
       return '<div><header>'+metric(t.team,n(t.rank)?'#'+t.rank+(n(t.previous_rank)&&diff!==0?' · '+(diff>0?'↑':'↓')+Math.abs(diff)+' in 4 weeks':''):'')+
         '<strong>'+nWon+'/'+g.length+' wins</strong></header><div class="rx-recent">'+g.map(x=>result(x.result)).join('')+'</div>'+
         (n(t.days_since)?'<small>Last played '+(t.days_since===0?'today':e(t.days_since)+' '+(t.days_since===1?'day':'days')+' ago')+'</small>':'')+
         (changes.length?'<p>Lineup changes in the last match · '+changes.map(e).join(', ')+'</p>':'')+'</div>';
     }).join('')+'</div>'+a.map(t=>details(t.team+' · '+t.games.length+' results',gameLog(t.games))).join(''));
 }
 function mapForm(m){
   const maps=new Map(), teams=[];
   for(const a of arr(m.maps)){
     if(!a.name||!a.team)continue;
     if(!teams.includes(a.team))teams.push(a.team);
     if(!maps.has(a.name))maps.set(a.name,new Map());maps.get(a.name).set(a.team,a);
   }
   if(!maps.size)return '';
   const tile=(t,x)=>'<div class="rx-mapnum">'+(x?marker(pct(x.win_pct),x.played+' played')+
     (x.vetoes?'<small>'+pct(x.pick_pct)+' pick · '+pct(x.ban_pct)+' ban · '+e(x.vetoes)+' vetoes</small>':''):'—')+'</div>';
   const body='<div class="rx-maphead"><span>'+e(teams[0])+'</span><span>Win %</span><span>'+e(teams[1])+'</span></div>'+
     [...maps].map(([name,by])=>{
       const slug=String(name).toLowerCase().replace(/[^a-z0-9]/g,'').replace(/^de/,'');
       const valid=['mirage','inferno','dust2','ancient','nuke','overpass','anubis','cache','train'].includes(slug);
       return '<div class="rx-maprow">'+tile(teams[0],by.get(teams[0]))+'<b'+(valid?' data-map="'+slug+'"':'')+'>'+e(name)+'</b>'+tile(teams[1],by.get(teams[1]))+'</div>';
     }).join('');
   return panel('Map pool','Win rates use played maps. Pick and ban rates use complete vetoes only.',body);
 }
 const statName=x=>({kills:'Kills',hs:'Headshots',headshots:'Headshots',deaths:'Deaths',assists:'Assists',cs:'CS',last_hits:'Last hits'}[x]||String(x).replace(/_/g,' '));
 // Whole-game prices are context for the player matchup. No blending into
 // a player grade. Require both sides and the exact ordered event from the feed.
 function gamePrices(r,h,now){
   const ev=r.event, sides=arr(ev?.teams), src=arr(h.game_books);
   const stop=Math.min(Date.parse(ev?.lock_utc||ev?.start_utc),Date.parse(ev?.start_utc),Date.parse(h.odds_expires_at));
   const player=sides.indexOf(r.player.team);
   if(!['nba','nfl'].includes(r.sport)||ev?.status!=='scheduled'||sides.length!==2||
      !sides.every(x=>typeof x==='string'&&x.trim())||player<0||sides[0]===sides[1]||
      r.player.opponent!==sides[1-player]||!ev.id||!src.length||src.length>6||
      h.odds_kind!=='american'||!h.odds_source||src[0]?.source!==h.odds_source||
      !(Date.parse(h.odds_seen_at)<=now&&stop>now)||new Set(src.map(v=>v?.source)).size!==src.length)return '';
   const valid=pair=>arr(pair).length===2&&pair.every(v=>Number.isInteger(v)&&Math.abs(v)>=100&&Math.abs(v)<100000);
   const signed=v=>(v>0?'+':'')+e(v);
   const row=(label,left,right)=>'<div class="rx-match-line"><span>'+e(label)+'</span><b>'+left+'</b><b>'+right+'</b></div>';
   const captions=row('Match',e(sides[0]),e(sides[1]));
   function view(b){
     const seen=Date.parse(b?.seen_at),until=Math.min(Date.parse(b?.expires_at),seen+1800000,stop);
     if(!(seen<=now&&now<until)||b.kind!=='american'||b.event_id!==ev.id||!b.source||
        b.teams?.length!==2||b.teams[0]!==sides[0]||b.teams[1]!==sides[1]||!valid(b.prices))return '';
     let body=captions+row('Moneyline',...b.prices.map(signed));
     const spread=b.spread,total=b.total;
     if(valid(spread?.prices)&&spread?.lines?.length===2&&arr(spread.lines).every(n)&&spread.lines[0]+spread.lines[1]===0){
       body+=row('Spread',...spread.lines.map((v,i)=>signed(v)+' <small>'+signed(spread.prices[i])+'</small>'));
     }
     if(valid(total?.prices)&&n(total.line)&&total.line>0){
       body+=row('Total',...total.prices.map((v,i)=> (i===0?'O ':'U ')+e(total.line)+' <small>'+signed(v)+'</small>'));
     }
     return '<div class="rx-oprice rx-match-quote" data-expire="'+until+'"><div class="rx-match-id"><b>'+e(b.source)+
       '</b><small>Checked '+e(clock(b.seen_at))+'</small></div>'+body+'</div>';
   }
   const first=view(src[0]);
   if(!first)return '';
   const more=src.slice(1).map(view).filter(Boolean);
   const until=Math.min(stop,Date.parse(src[0].expires_at),Date.parse(src[0].seen_at)+1800000);
   return '<div class="rx-oprice" data-expire="'+until+'">'+panel('Game lines','Full game · American odds',first+
     (more.length?details('More prices',more.join('')):''))+'</div>';
 }
 function peerTable(r,d){
   const peers=arr(d?.matchup?.similar).filter(x=>n(x?.value));
   if(!peers.length)return '';
   const priced=peers.filter(p=>n(p.line)), hits=priced.filter(p=>p.value>p.line).length;
   const cs2=r.sport==='cs2'&&V.matchFocus?.cs2Log;
   const summary=stat(r)+' · '+r.market.period_label+'. '+(priced.length?hits+' of '+priced.length+' finished above their own '+label(r)+' line.':
     cs2?'':'Lines appear only where we have a matching offer.');
   return panel('Other players vs. '+(r.player.opponent||'this opponent'),summary.trim(),
     cs2?cs2(r,peers.map(p=>({...p,player:p.name,book:p.book||r.offer.platform,win_p:n(p.win_pct)?p.win_pct/100:null}))):
       table(['Player','Match','Result','Own line','Team win %'],peers.map(p=>row(marker(p.name,p.team),marker(day(p.date),arr(p.maps).join(' + ')),e(p.value),n(p.line)?marker(p.line,p.value===p.line?'Push':p.value>p.line?'Over':'Under'):'—',pct(p.win_pct)))));
 }
 function matchup(r,d,now){
   const m=d?.matchup||{}, h=d?.tonight||{};
   const f=teamForm(m), maps=mapForm(m), defense=arr(m.defense);
   let content='';
   const time=Date.parse(h.odds_expires_at);
   if(n(h.win_pct)&&h.win_pct>=0&&h.win_pct<=100&&time>now&&
       (!h.odds_seen_at||Date.parse(h.odds_seen_at)<=now)&&Date.parse(r.event?.lock_utc||r.event?.start_utc)>now){
     const b=Math.min(4,Math.floor(h.win_pct/20)), matching=arr(d.series).filter(q=>n(q.win_pct)&&Math.min(4,Math.floor(q.win_pct/20))===b);
     const marks=matching.filter(x=>n(x.value)), mean=marks.length?marks.reduce((s,x)=>s+x.value,0)/marks.length:null;
     const source=r.sport==='cs2'?['Now',h.odds_source,h.odds_seen_at?'Checked '+clock(h.odds_seen_at):''].filter(Boolean).join(' · '):h.odds_source||'Market';
     content+='<div class="rx-oprice" data-expire="'+time+'">'+panel('Match price',source, '<div class="rx-dual">'+metric(num(h.win_pct)+'%',r.player.team+' win')+(n(h.draw_pct)?metric(num(h.draw_pct)+'%','Draw'):'')+
       (marks.length>=3?metric(num(mean),'Avg. '+stat(r)+' in '+marks.length+' at similar odds'):'')+'</div>'+
       (marks.length>=3?'<button type="button" data-split-action="odds" data-split-bin="'+b+'">See '+(r.sport==='soccer'||r.sport==='tennis'?'matches':'games')+' at '+(20*b)+'–'+(20*b+20)+'% odds</button>':''))+'</div>';
   }
   content+=gamePrices(r,h,now)+f;
   if(defense.length){
     content+=panel('Against '+(r.player.opponent||'this opponent'),r.market.period_label+' · allowed per opposing player. Full qualifying lineups only.',
       '<div class="rx-stats">'+defense.map(x=>'<div>'+marker(num(x.per_player,2),statName(x.stat))+'<small>'+e(x.players)+' appearances'+(x.games?' · '+x.games+' series':'')+'</small></div>').join('')+'</div>');
   }
   content+=maps;
   if(r.sport!=='cs2')content+=peerTable(r,d);
   return content?'<div class="rx-detail">'+content+'</div>':'';
 }


 // Replay the *same* verified observations. A changed line never changes the
 // card, the Grader's official chance, or the member's slip.
 const tone={hit:'Hit',miss:'Miss',push:'Push'};
 const saved=new Map();
 function save(k,v){
   saved.set(k,v);
   while(saved.size>36)saved.delete(saved.keys().next().value);
 }
 function counts(g,a,b,side,ref){
   const sample=M.replay(g,a.offer.line,b.offer.line,side);
   if(!sample)return '';
   const {n:size,changed}=sample;
   const cells=(r,c,pos)=>{
     const list=g.map((q,i)=>{
       const res=M.replay([q],a.offer.line,b.offer.line,side);
       if(!res)return '';
       const tip=day(q.date)+' · '+(q.opponent||'Opponent unavailable')+' · '+q.value;
       const state=res[pos].hit?'hit':res[pos].push?'push':'miss';
       return '<i data-out="'+state+'"'+(res.changed.length?' class="rx-flip"':'')+' title="'+e(tip+' · '+tone[state])+'"></i>';
     }).join('');
     return '<div class="rx-lane"><div>'+marker(label(r),word(side)+' '+r.offer.line)+'</div>'+
      '<div class="rx-tiles" aria-hidden="true">'+list+'</div><div>'+marker(c.hit+'/'+size,c.push?c.push+' push'+(c.push===1?'':'es'):'hits')+'</div></div>';
   };
   return '<div class="rx-replay" data-rx-item="'+e(ref)+'">'+cells(a,sample.a,'a')+cells(b,sample.b,'b')+
    '<div class="rx-key"><span><i data-out="hit"></i>Hit</span><span><i data-out="miss"></i>Miss</span><span><i data-out="push"></i>Push</span><span>Newest first</span></div>'+
    '<p role="status"><strong>'+changed.length+' of '+size+'</strong> '+(size===1?'result':'results')+' '+(changed.length?'changed at '+b.offer.line+'.':'changed. The results match at both lines.')+'</p>'+
    (changed.length?'<div class="rx-flips">'+changed.map(({row:q,a:x,b:y})=>'<div>'+metric(q.opponent||'Opponent unavailable',day(q.date))+'<b>'+e(q.value)+'</b><span data-flip="'+y+'">'+tone[x]+' → '+tone[y]+'</span></div>').join('')+'</div>':'')+
    '</div>';
 }
 function replay(r,side,offers,sample){
   if(!sample?.comparable||!M.active(r,side)||!r.event.id||!r.player.key||!r.market.period||!r.market.stat||!n(r.offer.line))return '';
   const same=offers.filter(q=>n(q.offer.line)&&M.active(q,side)&&M.lineKey(q)===M.lineKey(r));
   const ids=new Set(same.map(q=>q.player.id).filter(x=>x!=null).map(String));
   if(ids.size>1||!same.some(x=>id(x)===id(r)&&x.offer.line===r.offer.line))return '';
   const alts=same.filter(q=>q.offer.line!==r.offer.line).sort((a,b)=>
     Number(M.kind(b)==='standard')-Number(M.kind(a)==='standard')||
     Number(b.offer.platform!==r.offer.platform)-Number(a.offer.platform!==r.offer.platform)||
     (side==='over'?1:-1)*(a.offer.line-b.offer.line));
   const games=arr(sample.rows).filter(g=>n(g.value)&&!g.dnp&&!g.forfeit&&!g.void).slice(0,10);
   if(!games.length||!alts.length)return '';
   const options=[...new Map(alts.map(q=>[JSON.stringify([q.offer.platform,q.offer.line,M.kind(q)]),q])).values()].slice(0,16);
   const tag=JSON.stringify([id(r),M.lineKey(r),r.offer.line,side]), index=options.findIndex(q=>saved.get(tag)===JSON.stringify([id(q),q.offer.line]));
   const chosen=index<0?0:index;
   const choices=options.map((q,i)=>{
     const kind=M.kind(q);
     return '<option value="'+i+'" data-v="'+e(JSON.stringify([id(q),q.offer.line]))+'"'+(i===chosen?' selected':'')+'>'+e(label(q)+' · '+word(side)+' '+q.offer.line+(kind==='standard'?'':' · '+kind))+'</option>';
   }).join('');
   const bodies=options.map((q,i)=>'<div data-rx-slot="'+i+'"'+(i===chosen?'':' hidden')+'>'+counts(games,r,q,side,i)+'</div>').join('');
   return panel('What changes at this line?',stat(r)+' · '+(r.market.period_label||r.market.period)+'. Same results, two offered lines.',
     '<div class="rx-experiment" data-test="'+e(tag)+'">'+
      (options.length>1?'<label>Compare with <select data-rx-trial aria-label="Compare with another offer">'+choices+'</select></label>':'')+
      bodies+'<p>Past results only. The payout can differ. This comparison leaves the grade and slip unchanged.</p></div>','rx-runback');
 }
 document.addEventListener('change',ev=>{
   const node=ev.target;
   if(!node.matches?.('#hub-detail [data-rx-trial]'))return;
   const block=node.closest('.rx-experiment');
   if(!block||!node.selectedOptions.length)return;
   save(block.dataset.test,node.selectedOptions[0].dataset.v);
   for(const el of block.querySelectorAll('[data-rx-slot]'))el.hidden=el.dataset.rxSlot!==node.value;
 });


 // Plot observed prices at their actual times. Gaps after a pull stay open,
 // and an unavailable opening price never becomes a made-up movement.
 function timeline(r,doc,offers){
   const apps=arr(doc.history?.line_history?.apps).filter(a=>arr(a.points).some(q=>n(Date.parse(q.at))));
   const entries=apps.flatMap(a=>arr(a.points).filter(p=>n(Date.parse(p.at))).map(p=>({a,p}))).sort((x,y)=>Date.parse(y.p.at)-Date.parse(x.p.at));
   const values=entries.map(x=>x.p.line).filter(n);
   const first=entries.at(-1)?.p.at,end=entries[0]?.p.at;
   const lo=Math.min(...values), hi=Math.max(...values);
   const scale=t=>5+490*(Date.parse(t)-Date.parse(first))/Math.max(1,Date.parse(end)-Date.parse(first));
   const h=x=>hi===lo?34:59-(x-lo)*50/(hi-lo);
   function chart(a){
     const ticks=a.points.filter(q=>n(Date.parse(q.at))).slice().sort((a,b)=>Date.parse(a.at)-Date.parse(b.at));
     const line=ticks.filter(p=>n(p.line)), opening=line.find(t=>t.kind==='open');
     const head=a.label||a.platform, movement=opening&&n(a.current)?a.current-opening.line:null;
     let from=null, path='', marks='';
     for(const tick of ticks){
       if(!n(tick.line)||tick.kind==='pulled'){from=null;continue;}
       const x=scale(tick.at).toFixed(1), y=h(tick.line).toFixed(1);
       path+=(from?'H'+x+'V'+y:'M'+x+' '+y);
       marks+='<circle cx="'+x+'" cy="'+y+'" r="3"><title>'+e(day(tick.at)+' · '+clock(tick.at)+' · '+tick.line)+'</title></circle>';
       from=tick;
     }
     const shaft=line.length>1&&end!==first?'<svg viewBox="0 0 500 68" role="img" aria-label="'+e(head+' · '+line.length+' recorded lines')+'" preserveAspectRatio="none"><path d="'+path+'" stroke="currentColor" fill="none" stroke-width="2.5" vector-effect="non-scaling-stroke"/><g fill="currentColor">'+marks+'</g></svg>':'';
     return '<div class="rx-ticks"><header>'+marker(head,opening?'Opened at '+opening.line:'Opening unknown')+
        (n(movement)&&movement!==0?'<span class="rx-delta">'+(movement>0?'↑':'↓')+' '+e(+Math.abs(movement).toFixed(3))+'</span>':'')+
        marker(n(a.current)?a.current:'Off board',a.moves===1?'1 move':e(Number(a.moves)||0)+' moves')+'</header>'+shaft+'</div>';
   }
   const fallback=offers.filter(q=>n(q.offer.moved_from)&&q.offer.moved_from!==q.offer.line);
   if(!entries.length){
     if(!fallback.length)return '';
     return panel('From the open','Opening line and last board reading.',table(['App','Open','Latest','Checked'],fallback.map(q=>row(e(label(q)),e(q.offer.moved_from),e(q.offer.line),e(clock(q.offer.seen_at))))));
   }
   const changes={open:'Opened',move:'Moved',pulled:'Removed',payout:'Payout updated',seen:'Listed'};
   const price=p=>p.kind==='payout'?[n(p.higher)?'Over '+p.higher+'×':'',n(p.lower)?'Under '+p.lower+'×':''].filter(Boolean).join(' · '):'';
   const log=table(['Read','Book','Line','Change'],entries.map(({a,p})=>row(marker(clock(p.at),day(p.at)),e(a.label||a.platform),e(n(p.line)?p.line:'—'),marker(changes[p.kind]||'Recorded',price(p)))));
   const span=first===end?'One reading time. No earlier movement assumed.':day(first)+' '+clock(first)+' – '+day(end)+' '+clock(end)+' · Local time';
   return panel('Line movement',span,apps.map(chart).join('')+details('Price log · '+entries.length,log));
 }
 V.playerExtras=function({r,doc,head,side,research,researchState,sample}){
   const header=head.__v3Card, offers=arr(header.offers);
   let news='', matches='', links='', manual='';
   if(!r.player?.key||!r.event?.id||header.doc!==doc)return {};
   try{links=markets(r,arr(header.markets),header.now?.()??Date.now(),head);}catch{}
   try{matches=matchup(r,research,header.now?.()??Date.now());}catch{}
   // A CS2 card has two reads of opposing players. Use the short list only
   // when the verified, filterable list is unavailable. Never join by name.
   let fallback='', extra='';
   try{if(r.sport==='cs2')fallback=peerTable(r,research);}catch{}
   try{extra=V.matchFocus?.({r,doc,head,header,research,peerFallback:fallback});}catch{}
   if(extra||fallback)matches='<div class="rx-detail">'+(extra||fallback)+'</div>'+matches;
   try{news=V.lineReplay?.({r,doc,head,header,side,offers,sample,local:rows=>replay(r,side,rows,sample)}) ?? replay(r,side,offers,sample);}catch{}
   try{manual=V.testLine?.({r,doc,head,header,side,sample}) || '';}catch{}
   const replays=news;news='';
   try{news+=V.researchTape?.({r,doc,head,header,side,offers,research}) ?? timeline(r,doc,offers);}catch{try{news+=timeline(r,doc,offers);}catch{}}
   try{news+=V.researchCalls?.({r,doc,head,header,side,offers,research,researchState,sample})||'';}catch{}
   /* audit-cards-1231: no Line history tab for the empty form alone. A member who is on the tab keeps it. */
   news=replays||news||head.parentElement?.dataset.v3tab==='history'?replays+manual+news:'';
   return {matchup:matches,markets:links,history:news?'<div class="rx-detail">'+news+'</div>':''};
 };
 setInterval(()=>{
   if(document.hidden)return;
   const header=document.querySelector('#hub-detail .h-card-head')?.__v3Card;
   if(!header)return;
   const now=header.now?.()??Date.now();
   for(const el of document.querySelectorAll('#hub-detail .rx-oprice'))if(Number(el.dataset.expire)<=now)el.hidden=true;
 },10000);
})();
