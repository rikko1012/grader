/* Read-only calculations shared by the board and player sheet. Only use identities and prices in the current response. */
(function (root) {
  'use strict';
  const number=Number.isFinite, prob=p=>number(p)&&p>=0&&p<=1;
  const sides=['over','under'], ranges=['l5','l10','l15','l20','h2h','season','team','book','be','model'];
  const fold=s=>String(s??'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').trim().toLowerCase().replace(/\s+/g,' ');
  const lineKey=r=>JSON.stringify([r.sport,r.event.id,r.player.key,r.market.stat,r.market.period]);
  const active=(r,side)=>sides.includes(side)&&r.offer?.[side]?.offered===true;
  const pick=r=>active(r,r.scout?.side)&&r.scout?.offer_fact?.actionable!==false?r.scout.side:null;
  const proof=root.ScoutEvidence || (typeof require==='function'?require('./research-prices.js'):null);
  const chance=(r,side,now)=>proof?.chance(r,side,now)??null;
  const book=(r,side,mx,now)=>proof?.book(r,side,mx,now)??null;
  const entry=(r,side,now)=>proof?.entry(r,side,now)??null;
  function grade(r,side,now){
    return chance(r,side,now)!=null&&side===pick(r)&&/^(?:A|B|C|D|F)[+-]?$/.test(r.scout.grade||'')?r.scout.grade:null;
  }
  function kind(r){
    const m=r.market||{}, k=fold(m.line_type), p=r.offer||{};
    if(['kalshi','polymarket','polymarket_us'].includes(fold(p.platform))||sides.some(s=>number(p[s]?.ask)))return 'exchange';
    if(/goblin|^gob$/.test(k))return 'goblin';
    if(/demon|^dem$/.test(k))return 'demon';
    if(/fixed/.test(k))return 'fixed';
    if(/alternate|^alt$/.test(k))return 'alternate';
    if(k==='standard'&&p.over?.offered===true&&p.under?.offered===true){
      if(p.platform==='underdog'&&sides.some(s=>number(p[s]?.payout)&&Math.abs(p[s].payout-1)>1e-6))return 'adjusted';
      return 'standard';
    }
    if(p.over?.offered!==true||p.under?.offered!==true)return 'single';
    return 'other';
  }
  // An app can label every rung "standard". When it quotes more than one
  // two-sided standard for the same prop, none is an unambiguous primary.
  function lineTypes(rows){
    const cache=new WeakMap(),sets=new Map(),byRow=new WeakMap();
    for(const r of rows){
      const tag=kind(r);cache.set(r,tag);
      if(tag!=='standard'||!number(r.offer.line))continue;
      const key=JSON.stringify([lineKey(r),r.offer.platform]);
      const first=sets.get(key);
      if(!first)sets.set(key,{line:r.offer.line,multiple:false});
      else if(first.line!==r.offer.line)first.multiple=true;
      byRow.set(r,sets.get(key));
    }
    return r=>byRow.get(r)?.multiple?'ladder':cache.get(r)||kind(r);
  }
  function probability(v,k){
    if(!number(v))return null;
    if(k==='american')return v<=-100?-v/(100-v):v>=100?100/(v+100):null;
    if(k==='decimal')return v>1?1/v:null;
    return k==='chance'&&v>0&&v<1?v:null;
  }
  function price(o,now){
    if(!o||!Array.isArray(o.teams)||o.teams.length!==2||!o.teams.every(t=>fold(t))||fold(o.teams[0])===fold(o.teams[1])||
       o.prices?.length!==2||!number(now)||!(Date.parse(o.seen_at)<=now+5000)||!(Date.parse(o.expires_at)>now))return null;
    const quotes=o.draw==null?[...o.prices]:[...o.prices,o.draw], ps=quotes.map(v=>probability(v,o.kind));
    if(ps.some(p=>!prob(p)))return null;
    const sum=ps.reduce((a,b)=>a+b,0);
    if(!(sum>0))return null;
    return {source:o.source,teams:o.teams,quotes,kind:o.kind,at:o.seen_at,until:o.expires_at,ps:ps.map(p=>p/sum)};
  }
  function win(r,p){
    if(!p)return null;
    const alias=[r.player.team,r.player.team_abbr,...(Array.isArray(r.player.aka)?r.player.aka:[])].map(fold).filter(Boolean);
    const a=p.teams.map(t=>alias.includes(fold(t)));
    if(a[0]===a[1])return null;
    return p.ps[a[0]?0:1];
  }
  function favorite(p,i){
    if(!p||![0,1].includes(i)||Math.abs(p.ps[0]-p.ps[1])<1e-7)return null;
    return p.ps[i]>p.ps[1-i];
  }
  function result(t,side){
    return sides.includes(side)&&Number.isInteger(t?.n)&&t.n>0&&Number.isInteger(t[side])&&t[side]>=0&&t[side]<=t.n?t[side]/t.n:null;
  }
  function day(at){
    const d=new Date(at);
    return number(d.getTime())?[d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-'):'';
  }
  function onDay(s,which,now){
    if(!which)return true;
    const d=new Date(now), t=new Date(s);
    if(!number(t.getTime()))return false;
    if(which==='today')return day(d)===day(t);
    if(which==='next'){d.setDate(d.getDate()+1);return day(d)===day(t);}
    if(which==='weekend'){
      d.setDate(d.getDate()+(d.getDay()===0?-1:6-d.getDay()));
      if(day(d)===day(t))return true;
      d.setDate(d.getDate()+1);return day(d)===day(t);
    }
    return which===day(t);
  }
  const sortKeys=['avg','diff','pct','streak','team','book','l15','residual','versus'];
  const strings=(a,n=24)=>Array.isArray(a)?[...new Set(a.filter(v=>typeof v==='string'&&v.length>0&&v.length<=160&&!/[\x00-\x1f]/.test(v)))].slice(0,n):[];
  // Normalize display variants of an identical map scope, never the stat or line.
  const periodKey=value=>String(value||'').toLowerCase().replace(/[^a-z0-9]/g,'');
  const familyName=label=>String(label||'').replace(/^(?:[1-4][hqp]|(?:1st|2nd|3rd|4th|first|second|third|fourth) (?:half|quarter|period)|full (?:game|match)|maps? \d(?:[-+]\d)?)\s+/i,'')||label;
  // Separate stat keys can share one title, e.g. Dota Kills for Maps 1-2 and Map 3.
  // Only annotate actual collisions. Never rewrite a market key or combine providers.
  function labelScopes(families){
    const byName=new Map();
    for(const x of families.values()){
      if(x.mixed||x.periods&&x.periods.size!==1)continue;
      const scope=x.periods?x.periods.values().next().value:x;
      if(!scope.period)continue;
      const key=x.sport+'|'+!!x.pair+'|'+String(x.name).toLowerCase();
      if(!byName.has(key))byName.set(key,[]);
      byName.get(key).push({x,id:periodKey(scope.period),label:scope.period_label||scope.period});
    }
    for(const group of byName.values())if(group.some(y=>y.id!==group[0].id)){
      for(const {x,label} of group){
        x.name+=' · '+label;
        if(x.short)x.short+=' · '+label;
      }
    }
  }
  function clean(x){
    const f={};
    if(!x||typeof x!=='object'||Array.isArray(x))return f;
    for(const k of ranges){
      const v=x[k];
      if(Array.isArray(v)&&v.length===2&&v.every(z=>number(z)&&z>=0&&z<=100)&&v[0]<=v[1]&&(v[0]>0||v[1]<100))f[k]=v.slice();
    }
    if(['favorite','dog'].includes(x.match))f.match=x.match;
    if(['today','next','weekend'].includes(x.date)||(typeof x.date==='string'&&/^\d{4}-\d\d-\d\d$/.test(x.date)))f.date=x.date;
    if(['standard','single','goblin','demon','adjusted','fixed','other','exchange','alternate','ladder'].includes(x.type))f.type=x.type;
    if(['include','primary','alternate'].includes(x.alts))f.alts=x.alts;
    for(const k of ['games','teams','tiers','apps']){
      const a=strings(x[k]);if(a.length)f[k]=a;
    }
    if(typeof x.rival==='string'&&fold(x.rival)&&strings([x.rival]).length&&f.games){
      const periods=strings(x.periods,32);if(periods.length){
        f.rival=x.rival;f.periods=periods;
        if(strings([x.role]).length)f.role=x.role;
      }
    }
    const p=x.marketPeriod;
    if(p&&strings([p.stat]).length&&strings([p.label]).length&&strings([p.period]).length&&p.period===periodKey(p.period))
      f.marketPeriod={stat:p.stat,period:p.period,label:p.label};
    if(x.above===true)f.above=true;
    if(x.agree===true)f.agree=true;
    if(sortKeys.includes(x.order)){f.order=x.order;if(x.asc===true)f.asc=true;}
    return f;
  }
  function metrics(r,ctx){
    const t=ctx.tally(r)||{}, line=r.offer.line, side=pick(r), p=ctx.team(r), team=win(r,p);
    const live=!ctx.unavailable?.(r), now=ctx.now?.(), be=live?(entry(r,side,now)?.be??null):null;
    const m=ctx.trend(r)||{}, avg=number(m.avg10)?m.avg10:null;
    const diff=avg!=null&&number(line)?avg-line:null;
    const out={avg,diff,pct:diff!=null&&line>0?100*diff/line:null,streak:m.run||null,runSide:m.run_side,
      model:live?chance(r,side,now):null,be,team,book:live?book(r,side,ctx.market(r),now):null,fav:team==null?null:favorite(p,p.ps[0]===team?0:1),side};
    for(const k of ranges.slice(0,6))out[k]=result(k==='l15'?m.l15:t[k],side);
    out.residual=out.book!=null&&out.model!=null?100*(out.model-out.book):null;
    const a=t.l10, push=a?.push??(Number.isInteger(a?.over)&&Number.isInteger(a?.under)?a.n-a.over-a.under:null);
    const decided=Number.isInteger(push)&&push>=0&&a?.n>push?a.n-push:0;
    out.decided=decided;
    out.versus=out.l10!=null&&be!=null&&decided>0&&a[side]<=decided?100*(a[side]/decided-be):null;
    return out;
  }
  function matches(r,f,get,now,classify=kind){
    if(f.marketPeriod&&(f.marketPeriod.stat!==r.sport+'|'+r.market.stat||
       f.marketPeriod.period!==periodKey(r.market.period)))return false;
    if(f.apps&&!f.apps.includes(r.offer.platform))return false;
    if(f.type&&classify(r)!==f.type)return false;
    if(f.alts&&f.alts!=='include'&&((f.alts==='primary')!==(classify(r)==='standard')))return false;
    if(f.games&&!f.games.includes(r.sport+'|'+r.event.id))return false;
    if(f.teams&&!f.teams.includes(r.sport+'|'+r.player.team))return false;
    if(f.rival&&(fold(r.player.opponent)!==fold(f.rival)||!f.periods?.includes(r.market.period)||
      (f.role&&fold(r.player.role)!==fold(f.role))))return false;
    if(f.tiers&&!f.tiers.includes(String(r.event.tier??'')))return false;
    if(f.date&&!onDay(r.event.start_utc,f.date,now))return false;
    if(f.match&&(get(r).fav==null||get(r).fav!==(f.match==='favorite')))return false;
    if(f.above&&!(get(r).versus>0))return false;
    if(f.agree){const v=get(r);if(v.be==null||!(v.model>v.be&&v.book>v.be))return false;}
    for(const k of ranges)if(f[k]){
      const v=get(r)[k];
      if(v==null||100*v+1e-7<f[k][0]||100*v-1e-7>f[k][1])return false;
    }
    return true;
  }
  function order(a,b,asc=false){return a==null?b==null?0:1:b==null?-1:(asc?1:-1)*(a-b);}
  // The same 30-minute outer limit as gradecore.market_tools. Live sources
  // can withdraw a quote sooner; callers also enforce current board state.
  function quoteUntil(r,now){
    const o=r?.offer,t=r?.event;
    if(!o?.platform||!o.offer_id||!o.revision||!number(o.line)||!number(now)||!t?.id||
       !r?.player?.key||!r?.market?.stat||!r.market.period||r.inventory_only||r.extra?.reference_only||
       !['over','under'].some(side=>active(r,side))||!['ready','fresh','live','ok'].includes(r.state?.kind)||
       ['started','locked','final','postponed','canceled','cancelled'].includes(t.status))return null;
    const seen=Math.floor(Date.parse(o.seen_at)/1000)*1000;
    const until=Math.min(seen+(o.platform==='dabble'?900000:1800000),Date.parse(t.start_utc),
       Date.parse(t.lock_utc||t.start_utc),o.expires_at==null?Infinity:Date.parse(o.expires_at));
    return seen<=now&&now<until?until:null;
  }
  function consistent(rows){
    const unique=new Set(),teams=new Set(),opps=new Set(),players=new Set();
    for(const q of rows){
      const id=q.player.id;
      if(id!=null&&id!=='')players.add(String(id));
      if(q.player.team)teams.add(fold(q.player.team));
      if(q.player.opponent)opps.add(fold(q.player.opponent));
      unique.add(Date.parse(q.event.start_utc));
    }
    return rows.length>0&&unique.size===1&&players.size<=1&&teams.size<=1&&opps.size<=1;
  }
  const payoutGap=(r,side,now)=>{
    const price=entry(r,side,now);
    if(!price)return null;
    const p=chance(r,side,now);
    if(p==null)return null;
    if(r.payout&&['nba','nfl'].includes(r.sport)){
      const approved=root?.ScoutConsensus?.payout(r,side,now);
      if(!approved||approved.be==null||!number(approved.gap)||Math.abs(price.be-approved.be)>.0001)return null;
      return approved.gap;
    }
    return p-price.be;
  };
  function gaps(rows,now,preference=()=>0){
    const groups=new Map();
    for(const r of rows){
      if(!quoteUntil(r,now))continue;
      const k=lineKey(r);
      if(!groups.has(k))groups.set(k,[]);
      groups.get(k).push(r);
    }
    const out=[];
    for(const group of groups.values()){
      // Reject ambiguous name keys and compare only actual opposite, offered sides on different apps.
      if(group.length<2||!consistent(group))continue;
      const best=new Map();
      for(const r of group)if(active(r,'under')){
        const b=best.get(r.offer.platform);if(!b||r.offer.line>b.offer.line)best.set(r.offer.platform,r);
      }
      const highs=[...best.values()].sort((a,b)=>b.offer.line-a.offer.line||
        preference(a.offer.platform)-preference(b.offer.platform));
      let pair;
      for(const lo of group)if(active(lo,'over')){
        const hi=highs[0]?.offer.platform!==lo.offer.platform?highs[0]:highs[1];
        if(!hi)continue;
        const d=hi.offer.line-lo.offer.line;
        if(d>0&&(!pair||pair.diff<d||(pair.diff===d&&
          preference(lo.offer.platform)+preference(hi.offer.platform)<preference(pair.lo.offer.platform)+preference(pair.hi.offer.platform)))){
          const bestOf=xs=>xs.some(number)?Math.max(...xs.filter(number)):null;
          pair={lo,hi,diff:d,pct:lo.offer.line>0?100*d/lo.offer.line:null,
            ev:bestOf([entry(lo,'over',now)?.ev,entry(hi,'under',now)?.ev]),
            edge:bestOf([payoutGap(lo,'over',now),payoutGap(hi,'under',now)]),
            chance:bestOf([chance(lo,'over',now),chance(hi,'under',now)]),
            lock:Math.min(Date.parse(lo.event.start_utc),Date.parse(hi.event.start_utc)),count:group.length};
        }
      }
      if(pair)out.push(pair);
    }
    return out;
  }
  function replay(series,first,second,side){
    if(!sides.includes(side)||!number(first)||!number(second)||!Array.isArray(series))return null;
    const outcome=(x,line)=>x===line?'push':(x>line)===(side==='over')?'hit':'miss';
    const total={n:0,a:{hit:0,push:0,miss:0},b:{hit:0,push:0,miss:0},changed:[]};
    for(const row of series){
      if(!number(row?.value)||row.void||row.dnp||row.forfeit)continue;
      const a=outcome(row.value,first), b=outcome(row.value,second);
      total.n++;total.a[a]++;total.b[b]++;
      if(a!==b)total.changed.push({row,a,b});
    }
    return total.n?total:null;
  }
  const kit={periodKey,familyName,labelScopes,replay,quoteUntil,consistent,payoutGap,active,pick,chance,grade,kind,lineTypes,entry,book,price,win,favorite,day,strings,ranges,sortKeys,clean,metrics,matches,order,gaps,lineKey,fold};
  if(typeof module==='object'&&module.exports)module.exports=kit;
  else root.ScoutMetrics=kit;
})(globalThis);
