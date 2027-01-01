/* Line shopping is a comparison of thresholds. No inference of price,
   settlement, salary, stake, or sportsbook independence belongs here. */
(function(w) {
  'use strict';
  const {e,num,pct,short,bookmaker,button,icon,ago,logo,tabs,face,subtitle}=w.PGDeskUI;
  const sideText=side=>side==='over'?'Over':'Under';
  const sorted=g=>g.better.line<g.other.line?[g.better,g.other]:[g.other,g.better];
  const twoKey=g=>JSON.stringify(sorted(g).map(x=>[x.g.id,x.q.book]));
  const card=q=>q&&q.row?.player&&!q.extra&&q.revision&&q.row.state?.kind==='ok';
  const n=val=>e(short(val));
  const multiplier=(q,side)=>side==='over'?q.multiplierOver:q.multiplierUnder;
  const unit=(q,side)=>{
    const x=multiplier(q,side);
    return Number.isFinite(x)&&x!==1?short(x)+(q.book==='sleeper'?'× per pick':'× modifier'):'';
  };
  w.PGDeskDifferences=function(C){
    let snapshot,key,available=[],direction='',trial=null,selection='';
    const reset=()=>{snapshot=null;key=null;available=[];direction=selection='';trial=null;};
    function rows(data,t,exclude,ff,days,onUntil) {
      const omit=JSON.stringify([...exclude].sort());
      if(snapshot!==data||omit!==key){
        // The board object is replaced at every revision or expiry. Scope
        // this cache to this desk and its current set of included apps.
        snapshot=data;key=omit;
        const src=exclude.size?{...data,groups:data.groups.map(g=>({...g,quotes:g.quotes.filter(q=>!exclude.has(q.book))}))}:data;
        available=w.PGDeskGaps.rows(src,t);
      }
      const found=new Map(),words=(ff.query||'').toLowerCase().trim().split(/\s+/);
      for(const diff of available){
        if(!(diff.until>t))continue;
        onUntil(diff.until);
        const g=diff.better.g, a=diff.better.q, b=diff.other.q;
        if(ff.stat&&g.stat!==ff.stat||ff.game&&ff.game!==g.event||ff.period&&ff.period!==g.period||
          ff.side&&ff.side!==diff.side||ff.book&&ff.book!==a.book&&ff.book!==b.book||
          days&&!days.has(g.event)||diff.gap<Number(ff.min||0))continue;
        if(ff.saved&&!ff.saved.has(g.id)&&!ff.saved.has(diff.other.g.id))continue;
        if(Number(ff.window)>0&&g.start-t>Number(ff.window)*1000){onUntil(g.start-Number(ff.window)*1000);continue;}
        const text=[g.name,g.team,g.opponent,g.label,g.game,g.periodLabel,a.label,b.label].join(' ').toLowerCase();
        if(!words.every(k=>text.includes(k)))continue;
        const id=twoKey(diff),seen=Math.min(a.seen,b.seen);
        const prior=found.get(id);
        if(prior){
          if(prior.diff.side!==diff.side)prior.second=diff;
          continue;
        }
        found.set(id,{g,key:'diff:'+id,diff,std:true,score:diff.gap,seen});
      }
      return Array.from(found.values());
    }
    const columns='<div class="pgd-cols pgd-market-grid pgd-dual"><span>Player · Stat</span><span>Lower</span><span>Higher</span><span>Gap</span><span></span></div>';
    function row(item,i,selected,person){
      const {g,diff}=item;
      const numbers=sorted(diff).map(({q,line})=>'<span class="pgd-cell pgd-compare-cell"><b>'+n(line)+'</b><small>'+logo(q.book,q.label)+'<span>'+e(q.label)+'</span></small></span>').join('');
      const body=person(g)+numbers+'<span class="pgd-cell"><b>'+n(diff.gap)+'</b><small>'+(item.second?'Both':sideText(diff.side))+'</small></span>'+icon('go',14);
      const label=sorted(diff).map(x=>x.q.label+' '+short(x.line)).join(' vs ');
      return '<div class="pgd-market-row'+(item===selected?' is-selected':'')+'">'+button('row',body,'Compare '+g.name+' '+subtitle(g)+' · '+label,i,'pgd-market-grid pgd-dual')+'</div>';
    }
    function preview(list){
      if(!list.length)return '';
      return '<section class="pgd-card pgd-proximity pgd-other"><div class="pgd-line"><h3>Different lines on the same player</h3>'+button('line-gaps','See all '+icon('go',12),'Compare app lines','','pgd-text')+'</div>'+
        '<p class="pgd-note">Standard app lines. The gap describes a different number to clear. Payouts vary.</p>'+
        list.slice(0,3).map(({g,diff},i)=>button('gap-preview','<span class="pgd-line"><b>'+e(g.name)+'</b><strong>'+e(subtitle(g))+'</strong></span>'+
          '<span class="pgd-line">'+sorted(diff).map(x=>'<span>'+bookmaker(x.q)+' <b>'+n(x.line)+'</b></span>').join('')+'</span>',
          'Open line difference for '+g.name+' '+subtitle(g),i,'pgd-target')).join('')+'</section>';
    }
    function info(item){
      if(!item?.diff)return null;
      const diff=item.second&&direction===item.second.side?item.second:item.diff;
      const lines=sorted(diff),low=lines[0].line,high=lines[1].line;
      const middle=Math.floor(low)+1;
      const example=middle<high?middle:Number.isInteger(low)?low:high;
      const value=trial!==null&&selection===item.key?trial:example;
      return {diff,lines,low,high,value};
    }
    const classify=(v,line,side)=>v===line?'On line':((v>line)===(side==='over')?'Clears':'Misses');
    function detail(item,pinned,fmtDate){
      if(selection!==item.key){selection=item.key;trial=null;direction='';}
      const {diff,lines,low,high,value}=info(item),g=diff.better.g,t=C.now();
      const pick=diff.side,side=sideText(pick);
      const choice=item.second?tabs('comparison-side',[['over','Over'],['under','Under']],pick,'Test a side'):'<b>'+side+'</b>';
      const hasModifier=lines.some(x=>unit(x.q,pick));
      const heads=lines.map(({q,line,g:lineGroup})=>{
        const past=w.PGDeskUI.sample(lineGroup,q,'l10',t);
        const verdict=classify(value,line,pick),term=unit(q,pick);
        const prob=q.modelUntil>t?(pick==='over'?q.pOver:q.pUnder):null;
        return '<div class="pgd-sample"><div>'+bookmaker(q)+'</div><b>'+side+' '+n(line)+'</b>'+
          '<strong class="'+(verdict==='Clears'?'is-good':verdict==='Misses'?'is-poor':'')+'">'+verdict+'</strong>'+
          (hasModifier?'<small>'+e(term||'Standard line')+'</small>':'')+(Number.isFinite(prob)?'<small>Grader '+pct(prob)+'</small>':'')+
          (past?'<small>Last '+past.n+' · '+past[pick]+'/'+past.n+' hits'+(past.push?' · '+past.push+' tied':'')+'</small>':'')+
          '<small>'+e(ago(t,q.seen))+(q.held||q.side&&q.side!==pick?(window.scoutSize?.on()?'':' · 0U'):'')+'</small></div>';
      }).join('');
      const actions=lines.map(({q,line},i)=>card(q)?button('gap-card',bookmaker(q)+'<span>'+n(line)+' '+icon('go',14)+'</span>','Open '+g.name+' on '+q.label+' at '+short(line),i,'pgd-full pgd-open-app'):'').join('');
      const difference=pick==='over'?Math.floor(high)-Math.floor(low):Math.ceil(high)-Math.ceil(low);
      const what=difference===0?'Both lines need the same whole number to clear.':
        (pick==='over'?'The lower line':'The higher line')+' clears on '+difference+' more whole-number '+(difference===1?'result.':'results.');
      return '<div class="pgd-line"><div class="pgd-focus-id">'+face(g.sport,g,48)+'<div><h2>'+e(g.name)+'</h2><p>'+e(subtitle(g))+'</p></div></div>'+pinned+'</div>'+
        '<p class="pgd-fixture">'+e(g.game)+' · '+e(fmtDate(g.start))+'</p>'+
        '<div class="pgd-line pgd-gap-title"><h3>Test a result</h3>'+choice+'</div>'+
        '<div class="pgd-dial">'+button('try-result','−','Decrease result','-1','pgd-icon',value<=0?'disabled':'')+
          '<div aria-live="polite"><strong>'+n(value)+'</strong><small>'+e(g.label)+' · example</small></div>'+
          button('try-result','+','Increase result','1','pgd-icon',value>=1000000?'disabled':'')+'</div>'+
        '<div class="pgd-gap-cards">'+heads+'</div>'+
        '<p class="pgd-note">'+e(what)+' '+
        (Number.isInteger(low)||Number.isInteger(high)?'If the result lands on a line, check each app’s tie rules. ':'')+
        'Line numbers only. Payouts and rules vary by app.</p>'+
        (actions?'<section class="pgd-ladder"><h3>Open player research</h3>'+actions+'</section>':'');
    }
    function action(k,v,item){
      if(!['gap-card','comparison-side','try-result'].includes(k)||!item?.diff)return false;
      const {diff,lines,value}=info(item);
      if(diff.until<=C.now())return true;
      if(k==='gap-card'){
        const q=lines[Number(v)]?.q;
        if(card(q)&&q.until>C.now())C.showCard(q.id,q.revision);
      }else{
        if(k==='comparison-side')direction=v;
        else trial=Math.min(1000000,Math.max(0,value+Number(v)));
        C.draw();
      }
      return true;
    }
    return {reset,columns,rows,row,preview,detail,action};
  };
})(window);
