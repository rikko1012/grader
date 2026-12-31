/* Compare consecutive complete sport snapshots in this tab. Keep only the
   last compact baseline, never the board, member, filters, or quote objects. */
(function (root) {
  'use strict';

  const MAX_CHANGES = 120;
  const MAX_GROUPS = 12000;
  const MAX_QUOTES = 96000;
  const positive = n => Number.isFinite(n) && n > 0;
  const text = v => typeof v === 'string' && v.length > 0 && v.length <= 512 && v.trim() === v;
  const probability = v => Number.isFinite(v) && v >= 0 && v <= 1 ? v : null;
  const rev = r => text(r) || Number.isSafeInteger(r) ? r : null;
  const result = seenBefore => ({changes: [], added: 0, reprice: 0, removed: 0, model: 0, seenBefore});
  const values = (r, now) => r ? {over: r.over, under: r.under,
    multiplierOver: r.multiplierOver, multiplierUnder: r.multiplierUnder,
    pOver: now < r.modelUntil ? r.pOver : null, pUnder: now < r.modelUntil ? r.pUnder : null} : null;
  const movement = (a, b) => a != null && b != null && Math.abs(a - b) > 0.001 + 1e-12;

  function read(q, g, now) {
    if (!['book', 'pickem', 'exchange'].includes(q.kind) || !positive(q.seen) || q.seen > now ||
        !positive(q.until) || q.until <= now || q.closed || q.suspended || q.locked || q.open === false ||
        q.stale || q.withdrawn || q.available === false ||
        (q.sport != null && q.sport !== g.sport) || (q.line != null && q.line !== g.line)) return null;
    const pick = q.kind === 'pickem';
    const active = x => pick ? x === true : Number.isFinite(x) && (q.kind === 'exchange' ? x > 0 && x < 1 : x > 1);
    if (!active(q.over) && !active(q.under)) return null;
    const side = x => active(x) ? x : pick ? false : null;
    const until = Math.min(g.start, q.until);
    const modelUntil = q.modelUntil === undefined ? until : positive(q.modelUntil) ? Math.min(q.modelUntil, until) : 0;
    return {
      kind: q.kind, label: text(q.label) ? q.label : q.book,
      variant: text(q.variant) ? q.variant : '', revision: rev(q.revision),
      seen: q.seen, until, modelUntil,
      over: side(q.over), under: side(q.under),
      multiplierOver: pick && q.over === true && positive(q.multiplierOver) ? q.multiplierOver : null,
      multiplierUnder: pick && q.under === true && positive(q.multiplierUnder) ? q.multiplierUnder : null,
      pOver: now < modelUntil ? probability(q.pOver) : null, pUnder: now < modelUntil ? probability(q.pUnder) : null
    };
  }

  function snapshot(groups, now) {
    if (!Array.isArray(groups) || !groups.length || groups.length > MAX_GROUPS) return null;
    const sport = groups[0]?.sport;
    if (!text(sport)) return null;
    const rows = new Map();
    let count = 0;
    for (const g of groups) {
      if (g?.sport !== sport || !text(g.id) || !Array.isArray(g.quotes)) return null;
      count += g.quotes.length;
      if (count > MAX_QUOTES) return null;
      // A duplicate or malformed record is ambiguous. Remember only its
      // key so it cannot masquerade as a departure and a fresh addition.
      if (rows.has(g.id) || !positive(g.start) || g.start <= now || !Number.isFinite(g.line) ||
          !text(g.name) || !text(g.stat)) {
        rows.set(g.id, null);
        continue;
      }
      const quotes = new Map();
      for (const q of g.quotes) {
        if (!text(q?.book)) return null;
        quotes.set(q.book, quotes.has(q.book) ? null : read(q, g, now));
      }
      rows.set(g.id, {
        name: g.name, stat: text(g.label) ? g.label : g.stat, line: g.line,
        event: rev(g.event), period: rev(g.period), market: g.stat, quotes
      });
    }
    return {sport, rows, count, at: now};
  }

  function create() {
    let previous = null;
    function clear() {
      previous = null;
    }

    function update(groups, now, paused, sport) {
      if (!positive(now) || (previous && now < previous.at)) return result(false);
      const next = paused?.size && text(sport) && Array.isArray(groups) && !groups.length
        ? {sport, rows: new Map(), count: 0, at: now} : snapshot(groups, now);
      const old = previous;
      previous = next;
      if (!next || !old || old.sport !== next.sport) return result(false);
      const out = result(true);
      function emit(kind, group, g, book, a, b) {
        out[kind]++;
        if (out.changes.length === MAX_CHANGES) return;
        out.changes.push({
          group, book, label: (b || a).label, name: g.name, stat: g.stat, line: g.line, kind,
          quoteKind: (b || a).kind,
          old: values(a, now), current: values(b, now), at: now
        });
      }
      for (const [id, g] of next.rows) {
        if (!g) continue;
        const last = old.rows.get(id);
        if (last === null || (last && (last.line !== g.line || last.event !== g.event ||
            last.period !== g.period || last.market !== g.market))) continue;
        for (const [book, q] of g.quotes) {
          const prior = last?.quotes.get(book);
          if (!q || prior === null || paused?.has(book)) continue;
          if (!prior) {
            emit('added', id, g, book, null, q);
            continue;
          }
          if (prior.until <= now || prior.kind !== q.kind || prior.variant !== q.variant) continue;
          const changed = q.revision != null && prior.revision != null && q.revision !== prior.revision;
          if (q.seen < prior.seen || (q.seen === prior.seen && !changed)) {
            // A delayed read cannot move the stored price backwards. If an
            // identical refresh shortens expiry, respect that earlier lock.
            g.quotes.set(book, {...prior, until: Math.min(prior.until, q.until),
              modelUntil: Math.min(prior.modelUntil, q.modelUntil)});
            continue;
          }
          const reprice = prior.over !== q.over || prior.under !== q.under ||
            (prior.multiplierOver != null && q.multiplierOver != null && prior.multiplierOver !== q.multiplierOver) ||
            (prior.multiplierUnder != null && q.multiplierUnder != null && prior.multiplierUnder !== q.multiplierUnder);
          if (reprice && !changed) {
            // Conflicting amounts on one revision do not establish a move.
            g.quotes.set(book, null);
            continue;
          }
          if (reprice) emit('reprice', id, g, book, prior, q);
          else if (q.seen > prior.seen && prior.modelUntil > now &&
                   (movement(prior.pOver, q.pOver) || movement(prior.pUnder, q.pUnder))) {
            emit('model', id, g, book, prior, q);
          }
        }
      }
      for (const [id, g] of old.rows) {
        let current = next.rows.get(id);
        if (!g || current === null) continue;
        for (const [book, q] of g.quotes) {
          // A failed source confirms neither removals nor prices. Carry only
          // its compact comparison baseline, never its usable board quotes.
          if (paused?.has(book)) {
            if (!current) {
              if (next.rows.size >= MAX_GROUPS) { clear(); return result(false); }
              current = {...g, quotes: new Map()};
              next.rows.set(id, current);
            }
            if (!current.quotes.has(book) && ++next.count > MAX_QUOTES) { clear(); return result(false); }
            current.quotes.set(book, q && q.until > now ? q : null);
            continue;
          }
          if (q && q.until > now && !current?.quotes.has(book)) emit('removed', id, g, book, q, null);
        }
      }
      return out;
    }
    return {update, clear};
  }

  const api = {create};
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.PGDeskWatch = api;
})(typeof window === 'undefined' ? null : window);
