/* Game context is derived only from the current matched prices and completed results. */
(function (root) {
  'use strict';
  const M=root.ScoutMetrics||(typeof require==='function'?require('./research-metrics.js'):null);
  const modes={
    any:'All situations',map_pool:'Map pool signal',prices:'Priced games',action:'Graded props',off:'No full day off',rest:'Rest edge of 2+ days',
    streak:'Won 3+ straight',wins:'Won 7+ of 10',favorite:'Favorite won 7+ of 10',dog:'Underdog won 7+ of 10',
    move3:'Price move of 3+ pts',move6:'Price move of 6+ pts',pos:'Positive return estimate',two:'Estimate +2% or more',five:'Estimate +5% or more'
  };
  const sorting={start:'Soonest',close:'Closest teams',strong:'Biggest favorite',books:'Most moneylines',total:'Most props',
    graded:'Most graded props',grade:'Highest grade',move:'Largest price move',value:'ESPN estimate vs. price'};
  const clean=(k,s)=>typeof k==='string'&&Object.hasOwn(s,k)?k:Object.keys(s)[0];
  const labels=['F','D','C-','C','C+','B-','B','B+','A-','A','A+'];
  function analyze(pair,info,lines,now,unavailable){
    const tags=[],situations=new Set(['any']);
    const ranked=[];
    for(const r of lines){
      const side=M.pick(r);
      if(!side||unavailable(r)||r.scout.hold||r.scout.letter_held||r.scout.chance_withheld)continue;
      const letter=M.grade(r,side,now), rank=labels.indexOf(letter);
      if(rank<0)continue;
      ranked.push({r,side,letter,rank,p:M.chance(r,side,now)});
    }
    ranked.sort((a,b)=>b.rank-a.rank||b.p-a.p||String(a.r.player.name).localeCompare(String(b.r.player.name)));
    const top=[], players=new Set();
    for(const item of ranked){
      if(players.has(item.r.player.key)||!item.r.player.key)continue;
      top.push(item);players.add(item.r.player.key);
      if(top.length===2)break;
    }
    if(ranked.length)situations.add('action');
    const out={situations,tags,graded:ranked.length,grade:ranked[0]?.rank??null,top};
    if(!pair)return out;
    situations.add('prices');
    for(const x of info.situations||[]){
      if(x?.kind==='map_pool'&&typeof x.label==='string'&&Date.parse(x.expires_at)>now){
        situations.add(x.kind);tags.push(x.label);
      }
    }
    if(Number.isFinite(info.movement)&&info.movement>=.03)situations.add('move3');
    if(Number.isFinite(info.movement)&&info.movement>=.06)situations.add('move6');
    if(Number.isFinite(info.bestValue)&&info.bestValue>0)situations.add('pos');
    if(info.bestValue>=.02)situations.add('two');
    if(info.bestValue>=.05)situations.add('five');
    const form=(info.form||[]).map(f=>{
      if(!Number.isInteger(f?.n)||f.n<1||f.n>10||f.n!==f.margins?.length||!f.margins.every(Number.isFinite))return null;
      const run=f.margins.findIndex(v=>v<=0);
      return {wins:f.margins.filter(v=>v>0).length,n:f.n,streak:run<0?f.n:run,
        rest:Number.isInteger(f.rest_days)&&f.rest_days>=0?f.rest_days:null};
    });
    if(form[0]?.rest!=null&&form[1]?.rest!=null){
      const diff=form[0].rest-form[1].rest;
      if(Math.abs(diff)>=2){
        situations.add('rest');
        tags.push(pair.teams[diff>0?0:1]+' · '+Math.abs(diff)+' more days off');
      }
    }
    for(let i=0;i<2;i++){
      const r=form[i];if(!r)continue;
      const name=pair.teams[i];
      if(r.rest===0){situations.add('off');tags.push(name+' · no full day off');}
      if(r.streak>=3){situations.add('streak');tags.push(name+' · won '+r.streak+' straight');}
      if(r.n===10&&r.wins>=7){
        const fav=M.favorite(pair,i);
        if(fav!==null)situations.add(fav?'favorite':'dog');
        situations.add('wins');tags.push(name+' · '+r.wins+' of 10 wins');
      }
    }
    return out;
  }
  const kit={analyze,modes,sorting,situation:k=>clean(k,modes),sort:k=>clean(k,sorting)};
  if(typeof module==='object'&&module.exports)module.exports=kit;else root.ScoutGames=kit;
})(globalThis);
