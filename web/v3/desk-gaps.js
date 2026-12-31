/* Number comparison only. Never infer a payout, an available opposite side,
 * a model endorsement or permission to add a leg from a difference in lines. */
(function (root) {
  'use strict';
  const node = typeof module === 'object' && module.exports;
  const desk = node ? require('./desk-data.js') : null;
  const family = new Map([
    ['prizepicks','pp'], ['underdog','ud'], ['underdogfantasy','ud'], ['sleeper','sleeper'],
    ['draftkings_pick6','pick6'], ['pick6','pick6'], ['dabble','dabble'], ['parlayplay','parlayplay'],
    ['betr','betr'], ['betr_picks','betr'], ['fliff_pickem','fliff_pickem']
  ]);
  const set = s => new Set(s.split(' '));
  // Only site-independent, single-athlete counting stats. Named sums here
  // are fixed combinations for that one athlete. Never equate a provider's
  // fantasy score, head-to-head, team, or multi-player combo with a stat.
  const hoops = set('points assists rebounds threes steals blocks turnovers pa pr ra pra stocks free_throws_made field_goals_made offensive_rebounds defensive_rebounds');
  const football = set('pass_yds pass_att pass_cmp pass_td pass_int rush_yds rush_att rush_td rec rec_yds rec_td targets rush_rec_td rush_rec_yds pass_rush_yds fumbles_lost field_goals extra_points longest_completion longest_reception longest_rush');
  const periods = set('full_game regulation first_half second_half q1 q2 q3 q4');
  const maps = set('map1 map2 map3 map4 map5 maps12 maps123 maps1234 maps12345');
  const sports = new Map([
    ['nba',[hoops,periods]], ['wnba',[hoops,periods]], ['cbb',[hoops,periods]],
    ['nfl',[football,periods]], ['cfb',[football,periods]],
    ['nhl',[set('shots shots_on_goal goals assists points saves hits blocked_shots blocks power_play_points goals_allowed'),set('full_game regulation p1 p2 p3 first_period second_period third_period')]],
    ['mlb',[set('hits runs rbi home_runs total_bases strikeouts pitcher_strikeouts hits_allowed earned_runs outs'),set('full_game')]],
    ['soccer',[set('goals shots shots_on_target saves passes_completed'),set('regulation first_half second_half')]],
    ['tennis',[set('aces double_faults games_won games_played'),set('match first_set')]],
    ['cs2',[set('kills headshots hs'),maps]], ['valorant',[set('kills headshots assists deaths'),maps]],
    ['dota',[set('kills assists deaths'),maps]], ['lol',[set('kills assists deaths'),maps]],
    ['cod',[set('kills deaths'),maps]]
  ]);
  const valid = s => typeof s === 'string' && s.trim() === s && s &&
    !/^(?:unknown|unlisted|unk|tbd|tba|none|null|n\/a|na|undefined|0)$/i.test(s);
  const known = id => valid(id) || (Number.isSafeInteger(id) && id > 0);
  // Same documented league aliases as PGDeskData. Never use a similar
  // spelling, player name or equivalent team code in place of either ID.
  const aliases = {
    nba:{PHO:'PHX',BRK:'BKN',GSW:'GS',NYK:'NY',NOP:'NO',NOK:'NO',SAS:'SA',UTA:'UTAH',WSH:'WAS'},
    nfl:{WSH:'WAS',LA:'LAR',JAC:'JAX'},
    nhl:{TBL:'TB',LAK:'LA',NJD:'NJ',SJS:'SJ',MON:'MTL',WAS:'WSH'},
    cfb:{UF:'FLA'},cbb:{UCONN:'CONN',CRE:'CREI',BUTLE:'BUT'}
  };
  const club = (s,t) => valid(t) && (aliases[s]?.[t.toUpperCase()] || t.toUpperCase());
  const clock = n => Number.isFinite(n) && n > 0;
  const open = v => v && !v.unconfirmed && !v.withdrawn && !v.suspended && !v.closed && !v.stale &&
    !v.locked && !v.cancelled && !v.started && !v.live && !v.paused && v.open !== false && v.available !== false &&
    (v.status == null || /^(?:active|open|available|ok|scheduled)$/i.test(v.status));
  const special = v => v.is_combo || v.multi_player || v.fantasy || v.goblin || v.demon || v.promo || v.promotional ||
    v.discounted || v.alternate || v.boosted || (v.line_type != null && v.line_type !== 'standard') ||
    (v.variant != null && v.variant !== 'standard');
  const fields = ['scope','settlement','settlement_id','settlement_rule','rules','dnp','dnp_rule','push','push_rule',
    'overtime','include_overtime','includes_overtime','extra_time','regulation_only','best_of',
    'scoring','scoring_system','scoring_version','unit','components'];
  // Explicit settlement qualifiers must be identical, including presence.
  // A mismatched explicit term cannot be filled in from another app.
  function terms(items) {
    const bits = [];
    for (let i = 0; i < items.length; i++) {
      const v = items[i];
      for (const key of fields) if (v[key] != null) bits.push([i,key,v[key]]);
    }
    return JSON.stringify(bits);
  }
  function groupKey(g, sport, spec, now) {
    if (!g || g.sport !== sport || g.ambiguous || !Array.isArray(g.quotes) || !spec[0].has(g.stat) ||
        !spec[1].has(g.period) || !valid(g.event) || !valid(g.player) || !known(g.pid) || !valid(g.name) ||
        !valid(g.team) || !valid(g.opponent) || club(sport,g.team) === club(sport,g.opponent) ||
        /[+/]|\bvs\.?\s/i.test(g.name) ||
        !clock(g.start) || g.start <= now ||
        !Number.isFinite(g.line) || !Number.isSafeInteger(g.line * 2) || (g.line < 0 && !g.stat.endsWith('_yds'))) return '';
    return JSON.stringify([sport,g.event,g.start,g.player,g.pid,g.name,club(sport,g.team),club(sport,g.opponent),g.stat,g.period]);
  }
  function receipt(g,q,now,parse) {
    const r = q.row;
    if (!r || q.ambiguousStandard || !open(q) || q.open !== true || !open(r) || r.sport !== g.sport || !clock(g.lock) || g.lock <= now ||
        !clock(q.seen) || q.seen > now || !clock(q.until) || q.until <= now ||
        (q.line != null && q.line !== g.line) || (q.period != null && q.period !== g.period)) return null;
    const {offer:o,event:e,player:p,market:m} = r;
    if (!open(o) || !known(o.offer_id) || !known(o.revision) || o.revision !== q.revision ||
        q.id !== [g.sport,o.platform,o.offer_id].join('|') ||
        String(o.platform).split(':').pop() !== q.book || o.line !== g.line || parse(o.seen_at) !== q.seen ||
        (r.state?.kind !== 'ok' && !(r.comparison_only === true && r.state?.kind == null)) ||
        e?.id_kind !== 'canonical' || e.id !== g.event || parse(e.start_utc) !== g.start ||
        !/^(?:scheduled|pregame|pre|not_started|upcoming|unstarted|fixture)$/i.test(e.status) ||
        e.cancelled || e.started || e.live || e.locked || e.closed || e.stale || e.unconfirmed ||
        p?.id !== g.pid || (p.id_kind != null && p.id_kind !== 'canonical') ||
        (p.key || p.id) !== g.player || p.name !== g.name ||
        club(g.sport,p.team_abbr || p.team) !== club(g.sport,g.team) ||
        club(g.sport,p.opponent) !== club(g.sport,g.opponent) ||
        (e.teams != null && (!Array.isArray(e.teams) || e.teams.length !== 2 ||
          ![g.team,g.opponent].every(t => e.teams.some(v => club(g.sport,v) === club(g.sport,t))))) ||
        m?.line_type !== 'standard' || m.stat !== g.stat || m.period !== g.period ||
        (o.source_period != null && o.source_period !== g.period) ||
        /fantasy|promo|goblin|demon|vs\.?\s|head.to.head/i.test(m.stat_label || '') ||
        [r,o,m].some(special)) return null;
    let until = Math.min(g.start, g.lock, q.until, q.seen + 1800000);
    for (const ts of [e.lock_utc,e.expires_at,r.lock_utc,o.lock_utc,o.expires_at,r.inventory_until,r.expires_at]) {
      if (ts != null) until = Math.min(until,parse(ts));
    }
    if (!(now < until)) return null;
    return {g,q,line:g.line,until,terms:terms([e,m,o,r])};
  }

  function choice(candidate,side,now,parse) {
    const {g,q,line} = candidate, s = q.row.offer[side];
    if (q[side] !== true || !open(s) || s.offered !== true || special(s)) return null;
    const multiplier = side === 'over' ? q.multiplierOver : q.multiplierUnder;
    if ((s.payout ?? null) !== (multiplier ?? null) ||
        (s.payout != null && (!Number.isFinite(s.payout) || s.payout <= 0))) return null;
    let until = candidate.until;
    for (const ts of [s.lock_utc,s.expires_at]) if (ts != null) until = Math.min(until,parse(ts));
    if (!(now < until)) return null;
    return {g,q,line,until,adjusted:multiplier != null && multiplier !== 1,
      held:!!q.held || (q.stakeUntil != null && now >= q.stakeUntil) || (q.modelUntil != null && now >= q.modelUntil),
      terms:candidate.terms + terms([s])};
  }

  function compare(key,books,side,now,parse) {
    // Reduce to extrema within each compatible set of terms. No quadratic
    // pairing, and a one-sided listing never becomes a synthetic two-way one.
    const sets = new Map();
    for (const candidate of books) {
      const x = choice(candidate,side,now,parse);
      if (!x) continue;
      const pair = sets.get(x.terms);
      if (!pair) sets.set(x.terms,{lo:x,hi:x});
      else {
        const prefer = old => x.q.seen > old.q.seen || (x.q.seen === old.q.seen && x.q.book < old.q.book);
        if (x.line < pair.lo.line || (x.line === pair.lo.line && prefer(pair.lo))) pair.lo = x;
        if (x.line > pair.hi.line || (x.line === pair.hi.line && prefer(pair.hi))) pair.hi = x;
      }
    }
    let best = null;
    for (const {lo,hi} of sets.values()) {
      const gap = hi.line - lo.line;
      if (gap <= 0 || (best && gap <= best.gap)) continue;
      const better = side === 'over' ? lo : hi, other = side === 'over' ? hi : lo;
      const {sport,event,start,player,pid,name,team,opponent,game,stat,label,period,periodLabel} = better.g;
      const view = ({g,q,line}) => ({g,q,line});
      best = {id:JSON.stringify([key,side]),sport,event,start,player,pid,name,team,opponent,game,stat,label,
        period,periodLabel,side,gap,better:view(better),other:view(other),until:Math.min(lo.until,hi.until),
        held:lo.held || hi.held,adjusted:lo.adjusted || hi.adjusted,
        whole:Number.isInteger(lo.line) || Number.isInteger(hi.line)};
    }
    return best;
  }
  function rows(data,now=data?.now) {
    const spec = sports.get(data?.sport), parse = (desk || root.PGDeskData)?.parse;
    if (!spec || !parse || !clock(now) || now < data.now || !Array.isArray(data.groups)) return [];
    const markets = new Map(), result = [];
    for (const g of data.groups) {
      if (!Array.isArray(g?.quotes) || !g.quotes.some(q => q?.kind === 'pickem' && q.variant === 'standard')) continue;
      const key = groupKey(g,data.sport,spec,now);
      if (!key) continue;
      for (const q of g.quotes) {
        if (q?.kind !== 'pickem' || q.variant !== 'standard' || !family.has(q.book)) continue;
        let books = markets.get(key);
        if (!books) markets.set(key,books = new Map());
        const brand = family.get(q.book), prev = books.get(brand);
        // An expired, suspended or conflicting newest standard cannot fall
        // back to a previous offer, the app's alias, or an old opposite side.
        const seen = clock(q.seen) ? q.seen : Infinity;
        if (prev && prev.seen > seen) continue;
        books.set(brand,{seen,g,q:prev?.seen === seen ? null : q});
      }
    }
    // Most markets have only one line. Verify raw quote provenance once,
    // only for the comparisons that can produce a non-zero difference.
    for (const [key,books] of markets) if (books.size > 1) {
      const candidates = Array.from(books.values()).filter(x => x.q);
      if (candidates.length < 2 || candidates.every(x => x.g.line === candidates[0].g.line)) continue;
      const verified = candidates.map(x => receipt(x.g,x.q,now,parse)).filter(Boolean);
      if (verified.length < 2) continue;
      for (const side of ['over','under']) {
        const best = compare(key,verified,side,now,parse);
        if (best) result.push(best);
      }
    }
    return result.sort((a,b) => b.gap - a.gap || a.start - b.start || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  }
  const api = {rows};
  if (node) module.exports = api;
  root.PGDeskGaps = api;
})(globalThis);
