/* Read the current board's exact offer. Use only the hub's gated shared API.
   No provider reads, device storage, grading or stake changes. */
(function (root) {
  'use strict';
  const evidence = root ? root.ScoutEvidence : require('./research-prices.js');
  const finite = Number.isFinite, epoch = Number.isSafeInteger;
  const prob = n => finite(n) && n > 0 && n < 1;
  const name = v => typeof v === 'string' ? !!v.trim() : epoch(v);
  const labels = {kalshi: 'Kalshi', polymarket: 'Polymarket'};
  const families = {fanduel: 'fd', betrivers: 'kambi', unibet_au: 'kambi', hardrockbet: 'hr', bovada: 'bovada', kalshi: 'kalshi', polymarket: 'polymarket'};
  const exact = (a,b) => finite(a) && finite(b) && Math.abs(a - b) <= .00011;
  const own = (o,k) => Object.prototype.hasOwnProperty.call(o,k);
  const stamp = v => typeof v === 'string' && /(?:Z|[+-]\d\d:\d\d)$/.test(v) ? Date.parse(v) : NaN;
  const second = ms => Math.floor(ms / 1000) * 1000;

  function unpack(item, columns, index, rows) {
    if (!Array.isArray(item) || item.length !== 3) return false;
    const [side, f, contracts] = item;
    const [key, ...id] = columns.map(c=>c[c.length === 1 ? 0 : index]);
    if (typeof key !== 'string' || !key || !Array.isArray(contracts) || contracts.length > 2) return false;
    const row = {id, side};
    if (f !== null) {
      if (!Array.isArray(f) || f.length !== 7 || typeof f[6] !== 'boolean') return false;
      row.fair = {p_over:f[0], p_under:f[1], books:f[2], families:f[3], until:f[4],
        gap:f[5], disagree:f[6], excl_push:true, sharp_book:false};
    }
    if (contracts.length) {
      row.pm = [];
      for (const p of contracts) {
        if (!Array.isArray(p) || p.length !== 8 || typeof p[6] !== 'boolean') return false;
        row.pm.push({platform:p[0], line:p[1], implied_over:p[2], implied_under:p[3], seen_at:p[4],
          until:p[5], held:p[6], edge:p[7]});
      }
    }
    if (!own(rows, key)) rows[key] = row;
    else (rows[key].also ||= []).push(row);
    return true;
  }

  async function load(api, path, clock = Date.now) {
    const sport = /^market-column\?sport=(nba|nfl)$/.exec(path)?.[1];
    if (!sport) return api(path);
    const base = path + '&view=pages';
    const first = await api(base);
    if (first?.version === 'mcol-1' && first.sport === sport) return first; // older app server
    const blank = () => ({version:'mcol-1', sport, at:0, until:0, rows:Object.create(null)});
    if (first?.version !== 'mcol-p1' || first.sport !== sport || !epoch(first.count) || first.count < 0 ||
        !epoch(first.at) || !epoch(first.until) || first.at > clock() || first.until - first.at > 60000 ||
        typeof first.rev !== 'string' || !/^[a-f0-9]{32}$/.test(first.rev)) return blank();
    const rows = Object.create(null);
    let seen = 0;
    // Keep one queue slot per sport. Never publish a partial edition or
    // immediately restart a changed edition.
    for (let i = 0; i < 16 && first.until > clock(); i++) {
      let part = first;
      if (i) {
        try { part = await api(base + '&part=' + i); }
        catch (_) { return blank(); }
      }
      if (part?.part !== i || !['version','sport','rev','at','until','board_at','count'].every(k=>part[k]===first[k]) ||
          !Array.isArray(part.rows) || (!part.rows.length && first.count) || seen + part.rows.length > first.count ||
          part.until <= clock()) return blank();
      if (!Array.isArray(part.columns) || part.columns.length !== (part.rows.length ? 15 : 0) ||
          !part.columns.every(c=>Array.isArray(c) && (c.length === 1 || c.length === part.rows.length))) return blank();
      for (let j=0;j<part.rows.length;j++) if (!unpack(part.rows[j],part.columns,j,rows)) return blank();
      seen += part.rows.length;
      if (seen === first.count)
        return {version:'mcol-1', sport, board_at:first.board_at, at:first.at, until:first.until, rows};
    }
    return blank();
  }

  function offerUntil(r, side, now) {
    const o = r?.offer, ev = r?.event;
    if (!finite(now) || !['nba','nfl'].includes(r?.sport) || !['prizepicks','underdog'].includes(o?.platform) ||
        !['over','under'].includes(side) || !finite(o.line) || o[side]?.offered !== true ||
        r.inventory_only || r.state?.kind !== 'ok' || ev?.status !== 'scheduled' ||
        ![ev.id, r.player?.id, r.player?.key, r.market?.stat, r.market?.period, r.market?.line_type,
          o.offer_id, o.revision, r.scout?.read_rev].every(name)) return null;
    const seen = second(stamp(o.seen_at));
    const until = Math.min(seen + 1800000, stamp(ev.start_utc), stamp(ev.lock_utc ?? ev.start_utc));
    return seen <= now && now < until ? until : null;
  }

  function released(r, side, now) {
    const s = r.scout;
    if (side !== s.side || s.uncalibrated || s.hold || s.chance_withheld || s.letter_held ||
        s.offer_fact?.actionable === false ||
        ![s.p_side,s.p_under,s.p_over,s.p_push].every(x => finite(x) && x >= 0 && x <= 1)) return null;
    return evidence?.chance(r, side, now) ?? null;
  }

  // A missing server release cannot be recovered by subtracting two numbers.
  function gap(p, model, shown) {
    return finite(model) && exact(shown, model - p) ? shown : null;
  }

  function fairPrice(raw, side, model, now, doc, deadline) {
    if (!raw || raw.excl_push !== true || raw.sharp_book !== false ||
        !prob(raw.p_over) || !prob(raw.p_under) || !exact(raw.p_over + raw.p_under, 1) ||
        !Array.isArray(raw.books) || !raw.books.every(b => typeof b === 'string' && own(families,b)) ||
        raw.books.length !== new Set(raw.books).size || raw.families < 2 ||
        raw.families !== new Set(raw.books.map(b => families[b])).size ||
        !epoch(raw.until) || raw.until <= now || raw.until > doc.at + 900000) return null;
    const p = raw['p_' + side], delta = gap(p, model, raw.gap);
    return {p, gap: delta, disagree: delta !== null && Math.abs(delta) >= .05 && raw.disagree === true,
      books: raw.books.slice(), families: raw.families, until: Math.min(deadline, raw.until)};
  }

  function contracts(rows, line, side, model, now, doc, deadline) {
    if (!Array.isArray(rows)) return [];
    const result = [];
    for (const row of rows) {
      const key = row?.platform;
      if (typeof key !== 'string' || !own(labels,key) || row.line !== line ||
          rows.filter(q => q?.platform === key).length !== 1 || !prob(row.implied_over) || !prob(row.implied_under) ||
          !exact(row.implied_over + row.implied_under, 1) || !epoch(row.until) || row.until <= now ||
          row.until !== second(stamp(row.seen_at)) + 300000 || row.until > doc.at + 300000) continue;
      const p = row['implied_' + side];
      // A No on a player who sits out is a different settlement from a void.
      const held = !!row.held || key === 'polymarket' || p > .65;
      result.push({platform: key, label: labels[key], p, held, gap: held ? null : gap(p, model, row.edge),
        until: Math.min(deadline, row.until)});
    }
    return result;
  }

  function market(r, side, doc, now = Date.now()) {
    const until = offerUntil(r, side, now);
    if (!until || r.market.line_type !== 'standard' || r.market.period !== 'full_game' ||
        r.offer.over?.offered !== true || r.offer.under?.offered !== true ||
        r.scout.hold || r.scout.chance_withheld || r.scout.letter_held || r.scout.uncalibrated ||
        r.scout.offer_fact?.actionable === false || doc?.version !== 'mcol-1' || doc.sport !== r.sport ||
        !epoch(doc.at) || !epoch(doc.until) || doc.at > now || now >= doc.until || doc.until - doc.at > 60000 ||
        !doc.rows || typeof r.key !== 'string' || !own(doc.rows,r.key)) return null;
    const o = r.offer, first = doc.rows[r.key];
    const id = [r.sport, o.platform, o.offer_id, o.revision, r.event.id, r.player.id, r.player.key,
      r.market.stat, r.market.period, r.market.line_type, r.scout.read_rev, o.seen_at, r.event.start_utc, o.line];
    if (!first || first.also != null && !Array.isArray(first.also)) return null;
    const rows = [first, ...(first.also || [])].filter(d => Array.isArray(d?.id) && d.id.length === id.length &&
      id.every((v,i) => v === d.id[i]) && d.side === r.scout.side);
    if (rows.length !== 1) return null;
    const row = rows[0], deadline = Math.min(until, doc.until), model = released(r, side, now);
    const fair = fairPrice(row.fair, side, model, now, doc, deadline);
    const pm = contracts(row.pm, o.line, side, model, now, doc, deadline);
    if (!fair && !pm.length) return null;
    return {side, fair, pm, until: Math.min(fair?.until ?? deadline, ...pm.map(x => x.until))};
  }

  function payout(r, side, now = Date.now()) {
    const until = offerUntil(r, side, now), block = r?.payout;
    if (!until || !block) return null;
    const o = r.offer, pp = o.platform === 'prizepicks', kind = r.market.line_type;
    const value = o[side].payout;
    const missing = (label, reason, multiplier = null) => ({side, modifier: block.modifier, label,
      basis: null, multiplier, be: null, gap: null, reason, until});
    if (pp && ['goblin','demon','promo'].includes(kind) && block.modifier === kind) {
      return missing(kind[0].toUpperCase() + kind.slice(1), 'PrizePicks has no published payout for this line.');
    }
    if (!pp && finite(value) && value > 0 && exact(value, block.multiplier?.[side]) &&
        block.modifier === 'multiplier' && block.basis === 'ud_mod2' && block.assumed === true) {
      return missing('Underdog ' + value + '×', 'The combined entry payout is unverified.', value);
    }
    if (kind !== 'standard' || block.modifier !== 'standard' || block.assumed ||
        block.basis !== (pp ? 'pp_power2' : 'ud_std2') ||
        !['over','under'].every(s => o[s]?.offered === true &&
          (o[s].payout === 1 || pp && o[s].payout == null)) ||
        !pp && block.multiplier?.[side] !== 1) return null;
    const table = evidence?.entry(r, r.scout.side, now);
    const be = block.break_even?.[side];
    if (!prob(be) || !table || !exact(be, table.be)) return null;
    return {side, modifier: 'standard', label: table.label, basis: block.basis, multiplier: pp ? null : value,
      be: table.be, gap: gap(be, released(r, side, now), block.edge_vs_own_break_even), reason: null, until};
  }

  const api = {market, payout, load};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) root.ScoutConsensus = api;
})(typeof window === 'undefined' ? null : window);
