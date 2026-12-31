'use strict';
const assert = require('node:assert/strict'), {load} = require('./sport_cards_harness');
const HUB = 'web/upgrade-hub.js', PLAYER = 'web/v3/player.js', STUDY = 'web/v3/player-study.js';
const num = v => typeof v === 'number' && Number.isFinite(v), esc = s => String(s ?? '');
const cases = {
  title() {
    const {leanTitle, fullStop} = load(HUB, ['leanTitle', 'fullStop'], {num});
    for (const side of ['over', 'under']) {
      assert.equal(leanTitle(side, .542, 'model'), true);
      assert.equal(leanTitle(side, .5, null), true);
      assert.equal(leanTitle(side, null, null), true);             // no printed chance: as before
      for (const p of [.499, .478, .364, .082]) assert.equal(leanTitle(side, p, 'model'), false);
      assert.equal(leanTitle(side, .542, 'payout'), false);
    }
    assert.equal(leanTitle(null, .6, null), false);
    assert.equal(fullStop('No chance on this line'), 'No chance on this line.');
    assert.equal(fullStop('Done. '), 'Done.');
    assert.equal(fullStop(null), '');
  },
  why() {
    const r = {sport: 'nhl', offer: {line: 1, platform_label: 'App', platform: 'app'}, player: {}, event: {}, market: {stat_label: 'Points', stat: 'points'},
      scout: {side: 'under', projection: 1.2, p_side: .6, p_under: .6, ap: 'model'}};
    const H = {detailDoc: {h2h: {opponent: 'ZZZ', n: 1, over: 0, under: 0, push: 1, avg: 1}}};
    const env = {num, esc, H, C: {printedChanceOf: (x, s) => x.scout['p_' + s], chanceNote: () => '', tallies: () => ({})}, pct: v => (100 * v).toFixed(1) + '%',
      sideWord: s => s === 'over' ? 'Over' : 'Under', PX: () => ({}), visibleSiblings: () => [], ctxRows: () => [], ctxVal: () => null, ctxRow: () => null, windowTally: () => null, offFact: () => null, usageOf: () => null};
    const {whyFacts} = load(HUB, ['whyFacts', 'decidedOf', 'countOf', 'pushNote', 'f1'], env), text = () => JSON.stringify(whyFacts(r));
    assert.match(text(), /Vs ZZZ: 1 past meeting, landed on the line/);
    assert.doesNotMatch(text(), /0<\/b> of|1 meetings/);
    Object.assign(H.detailDoc.h2h, {n: 2, push: 2});
    assert.match(text(), /2 past meetings, all landed on the line/);
    Object.assign(H.detailDoc.h2h, {n: 2, push: 1, under: 1});
    assert.match(text(), /in <b>1<\/b> of <b>1<\/b> decided meeting <small>\(2 meetings, 1 push\)/);
    assert.match(text(), /Grader projects <b>1.2<\/b>/);
    r.scout.ap = 'payout';
    assert.doesNotMatch(text(), /Grader projects|Grader gives/);
    assert.match(text(), /Payout estimate <b>60.0%<\/b> Under 1/);
  },
  form() {
    const game = v => ({value: v}), rows = (a, b) => [...Array(5).fill(game(a)), ...Array(5).fill(game(b))];
    const env = side => ({num, esc, fx: (v, n) => v.toFixed(n), cap1: s => s.charAt(0).toUpperCase() + s.slice(1), MINUS: '-', RES3: '', samePeriod3: () => true,
      series: d => d.series, lineNum: Number, sideOf: () => side, chartN: (id, all) => ({n: all.length}), split: () => ({over: 5, under: 5, push: 0, n: 10, dec: 10}),
      unitOf: () => 'games', historyThrough: () => '', part: () => true});
    const groupOf = (html, open, tag) => { const at = html.indexOf('Last 5 average'); assert.ok(at > 0); return [...html.slice(0, at).matchAll(tag)].pop()[1]; };
    // [last five, the five before, Over's group]: up and above, up but below, down but above, down and below; line 10
    const table = [[12, 11, 'for'], [9, 8, 'ctx'], [11, 12, 'ctx'], [8, 9, 'against']], flip = {for: 'against', against: 'for', ctx: 'ctx'};
    for (const side of ['over', 'under']) for (const [a, b, over] of table) {
      const {ev3Html, key2Html} = load(PLAYER, ['ev3Html', 'key2Html', 'formSide'], env(side));
      const r = {sport: 'nfl', offer: {line: 10}, market: {}, scout: {side}}, doc = {series: rows(a, b), h2h: {opponent: 'ZZZ', n: 1, over: 0, under: 0}};
      const want = side === 'over' ? over : flip[over], ev = ev3Html(r, doc, {}, 'x', false);
      assert.equal(groupOf(ev, 0, /v3p-ev3__g is-(\w+)/g), want, side + a + b);
      assert.doesNotMatch(ev, /Against ZZZ/);                       // a 0-and-0 head-to-head says nothing
      const k2 = key2Html(r, {series: rows(a, b)}, {}, 'x');
      if (k2.includes('Last 5 average')) assert.equal(groupOf(k2, 0, /<li class="is-(\w+)/g), want);
      // key2 prints one item a group; the shared rule itself:
      const {formSide} = load(PLAYER, ['formSide'], {});
      assert.equal(Math.sign(formSide(a, b, 10, side === 'under' ? -1 : 1)), {for: 1, against: -1, ctx: 0}[want]);
    }
  },
  ties() {
    const {countLine} = load(STUDY, ['counts', 'inParts', 'countLine'], {});
    for (const stat of ['breakpoints_won', 'passes_attempted', 'goals_assists', 'clearances', 'shots_assisted', 'rec_yds', 'sacks_taken']) assert.equal(countLine({stat}, 3.5), true, stat);
    assert.equal(countLine({stat: 'fantasy_goalie'}, 32.5), false);
    assert.equal(countLine({stat: 'pp_0123456789abcdef', stat_label: 'Fantasy Score'}, 32.5), false);
    assert.equal(countLine({stat: 'sacks'}, .5), false);            // half sacks are counted
    assert.equal(countLine({stat: 'other'}, 32.25), false);
    const c = line => ({r: {sport: 'tennis', market: {stat: 'breakpoints_won', period: 'match'}, offer: {over: {offered: true}, under: {offered: true}}, event: {}}, line, doc: {}});
    const {guide} = load(STUDY, ['guide', 'counts', 'inParts', 'countLine'], {esc, cap: s => s, text: () => ''});
    assert.match(guide(c(3.5), {}), /3 or fewer/); assert.match(guide(c(3.5), {}), /4 or more/);
    assert.doesNotMatch(guide(c(3.5), {}), /tie rules/);
    assert.match(guide(c(4), {}), /tie rules/);
  },
  lines() {
    const row = (platform, over, under) => ({sport: 'nhl', offer: {platform, platform_label: platform, line: 5.5, over, under}, market: {line_type: 'standard'}, scout: {}, player: {}, event: {}});
    const off = {offered: false}, on = (x = {}) => ({offered: true, ...x}), none = 'No verified price for this exact player market.';
    let doc = {}, best = null, quotes = [], edge = null;
    const env = {num, esc, MX: {}, H: {detail: 'k'}, key: () => 'k', EXTRA: [], PICKEM: ['prizepicks', 'underdog'], exchanges: new Set(), pct: v => v + '%', sideWord: s => s === 'over' ? 'Over' : 'Under',
      C: {PLATFORMS: {underdog: {}, fanduel: {kind: 'decimal'}}, lineLabel: () => 'Demon', oneSided: () => null, verdictText: () => ''}, age: () => '', PX: () => ({odds: () => ''}),
      pxCtx: () => ({}), mxDoc: () => doc, mxRow: () => edge, bestOf: () => best, visibleSiblings: () => quotes, myBooks: x => x, bestLinesHtml: r => fns.bestLinesHtml(r),
      mxWhy: () => doc.why || 'No sportsbook prices this line right now.', mxSay: () => 'edge', ptsText: () => '+1.0'};
    const fns = load(HUB, ['bestLinesHtml', 'sportsbookId'], env), {linesHtml} = load(HUB, ['linesHtml', 'sportsbookId'], env);
    const all = r => { env.H.detailDoc = {market: {available: false, reason: none}}; quotes = [r]; return linesHtml(r); };
    const demon = row('prizepicks', on(), off); demon.market.line_type = 'demon';
    doc = {why: 'Market edge is measured on NBA and NFL lines.'};
    assert.match(all(demon), /No verified price/);                   // nothing on the card has a price
    assert.doesNotMatch(all(demon), /Best line per side|Across|No book lists|Market edge/);
    assert.doesNotMatch(all(row('fanduel', on({payout: 1.82}), on({payout: 1.93}))), /No verified price/);
    assert.doesNotMatch(all(row('underdog', on({payout: 1.07}), off)), /No verified price/);
    best = {n: 3, over: {line: 5.5, label: 'FanDuel', book: 'fanduel', price: '+116', needs: .46}, under: null, bk: [['FanDuel', 5.5, 'fanduel', '+116', null]]};
    const nhl = all(demon);
    assert.doesNotMatch(nhl, /No verified price|Market edge/);
    assert.match(nhl, /Best line per side/); assert.match(nhl, /\+116/); assert.match(nhl, /Across 3 books/); assert.match(nhl, /No book lists this side now/);
    best.n = 1; assert.doesNotMatch(all(demon), /Across/);
    doc = {why: null};                                                // a measured sport
    assert.doesNotMatch(all(demon), /No sportsbook prices|Market edge/); // FanDuel prices this very line
    best.over.line = 6.5; best.bk = [];
    assert.match(all(demon), /Market edge/); assert.match(all(demon), /No sportsbook prices this line right now/);
    edge = {fav: {side: 'over', p: .5, edge: .01}}; best = null;
    assert.match(all(demon), /h-medge-list/); assert.doesNotMatch(all(demon), /Best line per side/);
  },
  allowed() {
    const D = require('../web/v3/research-defense.js');
    // [club, stat, rate, appearances, games, mean, rank (1 = most), total, position]
    const row = (club, role, rate, rank = 3) => [club, 'goals', rate, 60, 20, .2, rank, 32, role, '', ''];
    const index = rows => ({sport: 'nhl', unit: 'game', min_games: 5, defense: rows});
    const rec = (role, opponent = 'TB', x = {}) => ({sport: 'nhl', player: {role, opponent}, event: {}, offer: {line: .5}, market: {stat: 'goals', stat_label: 'Goals', period: 'full_game', ...x}});
    const c = index([row('TBL', 'C', .3), row('TBL', 'L', .25), row('TBL', 'R', .22), row('TBL', 'D', .1), row('TBL', 'G', 27), row('TBL', '', .16), row('BOS', 'C', .4), row('BOS', '', .2)]);
    const got = (role, opp, x) => D.allowedTo(c, rec(role, opp, x));
    for (const [role, rate, label] of [['C', .3, 'C'], ['LW', .25, 'LW'], ['RW', .22, 'RW'], ['D', .1, 'D'], ['G', 27, 'G'], ['F', .16, 'all skaters'], ['', .16, 'all skaters']])
      assert.deepEqual([got(role).rate, got(role).role], [rate, label], role);
    assert.equal(got('C', 'TBL').rate, .3);                           // the long code too
    assert.equal(got('C', 'BOS').rate, .4);
    assert.equal(got('G', 'BOS'), null);                              // no cell: no row, and never a skater's number for a goalie
    assert.equal(got('LW', 'BOS'), null);
    assert.equal(got('C', 'TB', {period: 'first_period'}), null);
    assert.equal(D.allowedTo(index([row('TB', 'C', .9), row('TBL', 'C', .3)]), rec('C')).rate, .9);   // its own code first
    for (const [a, b] of [['NJ', 'NJD'], ['LA', 'LAK'], ['SJ', 'SJS'], ['TBL', 'TB']]) { assert.equal(D.sameClub('nhl', a, b), true); assert.equal(D.sameClub('nba', a, b), false); }
    assert.equal(D.sameClub('nhl', '', ''), true); assert.equal(D.sameClub('nhl', 'ZZZ', ''), false);
    const other = (sport, role, rows) => D.allowedTo({...index(rows), sport}, {...rec(role), sport});
    assert.equal(other('nba', 'LA', [row('LAK', '', .3)]), null);
    assert.equal(other('nfl', 'QB', [row('TB', '', 25)]), null);      // an average of passers and receivers belongs to nobody
    assert.equal(other('nfl', 'QB', [row('TB', '', 25), row('TB', 'QB', 240)]).rate, 240);
    assert.deepEqual([other('nba', 'G', [row('TB', '', 5), row('TB', 'G', 6)]).role, other('nba', 'F', [row('TB', '', 5)]).rate], ['G', 5]);
  },
  matchup() {
    const say = (r, doc, allowed) => load(PLAYER, ['matchRows3'], {num, esc, V: {matchFacts: () => ({allowed})}, part: () => true, lineNum: Number, stat3: x => x.market.stat_label, oppOf: x => x.player.opponent,
      samePeriod3: () => true, fx: (v, n) => v.toFixed(n)}).matchRows3(r, doc, null, 'over').replace(/<[^>]+>/g, '|');
    const r = sport => ({sport, player: {opponent: 'ZZZ'}, offer: {line: 60.5}, market: {stat: 'x', stat_label: 'Yards'}});
    const mean = {rate: 25.07, mean: 24, rank: 10, total: 32, unit: 'game', role: ''};
    const doc = (value, rank, x = {}) => ({sports_card: {next_opp: 'ZZZ', ...x, engine: {rows: [{key: 'dvp_allowed_pg', value, pos: 'WR', n: 15, teams: 32}, {key: 'dvp_rank', value: rank, pos: 'WR', n: 15, teams: 32}]}}});
    let t = say(r('nfl'), doc(143.42, 12), mean);
    assert.match(t, /ZZZ allow to WR/); assert.match(t, /143\.4 per game/); assert.match(t, /12th fewest of 32 teams, over 15 games/); assert.doesNotMatch(t, /per player/);
    assert.match(say(r('nfl'), doc(245.7, 25), mean), /8th most of 32 teams/);
    assert.match(say(r('nfl'), doc(245.7, 32), mean), /\|most of 32 teams/);
    assert.match(say(r('nfl'), doc(90, 1), mean), /\|fewest of 32 teams/);
    assert.equal(say(r('nfl'), {}, mean), '');                        // nothing by position: no row at all
    assert.equal(say(r('nfl'), doc(90, 1, {next_opp: 'YYY'}), mean), '');   // the numbers are about another opponent
    t = say(r('nba'), doc(143.42, 12), {...mean, role: 'G'});
    assert.match(t, /ZZZ allow to G\|+25\.1 per player a game\|+10th most of 32 teams, average 24\.0 per player/); assert.doesNotMatch(t, /143/);
    assert.match(say(r('nhl'), {}, {...mean, rate: .163, mean: .201, rank: 30, role: 'all skaters'}), /ZZZ allow to all skaters\|+0\.16 per player a game\|+3rd fewest of 32 teams, average 0\.20 per player/);
  },
};
const name = process.argv[2];
if (name === 'list') console.log(JSON.stringify(Object.keys(cases)));
else { cases[name](); console.log('ok'); }
