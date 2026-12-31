/* Many lines for one player and stat (owner 2026-11-11: "these books have many lines for the same player and it sometimes can get
 * confusing to find them"). Pure grouping for the board: every line of one event + player + stat + period is one board row with a
 * ladder of its lines. Nothing here calculates a grade, chance or price: the records are the server's, only their order and the row
 * they sit in are decided here. No DOM, so node can test it (tests/test_board_lines.py).
 */
const num = v => typeof v === 'number' && Number.isFinite(v);
const PICKEM = new Set(['prizepicks', 'underdog']);
const pickem = r => PICKEM.has(r.offer.platform) || r.extra?.kind === 'pickem';
const prices = r => ['over','under'].map(s => r.offer[s]?.price).filter(p => num(p) && p > 1)
  .concat((r.offer.reported_prices || []).filter(p => num(p) && Math.abs(p) >= 100).map(p => p < 0 ? 1 + 100 / -p : 1 + p / 100));
// Presentation only. A price never proves that a provider calls a line its main line.
export function bookLineRank(r) {
  if (pickem(r)) return 0;
  if (prices(r).some(p => p <= 1.2)) return 3; // -500 or shorter: never the default headline ahead of normal prices.
  return r.market.line_type === 'standard' ? 0 : ['alternate','ladder rung'].includes(r.market.line_type) ? 2 : 1;
}
/* std-1 (owner 2026-12-23: "grading off standard line for all sports not demons, goblins or alt lines"): the server marks every line that
   is not its prop's standard one (scout.std names the number the prop is graded at). Such a line never leads the prop's row, whatever
   the sort: an easy 7.5 on a ladder would otherwise put the prop on top of the board with a chance its real line does not have. */
// Some receipts have no scout.std (notably single-book tennis). A variant
// still belongs with the player's other prices, even when both sides are sold.
// A one-sided quote or a different price alone is never proof of a variant.
const ALT_TYPE = /^(?:goblin|gob|demon|dem|promo|taco|boost|discount)$/i;
export function playerAlternate(r) {
  const m = r.market || {}, kind = m.line_type || '';
  if (r.price_ladder_only || ALT_TYPE.test(kind) || m.promo || r.offer.promotional) return true;
  // Exchange contracts and comparison-only feeds can use "alternate" for
  // the entire feed. Keep those quotes on their own tabs.
  if (r.exchange_only || r.comparison_only) return false;
  return (pickem(r) && !!r.scout?.std) || /^(?:alt|alternate|ladder rung)$/i.test(kind);
}
export const sideLine = r => !!r.scout?.std || playerAlternate(r);
const balance = r => { const ps = prices(r); return ps.length ? Math.max(...ps.map(p => Math.abs(1 / p - 0.5))) : Infinity; };

/* player.group = the verified id two apps' ids of one athlete share (the server sets it, workspace_newsports._same_athlete) */
export const playerId = r => r.player.group || r.player.key;
export const propKey = r => [r.sport, r.event.id, playerId(r), r.market.stat, r.market.period].join('|');
export const playerKey = r => [r.sport, r.event.id, playerId(r)].join('|');
/* Stars (PC-02). A star is saved under the player id of the line it was tapped on (sport|player.key), which is one app's id. Where the server
   proved that two apps' ids are one athlete (player.group), a star on any of them is a star on the player, and taking it off takes them all.
   recs = the sport's board rows. -> the saved stars that stand for this row's player. */
const ATHLETES = new WeakMap(), NO_ONE = new Map();
function athletes(recs) {
  if (!recs) return NO_ONE;
  let x = ATHLETES.get(recs);
  if (!x) { x = new Map(); for (const r of recs.values()) if (r.player.group) x.set(r.player.key, r.player.group); ATHLETES.set(recs, x); }
  return x;
}
export const athleteOf = (key, recs) => athletes(recs).get(key) || key;
export function starsOf(r, watch, recs) {
  const own = r.sport + '|' + r.player.key, sport = r.sport + '|';
  if (!r.player.group && !athletes(recs).size) return watch.includes(own) ? [own] : [];
  const who = r.player.group || athleteOf(r.player.key, recs);
  return watch.filter(k => k === own || k.startsWith(sport) && athleteOf(k.slice(sport.length), recs) === who);
}
/* a new star on a card that holds several app ids of one athlete is saved for each of them, so the bell, the notices and a watchlist build
   (they read sport|player.key) follow every line of the card */
export function starKeys(r, recs) {
  const who = r.player.group || athleteOf(r.player.key, recs), keys = new Set([r.player.key]);
  if (recs && athletes(recs).size) for (const x of recs.values()) if (playerId(x) === who) keys.add(x.player.key);
  return [...keys].map(k => r.sport + '|' + k);
}
export const lineId = r => [r.sport, r.offer.platform, r.offer.offer_id].join('|');

/* The line a row shows when the sort does not rank lines itself (start time, player name): a line the model itself picked first (every
   other line has a grade too, scout.ap, but no saved forecast: its button cannot add it), then a graded line, then a line with a
   Grader side, then a PrizePicks / Underdog line (the ones a slip can hold), then a standard line, then the line nearest the
   projection. Lower sorts first. */
export function mainRank(r) {
  const s = r.scout || {}, line = Number(r.offer.line);
  return [sideLine(r) ? 1 : 0, bookLineRank(r), s.side && !s.hold && !s.ap ? 0 : 1, s.grade && !s.hold ? 0 : 1, s.side ? 0 : 1, PICKEM.has(r.offer.platform) ? 0 : 1, r.market.line_type === 'standard' ? 0 : 1,
    num(s.projection) && Number.isFinite(line) ? Math.abs(line - s.projection) : Infinity];
}
const cmp = (a, b) => { for (let i = 0; i < a.length; i++) { if (a[i] !== b[i]) return a[i] < b[i] ? -1 : 1; } return 0; };
export function pickMain(lines, ranked) {
  if (!lines.length) return null;
  if (lines.every(r => !pickem(r))) {
    // In a sportsbook view, a high chance at a short price must not replace the main line.
    // Where no main classification exists, show the most balanced quote, without calling it main.
    return lines.slice().sort((a,b) => sideLine(a)-sideLine(b) || bookLineRank(a)-bookLineRank(b) || balance(a)-balance(b))[0];
  }
  if (ranked) return lines.find(r => !sideLine(r)) || lines[0];     /* the sort ranked the lines: the row shows the one that put it there */
  let best = lines[0], rank = mainRank(best);
  for (let i = 1; i < lines.length; i++) { const k = mainRank(lines[i]); if (cmp(k, rank) < 0) { best = lines[i]; rank = k; } }
  return best;
}

/* The ladder: every line by line value, then the app's name, then the line type. */
export function ladder(lines) {
  return lines.slice().sort((a, b) => bookLineRank(a) - bookLineRank(b) || Number(a.offer.line) - Number(b.offer.line)
    || String(a.offer.platform_label || a.offer.platform).localeCompare(String(b.offer.platform_label || b.offer.platform))
    || String(a.market.line_type).localeCompare(String(b.market.line_type)));
}

/* The best line for a side, by the rule the card's "Best line per side" already states: the lowest line for the Over, the highest for
   the Under; at the same line the higher listed price. Only lines whose app offers that side count. One line on offer = nothing to
   mark. */
export function bestFor(lines, side) {
  if (side !== 'over' && side !== 'under') return null;
  /* H6: only even-payout pick'em lines compare by line value (PrizePicks / Underdog standard): a sportsbook or prediction market's far
     alt line with no price was marked "BEST UNDER". Lines that are not comparable are never marked. */
  const offered = lines.filter(r => r.offer[side] && r.offer[side].offered && Number.isFinite(Number(r.offer.line))
    && (r.offer.platform === 'prizepicks' || r.offer.platform === 'underdog') && (r.market.line_type || 'standard') === 'standard' && !r.extra && !sideLine(r));
  if (offered.length < 2) return null;
  const price = r => { const o = r.offer[side]; return num(o.price) ? o.price : -Infinity; };
  let best = offered[0];
  for (const r of offered.slice(1)) {
    const d = Number(r.offer.line) - Number(best.offer.line);
    if ((side === 'over' ? d < 0 : d > 0) || (d === 0 && price(r) > price(best))) best = r;
  }
  return best;
}

/* sorted: the board's filtered, sorted records. universe: every current record of the board (same source, before the filters), so a
   row's ladder lists every line of its prop and says how many the filters matched. ranked: the sort orders lines by their own
   value. Rows keep the order of their first matched line. */
export function groupProps(sorted, universe, ranked, deferLadders = false) {
  const all = new Map();
  for (const r of universe) { const k = propKey(r); let a = all.get(k); if (!a) all.set(k, a = []); a.push(r); }
  const groups = new Map();
  /* std-1: a prop takes its place, and its row, from its standard line; one found only through another line comes after them. With
     ranked 'apps' that is the PrizePicks / Underdog line at the standard payout, where they list one: neither a sportsbook's own number
     nor an Underdog side that pays 0.8x stands before it. */
  const full = r => PICKEM.has(r.offer.platform) && !sideLine(r) && !r.scout?.pays_less;
  const app = new Set(ranked === 'apps' ? sorted.filter(full).map(propKey) : []);
  const later = r => sideLine(r) ? 2 : app.size && !full(r) && app.has(propKey(r)) ? 1 : 0;
  const place = sorted.map(later);
  if (place.some(Boolean)) sorted = [0, 1, 2].flatMap(p => sorted.filter((r, i) => place[i] === p));
  for (const r of sorted) { const k = propKey(r); let g = groups.get(k); if (!g) groups.set(k, g = { key: k, player: playerKey(r), matched: [] }); g.matched.push(r); }
  const out = [];
  for (const g of groups.values()) {
    const every = all.get(g.key) || g.matched;
    g.main = pickMain(g.matched, ranked);
    g.total = Math.max(every.length, g.matched.length);
    // Pagination and player grouping need the main line and total only. Use the
    // same full set of sibling offers when the group reaches the visible page.
    if (deferLadders) g.prepare = () => prepareLadder(g, every);
    else prepareLadder(g, every);
    out.push(g);
  }
  return out;
}

function prepareLadder(g, every) {
  if (g.lines) return;
  g.lines = ladder(every.length >= g.matched.length ? every : g.matched);
  g.match = new Set(g.matched.map(lineId));
  g.values = new Set(g.lines.map(r => Number(r.offer.line))).size;
  g.books = new Set(g.lines.map(r => r.offer.platform)).size;
  g.best = bestFor(g.lines, g.main.scout && g.main.scout.side);
}

/* Maps scopes longest first (owner 2026-11-12: Maps 1-2 lines before Map 1 lines; LoL BO5 Maps 1-3 first); other periods keep their order. */
const PERIOD_RANK = new Map([['maps13', 0], ['maps12', 1], ['map1', 2]]);
export const periodRank = p => (PERIOD_RANK.has(p) ? PERIOD_RANK.get(p) : 3);

/* Rows by player: each player once (in the order of their first row), their props under them by stat then period. */
export function groupPlayers(groups) {
  const players = new Map();
  for (const g of groups) { let p = players.get(g.player); if (!p) players.set(g.player, p = { key: g.player, first: g.main, props: [] }); p.props.push(g); }
  for (const p of players.values()) {
    const order = new Map();
    p.props.forEach((g, i) => { const k = g.main.market.stat; if (!order.has(k)) order.set(k, i); });
    p.props.sort((a, b) => order.get(a.main.market.stat) - order.get(b.main.market.stat) || periodRank(a.main.market.period) - periodRank(b.main.market.period) || String(a.main.market.period).localeCompare(String(b.main.market.period)));
    p.lines = p.props.reduce((n, g) => n + g.total, 0);
  }
  return [...players.values()];
}
