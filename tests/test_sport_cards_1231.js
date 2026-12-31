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
};
const name = process.argv[2];
if (name === 'list') console.log(JSON.stringify(Object.keys(cases)));
else { cases[name](); console.log('ok'); }
