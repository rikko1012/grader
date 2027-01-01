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
      sideWord: s => s === 'over' ? 'Over' : 'Under', PX: () => ({}), visibleSiblings: () => [], ctxRows: () => [], ctxVal: () => null, ctxRow: () => null, windowTally: () => null, offFact: () => null, usageOf: () => null, dotaFP: () => false};
    const {whyFacts} = load(HUB, ['whyFacts', 'decidedOf', 'countOf', 'pushNote', 'f1', 'resF', 'lowCount'], env), text = () => JSON.stringify(whyFacts(r));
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
    const {guide} = load(STUDY, ['guide', 'counts', 'inParts', 'countLine', 'belowZero'], {esc, cap: s => s, text: () => ''});
    assert.match(guide(c(3.5), {}), /3 or fewer/); assert.match(guide(c(3.5), {}), /4 or more/);
    assert.doesNotMatch(guide(c(3.5), {}), /tie rules/);
    assert.match(guide(c(4), {}), /tie rules/);
    const read = (stat, stat_label, line, x = guide(Object.assign(c(line), {r: {...c(line).r, sport: 'nfl', market: {stat, stat_label, period: 'full_game'}}}), {})) => x.slice(0, x.indexOf('<p class')).replace(/<[^>]+>/g, '|');
    for (const label of ['Rush Yards Per Carry', '']) {                // an average: 3.7 is over 3.5
      const t = read('yards_per_carry', label, 3.5);
      assert.match(t, /Under\|+Below 3\.5/); assert.match(t, /Over\|+Above 3\.5/);
    }
    assert.match(read('plus_minus', 'Plus/Minus', .5), /Under\|+0 or fewer\|+Over\|+1 or more/);       // -1 is under too
    assert.match(read('plus_minus', 'Plus/Minus', -.5), /Under\|+-1 or fewer\|+Over\|+0 or more/);     // both sides, always
    assert.match(read('plus_minus', 'Plus/Minus', 1.5), /Under\|+1 or fewer\|+Over\|+2 or more/);
    assert.match(read('rush_yds', 'Rush Yards', .5), /Under\|+0 or fewer\|+Over\|+1 or more/);
    assert.match(read('rec', 'Receptions', .5), /Under\|+0\|+Over\|+1 or more/);
  },
  lines() {
    const row = (platform, over, under) => ({sport: 'nhl', offer: {platform, platform_label: platform, line: 5.5, over, under}, market: {line_type: 'standard'}, scout: {}, player: {}, event: {}});
    const off = {offered: false}, on = (x = {}) => ({offered: true, ...x}), none = 'No verified price for this exact player market.';
    let doc = {}, best = null, quotes = [], edge = null;
    const env = {num, esc, MX: {}, H: {detail: 'k'}, key: () => 'k', EXTRA: [], PICKEM: ['prizepicks', 'underdog'], exchanges: new Set(), pct: v => v + '%', sideWord: s => s === 'over' ? 'Over' : 'Under',
      C: {PLATFORMS: {underdog: {}, fanduel: {kind: 'decimal'}}, lineLabel: () => 'Demon', oneSided: () => null, verdictText: () => ''}, age: () => '', PX: () => ({odds: () => ''}),
      pxCtx: () => ({}), mxDoc: () => doc, mxRow: () => edge, bestOf: () => best, visibleSiblings: () => quotes, myBooks: x => x, bestLinesHtml: r => fns.bestLinesHtml(r),
      mxWhy: () => doc.why || 'No sportsbook prices this line right now.', mxSay: () => 'edge', ptsText: () => '+1.0'};
    const fns = load(HUB, ['bestLinesHtml', 'sportsbookId', 'askCents'], env), {linesHtml} = load(HUB, ['linesHtml', 'sportsbookId', 'askCents'], env);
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
    assert.match(nhl, /Best line per side/); assert.match(nhl, /\+116/); assert.match(nhl, /Across 3 books/); assert.match(nhl, /No comparison available/);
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
    const html = (r, doc, allowed) => load(PLAYER, ['matchRows3'], {num, esc, V: {matchFacts: () => ({allowed})}, part: () => true, lineNum: Number, stat3: x => x.market.stat_label, oppOf: x => x.player.opponent,
      samePeriod3: () => true, fx: (v, n) => v.toFixed(n)}).matchRows3(r, doc, null, 'over'), say = (...a) => html(...a).replace(/<[^>]+>/g, '|');
    const r = (sport, period = 'full_game') => ({sport, player: {opponent: 'ZZZ'}, offer: {line: 60.5}, market: {stat: 'x', stat_label: 'Yards', period}});
    const mean = {rate: 25.07, mean: 24, rank: 10, total: 32, unit: 'game', role: ''};
    const doc = (value, rank, x = {}) => ({sports_card: {next_opp: 'ZZZ', ...x, engine: {rows: [{key: 'dvp_allowed_pg', value, pos: 'WR', n: 15, teams: 32}, {key: 'dvp_rank', value: rank, pos: 'WR', n: 15, teams: 32}]}}});
    let t = say(r('nfl'), doc(143.42, 12), mean);
    assert.match(t, /ZZZ allow to WR/); assert.match(t, /143\.4 per game/); assert.match(t, /12th fewest of 32 teams, over 15 games/); assert.doesNotMatch(t, /per player/);
    assert.match(say(r('nfl'), doc(245.7, 25), mean), /8th most of 32 teams/);
    assert.match(say(r('nfl'), doc(245.7, 32), mean), /\|most of 32 teams/);
    assert.match(say(r('nfl'), doc(90, 1), mean), /\|fewest of 32 teams/);
    assert.equal(say(r('nfl'), {}, mean), '');                        // nothing by position: no row at all
    assert.equal(say(r('nfl'), doc(90, 1, {next_opp: 'YYY'}), mean), '');   // the numbers are about another opponent
    for (const p of ['q1', 'first_half']) assert.equal(say(r('nfl', p), doc(143.42, 12), mean), '', p);   // whole games say nothing about a quarter
    // one row is a tab when it is what the opponent allows to this player's position; any other lone row is not
    const {matchPanel} = load(PLAYER, ['matchPanel']), one = html(r('nfl'), doc(143.42, 12), mean), skater = html(r('nhl'), {}, {...mean, rate: .163, mean: .201, role: 'C'});
    assert.equal(matchPanel(r('nfl'), one), one); assert.equal(matchPanel(r('nhl'), skater), skater);
    assert.equal(matchPanel(r('nba'), html(r('nba'), {}, {...mean, role: 'G'})), undefined);
    const met = html(r('nfl', 'q1'), {h2h: {opponent: 'ZZZ', n: 2, over: 1, under: 1}}, mean);
    assert.match(met, /Last 2 meetings with ZZZ/); assert.equal(matchPanel(r('nfl', 'q1'), met), undefined); assert.equal(matchPanel(r('nfl', 'q1'), met, 'price'), met + 'price');
    t = say(r('nba'), doc(143.42, 12), {...mean, role: 'G'});
    assert.match(t, /ZZZ allow to G\|+25\.1 per player a game\|+10th most of 32 teams, average 24\.0 per player/); assert.doesNotMatch(t, /143/);
    assert.match(say(r('nhl'), {}, {...mean, rate: .163, mean: .201, rank: 30, role: 'all skaters'}), /ZZZ allow to all skaters\|+0\.16 per player a game\|+3rd fewest of 32 teams, average 0\.20 per player/);
  },
  names() {
    const {statName, measureName} = load('web/upgrade-cards.js', ['COURT', 'STAT_NAMES', 'nameKey', 'statName', 'measureName']);
    const say = (sport, stat, stat_label, period_label = 'Full game') => statName({sport, market: {stat, stat_label, period_label}});
    for (const l of ['3PTM', '3-PT Made', '3-Pointers Made']) assert.equal(say('nba', 'threes', l), '3-pointers made');
    for (const l of ['PRA', 'Pts + Rebs + Asts', 'Pts+Rebs+Asts']) assert.equal(say('cbb', 'pra', l), 'Pts+Rebs+Asts');
    for (const l of ['Anytime Goalscorer', 'Goals']) assert.equal(say('nhl', 'goals', l), 'Goals');
    for (const l of ['1st Period Shots on Goal', 'Shots On Goal']) assert.equal(say('nhl', 'shots_on_goal', l, '1st period'), 'Shots on Goal');
    for (const l of ['1H Pass Yards', 'Pass Yards']) assert.equal(say('cfb', 'pass_yds', l, '1st half'), 'Pass Yards');
    for (const l of ['Rush + Rec TDs', 'Anytime TDs', 'Anytime TD']) assert.equal(say('nfl', 'rush_rec_td', l), 'Anytime TDs');
    assert.equal(say('nfl', 'tackles', 'Tackles+Ast'), 'Tackles + Assists');
    // a name that is not on the list says something else: it stays
    assert.equal(say('nba', 'points', 'Points (Combo)'), 'Points (Combo)');
    assert.equal(say('nfl', 'rec_yds', 'Rec Yards (Combo)'), 'Rec Yards (Combo)');
    assert.equal(say('cfb', 'pass_yds', '1H Pass Yards'), '1H Pass Yards');      // the record says full game: the name is not cut
    assert.equal(say('cs2', 'kills', 'MAPS 1-2 Kills'), 'MAPS 1-2 Kills');
    assert.equal(statName({sport: 'nba', market: {}}), '');
    assert.equal(measureName('Xa · last 5'), 'xA · last 5'); assert.equal(measureName('espn, fotmob'), 'ESPN, FotMob');
    assert.equal(measureName('Full Match Keeper Conceded'), 'Goals conceded'); assert.equal(measureName('Minutes'), 'Minutes');
    assert.equal(measureName('Own live misses on court'), 'Team misses while on court'); assert.equal(measureName('Plain jump shot attempts'), 'Jump shot attempts');
  },
  order() {
    const {leadTabs} = load(PLAYER, ['LEAD_TABS', 'leadTabs']);
    const list = ['results', 'study', 'conditions', 'game', 'matchup', 'court', 'lineups', 'role', 'history', 'evidence', 'lines'].map(k => [k, k]);
    // Matchup leads only with rows of the player's own, so what a sport can lead with is asked of matchRows3 itself
    const {matchRows3} = load(PLAYER, ['matchRows3'], {num, esc, part: () => true, lineNum: Number, stat3: () => 'Stat', oppOf: () => 'ZZZ', samePeriod3: () => true, fx: String,
      V: {matchFacts: () => ({allowed: {rate: 3, mean: 2, rank: 1, total: 30, unit: 'game', role: ''}, match: {rank: 1, total: 9, basis: 'L10 avg'}})}});
    const own = sport => ({matchupLead: !!matchRows3({sport, player: {}, offer: {line: 1.5}, market: {period: 'full_game'}}, {h2h: {opponent: 'ZZZ', n: 2, over: 1, under: 1}}, null, 'over')});
    const say = (sport, panels = own(sport), from = list) => leadTabs({sport}, from, panels).map(t => t[0]);
    assert.deepEqual(say('nfl').slice(0, 4), ['results', 'game', 'matchup', 'study']);
    assert.deepEqual(say('nhl').slice(0, 4), ['results', 'matchup', 'role', 'study']);
    assert.deepEqual(say('soccer').slice(0, 4), ['results', 'matchup', 'lineups', 'study']);
    assert.deepEqual(say('tennis').slice(0, 3), ['results', 'court', 'study']);
    for (const s of ['nba', 'cs2', 'lol', 'dota', 'cbb', 'cfb']) assert.deepEqual(say(s), list.map(t => t[0]));
    assert.deepEqual(say('nhl', {}).slice(0, 3), ['results', 'role', 'study']);                 // the match price alone does not lead
    for (const s of ['nfl', 'nhl', 'soccer', 'tennis', 'nba']) assert.deepEqual([...say(s)].sort(), list.map(t => t[0]).sort());   // none added, none lost
    assert.deepEqual(say('nhl', {matchupLead: true}, [['results', 'r'], ['evidence', 'e']]), ['results', 'evidence']);
  },
  demon() {
    const v = {kind: 'binary', p: .179, n: 20, model_grade: 'D'}, r = {market: {stat_label: 'Double-Double'}, scout: {}, history: {l20: {over: 1}}};
    const {gradeChip} = load(HUB, ['gradeChip', 'offeredNote'], {num, esc, pct: x => (100 * x).toFixed(1) + '%', C: {offeredRead: () => v}});
    for (const detail of [true, false]) {
      const t = gradeChip(r, detail);
      assert.doesNotMatch(t, /<b|>D</); assert.match(t, /h-offered-band/); assert.match(t, /Double-double in 1 of 20 games/); assert.match(t, /Over 17\.9%/);
    }
    v.kind = 'model';
    assert.match(gradeChip(r, true), /<b class="h-band-d">D<\/b>/);          // a standard line that offers Over only keeps its letter
  },
  letters() {
    // every goblin, demon and alternate line: the chance and the note stay, no letter; the same estimate on a standard line keeps its own
    const r = (line_type, band = 'A-', ap = 'history') => ({sport: 'nhl', market: {line_type}, offer: {}, scout: {side: 'over', ap, alternate_until: 9, band, validation: {detail: 'History estimate from 20 decided games at this line.'}}});
    const {gradeChip} = load(HUB, ['gradeChip'], {num, esc, sideWord: s => s === 'over' ? 'Over' : 'Under', C: {offeredRead: () => null, oneSided: () => null}, personalSide: () => false, notOffered: () => false, estimateBand: x => x.scout.band});
    const {verdictText} = load('web/upgrade.js', ['verdictText'], {cap: s => s === 'over' ? 'Over' : 'Under', offeredRead: x => x.offered || null, formBand: x => x.scout.band, oneSided: () => null});
    for (const kind of ['goblin', 'demon', 'alternate', 'alt']) for (const band of ['A+', 'A', 'B-', 'D', 'Lean']) for (const ap of ['history', 'model']) {
      for (const detail of [true, false]) {
        const t = gradeChip(r(kind, band, ap), detail);
        assert.match(t, /h-form-band/); assert.match(t, /><span class="h-grade-text">No grade<\/span></); assert.match(t, /from 20 decided games at this line\. Stake 0U\./);
        assert.doesNotMatch(t, /<b|(?:Form|Model) (?:[ABCD]|Lean)/);
      }
      assert.equal(verdictText(r(kind, band, ap)), 'No grade · Over (0U)');
    }
    assert.match(gradeChip(r('standard'), true), /<b class="h-band-a">A-<\/b>/); assert.equal(verdictText(r('standard')), 'Form A- Over (0U)');
    assert.match(gradeChip({...r('alternate'), comparison_only: true}, true), /<b class="h-band-a">A-<\/b>/);      // there "alternate" is only a placeholder
    const only = kind => verdictText({...r(kind, ''), offered: {side: 'over', model_grade: 'D'}});
    assert.equal(only('demon'), 'Over only (0U)'); assert.equal(only('standard'), 'Over only (D, 0U)');
  },
  wired() {
    // the rules above, asked of the places that print them
    const facts = {lean: 'over', side: 'over', graded: true, scout: [{html: 'x'}], for: [], risk: [], also: [], lvu: []};
    const title = (p, ap) => load(HUB, ['whyHtml', 'leanTitle'], {num, esc, H: {}, whyFacts: () => facts, researchSport: () => false, sideWord: s => s === 'over' ? 'Over' : 'Under', C: {printedChanceOf: () => p}})
      .whyHtml({offer: {line: 2.5}, scout: {grade: 'D', ap}}).match(/<h4[^>]*>([^<]*)/)[1];
    assert.equal(title(.364, 'model'), 'The numbers for Over 2.5'); assert.equal(title(.6, 'payout'), 'The numbers for Over 2.5'); assert.equal(title(.6, 'model'), 'Why Grader leans Over 2.5');

    const src = require('./sport_cards_harness').read('web/v3/research-card.js'), at = src.indexOf(' V.playerExtras=function'), fn = src.slice(at, src.indexOf('\n };\n', at) + 4);
    const history = (parts, tab) => {
      const doc = {}, V = {testLine: () => '[form]', lineReplay: () => parts.replay || '', researchTape: () => parts.tape || '', researchCalls: () => parts.calls || ''};
      new Function('V', 'arr', 'markets', 'matchup', 'replay', 'timeline', fn)(V, x => x || [], () => '', () => '', () => '', () => '');
      return V.playerExtras({r: {player: {key: 'p'}, event: {id: 'e'}}, doc, head: {__v3Card: {doc}, parentElement: {dataset: {v3tab: tab}}}}).history;
    };
    assert.equal(history({}), '');                                       // the empty form alone is no tab
    assert.match(history({}, 'history'), /\[form\]/);                    // the member is on it: it stays
    assert.match(history({tape: 'T'}), /\[form\]T/); assert.match(history({calls: 'K'}), /\[form\]K/); assert.match(history({replay: 'R'}), /R\[form\]/);

    const D = require('../web/v3/research-defense.js'), text = v => typeof v === 'string' ? v.trim() : '';
    const split = (sport, opponent) => load(STUDY, ['sameClub', 'groups'], {num, text, window: {ScoutDefense: D}}).groups({r: {sport, player: {opponent}}}, [{opponent: 'TBL'}, {opponent: 'BOS'}], []);
    const g = split('nhl', 'TB')[0];
    assert.equal(g.key, 'opponent'); assert.deepEqual([g.read({opponent: 'TBL'}), g.read({opponent: 'BOS'}), g.read({})], [true, false, null]);
    assert.deepEqual(split('nba', 'TB'), []);

    const none = {chance_withheld: true, validation: {detail: "The model used none of this player's past games at this stat"}};
    const row = (group, label, value) => ({group, label, value}), context = {rows: [row('Match', 'Venue', 'Example Field'), row('Match', 'Sources', ' '), row('Match', 'Source', []), row('Player', 'Role', 'Player'),
      row('Used in forecast', 'Forecast sample', '0 completed games'), row('Used in forecast', 'Projected minutes', 80)]};
    const {statsHtml} = load(HUB, ['statsHtml'], {num, esc, HEDGE_RX: /questionable/i, factText: String, displayStake: s => s, C: {}, PX: () => ({})});
    let t = statsHtml({scout: none}, {context}, []);
    assert.match(t, /Example Field/); assert.doesNotMatch(t, /Sources?<|Role|Used in forecast|0 completed|Projected minutes/); assert.match(t, /1 measure ·/);
    context.rows[4].value = '9 completed games'; context.rows[3].value = 'Forward';
    t = statsHtml({scout: {}}, {context}, []);
    assert.match(t, /Role/); assert.match(t, /9 completed games/); assert.match(t, /Projected minutes/);

    const cells = (scout, n) => load(PLAYER, ['summaryHtml', 'ownNone', 'unitOf'], {num, esc, sampleInfo: () => ({shown: 9, model: {n, unit: 'matches'}}), statOf3: () => 'Shots', series: () => [], SCOPE_NOTE: {}, inputsOf: () => null})
      .summaryHtml({sport: 'soccer', offer: {line: 1.5}, market: {}, scout}, {});
    assert.match(cells(none, 0), /Recent matches shown/); assert.doesNotMatch(cells(none, 0), /Model sample|Model estimate: 0/);
    assert.match(cells({}, 8), /Model sample.*8 matches/);
  },
  units() {
    const {unitOf, ownNone, modelSample} = load(PLAYER, ['unitOf', 'ownNone'], {});
    assert.equal(unitOf({sport: 'soccer'}, 1), 'match'); assert.equal(unitOf({sport: 'soccer'}, 4), 'matches'); assert.equal(unitOf({sport: 'nba'}, 4), 'games');
    assert.equal(unitOf({sport: 'val'}, 1), 'series'); assert.equal(unitOf({sport: 'cod'}, 4), 'series');
    const r = {scout: {chance_withheld: true, validation: {detail: "The model used none of this player's past games at this stat, so Grader shows no chance on this line"}}};
    assert.equal(ownNone(r), true); assert.equal(ownNone({scout: {...r.scout, chance_withheld: false, side: 'over', p_side: .6}}), false); assert.equal(ownNone({}), false);
    const V = {}, src = require('./sport_cards_harness').read(PLAYER), at = src.indexOf('  V.researchNote = '), fn = src.slice(at, src.indexOf('\n', at));
    new Function('V', 'ownNone', fn)(V, ownNone);
    assert.equal(V.researchNote(r, 'Results are shown. The estimate uses the last 0 games.'), 'Results are shown.');
    assert.equal(V.researchNote({scout: {}}, 'The estimate uses the last 9 games.'), 'The estimate uses the last 9 games.');
  },
  role() {
    const avg = a => a.length ? a.reduce((x, y) => x + y, 0) / a.length : null;
    const env = {num, esc, avg, one: v => num(v) ? v.toFixed(1) : '—', two: v => num(v) ? v.toFixed(2) : '—', plain: v => typeof v === 'string' ? v.trim() : '', validPct: () => false, ratio: () => null,
      roleMaps: () => ({ranks: [], n: 0}), fact: (a, b, c) => `[${a}=${b}${c ? ' ' + c : ''}]`, panel: (c, a, b, h) => h};
    const {rolePanel} = load('web/v3/splits.js', ['iceTime', 'cardWorkload', 'rolePanel'], env);
    const card = (sport, role, stats, doc = {}) => rolePanel({r: {sport, player: {name: 'Example Player', role}}, rows: stats.map(s => ({stats: s, value: 1})), stat: 'x', unit: 'games', doc});
    const wr = [{red_zone_targets: 2, red_zone_carries: 0, pass_att: 0, targets: 9}, {red_zone_targets: 0, red_zone_carries: 0, pass_att: 0, targets: 6}];
    const snaps = {sports_card: {part: 'targets', games: [{pl: 1, p: 9}, {pl: 1, p: 6}, {pl: 0, p: 0}], engine: {rows: [{key: 'snap_share_l3', value: .803}]}}};
    let t = card('nfl', 'WR', wr, snaps);
    assert.match(t, /\[Avg targets=7\.5\]/); assert.match(t, /\[Avg red zone targets=1\.0\]/); assert.match(t, /\[Snap share=80\.3% Last 3 games\]/);
    assert.doesNotMatch(t, /carries|pass attempts/); assert.equal(t.match(/Avg targets/g).length, 1);
    t = card('nfl', 'WR', wr.map(({targets, ...x}) => x), snaps);
    assert.match(t, /\[Avg targets=7\.5 Last 2 games\]/);                    // the research rows have no targets: the card's own games do
    assert.doesNotMatch(card('nfl', 'WR', wr, {sports_card: {engine: {rows: [{key: 'snap_share_l3', value: .8, status: 'proxy'}]}}}), /Snap share/);
    assert.match(card('nfl', 'RB', [{rush_att: 14}, {rush_att: 0}]), /\[Avg carries=7\.0\]/);
    assert.equal(card('nfl', 'WR', [{pass_att: 0, red_zone_carries: 0}]), '');          // nothing but the position is left: no tab
    t = card('nhl', 'C', [{minutes: 19.5}, {minutes: 20.9833}]);
    assert.match(t, /\[Avg ice time=20:14\]/); assert.doesNotMatch(t, /Avg minutes/);
    assert.match(card('nba', 'G', [{minutes: 30}, {minutes: 0}]), /\[Avg minutes=15\.0\]/);
  },
  measures() {
    const {breakdown} = load(STUDY, ['WORK', 'breakdown'], {num, esc, one: v => v.toFixed(1), heading: () => '', pick: () => ''});
    const m = (key, label) => ({key, label, read: g => g[key], fmt: v => String(v)});
    const show = (sport, a, b) => breakdown({r: {sport}}, [a, b], [m('pass_att', 'Pass attempts'), m('targets', 'Targets'), m('rush_att', 'Carries')], []);
    let t = show('nfl', [{pass_att: 0, targets: 8, rush_att: 0}], [{pass_att: 0, targets: 5, rush_att: 2}]);
    assert.doesNotMatch(t, /Pass attempts/); assert.match(t, /Targets/); assert.match(t, /Carries/);      // 0 in one sample only stays
    assert.match(show('nba', [{pass_att: 0}], [{pass_att: 0}]), /Pass attempts/);
  },
  async archive() {
    let panel, tries = 0, error;
    const s = {ctx: {r: {sport: 'nba', offer: {}}, header: {api: async () => { tries++; throw error; }}}, apps: [], summary: '', status: 'idle'};
    const {requestArchive, nothing, archiveStatus} = load('web/v3/research-tape.js', ['requestArchive', 'nothing', 'archiveStatus'],
      {enabled: () => true, current: () => panel, render: () => {}, sameOffer: () => false, button: (c, t) => '[' + t + ']'});
    panel = {};
    error = Object.assign(new Error('x'), {status: 404});
    await requestArchive(panel, s);
    assert.equal(s.status, 'gone'); assert.equal(nothing(s), true); assert.equal(archiveStatus(s, {items: []}), '');
    s.apps = [1]; assert.equal(nothing(s), false);                      // the board's own readings stay on screen
    for (const status of [503, undefined]) {
      s.status = 'idle'; error = Object.assign(new Error('x'), {status});
      await requestArchive(panel, s);
      assert.equal(s.status, 'error'); assert.match(archiveStatus(s, {items: []}), /Retry/);
    }
    assert.equal(tries, 3);
  },
  weather() {
    const {weatherPanel} = load('web/v3/splits.js', ['weatherPanel'], {num, esc, unique: a => [...new Set(a)], plain: v => typeof v === 'string' ? v.trim() : '', fmt: v => String(v), one: v => v.toFixed(1),
      validPct: v => num(v) && v >= 0 && v <= 100, sportPanel: (a, b, c) => a + b + c});
    assert.equal(weatherPanel({}, {venue: 'Example Field', city: 'Example', indoor: false, surface: 'Grass'}), '');
    assert.match(weatherPanel({}, {venue: 'Example Field', temperature_f: 41}), /Example Field.*41°F/);
    assert.match(weatherPanel({}, {venue: 'Example Field', sky: 'Rain'}), /Rain/);
  },
};
const name = process.argv[2];
if (name === 'list') console.log(JSON.stringify(Object.keys(cases)));
else Promise.resolve(cases[name]()).then(() => console.log('ok'), e => { console.error(e); process.exit(1); });
