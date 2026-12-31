/* Price research. Only the gated market-tools view mounts this worksheet. It
   consumes a member's existing snapshot, never calls a provider and never
   changes a grade, a draft, the slip generator or its recheck criteria. */
(function (root) {
  'use strict';

  const finite = Number.isFinite;
  const validPrice = n => finite(n) && n > 1 && n < 1e6;
  const validLine = n => finite(n) && Math.abs(n) < 1e6 && Number.isInteger(n * 2);
  const onGrid = n => Number.isInteger(n);
  const positive = n => finite(n) && n > 0;
  const array = x => Array.isArray(x) ? x : [];
  const baseOf = b => String(b || '').split(':').pop().toLowerCase();
  const own = (o, k) => o && Object.prototype.hasOwnProperty.call(o, k);
  const METHODS = {worst: 'Worst case', multiplicative: 'Multiplicative', additive: 'Additive', power: 'Power', shin: 'Shin'};
  const MAX_SOURCES = 6;
  const MIN_SOURCES = 2;
  const MINIMA = [2, 3, 4, 5, 6];
  const MIDDLE_LIMIT = 100;
  const PER_PAGE = 6;
  const AMOUNT_LIMIT = 100000;
  const STEPS = [1, 50, 100, 500]; // cents
  // The old origin-wide key has no owner. Never import it into an account.
  const storageKey = ctx => ctx?.scratch === false && typeof ctx.member === 'string' &&
    /^wm-[a-f0-9]{24}$/.test(ctx.member) ? 'scout-pricing-view-v2:' + ctx.member : '';
  const defaults = () => ({
    method: 'worst', minSources: 2, maxVig: 8, minWidth: '', maxWidth: '', kelly: 0.25, minKelly: '', minEV: '',
    step: 1, books: Object.create(null)
  });
  const rowPrefs = (p, id) => (own(p.books, id) ? p.books[id] : null)
    || {use: true, role: 'optional', weight: 1, cap: ''};

  // Solve Shin's parameter as in gradecore.devig, with a rationalized
  // denominator to keep precision near z=1. Underround has no Shin solution.
  function shin(a, b, sum) {
    if (Math.abs(sum - 1) < 1e-12) return [a, b];
    if (sum < 1) return null;
    const prob = (x, z) => 2 * x * x / sum / (Math.sqrt(z * z + 4 * (1 - z) * x * x / sum) + z);
    let lo = 0, hi = 1 - 1e-9;
    if (prob(a, hi) + prob(b, hi) > 1) return null;
    for (let i = 0; i < 58; i++) {
      const z = (lo + hi) / 2;
      if (prob(a, z) + prob(b, z) > 1) lo = z;
      else hi = z;
    }
    const x = prob(a, hi), y = prob(b, hi);
    return [x / (x + y), y / (x + y)];
  }

  // Each worst-case side takes its own minimum, so the two conservative estimates
  // must never be subtracted from each other as though they were a distribution.
  function noVig(over, under, method) {
    if (!validPrice(over) || !validPrice(under) || !own(METHODS, method)) return null;
    const a = 1 / over, b = 1 / under, sum = a + b;
    const mult = [a / sum, b / sum], add = [(1 + a - b) / 2, (1 + b - a) / 2];
    if (method === 'multiplicative') return mult;
    if (method === 'additive') return add;
    if (method === 'shin') return shin(a, b, sum);
    let lo = 0, hi = 1;
    while (Math.pow(a, hi) + Math.pow(b, hi) > 1) hi *= 2;
    for (let i = 0; i < 58; i++) {
      const mid = (lo + hi) / 2;
      if (Math.pow(a, mid) + Math.pow(b, mid) > 1) lo = mid;
      else hi = mid;
    }
    const x = Math.pow(a, hi), y = Math.pow(b, hi);
    const power = [x / (x + y), y / (x + y)];
    if (method === 'power') return power;
    const insider = shin(a, b, sum);
    return mult.map((p, i) => Math.min(p, add[i], power[i], insider?.[i] ?? 1));
  }

  function marketWidth(over, under) {
    if (!validPrice(over) || !validPrice(under)) return null;
    const convert = d => d >= 2 ? (d - 1) * 100 : -100 / (d - 1);
    const a = convert(over), b = convert(under);
    const width = a < 0 && b < 0 ? -a - b - 200
      : a >= 0 && b >= 0 ? 200 - a - b : Math.abs(Math.min(a, b)) - Math.max(a, b);
    return {vig: 1 / over + 1 / under - 1, width: Math.round(width * 10) / 10};
  }

  // Exact cents for dollar inputs. Reject malformed values instead of silently
  // treating an invalid cap as unlimited or rounding up a submitted amount.
  function cents(value) {
    const s = String(value).trim();
    if (!/^(?:\d{1,6}(?:\.\d{0,2})?|\.\d{1,2})$/.test(s)) return null;
    const parts = s.split('.');
    const n = Number(parts[0]) * 100 + Number((parts[1] || '').padEnd(2, '0'));
    return n <= AMOUNT_LIMIT * 100 ? n : null;
  }
  const capOf = v => v === '' || v == null ? Infinity : cents(v);
  function oddsMilli(x) {
    // Same conservative odds precision as workspace_price_slips.split_stakes.
    const parts = String(x).split('.');
    return Number(parts[0]) * 1000 + Number((parts[1] || '').slice(0, 3).padEnd(3, '0'));
  }
  function positivePair(n, ca, cb, a, b, step) {
    // x and y count whole stake increments. Both net returns must clear one
    // cent after payout truncation, with no increase in the scaled budget.
    const cent = 1000 / step;
    const top = Math.min(ca, Math.floor((cb * (b - 1000) - cent) / 1000),
      Math.floor((n * (b - 1000) - cent) / b));
    // Beyond 1,000 units the upper bound repeats with an integer shift of
    // a - 1000. For positive margins that shift exceeds the lower bound's
    // growth. A feasible smaller x therefore also has a solution in this band.
    for (let x = top; x > 0 && x > top - 1000; x--) {
      const lo = Math.ceil((x * 1000 + cent) / (b - 1000));
      const hi = Math.min(cb, n - x, Math.floor((x * (a - 1000) - cent) / 1000));
      if (lo > hi) continue;
      const y = Math.min(hi, Math.max(lo, Math.floor(x * a / b)));
      const net = v => Math.floor(Math.min(x * a, v * b) * step / 1000) - (x + v) * step;
      return [x, y < hi && net(y + 1) > net(y) ? y + 1 : y];
    }
    return null;
  }
  function split(total, over, under, capOver = Infinity, capUnder = Infinity, step = 1) {
    if (!Number.isSafeInteger(total) || total < 2 || total > AMOUNT_LIMIT * 100 ||
        !validPrice(over) || !validPrice(under)) return null;
    if (!STEPS.includes(step) || total < step * 2 ||
        ![capOver, capUnder].every(n => n === Infinity || Number.isSafeInteger(n) && n >= step)) return null;
    const a = oddsMilli(over), b = oddsMilli(under);
    if (a <= 1000 || b <= 1000 || !Number.isSafeInteger(total * Math.max(a, b))) return null;
    // Solve in whole units of the selected stake increment. Rounding the total
    // or either leg up to the next unit could break a budget or a book's cap.
    const units = Math.floor(total / step);
    const ca = Math.min(units, Math.floor(capOver / step)), cb = Math.min(units, Math.floor(capUnder / step));
    // Once one book caps the smaller return, spend only enough on the other
    // side to reach it. Never push the balance of a budget onto one side.
    const n = Math.min(units, ca + Math.ceil(ca * a / b), cb + Math.ceil(cb * b / a));
    const min = Math.max(1, n - cb), max = Math.min(n - 1, ca);
    if (min > max) return null;
    const clamp = v => Math.max(min, Math.min(max, v));
    const low = clamp(Math.floor(n * b / (a + b))), high = clamp(low + 1);
    const gross = size => Math.min(size * a, (n - size) * b);
    let sa = (gross(high) > gross(low) ? high : low) * step, sb = n * step - sa;
    if (n < units && a - 1000 > 1e6 / (b - 1000) &&
        Math.floor(Math.min(sa * a, sb * b) / 1000) <= sa + sb) {
      const pair = positivePair(n, ca, cb, a, b, step);
      if (pair) { sa = pair[0] * step; sb = pair[1] * step; }
    }
    const used = sa + sb;
    const ra = Math.floor(sa * a / 1000), rb = Math.floor(sb * b / 1000);
    return {a: sa, b: sb, used, spare: total - used, ra, rb, capReduced: n < units, remainder: total % step,
      floor: Math.min(ra, rb) - used, both: ra + rb - used,
      lowPush: rb - sb, highPush: ra - sa};
  }

  function windowOf(low, high) {
    if (!validLine(low) || !validLine(high)) return null;
    const first = Math.floor(low) + 1, last = Math.ceil(high) - 1;
    return first <= last ? {first, last} : null;
  }
  function validModel(q) {
    const m = q.model;
    return !!m?.version && finite(m.at) && m.at > 0 &&
      [m.over, m.under, m.push].every(x => finite(x) && x >= 0 && x <= 1) &&
      Math.abs(m.over + m.under + m.push - 1) <= 0.0002 &&
      (onGrid(q.line) || !m.push) && m.push < 1;
  }
  // Only price an integer interval from coherent no-vig tails of the SAME
  // book at BOTH half steps. A whole line is conditional on no push and is
  // never a substitute. Two unrelated Grader reads cannot supply a PMF.
  function bookWindows(prices, maxVig) {
    const books = new Map(), cache = new Map();
    for (const q of prices) {
      if (!q.base || !q.family || !validLine(q.line) || onGrid(q.line)) continue;
      const metrics = marketWidth(q.over, q.under);
      if (!metrics || metrics.vig < -1e-9 || metrics.vig > maxVig + 1e-9) continue;
      const f = noVig(q.over, q.under, 'multiplicative');
      if (!f) continue;
      if (!books.has(q.base)) books.set(q.base, {family:q.family, label:q.label, tails:new Map()});
      const b = books.get(q.base);
      b.tails.set(q.line, b.tails.has(q.line) || b.family !== q.family ? null : f[0]);
    }
    return (low, high) => {
      const key = low + '|' + high;
      if (cache.has(key)) return cache.get(key);
      const window = windowOf(low, high);
      if (!window) return null;
      const left = window.first - .5, right = window.last + .5;
      const families = new Map(), names = [];
      for (const b of books.values()) {
        const l = b.tails.get(left), r = b.tails.get(right);
        if (!finite(l) || !finite(r) || l < r) continue;
        const prior = onGrid(low) ? b.tails.get(low - .5) : l;
        const after = onGrid(high) ? b.tails.get(high + .5) : r;
        const lp = finite(prior) && prior >= l ? prior - l : null;
        const hp = finite(after) && after <= r ? r - after : null;
        if (!families.has(b.family)) families.set(b.family, []);
        families.get(b.family).push({l,r,lp,hp});
        names.push(b.label);
      }
      if (families.size < MIN_SOURCES) { cache.set(key,null); return null; }
      const groups = [...families.values()];
      const avg = k => groups.some(g => g.some(x => !finite(x[k]))) ? null :
        groups.reduce((s,g) => s + g.reduce((n,x) => n + x[k],0) / g.length,0) / groups.length;
      const l = avg('l'), r = avg('r');
      const result = {p:l-r, below:1-l, above:r, lowPush:avg('lp'), highPush:avg('hp'), names,
        left, right, n:groups.length};
      cache.set(key, result);
      return result;
    };
  }
  function middleNet(book, amount) {
    if (!book || !amount || !finite(book.lowPush) || !finite(book.highPush)) return null;
    // Floor each side's payout first. A push refunds just that leg. A double
    // win includes both returns, so no independent-outcomes assumption is used.
    return amount.ra * (1 - book.below) + amount.rb * (1 - book.above) +
      amount.a * book.lowPush + amount.b * book.highPush - amount.used;
  }
  function valueAt(conditional, price, push, fraction) {
    if (!validPrice(price) || !finite(conditional) || conditional <= 0 || conditional >= 1 ||
        !finite(push) || push < 0 || push >= 1 || !finite(fraction) || fraction < 0 || fraction > 1) return null;
    const edge = conditional * price - 1;
    // A refunded push has zero log growth. The stake fraction therefore uses
    // the win chance conditional on action, while the expected return does not.
    return {ev: edge * (1 - push), fair: conditional, need: 1 / price,
      kelly: Math.max(0, edge / (price - 1)) * fraction};
  }

  function blend(target, prices, required, minSources) {
    const families = new Map(), used = new Set(), sources = [];
    for (const q of prices) {
      if (q.line !== target.line || !q.family || q.family === target.family ||
          q.base === target.base || used.has(q.base) || !positive(q.weight) || !q.fair) continue;
      // Two sites on one feed cannot vote twice. Weight within the feed,
      // then cap the family's total contribution at its largest single weight.
      const f = families.get(q.family) || {over: 0, under: 0, weight: 0, sum: 0};
      f.over += q.weight * q.fair[0]; f.under += q.weight * q.fair[1]; f.sum += q.weight;
      f.weight = Math.max(f.weight, q.weight);
      families.set(q.family, f); used.add(q.base); sources.push(q);
    }
    const missing = required.filter(id => !used.has(id));
    if (missing.length) return {missing};
    if (!MINIMA.includes(minSources) || families.size < minSources || sources.length > MAX_SOURCES) return null;
    let o = 0, u = 0, w = 0;
    for (const family of families.values()) {
      o += family.weight * family.over / family.sum;
      u += family.weight * family.under / family.sum;
      w += family.weight;
    }
    if (!(w > 0)) return null;
    return {over: o / w, under: u / w, n: families.size, sources: sources.map(q => {
      const family = families.get(q.family);
      return {...q, share: family.weight / w * q.weight / family.sum, shared: family.sum > q.weight};
    })};
  }

  // The server has already partitioned each market by sport, event, player,
  // stat, period, lock, participation and overtime. Never join separate markets.
  function booksOf(doc, mode) {
    const books = new Map();
    function add(id, label) {
      const base = baseOf(id);
      if (base && (!books.has(base) || id === base)) books.set(base, label || id);
    }
    for (const sport of Object.values(doc?.sports || {})) {
      if (mode === 'arb') for (const b of array(sport.arb_books)) add(b.id, b.label);
      for (const [id, b] of Object.entries(sport.pricing?.books || {})) add(id, b.label);
      if (mode === 'arb') for (const r of array(sport.arbitrage)) {
        for (const l of array(r.legs)) if (l.kind === 'sportsbook' && !l.flags?.length) add(l.book, l.book_label);
      }
    }
    return books;
  }
  function folded(v) {
    return String(v || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  }
  function matches(filters, m, legs) {
    if (filters.stat && filters.stat !== 'all' && m.stat_label !== filters.stat) return false;
    if (filters.book && filters.book !== 'all' && !legs.some(x => x.book === filters.book)) return false;
    if (filters.side && filters.side !== 'all' && !legs.some(x => x.side === filters.side)) return false;
    if (filters.q) {
      const text = folded([m.player, m.team, m.event, m.stat_label, ...legs.map(l => l.label)].join(' '));
      if (!folded(filters.q).split(/\s+/).every(w => text.includes(w))) return false;
    }
    return true;
  }
  const earliest = (n, limit) => positive(Number(n)) ? Math.min(Number(n), limit) : limit;
  const timestamp = t => typeof t === 'number' ? t * 1000 : typeof t === 'string' ? Date.parse(t) : NaN;
  function evaluate(ctx, pane, prefs, now, filterBook = '', sort = '', budget = ctx.filters?.stake) {
    const {doc, filters = {}} = ctx;
    const pair = pane !== 'ev';
    if (ctx.doc?.method?.worksheets?.[pane] === false) return {rows:[], next:Infinity, why:[], supported:false};
    const required = Object.keys(prefs.books).filter(k => {
      const r = rowPrefs(prefs, k);
      return r.use && r.role === 'required';
    });
    const rows = [], why = new Set(), cache = new Map();
    if (!positive(now)) return {rows, next: Infinity, why: ['The current time could not be verified. Refresh prices to try again.'], trimmed: false, supported: true};
    let next = Infinity, trimmed = false, supported = false, candidates = 0, matched = 0;
    const lifetime = earliest(filters.fresh, pair ? earliest(doc?.method?.arb_max_age_s, 300) : earliest(doc?.method?.ev_stale_s, 1800));
    const maxVig = Math.min(Number(prefs.maxVig) / 100, earliest(doc?.method?.wide_overround, .08));
    const threshold = Math.max(prefs.minEV === '' ? -Infinity : Number(prefs.minEV) / 100,
      positive(Number(filters.minEv)) ? Number(filters.minEv) : -Infinity);
    function current(l) {
      const t = timestamp(l.seen_at);
      const end = Math.min(t + lifetime * 1000, l.expires_at == null ? Infinity : timestamp(l.expires_at));
      if (!finite(t) || t > now || !(now < end)) {
        why.add('Quotes are missing a valid time or have expired.'); return false;
      }
      next = Math.min(next, end);
      if (!filters.alt && l.line_type === 'alternate') { why.add('Alternate lines are off.'); return false; }
      if (!rowPrefs(prefs, baseOf(l.book)).use) { why.add('A book is switched off in My books.'); return false; }
      return true;
    }
    function upcoming(m) {
      const t = Math.min(timestamp(m.start_utc), timestamp(m.lock_utc || m.start_utc),
        m.expires_at == null ? Infinity : timestamp(m.expires_at),
        m.consensus_until == null ? Infinity : timestamp(m.consensus_until));
      if (!finite(t) || t <= now) { why.add('A start time is missing or the market has locked.'); return false; }
      next = Math.min(next, t);
      return true;
    }
    function checkedModel(q) {
      const model = q.model;
      if (!model) return q;
      if (q.price_read === 'changed' || !validModel(q) || model.at * 1000 > now ||
          !Number.isSafeInteger(model.until) || model.until <= now) return {...q, model:null};
      next = Math.min(next,model.until);
      return q;
    }
    function include(m, legs) {
      candidates++;
      if (!matches(filters, m, legs) || filterBook && !legs.some(l => l.base === filterBook)) return false;
      matched++;
      return true;
    }
    for (const [sport, data] of Object.entries(doc?.sports || {})) {
      if (filters.league && filters.league !== 'all' && sport !== filters.league) continue;
      if (pane === 'arb') {
        supported = true;
        for (const m of array(data.arbitrage)) {
          const legs = array(m.legs);
          if (m.reference_only || m.flags?.length || !validLine(m.line) || !upcoming(m) || legs.length !== 2 ||
              m.independent_books !== 2 || new Set(array(m.families)).size !== 2 || m.one_book) continue;
          const over = legs.find(l => l.side === 'over'), under = legs.find(l => l.side === 'under');
          const quote = l => own(l, 'quote_odds') ? l.quote_odds : l.odds;
          if (!over || !under || baseOf(over.book) === baseOf(under.book) ||
              !legs.every(l => l.book && l.kind === 'sportsbook' && !l.flags?.length && validPrice(l.odds) &&
                validPrice(quote(l)) && Math.abs(quote(l) - l.odds) <= .000500001 && current(l)) ||
              1 / quote(over) + 1 / quote(under) >= 1) continue;
          const adapt = l => ({...l, odds: quote(l), base: baseOf(l.book), label: l.book_label || l.book, line: m.line});
          const a = adapt(over), b = adapt(under);
          if (include(m, [a, b])) rows.push({sport, m:checkedModel(m), a, b, margin: 1 / (1 / a.odds + 1 / b.odds) - 1});
        }
        continue;
      }
      const src = data.pricing;
      if (!src) continue;
      supported = true; trimmed ||= !!src.trimmed;
      for (const gap of array(src.gaps)) {
        const message = {one_sided: 'A price is missing one side.', expired: 'No current two-sided quote for a book.',
          conflicting_price: 'Two readings of the same book disagree at the same time.',
          refund_unknown: 'A whole line lacks a confirmed refund rule.'}[gap];
        if (message) why.add(message);
      }
      for (const m of array(src.markets)) {
        if (!upcoming(m)) continue;
        const prices = [];
        for (const quote of array(m.quotes)) {
          if (!own(src.books, quote.book) || !validPrice(quote.over) || !validPrice(quote.under) ||
              !validLine(quote.line) || !current(quote)) continue;
          const b = src.books[quote.book];
          if (!b.family || !b.base || b.base !== baseOf(quote.book) || (onGrid(quote.line) && !b.refund)) continue;
          const q = {...quote, ...b, age: now - timestamp(quote.seen_at)};
          if (pane === 'ev') {
            q.metrics = marketWidth(q.over, q.under);
            const cfg = rowPrefs(prefs, b.base);
            const ttl = earliest(src.source_max_age_s, 600) * 1000;
            if (cfg.role !== 'off' && positive(Number(cfg.weight))) {
              if (q.age >= ttl) why.add('A comparison price is older than the source limit.');
              else if (q.metrics.vig > maxVig + 1e-12) why.add('A source exceeds the vig limit.');
              else if (prefs.minWidth !== '' && q.metrics.width < Number(prefs.minWidth)) why.add('A source is below the minimum width.');
              else if (prefs.maxWidth !== '' && q.metrics.width > Number(prefs.maxWidth)) why.add('A source exceeds the width limit.');
              else {
                const key = q.over + '|' + q.under;
                if (!cache.has(key)) cache.set(key, noVig(q.over, q.under, prefs.method));
                q.fair = cache.get(key); q.weight = Number(cfg.weight);
                if (!q.fair) why.add('The selected method cannot price that book.');
                next = Math.min(next, timestamp(q.seen_at) + ttl);
              }
            }
          }
          prices.push(checkedModel(q));
        }
        if (pane === 'middles') {
          const windowPrices = bookWindows(prices, earliest(doc?.method?.wide_overround,.08));
          const total = cents(budget);
          for (const left of prices) for (const right of prices) {
            if (left.line >= right.line || left.base === right.base || left.family === right.family) continue;
            const window = windowOf(left.line, right.line);
            if (!window) { why.add('There is no whole result strictly between two lines.'); continue; }
            const a = {...left, odds: left.over, side: 'over'}, b = {...right, odds: right.under, side: 'under'};
            if (!include(m, [a, b])) continue;
            const book = windowPrices(left.line,right.line);
            const amount = split(total,a.odds,b.odds,capOf(rowPrefs(prefs,a.base).cap),capOf(rowPrefs(prefs,b.base).cap),prefs.step);
            const expected = middleNet(book,amount);
            const gap = b.line - a.line;
            rows.push({sport, m, a, b, window, book, expected, amount, gap, gapRate:a.line > 0 ? gap / a.line : null,
              margin:1 / (1 / a.odds + 1 / b.odds) - 1});
          }
        } else {
          for (const q of prices) {
            if (onGrid(q.line) && !validModel(q)) { why.add('A whole line lacks a released push chance.'); continue; }
            const blendPrice = blend(q, prices, required, Number(prefs.minSources));
            if (blendPrice?.missing) {
              const labels = blendPrice.missing.map(id => Object.values(src.books).find(b => b.base === id)?.label || id);
              why.add('A required source is unavailable on this line or shares the target feed (' + labels.join(', ') + ').');
              continue;
            }
            if (!blendPrice) {
              why.add('At least two independent sources must price this exact line after excluding the target book.');
              continue;
            }
            for (const side of ['over', 'under']) {
              const target = {...q, side, odds: q[side]};
              if (!include(m, [target])) continue;
              const push = onGrid(q.line) ? q.model.push : 0;
              const value = valueAt(blendPrice[side], target.odds, push, Number(prefs.kelly));
              if (!value || value.ev < threshold || value.kelly < Number(prefs.minKelly) / 100) continue;
              const agrees = value.ev > 0 && validModel(q) && q.model.side === side && q.model[side] * target.odds + push > 1;
              rows.push({sport, m, target, value, blend: blendPrice, agrees, push});
            }
          }
        }
      }
    }
    const newest = r => pair ? Math.min(timestamp(r.a.seen_at), timestamp(r.b.seen_at)) : timestamp(r.target.seen_at);
    const selector = sort || filters.sort;
    rows.sort((x, y) => {
      if (selector === 'fresh') return newest(y) - newest(x);
      if (pane === 'ev') {
        if (selector === 'chance') return y.value.fair - x.value.fair;
        if (selector === 'kelly') return y.value.kelly - x.value.kelly;
        if (selector === 'width') return x.target.metrics.width - y.target.metrics.width;
        return y.value.ev - x.value.ev;
      }
      if (selector === 'start') return timestamp(x.m.start_utc) - timestamp(y.m.start_utc);
      if (pane === 'middles' && selector === 'chance') return (y.book?.p ?? -1) - (x.book?.p ?? -1) || y.margin - x.margin;
      if (pane === 'middles' && selector === 'ev') return (y.expected ?? -Infinity) - (x.expected ?? -Infinity) || y.margin - x.margin;
      if (pane === 'middles' && selector === 'gap') return y.gap - x.gap;
      if (pane === 'middles' && selector === 'gapRate') return (y.gapRate ?? -1) - (x.gapRate ?? -1);
      if (pane === 'middles' && selector === 'window') return y.window.last - y.window.first - (x.window.last - x.window.first);
      return y.margin - x.margin;
    });
    if (candidates > 0 && !matched) why.add('Change the sport, book, side or search filter to see available prices.');
    else if (matched && !rows.length) why.add('Lower your expected return or Kelly minimum to see more prices.');
    if (pane === 'middles' && rows.length > MIDDLE_LIMIT) { rows.length = MIDDLE_LIMIT; trimmed = true; }
    return {rows, next, why: [...why], trimmed, supported};
  }

  const esc = t => String(t ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const pct = x => finite(x) ? (x * 100).toFixed(2) + '%' : '—';
  const pct1 = x => finite(x) ? (x * 100).toFixed(1) + '%' : '—';
  const dollars = n => finite(n) ? (n < 0 ? '−' : '') + '$' + (Math.abs(n) / 100).toFixed(2) : '—';
  const delta = x => (x > 0 ? '+' : '') + pct(x);
  const net = x => (x > 0 ? '+' : '') + dollars(x);
  const sign = x => x > 0 ? 'pg-positive' : x < 0 ? 'pg-negative' : '';
  const stamp = t => new Date(timestamp(t)).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit', second: '2-digit'});
  const sideName = s => s === 'over' ? 'Over' : 'Under';
  const oddsText = d => {
    const us = d >= 2 ? '+' + Math.round((d - 1) * 100) : '−' + Math.round(100 / (d - 1));
    return us + ' · ' + d.toFixed(3);
  };
  const metric = (key, v, tone = '') => `<div><dt>${esc(key)}</dt><dd class="${tone}">${esc(v)}</dd></div>`;
  const list = (key, current, options, label) => `<label>${esc(label)}<select data-pg-field="${key}">${options.map(([id, text]) =>
    `<option value="${esc(id)}"${String(id) === String(current) ? ' selected' : ''}>${esc(text)}</option>`).join('')}</select></label>`;
  const input = (key, current, label, placeholder, extra = '') =>
    `<label>${esc(label)}<input data-pg-field="${key}" type="text" inputmode="decimal" maxlength="9" autocomplete="off" value="${esc(current)}" placeholder="${esc(placeholder)}" ${extra}></label>`;

  function readPrefs(key) {
    const p = defaults();
    if (!key) return p;
    try {
      const d = JSON.parse(root.localStorage.getItem(key) || 'null');
      if (!d || typeof d !== 'object') return p;
      if (own(METHODS, d.method)) p.method = d.method;
      if (MINIMA.includes(d.minSources)) p.minSources = d.minSources;
      if ([0, 0.1, 0.25, 0.5, 0.75, 1].includes(d.kelly)) p.kelly = d.kelly;
      if (STEPS.includes(d.step)) p.step = d.step;
      for (const k of ['maxVig', 'minWidth', 'maxWidth', 'minEV', 'minKelly']) {
        if (d[k] !== undefined && validField(k, String(d[k]))) p[k] = d[k];
      }
      for (const [id, r] of Object.entries(d.books || {}).slice(0, 128)) {
        if (!/^[a-z0-9_-]{1,80}$/.test(id) || !r || !['off', 'optional', 'required'].includes(r.role) ||
            typeof r.use !== 'boolean') continue;
        // Never discard an opt-out or turn a corrupt cap into an unlimited stake.
        const cap = validField('cap', String(r.cap)) ? String(r.cap) : '0';
        const ok = validField('weight', String(r.weight));
        p.books[id] = {use: r.use && ok, role: r.role, weight: ok ? Number(r.weight) : 1, cap};
      }
    } catch (_) { /* Storage may be unavailable in a private session. */ }
    return p;
  }
  function validField(k, raw) {
    if (['cap', 'bankroll', 'total'].includes(k)) {
      if (!raw && k !== 'total') return true;
      const n = cents(raw);
      return n !== null && n >= (k === 'cap' ? 0 : k === 'total' ? 2 : 1);
    }
    if (!raw) return ['minWidth', 'maxWidth', 'minEV', 'minKelly'].includes(k);
    if (!/^(?:\d{1,6}(?:\.\d{0,2})?|\.\d{1,2})$/.test(raw)) return false;
    const v = Number(raw);
    if (k === 'weight') return v <= 100;
    if (k === 'maxVig') return v <= 8;
    if (k === 'minKelly') return v <= 100;
    return v <= 100000;
  }

  let prefs, prefsKey, active, pendingMiddle = false;
  const panes = {ev: 'Advanced EV', arb: 'Stake calculator', middles: 'Middles'};
  function resetBooks(v) {
    v.books = booksOf(v.ctx.doc, v.ctx.mode);
    // Keep an absent required source visible, with a way to remove it. It must
    // never silently stop being required on the next board refresh.
    v.options = new Map(v.books);
    for (const [id, b] of Object.entries(prefs.books)) {
      if (!v.options.has(id) && b.use && b.role === 'required' && v.ctx.mode === 'ev') v.options.set(id, id + ' · unavailable');
    }
    if (v.target && !v.books.has(v.target)) v.target = '';
    return JSON.stringify([...v.options]);
  }
  function myBooks(v) {
    const value = v.pane === 'ev';
    const rows = [...v.options].map(([id, label]) => {
      const cfg = rowPrefs(prefs, id), blocked = cfg.use ? '' : ' disabled';
      return `<fieldset class="pg-book" data-pg-book="${esc(id)}"><legend>${esc(label)}</legend>
        <label class="pg-enable"><input type="checkbox" data-pg-field="use" aria-label="Use ${esc(label)}"${cfg.use ? ' checked' : ''}>Use</label>
        ${value ? `<label>Fair source<select data-pg-field="role" aria-label="${esc(label)} as fair source"${blocked}>
        ${['optional', 'required', 'off'].map(role => `<option value="${role}"${role === cfg.role ? ' selected' : ''}>${role[0].toUpperCase() + role.slice(1)}</option>`).join('')}</select></label>
        ${input('weight', cfg.weight, 'Weight', '1', `aria-label="${esc(label)} weight"${!cfg.use || cfg.role === 'off' ? ' disabled' : ''}`)}` : ''}
        ${input('cap', cfg.cap, 'Cap ($)', 'None', `aria-label="${esc(label)} stake cap"${blocked}`)}
      </fieldset>`;
    });
    return `<details class="pg-my-books"${v.booksOpen ? ' open' : ''}><summary>My books <span>${v.books.size} available</span></summary>
      <div class="pg-book-settings">
        <p>Choose the books available to you. The feeds don’t verify your location or account limits. A blank cap applies no limit, and zero allows no stake.</p>
        ${value ? '<p>Choose up to six fair sources. A required book needs both sides at the exact line. Zero weight keeps a book as a target only. Prices on one feed share a weighted average and count once at the highest weight. The target’s feed is excluded.</p>' : ''}
        <div class="pg-book-grid">${rows.join('') || '<p>No eligible sportsbook quotes in this snapshot.</p>'}</div>
        ${value && !v.books.has('pinnacle') ? '<p>Pinnacle needs eligible quotes and verified settlement rules before it can be used here.</p>' : ''}
      </div></details>`;
  }
  function controls(v) {
    const pair = v.pane !== 'ev', mid = v.pane === 'middles';
    const targetTabs = !pair && v.books.size ? `<div class="pg-targets" role="group" aria-label="Price to compare">
      ${[['', 'All books'], ...v.books].map(([id, label]) => `<button type="button" data-pg-target="${esc(id)}" aria-pressed="${v.target === id}">${esc(label)}</button>`).join('')}</div>` : '';
    const sortOpts = mid ? [['', 'Board order'], ['ev', 'Expected net'], ['chance', 'Books’ window chance'], ['window', 'Widest window'],
      ['gap', 'Largest line gap'], ['gapRate', 'Gap percentage'], ['start', 'Earliest start'], ['margin', 'Outside return'], ['fresh', 'Latest prices']]
      : pair ? [['', 'Board order'], ['margin', 'Highest return'], ['start', 'Earliest start'], ['fresh', 'Latest prices']]
        : [['', 'Board order'], ['ev', 'Expected return'], ['kelly', 'Kelly size'], ['width', 'Narrowest width'], ['chance', 'Fair chance'], ['fresh', 'Latest prices']];
    const fields = pair ? input('total', v.total, 'Total budget ($)', 'Enter total') +
      list('step', prefs.step, STEPS.map(n => [n, dollars(n)]), 'Stake increment') :
      list('method', prefs.method, Object.entries(METHODS), 'Remove the vig') +
      list('minSources', prefs.minSources, MINIMA.map(n => [n, String(n)]), 'Minimum sources') +
      input('maxVig', prefs.maxVig, 'Max source vig (%)', '0 to 8') +
      input('minEV', prefs.minEV, 'Min EV (%)', 'Any') +
      input('minWidth', prefs.minWidth, 'Min width (¢)', 'Any') +
      input('maxWidth', prefs.maxWidth, 'Max width (¢)', 'Any') +
      list('kelly', prefs.kelly, [0, 0.1, 0.25, 0.5, 0.75, 1].map(n => [n, n ? n + '×' : 'Off']), 'Kelly multiplier') +
      input('bankroll', v.bankroll, 'Bankroll ($)', 'Optional') +
      input('minKelly', prefs.minKelly, 'Min Kelly (%)', 'Any');
    const about = mid ? 'The lower Over and higher Under both win only inside the window. Either outside result can lose money.'
      : pair ? 'Split one budget between two fresh prices on the same line. Amounts use whole cents. A push or void can return the stakes.'
        : 'Compare the target book against independent two-sided prices at the same line. The target’s own feed never counts as a source.';
    const close = '<button type="button" data-pg-action="close" aria-label="Close price research">Close</button>';
    const header = v.sheet ? `<div class="pg-sheet-bar"><h4>Advanced EV</h4>
      <button type="button" data-pg-action="prices">Prices</button>${close}</div>` : '';
    return `${header}<div class="pg-intro"><p>${about}</p>${v.sheet ? '' : close}</div>
      ${targetTabs}${pair ? '<div class="pg-pair-controls">' : ''}
      <div class="pg-fields${pair ? ' pg-budget' : ''}">${fields}${pair ? '' : list('sort', v.sort, sortOpts, 'Sort by')}</div>
      ${pair ? `<div class="pg-pair-sort">${list('sort', v.sort, sortOpts, 'Sort by')}</div></div>` : ''}
      ${myBooks(v)}
      <div class="pg-commit"><button type="button" data-pg-action="save">Save settings</button><button type="button" data-pg-action="reset">Reset</button>
      <span class="pg-note" role="status"></span></div>
      <p class="pg-warning" role="alert" hidden></p>
      <div class="pg-readout"></div>`;
  }

  function identity(v, r) {
    const m = r.m;
    return `<div class="pg-identity"><h4>${esc(m.player || 'Player name unavailable')}</h4>
      <span>${esc([v.ctx.sports?.[r.sport] || r.sport.toUpperCase(), m.stat_label || m.stat, m.period_label || m.period].filter(Boolean).join(' · '))}</span>
      <small>${esc([m.event, new Date(timestamp(m.start_utc)).toLocaleString([], {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'})].filter(Boolean).join(' · '))}</small></div>`;
  }
  function origin(q) {
    const line = q.line_type === 'standard' ? 'Main line' : q.line_type === 'alternate' ? 'Alternate line' : 'Line type unlisted';
    const update = q.price_read === 'changed' ? 'Price changed since board' : q.price_read === 'confirmed' ? 'Price rechecked' : '';
    const via = q.via && !String(q.label).includes(q.via) ? q.via : '';
    return [line, via, update].filter(Boolean).join(' · ');
  }
  function sidePrice(l, stake, gross, cap) {
    const applied = oddsMilli(l.odds) / 1000;
    const time = new Date(timestamp(l.seen_at));
    const brief = time.toLocaleTimeString([], {hour:'numeric', minute:'2-digit'});
    return `<div class="pg-side"><b>${sideName(l.side)} ${esc(l.line)}</b>
      <span>${esc(l.label)}</span><strong title="Quoted decimal price ${esc(l.odds)}">${esc(oddsText(l.odds))}</strong>
      <small>${esc(origin(l))} · <time datetime="${time.toISOString()}" title="Read ${esc(stamp(l.seen_at))}">${esc(brief)}</time></small>
      ${applied !== l.odds ? `<small>Using ${applied.toFixed(3)} for stakes</small>` : ''}
      ${stake == null ? '' : `<div class="pg-stake"><span>Stake</span><b>${dollars(stake)}</b></div><div class="pg-stake"><span>Returns</span><b>${dollars(gross)}</b></div>`}
      ${finite(cap) ? `<small>Your cap ${dollars(cap)}</small>` : ''}</div>`;
  }
  function graderContext(q) {
    const m = q?.model;
    if (!m || !validModel(q) || !['over','under'].includes(m.side) || !finite(m.printed) ||
        m.printed < 0 || m.printed > 1 || !m.source) return '';
    const label = ['A','B','C','Lean'].includes(m.grade) ? ' · ' + m.grade : '';
    const units = finite(m.units) && m.units > 0 ? ' · Grader stake ' + m.units + 'U' : '';
    return `<p class="pg-model">Grader · ${esc(m.source)} · ${sideName(m.side)} ${esc(q.line)} <strong>${pct1(m.printed)}${label}</strong>${units}</p>`;
  }

  function windowBand(r, range) {
    const b = r.book;
    const labels = `<div class="pg-window-labels"><span>Over ${r.a.line}</span><strong>Both win ${range}</strong><span>Under ${r.b.line}</span></div>`;
    if (!b) return `<div class="pg-window">${labels}<small>Two independent books need current prices on both boundaries for an estimate.</small></div>`;
    const strip = `<div class="pg-strip" aria-hidden="true">
      <i style="flex:${b.below}"></i><i style="flex:${b.p}"></i><i style="flex:${b.above}"></i></div>`;
    const detail = `<div class="pg-window-labels"><span>Below ${pct1(b.below)}</span><strong>${pct1(b.p)}</strong><span>Above ${pct1(b.above)}</span></div>`;
    return `<div class="pg-window">${labels}${strip}${detail}
      <small>Books’ window chance · ${esc(b.names.join(' + '))}</small>
      <details class="pg-evidence"><summary>How this window is priced</summary>
        <p>Each book prices ${b.left} and ${b.right}. The difference between the two Over chances after removing the margin gives the window chance. Each independent source counts once.</p>
        ${r.amount && r.expected == null ? '<p>A refund can change the total. The prices needed to estimate a push are missing.</p>' : ''}
      </details></div>`;
  }
  function valueCard(v, r) {
    const q = r.target, value = r.value;
    const cap = capOf(rowPrefs(prefs, q.base).cap);
    const bankroll = cents(v.bankroll);
    const ideal = bankroll ? Math.floor(bankroll * value.kelly) : null;
    const amount = ideal == null ? null : Math.min(ideal, cap);
    const badge = r.agrees ? '<span class="pg-agree">Grader and books agree</span>' : '';
    const prices = r.blend.sources.map(x =>
      `<li><div><b>${esc(x.label)}</b><small>${esc(x.weight)}× · ${pct(x.share)} of blend</small></div>
        <div><b>${pct1(x.fair[q.side === 'over' ? 0 : 1])}</b><small>Vig ${pct(x.metrics.vig)} · ${esc(x.metrics.width)}¢</small></div>
        <small>${esc(origin(x))} · ${esc(stamp(x.seen_at))}${x.shared ? ' · Shared feed' : ''}</small>
        <small>Over ${esc(oddsText(x.over))} · Under ${esc(oddsText(x.under))}</small></li>`).join('');
    return `<article class="pg-result"><div class="pg-cardtop">${identity(v, r)}
      <div class="pg-feature"><span>EV</span><strong class="${sign(value.ev)}">${delta(value.ev)}</strong></div></div>
      <div class="pg-badges">${badge}</div>
      <div class="pg-target"><b>${sideName(q.side)} ${esc(q.line)} · ${esc(q.label)}${q.line_type === 'alternate' ? ' · Alternate' : ''}</b><span title="Decimal price ${esc(q.odds)}">${esc(oddsText(q.odds))}</span></div>
      ${graderContext(q)}
      <dl class="pg-metrics">${metric('Fair chance', pct1(value.fair))}${metric('Needs', pct1(value.need))}${metric('Fair odds', oddsText(1 / value.fair))}
        ${metric('Vig', pct(q.metrics.vig))}${metric('Width', q.metrics.width + '¢')}
        ${metric('Kelly ' + prefs.kelly + '×', pct(value.kelly))}</dl>
      ${amount == null ? '' : `<p>Kelly at your settings <b>${dollars(amount)}</b>${ideal > cap ? ' · capped at your limit' : ''}</p>`}
      ${onGrid(q.line) ? `<p>Push ${pct1(r.push)}. Fair chance and break-even exclude pushes. EV includes the refund.</p>` : ''}
      <details class="pg-evidence"><summary>${r.blend.n} independent ${r.blend.n === 1 ? 'source' : 'sources'} · ${esc(METHODS[prefs.method])}</summary>
      <p>${esc(q.label)} · ${esc(origin(q))} · ${esc(stamp(q.seen_at))}. All sources quote ${esc(q.line)}.</p><ul>${prices}</ul></details></article>`;
  }
  function pairCard(v, r) {
    const a = r.a, b = r.b, middle = !!r.window;
    const ca = capOf(rowPrefs(prefs, a.base).cap), cb = capOf(rowPrefs(prefs, b.base).cap);
    const amount = middle ? r.amount : split(cents(v.total), a.odds, b.odds, ca, cb, prefs.step);
    const limits = amount?.capReduced ? [[a,ca,amount.a],[b,cb,amount.b]]
      .filter(([,cap,stake]) => finite(cap) && stake + prefs.step > cap)
      .map(([q,cap]) => esc(q.label) + ' ' + dollars(cap)).join(' and ') : '';
    const range = middle && (r.window.first === r.window.last ? String(r.window.first) : r.window.first + '–' + r.window.last);
    const figure = middle ? (finite(r.expected) ? net(Math.round(r.expected)) : range) : amount ? net(amount.floor) : '—';
    const badge = middle ? (finite(r.expected) ? 'Expected net' : 'Both win at') : 'Lower net';
    const endpoint = middle && amount ? [onGrid(a.line) ? 'At ' + a.line + ', Over pushes · ' + net(amount.lowPush) : '',
      onGrid(b.line) ? 'At ' + b.line + ', Under pushes · ' + net(amount.highPush) : ''].filter(Boolean) : [];
    return `<article class="pg-result"><div class="pg-cardtop">${identity(v, r)}
      <div class="pg-feature"><span>${badge}</span><strong class="${!middle && amount ? sign(amount.floor) : ''}">${esc(figure)}</strong></div></div>
      ${middle ? windowBand(r,range) : graderContext(r.m)}
      <div class="pg-sides">${sidePrice(a, amount?.a, amount?.ra, ca)}${sidePrice(b, amount?.b, amount?.rb, cb)}</div>
      ${amount ? `<dl class="pg-metrics">${metric('Total', dollars(amount.used))}
        ${middle ? metric('Both win', net(amount.both), sign(amount.both)) +
          (finite(r.expected) ? metric('EV at stake', delta(r.expected / amount.used), sign(r.expected)) : metric('Line gap', r.gap))
          : metric('Lower return', dollars(Math.min(amount.ra, amount.rb))) + metric('Net rate', delta(amount.floor / amount.used), sign(amount.floor))}
        ${middle ? metric('Below ' + a.line, net(amount.rb - amount.used), sign(amount.rb - amount.used))
          + metric('Above ' + b.line, net(amount.ra - amount.used), sign(amount.ra - amount.used)) : ''}
        ${amount.spare > 0 ? metric('Unused', dollars(amount.spare)) : ''}</dl>
        ${amount.capReduced ? `<p>Scaled to your ${limits || 'book'} limit. The remaining budget stays unused.</p>` : ''}
        ${amount.remainder ? `<p>${dollars(amount.remainder)} of the budget is below the ${dollars(prefs.step)} increment.</p>` : ''}
        ${!middle && amount.floor <= 0 ? '<p>There is no positive margin at this amount after rounding.</p>' : ''}
        ${!middle && onGrid(a.line) ? `<p>At ${esc(a.line)} both stakes are refunded. Net $0.00.</p>` : ''}
        ${endpoint.map(t => `<p>${esc(t)}</p>`).join('')}`
        : ca === 0 || cb === 0 ? `<p>Zero stake cap on ${esc([ca === 0 ? a.label : '', cb === 0 ? b.label : ''].filter(Boolean).join(' and '))}. This pair needs both stakes.</p>`
        : Math.min(ca, cb) < prefs.step ? `<p>A book’s cap is below the ${dollars(prefs.step)} stake increment.</p>`
        : '<p>A positive stake on both sides is required. Check your caps and budget.</p>'}
      </article>`;
  }

  function emptyState(v, result) {
    const fallback = v.pane === 'middles' ? 'Need a lower Over and higher Under from different feeds, with matching settlement rules, current two-sided prices and at least one whole result between them.'
      : v.pane === 'arb' ? 'The current board has no eligible same-line pair with a positive margin. Both books must have fresh prices and matching settlement rules.'
        : 'Need a target sportsbook and ' + prefs.minSources + ' other independent ' + (Number(prefs.minSources) === 1 ? 'source' : 'sources') + ' with both sides on the same line.';
    const text = !result.supported ? 'This snapshot has no compatible pricing details for the selected sport. Refresh prices for the latest coverage.' : fallback;
    return `<div class="pg-empty"><b>No matching ${v.pane === 'middles' ? 'windows' : v.pane === 'ev' ? 'values' : 'pairs'}</b>
      <p>${esc(text)}</p>${result.why.length ? `<ul>${result.why.map(msg => `<li>${esc(msg)}</li>`).join('')}</ul>` : ''}</div>`;
  }
  function inputError(v) {
    const errors = new Set();
    for (const el of v.body.querySelectorAll('input[type="text"][data-pg-field]')) {
      const ok = el.disabled || validField(el.dataset.pgField, el.value.trim());
      el.setAttribute('aria-invalid', String(!ok));
      if (!ok) errors.add({
        total: 'Enter a budget from $0.02 to $100,000.',
        bankroll: 'Enter a bankroll from $0.01 to $100,000 or clear it.',
        cap: 'In My books, enter a cap from $0 to $100,000 or clear it.',
        weight: 'In My books, use a weight from 0 to 100.',
        maxVig: 'Set maximum vig from 0% to 8%.',
        minKelly: 'Set minimum Kelly from 0% to 100% or clear it.',
        minWidth: 'Enter a nonnegative width up to 100,000¢ or clear it.',
        maxWidth: 'Enter a nonnegative width up to 100,000¢ or clear it.',
        minEV: 'Enter a nonnegative minimum EV up to 100,000% or clear it.'
      }[el.dataset.pgField]);
    }
    if (errors.size) return [...errors].join(' ') + ' Use up to two decimal places.';
    if (v.pane !== 'ev' && cents(v.total) < 2 * prefs.step)
      return 'Two stakes at this increment need a budget of at least ' + dollars(2 * prefs.step) + '.';
    if (v.pane === 'ev') {
      if (prefs.minWidth !== '' && prefs.maxWidth !== '' && Number(prefs.minWidth) > Number(prefs.maxWidth)) {
        v.body.querySelector('[data-pg-field="minWidth"]').setAttribute('aria-invalid', 'true');
        return 'Minimum width cannot exceed maximum width.';
      }
      let count = 0;
      for (const [id, name] of v.options) {
        const cfg = rowPrefs(prefs, id);
        if (!cfg.use || cfg.role === 'off') continue;
        if (Number(cfg.weight) > 0) count++;
        else if (cfg.role === 'required') return 'Give ' + name + ' a positive weight or change its required source setting.';
      }
      if (count > MAX_SOURCES) return 'Choose up to six fair sources under My books. Set other sources to Off to keep them as target books.';
    }
    return '';
  }
  function repaint(v) {
    clearTimeout(v.timer);
    if (!v.pane || !v.outer.isConnected) return;
    const warning = v.body.querySelector('.pg-warning'), error = inputError(v);
    warning.hidden = !error; warning.textContent = error;
    const box = v.body.querySelector('.pg-readout');
    if (error) { box.replaceChildren(); return; }
    if (v.ctx.error || !v.ctx.doc || v.ctx.loading) {
      box.innerHTML = v.ctx.error ? '<p role="status">Prices could not be checked. Use Refresh prices to try again.</p>'
        : '<p role="status">Checking prices…</p>';
      return;
    }
    const now = typeof v.ctx.serverNow === 'function' ? v.ctx.serverNow() : Date.now();
    const result = evaluate(v.ctx, v.pane, prefs, now, v.target, v.sort, v.total);
    const count = result.rows.length, last = Math.max(0, Math.ceil(count / PER_PAGE) - 1);
    v.page = Math.min(v.page, last);
    const step = v.page * PER_PAGE;
    const page = result.rows.slice(step, step + PER_PAGE);
    const pagers = !last ? '' : `<nav aria-label="Price research pages"><button type="button" data-pg-action="previous"${v.page ? '' : ' disabled'}>Previous</button>
      <span>${v.page + 1} / ${last + 1}</span><button type="button" data-pg-action="next"${v.page === last ? ' disabled' : ''}>Next</button></nav>`;
    const foot = v.pane === 'ev' ? 'EV is the estimated net return per dollar at the quoted price. Vig is the excess implied probability. Width is the American price gap in cents. Kelly size is shown for one price at a time.'
      : 'Each pair is a separate scenario. Returns use decimal prices rounded down to three places, then pay down to the cent. A void can change the outcome.';
    const previous = new Set([...box.querySelectorAll('.pg-evidence[open]')].map(el => el.closest('[data-pg-key]').dataset.pgKey));
    const rows = page.map(r => {
      const k = JSON.stringify([r.sport, r.m.player, r.m.event, r.m.stat, r.m.period, r.m.start_utc, r.target?.book, r.target?.line, r.target?.side,
        r.a?.book, r.a?.line, r.b?.book, r.b?.line]);
      return `<div data-pg-key="${esc(k)}">${v.pane === 'ev' ? valueCard(v, r) : pairCard(v, r)}</div>`;
    }).join('');
    box.innerHTML = `<div class="pg-count" role="status">${count ? `${step + 1}–${step + page.length} of ${count} ${v.pane === 'middles' ? 'windows' : v.pane === 'ev' ? 'prices' : 'pairs'}` : ''}
      ${result.trimmed ? ' · Limited to the highest-coverage markets in this snapshot' : ''}</div>
      ${count ? `<div class="pg-results">${rows}</div>${pagers}` : emptyState(v, result)}<p class="pg-foot">${foot} Worksheet settings do not change slip amounts or place wagers.</p>`;
    for (const el of box.querySelectorAll('.pg-evidence')) if (previous.has(el.closest('[data-pg-key]').dataset.pgKey)) el.open = true;
    if (finite(result.next)) {
      v.timer = setTimeout(() => {
        if (v === active && v.outer.isConnected) repaint(v);
      }, Math.max(60, Math.ceil(result.next - now)));
    }
  }

  function display(v, pane) {
    if (pane && !v.tabs.includes(pane)) return;
    clearTimeout(v.timer);
    if (v.pane !== pane) { v.page = 0; v.sort = ''; }
    v.pane = pane;
    v.outer.dataset.worksheet = pane;
    for (const el of v.outer.querySelectorAll('[data-pg-pane]')) el.setAttribute('aria-expanded', String(el.dataset.pgPane === pane));
    // Use the native top layer for a narrow EV worksheet. Focus and escape
    // stay inside this panel, even when the host uses a nested board scroller.
    if (pane !== 'ev' && v.sheet) {
      v.sheet.close();
      v.sheet.before(v.body);
      v.sheet.remove();
      v.sheet = null;
    } else if (pane === 'ev' && !v.sheet && root.matchMedia?.('(max-width: 600px)').matches &&
        typeof root.HTMLDialogElement?.prototype?.showModal === 'function') {
      v.sheet = document.createElement('dialog');
      v.sheet.className = 'pg-ev-sheet';
      v.sheet.setAttribute('aria-label', 'Advanced EV');
      v.body.before(v.sheet);
      v.sheet.append(v.body);
      v.sheet.addEventListener('cancel', e => {
        e.preventDefault();
        display(v, '');
        v.outer.querySelector('[data-pg-pane="ev"]').focus({preventScroll: true});
      });
    }
    v.body.hidden = !pane;
    v.body.innerHTML = pane ? controls(v) : '';
    if (pane) repaint(v);
    if (v.sheet && !v.sheet.open) v.sheet.showModal();
  }
  function update(v, el) {
    const field = el.dataset.pgField, group = el.closest('[data-pg-book]');
    if (!field || el.disabled || !v.pane) return;
    const value = el.value.trim();
    v.page = 0;
    v.body.querySelector('.pg-note').textContent = '';
    if (group) {
      const id = group.dataset.pgBook;
      if (!v.options.has(id)) return;
      const cfg = prefs.books[id] = rowPrefs(prefs, id);
      if (field === 'use') cfg.use = el.checked;
      if (field === 'role') cfg.role = value;
      if (field === 'weight' || field === 'cap') cfg[field] = value;
      for (const input of group.querySelectorAll('[data-pg-field]')) {
        const key = input.dataset.pgField;
        input.disabled = key !== 'use' && (!cfg.use || key === 'weight' && cfg.role === 'off');
        if (input.disabled && input.type === 'text' && !validField(key, input.value.trim())) {
          cfg[key] = input.value = key === 'cap' ? '0' : '1';
        }
      }
    } else if (['sort', 'bankroll', 'total'].includes(field)) {
      v[field] = value;
      if (field === 'total') v.edited = true;
    } else if (['method', 'minSources', 'maxVig', 'minWidth', 'maxWidth', 'kelly', 'minKelly', 'minEV', 'step'].includes(field)) {
      prefs[field] = ['minSources', 'kelly', 'step'].includes(field) ? Number(value) : value;
    }
    repaint(v);
  }
  function bind(v) {
    v.outer.addEventListener('input', e => {
      if (e.target.type === 'text') update(v, e.target);
    });
    v.outer.addEventListener('change', e => {
      if (e.target.type !== 'text') update(v, e.target);
    });
    v.outer.addEventListener('toggle', e => {
      if (e.target.classList.contains('pg-my-books')) v.booksOpen = e.target.open;
    }, true);
    v.outer.addEventListener('click', e => {
      const b = e.target.closest('button'); if (!b || b.disabled) return;
      const {pgPane, pgAction, pgTarget} = b.dataset;
      if (pgPane) return display(v, pgPane === v.pane ? '' : pgPane);
      if (pgAction === 'close') {
        const old = v.pane; display(v, '');
        v.outer.querySelector('[data-pg-pane="' + old + '"]').focus({preventScroll: true});
      } else if (pgAction === 'prices') {
        const dest = v.body.querySelector('.pg-warning:not([hidden]), .pg-readout');
        if (dest) {
          dest.tabIndex = -1; dest.focus({preventScroll: true});
          dest.scrollIntoView({block: 'start'});
        }
      } else if (pgTarget != null) {
        v.target = pgTarget; v.page = 0;
        for (const tab of v.body.querySelectorAll('[data-pg-target]')) tab.setAttribute('aria-pressed', String(tab === b));
        repaint(v);
      } else if (pgAction === 'save' || pgAction === 'reset') {
        if (pgAction === 'save' && inputError(v)) {
          v.body.querySelector('[aria-invalid="true"]')?.focus();
          return;
        }
        let message;
        if (pgAction === 'reset') {
          prefs = defaults(); v.edited = false; v.total = String(v.ctx.filters?.stake ?? '');
          v.bankroll = ''; v.page = 0; v.target = v.sort = '';
          v.ids = resetBooks(v); display(v, v.pane);
        }
        try {
          if (v !== active) return;
          if (!prefsKey) {
            message = pgAction === 'save' ? 'Settings apply only to this session.' : 'Worksheet settings reset.';
          } else if (pgAction === 'save') {
            root.localStorage.setItem(prefsKey, JSON.stringify(prefs));
            message = (document.documentElement.hasAttribute('data-app-feel') ? 'Saved on this phone.' : 'Saved in this browser.') + ' Bankroll and budget stay in this session.';
          } else {
            root.localStorage.removeItem(prefsKey); message = 'Worksheet settings reset.';
          }
        } catch (_) { message = 'Browser storage unavailable. Changes apply only to this session.'; }
        v.body.querySelector('.pg-note').textContent = message;
      } else if (pgAction === 'previous' || pgAction === 'next') {
        v.page = Math.max(0, v.page + (pgAction === 'previous' ? -1 : 1)); repaint(v);
        const status = v.body.querySelector('.pg-count');
        if (status) { status.tabIndex = -1; status.focus(); }
      }
    });
  }

  /* edgetrue-1224: before a first answer the sheet says one thing. Checking = one line; not loaded (no answer, or an answer in which
     no sport could be read) = "Prices did not load" and the hub's own Refresh as "Try again". The parts that need prices (the slip
     generator, this worksheet, the head's own button) wait: pricing.css hides them by data-pg-state. The hub does not say why a read failed;
     one that failed after 20 s or more took too long (the hub gives this read 30 s), one the page did not see fail (it was in the
     background) is only said not to have been read. Asks for nothing itself. */
  let asked = 0;
  const tooSlow = ms => ms >= 20000 && ms <= 90000;
  function priceState(anchor, ctx) {
    const tools = anchor?.closest?.('.h-market-tools');
    if (!tools) return '';
    const doc = ctx?.doc, all = Object.values(doc?.sports || {});
    const state = !doc ? (ctx?.loading ? 'loading' : ctx?.error ? 'failed' : '') : all.length && all.every(s => s?.state === 'unavailable') ? 'failed' : '';
    if (state !== 'loading') { if (state !== 'failed') asked = 0; }
    else if (!asked) { asked = Date.now(); tools.dataset.pgSlow = ''; }
    if (state === 'failed' && !ctx.loading && asked) { tools.dataset.pgSlow = tooSlow(Date.now() - asked) ? '1' : ''; asked = 0; }
    if (tools.dataset.pgState !== state) tools.dataset.pgState = state;
    if (state === 'failed') {
      const box = document.createElement('div');
      box.className = 'pg-failed';
      box.innerHTML = `<p><b>Prices did not load</b>${tools.dataset.pgSlow ? 'The answer took too long.' : 'The prices could not be read.'}</p>
        <button type="button" data-hub="refresh-markets"${ctx.loading ? ' disabled' : ''}>${ctx.loading ? 'Trying…' : 'Try again'}</button>`;
      anchor.replaceChildren(box);
    }
    return state;
  }
  // Called by paintMarketResults only behind its existing feature gate. The host
  // replaces its result HTML regularly, so keep this worksheet as a sibling.
  function mount(anchor, ctx) {
    priceState(anchor, ctx);
    const tabs = (ctx?.mode === 'ev' ? ['ev'] : ['arb','middles']).filter(p => ctx?.doc?.method?.worksheets?.[p] !== false);
    if (!anchor || !['ev', 'arb'].includes(ctx?.mode) || !tabs.length) {
      if (active) { clearTimeout(active.timer); active.outer.remove(); active = null; }
      return;
    }
    const nextKey = storageKey(ctx);
    if (nextKey !== prefsKey) {
      if (active) { clearTimeout(active.timer); active.outer.remove(); active = null; }
      if (prefsKey !== undefined) pendingMiddle = false;
      prefsKey = nextKey;
      prefs = readPrefs(prefsKey);
    }
    if (!active || active.anchor !== anchor || !active.outer.isConnected || active.ctx.mode !== ctx.mode ||
        active.tabs.join() !== tabs.join()) {
      if (active) { clearTimeout(active.timer); active.outer.remove(); }
      const outer = document.createElement('section');
      outer.className = 'pg-pricing'; outer.setAttribute('aria-label', 'Price research');
      outer.innerHTML = `<div class="pg-tabs"><span>Price research</span><div role="group" aria-label="Pricing tools">
        ${tabs.map(p => `<button type="button" data-pg-pane="${p}" aria-expanded="false" aria-controls="hub-price-worksheet">${panes[p]}</button>`).join('')}
      </div></div><div id="hub-price-worksheet" hidden></div>`;
      anchor.before(outer);
      active = {outer, anchor, ctx, tabs, body: outer.querySelector('#hub-price-worksheet'), pane: '', page: 0, target: '',
        sort: '', bankroll: '', booksOpen: false, total: String(ctx.filters?.stake ?? ''), timer: 0};
      bind(active);
    }
    const v = active;
    v.ctx = ctx;
    const ids = resetBooks(v), changed = v.ids !== ids;
    v.ids = ids;
    const key = JSON.stringify(['q', 'league', 'book', 'stat', 'side', 'minEv', 'alt', 'sort', 'fresh'].map(k => ctx.filters?.[k]));
    if (key !== v.key) { v.page = 0; v.key = key; }
    if (!v.edited && v.total !== String(ctx.filters?.stake ?? '')) {
      v.total = String(ctx.filters?.stake ?? '');
      const input = v.body.querySelector('[data-pg-field="total"]');
      if (input) input.value = v.total;
    }
    if (pendingMiddle && ctx.mode === 'arb') {
      pendingMiddle = false; display(v, 'middles');
    } else if (changed && v.pane) display(v, v.pane);
    else repaint(v);
  }
  function openMiddles() {
    pendingMiddle = true;
    if (active?.ctx.mode === 'arb' && active.outer.isConnected) {
      pendingMiddle = false;
      if (!active.tabs.includes('middles')) return;
      display(active, 'middles');
      active.outer.scrollIntoView({block: 'start'});
    }
  }
  function openValue() {
    if (active?.ctx.mode !== 'ev' || !active.outer.isConnected || !active.tabs.includes('ev')) return;
    display(active, 'ev');
    if (active.sheet) return;
    active.outer.querySelector('[data-pg-pane="ev"]').focus({preventScroll: true});
    active.outer.scrollIntoView({block: 'start'});
  }
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {noVig, marketWidth, split, cents, windowOf, bookWindows, middleNet, valueAt, blend, defaults, evaluate, validField};
  }
  if (root) {
    root.ScoutPricing = {mount, openMiddles, openValue, marketWidth, noVig, split, cents};
    // The host may have painted its first wait before this file arrived, and paints again only with an answer.
    const tools = root.document?.querySelector('#hub-market-tools');
    if (tools && !tools.dataset.pgState && tools.querySelector('[data-hub="refresh-markets"]')?.disabled) { tools.dataset.pgState = 'loading'; asked = Date.now(); }
  }
})(typeof window === 'undefined' ? null : window);
