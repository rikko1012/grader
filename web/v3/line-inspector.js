/* Display only. All rows are from the open line's Results window, after the card's
   scope and HLTV filters. A pace at the line is a division, never a forecast. */
(function () {
  'use strict';
  const V = window.ScoutV3;
  if (!V) return;
  const esc = V.esc, num = Number.isFinite;
  const arr = a => Array.isArray(a) ? a : [];
  const total = xs => xs.reduce((a, b) => a + b, 0);
  const exact = (a, b) => num(a) && num(b) && Math.abs(a - b) < 1e-8;
  const fmt = (n, dp = 2) => String(+n.toFixed(dp));
  const cap = t => t[0].toUpperCase() + t.slice(1);
  const safe = s => (typeof s === 'string' || num(s)) && String(s).trim() &&
    !/questionable|day[- _]to[- _]day|unconfirmed|not confirmed|uncertain|probable|doubtful|not validated|suspended|undefined|\bNaN\b/i.test(s);
  const esports = ['cs2', 'lol', 'dota', 'valorant', 'cod'];
  const unit = (s, n) => esports.includes(s) ? 'series' : s === 'tennis' || s === 'soccer' ?
    (n === 1 ? 'match' : 'matches') : (n === 1 ? 'game' : 'games');
  const units = {
    min: ['min', 'minute'], minutes: ['min', 'minute'], pass_att: ['attempts', 'pass attempt'],
    rush_att: ['carries', 'carry'], targets: ['targets', 'target'], rounds: ['rounds', 'round'],
    shots_against: ['shots faced', 'shot faced'], batters_faced: ['batters faced', 'batter faced'],
    plate_appearances: ['plate appearances', 'plate appearance'], maps: ['maps', 'map'], games: ['games', 'game']
  };

  // The results list and sports_card use the same underlying game. Neither dates alone
  // nor the indices are safe joins. Exclude ties, DNPs and totals without a denominator.
  function proVolume(r, doc, g) {
    const card = doc.sports_card, stat = r.market.stat;
    if (!card || r.market.period !== 'full_game' || !g.date || !g.opponent) return;
    const expected = r.sport === 'nba' ? 'min' :
      /^(pass_yds|pass_cmp|pass_td|pass_int|completions)$/.test(stat) ? 'pass_att' :
      /^(rush_yds|rush_td)$/.test(stat) ? 'rush_att' :
      /^(rec|receiving_yds|rec_yds|rec_td|receptions)$/.test(stat) ? 'targets' : null;
    if (!expected || card.part !== expected) return;
    const matches = arr(card.games).filter(x => x && x.pl === true && x.d === g.date && x.o === g.opponent);
    if (matches.length === 1 && exact(matches[0].v, g.value)) return {key: expected, x: matches[0].p};
  }
  function mapCount(period) {
    const m = /^maps?\s*([1-9])(?:\s*[-_–]?\s*([1-9]))?$/i.exec(period);
    return m && (!m[2] || m[2] >= m[1]) ? {first: +m[1], n: m[2] ? +m[2] - +m[1] + 1 : 1} : null;
  }
  function partsOf(scope, g) {
    const splits = arr(g.splits);
    if (!scope || splits.length !== scope.n || !splits.every((p, i) => p && p.position === i + scope.first &&
        num(p.value) && num(p.volume) && p.volume > 0) || !exact(total(splits.map(p => p.value)), g.value)) return;
    return splits;
  }
  const codUnit = p => safe(p.mode) && p.unit === (p.mode === 'Search & Destroy' ? 'rounds' : 'minutes');
  function mapVolume(r, g) {
    const scope = mapCount(r.market.period);
    if (!scope) return;
    const s = r.sport;
    if (s === 'cs2' || s === 'lol') {
      const v = arr(g.values);
      const short = s === 'lol' && scope.n === 3 && v.length === 2 && !((r.event || {}).best_of >= 5);
      if ((v.length !== scope.n && !short) || !v.every(num) || !exact(total(v), g.value)) return;
      return {key: s === 'lol' ? 'games' : 'maps', x: v.length};
    }
    if (s === 'dota') return arr(g.heroes).length === scope.n ? {key: 'maps', x: scope.n} : null;
    const splits = partsOf(scope, g);
    if (!splits) return;
    if (s === 'valorant' && splits.every(p => p.unit === 'rounds')) return {key: 'rounds', x: total(splits.map(p => p.volume))};
    // CoD never crosses modes. A mixed-mode series is a sum of results, not of minutes and rounds.
    if (s === 'cod' && scope.n === 1 && codUnit(splits[0]))
      return {key: splits[0].unit, x: splits[0].volume, mode: splits[0].mode};
  }
  function volume(r, doc, g) {
    const s = r.sport, st = r.market.stat;
    if (/^(double_double|triple_double|longest_|first_td_scorer|first_goal_scorer|time_on_ice|k_d|kd_ratio|kill_death)/.test(st)) return;
    if (s === 'nba' || s === 'nfl') return proVolume(r, doc, g);
    if (esports.includes(s)) return mapVolume(r, g);
    // Expansion histories already carry the receipt's original opportunity on each result.
    const keys = {wnba: ['min'], cbb: ['min'], mlb: ['plate_appearances', 'batters_faced'],
      nhl: ['saves', 'goals_allowed'].includes(st) ? ['shots_against'] : ['minutes'],
      cfb: ['pass_att', 'rush_att', 'targets']};
    if (s === 'cfb' && !((g.unit === 'targets' && /^(rec|rec_yds|rec_td)$/.test(st)) ||
        (g.unit === 'pass_att' && /^pass_(cmp|td|int|yds)$/.test(st)) ||
        (g.unit === 'rush_att' && /^rush_(td|yds)$/.test(st)))) return;
    if (keys[s] && keys[s].includes(g.unit) && st !== g.unit) return {key: g.unit, x: g.volume};
  }

  function metric(label, value, hint) {
    return '<div><dt>' + esc(label) + '</dt><dd>' + esc(value) + '</dd>' + (hint ? '<small>' + esc(hint) + '</small>' : '') + '</div>';
  }
  function pace({r, doc, list, line, side, sel, stat}) {
    if (!(line > 0)) return '';
    const matched = list.map((g, i) => ({...volume(r, doc, g), i, value: g.value}))
      .filter(t => num(t.x) && t.x > 0);
    if (matched.length < 3 || matched.some(t => t.key !== matched[0].key || t.mode !== matched[0].mode)) return '';
    const n = matched.length, [plural, singular] = units[matched[0].key];
    const xs = matched.map(t => t.x), sum = total(xs), avg = sum / n;
    const rate = total(matched.map(t => t.value)) / sum, chosen = matched.find(t => t.i === sel);
    if (![sum, avg, rate].every(num) || rate < 0 || !xs.every(x => num(line / x))) return '';
    const count = n === list.length ? String(n) : n + ' of ' + list.length;
    const denom = 'per ' + singular, base = stat.toLowerCase() + ' ' + denom;
    const samples = [{name: 'Average', x: avg}];
    if (chosen && !exact(chosen.x, avg)) samples.push({name: 'Selected', x: chosen.x});
    else if (Math.min(...xs) !== Math.max(...xs)) {
      samples.unshift({name: 'Low', x: Math.min(...xs)});
      samples.push({name: 'High', x: Math.max(...xs)});
    }
    const active = samples.find(t => t.name === 'Selected') || samples.find(t => t.name === 'Average');
    const label = x => fmt(x) + ' ' + (x === 1 && plural !== 'min' ? singular : plural);
    const gap = x => {
      const delta = 100 * (line / x / rate - 1);
      if (!num(delta)) return '—';
      return (delta >= 0.05 ? '+' : delta <= -0.05 ? '−' : '') + fmt(Math.abs(delta), 1) + '%';
    };
    const control = t => '<button type="button" data-li-rate="' + esc(fmt(line / t.x, 3)) + '" data-li-gap="' + esc(gap(t.x)) +
      '" aria-pressed="' + (t === active) + '"><small>' + t.name + '</small><b>' + esc(label(t.x)) + '</b></button>';
    const selected = chosen ? 'Selected result · ' + fmt(chosen.value / chosen.x, 3) + ' ' + denom + '. ' :
      sel >= 0 ? 'No matched workload for the selected result. ' : '';
    const help = side ? cap(side) + ' needs ' + (side === 'under' ? 'less' : 'more') + ' than the line rate. ' : '';
    const scope = [count + ' ' + unit(r.sport, list.length), samples.length === 1 ? label(avg) + ' each' : 'Recorded ' +
      (plural === 'min' ? 'minutes' : plural), matched[0].mode].filter(Boolean).join(' · ');
    return '<div class="li-pace"><h5>' + esc(cap(base)) + '</h5><p>' + esc(scope) + '</p>' +
      (samples.length > 1 ? '<div class="li-switch" role="group" aria-label="Compare observed workloads">' +
        samples.map(control).join('') + '</div>' : '') +
      '<dl class="li-numbers" aria-live="polite">' + metric('Sample rate', fmt(rate, 3), denom) +
      '<div class="li-target"><dt>Line rate</dt><dd>' + esc(fmt(line / active.x, 3)) + '</dd><small>' + esc(denom) + '</small></div>' +
      metric('Difference', gap(active.x), rate ? 'vs sample' : 'Sample rate is zero') + '</dl>' +
      '<p class="li-note">' + esc(selected + help + 'Rates are rounded.') + '</p></div>';
  }

  function edges({r, list, line, sel, stat}) {
    const xs = list.map(t => t.value), low = xs.filter(v => v < line), high = xs.filter(v => v > line);
    const push = xs.length - low.length - high.length;
    const nearest = (name, values, fn) => metric(name, values.length ? fmt(fn(...values)) : '—',
      values.length + ' ' + unit(r.sport, values.length));
    const lead = xs[sel];
    const note = num(lead) ? (exact(lead, line) ? 'Selected result landed on the line.' :
      'Selected result was ' + fmt(Math.abs(lead - line)) + (lead > line ? ' above ' : ' below ') + line + '.') :
      'Select a bar to check the gap for one ' + unit(r.sport, 1) + '.';
    return '<div class="li-pace"><h5>' + esc(stat) + ' around the line</h5><p>' +
      esc(list.length + ' ' + unit(r.sport, list.length) + ' shown') + '</p><dl class="li-numbers">' +
      nearest('Closest below', low, Math.max) + metric('On the line', fmt(line), push + (push === 1 ? ' push' : ' pushes')) +
      nearest('Closest above', high, Math.min) + '</dl><p class="li-note">' + esc(note) + '</p></div>';
  }

  function fact(label, value, tail) {
    if (!safe(label) || !safe(value)) return '';
    return '<div><dt>' + esc(label) + '</dt><dd>' + esc(value) +
      (safe(tail) ? '<small>' + esc(tail) + '</small>' : '') + '</dd></div>';
  }
  // Each row solves for just one mode. The other maps retain their observed stat totals.
  // Only an additive count, with a common mode and denominator at every position, qualifies.
  function modeRates({r, list, sel, line, side}) {
    if (r.sport !== 'cod' || r.market.stat !== 'kills' || !(line > 0)) return '';
    const scope = mapCount(r.market.period);
    if (!scope || scope.n < 2 || scope.n > 7 || list.length < 3) return '';
    const sets = list.map(g => partsOf(scope, g));
    if (!sets.every(parts => parts && parts.every((p, i) => codUnit(p) && p.value >= 0 &&
        p.mode === sets[0][i].mode && p.unit === sets[0][i].unit))) return '';
    const picked = sets[sel], n = sets.length;
    const rows = sets[0].map((p, i) => {
      const volume = total(sets.map(gs => gs[i].volume));
      const actual = total(sets.map(gs => gs[i].value)) / volume;
      const other = g => total(g.filter((_, j) => j !== i).map(x => x.value));
      const rest = picked ? other(picked) : total(sets.map(other)) / n;
      const x = picked ? picked[i].volume : volume / n;
      const needed = (line - rest) / x;
      if (![actual, needed, rest, x].every(num)) return '';
      const per = ' per ' + units[p.unit][1];
      return fact('Map ' + p.position + ' · ' + p.mode, 'Sample ' + fmt(actual, 3) + per,
        fmt(x) + ' ' + units[p.unit][0] + ' · ' + (needed < 0 ? 'Other maps exceed the line' : 'Line rate ' + fmt(needed, 3) + per));
    });
    if (!rows.every(Boolean)) return '';
    return '<div class="li-pace li-facts"><h5>Pace by mode</h5><p>' + n +
      ' series · kills by map</p><dl>' + rows.join('') + '</dl><p class="li-note">' +
      (picked ? 'Each row uses the selected series’ workload and kills on the other maps.' :
       'Each row uses average workload and holds other maps at their average kills.') +
      (side ? ' ' + cap(side) + ' needs ' + (side === 'under' ? 'less' : 'more') + ' than the line rate.' : '') +
      '</p></div>';
  }
  function group(title, content) {
    return content ? '<div class="li-facts"><h5>' + esc(title) + '</h5><dl>' + content + '</dl></div>' : '';
  }
  // We never manufacture a head-to-head by name. Keep roster-core meetings and pushes
  // in the exact sample returned by the server, independently of the selected L5/L10.
  function meetings({doc, r, line, side}) {
    const h = doc.h2h;
    if (!h || !h.opponent || h.opponent !== r.player.opponent || !h.n || arr(h.series).length !== h.n ||
        h.series.some(g => !g || !num(g.value))) return '';
    const over = h.series.filter(g => g.value > line).length, under = h.series.filter(g => g.value < line).length;
    const push = h.n - over - under, decided = h.n - push;
    if (over !== h.over || under !== h.under || push !== h.push) return '';
    const result = side && decided ? cap(side) + ' in ' + h[side] + ' of ' + decided : over + ' over · ' + under + ' under';
    return fact('vs ' + h.opponent + (h.core ? ' · roster included' : ''), result,
      h.n + (h.n === 1 ? ' meeting' : ' meetings') + (push ? ' · ' + push + (push === 1 ? ' push' : ' pushes') : ''));
  }

  function gameContext({doc, r, list, sel, grade, line, side}) {
    const rows = arr((doc.context || {}).rows).filter(x => x && safe(x.label) && safe(x.value));
    const s = r.sport, opp = r.player.opponent, card = doc.sports_card || {};
    const facts = [];
    if (s === 'nba' || s === 'nfl') {
      const eng = arr((card.engine || {}).rows).filter(e => e && num(e.value) && e.status !== 'proxy' && e.n > 0);
      const item = eng.find(e => e.key === 'pace') || eng.find(e => e.key === 'opp_pos_allowed');
      if (item && opp && card.next_opp === opp)
        facts.push(fact(item.label, fmt(item.value), item.n + ' games' + (safe(item.source) ? ' · ' + item.source : '')));
    } else if (s === 'tennis') {
      const format = rows.find(t => t.group === 'Match' && t.label === 'Match format');
      const surface = rows.find(t => t.group === 'Match' && t.label === 'Surface');
      const court = surface && String(surface.value).toLowerCase();
      const sets = format && /^Best of ([35]) sets$/i.exec(format.value);
      const match = list.filter(g => (!court || String(g.surface || '').toLowerCase() === court) &&
        (!sets || g.best_of === Number(sets[1])));
      if ((court || sets) && match.length && match.length < list.length)
        facts.push(fact([surface && surface.value, sets && sets[0]].filter(Boolean).join(' · '),
          fmt(total(match.map(g => g.value)) / match.length) + ' avg', match.length + ' of ' + list.length + ' matches'));
      else {
        const stated = [surface, format].filter(x => x && !rows.some(f => f.group === 'Used in forecast' &&
          f.label === x.label && f.value === x.value));
        if (stated.length) facts.push(fact('Match conditions', stated.map(x => x.value).join(' · ')));
      }
      const form = rows.find(t => t.group === 'Match context' && t.label === opp + ' · Last 10');
      if (form) facts.push(fact(form.label, form.value, 'Match record'));
    } else if (s === 'soccer') {
      const name = /saves|goalie|shots_on_target/.test(r.market.stat) ? 'Shots on target' : 'Shots';
      const form = rows.find(t => t.group === 'Team form (football-data)' &&
        t.label === opp + ' · ' + name + ' for / against · last 5');
      if (form && /shot|goal|saves/.test(r.market.stat)) facts.push(fact(opp + ' · ' + name.toLowerCase(), form.value, 'For / against · last 5'));
    } else if (s === 'nhl' || s === 'cfb') {
      const source = rows.find(t => t.group === 'Game log' && /^(ESPN|NHL) scoring log$/.test(t.label));
      if (source) facts.push(fact(source.label, source.value));
    } else if (s === 'cs2') {
      const row = arr((grade || {}).matchup).find(t => t && t.id === 'rank_band');
      if (row) facts.push(fact(row.label, row.value));
    } else if (s === 'dota') {
      const early = (doc.player_data || {}).early;
      const days = early && (Date.now() - Date.parse(early.newest)) / 86400000;
      if (early && early.status === 'ok' && days >= 0 && days <= 45 && num(early.kills_10) && early.kills_10_n > 0)
        facts.push(fact('Team kills at 10 min', fmt(early.kills_10), early.kills_10_n + ' maps'));
    } else if (s === 'valorant' || s === 'cod') {
      const game = list[sel], scope = mapCount(r.market.period), parts = arr((game || {}).splits);
      if (scope && parts.length === scope.n && parts.every((p, i) => p && p.position === scope.first + i && num(p.value)) &&
          exact(total(parts.map(p => p.value)), game.value)) {
        const summary = parts.map(p => 'Map ' + p.position + (safe(p.mode) ? ' · ' + p.mode : '') +
          ' · ' + fmt(p.value) + (['rounds', 'minutes'].includes(p.unit) && p.volume > 0 && num(p.volume) ?
            ' in ' + fmt(p.volume) + ' ' + units[p.unit][0] : ''));
        facts.push(fact('Selected series', summary.join(' / ')));
      } else {
        const row = rows.find(t => t.group === 'Game log' && /^All positions · \d+ maps$/.test(t.label));
        if (row) facts.push(fact(row.label, row.value, 'All positions combined'));
      }
    }
    const history = meetings({doc, r, line, side});
    if (history) facts.unshift(history);
    return facts.filter(Boolean).slice(0, 2).join('');
  }
  // An exchange price for the match and a two-sided quote on this player prop are
  // different markets. Neither is a grade. Do not read payout multipliers or another line.
  function prices({r, doc, side, grade, line}) {
    const rows = arr((doc.context || {}).rows);
    const match = rows.find(f => f && f.group === 'Match market (exchange)' &&
      /^Match market \((Kalshi|Polymarket), mid\)$/.test(f.label) && /· checked (?:[1-9]|1[0-5]) min ago$/.test(f.value));
    const win = arr((grade || {}).factors).find(f => f && f.live === false && ['p_team_market','p_win_market'].includes(f.id));
    let text = match ? fact(match.label, match.value) : win ? fact('Team win price', win.value, r.player.team) : '';
    const market = doc.market || {};
    if (side && (r.offer[side] || {}).offered !== false && market.available === true &&
        [market.p_over, market.p_under].every(v => num(v) && v >= 0 && v <= 1) &&
        Math.abs(market.p_over + market.p_under - 1) <= 0.001 && safe(market.source)) {
      text += fact('Book-implied · ' + cap(side) + ' ' + line, (market['p_' + side] * 100).toFixed(1) + '%', market.source);
    }
    return text;
  }

  function modelUsed(doc, r, side, grade) {
    const sc = r.scout || {}, f = doc.forecast || {};
    return !sc.chance_withheld && !sc.hold && !r.forecast_pending && !r.extra && num(sc.projection) &&
      (!sc.side || sc.side === side) && (grade ? !grade.hold : f.sample > 0 &&
      exact(f.line, r.offer.line) && f.side === sc.side);
  }
  function model({r, doc, side, grade}) {
    if (!modelUsed(doc, r, side, grade)) return '';
    const f = doc.forecast || {};
    const sample = grade ? grade.sample : {n: f.sample, unit: unit(r.sport, f.sample)};
    const heading = 'Forecast inputs' + (sample && sample.n > 0 && safe(sample.unit) ? ' · ' + sample.n + ' ' + sample.unit : '');
    const fs = arr((grade || {}).factors).filter(x => x && x.live === true && safe(x.value) && safe(x.label));
    const effect = f => num(f.effect) && f.effect !== 0 && ['pct', 'stat'].includes(f.effect_unit);
    const relevant = f => /pace|tempo|round|minute|target|attempt|carry|opponent|game|share/i.test(f.label);
    const selected = fs.filter(effect).concat(fs.filter(f => !effect(f) && relevant(f))).slice(0, 2);
    // A stored raw feature can be a standardized score. Report the saved effect rather
    // than describing a signed score as a real-world count of kills, minutes or rounds.
    const factors = selected.map(f => effect(f) ?
      fact(f.label, (f.effect > 0 ? '+' : '−') + fmt(Math.abs(f.effect)) + (f.effect_unit === 'pct' ? '%' : ''),
        r.sport === 'lol' ? 'Per-game projection effect' : 'Projection effect') : fact(f.label, f.value)).join('');
    return group(heading, factors || (sample && !grade ? arr((doc.context || {}).rows).filter(t =>
      t && t.group === 'Used in forecast' && ['Surface', 'Match format'].includes(t.label))
      .map(t => fact(t.label, t.value)).join('') : ''));
  }

  // One observation at a time, in the exact same scope and order as Results.
  // The real offer, played side, forecast, filters and history stay immutable.
  function impact({r, list, line, side, sel, stat}) {
    const n = list.length;
    if (n < 3 || !num(line) || !['over','under'].includes(side)) return '';
    const values = list.map(g => g.value);
    const sum = total(values);
    if (!num(sum)) return '';
    const avg = sum / n;
    const low = values.indexOf(Math.min(...values)), high = values.indexOf(Math.max(...values));
    if (low === high) return '';
    const picked = Number.isInteger(sel) && sel >= 0 && sel < n;
    const first = picked ? sel : 0;
    const candidates = [[first, picked ? 'Selected' : 'Latest'], [high, 'Highest'], [low, 'Lowest']];
    const hit = v => side === 'over' ? v > line : v < line;
    const hits = values.filter(hit).length, pushes = values.filter(v => v === line).length;
    const meanText = v => fmt(v, 2);
    const scale = Math.max(Math.abs(line-avg), Math.abs(line-(sum-values[high])/(n-1)),
      Math.abs(line-(sum-values[low])/(n-1)));
    if (!(scale > 0) || !num(scale)) return '';
    const position = x => (50 + 44 * ((x - line) / scale)).toFixed(3) + '%';
    const record = (h, p, count) => {
      const dec = count - p;
      return (dec ? h + '/' + dec + ' ' + cap(side) : 'No decisions') +
        (p ? ' · ' + p + (p === 1 ? ' push' : ' pushes') : '');
    };
    const cell = (label, mean, tally) => '<div><dt>' + esc(label) + '</dt><dd>' +
      esc(meanText(mean)) + '<small>' + esc(tally) + '</small></dd></div>';
    const date = g => {
      const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(g.date || ''));
      if (!match || +match[2] < 1 || +match[2] > 12 || +match[3] < 1 || +match[3] > 31) return '';
      return 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ')[+match[2]-1] + ' ' + Number(match[3]);
    };
    const frame = ([i], pos) => {
      const g = list[i], without = (sum-g.value)/(n-1);
      const after = record(hits - Number(hit(g.value)), pushes - Number(g.value === line), n-1);
      const beforeGap = Math.sign(Number(meanText(avg)) - line);
      const afterGap = Math.sign(Number(meanText(without)) - line);
      const caption = !afterGap ? 'Average lands on ' + fmt(line) :
        'Average ' + (beforeGap === afterGap ? 'stays ' : 'moves ') +
        (afterGap > 0 ? 'above ' : 'below ') + fmt(line);
      const who = [date(g), safe(g.opponent) ? String(g.opponent) : ''].filter(Boolean).join(' · ');
      return '<div data-impact-panel="' + pos + '"' + (pos ? ' hidden' : '') + '>' +
        '<div class="li-omit"><span>' + esc(who || 'Result ' + (n-i) + ' of ' + n) + '</span>' +
        '<b>' + esc(fmt(g.value) + ' ' + stat) + '</b></div>' +
        '<dl class="li-pair">' + cell('All ' + n, avg, record(hits, pushes, n)) +
        cell('Without this ' + unit(r.sport, 1), without, after) + '</dl>' +
        '<div class="li-scale" aria-hidden="true" style="--a:' + position(avg) + ';--b:' + position(without) +
        '"><i></i><b></b><em></em></div><p class="li-explain">' +
        esc(caption) + '</p></div>';
    };
    return '<section class="li-impact" aria-label="Impact on the historical average">' +
      '<h5>What moves the average?</h5><p>Leave out one ' + unit(r.sport, 1) + ' to compare.</p>' +
      '<div role="group" class="li-choices" aria-label="Result to leave out">' +
      candidates.map(([,label], i) => '<button type="button" data-impact-choice="' + i +
        '" aria-pressed="' + (i === 0) + '">' + label + '</button>').join('') +
      '</div><div class="li-diff" aria-live="polite" aria-atomic="true">' +
      candidates.map(frame).join('') + '</div></section>';
  }

  document.addEventListener('click', e => {
    const button = e.target.closest && e.target.closest('#hub-detail.v3p-l3 .li-impact [data-impact-choice]');
    if (!button) return;
    const root = button.closest('.li-impact');
    root.querySelectorAll('[data-impact-choice]').forEach(b => b.setAttribute('aria-pressed', String(b === button)));
    root.querySelectorAll('[data-impact-panel]').forEach(p => { p.hidden = p.dataset.impactPanel !== button.dataset.impactChoice; });
  });

  // Remember only the fold for the open player and period. All numeric control values come
  // from a fresh render. The card can be rebuilt on any side, alternate, window or bar change.
  let opened = null;
  document.addEventListener('toggle', e => {
    const d = e.target;
    if (d.matches && d.matches('#hub-detail.v3p-l3 details.li-study') && d.isConnected)
      opened = d.open ? d.dataset.liScope : null;
  }, true);
  document.addEventListener('click', e => {
    const control = e.target.closest && e.target.closest('#hub-detail.v3p-l3 .li-switch [data-li-rate]');
    if (!control) return;
    const panel = control.closest('.li-pace');
    panel.querySelectorAll('[data-li-rate]').forEach(c => c.setAttribute('aria-pressed', c === control ? 'true' : 'false'));
    // Text nodes only. A child-list mutation is a signal for the hub to repaint this
    // chart and would discard the focused button before the next key press.
    panel.querySelector('.li-target dd').firstChild.nodeValue = control.dataset.liRate;
    panel.querySelector('.li-numbers > div:last-child dd').firstChild.nodeValue = control.dataset.liGap;
  });
  V.inspectLine = input => {
    const {r, doc, side, line, list, period, stat} = input;
    if (!r || !r.player || !r.market || !r.offer || !r.market.stat || !r.market.period || !stat || !num(line) ||
        !exact(line, Number(r.offer.line)) || !list.length || !list.every(g => g && num(g.value))) return '';
    const recordScope = (r.history || {}).scope;
    const sourceScope = (doc.history || {}).scope || recordScope;
    if (recordScope && sourceScope !== recordScope) return '';
    const regulation = r.sport === 'soccer' && sourceScope === 'regulation' && r.market.period === 'full_game';
    if (sourceScope && sourceScope !== r.market.period && !regulation) return '';
    const key = JSON.stringify([r.sport, (r.event || {}).id, r.player.key || r.player.name, r.market.stat, r.market.period]);
    const title = side ? cap(side) + ' ' + line : 'Line ' + line;
    const workload = modeRates(input) || pace(input), check = gameContext(input);
    const quote = (r.scout || {}).chance_withheld || r.extra || r.forecast_pending ? '' : prices(input);
    const explanation = model(input);
    const comparison = group('Comparison only', check + quote);
    return '<details class="li-study" data-li-scope="' + esc(key) + '"' + (opened === key ? ' open' : '') + '>' +
      '<summary><span>Inspect ' + esc(title) + '</span><small>' + esc(workload ? 'Workload & pace' : 'Closest results') +
      '</small></summary><div class="li-content"><p class="li-byline">' +
      esc([r.player.name, stat, period, regulation ? 'Regulation time history' : ''].filter(Boolean).join(' · ')) + '</p>' +
      (workload || edges(input)) + impact(input) + (explanation || comparison ? '<div class="li-sources">' + explanation + comparison + '</div>' : '') +
      '<p class="li-note">Exploring past results leaves the forecast and grade unchanged.</p></div></details>';
  };
})();
