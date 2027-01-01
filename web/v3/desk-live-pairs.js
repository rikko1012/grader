/* Compare displayed in-game asks only. The feeds remain independent whenever
   either side of the match, game state or full-game scope is unproved. */
(function(root){
  'use strict';
  const series={nba:'KXNBAGAME',nfl:'KXNFLGAME',cfb:'KXNCAAFGAME',cbb:'KXNCAAMBGAME'};
  const poly='polymarket', kal='kalshi';
  const ms=x=>Number.isSafeInteger(x)&&x>=1e12;
  const key=(...parts)=>JSON.stringify(parts);
  const count=(index,k)=>index.set(k,(index.get(k)||0)+1);
  const open=r=>!!r&&!(r.closed||r.cancelled||r.canceled||r.withdrawn||r.suspended||
    r.delayed||r.stale||r.ended||r.locked||r.final||r.completed||r.result||r.open===false||r.available===false)&&
    (r.status==null||['active','open','live','inprogress','in_progress','halftime'].includes(r.status));
  const officialID=s=>typeof s==='string'&&/^[1-9]\d{0,35}$/.test(s);
  const qualifier=/\b(?:yes|no|vs|at|draw|tie|over|under|total|spread|winner|moneyline|half|quarter|period|set|game|regulation|overtime|extra|ot|first|second|third|fourth|[1-4](?:st|nd|rd|th)|[hq]\d|\d[hq])\b/i;
  function club(label){
    if(typeof label!=='string'||label!==label.trim()||!/\p{L}/u.test(label)||
       !/^[\p{L}\p{N}][\p{L}\p{N}\p{M} .’'&-]{0,79}$/u.test(label)||qualifier.test(label))return null;
    // No fuzzy matching, acronym guesses, mascot removal or token overlap.
    return label.toLowerCase();
  }
  function teams(g){
    if(typeof g?.title!=='string'||g.title.length>168)return null;
    const labels=g.title.split(g.source===poly?' vs. ':' at ').map(club);
    return labels.length===2&&labels[0]&&labels[1]&&labels[0]!==labels[1]?labels:null;
  }

  let east;
  function ticker(sport,id,start){
    if(typeof id!=='string'||!id.startsWith(series[sport]+'-'))return false;
    // Mirror Kalshi's milestone date, including evening games after UTC midnight.
    try{
      if(!east)east=new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',year:'2-digit',month:'short',day:'2-digit'});
      const local=Object.fromEntries(east.formatToParts(start).map(t=>[t.type,t.value]));
      const prefix=series[sport]+'-'+local.year+local.month.toUpperCase()+local.day;
      return id.startsWith(prefix)&&/^[A-Z0-9]{2,30}$/.test(id.slice(prefix.length));
    }catch{return false;}
  }
  function clock(sport,g){
    const collegeHoops=sport==='cbb', t=g.clock;
    if(typeof t!=='string'||typeof g.period!=='string')return null;
    if(['HT','Halftime',collegeHoops?'End H1':'End Q2'].includes(g.period)){
      return t===''||/^0{1,2}:00$/.test(t)?{period:'HT',seconds:0}:null;
    }
    if(!(collegeHoops?/^H[12]$/:/^Q[1-4]$/).test(g.period)||!/^\d{1,2}:[0-5]\d$/.test(t))return null;
    const seconds=Number(t.split(':')[0])*60+Number(t.slice(-2));
    if(seconds>(collegeHoops?1200:sport==='nba'?720:900))return null;
    return {period:g.period,seconds};
  }
  function goodSide(s){
    return open(s)&&Number.isFinite(s.ask)&&Number.isFinite(s.bid)&&s.ask<1&&s.bid>0&&
      s.bid<s.ask&&Number.isFinite(s.size)&&s.size>0;
  }
  function candidate(sport,g,names,now){
    const a=g.source===poly;
    if(!open(g)||g.sport!=null&&g.sport!==sport||!ms(g.start)||g.start>now||
       !ms(g.stamp)||g.stamp<g.start||g.stamp>now||!ms(g.until)||g.until<=now||
       g.until-g.stamp>(a?90000:45000)||!Array.isArray(g.markets)||g.markets.length>100)return null;
    const win=g.markets.filter(m=>m?.kind==='winner');
    if(win.length!==1)return null;
    const m=win[0], state=clock(sport,g);
    if(!state||!open(m)||m.sport!=null&&m.sport!==sport||
       m.period!=null&&m.period!=='full_game'||m.scope!=null&&m.scope!=='moneyline'||
       m.sportsMarketType!=null&&m.sportsMarketType!=='moneyline'||
       m.line!=null||m.set!=null||m.quarter!=null||m.half!=null||m.outcome!=null||
       !ms(m.seen)||m.seen<g.start||m.seen>now||!ms(m.until)||
       m.until<=now||m.until>g.until||m.until-m.seen>(a?25000:12000)||
       !Array.isArray(m.sides)||m.sides.length!==2||!goodSide(m.sides[0])||!goodSide(m.sides[1]))return null;
    if(a){
      if(!officialID(g.id)||!officialID(m.id)||m.scope!=='moneyline'||m.title!==g.title)return null;
    }else if(!ticker(sport,g.id,g.start)||m.id!==g.id||m.title!=='Game winner')return null;
    const score=typeof g.score==='string'&&/^(\d{1,3}) *[-:] *(\d{1,3})$/.exec(g.score);
    if(!score||+score[1]>400||+score[2]>400)return null;
    const [left,right]=m.sides;
    if(left.ask+right.ask<1-1e-8||left.bid+right.bid>1+1e-8)return null;
    const sides=new Map(m.sides.map(side=>[club(side.label),side]));
    if(!names.every(n=>sides.has(n)))return null;
    // The score follows the event title. Price arrays can have a different order.
    const points=new Map(names.map((n,i)=>[n,Number(score[i+1])]));
    return {game:g,market:m,names,sides,points,state};
  }

  function compare(sport,games,now){
    if(typeof sport!=='string'||!Object.hasOwn(series,sport)||!Array.isArray(games)||
       games.length>128||!Number.isFinite(now)||now<1e12||now>=4102444800000)return [];
    const events=new Map(),markets=new Map(),clubs=new Map(),matches=new Map(),out=[];
    for(const g of games){
      if(!g||g.source!==poly&&g.source!==kal)continue;
      if(typeof g.id==='string')count(events,key(g.source,g.id));
      if(Array.isArray(g.markets)&&g.markets.length<=100){
        for(const m of g.markets)if(typeof m?.id==='string')count(markets,key(g.source,m.id));
      }
      const names=teams(g);
      if(!names||!ms(g.start))continue;
      for(const n of names)count(clubs,key(g.source,g.start,n));
      const row=candidate(sport,g,names,now);
      if(!row)continue;
      const k=key(g.start,...[...names].sort());
      if(!matches.has(k))matches.set(k,new Map());
      matches.get(k).set(g.source,row);
    }
    const unique=r=>r&&events.get(key(r.game.source,r.game.id))===1&&
      markets.get(key(r.game.source,r.market.id))===1&&
      r.names.every(n=>clubs.get(key(r.game.source,r.game.start,n))===1);
    for(const pair of matches.values()){
      const a=pair.get(poly),b=pair.get(kal);
      if(!unique(a)||!unique(b)||a.state.period!==b.state.period||
          Math.abs(a.market.seen-b.market.seen)>2000||
          Math.abs(a.state.seconds-b.state.seconds)>3||
          !a.names.every(n=>a.points.get(n)===b.points.get(n)))continue;
      // Scores can stay unchanged during the halftime break. A running
      // clock additionally needs recent score receipts that agree in time.
      const paused=a.state.period==='HT';
      if(Math.abs(a.game.stamp-b.game.stamp)>(paused?30000:4000)||
          [a,b].some(x=>Math.abs(x.market.seen-x.game.stamp)>(paused?45000:12000)))continue;
      // Only compare the same named outcome once both current receipts pass.
      // Keep sub-cent ticks; suppress binary rounding dust on exact ties.
      const sides=a.names.map(n=>{
        const x=a.sides.get(n),y=b.sides.get(n);
        const gapCents=Number((Math.abs(x.ask-y.ask)*100).toFixed(8));
        return {label:x.label,a:x,b:y,gapCents,lower:gapCents===0?null:x.ask<y.ask?poly:kal};
      });
      out.push({a:{game:a.game,market:a.market},b:{game:b.game,market:b.market},sides});
    }
    // Keep the event's team order. Rank games by the larger outcome gap.
    const widest=p=>Math.max(p.sides[0].gapCents,p.sides[1].gapCents);
    return out.sort((a,b)=>widest(b)-widest(a));
  }
  root.PGDeskLivePairs=Object.freeze({compare});
  if(typeof module==='object'&&module.exports)module.exports=root.PGDeskLivePairs;
})(globalThis);
