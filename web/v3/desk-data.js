/* The desk projects an already entitled board. No background sportsbook reads.
 * The identity of both the athlete and the market survives every comparison. */
(function(root){
  'use strict';
  const finite=Number.isFinite, ok=v=>typeof v==='string'&&v.trim()!=='', one=p=>finite(p)&&p>=0&&p<=1;
  const app=new Set(['prizepicks','underdog','sleeper','draftkings_pick6','pick6','dabble','parlayplay','betr','betr_picks','underdogfantasy','fliff_pickem']);
  const appFamily=book=>({underdogfantasy:'underdog',pick6:'draftkings_pick6',betr_picks:'betr'})[book]||book;
  const exchanges=new Set(['polymarket','novig','kalshi','kalshi_props','prophetx']);
  const pending=new Set(['scheduled','pregame','pre','not_started','upcoming','unstarted','fixture']);
  const id=parts=>JSON.stringify(parts);
  const pick=(...xs)=>xs.find(ok)||'';
  const parse=v=>finite(v)?(v>=1e12?v:v*1000):ok(v)&&/(?:Z|[+-]\d\d:\d\d)$/i.test(v)?Date.parse(v):NaN;
  const deadline=(...xs)=>Math.min(...xs.filter(v=>v!=null).map(parse));
  const trimBook=s=>String(s||'').split(':').pop().trim().toLowerCase();
  const alphabet=(a,b)=>a<b?-1:a>b?1:0;
  const usable=v=>!!v&&typeof v==='object'&&v.offered===true&&!(v.suspended||v.stale||v.closed||v.withdrawn||v.locked||v.cancelled||v.canceled) &&
    v.open!==false&&v.open!==0&&v.available!==false&&(v.status==null||/^(active|open|available|ok|scheduled)$/i.test(String(v.status)));
  const sideExpiry=v=>v&&(v.lock_utc!=null||v.expires_at!=null)?deadline(v.lock_utc,v.expires_at):Infinity;
  function price(v,kind,now){
    if(!usable(v)||!(now<sideExpiry(v)))return null;
    if(kind==='exchange')return one(v.ask)&&v.ask>0&&v.ask<1?v.ask:null;
    if(kind==='pickem')return v.payout==null||finite(v.payout)&&v.payout>0?true:null;
    return finite(v.price)&&v.price>1?v.price:null;
  }
  const payment=v=>usable(v)&&finite(v.payout)&&v.payout>0?v.payout:null;
  // Splash supplies app-implied probabilities, never tradeable prices.
  // Keep them off pOver/pUnder, payout and all projection fields.
  function splashSide(r,side,now){
    const o=r?.offer,v=o?.[side];
    if(o?.price_kind!=='chance'||!usable(v)||!(now<sideExpiry(v))||
       v.payout!=null||v.ask!=null||!finite(v.price)||v.price<=0||v.price>=1)return null;
    return v.price;
  }
  function splashProof(r,g){
    const {offer:o,event:e,player:p,market:m,sport:s}=r;
    const real=x=>ok(x)&&!/^(?:none|unknown|null|na|n\/a|tbd|tba|unk|0|-)$/i.test(x.trim());
    const club=pick(p.team_abbr,p.team),opp=p.opponent;
    return r.comparison_only===true&&e.id_kind==='canonical'&&real(e.id)&&
      o.revision_kind==='exact'&&real(o.revision)&&real(o.offer_id)&&o.source_period===m.period&&
      finite(parse(o.expires_at))&&real(p.id)&&real(p.key)&&real(p.name)&&(!p.id_kind||p.id_kind==='canonical')&&
      real(club)&&real(opp)&&team(s,club)!==team(s,opp)&&p.id===g.pid&&p.name===g.name&&
      team(s,g.team)===team(s,club)&&team(s,g.opponent)===team(s,opp)&&
      Array.isArray(e.teams)&&e.teams.length===2&&e.teams.every(real)&&
      [club,opp].every(t=>e.teams.some(u=>team(s,t)===team(s,u)));
  }
  // Same probability basis as the research card. A push is reported
  // separately even by adapters that already condition on decided games.
  const decided=new Set(['soccer','tennis','dota','wnba','cbb','cfb','mlb','nhl','valorant','cod']);
  function chance(r) {
    const s=r.scout||{},a=s.p_over,b=s.p_under,line=r.offer.line;
    const shown=s.shown?.basis==='excl_push'?s.shown:null;
    const p=s.p_push??shown?.p_push??(Number.isInteger(line)?null:0);
    if(s.chance_withheld||!one(p)||p>=1)return {};
    if(s.p_side!=null&&['over','under'].includes(s.side)&&
        (!one(s.p_side)||!one(s['p_'+s.side])||Math.abs(s.p_side-s['p_'+s.side])>.0002))return {};
    const only=a==null||b==null;
    const scale=decided.has(r.sport)?1:1-p;
    if(only){
      // CS2 publishes the selected side alone. Other sports can also
      // publish an explicitly one-way quote. Do not complete the pair.
      const cs=r.sport==='cs2',other=s.side==='over'?'under':'over';
      if(!['over','under'].includes(s.side)||!one(s.p_side)||!one(s.p_side/scale)||
         r.offer[s.side]?.offered!==true||(!cs&&r.offer[other]?.offered!==false))return {};
      if(s.p_push==null&&shown?.p_push==null&&
         (!Number.isInteger(line*2)||!(cs?['kills','hs','headshots']:['points','threes','rebounds','assists','steals','blocks','turnovers']).includes(r.market.stat)))return {};
    }else if(!one(a)||!one(b)||a+b<=0||Math.abs(a+b-scale)>.0002)return {};
    const out={push:p};
    for(const [side,value,key] of [['over',a,'pOver'],['under',b,'pUnder']]){
      if(value==null)continue;
      const chance=value/scale;
      if(!one(chance))return {};
      if(shown&&!decided.has(r.sport)){
        const printed=side===s.side?shown.p_side??shown['p_'+side]:shown['p_'+side];
        if(!one(printed)||!one(shown.p_push)||Math.abs(shown.p_push-p)>.0002||Math.abs(printed-chance)>.0002)return {};
      }
      out[key]=chance;
    }
    if(only)out.modelSideOnly=s.side;
    return out;
  }
  const statusOf=v=>String(v??'').trim().toLowerCase();
  function active(r) {
    const e=r.event,o=r.offer,state=statusOf(r.state?.kind);
    return pending.has(statusOf(e.status))&&!(e.cancelled||e.canceled||e.started||e.live||e.locked||e.closed||e.suspended||o.locked||o.suspended||o.closed||o.withdrawn||o.cancelled||o.canceled||r.suspended||r.withdrawn||r.closed||r.locked||r.cancelled)&&
      !(o.open===false||o.open===0||o.available===false||r.open===false||r.open===0||r.available===false)&&
      (state==='ok'||(!state&&r.comparison_only===true))&&
      (o.status==null||/^(active|open|available|ok|scheduled)$/.test(statusOf(o.status)));
  }
  function displayHold(r,s,now){
    const stake=s.stake_until==null?Infinity:parse(s.stake_until);
    return !!(r.research_only||r.inventory_only||r.view_only||r.comparison_only||r.slip_ok===false||
      s.hold||s.no_stake||s.source_hold||s.price_edge===false||s.push_basis===true||s.pe===false||s.pb===true||
      s.units_model===0||!finite(s.units)||s.units<=0||!(now<stake)||!['over','under'].includes(statusOf(s.side)));
  }
  // A complete request for one game replaces that book's whole membership,
  // including a zero-row withdrawal. Never assemble opposite sides from
  // different provider observations. Only use the matching local event id.
  const primary=['fanduel','betrivers','hardrockbet','bovada'];
  function applyReceipts(groups,cfg){
    const patch=cfg.receipts;
    if(!patch||!['nba','nfl'].includes(cfg.sport))return;
    if(patch.pending||patch.v!==1||cfg.sport!==patch.sport||!Array.isArray(patch.groups)){
      for(const g of groups.values())for(const book of primary){
        const q=g.offers.get(book);
        if(q&&['full_game','regulation'].includes(g.period))q.unconfirmed=true;
      }
      return;
    }
    const byEvent=new Map();
    for(const batch of patch.groups){
      if(!primary.includes(batch.book)||!ok(batch.event)||!finite(batch.seen)||!Array.isArray(batch.rows))continue;
      const index=byEvent.get(batch.event)||new Map();
      byEvent.set(batch.event,index);
      const prior=index.get(batch.book);
      if(prior&&prior.at>batch.seen)continue;
      const fresh=new Map();
      index.set(batch.book,{at:batch.seen,label:batch.label,prices:fresh});
      if(prior?.at===batch.seen||batch.seen>cfg.now||batch.seen+cfg.maxAgeMs<=cfg.now)continue;
      for(const r of batch.rows){
        if(!Array.isArray(r)||r.length!==10)continue;
        const [pid,player,stat,period,line,over,under,variant,start,lock]=r;
        const row=groups.get(id([cfg.sport,batch.event,start,player,stat,period,line]));
        if(!row||!ok(pid)||row.pid!==pid||!finite(lock)||lock<=cfg.now||!['full_game','regulation'].includes(period))continue;
        const same=fresh.has(row);
        if(same||(!finite(over)&&!finite(under))||[over,under].some(v=>v!=null&&(!finite(v)||v<=1)))fresh.set(row,null);
        else fresh.set(row,{over,under,variant:variant==='main'?'standard':'alternate',lock});
      }
    }
    // A newer board read of the same book and game can move a line, or
    // remove another player entirely. Match workspace_live_prices.freshen:
    // do not restore any sibling from that older complete observation.
    for(const g of groups.values()){
      if(!['full_game','regulation'].includes(g.period))continue;
      const quotes=byEvent.get(g.event);if(!quotes)continue;
      for(const [book,batch] of quotes){
        const stamp=g.offers.get(book)?.seen;
        if(finite(stamp)&&stamp>batch.at)batch.superseded=true;
      }
    }
    for(const g of groups.values()){
      if(!['full_game','regulation'].includes(g.period))continue;
      const quotes=byEvent.get(g.event);if(!quotes)continue;
      for(const [book,batch] of quotes){
        const prev=g.offers.get(book),seen=batch.at;
        if(prev?.seen>seen)continue;
        const value=!batch.superseded&&batch.prices.get(g);
        const same=prev?.open&&value&&prev.over===value.over&&prev.under===value.under&&prev.variant===value.variant;
        if(!value||prev?.seen===seen&&!same){g.offers.delete(book);continue;}
        // A new board price cannot reopen a closed game or extend a board lock.
        const until=Math.min(value.lock,g.lock,g.locks?.get(book)??Infinity,seen+cfg.maxAgeMs,prev?.seen===seen?prev.until:Infinity);
        if(!(until>cfg.now)){g.offers.delete(book);continue;}
        if(same&&prev.modelUntil>cfg.now){
          // The independent read renews only the price. Its existing
          // forecast remains bound to the original proof and expiry.
          prev.until=until;prev.seen=seen;prev.refreshed=true;
          prev.modelUntil=Math.min(prev.modelUntil,until);
          continue;
        }
        const key=id([book,g.id]);
        g.offers.set(book,{book,label:batch.label||book,kind:'book',open:true,seen,until,id:key,refreshed:true,
          revision:id([seen,value.over,value.under,value.variant]),extra:true,held:true,
          over:value.over,under:value.under,variant:value.variant});
      }
    }
  }
  function build(board,cfg){
    const {sport,now}=cfg;
    const rows=board?.recs?.values?.()||board?.records||[], groups=new Map(), feeds=board?.feeds||{};
    // A failed feed can still include the last good rows. Keep its
    // identity even if this refresh contains no player from that app.
    const paused=new Set();
    for(const [key,feed] of Object.entries(feeds))
      if(feed?.state!=='ok'||feed.stale)paused.add(trimBook(key));
    // Retain the newest observed standard even if it is closed. Expiring
    // it must not resurrect a different number in a same-side comparison.
    const latest=new Map(),implied=[];
    const dfsLocks=new Map();
    let read=0,expires=Infinity,blocked=0,withoutPrice=0;
    function add(r,extra=false,deferred=false) {
      if(!r||r.sport!==sport||!r.offer||!r.player||!r.event||!r.market)return;
      const {offer:o,player:p,event:e,market:m}=r,s=r.scout||{},line=o.line,book=trimBook(o.platform);
      const chanceOnly=book==='splash';
      if(chanceOnly&&!deferred){implied.push(r);return;}
      read++;
      const start=parse(e.start_utc),player=pick(p.key,p.id);
      // A scratched player or canceled fixture can lose its last open
      // offer. Keep the explicit veto even then, for salary-only players.
      if(!extra&&!chanceOnly&&!r.comparison_only&&e.id_kind==='canonical'&&ok(e.id)&&start>now)
        rememberDfsLocks(dfsLocks,sport,e,p,start,o,book);
      if(!ok(e.id)||!finite(start)||!player||!ok(p.name)||!ok(m.stat)||!ok(m.period)||!finite(line)||!/^[a-z0-9][a-z0-9_-]{0,49}$/.test(book))return;
      const gid=id([sport,e.id,start,player,m.stat,m.period,line]);
      let g=groups.get(gid);
      if(!g){
        g={id:gid,sport,start,lock:start,event:e.id,game:pick(e.label,e.id),name:p.name,role:pick(p.role),team:pick(p.team_abbr,p.team),opponent:pick(p.opponent),
           pid:p.id,player,stat:m.stat,label:pick(m.stat_label,m.stat),period:m.period,periodLabel:pick(m.period_label,m.period),line,offers:new Map()};
        // The desk preserves data.now across timer-only refreshes.
        if(sport==='nhl')g.roleCheckedAt=now;
        groups.set(gid,g);
      }else if(!chanceOnly){
        // A normalized display key alone is never an identity proof.
        const club=pick(p.team_abbr,p.team),opponent=pick(p.opponent);
        if((p.id&&g.pid&&p.id!==g.pid)||(club&&g.team&&team(sport,club)!==team(sport,g.team))||
           (opponent&&g.opponent&&team(sport,opponent)!==team(sport,g.opponent))||
           ((!p.id||!g.pid)&&fold(p.name)!==fold(g.name))){
          g.ambiguous=true;return;
        }
        if(!g.pid&&p.id)g.pid=p.id;
        if(!g.team)g.team=club;
        if(!g.opponent)g.opponent=opponent;
      }
      if(primary.includes(book)||app.has(book)){
        g.lock=pending.has(statusOf(e.status))&&!e.cancelled&&!e.started&&!e.live&&!e.locked?Math.min(g.lock,deadline(e.lock_utc)):0;
        if(o.locked||o.lock_utc!=null){
          if(!g.locks)g.locks=new Map();
          g.locks.set(book,Math.min(g.locks.get(book)??Infinity,o.locked?0:parse(o.lock_utc)));
        }
      }
      const seen=parse(o.seen_at);
      let prev=g.offers.get(book);
      // The latest observation is authoritative even when it says closed.
      // At equal times, disagreeing sides cannot be combined across sources.
      if(prev&&prev.seen>seen)return;
      const kind=chanceOnly||app.has(book)?'pickem':exchanges.has(book)||o.price_kind==='ask'?'exchange':'book';
      const sourceOver=chanceOnly?splashSide(r,'over',now):null,sourceUnder=chanceOnly?splashSide(r,'under',now):null;
      const a=chanceOnly?(sourceOver==null?null:true):price(o.over,kind,now);
      const b=chanceOnly?(sourceUnder==null?null:true):price(o.under,kind,now);
      if(kind==='pickem'&&pick(m.line_type,'standard').toLowerCase()==='standard'){
        const family=appFamily(book);
        const k=id([e.id,start,player,m.stat,m.period,family]);
        const at=finite(seen)?seen:Infinity;
        const last=latest.get(k);
        if(!last||last.at<at)latest.set(k,{at,line});
        else if(last.at===at&&last.line!==line)last.line=null;
      }
      const until=Math.min(start,chanceOnly?g.lock:Infinity,deadline(e.lock_utc,e.expires_at,o.lock_utc,o.expires_at,r.inventory_until,r.expires_at),seen+cfg.maxAgeMs,
        a==null||kind==='pickem'?Infinity:sideExpiry(o.over),b==null||kind==='pickem'?Infinity:sideExpiry(o.under));
      const proof=deadline(s.exchange_until,s.donor_until,s.alternate_until);
      const promo=!!(kind==='pickem'&&(r.promo||m.promo||o.promo||o.discounted||r.discounted||o.boosted||o.promotional||
          o.over?.promo||o.under?.promo||s.pays_less===true));
      const open=active(r)&&seen<=now&&now<until&&(!o.source_period||o.source_period===m.period)&&
        !o.stale&&!r.stale&&!paused.has(book)&&(!chanceOnly||splashProof(r,g))&&
        (a!=null||b!=null);
      if(prev&&prev.seen===seen){
        // A collapsed pair of alternate receipts is not a unique history
        // source. This veto has no effect on offers, prices or model fields.
        if(sport==='cbb'&&(m.stat==='blocks'||m.stat==='stocks')&&prev.row?.point_estimate&&!extra)
          prev.dfsFormConflict=true;
        if(sport==='cbb'&&m.stat==='points'&&!extra&&!prev.extra&&(prev.row?.dfs_blocks||r.dfs_blocks))
          prev.dfsFormConflict=true;
        if(chanceOnly&&(prev.sourceOver!==sourceOver||prev.sourceUnder!==sourceUnder||
           prev.revision!==o.revision||prev.row?.offer?.offer_id!==o.offer_id)){
          prev.open=false;return;
        }
        if(!open||!prev.open||prev.over!==(a??(kind==='pickem'?false:null))||prev.under!==(b??(kind==='pickem'?false:null))||
           prev.variant!==pick(m.line_type,'standard').toLowerCase()||prev.multiplierOver!==payment(o.over)||prev.multiplierUnder!==payment(o.under)){
          prev.open=false; return;
        }
        // CS2 PrizePicks may list a promo beside a distinct standard offer
        // at the same price. Keep the standard receipt intact in either order.
        if(sport==='cs2'&&book==='prizepicks'&&!extra&&!prev.extra&&prev.variant==='standard'&&!!prev.promo!==promo){
          const prior=prev.row?.offer?.offer_id;
          if(!ok(prior)||!ok(o.offer_id)||prior===o.offer_id){prev.open=false;return;}
          if(promo)return;
          prev=null;
        }
      }
      if(prev&&prev.seen===seen){
        prev.until=Math.min(prev.until,until);
        if(chanceOnly){
          if(a&&finite(sideExpiry(o.over)))prev.overUntil=Math.min(prev.overUntil??Infinity,sideExpiry(o.over));
          if(b&&finite(sideExpiry(o.under)))prev.underUntil=Math.min(prev.underUntil??Infinity,sideExpiry(o.under));
        }
        if(finite(prev.modelUntil)){
          prev.modelUntil=Math.min(prev.modelUntil,prev.until,proof);
          const c=chance(r);
          const differs=!extra&&(s.projection!=null&&prev.mean!==s.projection||c.pOver!=null&&prev.pOver!==c.pOver||
            c.pUnder!=null&&prev.pUnder!==c.pUnder||c.push!=null&&prev.push!==c.push);
          if(!(prev.modelUntil>now)||differs){
            delete prev.mean;delete prev.pOver;delete prev.pUnder;delete prev.modelSideOnly;delete prev.push;delete prev.modelUntil;prev.held=true;
          }
        }
        if(!extra&&displayHold(r,s,now))prev.held=true;
        if(sport==='nhl'&&!extra&&!prev.extra&&prev.row?.player?.role!==p.role)prev.roleConflict=true;
        if(extra||!prev.extra)return;
      }
      if(!open){
        if(a==null&&b==null)withoutPrice++;
        g.offers.set(book,{open:false,seen:finite(seen)?seen:Infinity});return;
      }
      const variant=pick(m.line_type,'standard').toLowerCase(),held=displayHold(r,s,now);
      const q={id:[sport,o.platform,o.offer_id].join('|'),book,kind,variant,extra,seen,until:prev?.seen===seen?Math.min(prev.until,until):until,
        open:true,label:pick(o.platform_label,book),over:a??(kind==='pickem'?false:null),under:b??(kind==='pickem'?false:null),
        multiplierOver:payment(o.over),multiplierUnder:payment(o.under),revision:o.revision,held,
        moved:finite(o.moved_from)&&o.moved_from!==line?o.moved_from:null,reason:pick(s.hold?.short,s.hold?.label),
        model:pick(s.model_version),side:statusOf(s.side),grade:pick(s.grade),row:r};
      if(chanceOnly){
        q.sourceOver=sourceOver;q.sourceUnder=sourceUnder;
        q.multiplierOver=q.multiplierUnder=null;
        q.model=q.side=q.grade='';
      }
      if(kind==='pickem'){
        if(a&&finite(sideExpiry(o.over)))q.overUntil=sideExpiry(o.over);
        if(b&&finite(sideExpiry(o.under)))q.underUntil=sideExpiry(o.under);
      }
      if(promo)q.promo=true;
      if(now<proof&&!extra&&!r.comparison_only){
        Object.assign(q,chance(r));
        if(q.modelSideOnly&&sport!=='cs2')q.held=true;
        if(finite(s.projection))q.mean=s.projection;
        q.modelUntil=Math.min(proof,q.until);
        if(!held&&s.stake_until!=null)q.stakeUntil=parse(s.stake_until);
      }else q.held=true;
      g.offers.set(book,q);
    }
    for(const r of rows)add(r);
    for(const section of [board.exchangeRows||board.exchange_rows,board.novigRows||board.novig_rows,board.comparisonRows||board.comparison_rows])
      if(Array.isArray(section))for(const r of section)add(r,true);
    applyReceipts(groups,cfg);
    // App-only data cannot add an identity anchor to another source, make
    // a valid DFS profile ambiguous, or provide a join for a sportsbook.
    for(const r of implied)add(r,true,true);
    const list=[],books=new Map(),games=new Map(),stats=new Map(),players=new Set();
    let count=0;
    for(const g of groups.values()){
      if(g.ambiguous){blocked+=g.offers.size;continue;}
      const a=[];
      for(const q of g.offers.values()){
        if(!q.open||paused.has(q.book)){blocked++;continue;}
        if(q.kind==='pickem'&&q.variant==='standard'){
          const family=appFamily(q.book);
          const current=latest.get(id([g.event,g.start,g.player,g.stat,g.period,family]));
          if(current&&(q.seen!==current.at||g.line!==current.line))q.ambiguousStandard=true;
        }
        if(sport==='cbb'&&g.stat==='points'&&q.row?.dfs_blocks){
          const due=parse(q.row.dfs_blocks.expires_at);
          if(due>now)expires=Math.min(expires,due);
        }
        if(q.row?.history_until!=null){
          const cutoff=parse(q.row.history_until);
          if(cutoff>now)expires=Math.min(expires,cutoff);
        }
        a.push(q);count++;
        books.set(q.book,q.label);
        expires=Math.min(expires,q.until,q.modelUntil??Infinity,q.stakeUntil??Infinity,q.overUntil??Infinity,q.underUntil??Infinity);
      }
      if(!a.length)continue;
      // A second source can supply an earlier lock even if its last offer
      // is gone. Recheck the CBB component at that exact deadline.
      if(sport==='cbb'&&g.lock>now)expires=Math.min(expires,g.lock);
      delete g.offers;delete g.locks;
      a.sort((x,y)=>(x.variant!=='standard')-(y.variant!=='standard')||Number(x.extra)-Number(y.extra)||y.seen-x.seen||alphabet(x.book,y.book));
      g.quotes=a;g.standard=a.some(q=>q.variant==='standard');
      g.main=a.find(q=>finite(q.mean))||a.find(q=>finite(q.pOver)||finite(q.pUnder))||a[0];
      g.seen=Math.max(...a.map(q=>q.seen));
      g.text=[g.name,g.game,g.label,g.team,g.opponent,g.periodLabel,...a.map(q=>q.label)].join(' ').toLowerCase();
      list.push(g);games.set(g.event,{id:g.event,label:g.game,start:g.start});stats.set(g.stat,g.label);players.add(g.player);
    }
    // The UI retains the original snapshot time in .now on a timer-only
    // refresh. Never move the form validity clock back to that old snapshot.
    return {sport,paused,groups:list,count,expires,games,books,stats,players:players.size,now,checkedAt:now,blocked,read,withoutPrice,dfsLocks};
  }
  const equivalents={
    nba:{PHO:'PHX',BRK:'BKN',GSW:'GS',NYK:'NY',NOP:'NO',NOK:'NO',SAS:'SA',UTA:'UTAH',WSH:'WAS',CHA:'CHA'},
    nfl:{WSH:'WAS',LA:'LAR',JAC:'JAX'},
    nhl:{TBL:'TB',LAK:'LA',NJD:'NJ',SJS:'SJ',MON:'MTL',WAS:'WSH',UTA:'UTA'},
    cfb:{UF:'FLA'},cbb:{UCONN:'CONN',CRE:'CREI',BUTLE:'BUT'}
  };
  const fold=s=>String(s||'').toLowerCase().normalize('NFKD').replace(/[\u0300-\u036f]/g,'').replace(/\b(jr|sr|ii|iii|iv|v)\.?$/,'').replace(/[^a-z0-9]/g,'');
  const team=(s,v)=>{const t=String(v||'').trim().toUpperCase();return equivalents[s]?.[t]||t;};
  const identity=(s,p)=>id([fold(p.name),team(s,p.team),team(s,p.opponent)]);
  const exact=n=>String(n||'').toLowerCase().normalize('NFKD').replace(/[^a-z0-9]/g,'');
  const unavailable=/^(?:o|out|out for season|ir|ir-lt|injured reserve|inactive|d|doubtful|suspended|susp|sus|na|n\/a|il|dnp|pup|nfi|covid|scratched|withdrawn|unavailable|locked|cancelled|canceled|postponed|started|closed|live|final|in_progress)$/i;
  // Only the player, game and contest can set a DFS veto. A withdrawn
  // sportsbook price, an unsupported market or a 0U prop cannot.
  function dfsDeadline(v){
    if(!v)return Infinity;
    if(v.out||v.unavailable||v.available===false||v.locked||v.withdrawn||v.inactive||v.suspended||
       v.cancelled||v.canceled||v.started||v.live||v.closed||v.postponed||v.scratched||
       (v.status&&unavailable.test(String(v.status).trim()))||
       (v.injury_status&&unavailable.test(String(v.injury_status).trim())))return 0;
    return v.lock_utc==null?Infinity:parse(v.lock_utc)||0;
  }
  const gameLockKey=(s,start,a,b)=>id(['game',start,...[team(s,a),team(s,b)].sort()]);
  const playerLockKey=(s,start,p)=>id(['name',start,team(s,p.team_abbr||p.team),team(s,p.opponent),exact(p.name)]);
  function rememberDfsLocks(map,s,e,p,start,o,book){
    const game=dfsDeadline(e),player=dfsDeadline(p);
    if(game>=start&&player>=start)return;
    const save=(k,end)=>map.set(k,Math.min(end,map.get(k)??Infinity));
    const club=pick(p.team_abbr,p.team);
    if(game<start){
      // The pick'em serializers can put this app's earlier close in
      // event.lock_utc and cap its own quote at that time. Never extend
      // that quote or approve a CSV-only fallback, but preserve a separate
      // still-open canonical projection on the same scheduled fixture.
      const sourceOnly=game>0&&(book==='prizepicks'||book==='underdog')&&parse(o.expires_at)<=game;
      if(!sourceOnly)save(id([e.id,start]),game);
      const pair=Array.isArray(e.teams)&&e.teams.length===2?e.teams:[club,p.opponent];
      if(pair.every(ok))save(gameLockKey(s,start,...pair),game);
    }
    if(player<start&&ok(p.id)){
      save(id([e.id,start,p.id]),player);
      if(club&&ok(p.opponent)&&exact(p.name))save(playerLockKey(s,start,p),player);
    }
  }
  function bestStat(a,b){
    if(a.standard!==b.standard)return a.standard?-1:1;
    if(a.held!==b.held)return a.held?1:-1;
    return b.seen-a.seen||Math.abs(a.mean-a.line)-Math.abs(b.mean-b.line)||alphabet(a.source,b.source);
  }
  // Keep the selected projection on its own line. A separate posted threshold
  // can describe a scoring bonus only inside the exact same forecast.
  const bonusStats={
    nfl:new Set(['pass_yds','rush_yds','rec_yds']),
    cfb:new Set(['pass_yds','rush_yds','rec_yds']),
    nhl:new Set(['shots_on_goal','goals','saves','points','blocked_shots'])
  };
  function attachBonusLines(profile){
    for(const [stat,lines] of profile.byStat){
      const main=profile.stats[stat];
      if(!main?.forecastAt||lines.length<2)continue;
      const same=lines.filter(x=>x!==main&&x.forecastAt===main.forecastAt&&x.model===main.model&&
        x.mean===main.mean&&x.lo===main.lo&&x.hi===main.hi);
      if(same.length)main.bonusLines=same.sort(bestStat);
    }
  }
  function cbbInput(g,q,now){
    const r=q.row,o=r.offer,h=r.history,s=r.scout;
    return !q.promo&&!r.inventory_only&&!r.unsupported&&!o.unsupported&&!r.prior_only&&!s?.prior_only&&
      !s?.source_hold&&!s?.chance_withheld&&!s?.uncalibrated&&!h?.prior_only&&!h?.unsupported&&!h?.stale&&h?.scope==='full_game'&&
      r.event.status==='scheduled'&&Array.isArray(r.event.teams)&&/^cbb:espn:[1-9]\d*$/.test(g.event)&&
      /^cbb:espn:[1-9]\d*$/.test(g.pid)&&g.player===g.pid&&r.player.key===g.pid&&
      (!r.player.id_kind||r.player.id_kind==='canonical')&&exact(r.player.name)===exact(g.name)&&
      team('cbb',pick(r.player.team_abbr,r.player.team))===team('cbb',g.team)&&
      team('cbb',r.player.opponent)===team('cbb',g.opponent)&&
      ok(o.offer_id)&&ok(o.revision)&&o.revision_kind==='exact'&&o.revision===q.revision&&
      finite(parse(o.expires_at))&&g.lock>now&&dfsDeadline(r.player)>now&&deadline(r.history_until)>now;
  }
  // A held PrizePicks alternate can carry an independent exact-stat point
  // estimate from prior games. Use only that observation in fantasy scoring.
  // No threshold, side, probability or payout goes into the component.
  function cbbForm(g,q,now){
    const r=q.row,p=r.point_estimate,s=r.scout,h=r.history;
    if(q.book!=='prizepicks'||!q.held||!['goblin','demon'].includes(q.variant)||!cbbInput(g,q,now)||
       r.price_ladder_only!==true||r.view_only!==true||r.research_only!==true||r.slip_ok!==false||!finite(parse(r.inventory_until))||
       s?.hold?.code!=='std_line'||s.read_rev!=='no-forecast'||s.validation?.kind!=='research'||
       s.projection!=null||s.grade!=null||s.side!=null||s.forecast_at!=null||s.model_version!=null||
       s.p_side!=null||s.p_over!=null||s.p_under!=null||s.units!==0||s.units_model!==0||
       p?.model!=='history-p1'||p.prior_only||p.stale||p.unsupported||!finite(p.projection)||p.projection<0||!Number.isInteger(p.n)||
       p.n<3||p.n>20||p.n!==h.l20?.n||!ok(p.through)||!/^\d{4}-\d{2}-\d{2}$/.test(p.through))return;
    const day=Date.parse(p.through+'T00:00:00Z');
    // Only the UTC day survives serialization. Same-day form cannot prove
    // that the previous game had finished when this offer was observed.
    if(!finite(day)||new Date(day).toISOString().slice(0,10)!==p.through||day+86400000>q.seen)return;
    const until=Math.min(g.start,g.lock,q.until,q.modelUntil,q.overUntil??Infinity,q.underUntil??Infinity,
      deadline(r.history_until),dfsDeadline(r.player));
    if(!(now<until))return;
    return {mean:p.projection,model:p.model,n:p.n,source:'Weighted form · '+p.n+' games',through:p.through,
      role:r.player.role,name:r.player.name,until,seen:q.seen,key:q.id,revision:q.revision};
  }
  // Only a points quote already selected for this exact player can anchor
  // a block sample. No new offer is created and no price becomes eligible.
  function cbbBoxes(g,q,now){
    const r=q.row,b=r.dfs_blocks,p=b?.point,o=r.offer,h=r.history;
    const forecast=r.scout?.forecast_at;
    if(forecast!=null&&(!finite(parse(forecast))||parse(forecast)>now))return;
    if(!b||!p||q.dfsFormConflict||q.ambiguousStandard||q.variant!=='standard'||!ok(q.model)||
       !['underdog','prizepicks'].includes(q.book)||r.price_ladder_only||r.view_only||r.inventory_only||
       b.source!=='research_boxes'||b.scope!=='full_game'||b.stat!=='blocks'||
       b.offer_id!==o.offer_id||b.row_id!==o.offer_id||b.revision!==o.revision||
       b.event_id!==g.event||b.player_id!==g.pid||b.observed_at!==o.seen_at||parse(b.observed_at)!==q.seen||
       b.stale||b.unsupported||b.prior_only||p.model!=='history-p1'||p.prior_only||p.stale||p.unsupported||
       !finite(p.projection)||p.projection<0||!Number.isInteger(p.n)||p.n<3||p.n>20||p.n!==h?.l20?.n||
       !ok(p.through)||!/^\d{4}-\d{2}-\d{2}$/.test(p.through))return;
    const day=Date.parse(p.through+'T00:00:00Z'),expires=parse(b.expires_at);
    if(!finite(day)||new Date(day).toISOString().slice(0,10)!==p.through||day+86400000>q.seen||
       !finite(expires)||expires<=q.seen)return;
    const until=Math.min(expires,g.start,g.lock,q.until,q.modelUntil,q.overUntil??Infinity,q.underUntil??Infinity,
      deadline(r.history_until),dfsDeadline(r.player));
    if(!(now<until))return;
    return {mean:p.projection,model:p.model,n:p.n,source:'Box scores · '+p.n+' games',through:p.through,
      role:r.player.role,name:r.player.name,until,seen:q.seen,key:q.id,revision:q.revision};
  }
  function attachCbbForm(a,form,inputs){
    const t=a.stats;
    // Never create an athlete or replace a fitted stat. A real standard
    // projection and the rest of the basketball core must already exist.
    if(!form||form.conflict||a.out||t.blocks||t.stocks)return;
    const core=[t.points,t.rebounds,t.assists,t.turnovers];
    if(!core.some(x=>x?.standard&&ok(x.model)))return;
    const anchored=form.boxes?.find(b=>b.parent===t.points)?.sample;
    const windowMatches=(x,y)=>x.through===y.through&&x.n===y.n&&x.model===y.model;
    const same=(x,y)=>windowMatches(x,y)&&x.mean===y.mean;
    if(anchored&&form.boxes.some(b=>!same(anchored,b.sample)))return;
    if(anchored&&form.blocks&&!same(anchored,form.blocks))return;
    // The weighted total of steals and blocks cannot be lower than blocks in
    // the same sample. Check the evidence before choosing one contribution.
    const blockProof=form.blocks||anchored;
    if(blockProof&&form.stocks&&windowMatches(blockProof,form.stocks)&&blockProof.mean>form.stocks.mean)return;
    const {blocks=form.stocks?undefined:anchored,stocks}=form;
    const stat=t.steals&&blocks?'blocks':'stocks',x=stat==='blocks'?blocks:stocks;
    if(!x||exact(x.name)!==exact(a.name)||!ok(x.role)||x.role!==a.role)return;
    if(stat==='blocks')core.push(t.steals);
    if(!core.every(v=>v&&v.mean>=0&&inputs.get(v)===a.role))return;
    t[stat]=x;
    a.formProof=[a.event,a.pid,stat,x.key,x.revision,x.through];
  }
  function profiles(data,forMatch=false){
    const map=new Map(),s=data.sport;
    const forms=s==='cbb'?new Map():null,inputs=forms?new WeakMap():null;
    const formTime=Math.max(data.now,data.checkedAt??data.now);
    const known=t=>ok(t)&&/[a-z0-9]/i.test(t)&&!/^(?:unknown|unk|tbd|tba|none|null|na|unlisted|free agent)$/i.test(t.trim());
    // Only the salary-free NHL view uses board roles to assign lineup slots.
    // A group's first row may have expired or come from a different book.
    const hockey=!forMatch&&s==='nhl'?new Map():null;
    for(const g of data.groups){
      if(g.sport!==data.sport||g.period!=='full_game'||!finite(g.start)||!(g.start>data.now)||
        !known(g.team)||!known(g.opponent)||team(s,g.team)===team(s,g.opponent)||!ok(g.pid)||!fold(g.name)||/[+\/]/.test(g.team+g.opponent)||
        /[+\/]/.test(g.name)||g.stat.startsWith('combo_')||g.stat.startsWith('pp_combo_'))continue;
      // A provider may spell the same club SAS and SA on two offers. Keep
      // actual player IDs separate, even when the names and clubs match.
      const k=id([g.event,g.start,g.player,g.pid,team(g.sport,g.team),team(g.sport,g.opponent)]);
      let item=map.get(k);
      for(const q of g.quotes){
        const r=q.row,until=Math.min(g.start,q.until,q.modelUntil);
        const supplement=forms&&!finite(q.mean)&&(g.stat==='blocks'||g.stat==='stocks');
        if(q.extra||!q.open||(!finite(q.mean)&&!supplement)||!finite(q.seen)||q.seen>data.now||!finite(until)||!(data.now<until)||
          !r||r.sport!==g.sport||r.offer?.line!==g.line||r.comparison_only||r.stale||r.offer?.stale||r.scout?.stale||r.scout?.unsupported||
           (s==='nhl'&&(r.history?.prior_only||r.scout?.prior_only||r.prior_only))||
          r.event?.id!==g.event||r.event?.id_kind!=='canonical'||parse(r.event.start_utc)!==g.start||r.player?.id!==g.pid||
          r.market?.stat!==g.stat||r.market?.period!=='full_game'||(r.offer?.source_period&&r.offer.source_period!=='full_game'))continue;
        if(r.event.teams!=null){
          const t=r.event.teams;
          if(!Array.isArray(t)||t.length!==2||!t.every(known))continue;
          const [a,b]=t.map(x=>team(s,x)),home=team(s,g.team),away=team(s,g.opponent);
          if(!((a===home&&b===away)||(a===away&&b===home)))continue;
        }
        if(supplement){
          const x=cbbForm(g,q,formTime);
          if(x){
            const row=forms.get(k)||{};
            if(q.dfsFormConflict||row[g.stat])row.conflict=true;
            row[g.stat]=x;
            forms.set(k,row);
          }
          continue;
        }
        if(!item){
          item={id:g.player,player:g.player,event:g.event,team:g.team,name:g.name,pid:g.pid,start:g.start,opponent:g.opponent,game:g.game,
            role:g.role,stats:Object.create(null),byStat:new Map()};
          map.set(k,item);
        }
        if(exact(r.player.name)!==exact(item.name)||team(g.sport,pick(r.player.team_abbr,r.player.team))!==team(g.sport,item.team)||
          team(g.sport,r.player.opponent)!==team(g.sport,item.opponent)||
          ((g.sport==='cfb'||g.sport==='nfl')&&item.role&&r.player.role&&r.player.role!==item.role))item.ambiguous=true;
        // Keep canonical identity anchors even if they have no usable salary
        // components. Never read an app's proprietary fantasy score as DFS.
        if(g.stat.startsWith('pp_')||g.stat==='fantasy_score')continue;
        if(hockey&&/^nhl:nhl:[1-9]\d*$/.test(g.pid)&&/^nhl:nhl:[1-9]\d*$/.test(g.event)){
          if(!hockey.has(item))hockey.set(item,new Set());
          const role=r.player.role,roleTime=Math.max(data.now,g.roleCheckedAt??data.now);
          if(ok(role)&&!q.roleConflict&&!q.ambiguousStandard&&!r.view_only&&!r.price_ladder_only&&!r.inventory_only&&
             !r.history?.stale&&!r.history?.unsupported&&q.seen<=roleTime&&
             roleTime<Math.min(until,g.lock,dfsDeadline(r.player),deadline(r.history_until),q.overUntil??Infinity,q.underUntil??Infinity)&&
             (r.scout?.forecast_at==null||parse(r.scout.forecast_at)<=roleTime))
            hockey.get(item).add(role);
        }
        const range=r.scout?.range80;
        const st={mean:q.mean,line:g.line,held:q.held,standard:q.variant==='standard',source:q.label,seen:q.seen,model:q.model,until,key:q.id};
        if(forms&&cbbInput(g,q,formTime)){
          inputs.set(st,r.player.role);
          if(g.stat==='points'&&r.dfs_blocks){
            const form=forms.get(k)||{},sample=cbbBoxes(g,q,formTime);
            if(sample)(form.boxes??=[]).push({parent:st,sample});
            else form.conflict=true;
            forms.set(k,form);
          }
        }
        if(one(q.pOver)&&one(q.push)){st.over=q.pOver*(1-q.push);st.push=q.push;}
        if(Array.isArray(range)&&range.length===2&&range.every(finite)&&range[0]<=range[1]){st.lo=range[0];st.hi=range[1];}
        if(bonusStats[s]?.has(g.stat)&&one(st.over)&&one(st.push)&&q.over&&!q.promo&&!q.ambiguousStandard&&
          !r.promo&&!r.discounted&&!r.offer?.promo&&!r.offer?.discounted&&!r.offer?.boosted&&!r.market?.promo&&
          ['standard','main','alternate','ladder_rung'].includes(q.variant)&&ok(q.model)&&
          finite(st.lo)&&finite(st.hi)&&st.lo<=st.mean&&st.mean<=st.hi){
          const at=parse(r.scout.forecast_at);
          if(at>0&&at<=data.now)st.forecastAt=at;
        }
        const old=item.stats[g.stat];
        if(!old||bestStat(st,old)<0)item.stats[g.stat]=st;
        if(!item.byStat.has(g.stat))item.byStat.set(g.stat,[]);
        item.byStat.get(g.stat).push(st);
      }
    }
    // A broad F cannot choose between positions. Prefer a single explicit
    // forward role on this exact profile. Keep only an observed F on a tie.
    if(hockey)for(const [item,roles] of hockey){
      const broad=roles.delete('F');
      if([...roles].some(role=>!['C','LW','RW'].includes(role))){
        if(broad||roles.size>1)item.ambiguous=true;
        else item.role=roles.values().next().value;
      }else item.role=roles.size===1?roles.values().next().value:broad?'F':'';
    }
    // The player browser and the imported salary pool resolve the same
    // identity. A supporting provider row must never create a second entry.
    const byIdentity=new Map(), schedule=new Map(),roster=[];
    const gameKey=(a,b)=>id([team(s,a),team(s,b)].sort());
    const officialPrefix=s==='nhl'?'nhl:nhl:':s+(s==='nba'||s==='nfl'?':player:espn:':':espn:');
    const official=a=>a.pid.startsWith(officialPrefix)&&/^\d+$/.test(a.pid.slice(officialPrefix.length));
    const footballStats=['pass_yds','pass_td','pass_int','rush_yds','rec_yds','rec','rush_rec_yds','rush_td','rec_td','rush_rec_td'];
    const coverage=a=>footballStats.filter(k=>a.stats[k]).length;
    function choose(candidates){
      const anchors=candidates.filter(official);
      if(anchors.length!==1)return null;
      const base=anchors[0],providers=new Set();
      if(candidates.some(a=>a.ambiguous||exact(a.name)!==exact(base.name)))return null;
      let selected=base,tied=false;
      for(const a of candidates){
        if(a===base)continue;
        const [sport,book,player,extra]=a.pid.split(':');
        if(a.event!==base.event||sport!==s||extra!==undefined||!ok(player)||!['underdog','prizepicks'].includes(book)||
          providers.has(book)||!a.role||a.role!==base.role)return null;
        providers.add(book);
        // CFB can have a yards + receptions profile on the official event
        // and a touchdown-only canonical profile. Choose one intact record
        // by coverage, never by fantasy score or by joining statistics.
        if(s==='cfb'&&['WR','RB','QB'].includes(base.role)){
          if(coverage(a)>coverage(selected)){selected=a;tied=false;}
          else if(coverage(a)===coverage(selected)&&selected!==base)tied=true;
        }
      }
      if(tied)selected=base;
      if(!selected.byStat.size)return null;
      // Keep the official player identity for photos and navigation. All
      // components and quote IDs still point to one chosen source profile.
      return selected===base?base:{...base,sourcePid:selected.pid,stats:selected.stats,byStat:selected.byStat};
    }
    for(const a of map.values()){
      const k=id([a.start,identity(s,a)]);
      if(!byIdentity.has(k))byIdentity.set(k,[]);
      byIdentity.get(k).push(a);
      const game=gameKey(a.team,a.opponent);
      if(!schedule.has(game))schedule.set(game,new Map());
      const dates=schedule.get(game);
      dates.set(a.event,dates.has(a.event)&&dates.get(a.event)!==a.start?null:a.start);
    }
    for(const candidates of byIdentity.values()){
      const a=choose(candidates);
      if(!a)continue;
      if(data.dfsLocks?.size){
        const cutoff=Math.min(data.dfsLocks.get(id([a.event,a.start]))??Infinity,
          ...candidates.map(c=>data.dfsLocks.get(id([a.event,a.start,c.pid]))??Infinity));
        if(cutoff<a.start){a.dfsUntil=cutoff;a.out=!(cutoff>data.now);}
      }
      const times=schedule.get(gameKey(a.team,a.opponent));
      if(times.get(a.event)===a.start&&Array.from(times.values()).filter(t=>t===a.start).length===1){
        if(bonusStats[s])attachBonusLines(a);
        if(forms?.size)attachCbbForm(a,forms.get(id([a.event,a.start,a.player,a.pid,team(s,a.team),team(s,a.opponent)])),inputs);
        roster.push(a);
      }
    }
    return forMatch?{roster,schedule}:roster;
  }
  function match(data,pool,slate,confirmed){
    if(data.sport!==slate.sport)throw Error('Sport changed');
    const s=data.sport,matched=new Map(),starts=new Map(),dates=[];
    if(!['nba','nfl','cbb','cfb','nhl'].includes(s)||!finite(data.now)||
      (slate.start!=null&&!(parse(slate.start)>data.now)))return {matched,starts,dates};
    const {roster,schedule}=profiles(data,true),games=new Map(slate.games.map(g=>[g.id,g]));
    const byIdentity=new Map(roster.map(a=>[id([a.start,identity(s,a)]),a]));
    const counts=new Map(),ids=new Map();
    const gameKey=(a,b)=>id([team(s,a),team(s,b)].sort());
    // Keep suffixes for the actual match. The broader folded identity above
    // is only used to detect collisions within the same team and game.
    for(const p of pool){
      const key=id([p.game,identity(s,p)]);
      counts.set(key,(counts.get(key)||0)+1);
      ids.set(p.id,(ids.get(p.id)||0)+1);
    }
    // A Players List without individual start times cannot establish a
    // Thursday-to-Monday slate from its first lock alone. Offer exact later
    // fixtures for confirmation only within one NFL week, with a verified
    // player at the first lock and on each proposed game. Never date a
    // missing price, use a name-only identity, or extend the slate lock.
    const first=parse(slate.start),day=86400000,possible=new Map(),firstGames=new Set();
    const review=s==='nfl'&&slate.site==='fanduel'&&slate.format==='classic'&&ok(slate.id)&&finite(first);
    for(const g of games.values()){
      const times=schedule.get(gameKey(g.home,g.away)),time=parse(g.start);
      let stamp=finite(time)?time:null;
      // FanDuel files can omit individual tips. Require the supplied
      // lock date and one unique fixture in its slate window.
      if(g.start==null&&times?.size===1){
        const [[event,only]]=times;
        if(finite(first)&&first<=only&&only-first<day)stamp=only;
        else if(review&&finite(only)&&only-first>=day&&only-first<7*day){
          possible.set(g.id,{event,start:only,players:[]});
        }
      }
      if(stamp!=null)starts.set(g.id,stamp);
    }
    for(const p of pool){
      const game=games.get(p.game),next=possible.get(p.game),stamp=next?next.start:starts.get(p.game),key=identity(s,p);
      if(p.out||!game||!ok(p.id)||ids.get(p.id)!==1||!(stamp>data.now)||gameKey(p.team,p.opponent)!==gameKey(game.home,game.away)||counts.get(id([p.game,key]))!==1)continue;
      const chosen=byIdentity.get(id([stamp,key]));
      if(!chosen||exact(chosen.name)!==exact(p.name))continue;
      if(Array.isArray(p.positions)&&chosen.role){
        const slot=chosen.role==='FB'?'RB':s==='cfb'&&chosen.role==='TE'?'WR':chosen.role;
        if((s==='nfl'||s==='cfb')&&!p.positions.includes(slot))continue;
        if(s==='nhl'&&p.positions.includes('G')!==(chosen.role==='G'))continue;
      }
      if(next){
        if(next.event===chosen.event)next.players.push([p.id,chosen]);
        continue;
      }
      if(review&&stamp===first)firstGames.add(id([p.game,chosen.event]));
      matched.set(p.id,chosen);
    }
    if(firstGames.size&&possible.size){
      const anchors=[...firstGames].sort();
      for(const [gid,entry] of possible){
        if(!entry.players.length)continue;
        const game=games.get(gid);
        const key=id([slate.id,first,anchors,gid,game.home,game.away,entry.event,entry.start]);
        const yes=confirmed instanceof Set&&confirmed.has(key);
        dates.push({id:gid,start:entry.start,proof:key,confirmed:yes});
        if(yes){
          starts.set(gid,entry.start);
          for(const [pid,profile] of entry.players)matched.set(pid,profile);
        }
      }
      dates.sort((a,b)=>a.start-b.start||alphabet(a.id,b.id));
    }
    // A missing forecast may still have an approved CSV average. Never
    // apply it over a known lock. Use the exact fixture and suffix-preserving
    // roster identity only when no canonical profile could be attached.
    const limits=new Map();
    for(const p of pool){
      const g=games.get(p.game),stamp=starts.get(p.game),a=matched.get(p.id);
      if(!g||!finite(stamp))continue;
      let end=Math.min(dfsDeadline(g),dfsDeadline(p),a?.dfsUntil??Infinity);
      if(!a&&data.dfsLocks?.size)end=Math.min(end,
        data.dfsLocks.get(gameLockKey(s,stamp,g.home,g.away))??Infinity,
        data.dfsLocks.get(playerLockKey(s,stamp,p))??Infinity);
      if(end<stamp)limits.set(p.id,end);
      if(!(end>data.now))matched.delete(p.id);
    }
    return {matched,starts,dates,limits};
  }
  const api={build,profiles,match,fold,parse,dfsDeadline};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;
  else root.PGDeskData=api;
})(globalThis);
