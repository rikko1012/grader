/* Display-only game markets. The caller supplies a member response and the
   current server clock; this module never reads a feed or authorizes a bet. */
(function (root) {
  'use strict';
  const references = ['nhl','cbb','cfb','mlb','wnba','dota','valorant','cod'];
  const names = {draftkings:'DraftKings', betrivers:'BetRivers', thunderpick:'Thunderpick',
                 polymarket:'Polymarket', kalshi:'Kalshi'};
  const minute = 60000, isObject = x => x !== null && typeof x === 'object' && !Array.isArray(x);
  const array = x => Array.isArray(x) ? x : [];
  const validText = (s, max = 120) => typeof s === 'string' && s.length <= max && !!s.trim()
    && !/[<>\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]/.test(s);
  const pair = t => array(t).length === 2 && validText(t[0]) && validText(t[1])
    && t[0].trim().toLowerCase() !== t[1].trim().toLowerCase();
  function time(x) {
    if (typeof x !== 'string' ||
        !/^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?(?:Z|[+-]\d\d:[0-5]\d)$/.test(x)) return NaN;
    // Date.parse silently advances dates such as February 30 into March.
    const day = Date.parse(x.slice(0,10));
    return Number.isFinite(day) && new Date(day).getUTCDate() === Number(x.slice(8,10)) ? Date.parse(x) : NaN;
  }
  // Resolve duplicate identities before the availability filters. A closed
  // or changed copy cannot leave the earlier, open terms on screen.
  function distinct(rows, key) {
    const byId = new Map();
    for (const row of array(rows)) {
      const id = row?.[key];
      if (!validText(id,512)) continue;
      if (!byId.has(id)) byId.set(id,row);
      else if (JSON.stringify(byId.get(id)) !== JSON.stringify(row)) byId.set(id,null);
    }
    return [...byId.values()].filter(Boolean);
  }
  const decimal = n => Number.isFinite(n) && n > 1 && n <= 100000;
  const american = n => Number.isFinite(n) && Math.abs(n) >= 100 && Math.abs(n) <= 100000
    ? 1 + (n > 0 ? n / 100 : -100 / n) : null;
  const probability = n => Number.isFinite(n) && n > 0 && n < 1;
  const signed = n => (n > 0 ? '+' : '') + n;

  function path(sport) {
    if (sport === 'nba' || sport === 'nfl') return '/api/upgrade/game-books?league=' + sport;
    if (['tennis','soccer','lol'].includes(sport)) return '/api/moneyline-games?league=' + sport;
    if (sport === 'cs2') return '/api/moneylines';
    return references.includes(sport) ? '/api/upgrade/research-games?sport=' + sport : null;
  }
  function active(row) {
    return isObject(row) && !row.error && !row.pending && !row.stale && !row.closed && !row.suspended
      && !row.ended && !row.locked && !row.archived && !row.cancelled && !row.canceled && !row.started && !row.in_play
      && !row.live && !row.paused && !row.withdrawn && row.active !== false && row.eligible !== false
      && row.available !== false && row.usable !== false && row.current !== false && row.market_open !== false
      && row.open !== false && row.open !== 0 && row.fresh !== false
      && (row.status == null || (typeof row.status === 'string'
          && /^(?:scheduled|current|pre|open|active|upcoming|available|trading)$/i.test(row.status)));
  }
  // A provider's earlier withdrawal, expiry or lock always shortens local freshness.
  function deadline(row, proposed) {
    if (!active(row)) return NaN;
    for (const k of ['expiry','expires_at','expires_utc','market_expires_at','lock_utc','lock_at']) {
      if (row[k] != null) proposed = Math.min(proposed, time(row[k]));
    }
    return proposed;
  }
  function quote(book, left, right, seen, until, now, mid = false, draw = null) {
    if (!(seen > 0 && seen <= now && until > now && Number.isFinite(until))) return null;
    const base = {book, label:names[book], seen, until};
    if (mid) {
      if (!probability(left) || !probability(right) || draw != null) return null;
      // Independent Kalshi YES prices need not sum to one. Never normalize either contract.
      if (book !== 'kalshi' && Math.abs(left + right - 1) > .00011) return null;
      return {...base, kind:'midpoint', over:null, under:null,
              leftProbability:left, rightProbability:right};
    }
    if (!decimal(left) || !decimal(right) || (draw != null && !decimal(draw))) return null;
    return {...base, kind:'odds', over:left, under:right, ...(draw == null ? {} : {draw})};
  }
  function market(label, left, right, quotes, draw = false) {
    const clean = quotes.filter(Boolean);
    return clean.length ? {label,left,right,quotes:clean,...(draw ? {draw:'Draw'} : {})} : null;
  }

  // /game-books: only full-game prices, never reference_props, finals or predictors.
  function books(sport, doc, now, add) {
    const at = time(doc.observed_at), cutoff = deadline(doc, at + 30*minute);
    if (doc.league !== sport || doc.source !== 'ESPN' || !(at <= now && now < cutoff)) return;
    for (const event of distinct(doc.events,'id')) {
      if (!active(event) || event.league !== sport || !/^espn:\d+$/.test(event.id)) continue;
      const {away,home} = event, start = time(event.start_utc), seen = time(event.seen_at);
      const book = event.books?.draftkings;
      if (!pair([away,home]) || !(start > now && seen <= at) || !active(book)
          || book.id !== 'draftkings' || book.label !== names.draftkings || !isObject(book.markets)) continue;
      // Match the current-only view in views.js, including the near-game collector cadence.
      const age = start - now <= 36*3600000 ? 75*minute : 30*minute;
      const until = deadline(book, deadline(event, Math.min(cutoff, start, seen + age)));
      const price = (m,l,r) => quote(book.id, american(l), american(r), seen, deadline(m, until), now);
      const markets = [], money = book.markets['money-line'], spread = book.markets.spread, total = book.markets.totals;
      if (active(money) && money.drawOdds == null)
        markets.push(market('Moneyline',away,home,[price(money,money.awayOdds,money.homeOdds)]));
      if (active(spread) && Number.isFinite(spread.awaySpread) && spread.homeSpread === -spread.awaySpread)
        markets.push(market('Spread', away+' '+signed(spread.awaySpread), home+' '+signed(spread.homeSpread),
                            [price(spread,spread.awayOdds,spread.homeOdds)]));
      if (active(total) && Number.isFinite(total.total) && total.total > 0)
        markets.push(market('Game total','Over '+total.total,'Under '+total.total,
                            [price(total,total.overOdds,total.underOdds)]));
      add(event.id,away+' @ '+home,start,markets,[away,home]);
    }
  }

  function winners(sport, doc, now, add) {
    const draw = sport === 'soccer', lol = sport === 'lol';
    const at = time(doc.observed_at), age = (lol ? 10 : 5)*minute, cutoff = deadline(doc, at + age);
    if (doc.league !== sport || !(at <= now && now < cutoff)) return;
    for (const g of distinct(doc.games,'id')) {
      if (!active(g) || array(g.teams).length !== (draw ? 3 : 2)) continue;
      const [left, second, third] = g.teams, right = draw ? third : second, start = time(g.start);
      if (!(start > now) || !pair([left,right]) || (draw && (second !== 'Draw' || g.home !== left || g.away !== right))) continue;
      const quotes = [];
      for (const q of distinct(g.quotes,'source')) {
        if (!active(q) || array(q.prices).length !== g.teams.length) continue;
        const seen = time(q.seen_at ?? g.seen_at);
        const until = deadline(q, deadline(g,Math.min(start, cutoff, seen + age)));
        if (lol && q.kind === 'midpoint' && q.source === names.polymarket) {
          quotes.push(quote('polymarket',q.prices[0],q.prices[1],seen,until,now,true));
        } else if (!lol && q.kind === 'american') {
          const book = ['draftkings','betrivers'].find(k => q.source === names[k]);
          const odds = q.prices.map(american);
          if (book && odds.every(decimal)) quotes.push(quote(book,odds[0],odds[draw ? 2 : 1],seen,until,now,false,draw ? odds[1] : null));
        }
      }
      const label = draw ? 'Match result (90 min)' : lol ? 'Series winner' : 'Match winner';
      add(g.id,left+' vs '+right,start,[market(label,left,right,quotes,draw)],[left,right]);
    }
  }

  function series(doc, now, add) {
    const at = time(doc.at);
    if (!(at <= now) || doc.scope !== 'series') return;
    for (const m of distinct(doc.matches,'match_id')) {
      if (!active(m) || !validText(m.match_id,256) || m.scope !== 'series' || m.tie_possible
          || Number(m.bo) === 2 || m.link_status !== 'linked') continue;
      const left = m.teams?.a, right = m.teams?.b, start = time(m.start);
      if (!pair([left,right]) || !(start > now)) continue;
      const until = deadline(m,deadline(doc,start)), quotes = [], t = m.thunderpick;
      if (active(t) && t.source === 'thunderpick' && t.eligible === true && t.availability === 'current'
          && t.scope_confirmed === true && t.draw_odds == null && t.freshly_confirmed !== false
          && Number.isFinite(t.max_age_s) && t.max_age_s > 0) {
        const seen = Math.max(time(t.retrieved_at) || 0, time(t.event_last_observed) || 0);
        const lock = t.canonical_start == null ? until : Math.min(until, time(t.canonical_start));
        quotes.push(quote(t.source,t.odds_a,t.odds_b,seen,deadline(t, Math.min(lock,seen + Math.min(t.max_age_s,4500)*1000)),now));
      }
      for (const book of ['polymarket','kalshi']) {
        const q = m.platforms?.[book], source = doc.sources?.[book];
        if (!active(source) || source.ok !== true || !Number.isFinite(source.age_s) || source.age_s < 0
            || !active(q) || q.usable !== true || q.price_only || !probability(q.prob_a)) continue;
        const reverse = q.team_a_name === right && q.team_b_name === left;
        if (!reverse && !(q.team_a_name === left && q.team_b_name === right)) continue;
        // Polymarket has one binary contract. Kalshi has two independent YES contracts.
        if (book === 'kalshi' && (q.prob_b_usable !== true || q.coherence_flag)) continue;
        const other = book === 'kalshi' ? q.prob_b_yes : 1 - q.prob_a;
        const seen = Math.min(at - source.age_s*1000, q.received_ts == null ? at : time(q.received_ts));
        quotes.push(quote(book,reverse ? other : q.prob_a,reverse ? q.prob_a : other,seen,
                          deadline(q,deadline(source,Math.min(until,seen + 3*minute))),now,true));
      }
      add(m.match_id,left+' vs '+right,start,[market('Series winner',left,right,quotes)],[left,right]);
    }
  }

  // The passive research cache stores an expiry but may not contain kickoff.
  // Recover it only from the same scheduled event on the supplied member board.
  function saved(sport, doc, now, records, add) {
    if (doc.sport !== sport || !isObject(doc.events)) return;
    const matches = new Map(), catalog = Array.isArray(records) ? records : isObject(records) ? Object.values(records) : [];
    for (const row of catalog) {
      const e = row?.event;
      if (row?.sport !== sport || !e || !Object.prototype.hasOwnProperty.call(doc.events,e.id)) continue;
      const old = matches.get(e.id), teams = array(e.teams);
      if (old === null || !active(e) || e.status !== 'scheduled' || !pair(teams) || !(time(e.start_utc) > now)
          || (old && (old.start_utc !== e.start_utc || !old.teams.every(t => teams.includes(t))))) {
        matches.set(e.id,null);
      } else if (!old) matches.set(e.id,e);
    }
    const seenPairs = new Set();
    for (const [id,q] of Object.entries(doc.events)) {
      if (!validText(id,256) || id.includes(':combo:') || (!id.startsWith(sport+':') && !(sport === 'dota' && /^(pp|ud)-.+/.test(id)))
          || !active(q) || q.source !== names.polymarket || q.kind !== 'chance' || q.draw != null
          || !pair(q.teams) || array(q.prices).length !== 2) continue;
      const e = matches.get(id), start = time(e ? e.start_utc : q.start), seen = time(q.seen_at);
      if (e === null || !(start > now) || (q.start != null && time(q.start) !== start)
          || (e && !e.teams.every(t => q.teams.includes(t)))) continue;
      const until = deadline(q,deadline(doc,Math.min(time(q.expires_at),start,seen + 10*minute)));
      const [left,right] = q.teams;
      const price = quote('polymarket',q.prices[0],q.prices[1],seen,e ? deadline(e,until) : until,now,true);
      if (!price) continue;
      const key = JSON.stringify([start,q.teams.map((t,i) => [t,q.prices[i]]).sort()]);
      if (seenPairs.has(key)) continue;
      seenPairs.add(key);
      const name = ['dota','valorant','cod'].includes(sport) ? 'Series winner' : 'Game winner';
      add(id,left+' vs '+right,start,[market(name,left,right,[price])],[left,right]);
    }
  }

  function data(sport, response, nowMs, records) {
    const games = [];
    if (!path(sport) || !active(response) || !(Number.isFinite(nowMs) && nowMs > 0)
        || (response.sport != null && response.sport !== sport)
        || (response.league != null && response.league !== sport)) return {games:[]};
    function add(id,label,start,items,teams) {
      const markets = items.filter(Boolean);
      if (!markets.length) return;
      games.push({sport,id,label,start,markets,teams});
    }
    if (references.includes(sport)) saved(sport,response,nowMs,records,add);
    else if (sport === 'cs2') series(response,nowMs,add);
    else if (sport === 'nba' || sport === 'nfl') books(sport,response,nowMs,add);
    else winners(sport,response,nowMs,add);
    return {games:games.sort((a,b) => a.start - b.start || a.label.localeCompare(b.label))};
  }

  // Navigation never carries a quote, an athlete name or an entitlement.
  // Resolve the event and lock again from the current member's board.
  function stable(sport,id) {
    if (!validText(id,256) || !/^[a-z0-9][a-z0-9._:-]*$/i.test(id) || id.includes(':combo:')) return false;
    if (sport==='nba' || sport==='nfl') return id.startsWith(sport+':') && /^(?:nba|nfl):espn:\d+$/.test(id);
    if (sport==='cs2') return /^hltv:\d+$/.test(id);
    if (sport==='lol') return /^lol-[a-z0-9]+$/i.test(id);
    return id.startsWith(sport+':') || (sport==='dota' && /^(?:ud|pp)-.+/.test(id));
  }
  const sides = teams => pair(teams)
    ? JSON.stringify(teams.map(t => t.trim().normalize('NFC').toLowerCase()).sort()) : '';
  const fixture = (start, teams) => JSON.stringify([start,teams]);
  const realClock = n => Number.isSafeInteger(n) && n > 0;
  const liveOffer = (q,now) => q?.open === true && !q.unconfirmed && !q.stale && !q.closed && !q.withdrawn
    && !q.locked && !q.suspended && Number.isFinite(q.seen) && q.seen > 0 && q.seen <= now
    && Number.isFinite(q.until) && q.until > now
    && (q.kind==='book' ? decimal(q.over) || decimal(q.under) : q.kind==='exchange'
      ? probability(q.over) || probability(q.under) : q.kind==='pickem' && (q.over===true || q.under===true));
  // Thousands of offers repeat the same event. Reuse the checked literal
  // kickoff, lock and team pair within this pass only. Never cache a
  // resolved target across board refreshes, account changes or expiry.
  function provesEvent(item,e,now,canonical) {
    if (e?.id !== item.id || (canonical && e.id_kind !== 'canonical') || !active(e)) return false;
    if (item.kickoff !== e.start_utc || !item.kickoff) {
      if (time(e.start_utc) !== item.start) return false;
      item.kickoff = e.start_utc;
    }
    if (e.lock_utc != null && item.lock !== e.lock_utc) {
      if (!(time(e.lock_utc) > now)) return false;
      item.lock = e.lock_utc;
    }
    if ((e.expires_at != null || e.expires_utc != null || e.expiry != null || e.lock_at != null ||
        e.market_expires_at != null) && !(deadline(e,item.start)>now)) return false;
    const t = e.teams;
    if (!Array.isArray(t) || t.length !== 2) return false;
    if (item.teams && ((item.a === t[0] && item.b === t[1]) || (item.a === t[1] && item.b === t[0]))) return true;
    const signature = sides(t);
    if (!signature || (item.teams && signature !== item.teams)) return false;
    item.a=t[0]; item.b=t[1]; item.teams=signature;
    return true;
  }
  function catalog(board, now, only) {
    const sport = board?.sport, events = new Map();
    // The desk's elapsed-time clock is fractional, unlike event timestamps.
    if (!path(sport) || !Number.isFinite(now) || !Number.isFinite(board.now) || !(board.now > 0) || now < board.now) return events;
    const canonical = sport==='nba' || sport==='nfl' || sport==='cs2';
    for (const g of array(board.groups)) {
      const id = g?.event;
      if (g?.sport !== sport || (only && only !== id)) continue;
      let item = events.get(id);
      if (item === null) continue;
      if (!item) {
        if (!stable(sport,id)) continue;
        item = {id, start:g.start, label:g.game, teams:'', ids:new Set(), players:new Set()};
        events.set(id,item);
      }
      // The UI filters by board ID. Do not link an ID reused across dates
      // even if only one of the conflicting times matches the game quote.
      if (!realClock(g.start) || item.start !== g.start || g.start <= now || g.ambiguous) {
        events.set(id,null);
        continue;
      }
      if (!(g.lock > now) || !validText(g.player,256) || typeof g.id !== 'string' || !g.id || g.id.length>2048) continue;
      let usable = false;
      for (const q of array(g.quotes)) {
        if (!liveOffer(q,now)) continue;
        if (!q.row && q.extra && q.refreshed) { usable=true; continue; }
        if (q.row?.sport !== sport || !provesEvent(item,q.row.event,now,canonical)) {
          events.set(id,null);
          break;
        }
        usable = true;
      }
      if (usable) { item.ids.add(g.id); item.players.add(g.player); }
    }
    for (const [id,item] of events) if (!item?.teams || !item.ids.size || !validText(item.label,512)) events.delete(id);
    return events;
  }
  function destination(sport, item) {
    const href = '/#/tools?v3=markets&panel=odds&lg='+encodeURIComponent(sport)
      +'&event='+encodeURIComponent(item.id)+'&start='+item.start;
    return {event:item.id, start:item.start, count:item.ids.size, players:item.players.size, label:item.label, href};
  }
  function target(board, event, start, nowMs) {
    if (!stable(board?.sport,event)) return null;
    const ms = typeof start === 'string' && /^[1-9]\d{12}$/.test(start) ? Number(start) : start;
    if (!realClock(ms) || ms <= nowMs) return null;
    const item = catalog(board,nowMs,event).get(event);
    return item?.start === ms ? destination(board.sport,item) : null;
  }
  function links(board, games, nowMs) {
    return matches(board, games, nowMs, catalog(board,nowMs));
  }
  function matches(board, games, nowMs, events) {
    const out = new Map(), sport = board?.sport;
    if (!array(games).length) return out;
    if (!events.size) return out;
    // Soccer, tennis and LoL game prices use independent provider IDs.
    // Only an exact pair, exact time and unique board fixture can join.
    const byTeams = ['soccer','tennis','lol'].includes(sport);
    const fixtures = new Map();
    if (byTeams) for (const item of events.values()) {
      const key = fixture(item.start,item.teams);
      fixtures.set(key,fixtures.has(key) ? null : item);
    }
    const espn = sport === 'nba' || sport === 'nfl';
    for (const game of distinct(games,'id')) {
      if (!active(game) || game.sport !== sport || !pair(game.teams) || !realClock(game.start) || !(game.start > nowMs)
          || !array(game.markets).some(m=>active(m) && array(m.quotes).some(q=>active(q) && Number.isFinite(q.seen)
            && q.seen > 0 && q.seen <= nowMs && Number.isFinite(q.until) && q.until > nowMs))) continue;
      const teams = sides(game.teams);
      if (espn && !/^espn:\d+$/.test(game.id)) continue;
      const item = byTeams ? fixtures.get(fixture(game.start,teams)) : events.get(espn ? sport+':'+game.id : game.id);
      // ESPN gives club names in the game feed, abbreviations on player
      // cards. The league-scoped ESPN ID and exact tip are authoritative.
      if (!item || game.start !== item.start || ((!espn || game.teams.every(t=>/^[A-Z]{2,4}$/.test(t)))
          && item.teams !== teams)) continue;
      out.set(game.id,destination(sport,item));
    }
    return out;
  }

  // The member's board is also a useful schedule when team prices have
  // expired. Keep those fixtures distinct from confirmed game markets.
  function schedule(board,games,nowMs) {
    const events = catalog(board,nowMs);
    const links = matches(board,games,nowMs,events);
    const joined = new Set(Array.from(links.values(),x=>x.event));
    const players = [];
    for (const item of events.values()) {
      if (!joined.has(item.id)) players.push(destination(board.sport,item));
    }
    players.sort((a,b)=>a.start-b.start || a.label.localeCompare(b.label));
    return {links, players};
  }
  const api = Object.freeze({data,path,links,target,schedule});
  root.PGDeskGames = api;
  if (typeof module === 'object' && module.exports) module.exports = api;
})(globalThis);
