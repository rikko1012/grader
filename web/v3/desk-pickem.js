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

  const api = {evaluate, ticket, study};
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.PGEntry = api;
})(typeof window === 'undefined' ? null : window);
