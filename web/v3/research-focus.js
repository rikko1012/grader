/* Matchup research. Request a single visible tool. No saves and no recalculation of the official read. */
(function(root){
 'use strict';
 const V=root.ScoutV3;
 const e=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const n=Number.isFinite, prob=x=>n(x)&&x>=0&&x<=1, pct=x=>prob(x)?(x*100).toFixed(1)+'%':'—';
 const f=(x,d=1)=>n(x)?Number(x.toFixed(d)).toString():'—';
 const signed=x=>n(x)?(x>0?'+':'')+f(x,2):'—';
 const list=a=>Array.isArray(a)?a:[];
 const mean=a=>a.length?a.reduce((a,b)=>a+b,0)/a.length:null;
 const stat=r=>globalThis.scoutNames?.statName?.(r)||r.market.stat_label||r.market.stat;
 const states=new WeakMap();
 const tabs={matchup:'Series length',similar:'Against this team',role:'Role & results'};
 let sequence=0;
 const text=(main,small='')=>'<b>'+e(main)+'</b>'+(small?'<small>'+e(small)+'</small>':'');
 const metric=(m,s)=>'<div>'+text(m,s)+'</div>';
 const group=(...items)=>'<div class="rf-metrics">'+items.filter(Boolean).join('')+'</div>';
 const note=x=>'<p>'+e(x)+'</p>';
 const opts=(type,name,values,v)=>'<select data-rf-opt="'+type+'" aria-label="'+e(name)+'">'+values.map(([id,l])=>'<option value="'+e(id)+'"'+(v===String(id)?' selected':'')+'>'+e(l)+'</option>').join('')+'</select>';
 function table(labels,rows,compact=false){
   return '<div class="rx-scroll" tabindex="0" role="region" aria-label="'+e(labels.join(', '))+'"><table'+(compact?' class="rf-opponent-log" role="table"':'')+'><thead><tr>'+
     labels.map(t=>'<th scope="col">'+e(t)+'</th>').join('')+'</tr></thead><tbody>'+
     rows.map(row=>'<tr>'+row.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';
 }
 const button=(k,txt,v='',extra='')=>'<button type="button" data-rf="'+k+'" value="'+e(v)+'" '+extra+'>'+e(txt)+'</button>';
 function day(value){
   const stamp=new Date(/^\d{4}-\d\d-\d\d$/.test(value)?value+'T12:00:00':value);
   return n(+stamp)?stamp.toLocaleDateString(undefined,{month:'short',day:'numeric'}):'—';
 }
 function identity(r){
   return {sport:r.sport,book:r.offer.platform,id:r.offer.offer_id,revision:r.offer.revision,
     event:r.event.id,player:r.player.key,team:r.player.team,opponent:r.player.opponent,stat:r.market.stat,
     period:r.market.period,line:r.offer.line,start:r.event.start_utc,lock:r.event.lock_utc||r.event.start_utc};
 }
 function same(s,doc,tab){
   if(!doc?.anchor||doc.tab!==tab||!doc.data||typeof doc.data!=='object')return false;
   const k=identity(s.ctx.r);
   return k.revision&&k.event&&n(k.line)&&Object.keys(k).every(i=>(doc.anchor[i]??null)===(k[i]??null));
 }
 function pathModel(d,r,now){
   if(!d||![3,5].includes(d.bo)||!prob(d.price?.p_team)||d.score?.bo!==d.bo||d.score?.basis!=='derived')return null;
   if(r.event.best_of!=null&&+r.event.best_of!==d.bo)return null;
   const at=Date.parse(d.price.seen_at),expiry=Date.parse(d.price.expires_at);
   if(r.sport==='cs2'&&!(at<=now&&expiry>now))return null;
   if(!(Date.parse(r.event.lock_utc||r.event.start_utc)>now))return null;
   const need=(d.bo+1)/2, paths=[];
   for(let lost=0;lost<need;lost++){
     const win=d.score.scores?.[need+'-'+lost], loss=d.score.scores?.[lost+'-'+need];
     if(!prob(win)||!prob(loss))return null;
     paths.push({win,loss,maps:need+lost});
   }
   const exp=paths.reduce((sum,x)=>sum+(x.win+x.loss)*x.maps,0);
   const won=paths.reduce((sum,x)=>sum+x.win,0), lost=paths.reduce((sum,x)=>sum+x.loss,0);
   if(Math.abs(won+lost-1)>.001||Math.abs(won-d.price.p_team)>.002||!n(d.score.expected_maps)||Math.abs(exp-d.score.expected_maps)>.003)return null;
   return {probLast:Math.min(1,paths.at(-1).win+paths.at(-1).loss),paths,exp:d.score.expected_maps,need};
 }
 function series(s,d){
   const {r,header}=s.ctx, now=header.now?.()??Date.now();
   // HTTP Date rounds down to seconds. A quote just received can be newer
   // than the estimated server clock. Recheck the same quote only once it
   // becomes eligible, keeping the original expiry and match lock intact.
   const seen=Date.parse(d?.price?.seen_at), wait=seen-now;
   clearTimeout(s.seenTimer);
   if(r.sport==='cs2'&&wait>0&&wait<=3000&&pathModel(d,r,seen)){
     s.seenTimer=setTimeout(()=>{
       if(s.tab==='matchup'&&visible(s)&&s.cache.get('matchup')?.data===d)paint(s);
     },wait+20);
     return '<p role="status">Checking the series price…</p>';
   }
   const valid=pathModel(d,r,now);if(!valid)return '';
   const {paths,exp,probLast,need}=valid;
   const costs=d.price,team=r.player.team,opp=r.player.opponent;
   const summary=group(metric(pct(probLast),'Reaches map '+d.bo),metric(f(exp,2),'Expected maps'),metric(pct(costs.p_team),team+' win chance'+(r.sport==='cs2'?' now':'')));
   const bar=(x,sc)=>'<div><span>'+sc+'</span><span><i style="width:'+x*100+'%"></i></span><b>'+pct(x)+'</b></div>';
   const breakdown='<div class="rf-paths"><div><b>'+e(team)+'</b>'+paths.map(({win},i)=>bar(win,need+'–'+i)).join('')+'</div><div><b>'+e(opp)+'</b>'+
     paths.map(({loss},i)=>bar(loss,i+'–'+need)).join('')+'</div></div>';
   const records=list(d.recent).filter(x=>!!x.opp&&prob(x.win_p)&&['W','L'].includes(x.result));
   const near=records.length&&Number.isSafeInteger(d.n)&&d.n>=records.length&&Number.isSafeInteger(d.won)&&
     d.won>=0&&d.won<=d.n&&prob(d.band)?'<details><summary>'+e(d.won+(d.won===1?' win':' wins')+' in '+d.n+' series at similar prices')+'</summary>'+
     note('Within '+f(d.band*100)+' percentage points of this team’s series price. Showing '+records.length+' with complete records.')+
     table(['Date','Opponent','Win chance','Result'],records.map(x=>[e(day(x.date)),e(x.opp),pct(x.win_p),text(x.result,x.score)]))+'</details>':'';
   const impact=d.bo===3&&['maps13','maps1_3'].includes(r.market.period)?
       'A 2–0 series finishes in two maps. This market can include a third.':
       ['map1','maps12','maps1_2'].includes(r.market.period)?'Extra maps do not count toward this line.':'';
   return '<h4>Does it go the distance?</h4>'+summary+breakdown+
     note('Best of '+d.bo+' · '+(costs.source||'Series price')+(r.sport==='lol'?' saved with the forecast':'')+'. Estimates assume independent maps with the same win chance on each. '+impact)+near;
 }
 // Never infer a price, projection or line from another player. The older
 // focus payload omits map names. Borrow just those labels from the same
 // card when the result identifies one appearance in each verified list.
 function peerMaps(ctx,rows){
   const {r,research:q}=ctx, id=q?.identity;
   const wanted={sport:r.sport,book:r.offer.platform,id:r.offer.offer_id,revision:r.offer.revision,
     event_id:r.event.id,player:r.player.key,stat:r.market.stat,period:r.market.period};
   const matches=id&&q.source==='HLTV'&&q.comparable===true&&q.history_scope===r.market.period&&
     Object.keys(wanted).every(k=>wanted[k]&&id[k]===wanted[k]);
   const key=(x,name)=>name&&x.team&&x.date&&n(x.value)&&['W','L'].includes(x.result)?
     JSON.stringify([name,x.team,x.date,x.value,x.result]):null;
   const index=new Map(), seen=new Set();
   if(matches){
     for(const x of list(q.matchup?.similar)){
       const k=x&&key(x,x.name);
       if(k)index.set(k,index.has(k)?null:x.maps);
     }
     for(const x of rows){
       const k=key(x,x.player);
       if(seen.has(k))index.delete(k);
       seen.add(k);
     }
   }
   return x=>x.maps??index.get(key(x,x.player));
 }
 function cs2Log(r,shown,maps=x=>x.maps,source=shown){
   const count={map1:1,maps12:2,maps13:3}[r.market.period];
   const sub=v=>v?'<small>'+e(v)+'</small>':'';
   const book=v=>/^(underdog|ud)$/i.test(v)?'Underdog':/^(prizepicks|pp)$/i.test(v)?'PrizePicks':'';
   const names=x=>{
     const a=list(maps(x));
     if(!count||a.length!==count||!a.every(v=>typeof v==='string'&&v.trim()))return '';
     const labels=a.map(v=>v.trim().replace(/^de_/i,'').replace(/^dust2$/i,'Dust 2').replace(/^./,c=>c.toUpperCase()));
     return '<span class="rfo-maps">'+labels.map(e).join(' + ')+'</span>';
   };
   let last=null;
   return table(['Player','Series','Result'],shown.map(x=>{
     const mapNames=names(x)||'';
     const id=Number.isSafeInteger(x.series_group)&&x.series_group>0&&x.team&&mapNames?
       JSON.stringify([x.series_group,x.team,x.date,mapNames,x.result,x.win_p]):null;
     const repeat=!!id&&id===last;
     last=id;
     const rank=Number.isInteger(x.spot)&&x.spot>=1&&x.spot<=5?'Rank '+x.spot:'';
     const finish=rank&&x.role?'<span class="rfo-sr">'+rank+'</span><span aria-hidden="true">#'+x.spot+'</span>':rank;
     const who='<b data-rfo-row="'+source.indexOf(x)+'">'+e(x.player)+'</b>'+((x.role||rank)?'<small class="rfo-info">'+
       (x.role?'<span>'+e(x.role)+'</span>':'')+(rank?'<span>'+finish+'</span>':'')+'</small>':'');
     const result=['W','L'].includes(x.result)?'<span class="rfo-status rfo-'+x.result+'">'+x.result+'</span>':'';
     const head='<span class="'+(repeat?'rfo-copy':'rfo-match')+'">'+
       '<span class="rfo-meta"><b>'+e(x.team)+'</b>'+result+'<span>'+e(day(x.date))+'</span></span>'+
       (prob(x.win_p)?'<span class="rfo-price">Team win <b>'+pct(x.win_p)+'</b></span>':'')+mapNames+'</span>';
     const platform=book(x.book), logo=platform&&V.bookLogo?.(platform.toLowerCase());
     const line=n(x.line)?'<span class="rfo-line">'+(platform?'<span class="rfo-book" title="'+platform+'">'+(logo||'')+
       '<span class="'+(logo?'rfo-sr':'rfo-label')+'">'+platform+'</span></span>':'')+
       '<span>'+(x.value>x.line?'Over ':x.value<x.line?'Under ':'Push ')+f(x.line,2)+'</span></span>':'';
     const comparison=line+(n(x.projection)?sub('Proj '+f(x.projection,2)):'');
     const measure=comparison?'<span class="rfo-compare">'+comparison+'</span>':'';
     const unit=r.market.stat==='hs'?' HS':r.market.stat==='kills'?' K':'';
     const score='<span class="rfo-result"><b>'+f(x.value)+unit+'</b>'+(n(x.projection)?sub('Diff '+signed(x.value-x.projection)):'')+'</span>';
     return [who,head,measure+score];
   }),true);
 }
 function peers(s,d){
   const r=s.ctx.r, rows=list(d.rows).filter(x=>n(x.value)&&x.player&&x.date), o=s.filters;
   if(!rows.length)return '';
   const role=[...new Set(rows.map(x=>x.role).filter(x=>typeof x==='string'&&x))].sort();
   const spots=[...new Set(rows.map(x=>x.spot).filter(x=>Number.isInteger(x)&&x>=1&&x<=5))].sort();
   const price=rows.some(x=>prob(x.win_p)), compact=r.sport==='cs2';
   const select=(type,name,values,current)=>{
     const field=opts(type,name,values,current);
     return compact?'<span class="rfo-control'+(current?' is-set':'')+'">'+field+'</span>':field;
   };
   const options=(role.length?select('role','Filter by role',[['','All roles'],...role.map(x=>[x,x])],o.role):'')+
     (spots.length?select('spot','Filter by finish',[['',compact?'All ranks':'All finishes'],...spots.map(x=>[x,(compact?'Rank #':'Finished #')+x])],o.spot):'')+
     (price?select('odds','Prior win chance',[['',compact?'Team odds':'Any price'],['fav','Favorites'],['dog','Underdogs'],['even','40–60%']],o.odds):'');
   const filtered=rows.filter(x=>(!o.role||o.role===x.role)&&(!o.spot||String(x.spot)===o.spot)&&
      (!o.odds||prob(x.win_p)&&(o.odds==='fav'?x.win_p>.5:o.odds==='dog'?x.win_p<.5:x.win_p>=.4&&x.win_p<=.6)));
   // Only the opponent's own verified line belongs here. The initial checks
   // run before filtering, so new rows cannot be inserted under a reader's
   // finger. After that, make every verified result usable even on a slow disk.
   const archive=s.cache?.get('similar');
   const pending=compact&&d.archive_pending===true;
   const checking=pending&&!archive?.exhausted;
   const mixed=compact&&!checking&&rows.some(x=>n(x.line))&&rows.some(x=>!n(x.line));
   const linesOnly=mixed&&o.lines===true;
   const selected=linesOnly?filtered.filter(x=>n(x.line)):filtered;
   const title='<h4>'+(mixed||checking?'<span class="rfo-full">Players who faced </span><span class="rfo-short">Against </span>':'Players who faced ')+e(r.player.opponent)+'</h4>'+
     note(stat(r)+' · '+(r.market.period_label||r.market.period)+(n(d.days)?' · Last '+d.days+' days':'')+(d.trimmed?' · Latest results shown':''));
   const toggle=mixed?button('lines','With lines','','aria-pressed="'+linesOnly+'" aria-label="With lines only"'):
     checking?'<span role="status" class="rfo-check">Checking lines…</span>':'';
   const header=(compact?'<div class="rfo-heading'+(mixed||checking?' has-lines':'')+'"><div>'+title+'</div>'+toggle+'</div>':title)+
     (options?'<div class="rf-options'+(compact?' rfo-filters':'')+'">'+options+'</div>':'');
   const recheck=pending&&archive?.exhausted?
     button('archive',archive.checking?'Checking saved lines…':'Check saved lines','',archive.checking?'disabled':''):'';
   if(!selected.length)return header+note(linesOnly&&filtered.length?'No saved lines match these filters.':'No appearances match these filters.')+button('reset','Clear filters')+recheck;
   const priced=selected.filter(x=>n(x.line)), over=priced.filter(x=>x.value>x.line).length, under=priced.filter(x=>x.value<x.line).length;
   const scored=selected.filter(x=>n(x.projection)), delta=scored.length>=5?mean(scored.map(x=>x.value-x.projection)):null;
   const unit=r.market.stat==='hs'?' HS':r.market.stat==='kills'?' K':'';
   const ties=priced.length-under-over;
   const stats=compact?'<div class="rf-metrics rfo-summary'+(priced.length&&delta!=null?' has-three':'')+'">'+
     metric(f(mean(selected.map(x=>x.value)),2)+unit,'Avg. of '+selected.length)+
     (priced.length?'<div><b>'+over+' O · '+under+' U</b><small>'+priced.length+
       (ties?' <span class="rfo-full">saved </span>':' saved ')+(priced.length===1?'line':'lines')+
       (ties?' · '+ties+(ties===1?' push':' pushes'):'')+'</small></div>':'')+
     (delta!=null?metric(signed(delta),'Avg. vs proj.'):'')+'</div>'+recheck:
     group(metric(f(mean(selected.map(x=>x.value)),2),'Avg. across '+selected.length+' appearances'),
     priced.length?metric(over+' O · '+under+' U',priced.length+' saved lines · '+(priced.length-under-over)+' pushes'):'',
     delta!=null?metric(signed(delta),'Avg. result − projection'):'',recheck);
   const explain=delta!=null?note('Across '+scored.length+' saved projections in this sample, results averaged '+(delta===0?'exactly the projection':f(Math.abs(delta),2)+' '+(delta>0?'above':'below')+' the projection')+'.'+
     (scored.length<8?' Small sample.':'')+' This comparison leaves the current grade unchanged.'):
       scored.length?note('The average projection difference appears after five matched results.'):'';
   const shown=selected.slice(0,s.count), log=r.sport==='cs2'?cs2Log(r,shown,peerMaps(s.ctx,rows),rows):table(['Player','Series','Result','Own line','Projection','Difference','Win chance'],
     shown.map(x=>[text(x.player,[x.team,x.role].filter(Boolean).join(' · ')),text(day(x.date),[['W','L'].includes(x.result)?x.result:'',x.spot?'Finished #'+x.spot:''].filter(Boolean).join(' · ')),
       text(f(x.value),n(x.line)?x.value>x.line?'Over':x.value<x.line?'Under':'Push':''),
       text(f(x.line),x.book),f(x.projection),n(x.projection)?signed(x.value-x.projection):'—',pct(x.win_p)]));
   // Keep small samples and unequal coverage explicit above the list.
   const after=compact&&scored.length>=8&&selected.every(x=>n(x.line)===n(x.projection));
   const top=stats+(after?'':explain);
   const notes=(after?explain:'')+
     (compact&&priced.length<selected.length?note('Results cover every appearance in this view. Only a line recorded before the series counts toward Over or Under.'):'')+
     note(compact?'Rank compares teammates for this stat.'+(price?' Win % is the team’s pregame chance.':'')+
       (scored.length?' Diff is the result minus the saved projection.':''):
       'Finish ranks each player within the team for this stat. Each appearance is counted once. Missing prices and forecasts stay blank.');
   const more=shown.length<selected.length?button('more','Show more · '+shown.length+' of '+selected.length):'';
   return header+(compact?'<div class="rfo-top">'+top+'</div>':top)+log+more+
     (compact?'<div class="rfo-notes">'+notes+'</div>':notes);
 }

 // Never fetch a price as a side effect of opening Role. The two permitted
 // sources are already tied to this event, market and offer revision.
 const instant=value=>typeof value==='string'&&/(Z|[+-]\d\d:\d\d)$/.test(value)?Date.parse(value):NaN;
 function roleContext(s){
   const {r,head,header,doc,research}=s.ctx;
   if(!['cs2','lol'].includes(r.sport)||!header?.member||header.doc!==doc||!head?.isConnected||
       head.__v3Card!==header||!r.offer?.revision||!r.player.team||!r.player.opponent||
       r.player.team===r.player.opponent||r.event.status&&r.event.status!=='scheduled')return {};
   const now=header.now?.()??Date.now();
   const close=Math.min(instant(r.event.start_utc),instant(r.event.lock_utc||r.event.start_utc),
     r.offer.expires_at?instant(r.offer.expires_at):Infinity);
   if(!(now<close))return {};
   const sc=r.scout||{}, label=[...head.parentElement?.querySelectorAll('#hub-decision :is(.v3p-cmp3__t b,.v3p-scale3__m.is-proj)')||[]].find(x=>x.getClientRects().length);
   const projection=n(sc.projection)&&sc.projection>=0&&!sc.hold&&!sc.chance_withheld&&!sc.letter_held&&
     !sc.offer_fact?.chance_withheld&&!r.forecast_pending&&
     label?.textContent.replace('Projection','').trim()===sc.projection.toFixed(1)?sc.projection:null;
   const cached=s.cache?.get('matchup'), price=cached?.data?.price;
   if(price&&typeof price.source==='string'&&price.source.trim()&&prob(price.p_team)&&price.p_team>0&&price.p_team<1&&
      instant(price.seen_at)<=now&&now<instant(price.expires_at)&&now<cached.expiry){
     return {p:price.p_team,projection,until:Math.min(close,cached.expiry,instant(price.expires_at))};
   }
   const id=research?.identity, t=research?.tonight;
   const required={sport:r.sport,book:r.offer.platform,id:r.offer.offer_id,revision:r.offer.revision,
     stat:r.market.stat,period:r.market.period,player:r.player.key,event_id:r.event.id};
   if(id&&t&&research.comparable===true&&(r.sport!=='cs2'||research.source==='HLTV')&&
      Object.keys(required).every(key=>required[key]&&required[key]===id[key])&&(!t.team||t.team===r.player.team)&&
      (!t.opponent||t.opponent===r.player.opponent)&&typeof t.odds_source==='string'&&t.odds_source.trim()&&
      t.draw_pct==null&&n(t.win_pct)&&t.win_pct>0&&t.win_pct<100&&n(t.opponent_pct)&&t.opponent_pct>0&&
      Math.abs(t.win_pct+t.opponent_pct-100)<.1&&now<instant(t.odds_expires_at)){
     return {p:t.win_pct/100,projection,until:Math.min(close,instant(t.odds_expires_at))};
   }
   return {projection,until:close};
 }
 function resultRange(s,a,b){
   const r=s.ctx.r, line=r.offer.line, {p,projection,until}=roleContext(s);
   s.roleUntil=until;
   const weighted=prob(p)?p*a.avg+(1-p)*b.avg:null;
   const values=[line,a.avg,b.avg,weighted,projection].filter(n), low=Math.min(...values), high=Math.max(...values);
   const x=v=>high===low?50:5+90*(v-low)/(high-low);
   const mark=(kind,v)=>n(v)?'<i class="rf-point is-'+kind+'" style="left:'+x(v)+'%"></i>':'';
   const key=(kind,name,value)=>'<div class="is-'+kind+'"><span>'+e(name)+'</span><b>'+e(value)+'</b></div>';
   const left=Math.min(x(a.avg),x(b.avg)), width=Math.abs(x(a.avg)-x(b.avg));
   const win=key('win','Wins',f(a.avg,2)),loss=key('loss','Losses',f(b.avg,2));
   return '<section class="rf-range" aria-label="Historical averages by series result">'+
     '<div class="rf-range-ends">'+(a.avg<b.avg?win+loss:loss+win)+'</div>'+
     '<div class="rf-track" aria-hidden="true"><i class="rf-pair" style="left:'+left+'%;width:'+width+'%"></i>'+
     mark('line',line)+mark('loss',b.avg)+mark('win',a.avg)+mark('official',projection)+mark('weighted',weighted)+'</div>'+
     '<div class="rf-range-keys">'+key('line','Offered line',f(line,2))+
       (n(projection)?key('official','Projection',projection.toFixed(1)):'')+
       key('weighted',n(weighted)?'At '+pct(p)+' to win':'Weighted avg',f(weighted,2))+'</div>'+
     note(n(weighted)?'The open dot uses '+r.player.team+'’s current win chance to weight these historical averages.':
       'No verified two-way match price is available for this comparison.')+'</section>';
 }
 function role(s,d){
   const r=s.ctx.r, games=d.games??d.maps;
   const first=[d.role,d.role_change?'Recent role change':'',d.stand_in===true?'Stand-in':''].filter(x=>typeof x==='string'&&x);
   const head=group(n(d.spot)&&n(d.of)?metric('#'+d.spot+' of '+d.of,'Team kill share rank'):'',
     prob(d.kill_share)?metric(pct(d.kill_share),'Team kills'):'',
     prob(d.kill_participation)?metric(pct(d.kill_participation),'Kill participation'):'',
     n(d.gpm)?metric(f(d.gpm,0),'Gold / min'):'',n(d.cs_per_min)?metric(f(d.cs_per_min,2),'CS / min'):'',
     n(d.kda)?metric(f(d.kda,2),'KDA'):'');
   const records=list(d.heroes||d.champions).filter(x=>typeof (x.hero||x.champion)==='string'&&n(x.avg)&&Number.isInteger(x.games)&&x.games>0);
   const gameLabel=r.sport==='dota'?'Hero':'Champion';
   const log=records.length?'<h4>'+gameLabel+' results</h4>'+table([gameLabel,'Maps','Average per map'],records.map(x=>[text(x.hero||x.champion),x.games,f(x.avg,2)])):'';
   const a=d.wins_losses?.win,b=d.wins_losses?.loss;
   const sample=g=>Number.isSafeInteger(g?.n)&&g.n>0&&n(g.avg)&&g.avg>=0&&
     [g.over,g.under,g.push].every(v=>Number.isSafeInteger(v)&&v>=0)&&g.over+g.under+g.push===g.n;
   const compare=['cs2','lol'].includes(r.sport)&&sample(a)&&sample(b)&&n(r.offer.line)&&d.wins_losses?.line===r.offer.line;
   let content='';
   if(compare){
     const marks=(group,label)=>[text(label,group.n+' series'),f(group.avg,2),group.over??'—',group.under??'—',group.push??'—'];
     content='<h4>How much does a win matter?</h4>'+
       note((r.market.period_label||r.market.period)+' · '+stat(r)+' against '+r.offer.line+' · last 12 months')+
       resultRange(s,a,b)+
       table(['Team','Average','Over','Under','Push'],[marks(a,'Wins'),marks(b,'Losses')]);
     const win=s.weight??50, total=(a.avg*win+b.avg*(100-win))/100;
     content+='<div class="rf-test"><label>Try a win chance for '+e(r.player.team)+
       '<output>'+win+'%</output><input type="range" data-rf-win min="0" max="100" step="1" value="'+win+'" /></label>'+
       '<div><span>'+e(stat(r))+' at this mix</span><b>'+f(total,2)+'</b></div></div>'+
       note('The slider starts at 50%. It only changes the historical mix. The projection, grade and stake stay the same.'+
       (Math.min(a.n,b.n)<8?' One group has fewer than eight series.':''));
   }
   if(!content&&!records.length&&!first.length&&head===group())return '';
   return '<h4>'+e(first.join(' · ')||'Role in the lineup')+'</h4>'+
     note([n(games)?games+(r.sport==='cs2'?' maps':' games'):'',stat(r),r.market.period_label||r.market.period].filter(Boolean).join(' · '))+head+content+log;
 }
 function currentCard(s){
   const {head,r,doc}=s.ctx;
   return head.isConnected&&head.__v3Card?.doc===doc&&head.__v3Card.member===s.member&&
     states.get(doc)===s&&JSON.stringify(identity(r))===s.id;
 }
 function visible(s){
   const {head}=s.ctx;
   if(!currentCard(s)||head.parentElement?.dataset.v3tab!=='matchup')return null;
   return head.parentElement.querySelector('[data-rf-panel="'+s.token+'"]');
 }
 // Only archive cells and their summary change. Leave the active controls,
 // the scroll region and each row in place, including on expanded lists.
 function refreshRows(s,el,markup){
   const next=document.createElement('template');
   next.innerHTML=markup;
   const rows=el.querySelectorAll('tbody tr'), fresh=next.content.querySelectorAll('tbody tr');
   const summary=el.querySelector('.rfo-top'), updated=next.content.querySelector('.rfo-top');
   if(!rows.length||!fresh.length||!summary||!updated)return false;
   const box=s.ctx.head.parentElement, top=box.getBoundingClientRect().top;
   const pin=rows[0].getBoundingClientRect().top<top&&
     ([...rows].find(row=>row.getBoundingClientRect().bottom>top)||rows[rows.length-1]);
   const y=pin&&pin.getBoundingClientRect().top;
   // Previously unavailable team prices can arrive together with the
   // archive. Add just the new controls, retaining any open role/rank picker.
   const head=el.querySelector('.rfo-heading'), heading=next.content.querySelector('.rfo-heading');
   if(head&&heading&&head.innerHTML!==heading.innerHTML)head.replaceWith(heading);
   const options=el.querySelector('.rfo-filters'), incoming=next.content.querySelector('.rfo-filters');
   if(!options&&incoming)summary.before(incoming);
   else if(options&&incoming&&!options.querySelector('[data-rf-opt="odds"]')){
     const odds=incoming.querySelector('[data-rf-opt="odds"]');
     if(odds)options.append(odds.parentElement);
   }
   if(summary.innerHTML!==updated.innerHTML)summary.replaceWith(updated);
   // With lines or Team odds can admit new results in the middle of the
   // list. The source order was checked before accepting the whole packet.
   const key=row=>row.querySelector('[data-rfo-row]').dataset.rfoRow;
   const body=rows[0].parentElement;
   let cursor=rows[0];
   for(const row of fresh){
     if(!cursor||key(cursor)!==key(row)){body.insertBefore(row,cursor);continue;}
     if(cursor.innerHTML!==row.innerHTML)cursor.innerHTML=row.innerHTML;
     cursor=cursor.nextElementSibling;
   }
   while(cursor){const extra=cursor;cursor=cursor.nextElementSibling;extra.remove();}
   const more=el.querySelector('[data-rf=more]'), extra=next.content.querySelector('[data-rf=more]');
   if(more&&extra)more.textContent=extra.textContent;
   else if(more)more.remove();
   else if(extra)el.lastElementChild.before(extra);
   el.lastElementChild.replaceWith(next.content.lastElementChild);
   if(pin?.isConnected)box.scrollTop+=pin.getBoundingClientRect().top-y;
   el._rf=markup;
   return true;
 }
 function paint(s,archive=false){
   const el=visible(s);
   if(!el)return;
   const key=s.tab, data=s.cache.get(key), tabsToShow=s.names;
   let body='';
   if(data?.data)body=({matchup:series,similar:peers,role})[key](s,data.data);
   const showPeers=key==='similar'&&s.ctx.r.sport==='cs2'&&!!body;
   if(key==='role'&&n(s.roleUntil)&&s.roleWake!==s.roleUntil){
     const delay=s.roleUntil-(s.ctx.header.now?.()??Date.now());
     clearTimeout(s.roleTimer);
     s.roleWake=s.roleUntil;
     if(delay>0&&delay<2147483600)s.roleTimer=setTimeout(()=>{
       if(s.tab==='role'&&visible(s))paint(s);
     },delay+30);
   }
   const fallback=!body&&key==='similar'&&s.ctx.peerFallback;
   if(!body&&s.waiting.has(key))body='<p role="status">Loading '+e(tabs[key].toLowerCase())+'…</p>';
   else if(!body&&data?.retry)body=note('This source hasn’t returned yet.')+button('retry','Try again');
   else if(!body&&data&&!fallback)body=note(({similar:'No verified games against this opponent for the selected market.',
     matchup:'A series price and confirmed match format are needed to estimate map count.',role:'No matching role or lineup data for this period.'})[key]);
   if(fallback)body+=fallback;
   if(!body)body=note('Select a question to see the evidence for this line.');
   const markup=(tabsToShow.length>1?'<div class="rf-tabs" role="group" aria-label="Matchup tools">'+tabsToShow.map(t=>button('tab',tabs[t],t,'aria-pressed="'+(key===t)+'"')).join('')+'</div>':'')+body;
   if(el._rf===markup)return;
   el.classList.toggle('rf-show-peers',showPeers);
   const focused=el.contains(document.activeElement)?document.activeElement:null;
   const patched=archive&&refreshRows(s,el,markup);
   if(!patched){el._rf=markup;el.innerHTML=markup;}
   if(focused&&!focused.isConnected){
     const target=focused.hasAttribute('data-rf-win')?el.querySelector('[data-rf-win]'):Array.from(el.querySelectorAll('button,select')).find(i=>focused.dataset.rfOpt?
         i.dataset.rfOpt===focused.dataset.rfOpt:i.dataset.rf===focused.dataset.rf&&i.value===focused.value);
     (target||archive&&el.querySelector('.rx-scroll'))?.focus?.({preventScroll:true});
   }
   if(patched)return;
   el.onclick=event=>{
     const b=event.target.closest('button[data-rf]');if(!b)return;
     const x=b.dataset.rf;
     if(x==='tab'&&s.names.includes(b.value)){s.tab=b.value;open(s);return;}
     if(x==='retry'){s.cache.delete(s.tab);open(s);return;}
     if(x==='archive'){
       const c=s.cache.get('similar');
       if(!c?.job?.running&&applyArchive(s))paint(s,true);
       else checkArchive(s,c,true);
       return;
     }
     if(x==='more'||x==='lines'||x==='reset')applyArchive(s);
     if(x==='more')s.count+=15;
     if(x==='lines'){s.filters.lines=!s.filters.lines;s.count=15;}
     if(x==='reset'){s.filters=Object.create(null);s.count=15;}
     paint(s);
   };
   el.onchange=event=>{
     const k=event.target.dataset.rfOpt;
     if(!['odds','role','spot'].includes(k))return;
     applyArchive(s);
     s.filters[k]=event.target.value;s.count=15;paint(s);
   };
   el.oninput=event=>{
     const input=event.target;
     if(!input.hasAttribute('data-rf-win')||s.tab!=='role')return;
     const w=data?.data?.wins_losses;if(!w)return;
     const win=input.valueAsNumber;s.weight=win;
     el.querySelector('.rf-test output').textContent=win+'%';
     el.querySelector('.rf-test b').textContent=f((win*w.win.avg+(100-win)*w.loss.avg)/100,2);
   };
 }
 function focusURL(r,k){
   return 'research-focus?'+new URLSearchParams({sport:r.sport,tab:k,id:r.offer.offer_id,book:r.offer.platform,revision:r.offer.revision});
 }
 // A partial archive is still a verified result list. Open the filters and
 // manual check after the two quick reads. A cold archive can still be
 // adding lines and team prices several minutes after the board appears.
 const archiveDelays=[1500,3000,15000,30000,60000,75000,120000,255000];
 function foreground(fn){
   if(!document.hidden){fn();return;}
   const resume=()=>{
     if(document.hidden)return;
     document.removeEventListener('visibilitychange',resume);
     root.removeEventListener('pageshow',resume);
     fn();
   };
   document.addEventListener('visibilitychange',resume);
   root.addEventListener('pageshow',resume);
 }
 // A new line or team price can insert entire groups above a filtered row.
 // Keep one verified snapshot per offer until the reader changes the list.
 function applyArchive(s){
   const c=s.tab==='similar'&&s.cache.get('similar');
   if(!c?.staged)return false;
   c.data=c.staged;c.staged=null;
   return true;
 }
 function checkArchive(s,c,manual=false){
   const k='similar';
   if(s.tab!==k||s.ctx.r.sport!=='cs2'||c?.data?.archive_pending!==true||c.checking||
      (manual?!c.exhausted||document.hidden:c.job||c.checks>=archiveDelays.length||c.staged&&!c.staged.archive_pending))return;
   const active=()=>s.tab===k&&s.cache.get(k)===c&&s.ctx.head.__v3Card?.features?.focus_tools&&visible(s);
   if(!active())return;
   // A manual press takes the place of a scheduled check. Only the current
   // job may run, even if a foreground event arrives after a card repaint.
   if(manual){
     c.checking=true;
     paint(s,true);
     if(c.job?.running){c.job.requested=true;return;}
     clearTimeout(c.job?.timer);
   }
   const job=c.job={requested:manual};
   job.timer=setTimeout(()=>foreground(run),manual?0:(c.delays||archiveDelays)[c.checks||0]);
   async function run(){
     if(c.job!==job)return;
     if(!active()){c.job=null;c.checking=false;return;}
     job.running=true;
     c.checks=(c.checks||0)+1;
     try{
       const doc=await s.ctx.header.api(focusURL(s.ctx.r,k),manual?undefined:'cs2-archive-recheck');
       if(s.cache.get(k)!==c||!currentCard(s)||!same(s,doc,k))return;
       const before=list((c.staged||c.data).rows), after=list(doc.data.rows);
       if(!after.length||after.length!==before.length||!before.every((x,i)=>{
         const y=after[i];
         return y&&['date','player','team','value','result','role','spot','series_group'].every(p=>x[p]===y[p])&&
           (x.win_p===y.win_p||x.win_p==null&&prob(y.win_p))&&
           JSON.stringify(x.maps)===JSON.stringify(y.maps)&&
           (!n(x.line)||x.line===y.line)&&(!n(x.projection)||x.projection===y.projection)&&
           (!x.book||x.book===y.book)&&(!x.at||x.at===y.at);
       }))return;
       // A late line gain can leave another short-lived receipt underway.
       // Borrow time from the next check but keep the final price check
       // at the same point, even if that first follow-up gains more lines.
       const i=c.checks;
       if(!job.requested&&i===archiveDelays.length-2&&doc.data.archive_pending===true&&
          before.some((x,j)=>!n(x.line)&&n(after[j].line))){
         c.delays=archiveDelays.slice();
         c.delays[i+1]+=c.delays[i]-8000;
         c.delays[i]=8000;
       }
       const o=s.filters;
       const membershipChange=(o.lines||o.odds)&&before.some((x,i)=>
         o.lines&&!n(x.line)&&n(after[i].line)||o.odds&&!prob(x.win_p)&&prob(after[i].win_p));
       if(!job.requested&&(c.staged||membershipChange))c.staged=doc.data;
       else {c.data=doc.data;c.staged=null;}
     }catch{/* Keep the verified rows on a failed background read. */}
     finally{
       c.exhausted=!!c.staged||c.checks>=2;
       foreground(()=>{
         c.job=null;c.checking=false;
         if(active()){
           // A requested read can fail after the last good partial arrived.
           if(job.requested)applyArchive(s);
           paint(s,true);checkArchive(s,c);
         }
       });
     }
   }
 }
 async function open(s){
   if(!visible(s))return;
   const {r,header}=s.ctx, k=s.tab, c=s.cache.get(k);
   if(k==='similar'&&r.sport==='cs2'&&document.hidden){
     if(!s.onReturn){
       s.onReturn=true;
       foreground(()=>{s.onReturn=false;if(k===s.tab)open(s);});
     }
     return;
   }
   const now=header.now?.()??Date.now();
   // The ordinary two-minute TTL can elapse during a slow archive read.
   // Keep this exact card's historical results and its bounded check count.
   const archive=k==='similar'&&r.sport==='cs2'&&
     (c?.data?.archive_pending===true||c?.checks||list(c?.data?.rows).some(x=>n(x?.line)));
   if(c?.expiry>now||archive||s.waiting.has(k)){paint(s);checkArchive(s,c);return;}
   s.cache.delete(k);s.waiting.add(k);paint(s);
   let again=0;                                             /* a busy server is asked again twice before the member sees a button */
   try{
     const doc=await header.api(focusURL(r,k),'focus-panel');
     const expiry=k==='matchup'?Math.min(Date.parse(doc?.data?.price?.expires_at)||Infinity,Date.parse(r.event.lock_utc||r.event.start_utc)):Infinity;
     if(same(s,doc,k))s.cache.set(k,{data:doc.data,expiry:Math.min(now+120000,expiry)});
     else s.cache.set(k,{expiry:now+30000});
     s.tries[k]=0;
     if(k==='matchup'&&expiry>now&&expiry-now<24*3600*1000){
       clearTimeout(s.timer);
       s.timer=setTimeout(()=>{if(s.tab===k&&visible(s))paint(s);},Math.max(20,expiry-(header.now?.()??Date.now())+25));
     }
   }catch(err){
     // During a restart, a proxy can answer before the research service can.
     const attempt=(s.tries[k]||0)+1;
     const wait=Math.max(1500*attempt,(err?.retryAt||0)-Date.now());
     if([502,503,504].includes(err?.status)&&attempt<=2&&wait<=90000){
       s.tries[k]=attempt;again=wait;
     }
     else{s.tries[k]=0;s.cache.set(k,{retry:err?.status!==404,expiry:now+12000});}
   }
   finally{
     if(again)setTimeout(()=>foreground(()=>{
       s.waiting.delete(k);
       if(k===s.tab&&visible(s))open(s);
       else s.tries[k]=0;
     }),again);
     else{s.waiting.delete(k);if(visible(s)&&k===s.tab){paint(s);checkArchive(s,s.cache.get(k));}}
   }
 }
 function build(ctx){
   const {doc,r,header}=ctx;
   if(!header?.features?.focus_tools||!header.api||!r.offer?.revision||!r.player.key||!r.event.id||
      !['cs2','lol','dota'].includes(r.sport)||doc!==header.doc)return '';
   const id=JSON.stringify(identity(r));
   let s=states.get(doc);
   if(!s||s.id!==id||s.member!==header.member){
     const names=r.sport==='dota'?['role']:['matchup','similar','role'];
     s={id,ctx,names,token:++sequence,tab:r.sport==='dota'?'role':'similar',member:header.member,
       waiting:new Set(),tries:Object.create(null),cache:new Map(),count:15,filters:Object.create(null)};
     states.set(doc,s);
   }
   s.ctx=ctx;
   queueMicrotask(()=>{if(visible(s))open(s);});
   return '<section data-rf-panel="'+s.token+'" class="rf-panel" aria-label="Deeper matchup research"></section>';
 }
 // Enter the existing Matchup tool from the Role tab. The active card is
 // checked again on click. The normal Matchup paint owns loading and retries.
 build.hasRole=doc=>{
   const s=states.get(doc), live=s?.ctx.head?.__v3Card;
   return !!(s&&live&&live.doc===doc&&live.member===s.member&&live.features?.focus_tools
     &&s.names.includes('role')&&s.id===JSON.stringify(identity(s.ctx.r)));
 };
 build.selectRole=doc=>{
   if(!build.hasRole(doc))return false;
   states.get(doc).tab='role';
   return true;
 };
 build.cs2Log=cs2Log;
 if(typeof module==='object'&&module.exports)module.exports={identity,same,pathModel,series,peers,role};
 else if(V)V.matchFocus=build;
})(globalThis);
