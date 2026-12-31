/* DFS player research, independent of salary scoring and recommendations.
 * Never extrapolate a mean or a tail from a couple of quoted thresholds.
 * An anchor prices one side of one line. The bounds describe quantiles of
 * the observed no-vig distribution, not uncertainty in a model forecast. */
(function (root) {
  'use strict';
  const node = typeof module === 'object' && module.exports;
  const pricing = node ? require('./pricing.js') : null;
  const desk = node ? require('./desk-data.js') : null;
  const finite = Number.isFinite, integer = Number.isInteger;
  const clock = n => finite(n) && n > 0;
  const chance = n => finite(n) && n >= 0 && n <= 1;
  const own = (o, k) => o && Object.prototype.hasOwnProperty.call(o, k);
  const text = s => typeof s === 'string' && s && s.trim() === s;
  const valid = s => text(s) && !/^(?:unknown|unlisted|unk|tbd|tba|na|none|null)$/i.test(s);
  const exact = s => String(s || '').normalize('NFKD').toLowerCase().replace(/[^a-z0-9]/g, '');
  const eps = 1e-12;
  const excluded = new Set(['novig', 'kalshi', 'kalshi_props', 'polymarket', 'prophetx', 'prizepicks',
    'underdog', 'sleeper', 'draftkings_pick6', 'pick6', 'dabble', 'parlayplay', 'betr', 'betr_picks',
    'underdogfantasy', 'fliff_pickem']);
  // Half-point lines have no push only for these integer-valued statistics.
  // This intentionally excludes fractional fantasy points, rates and sacks.
  const hoops = new Set(['points', 'assists', 'rebounds', 'threes', 'turnovers', 'blocks', 'steals',
    'stocks', 'pr', 'pa', 'ra', 'pra', 'double_double', 'triple_double']);
  const football = new Set(['pass_yds', 'pass_att', 'pass_cmp', 'pass_td', 'pass_int', 'rush_yds',
    'rush_att', 'rush_td', 'rec', 'rec_yds', 'rec_td', 'targets', 'rush_rec_td', 'rush_rec_yds',
    'pass_rush_yds', 'fumbles_lost', 'field_goals', 'extra_points', 'kicking_points', 'longest_completion',
    'longest_reception', 'longest_rush']);
  const counts = {nba: hoops, cbb: hoops, nfl: football, cfb: football,
    nhl: new Set(['goals', 'assists', 'points', 'shots', 'shots_on_goal', 'blocked_shots', 'blocks',
      'saves', 'goals_allowed', 'hits', 'power_play_points', 'short_handed_points'])};
  const aliases = {nba: {PHO:'PHX', BRK:'BKN', GSW:'GS', NYK:'NY', NOP:'NO', NOK:'NO', SAS:'SA', UTA:'UTAH', WSH:'WAS'},
    nfl: {WSH:'WAS', LA:'LAR', JAC:'JAX'}, nhl: {TBL:'TB', LAK:'LA', NJD:'NJ', SJS:'SJ', MON:'MTL', WAS:'WSH', UTA:'UTA'},
    cfb: {UF:'FLA'}, cbb: {UCONN:'CONN', CRE:'CREI', BUTLE:'BUT'}};
  const signed = new Set(['rush_yds','rec_yds','pass_yds','rush_rec_yds','pass_rush_yds',
    'longest_completion','longest_reception','longest_rush']);
  function team(s, t) {
    const id = valid(t) && !/[+/]/.test(t) && t.toUpperCase();
    return id && (aliases[s][id] || id);
  }
  function identity(s, g) {
    if (!g || g.ambiguous || g.out || (g.sport && g.sport !== s) || !valid(g.event) ||
        !clock(g.start) || !valid(g.player) || !valid(g.pid) || !valid(g.name) || /[+/]/.test(g.name)) return null;
    const home = team(s, g.team), away = team(s, g.opponent), name = exact(g.name);
    if (!home || !away || home === away || !name) return null;
    return JSON.stringify([s, g.event, g.start, g.player, g.pid, name, home, away]);
  }

  // PGDeskData resolves closed quotes and latest revisions before this step.
  // A new price-only receipt has already matched the exact game, player ID,
  // period, line and lock. A board row still has to agree with its group.
  function bound(g, q, parse) {
    const r = q.row;
    if (!r) return q.extra === true && q.refreshed === true;
    const {event:e, offer:o, player:p, market:m} = r, s = g.sport;
    if (r.sport !== s || !o || !p || r.stale || o.stale || e?.id_kind !== 'canonical' || e.id !== g.event ||
        parse(e.start_utc) !== g.start || e.cancelled || e.started || e.live || m?.stat !== g.stat ||
        m.period !== g.period || (o.source_period && o.source_period !== g.period) || o.line !== g.line ||
        String(o.platform).split(':').pop() !== q.book || p.id !== g.pid || (p.key || p.id) !== g.player ||
        exact(p.name) !== exact(g.name) || team(s, p.team_abbr || p.team) !== team(s, g.team) ||
        team(s, p.opponent) !== team(s, g.opponent)) return false;
    if (e.teams != null && (!Array.isArray(e.teams) || e.teams.length !== 2 ||
        ![g.team, g.opponent].every(t => e.teams.some(v => team(s, v) === team(s, t))))) return false;
    return true;
  }

  // Use the same width cap, multiplicative no-vig and equal family votes as
  // PGMarketCalc.consensus. A single independent price is allowed here only
  // as descriptive evidence. It is never a consensus or an executable edge.
  function anchor(g, cfg, now, math, parse) {
    const unique = new Map(), families = new Map();
    for (const q of g.quotes) if (valid(q?.book)) unique.set(q.book, unique.has(q.book) ? null : q);
    const conditional = integer(g.line);
    let until = Math.min(g.start, g.lock ?? g.start);
    for (const [book, q] of unique) {
      if (!q || q.kind !== 'book' || !own(cfg.books, book) || excluded.has(book) ||
          !/^[a-z0-9][a-z0-9_-]*$/.test(book) || q.unconfirmed || !clock(q.seen) || q.seen > now ||
          !clock(q.until) || q.open !== true || q.closed || q.locked || q.stale || q.suspended || q.withdrawn ||
          (q.variant !== 'standard' && q.variant !== 'alternate') || (own(q, 'line') && q.line !== g.line) ||
          (own(q, 'sport') && q.sport !== g.sport) || (own(q, 'period') && q.period !== g.period)) continue;
      const rule = cfg.books[book];
      // A DFS full game includes overtime. Do not mix in active-roster,
      // loses-on-DNP, fair-price or regulation-only settlements.
      if (rule?.known !== true || !valid(rule.family) || excluded.has(rule.family) ||
          rule.pickem !== true || rule.rule !== 'void:included' || (conditional && rule.refund !== true)) continue;
      const expiry = Math.min(g.start, g.lock ?? g.start, q.until, q.seen + cfg.fairMs);
      if (!(now < expiry) || !bound(g, q, parse)) continue;
      const metrics = math.marketWidth(q.over, q.under);
      if (!finite(metrics?.vig) || metrics.vig < -eps || metrics.vig > cfg.maxVig + eps) continue;
      const fair = math.noVig(q.over, q.under, 'multiplicative');
      if (!fair || !chance(fair[0]) || !chance(fair[1]) || Math.abs(fair[0] + fair[1] - 1) > eps) continue;
      if (!families.has(rule.family)) families.set(rule.family, []);
      families.get(rule.family).push({book, label: q.label || book, family: rule.family,
        priceOver: q.over, priceUnder: q.under, over: fair[0], under: fair[1], vig: metrics.vig,
        compareOnly: rule.compareOnly === true, seen: q.seen, until: expiry});
      until = Math.min(until, expiry);
    }
    const n = families.size;
    if (!n) return null;
    const sources = [];
    let over = 0, under = 0;
    for (const quotes of families.values()) {
      const weight = 1 / (n * quotes.length);
      for (const q of quotes) {
        sources.push({...q, weight});
        over += q.over * weight;
        under += q.under * weight;
      }
    }
    return {line: g.line, over, under, n, conditional, sources, until};
  }

  function coherent(rows) {
    let prev = 1;
    const last = new Map(), feeds = new Map();
    for (const a of rows) {
      if (a.over > prev + eps) return false;
      prev = a.over;
      const families = new Map();
      for (const q of a.sources) {
        if (q.over > (last.get(q.book) ?? 1) + eps) return false;
        last.set(q.book, q.over);
        families.set(q.family, (families.get(q.family) || 0) + q.over * q.weight * a.n);
      }
      for (const [family, p] of families) {
        if (p > (feeds.get(family) ?? 1) + eps) return false;
        feeds.set(family, p);
      }
    }
    return true;
  }

  // F(k) comes directly from Under k+0.5. A whole-line no-push price
  // cannot supply F(k). Do not add a model push or infer unseen tails.
  function quantile(anchors, q) {
    let lo = null, hi = null;
    for (const a of anchors) {
      if (a.conditional) continue;
      if (a.under + eps < q) lo = Math.ceil(a.line);
      else { hi = Math.floor(a.line); break; }
    }
    return {lo, hi};
  }

  function activeModel(g, st, now) {
    if (!st || !clock(st.seen) || st.seen > now || !finite(st.mean) || !clock(st.until) ||
        !(now < st.until) || st.line !== g.line || !valid(st.key)) return false;
    return g.quotes.some(q => q && q.id === st.key && !q.extra && !q.unconfirmed && q.open === true &&
      q.seen === st.seen && q.mean === st.mean && q.modelUntil > now && q.until > now &&
      q.push === st.push && (st.over == null || Math.abs(q.pOver * (1 - q.push) - st.over) < eps));
  }

  function describe(stat, groups, profile, cfg, now, math, parse) {
    const anchors = [];
    const st = own(profile.stats, stat) ? profile.stats[stat] : null;
    let until = Infinity, label = stat, model = null;
    for (const g of groups.values()) {
      if (!g || g.start <= now || (g.lock ?? g.start) <= now) continue;
      if (!profile.sourcePid && activeModel(g, st, now)) model = st;
      const a = anchor(g, cfg, now, math, parse);
      if (!a) continue;
      anchors.push(a);
      until = Math.min(until, a.until);
      label = g.label || label;
    }
    if (!anchors.length) return null;
    anchors.sort((a, b) => a.line - b.line);
    const ok = coherent(anchors);
    const bounds = q => quantile(ok ? anchors : [], q);
    // Never turn a nearby model line into a same-line probability. If no
    // model is present, feature the half line closest to equal odds.
    const at = model && anchors.find(a => a.line === model.line);
    // The displayed line can be app-only, absent from the price index.
    // Use it solely to select a nearby threshold, never to compute odds.
    const target = !profile.sourcePid && clock(st?.seen) && st.seen <= now &&
      clock(st.until) && st.until > now && finite(st.line) && profile.byStat?.get?.(stat)?.includes(st) ? st : model;
    const distance = a => target ? Math.abs(a.line - target.line) : Math.abs(a.over - .5);
    const nearest = at || anchors.reduce((x, y) => {
      if (x.conditional !== y.conditional) return x.conditional ? y : x;
      return distance(y) < distance(x) || (distance(x) === distance(y) && y.n > x.n) ? y : x;
    });
    let comparison = null;
    if (target) until = Math.min(until, target.until);
    if (ok && at && chance(model.over) && chance(model.push) && model.push < 1 &&
        model.over + model.push <= 1 && (at.conditional || model.push === 0)) {
      const modelOver = model.over / (1 - model.push);
      comparison = {line: at.line, modelOver, marketOver: at.over, delta: modelOver - at.over};
    }
    return {stat, label, period: 'full_game', rule: 'void:included', anchors, nearest, coherent: ok,
      median: bounds(.5), q10: bounds(.1), q90: bounds(.9), comparison, until};
  }

  function build(data, cfg) {
    const players = new Map(), s = data?.sport, math = node ? pricing : root.ScoutPricing;
    const parse = (node ? desk : root.PGDeskData)?.parse;
    if (!own(counts, s) || cfg?.sport !== s || !cfg.books || !clock(data.now) ||
        !clock(cfg.fairMs) || !finite(cfg.maxVig) || cfg.maxVig < 0 || cfg.maxVig > 1 ||
        !math?.noVig || !math.marketWidth || !parse || !Array.isArray(data.groups)) return {forPlayer: () => []};
    // One pass over the normalized board. No duplicate raw rows, network
    // requests or global cache. Price only the selected player's markets.
    for (const g of data.groups) {
      if (g?.sport !== s || g.period !== 'full_game' || !counts[s].has(g.stat) ||
          !(g.start > data.now) || !finite(g.line) || !integer(g.line * 2) || Math.abs(g.line) >= 1e6 ||
          (g.line <= 0 && !signed.has(g.stat)) ||
          ((g.stat === 'double_double' || g.stat === 'triple_double') && g.line !== .5) ||
          !Array.isArray(g.quotes) || !g.quotes.some(q => q?.kind === 'book' && q.open)) continue;
      const key = identity(s, g);
      if (!key) continue;
      if (!players.has(key)) players.set(key, new Map());
      const stats = players.get(key);
      if (!stats.has(g.stat)) stats.set(g.stat, new Map());
      const lines = stats.get(g.stat);
      lines.set(g.line, lines.has(g.line) ? null : g);
    }
    function forPlayer(profile, now = data.now) {
      if (!clock(now) || now < data.now) return [];
      const stats = players.get(identity(s, profile)), result = [];
      if (stats) for (const [stat, groups] of stats) {
        const row = describe(stat, groups, profile, cfg, now, math, parse);
        if (row) result.push(row);
      }
      return result;
    }
    return {forPlayer};
  }
  const api = {build};
  if (node) module.exports = api;
  if (root) root.PGDfsMarket = api;
})(globalThis);
