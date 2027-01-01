/* Entry comparisons only. Every probability is conditional on a decision.
   The server supplies approved gradecore.payouts tiers indexed by LOSSES.
   No push regrading, deposit, stake, or same-game model is inferred here. */
(function (root) {
  'use strict';

  const clock = n => Number.isFinite(n) && n > 0;
  const probability = n => Number.isFinite(n) && n >= 0 && n <= 1;
  const own = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key);
  const key = id => typeof id === 'string' ? id.trim().toLowerCase() : '';
  const validId = id => id && !/^(?:unknown|null|undefined|n\/a|-)$/.test(id);
  const gross = n => Number.isFinite(n) && n > 1 && n <= Number.MAX_SAFE_INTEGER;

  // Multiply (p + (1-p)x) for each leg, using x to count losses.
  function distribution(chances) {
    const d = [1];
    for (const p of chances) {
      d.push(0);
      for (let k = d.length - 1; k > 0; k--) d[k] = d[k] * p + d[k - 1] * (1 - p);
      d[0] *= p;
    }
    return d;
  }

  function expected(d, tiers) {
    return d.reduce((sum, mass, losses) => sum + (own(tiers, losses) ? mass * tiers[losses] : 0), 0);
  }

  function approved(plan, cfg) {
    if (!plan || plan.verified === false || !Array.isArray(cfg?.plans)) return false;
    const {book, type, n, tiers, be} = plan;
    if (!['prizepicks', 'underdog'].includes(book) ||
        !['flex', book === 'prizepicks' ? 'power' : 'standard'].includes(type) ||
        !Number.isInteger(n) || n < 2 || n > 8 || !tiers || typeof tiers !== 'object' ||
        Array.isArray(tiers) || !probability(be) || be === 0 || be === 1) return false;
    const matches = cfg.plans.filter(x => x?.book === book && x.type === type && x.n === n);
    if (matches.length !== 1) return false;
    const ref = matches[0];
    const losses = Object.keys(tiers);
    if (ref.verified === false || !ref.tiers || ref.be !== be ||
        losses.length !== Object.keys(ref.tiers).length || !own(tiers, 0) || !gross(tiers[0]) ||
        (type === 'flex' ? losses.length < 2 : losses.length !== 1)) return false;
    // Ignore neither stale plan selections nor malformed or inverted tier tables.
    for (const k of losses) {
      if (!/^[0-7]$/.test(k) || Number(k) >= n || !Number.isFinite(tiers[k]) ||
          !own(ref.tiers, k) || ref.tiers[k] !== tiers[k] || tiers[k] <= 0 ||
          (k !== '0' && (!own(tiers, k - 1) || tiers[k] > tiers[k - 1]))) return false;
    }
    return Math.abs(expected(distribution(Array(n).fill(be)), tiers) - 1) <= 0.0001;
  }

  // q and f are already joined on the exact current market. f is the
  // consensus from PGMarketCalc, never a fallback for a missing forecast.
  function evaluate(q, side, plan, source, cfg, f, custom = null) {
    if (!clock(cfg?.now) || q?.kind !== 'pickem' || !validId(key(q.book)) ||
        !['over', 'under'].includes(side) || !['model', 'market'].includes(source) ||
        q[side] !== true || q.closed || q.suspended || q.locked || q.open === false ||
        q.withdrawn || q.stale || q.ambiguousStandard || q.available === false ||
        !clock(q.until) || cfg.now >= q.until) return null;
    let until = q.until;
    // A quote may still be on the board after its forecast or allocation
    // expires. A market comparison cannot extend either deadline.
    for (const k of ['modelUntil', 'stakeUntil', side + 'Until']) {
      if (!own(q, k)) continue;
      if (!clock(q[k]) || cfg.now >= q[k]) return null;
      until = Math.min(until, q[k]);
    }
    if (own(q, 'seen')) {
      if (!clock(q.seen) || q.seen > cfg.now) return null;
      if (own(cfg, 'maxAgeMs')) {
        if (!clock(cfg.maxAgeMs)) return null;
        until = Math.min(until, q.seen + cfg.maxAgeMs);
        if (cfg.now >= until) return null;
      }
    }
    const market = source === 'market';
    if (market && f) {
      if (!clock(f.until) || cfg.now >= f.until) return null;
      until = Math.min(until, f.until);
    }
    const hold = (why, chance = null) => ({
      chance, be: null, edge: null, roi: null, why, until, conditional: true
    });
    if (q.push != null && (!probability(q.push) || q.push === 1)) return null;
    const over = market ? f?.over : q.pOver;
    const under = market ? f?.under : q.pUnder;
    // Worst-case no-vig estimates are two separate lower bounds. Do not
    // assume one side is the complement of the other or de-push twice.
    const published = !market && q.modelSideOnly === side && q.side === side &&
      probability(side === 'over' ? over : under) && (side === 'over' ? under : over) == null;
    if (!published && (!probability(over) || !probability(under) || over + under > 1.0001 ||
        (market ? (over + under === 0 || (own(f, 'n') && (!Number.isInteger(f.n) || f.n < 2))) :
          over + under < 0.9999))) {
      return hold(market ? 'Needs a current market comparison.' : 'Needs a model probability for this line.');
    }
    const chance = side === 'over' ? over : under;
    // A chance is useful for a member's arithmetic, even on a held line.
    // Eligibility applies only to the side of the exact decision.
    if (q.held !== false) return hold('This line is on hold.', chance);
    if (own(q, 'side') && q.side !== side) return hold('No allocation for this side.', chance);
    if (q.book !== plan?.book || !approved(plan, cfg)) return hold('No verified payout for this entry.', chance);
    let {be, tiers} = plan;
    if (custom !== null) {
      // A confirmed flat gross already includes all app adjustments. Never
      // multiply it again or use a top prize to reconstruct a Flex table.
      if (plan.type === 'flex') return hold('Flex needs every payout tier.', chance);
      if (!gross(custom)) return hold('Enter the full return including the original entry.', chance);
      tiers = {0: custom};
      be = Math.pow(1 / custom, 1 / plan.n);
    } else {
      if (!standard(q, side)) {
        return hold(plan.type === 'flex' ? 'Needs the adjusted Flex payouts.' : 'Enter the full return from the app.', chance);
      }
    }
    const d = distribution(Array(plan.n).fill(chance));
    return {chance, be, edge: chance - be, roi: expected(d, tiers) - 1, why: '', until, conditional: true};
  }

  // Each leg supplies {q, side, source, f, event, player}. Use stable fixture
  // keys and sport-qualified player IDs across books, markets and periods.
  function ticket(legs, plan, cfg, custom = null) {
    if (!Array.isArray(legs) || legs.length < 2 || legs.length > 8 || legs.length !== plan?.n) return null;
    const events = new Set(), players = new Set(), chances = [];
    let until = Infinity, why = '';
    for (const leg of legs) {
      const item = evaluate(leg?.q, leg?.side, plan, leg?.source, cfg, leg?.f, custom);
      if (!item) return null;
      until = Math.min(until, item.until);
      const event = key(leg.event), player = key(leg.player);
      if (!validId(event) || !validId(player)) why ||= 'Each pick needs a verified player and game.';
      if (events.has(event)) why ||= 'Choose picks from different games.';
      if (players.has(player)) why ||= 'Choose a different player for each pick.';
      events.add(event);
      players.add(player);
      why ||= item.why;
      chances.push(item.chance);
    }
    if (why) return {roi: null, probabilities: null, allWin: null, expectedReturn: null, until, why, conditional: true};
    const probabilities = distribution(chances);
    const expectedReturn = expected(probabilities, custom === null ? plan.tiers : {0: custom});
    return {roi: expectedReturn - 1, probabilities, allWin: probabilities[0], expectedReturn,
      until, why: '', conditional: true};
  }

  function standard(q, side) {
    const pp = q.book === 'prizepicks';
    const modifier = side === 'over' ? q.multiplierOver : q.multiplierUnder;
    return q.variant === 'standard' && !q.promo && (!pp || (q.over === true && q.under === true)) &&
      (modifier === 1 || (pp && modifier == null));
  }

  // A hand-picked worksheet is separate from a priced ticket. It never
  // returns an edge, ROI, suggested units or eligibility, even for high
  // chances. Reuse the complete exact-quote and independence checks.
  function study(legs, plan, cfg, custom = null) {
    if (!approved(plan, cfg) || !Array.isArray(legs) || legs.length !== plan.n) return null;
    const events = new Set(), players = new Set(), chances = [];
    let until = Infinity, flat = plan.type !== 'flex', base = true;
    for (const l of legs) {
      const event = key(l?.event), player = key(l?.player);
      if (!validId(event) || !validId(player) || events.has(event) || players.has(player) || l?.q?.book !== plan.book) return null;
      const item = evaluate(l.q, l.side, plan, l.source, cfg, l.f, custom);
      if (!probability(item?.chance)) return null;
      until = Math.min(until, item.until);
      base = base && standard(l.q, l.side);
      events.add(event);
      players.add(player);
      chances.push(item.chance);
    }
    const d = distribution(chances);
    const tiers = custom !== null ? (flat && gross(custom) ? {0: custom} : null) : (base ? plan.tiers : null);
    const target = flat && d[0] > 0 ? 1 / d[0] : null;
    return {until, allHit: d[0], target: Number.isFinite(target) ? target : null,
      payouts: tiers && Object.entries(tiers).map(([losses, value]) =>
        ({losses: Number(losses), gross: value, chance: d[losses]}))};
  }

  // A feed may prove an available side without providing a verified payout
  // plan. Shopping and hand-entered scenarios do not call the EV path.
  const desk = typeof module === 'object' && module.exports ? require('./desk-data.js') : null;
  const fixed = new Set(['prizepicks','underdog','underdogfantasy','sleeper','dabble']);
  const identity = x => (Number.isSafeInteger(x) && x > 0) ||
    (typeof x === 'string' && validId(key(x)) && !/^(?:0|none|unk|unlisted|tba|tbd|na)$/i.test(x.trim()));
  const active = x => x && !x.stale && !x.locked && !x.withdrawn && !x.closed && !x.suspended &&
    !x.started && !x.live && !x.cancelled && !x.canceled && !x.unconfirmed &&
    x.open !== false && x.open !== 0 && x.available !== false;
  const status = x => x.status == null || /^(?:active|open|available|ok|scheduled)$/i.test(x.status);
  const amount = x => typeof x === 'string' && /^(?:\d{1,5}(?:\.\d{1,4})?|\.\d{1,4})$/.test(x.trim()) ?
    Number(x) : NaN;
  function listing(g, q, side, cfg) {
    const parse = (desk || root.PGDeskData).parse;
    const t = cfg?.now, r = q?.row, o = r?.offer, e = r?.event, v = o?.[side], m = r?.market, p = r?.player;
    if (!clock(t) || !clock(cfg.maxAgeMs) || !g || g.ambiguous || cfg.sport !== g.sport ||
        !['over','under'].includes(side) || q?.kind !== 'pickem' || q[side] !== true || q.open !== true ||
        !active(q) || !active(r) || !active(o) || !active(v) || !active(e) || !m || !p ||
        !status(o) || !status(v) || v.offered !== true || q.ambiguousStandard || r.sport !== g.sport ||
        !clock(q.seen) || q.seen > t || !clock(q.until) || !clock(g.start) || !clock(g.lock) ||
        !identity(o.offer_id) || q.id !== [g.sport,o.platform,o.offer_id].join('|') ||
        String(o.platform).split(':').pop().toLowerCase() !== q.book || !validId(key(q.book)) ||
        o.revision !== q.revision || parse(o.seen_at) !== q.seen || !Number.isFinite(g.line) || o.line !== g.line ||
        (r.state?.kind !== 'ok' && !(r.comparison_only === true && r.state?.kind == null)) ||
        e.id !== g.event || parse(e.start_utc) !== g.start ||
        !/^(?:scheduled|pregame|pre|not_started|upcoming|unstarted|fixture)$/i.test(e.status) ||
        (p.key || p.id) !== g.player || (p.id && g.pid && p.id !== g.pid) ||
        m.stat !== g.stat || m.period !== g.period || (o.source_period != null && o.source_period !== g.period) ||
        key(m.line_type || 'standard') !== q.variant) return null;
    const value = side === 'over' ? q.multiplierOver : q.multiplierUnder;
    if ((v.payout ?? null) !== (value ?? null) || (value != null && !(Number.isFinite(value) && value > 0))) return null;
    let until = Math.min(q.until, g.lock, g.start, q.seen + cfg.maxAgeMs);
    for (const ts of [e.lock_utc,e.expires_at,r.lock_utc,r.expires_at,r.inventory_until,o.lock_utc,
      o.expires_at,v.lock_utc,v.expires_at,q[side + 'Until']]) {
      if (ts != null) until = Math.min(until, parse(ts));
    }
    if (!(until > t)) return null;
    if(q.book==='splash'){
      const source=side==='over'?q.sourceOver:q.sourceUnder;
      if(o.price_kind!=='chance'||!r.comparison_only||!q.extra||!q.held||value!=null||
          v.price!==source||!Number.isFinite(source)||source<=0||source>=1||v.ask!=null||
          o.revision_kind!=='exact'||e.id_kind!=='canonical'||p.id!==g.pid||
          o.source_period!==g.period||o.expires_at==null)return null;
      return {until,canStudy:false,modifier:null,implied:source};
    }
    const verified = identity(g.player) && identity(g.event) && identity(g.pid) && p.id === g.pid &&
      (!p.id_kind || p.id_kind === 'canonical') && e.id_kind === 'canonical' && identity(q.revision) &&
      (o.revision_kind == null || o.revision_kind === 'exact') && !r.multi_player && !m.multi_player &&
      !o.multi_player && !m.is_combo && !r.is_combo && !/[+/]|\bvs\.?\s/i.test(p.name);
    // A pooled payout, implied probability or Dabble display number is not a
    // multiplier. A fixed-return worksheet always needs the complete return.
    const canStudy = !!verified && fixed.has(q.book) && !['pooled','chance','ask'].includes(o.price_kind);
    const modifier = q.book !== 'dabble' && (o.price_kind === 'multiplier' || q.book === 'underdog' ||
      q.book === 'underdogfantasy' || q.book === 'prizepicks') ? value ?? null : null;
    return {until, canStudy, modifier};
  }

  // Entered returns apply to an entire chosen set. Explicitly supply zero
  // for unpaid Flex outcomes. Never extract terms from the individual legs.
  function scenario(legs, cfg, mode, returns) {
    if (!Array.isArray(legs) || legs.length < 2 || legs.length > 8 ||
        !['straight','flex'].includes(mode) || !Array.isArray(returns)) return null;
    const n = legs.length, flex = mode === 'flex', book = legs[0]?.q?.book;
    const events = new Set(), players = new Set(), aliases = new Set(), chances = [];
    let until = Infinity;
    for (const leg of legs) {
      const {g,q,side} = leg || {}, proof = listing(g,q,side,cfg);
      if (!proof?.canStudy || q.book !== book || events.has(g.event) || players.has(g.pid) ||
          aliases.has(g.player)) return null;
      events.add(g.event);
      players.add(g.pid);
      aliases.add(g.player);
      until = Math.min(until, proof.until);
      // A comparison-only quote does not inherit a nearby provider's model,
      // even if the other provider lists this athlete on the very same line.
      if (!q.extra && !q.row.comparison_only && q.modelUntil > cfg.now) {
        const item = evaluate(q, side, null, 'model', cfg);
        if (probability(item?.chance)) {
          chances.push(item.chance);
          until = Math.min(until, item.until);
        }
      }
    }
    if (returns.length !== (flex ? n + 1 : 1)) return null;
    const tiers = Array.from(returns, amount);
    if (!gross(tiers[0]) || (book === 'sleeper' && tiers[0] > 100) ||
        tiers.some((x,i) => !Number.isFinite(x) || x < 0 || (i > 0 && x > tiers[i - 1])) ||
        (flex && (tiers[1] <= 0 || tiers[n] !== 0))) return null;
    // Equal per-pick chance where the entered schedule returns the original
    // amount, conditional on independent decisions. No player edge or stake.
    let lo = 0, hi = 1;
    for (let i = 0; i < 48; i++) {
      const p = (lo + hi) / 2;
      if (expected(distribution(new Array(n).fill(p)), tiers) < 1) lo = p;
      else hi = p;
    }
    const outcomes = chances.length === n ? distribution(chances) : null;
    return {until, threshold: (lo + hi) / 2, tiers, outcomes, conditional: true};
  }

  const api = {evaluate, ticket, study, listing, scenario};
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.PGEntry = api;
})(typeof window === 'undefined' ? null : window);
