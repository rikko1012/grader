/* Read-only arithmetic for a single, exact member market. The caller supplies
   the server clock, expiry, settlement rules, price families and age limits
   for this sport. Never price exchanges, picks or unverified reference lines
   as executable two-sided sportsbook odds. */
(function (root) {
  'use strict';
  const node = typeof module === 'object' && module.exports;
  const pricing = node ? require('./pricing.js') : null;
  const tools = () => node ? pricing : root.ScoutPricing;
  const own = (o, key) => o && Object.prototype.hasOwnProperty.call(o, key);
  const text = s => typeof s === 'string' && s.trim() && s === s.trim();
  const clock = x => Number.isFinite(x) && x > 0;
  const valid = k => text(k) && !/^(?:unknown|unlisted)$/i.test(k);
  const bookId = s => text(s) && /^[a-z0-9][a-z0-9_-]*$/.test(s);
  const eps = 1e-12;

  function current(g, cfg, age) {
    const math = tools();
    if (!math?.marketWidth || !text(g?.sport) || !Array.isArray(g.quotes) ||
        !Number.isFinite(g.line) || !Number.isInteger(g.line * 2) || Math.abs(g.line) >= 1e6 ||
        !clock(cfg?.now) || !clock(age) || !cfg.books) return [];
    // The caller has resolved latest revisions. Any remaining duplicates
    // are ambiguous, including a valid quote alongside its withdrawal.
    const single = new Map();
    for (const q of g.quotes) if (bookId(q?.book)) {
      single.set(q.book, single.has(q.book) ? null : q);
    }
    const rows = [];
    for (const [id, q] of single) {
      if (q?.kind !== 'book' || q.unconfirmed || !own(cfg.books, id) || !clock(q.seen) || q.seen > cfg.now ||
          !clock(q.until) || q.closed || q.suspended || q.locked || q.withdrawn || q.stale ||
          (own(q, 'open') && q.open !== true && q.open !== 1) ||
          (own(q, 'line') && q.line !== g.line) || (own(q, 'sport') && q.sport !== g.sport)) continue;
      const until = Math.min(q.until, q.seen + age);
      if (!(cfg.now < until)) continue;
      const rule = cfg.books[id];
      if (rule?.known !== true || !valid(rule.family) || !valid(rule.rule) ||
          (Number.isInteger(g.line) && rule.refund !== true)) continue;
      const metrics = math.marketWidth(q.over, q.under);
      if (!metrics || !Number.isFinite(metrics.vig) || metrics.vig < -eps) continue;
      rows.push({quote: q, rule, until, vig: metrics.vig});
    }
    return rows;
  }

  const independent = (a, b) => a.rule.family !== b.rule.family && a.rule.rule === b.rule.rule;

  function pairs(g, cfg, options = {}) {
    const math = tools();
    if (!math?.split || !math.cents || !options) return [];
    const {total = 10000, caps = {}, step = 1} = options;
    const cents = n => Number.isSafeInteger(n) && n > 0 && math.cents(n / 100) === n;
    if (!cents(total) || !caps || typeof caps !== 'object' || Array.isArray(caps)) return [];
    const rows = current(g, cfg, cfg?.arbMs).filter(r => r.rule.arb === true &&
      (!own(caps, r.quote.book) || cents(caps[r.quote.book])));
    const cap = id => own(caps, id) ? caps[id] : Infinity;
    const results = [];
    for (const a of rows) for (const b of rows) {
      const over = a.quote, under = b.quote;
      if (!independent(a, b) || 1 / over.over + 1 / under.under >= 1) continue;
      const split = math.split(total, over.over, under.under, cap(over.book), cap(under.book), step);
      if (!split || split.floor < 1) continue;
      results.push({over, under, overCents: split.a, underCents: split.b, profitCents: split.floor,
        roi: split.floor / split.used, until: Math.min(a.until, b.until), conditional: Number.isInteger(g.line)});
    }
    return results.sort((a, b) => b.roi - a.roi || b.profitCents - a.profitCents);
  }

  function priced(g, cfg, method) {
    const math = tools();
    const rows = current(g, cfg, cfg?.fairMs);
    for (const r of rows) {
      // A wide offer can still be compared against tighter books. Its own
      // price cannot supply the fair chance for a different book.
      if (!math?.noVig || !Number.isFinite(cfg.maxVig) || cfg.maxVig < 0 ||
          cfg.maxVig > 1 || r.vig > cfg.maxVig + eps) continue;
      r.fair = math.noVig(r.quote.over, r.quote.under, method);
    }
    return rows;
  }

  function average(rows, target) {
    // Equal family weights as in gradecore.fair. Several books trading
    // the same feed share one vote, even if their prices differ.
    const groups = new Map(), sources = [];
    let until = target?.until ?? Infinity, settlement = null;
    for (const r of rows) {
      if (!r.fair || (target ? !independent(r, target) : r.rule.pickem !== true)) continue;
      if (settlement && settlement !== r.rule.rule) return null;
      settlement = r.rule.rule;
      const family = groups.get(r.rule.family) || {over: 0, under: 0, n: 0};
      family.over += r.fair[0];
      family.under += r.fair[1];
      family.n++;
      groups.set(r.rule.family, family);
      until = Math.min(until, r.until);
      sources.push(r.quote);
    }
    const n = groups.size;
    if (n < 2) return null;
    let over = 0, under = 0;
    for (const f of groups.values()) {
      over += f.over / f.n;
      under += f.under / f.n;
    }
    // Worst-case estimates are separate lower bounds on the two sides.
    return {over: over / n, under: under / n, n, sources, until};
  }

  function consensus(g, cfg, options = {}) {
    if (!options) return null;
    const {method = 'multiplicative', target} = options;
    const rows = priced(g, cfg, method);
    const self = target === undefined ? null : rows.find(r => r.quote.book === target);
    if (target !== undefined && !self) return null;
    const ref = average(rows, self);
    return ref && {...ref, conditional: Number.isInteger(g.line)};
  }

  function outliers(g, cfg, options = {}) {
    if (!options) return [];
    const {basis = 'next', method = 'multiplicative'} = options;
    if (!['next', 'fair', 'pinnacle'].includes(basis)) return [];
    const rows = basis === 'next' ? current(g, cfg, cfg?.fairMs) : priced(g, cfg, method);
    const results = [];
    for (const target of rows) {
      const quote = target.quote;
      const fair = basis === 'fair' ? average(rows, target) : null;
      if (basis === 'fair' && !fair) continue;
      for (const side of ['over', 'under']) {
        let reference, sources, until, n;
        if (fair) {
          reference = fair[side];
          ({sources, until, n} = fair);
        } else {
          let peer;
          for (const r of rows) {
            if (!independent(target, r)) continue;
            if (basis === 'pinnacle' && (r.quote.book !== 'pinnacle' || !r.fair)) continue;
            if (!peer || peer.quote[side] < r.quote[side]) peer = r;
          }
          if (!peer) continue;
          // 'next' measures the raw price difference, never a fair chance.
          reference = basis === 'next' ? 1 / peer.quote[side] : peer.fair[side === 'over' ? 0 : 1];
          sources = [peer.quote];
          n = 1;
          until = Math.min(target.until, peer.until);
        }
        const edge = reference - 1 / quote[side], roi = reference * quote[side] - 1;
        if (edge > eps && roi > eps) results.push({basis, side, quote, reference, edge, roi,
          sources, n, until, conditional: Number.isInteger(g.line)});
      }
    }
    return results.sort((a, b) => b.roi - a.roi || b.edge - a.edge);
  }

  // Price targets are diagnostics. Never pass these rows to pairs() or
  // headline them as current arbitrage. Only exact opposing quotes qualify.
  function targets(g, cfg) {
    const rows = current(g, cfg, cfg?.arbMs).filter(x => x.rule.arb === true);
    let closest = null;
    for (const a of rows) for (const b of rows) {
      if (!independent(a, b)) continue;
      const left = a.quote.over, right = b.quote.under;
      const excess = 1 / left + 1 / right - 1;
      if (excess < -eps || (closest && excess >= closest.excess)) continue;
      // Smallest 0.001 decimal above the theoretical cost threshold.
      // Actual split/caps are checked again on the qualifying price.
      const milli = Math.floor((left + 1e-12) * 1000);
      if (milli <= 1000) continue;
      const target = (Math.floor(1000 * milli / (milli - 1000)) + 1) / 1000;
      if (right >= target) continue;
      closest = {over: a.quote, under: b.quote, target, excess: Math.max(0, excess),
        until: Math.min(a.until, b.until)};
    }
    return closest;
  }

  // Strict arbs use the short window above. A member can still inspect a
  // board-valid quote after that window. Emit only observations and ages,
  // never a stake, target, return, or confirmed arb.
  function watchPair(g,cfg) {
    if (!clock(cfg?.arbMs) || !clock(cfg.maxAgeMs) || cfg.receipts?.pending) return null;
    const rows = current(g,cfg,cfg.maxAgeMs).filter(x=>x.rule.arb===true && !x.rule.compareOnly);
    let pair = null;
    for (const a of rows) for (const b of rows) {
      if (!independent(a,b)) continue;
      const at = Math.min(a.quote.seen,b.quote.seen);
      if (at + cfg.arbMs > cfg.now || pair && at <= pair.seen) continue;
      pair = {left:a.quote, right:b.quote, seen:at, until:Math.min(a.until,b.until)};
    }
    return pair;
  }

  // Require a second successful observation. Time spent on an unchanged
  // screen, failed reads and gaps between two separate prices never count.
  function observations() {
    let seen = new Map(), previous = 0;
    return {
      update(rows, at) {
        if (!clock(at) || previous > at || at - previous > 90000) seen.clear();
        const next = new Map();
        for (const row of rows) {
          const r = row.r;
          if (!r || !clock(at) || !(r.until > at)) continue;
          const k = JSON.stringify([row.g.id, r.over.book, r.over.over, r.over.variant,
            r.under.book, r.under.under, r.under.variant]);
          const prior = seen.get(k);
          const since = prior && prior.until > at ? prior.since : at;
          row.observed = Math.max(0, at - since);
          if (next.size < 12000) next.set(k, {since, until: r.until});
        }
        seen = next;
        previous = at;
      },
      clear() { seen.clear(); previous = 0; }
    };
  }

  function manual(raw, format) {
    if (typeof raw !== 'string') return null;
    const s = raw.trim().replace(/^−/, '-');
    if (format === 'us' && /^[+-]?\d{3,6}$/.test(s) && Math.abs(Number(s)) >= 100) {
      return Number(s) > 0 ? 1 + Number(s) / 100 : 1 + 100 / Math.abs(Number(s));
    }
    if (format === 'decimal' && /^\d{1,5}(\.\d{1,3})?$/.test(s) && Number(s) > 1) return Number(s);
    return null;
  }
  const api = {pairs, consensus, outliers, targets, observations, manual, watchPair};
  if (node) module.exports = api;
  else root.PGMarketCalc = api;
})(typeof window === 'undefined' ? null : window);
