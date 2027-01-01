'use strict';
/* What a card says must be true of the number beside it (reader audit, Dec 31, 2026). Made-up players, the page's own functions. */
const assert = require('node:assert/strict'), {load} = require('./sport_cards_harness'), B = require('../web/v3/book-lines.js');
const HUB = 'web/upgrade-hub.js', PLAYER = 'web/v3/player.js', CARDS = 'web/upgrade-cards.js';
const num = v => typeof v === 'number' && Number.isFinite(v), esc = s => String(s ?? '');
const pct = v => (100 * v).toFixed(1) + '%', sideWord = s => s === 'over' ? 'Over' : 'Under', MINUS = '\u2212';
const now = Date.parse('2026-12-31T12:00:00Z'), odds = d => d >= 2 ? '+' + Math.round((d - 1) * 100) : MINUS + Math.round(100 / (d - 1));
const row = (book, label, line, x) => Object.assign({book, book_label: label, kind: 'dfs', line, line_type: 'standard', price_kind: 'multiplier', main: true,
  over: {offered: true, price: 1}, under: {offered: true, price: 1}, seen_at: '2026-12-31T11:50:00Z', id: 'nba|' + book + '|1'}, x);
const verdict = (kind, line, books, x) => Object.assign({kind, line, book: books[0], label: books[0].toUpperCase(), books}, x);
const strip = h => h.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();

const forecast = (scout, more, sport = 'nfl') => {
  const doc = {sports_card: Object.assign({part_label: 'Carries', games: [], forecast: {mean: 8, at: '2026-12-29T01:24:00Z', inputs: [], reasons: ['statistical_only']},
    detail: {ladder_scope: 'this_line', ladder: [{line: 6.5, stored: true, p_over: .501, p_under: .499, p_push: 0}]}}, more)};
  const f = load(CARDS, ['sports', 'REASONS', 'HEDGE', 'DVP'], {num, esc, pct, X: {}, n: (v, d) => num(v) ? v.toFixed(d) : '–', when: t => 'at ' + t, statName: () => 'Rush Yards',
    sec: (id, title, body) => ({id, title, body, includes: () => false}), note: t => '<p>' + t + '</p>', kv: xs => xs.filter(x => x[1] != null).map(([k, v]) => k + '=' + v).join(';'),
    table: (head, rows) => head.join('|') + rows.join(''), factorTable: () => '', splits: () => []});
  return f.sports({sport, offer: {line: 6.5}, player: {name: 'Example Player'}, market: {stat: 'rush_yds'}, scout}, doc);
};
const whyEnv = (r, H = {detailDoc: null, histSide: 'over'}) => ({num, esc, H, pct, sideWord, C: {printedChanceOf: (x, s) => x.scout['p_' + s], chanceNote: () => '', tallies: () => ({})}, PX: () => ({}),
  visibleSiblings: () => [], ctxRows: () => [], ctxVal: () => null, ctxRow: () => null, windowTally: () => null, offFact: () => null, usageOf: () => null, statOf: () => 'Shots'});
const linesCell = (names, env, file = HUB) => load(file, names, Object.assign({num, esc, pct, sideWord, notOffered: () => false, C: {oneSided: () => '', chanceNote: () => null}, nfP: q => q.scout.p_side,
  nfSide: q => q.scout.side, holdText: s => s.hold.short, quotes: []}, env));

/* the helpers this file has: an older page without them fails on its words, not on a missing name */
const have = (file, names) => names.filter(n => new RegExp('(?:function|const|var) ' + n + '\\b').test(require('./sport_cards_harness').read(file)));
/* the Lines tab's own tables, drawn by the page's file on a made-up page: rows = the board's cells [line and book, price, needs] for Over and Under */
function linesTab(lines, says, rows, note) {
  const cell = text => ({textContent: text, set innerHTML(h) { this.h = h; this.textContent = strip(h); }, get innerHTML() { return this.h || ''; }});
  const table = {rows: rows.map(r => ({cells: ['Side', ...r].map(cell)}))}, said = {nodeType: 3, nodeValue: note || ''}, V = {};
  const src = require('./sport_cards_harness').read('web/v3/book-lines.js');
  new Function('window', 'document', 'setTimeout', 'clearTimeout', 'module', src)({ScoutV3: V}, {addEventListener() {}, getElementById: () => null}, () => 0, () => {}, undefined);
  const r = {sport: 'nfl', event: {id: 'e1'}, player: {key: 'example-player'}, market: {stat: 'rush_yds', period: 'full_game'}, offer: {platform: 'prizepicks', offer_id: '1', line: 9.5}};
  const order = lines.map((x, i) => i), doc = {sport: 'nfl', prop: 'e1|example-player|rush_yds|full_game', lines, other: [], over: {order, say: says[0]}, under: {order, say: says[1]}};
  V.bookLinesHeld(r, doc, Date.now());
  V.bookLines(r, {features: {card_lines: true}, now: () => now, api: () => new Promise(() => {})}, 'over', (k, v) => odds(v), () => {});
  V.bookLinesTab({querySelector: s => s === '.h-best-lines table tbody' ? table : s === '.h-best-lines .h-history-note' ? {firstChild: said} : null, querySelectorAll: () => []}, r, (k, v) => odds(v));
  return {rows: table.rows.map(t => t.cells.slice(1).map(c => c.textContent)), note: said.nodeValue};
}
const cases = {
  the_best_line_keeps_what_it_needs() {
    const bk = (book, label, line, price) => row(book, label, line, {kind: 'sportsbook', price_kind: 'decimal', over: {offered: true, price}, under: {offered: true, price}});
    const lone = [bk('alpha', 'Alpha', 9.5, 1.8), row('beta', 'Beta', 10.5)], better = {kind: 'better', line: 9.5, book: 'alpha', label: 'Alpha', books: ['alpha']};
    const board = [['9.5 Alpha', '1.80', '55.6%'], ['10.5 Beta', '—', '—']];
    assert.deepEqual(linesTab(lone, [better, null], board).rows[0], ['9.5 Alpha', MINUS + '125', '55.6%']);
    assert.equal(linesTab(lone, [better, null], [['9.5 Alpha', '1.95', '51.3%'], board[1]]).rows[0][2], '—');      // that price has moved: so has what it needs
    assert.equal(linesTab(lone, [better, null], [['9.5 Gamma', '1.80', '55.6%'], board[1]]).rows[0][2], '—');      // another book's
    /* the board names the app, a sportsbook has the same line: the row stays the app's, with the app's own number */
    const two = [row('beta', 'Beta', 9.5), bk('alpha', 'Alpha', 9.5, 1.8), row('gamma', 'Gamma', 10.5)];
    assert.deepEqual(linesTab(two, [{kind: 'better', line: 9.5, book: 'beta', label: 'Beta', books: ['beta', 'alpha']}, null], [['9.5 Beta', 'Standard', '57.7%'], board[1]]).rows[0], ['9.5 Beta and 1 more', 'Standard', '57.7%']);
  },
  book_prices_inside_the_models_own_chance() {
    const at = s => forecast(s, null, 'nba').find(x => x.id === 'sp-forecast');
    for (const s of [{p_over: .501, validation: {books: 2, detail: 'Our model and 2 book prices on this prop, weighed together.'}}, {ap: 'model', p_over: .501, validation: {detail: 'Our model and 1 book price on this prop, weighed together.'}}]) {
      const x = at(s);
      assert.equal(x.title, 'Grader projection'); assert.doesNotMatch(x.body, /not an input/); assert.match(x.body, /The chance also holds book prices/);
      assert.match(x.body, /shown on the board for this line/);
      assert.equal(at({...s, p_over: .56}).title, 'Grader projection');             // the line's rung holds prices as well: never "our model alone"
      assert.doesNotMatch(at({...s, p_over: .56}).body, /shown on the board|own chance/);
    }
    assert.match(at({ap: 'model', p_over: .501, validation: {detail: "Our model's chance at this line."}}).body, /not an input/);
  },
  model_before_prices() {
    const at = s => forecast(s).find(x => x.id === 'sp-forecast');
    const own = at({ap: 'model+books', p_over: .543});
    assert.equal(own.title, 'Our model before prices');
    assert.doesNotMatch(own.body, /shown on the board|not an input/);
    assert.match(own.body, /50\.1%/);                                     // the number itself stays
    assert.equal(at({ap: 'form', p_over: .56}).title, 'Our model alone');
    const same = at({p_over: .501});
    assert.equal(same.title, 'Grader projection'); assert.match(same.body, /shown on the board for this line/); assert.match(same.body, /not an input/);
  },
  market_prices_not_at_this_line() {
    const {plainSource} = load(HUB, ['plainSource'], {});
    assert.equal(plainSource('3 market sources at this line'), '3 market prices');      // an older answer: true either way
    for (const s of ['3 market prices, moved to this line', '3 market prices, 1 moved to this line']) assert.equal(plainSource(s), s);
    const {marketChance} = load(PLAYER, ['marketChance'], {num, cap1: s => s});
    for (const source of ['3 market sources at this line', '3 market prices, moved to this line', '3 market prices, 1 moved to this line']) assert.equal(marketChance({}, {market: {available: true, p_over: .547, source}}, 'over').src, 'From 3 books');
  },
  a_push_is_named_beside_the_chance() {
    const page = (line, scout, note) => { const s = Object.assign({side: 'under', units: 0}, scout);
      return strip(load(HUB, ['decisionHtml', 'fullStop'], {SZ: {on: () => false, read: () => null, of: () => null, words: t => t}, num, esc, pct, sideWord, H: {histSide: 'under', detailState: 'ready'}, R: {me: {}}, window: {}, displayStake: x => x, visibleSiblings: () => [], myBooks: x => x,
        C: {onSlip: () => false, printedChanceOf: (r, sd) => r.scout['p_' + sd], chanceNote: () => note || null, oneSided: () => '', started: () => false, PLATFORMS: {}, buildable: () => false},
        contractLife: () => null, offFact: () => null, notOffered: () => false, unavailableReason: () => null, gradeChip: () => 'D'})
        .decisionHtml({sport: 'nfl', scout: s, market: {line_type: 'standard'}, offer: {line, platform: 'app', platform_label: 'App', over: {offered: true}, under: {offered: true}}})); };
    const say = /Counts decided results only\. Exactly 1 is a push\./;
    assert.match(page(1, {p_over: .465, p_under: .535}), say);
    assert.doesNotMatch(page(1.5, {p_over: .465, p_under: .535}), /is a push/);
    assert.doesNotMatch(page(1, {p_over: .4, p_under: .45}), /is a push/);              // the push has its own share there
    assert.doesNotMatch(page(1, {p_over: .465, p_under: .535}, 'excluding pushes'), /is a push/);
  },
  why_no_pick_is_said_in_the_head() {
    const page = s => strip(load(HUB, ['decisionHtml', 'fullStop'], {SZ: {on: () => false, read: () => null, of: () => null, words: t => t}, num, esc, pct, sideWord, H: {histSide: 'over', detailState: 'ready'}, R: {me: {}}, window: {}, displayStake: x => x, visibleSiblings: () => [], myBooks: x => x,
      C: {onSlip: () => false, printedChanceOf: () => null, chanceNote: () => null, oneSided: () => '', started: () => false, PLATFORMS: {}}, contractLife: () => null, offFact: () => null, notOffered: () => false})
      .decisionHtml({sport: 'soccer', research_only: true, scout: s, market: {line_type: 'standard'}, offer: {line: 68.5, platform: 'app', platform_label: 'App', over: {offered: true}, under: {offered: true}}}));
    const held = {ap: 'usual', side: null, hold: {code: 'no_side', reason: 'The model used none of this player’s past games'}};
    assert.match(page(held), /used none of this player’s past games\./); assert.doesNotMatch(page(held), /cannot be tracked/);
    assert.match(page({ap: 'form', side: 'over'}), /cannot be tracked on a slip yet/);
  },
  only_book_with_the_standard_line() {
    const doc = {lines: [row('underdog', 'Underdog', 6.5)], over: {order: [0], say: verdict('only', 6.5, ['underdog'])}, under: {order: [0], say: null}};
    assert.equal(B.say(doc, 'over', {line: 6.5}, odds, () => '', true), 'Only UNDERDOG has the standard line right now.');
    assert.equal(B.say(doc, 'over', {line: 6.5}, odds, () => ''), 'Only UNDERDOG lists this prop right now.');
    const r = {market: {stat: 'tackles', period: 'full_game'}}, q = (platform, line_type, stat = 'tackles') => ({offer: {platform}, market: {stat, period: 'full_game', line_type}});
    assert.equal(B.listedElsewhere([q('prizepicks', 'goblin')], r, 'underdog'), true);
    assert.equal(B.listedElsewhere([q('underdog', 'alternate'), q('prizepicks', 'goblin', 'sacks')], r, 'underdog'), false);
  },
  a_side_lines_own_chance_comes_first() {
    const standard = {offer: {line: 6.5}, market: {line_type: 'standard'}, scout: {side: 'under', p_side: .623}};
    const q = {offer: {line: 4.5}, market: {line_type: 'goblin'}, scout: {side: 'over', p_side: .468, std: {line: 6.5, grade: 'D'}, hold: {short: 'Standard line 6.5 · D'}}};
    assert.equal(strip(linesCell(['ownRead'], {quotes: [q, standard]}).ownRead(q)), 'Over 46.8% Standard line 6.5 · D Under');
    assert.equal(strip(linesCell(['ownRead'], {quotes: [q]}).ownRead(q)), 'Over 46.8% Standard line 6.5 · D');
    assert.equal(linesCell(['ownRead'], {quotes: [q]}).ownRead({...q, scout: {...q.scout, p_side: null}}), '');
  },
  but_joins_facts_that_disagree() {
    const env = n => ({num, cap1: s => s[0].toUpperCase() + s.slice(1), lineNum: Number, samePeriod3: () => true, series: () => Array(10).fill({value: 1}), split: () => ({over: n, under: 10 - n, push: 0, dec: 10})});
    const say = (p, side, over) => load(PLAYER, ['whyText'], env(over)).whyText({offer: {line: 58.5}, scout: {projection: p}}, {}, side);
    assert.equal(say(37.2, 'over', 4), 'Projected 37.2, line 58.5. Under in 6 of the last 10.');         // both against the side
    assert.equal(say(71.4, 'over', 4), 'Projected 71.4, line 58.5, but Under in 6 of the last 10.');
    assert.equal(say(71.4, 'under', 6), 'Projected 71.4, line 58.5. Over in 6 of the last 10.');
    assert.equal(say(37.2, 'over', 6), 'Projected 37.2, line 58.5, but Over in 6 of the last 10.');
    assert.equal(say(71.4, 'over', 6), 'Projected 71.4, line 58.5. Over in 6 of the last 10.');
  },
  one_recent_form_projection() {
    const panel = (scout, more, market = {stat: 'points'}) => load(PLAYER, ['matchupPanel'], {num, esc, unitOf: () => 'games'}).matchupPanel({record: {sport: 'cbb', market, scout, point_estimate: Object.assign({projection: 11.27, n: 12}, more)}});
    assert.doesNotMatch(panel({ap: 'form', projection: 9.6}), /11\.27|Recent form projection/);
    assert.match(panel({ap: 'books', projection: 9.6}), /Recent form projection.*11\.27/);
    assert.match(panel({ap: 'form', projection: 9.6}, {previous_clubs_only: true}), /Prior team form/);
    assert.match(panel({ap: 'form'}), /Recent form projection/);
    assert.match(panel({ap: 'form', projection: .2}, {}, {stat: 'first_goal_scorer'}), /Recent form projection/);
  },
  every_market_book_names_its_line() {
    const src = require('./sport_cards_harness').read(HUB);
    const {mrow} = linesCell(['mrow'], {H: {}, price: v => v == null ? '—' : esc(v)});
    assert.match(strip(mrow({platform: 'x', platform_label: 'Example Book', line: 48.5, over: 1.77, under: 1.95, chance: .525}, true)), /Example Book 48\.5 1\.77 1\.95 52\.5%/);
    assert.ok(src.includes('extra.map(b=>mrow(b,true))') && !src.includes('mrow(b,false)'));
  },
  one_exchange_price_says_which() {
    const src = require('./sport_cards_harness').read(HUB), at = src.indexOf('    const price=v=>v==null?');
    const f = new Function('esc', 'pairCents', src.slice(at, src.indexOf('\n', at)) + 'return price;')(esc, have(HUB, ['pairCents']).length ? load(HUB, ['pairCents'], {}).pairCents : null);
    assert.deepEqual([' / 0.45', '0.42 / ', '0.425 / 0.45', 1.9, null].map(f), ['ask 45¢', 'bid 42¢', '42.5¢ / 45¢', '1.9', '—']);     // cents, as in Books and lines
    const old = require('./sport_cards_harness').read('web/upgrade.js'), i = old.indexOf('price = (v) => (v == null ? "--"');
    assert.equal(new Function('esc', 'const ' + old.slice(i, old.indexOf('\n', i)) + 'return price;')(esc)(' / 0.45'), 'ask 45¢');
    const {oddsRows} = load(CARDS, have(CARDS, ['oddsRows', 'pairCents']), {num, PICKEM: []});
    const rows = oddsRows({offer: {}}, {market_books: {other: [{platform: 'polymarket', line: 9.5, over: ' / 0.45', under: null}]}}, {});
    assert.equal(rows[0].over.bidask, 'ask 45¢');
    const held = oddsRows({offer: {}}, {sports_card: {quotes: [{platform: 'kalshi', line: 9.5, over: {bid: .42, ask: .45}, under: {ask: .58}}]}}, {});
    assert.deepEqual([held[0].over.bidask, held[0].under.bidask], ['42¢ / 45¢', 'ask 58¢']);
  },
  codes_never_reach_the_page() {
    const one = forecast({p_over: .501}, {forecast: {mean: 8, inputs: [], reasons: ['outside_validated_population', 'proj_mean:pmf', 'same_line']}}).find(x => x.id === 'sp-forecast');
    assert.doesNotMatch(one.body, /[a-z]_[a-z]/); assert.match(one.body, /Kalshi lists this exact line/);
    const t = stats('nfl', [['Teammates', 'Example Mate', 'injured_reserve'], ['Teammates', 'Other Mate', 'out'], ['Matchup', 'Venue', 'home']]);
    assert.match(t, /Example Mate Injured reserve/); assert.match(t, /Other Mate Out/); assert.match(t, /Venue home/); assert.doesNotMatch(t, /injured_reserve/);
  },
  a_side_some_books_do_not_take() {
    const rows = [row('prizepicks', 'PrizePicks', 8.5), row('fanduel', 'FanDuel', 8.5, {kind: 'sportsbook', price_kind: 'decimal', over: {offered: true, price: 1.9}, under: null})];
    const doc = n => ({lines: rows, over: {order: [0, 1]}, under: {order: [0, 1], say: verdict('offered', 8.5, n)}});
    const say = n => B.say(doc(n), 'under', {line: 8.5}, odds, () => '');
    assert.equal(say(['prizepicks']), 'Only PRIZEPICKS offers the Under 8.5 right now.');
    assert.equal(say(['prizepicks', 'underdog', 'sleeper']), 'PRIZEPICKS and 2 more offer the Under 8.5 right now.');
    assert.equal(B.tabBest(doc(['prizepicks']), 'under', odds).who, 'PRIZEPICKS only');
    const open = doc(['prizepicks']); open.under.say.unsure = true;                       // another book's sides are not known
    assert.equal(B.say(open, 'under', {line: 8.5}, odds, () => ''), 'PRIZEPICKS offers the Under 8.5 right now.');
    assert.equal(B.tabBest(open, 'under', odds).who, 'PRIZEPICKS');
  },
  the_named_book_shows_its_price() {
    const best = (x, kind = 'better') => { const b = B.tabBest({lines: [x, row('other', 'Other', 230.5)], over: {order: [0, 1], say: verdict(kind, x.line, [x.book])}}, 'over', odds); return [b.who, b.price]; };
    assert.deepEqual(best(row('kalshi', 'Kalshi', 224.5, {kind: 'exchange', price_kind: 'ask', over: {offered: true, price: .58}})), ['KALSHI', '58¢']);
    assert.deepEqual(best(row('hotstreak', 'HotStreak', 9.5, {over: {offered: true, price: 1.53}})), ['HOTSTREAK', '1.53x']);
    assert.deepEqual(best(row('prizepicks', 'PrizePicks', 9.5, {over: {offered: true, price: null}})), ['PRIZEPICKS', 'Standard']);
    assert.deepEqual(best(row('bookx', 'Book X', 9.5, {kind: 'sportsbook', price_kind: 'decimal', over: {offered: true, price: 1.8}}), 'only'), ['Book X', MINUS + '125']);
  },
  the_lines_tab_as_it_is_drawn() {
    const q = (platform, line, line_type, scout, o = {offered: true, payout: 1.9}) => ({sport: 'nfl', offer: {offer_id: platform + line, platform, platform_label: platform, line, over: o, under: o}, market: {line_type}, scout});
    const std = q('App A', 6.5, 'standard', {side: 'under', p_side: .623, grade: 'D'}), side = q('App B', 4.5, 'goblin', {side: 'over', p_side: .468, std: {line: 6.5, grade: 'D'}, hold: {short: 'Standard line 6.5 · D'}});
    const bk = [['App C', 6.5, 'c', '1.79x', '1.77x', {h: 'No clear side', t: 'x'}], ['Underdog', 5.5, 'underdog', '0.63', null, null], ['Exchange', .5, 'novig', null, '0.82', {expires_at: 'x'}]];
    const doc = {market_books: {same: [{platform: 'z', platform_label: 'Book Z', line: 6.5, over: 1.77, under: 1.95, chance: .525}], other: [{platform: 'y', platform_label: 'Book Y', line: 7.5, over: '0.42 / 0.45', under: ' / 0.58', chance: .435}]}};
    const html = load(HUB, have(HUB, ['linesHtml', 'askCents', 'pairCents']), {num, esc, pct, sideWord, MX: {}, H: {detail: 'k', detailDoc: doc}, exchanges: new Map(), PICKEM: ['prizepicks', 'underdog'], visibleSiblings: () => [], myBooks: () => [std, side], bestOf: () => ({bk}),
      C: {PLATFORMS: {}, oneSided: () => '', verdictText: () => 'D Under', lineLabel: () => 'Goblin', chanceNote: () => null}, notOffered: () => false, nfP: x => x.scout.p_side, nfSide: x => x.scout.side, holdText: x => x.hold.short,
      key: x => x.offer.offer_id, V3UI: () => true, PX: () => ({odds: () => ''}), pxCtx: () => ({}), R: {me: {}}, age: String}).linesHtml(std);
    const text = strip(html);
    assert.match(text, /App B Goblin 4\.5 [^A-Z]*Over 46\.8% Standard line 6\.5 · D Under/);      // its own chance, then the standard line's letter and side
    assert.match(text, /App C 6\.5 1\.79x 1\.77x Under 62\.3%/);
    assert.match(text, /Exchange 0\.5 Not offered 82¢ —/);
    assert.match(text, /Underdog 5\.5 0\.63 Not offered —/);                    // each row's own book decides: a pick'em payout is no ask
    assert.match(text, /Book Z 6\.5 1\.77 1\.95 52\.5%/);
    assert.match(text, /Book Y 7\.5 42¢ \/ 45¢ ask 58¢ 43\.5%/);                 // one unit for an exchange price on the whole tab
  },
  one_line_has_one_read() {
    const std = {offer: {line: 236.5}, market: {line_type: 'standard'}, scout: {side: 'over', p_side: .507, grade: 'Lean'}}, none = {h: 'No clear side', t: 'x'};
    const read = (quotes, line, f) => linesCell(['lineRead', 'factRead'], {quotes}).lineRead(line, f);
    assert.equal(read([std], 236.5, none), 'Lean Over 50.7%');
    assert.equal(read([{...std, scout: {...std.scout, grade: 'B'}}], 236.5, none), 'Over 50.7%');         // a letter also counts that app's payout
    assert.equal(read([std], 237.5, none), 'No grade: No clear side');
    assert.equal(read([{...std, market: {line_type: 'goblin'}}], 236.5, none), 'No grade: No clear side');
    assert.equal(read([std], 236.5, {h: 'Side not offered', t: 'x'}), 'No grade: Side not offered');
  },
  one_count_of_books() {
    /* as drawn: the sentence under the best lines counts the books of the block above it */
    assert.equal(linesTab([row('alpha', 'Alpha', 9.5), row('beta', 'Beta', 9.5), row('gamma', 'Gamma', 10.5)], [null, null], [['—', '—', '—'], ['—', '—', '—']], 'Across 8 books: the lowest line').note, 'Across 3 books: the lowest line');
    const doc = {lines: ['a', 'b', 'c'].map(b => row(b, b, 1.5)), over: {order: [0, 1, 2]}};
    assert.equal(B.acrossText(doc, 'over', now, 'Across 2 books: the Over\'s best line'), 'Across 3 books: the Over\'s best line');
    doc.lines[2].expires_at = '2026-12-31T11:00:00Z';
    assert.equal(B.acrossText(doc, 'over', now, 'Across 8 books: x'), 'Across 2 books: x');
    assert.match(require('./sport_cards_harness').read('web/v3/book-lines.js'), /acrossText\(d, sideOn, now, first\.nodeValue\)/);
  },
  two_tabs_average_the_same_games() {
    const g = v => ({value: v}), doc = {history: {series: Array(20).fill(g(30))}}, r = {sport: 'nba', offer: {line: 35.5}, market: {}, scout: {}};
    const grid = study => strip(load(PLAYER, have(PLAYER, ['genericGrid', 'lowCount', 'winLabel', 'delta', 'fx', 'raw', 'series']), {num, esc, MINUS, lineNum: Number, samePeriod3: () => true, unitOf: () => 'games', statRow: (a, b, c) => a + ' ' + b + ' ' + c + ';'}).genericGrid(r, doc, study));
    const rows = [...Array(20).fill(g(31)), ...Array(20).fill(g(90))];
    assert.match(grid({comparable: true, researchState: 'ready', rows}), /shown 20.*Average L20 31\.0/);
    assert.match(grid({comparable: true, researchState: 'loading', rows}), /Average L20 30\.0/);
    assert.match(grid(null), /Average L20 30\.0/);
  },
  no_work_he_never_does() {
    const S = (label, mean) => ({label, windows: [{window: 'L5', mean, n: 5}, {window: 'L10', mean, n: 10}]});
    const use = sport => forecast({}, {forecast: null, stats: [S('Targets', 3.6), S('Carries', 0), S('Pass attempts', 0)]}, sport).find(x => x.id === 'sp-usage').body;
    for (const sport of ['nfl', 'cfb']) { assert.match(use(sport), /Targets/); assert.doesNotMatch(use(sport), /Carries|Pass attempts/); }
    assert.match(use('nba'), /Carries/);
    const t = stats('nfl', [['Averages', 'Targets, L3', 6], ['Averages', 'Targets, L10', 0], ['Averages', 'Carries, L3', 0], ['Averages', 'Carries, L10', 0]]);
    assert.match(t, /Targets, L3 6/); assert.match(t, /Targets, L10 0/); assert.doesNotMatch(t, /Carries/);
  },
  a_block_is_named_for_what_it_holds() {
    const page = (sport, stat, unit, volume, more) => { const r = {sport, market: Object.assign({period: 'full_game'}, more)};
      return strip(load(HUB, ['workloadHtml'], {num, esc, H: {histN: 10}, statOf: () => stat}).workloadHtml(r, {history: {series: [1, 2, 3].map(value => ({value, unit, volume}))}}).match(/<h3>.*?<\/h3>/)[0]); };
    assert.equal(page('cfb', 'Kicking Points'), 'Recent results');
    assert.equal(page('cfb', 'Rush Yards', 'rush_att', 12), 'Offensive volume');
    assert.equal(page('cbb', 'Points'), 'Recent results');
    assert.equal(page('nhl', 'Hits', 'minutes', 11), 'Ice time & hits');
    assert.equal(page('nhl', 'Shots on Goal', undefined, undefined, {period: 'first_period', period_label: '1st period'}), '1st period shots on goal');
    assert.equal(page('nhl', 'Saves', 'shots_against', 30), 'Shots faced');
    const body = require('./sport_cards_harness').read(HUB);
    assert.equal(body.split('workloadHtml(r,').length - 1, 2);              // its definition and one place: the Stats tab
  },
  two_times_have_two_names() {
    const f = x => forecast({p_over: .501}, {forecast: Object.assign({mean: 1, inputs: [], reasons: []}, x)}).find(s => s.id === 'sp-forecast').body;
    const two = f({at: '2026-12-31T02:08:00Z', projection_at: '2026-12-31T13:06:00Z'});
    assert.match(two, /Chance forecast made=at 2026-12-31T02:08/); assert.match(two, /Projection updated=at 2026-12-31T13:06/); assert.doesNotMatch(two, /Projected at/);
    const one = f({at: '2026-12-31T02:08:00Z'});
    assert.match(one, /Forecast made=at/); assert.doesNotMatch(one, /Projection updated|Chance forecast/);
  },
  a_deadline_is_no_read() {
    const {factRead} = linesCell(['factRead'], {});
    assert.equal(factRead({expires_at: '2026-12-31T13:00:00Z'}), '—');
    assert.equal(factRead(null), '—');
    assert.equal(factRead({t: '2026-12-31T11:00:00Z'}), 'No lean');              // a real read without a side
    assert.equal(factRead({sd: 'under', g: 'B', p: .6}), 'B Under 60.0%');
  },
  an_ask_is_cents() {
    const {askCents, bestText, bestSay} = load(HUB, have(HUB, ['askCents', 'bestText', 'bestSay']), {num, pct, sideWord, PICKEM: ['prizepicks', 'underdog']});
    assert.equal(askCents('novig', '0.82'), '82¢'); assert.equal(askCents('fanduel', '1.71'), '1.71'); assert.equal(askCents('underdog', '0.63x'), '0.63x');
    assert.equal(askCents('novig', null), null); assert.equal(askCents('sleeper', '1.69x'), '1.69x');
    const x = {line: .5, short: 'NV', label: 'Novig', book: 'novig', price: '0.58'};
    assert.match(bestText(x, 'under'), /58¢$/); assert.match(bestSay(x, 'under'), /at 58¢/);
    const src = require('./sport_cards_harness').read(HUB), at = src.indexOf('const side=(v,bk)=>'), side = at > 0 && new Function('askCents', src.slice(at, src.indexOf(';', at) + 1) + 'return side;')(askCents);
    assert.equal(side('0.82', 'novig'), '82¢'); assert.equal(side('', 'novig'), 'Listed'); assert.equal(side(null, 'novig'), 'Not offered');
  },
  same_line_is_not_same_price() {
    const uni = row('unibet', 'Example Book (AU)', .5, {kind: 'sportsbook', price_kind: 'decimal', over: null, under: {offered: true, price: 2.08}});
    const doc = xs => ({lines: xs, under: {order: xs.map((x, i) => i), say: verdict('same', .5, xs.map(x => x.book))}});
    const a = B.tabBest(doc([row('prizepicks', 'PrizePicks', .5), uni]), 'under', odds);
    assert.deepEqual([a.who, a.price], ['Example Book (AU)', '+108']);
    const b = B.tabBest(doc([row('prizepicks', 'PrizePicks', .5), row('underdog', 'Underdog', .5)]), 'under', odds);
    assert.deepEqual([b.who, b.price], ['Same line at every book', '']);
  },
  a_forecast_without_his_games_is_not_described() {
    const text = "The model used none of this player's past games at this stat";
    const {ownNone} = load(PLAYER, ['ownNone'], {});
    assert.equal(ownNone({scout: {side: null, p_side: null, hold: {code: 'no_side', reason: text}}}), true);
    assert.equal(ownNone({scout: {side: 'over', p_side: .6, hold: {reason: text}}}), false);
    assert.equal(ownNone({scout: {side: null, p_side: null}}), false);
    const t = (scout) => stats('soccer', [['Used in forecast', 'Forecast sample', '0 completed games'], ['Used in forecast', 'Prediction method', 'x'], ['Match', 'Venue', 'Example Field']], scout);
    assert.doesNotMatch(t({side: null, p_side: null}), /0 completed|Prediction method/);
    assert.match(t({side: 'over', p_side: .6}), /Prediction method/);
  },
  no_pick_has_no_support_or_risk() {
    const facts = lean => ({scout: [{html: 'P', dir: 0}], for: [{html: 'F', dir: 1}], risk: [{html: 'K', dir: -1}], also: [], lvu: [], lean, side: 'over', graded: false});
    const page = (lean, off) => load(HUB, ['whyHtml', 'leanTitle'], {num, esc, H: {}, whyFacts: () => facts(lean), offFact: () => off || null, researchSport: () => false, sideWord, C: {printedChanceOf: () => null}}).whyHtml({offer: {line: 68.5}, scout: {side: lean}});
    const none = page(null);
    assert.doesNotMatch(none, /What could go wrong|What points|that point|is-for|is-against/); assert.match(strip(none), /At this line F K/);
    assert.match(page('over'), /What could go wrong/);
    assert.match(page(null, {model_side: 'over'}), /What could go wrong/);
    const head = sc => strip(load(PLAYER, ['ev3Html'], {num, esc, part: () => true, lineNum: Number, sideOf: () => 'over', cap1: s => s[0].toUpperCase() + s.slice(1), samePeriod3: () => true, series: () => [], RES3: ''})
      .ev3Html({sport: 'soccer', offer: {line: 68.5}, market: {}, scout: sc}, {}, {}, 'x', false));
    assert.match(head({side: null}), /What the numbers say at this line\./);
    assert.match(head({side: 'over'}), /What the numbers say about Over 68\.5\./);
  },
  one_quote_one_check_time() {
    const x = row('prizepicks', 'PrizePicks', 68.5), doc = {lines: [x], other: [], over: {order: [0], say: null}, under: {order: [0], say: null}};
    const offer = {line: 68.5, seen_at: '2026-12-31T11:59:00Z', over: {offered: true, payout: 1}, under: {offered: true, payout: 1}};
    const ctx = quote => ({side: 'over', now, odds, id: x.id, here: {line: 68.5}, logo: () => '', quote});
    assert.match(B.html(doc, ctx(offer)), /1 min ago/); assert.match(B.tabHtml(doc, ctx(offer)), /checked 1 min ago/);
    for (const q of [null, {...offer, line: 69.5}, {...offer, over: {offered: true, payout: 1.2}}, {...offer, under: {offered: false}}, {...offer, seen_at: '2026-12-31T11:40:00Z'}]) assert.match(B.html(doc, ctx(q)), /10 min ago/);
    const o = {platform: 'prizepicks', offer_id: '1', revision: 'a', line: 68.5, seen_at: '2026-12-31T11:50:00Z'};
    assert.equal(B.quoteOf({offer: o}, {offer: {...o, seen_at: '2026-12-31T11:59:00Z'}}).seen_at, '2026-12-31T11:59:00Z');
    assert.equal(B.quoteOf({offer: o}, {offer: {...o, revision: 'b', seen_at: '2026-12-31T11:59:00Z'}}).seen_at, o.seen_at);
  },
  a_tennis_player_has_no_team() {
    const page = sport => load(HUB, have(HUB, ['askHtml', 'ASKS', 'askMarks', 'askChoice', 'askHint', 'zeroWords']), {smallAsk: null, num, esc, sideWord, pct, key: () => 'k', detailRev: () => '1', H: {histSide: 'over'}, G: {key: 'k|1|over', turns: []}, R: {me: {features: {genie: true}}}, launched: () => true,
      window: {}, C: {tallies: () => ({}), printedChanceOf: () => null, chanceNote: () => null}, hltvOnly: () => false, visibleSiblings: () => [], conversation: () => ''}).askHtml({sport, scout: {}, offer: {line: 1.5}, player: {name: 'Example Player'}, market: {stat_label: 'Aces', period_label: 'Match'}});
    assert.match(page('nba'), /Best on team/); assert.doesNotMatch(page('tennis'), /Best on team/); assert.match(page('tennis'), /Past results/);
  },
  a_goal_average_adds_up() {
    const doc = {history: {series: Array.from({length: 20}, (_, i) => ({value: i === 3 ? 1 : 0}))}};
    const grid = (sport, stat, line) => strip(load(PLAYER, have(PLAYER, ['genericGrid', 'lowCount', 'winLabel', 'delta', 'fx', 'raw', 'series']), {num, esc, MINUS, lineNum: Number, samePeriod3: () => true, unitOf: () => 'games', statRow: (a, b, c) => a + ' ' + b + ' ' + c + ';'})
      .genericGrid({sport, offer: {line}, market: {stat}, scout: {}}, doc));
    for (const [sport, stat] of [['nhl', 'goals'], ['nhl', 'blocked_shots'], ['soccer', 'goals'], ['soccer', 'assists'], ['nfl', 'rush_rec_td'], ['cfb', 'rec_td'], ['nba', 'blocks']])
      assert.match(grid(sport, stat, .5), new RegExp('Average L20 0\\.05 ' + MINUS + '0\\.45'), sport + ' ' + stat);
    assert.match(grid('nhl', 'shots_on_goal', 1.5), /Average L20 0\.1 /);
    const {resF} = load(HUB, have(HUB, ['resF', 'lowCount', 'f1']), {dotaFP: () => false, dotaFP2: String});
    assert.equal(resF({record: {sport: 'nhl', offer: {line: .5}, market: {stat: 'goals'}}})(.05), '0.05');
    assert.equal(resF({record: {sport: 'nba', offer: {line: .5}, market: {stat: 'blocks'}}})(.05), '0.05');
    assert.equal(resF({record: {sport: 'nba', offer: {line: 1.5}, market: {stat: 'blocks'}}})(.05), '0.1');
    const block = line => strip(load(HUB, have(HUB, ['workloadHtml', 'lowCount']), {num, esc, H: {histN: 20}, statOf: () => 'Goals'}).workloadHtml({sport: 'nhl', offer: {line}, market: {stat: 'goals', period: 'full_game'}},
      {history: {series: doc.history.series.map(g => ({...g, unit: 'minutes', volume: 15}))}}));
    assert.match(block(.5), /15\.0 min avg .* 0\.05 avg$/); assert.match(block(1.5), / 0\.1 avg$/);
    const games = doc.history.series.map((g, i) => ({pl: true, v: g.value, d: '2026-12-01', s: 1, o: 'EX'}));
    const f = load(CARDS, ['sports', 'summary', 'median', 'outcome', 'HEDGE', 'DVP'], {num, esc, pct, X: {}, sd: () => 0, n: (v, d) => num(v) ? v.toFixed(d) : '–', when: String, dayYear: String, statName: () => 'Rec TDs', sec: (id, title, body) => ({id, body, includes: () => false}),
      note: () => '', kv: xs => xs.map(x => x[0] + '=' + x[1]).join(';'), table: (h, xs) => xs.join(''), factorTable: () => '', splits: () => [{label: 'Home', n: 20, mean: .05, median: 0, over: 1, under: 19, push: 0}]});
    const parts = line => f.sports({sport: 'nfl', offer: {line}, player: {name: 'Example Player'}, market: {stat: 'rec_td'}, scout: {}}, {sports_card: {part_label: 'Snaps', games, next_opp: 'EX'}});
    const low = parts(.5), text = strip(low.find(x => x.id === 'sp-splits').body);
    assert.match(text, /L20 20 0\.05 0\.0/); assert.match(text, /Home 20 0\.05/); assert.match(low.find(x => x.id === 'sp-matchup').body, /Average=0\.05 rec tds/);
    assert.match(strip(parts(1.5).find(x => x.id === 'sp-splits').body), /L20 20 0\.1 0\.0/);
    const src = require('./sport_cards_harness').read(PLAYER);                      // the average sentences of the Overview, Evidence and Trends
    assert.doesNotMatch(src, /fx\((?:avg|a5|b5|now\.avg|prev\.avg|hh\.avg|Math\.abs\(gap\)), 1\)/);
  },
  the_total_and_the_chance_are_two_facts() {
    const r = more => ({sport: 'nhl', offer: {line: 1.5}, player: {}, event: {}, market: {stat: 'shots_on_goal'}, scout: Object.assign({side: 'under', grade: 'B', projection: 1.2, p_side: .617, p_under: .617}, more)});
    const f = more => { const x = r(more); return load(HUB, ['whyFacts', 'f1'], whyEnv(x)).whyFacts(x).scout; };
    const two = f({workload_games: 33});
    assert.equal(two.length, 2);
    assert.match(two[0].html, /Grader projects <b>1\.2/); assert.doesNotMatch(two[0].html, /61\.7/); assert.equal(two[0].used, false);
    assert.match(two[1].html, /61\.7%<\/b> chance Under 1\.5/);     assert.equal(two[1].used, true);
    /* hockey and college: a total on the other side takes the letter away, so it is never called unused; it only says what it does */
    const drawn = (sport, more) => { const x = {...r(more), sport}, e = whyEnv(x); Object.assign(e, {researchSport: () => false, leanTitle: () => true, keyStatsHtml: () => ''}); return load(HUB, ['whyHtml', 'whyFacts', 'f1'], e).whyHtml(x).replace(/<p class="h-why-key">.*?<\/p>/, ''); };
    for (const [sport, more] of [['nhl', {workload_games: 33}], ['cbb', {workload_games: 12}], ['cbb', {rotation: {minutes: 30, games: 9}}]]) {
      const t = drawn(sport, more);
      assert.doesNotMatch(t, /Not used in the grade/); assert.match(strip(t), /Grader projects 1\.2 Shots, 0\.3 below the 1\.5 line \(no letter when this points the other way\)/);
      assert.match(strip(t), /Used in the grade: 61\.7% chance Under 1\.5/); assert.doesNotMatch(strip(t), /Used in the grade: Grader projects/);
      assert.doesNotMatch(drawn(sport, {...more, grade: null}), /no letter when/);
    }
    /* NBA: no side and no letter without the projection on that side: it is used in the grade */
    const nba = strip(drawn('nba', {rotation: {minutes: 30, games: 9}}));
    assert.doesNotMatch(nba, /Not used in the grade/); assert.match(nba, /Used in the grade: Grader projects 1\.2 Shots, 0\.3 below the 1\.5 line · 61\.7% chance Under/);
    assert.equal(f({}).length, 1); assert.equal(f({})[0].used, true);
  },
};
function stats(sport, rows, scout = {}) {
  return strip(load(HUB, ['statsHtml', 'factText', 'HEDGE_RX'], {num, esc, displayStake: s => s, C: {}, PX: () => ({})}).statsHtml({sport, scout}, {context: {rows: rows.map(([group, label, value]) => ({group, label, value}))}}, []));
}
(async () => { await cases[process.argv[2]](); process.stdout.write('ok'); })().catch(e => { console.error(e); process.exit(1); });
