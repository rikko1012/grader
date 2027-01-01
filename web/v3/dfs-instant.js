/* Position-balanced projection research, independent of contest salaries.
 * No entries, cash values or eligible provider positions are inferred here.
 * A confirmed contest uses dfs-rules / dfs-solver instead. */
(function(root){
  'use strict';
  const roles={
    nba:['G','G','F','F','C','G','F','UTIL'],
    cbb:['G','G','G','F','F','F','UTIL','UTIL'],
    nfl:['QB','RB','RB','WR','WR','WR','TE','FLEX'],
    cfb:['QB','RB','RB','WR','WR','WR','FLEX','SFLX'],
    nhl:['C','C','W','W','W','D','D','SKT']
  };
  const match={
    nba:{G:['G','PG','SG'],F:['F','SF','PF'],C:['C'],UTIL:['G','PG','SG','F','SF','PF','C']},
    cbb:{G:['G','PG','SG'],F:['F','SF','PF'],UTIL:['G','PG','SG','F','SF','PF','C']},
    nfl:{QB:['QB'],RB:['RB'],WR:['WR'],TE:['TE'],FLEX:['RB','WR','TE']},
    cfb:{QB:['QB'],RB:['RB'],WR:['WR'],FLEX:['RB','WR'],SFLX:['QB','RB','WR']},
    nhl:{C:['C'],W:['LW','RW','W'],D:['D'],SKT:['C','LW','RW','W','F','D']}
  };
  const cmp=(a,b)=>b.points-a.points||a.start-b.start||String(a.id).localeCompare(String(b.id),'en');
  const id=v=>typeof v==='string'&&v.trim()!==''&&v.length<=512;
  const alias=v=>v.toLowerCase().normalize('NFKD').replace(/[\u0300-\u036f.\s'-]/g,'');
  const bitCount=n=>{let c=0;while(n){n&=n-1;c++;}return c;};
  function build(players,sport,site,now,leadersOnly=false){
    const empty={kind:'empty',rows:[],games:0,total:0};
    if(!Array.isArray(players)||!Number.isFinite(now)||!Object.hasOwn(roles,sport)||
       !['draftkings','fanduel'].includes(site))return empty;
    const slots=roles[sport],count=slots.length;
    const seen=new Set(),unique=[];
    for(const p of players.filter(p=>p&&id(p.id)&&id(p.pid)&&id(p.game)&&id(p.name)&&id(p.team)&&
        (!p.sport||p.sport===sport)&&(!p.site||p.site===site)&&p.basis==='projection'&&
        !!p.score?.coverage?.core&&!p.out&&!p.unavailable&&!p.ambiguous&&Number.isFinite(p.points)&&
        Number.isFinite(p.start)&&p.start>now&&Array.isArray(p.positions)&&p.positions.every(id)&&
        (!p.score.parts||p.score.parts.every(part=>part&&
          (part.until===undefined||Number.isFinite(part.until)&&part.until>now)))).sort(cmp)){
      const keys=['id:'+p.id,'pid:'+p.pid,'team:'+alias(p.team)+'|'+alias(p.name)];
      if(keys.some(k=>seen.has(k)))continue;
      keys.forEach(k=>seen.add(k));
      unique.push(p);
    }
    if(!unique.length)return empty;
    const gameCount=new Set(unique.map(p=>p.game)).size;
    // Classic slots require multiple events. A short slate gets a truthful
    // ranked view and never borrows averages or a partial score to fill a gap.
    let selected=null;
    if(!leadersOnly&&gameCount>=2&&unique.length>=count){
      // Keep only the best N players with identical slot eligibility. No
      // assignment can use more. Descending masks use each player at most once.
      const all=(1<<count)-1;
      const eligibility=p=>slots.reduce((m,s,i)=>p.positions.some(x=>match[sport][s].includes(x))?m|(1<<i):m,0);
      function rank(candidates){
        const pools=new Map(),best=Array(all+1);
        best[0]={total:0,picks:[]};
        for(const p of candidates){
          const ok=eligibility(p);
          if(!ok||(pools.get(ok)||0)>=bitCount(ok))continue;
          pools.set(ok,(pools.get(ok)||0)+1);
          for(let mask=all-1;mask>=0;mask--){
            const prior=best[mask];
            if(!prior)continue;
            let open=ok&~mask;
            while(open){
              const bit=open&-open,to=mask|bit;
              const total=prior.total+p.points;
              if(!best[to]||total>best[to].total+1e-8){
                const picks=prior.picks.slice();
                picks[31-Math.clz32(bit)]=p;
                best[to]={total,picks};
              }
              open^=bit;
            }
          }
        }
        return best;
      }
      selected=rank(unique)[all]?.picks;
      if(selected&&selected.every(p=>p.game===selected[0].game)){
        // An optimal one-game roster can be repaired by one substitution.
        // Each reassignment path from it to a legal roster can only lose
        // points. Keep the best path introducing a player from another game.
        // Refit all seven remaining slots and consider even the players below
        // the original role cutoff. Never force an unavailable or partial row.
        const same=selected[0].game,base=rank(selected);
        let bestTotal=-Infinity;
        selected=null;
        for(const p of unique){
          if(p.game===same)continue;
          let open=eligibility(p);
          while(open){
            const bit=open&-open,rest=base[all^bit];
            const total=rest.total+p.points;
            if(total>bestTotal+1e-8){
              bestTotal=total;
              selected=rest.picks.slice();
              selected[31-Math.clz32(bit)]=p;
            }
            open^=bit;
          }
        }
      }
    }
    const rows=(selected||unique.slice(0,5)).map((p,i)=>({id:p.id,slot:selected?slots[i]:(p.positions.join('/')||String(i+1))}));
    return {kind:selected?'lineup':'leaders',rows,games:new Set((selected||unique.slice(0,5)).map(p=>p.game)).size,
      total:selected?Math.round(selected.reduce((n,p)=>n+p.points,0)*100)/100:null};
  }
  // Count distinct seats, not independent slot totals. One guard can
  // cover G or UTIL or CPT, but cannot make three open seats solvable.
  // Reassign a flexible athlete when a later slot has fewer options.
  function vacancies(pool,slots){
    const occupied=new Map();
    function place(slot,seen){
      for(const p of pool){
        if(!p.id||seen.has(p.id)||(slot.positions.length&&!p.positions.some(pos=>slot.positions.includes(pos))))continue;
        seen.add(p.id);
        const previous=occupied.get(p.id);
        if(!previous||place(previous,seen)){
          occupied.set(p.id,slot);
          return true;
        }
      }
      return false;
    }
    for(const slot of slots)place(slot,new Set());
    return slots.length-occupied.size;
  }
  const api=Object.freeze({build,vacancies});
  if(typeof module!=='undefined'&&module.exports)module.exports=api;
  else root.PGDfsInstant=api;
})(globalThis);
