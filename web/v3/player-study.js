/* Trends and Compare on the selected player card.
   Reads the approved history for this exact offer via splits.prepare. No new
   requests, guessed fields, price conversions, model changes or saved picks. */
(function () {
  'use strict';
  const V = window.ScoutV3;
  if (!V) return;
  const esc = V.esc, num = Number.isFinite;
  const text = v => typeof v === 'string' ? v.trim() : '';
  const pretty = (n, d = 2) => String(+n.toFixed(d));
  const cap = s => s.slice(0, 1).toUpperCase() + s.slice(1);
  const mean = rows => rows.reduce((s, g) => s + g.value, 0) / rows.length;
  const one = n => n.toFixed(1);
  const rowName = (c, n) => c.r.sport === 'tennis' || c.r.sport === 'soccer' ? (n === 1 ? 'match' : 'matches') : (n === 1 ? 'game' : 'games');
  const sameClub = (sport, a, b) => window.ScoutDefense?.sameClub ? window.ScoutDefense.sameClub(sport, a, b) : a.toLowerCase() === b.toLowerCase();
  const nLabel = (c, n) => n + ' ' + rowName(c, n);
  const observed = (c, n) => c.r.sport === 'nhl' ? Math.round(n * 60) / 60 : n;
  const sports = new Set(['nba','wnba','cbb','nfl','cfb','nhl','mlb','tennis','soccer']);
  const state = new WeakMap();
  const icon = (d, w = 18) => '<svg width="' + w + '" height="' + w + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' + d + '"/></svg>';
  const right = icon('m9 6 6 6-6 6'), down = icon('m6 9 6 6 6-6');
  const pulse = icon('M3 19h18M3 14l6-6 4 4 8-9m-6 0h6v6',20);
  const sliders = icon('M3 6h3m4 0h11M3 18h11m4 0h3M8 4a2 2 0 1 0 0 4 2 2 0 1 0 0-4m8 12a2 2 0 1 0 0 4 2 2 0 1 0 0-4');
  const section = (action, name) => '<button type="button" data-study-go="' + action + '">' + name + right + '</button>';
  const title = c => c.stat || text(globalThis.scoutNames?.statName?.(c.r)) || text(c.r.market.stat_label) || text(c.r.market.stat).replace(/_/g, ' ');
  const active = c => num(c.line) && c.comparable && (!c.research?.history_scope || c.research.history_scope === c.r.market.period || c.research.settles_line === true);
  const basis = c => c.line === c.offeredLine ? 'Line ' : 'Test line ';
  const side = c => c.side === 'over' || c.side === 'under' ? c.side : null;
  const badge = (s, t) => '<span class="pgs-tag ' + s + '">' + esc(t) + '</span>';
  const label = (c, rows) => c.scope || c.period || nLabel(c, rows.length);
  const exposure = {
    minutes:'Minutes', shot_attempts:'Shot attempts', three_attempts:'Three-point attempts',
    free_throw_attempts:'Free throw attempts', usage_pct:'Usage', rest_days:'Days of rest',
    game_total:'Pregame total', spread:'Pregame spread', targets:'Targets', offense_snaps:'Offensive snaps',
    rush_att:'Carries', pass_att:'Pass attempts', pass_air_yds:'Air yards', red_zone_targets:'Red zone targets',
    red_zone_carries:'Red zone carries', wind_mph:'Wind speed', temperature_f:'Temperature',
    shots_against:'Shots faced', shifts:'Shifts', shots_on_goal:'Shots on goal', blocked_shots:'Shots blocked',
    plate_appearances:'Plate appearances', at_bats:'At bats', batting_slot:'Batting order',
    batters_faced:'Batters faced', pitch_count:'Pitch count', pitcher_outs:'Outs recorded',
    possession:'Team possession', opponent_possession:'Opponent possession', shots:'Shots',
    touches:'Touches', chances_created:'Chances created', shots_on_target:'Shots on target',
    sets_played:'Sets played', games_played:'Games played', first_serve_pct:'First serves in',
    service_points_won:'Service points won', return_points_won:'Return points won',
    opponent_rank:'Opponent rank'
  };
  const supported = {
    nba:'minutes usage_pct shot_attempts three_attempts free_throw_attempts rest_days game_total spread',
    nfl:'targets rush_att pass_att offense_snaps red_zone_targets red_zone_carries pass_air_yds rest_days wind_mph temperature_f game_total spread',
    nhl:'minutes shots_against shifts shots_on_goal blocked_shots',
    mlb:'plate_appearances batters_faced pitch_count at_bats batting_slot pitcher_outs',
    soccer:'minutes possession opponent_possession shots shots_on_target touches chances_created',
    tennis:'sets_played games_played first_serve_pct service_points_won return_points_won opponent_rank'
  };
  supported.cbb = supported.wnba = supported.nba;
  supported.cfb = supported.nfl;
  const sameStat = {min:'minutes',toi:'minutes',time_on_ice:'minutes',fga:'shot_attempts',pass_attempts:'pass_att',
    rush_attempts:'rush_att', rushing_attempts:'rush_att',sog:'shots_on_goal',pitches_thrown:'pitch_count'};
  function metrics(c) {
    const sport = c.r.sport, key = c.r.market.stat;
    const keys = supported[sport].split(' ').filter(k => k !== key && k !== sameStat[key]);
    const first = /^(pass_|longest_completion|sacks_taken)/.test(key) ? 'pass_att' :
      /^(rush_|longest_rush)/.test(key) ? 'rush_att' : /^rec/.test(key) ? 'targets' :
      key === 'saves' ? 'shots_against' : key === 'threes' ? 'three_attempts' : '';
    if (keys.includes(first)) keys.unshift(...keys.splice(keys.indexOf(first), 1));
    return keys.map(k => ({
      key:k, label:sport === 'nhl' && k === 'minutes' ? 'Ice time' : exposure[k],
      read(g) {
        let v = g.stats?.[k] ?? g[k];
        if (v == null && (g.unit === 'min' ? 'minutes' : g.unit) === k && g.volume > 0) v = g.volume;
        if (!num(v) || (v < 0 && !['temperature_f','spread','pass_air_yds'].includes(k))) return null;
        if (['possession','opponent_possession','usage_pct','first_serve_pct'].includes(k) && v > 100) return null;
        return k === 'minutes' ? observed(c, v) : v;
      },
      fmt(v) {
        if (k === 'minutes' && sport === 'nhl') {
          const sec = Math.round(v * 60);
          return Math.floor(sec / 60) + ':' + String(sec % 60).padStart(2, '0');
        }
        return pretty(v, 4) + (k === 'minutes' ? ' min' : k.endsWith('_pct') || k.endsWith('possession') ? '%' :
          k === 'wind_mph' ? ' mph' : k === 'temperature_f' ? '°F' : '');
      }
    }));
  }
  // A cut always falls on an observation. Never split equal values or choose
  // the split with the largest outcome difference. Default to balanced counts.
  function cutChoices(list) {
    const xs = list.slice().sort((a,b) => a-b), values = [];
    let at = 0, gap = Infinity;
    xs.forEach((v, i) => {
      if (!i || v === xs[i-1]) return;
      const d = Math.abs(xs.length - 2*i);
      if (d < gap) { gap = d; at = values.length; }
      values.push(v);
    });
    return {values, at};
  }
  function groups(c, rows, measures) {
    if (rows.length < 2) return [];
    const out = [];
    for (const m of measures) {
      const xs = rows.map(m.read).filter(num);
      if (xs.length < 2) continue;
      const split = cutChoices(xs);
      if (split.values.length) out.push({...m, ...split});
    }
    function binary(key, label, read, names) {
      const values = rows.map(read);
      if (values.includes(true) && values.includes(false)) out.push({key, label, read, names});
    }
    binary('starter','Starting role',g => g.starter,['Starts','Off bench']);
    binary('home','Venue',g => g.home,['Home','Away']);
    const opp = text(c.r.player?.opponent);
    if (opp) binary('opponent','Opponent',g => text(g.opponent) ? sameClub(c.r.sport, text(g.opponent), opp) : null,['vs ' + opp,'Other opponents']);
    // A teammate missing from a box score has unknown status. Both cohorts
    // require an explicit positive or negative appearance, never name absence.
    if (['nba','nfl','wnba','cbb','cfb'].includes(c.r.sport)) {
      const team = text(c.r.player?.team);
      const known = rows.filter(g => team && text(g.team) === team);
      const list = (g,key) => Array.isArray(g[key]) ? g[key].map(text).filter(Boolean) : [];
      const names = [...new Set(known.flatMap(g=>list(g,'without_teammates')))].sort();
      for (const name of names) {
        if (name === c.r.player?.name) continue;
        binary('mate:' + name,'With / without ' + name,g=>{
          if (text(g.team) !== team) return null;
          const yes = list(g,'with_teammates').includes(name), no = list(g,'without_teammates').includes(name);
          return yes === no ? null : yes;
        },['With ' + name,'Without ' + name]);
      }
    }
    if (c.r.sport === 'tennis') {
      const surfaces = [...new Set(rows.map(g => text(g.surface)).filter(Boolean))].sort();
      surfaces.forEach(s => binary('court:' + s,'Surface · ' + s,g => text(g.surface) ? text(g.surface) === s : null,[s,'Other surfaces']));
    }
    return out;
  }
  function splitOn(rows, m, cut) {
    const [a,b] = [[],[]];
    for (const g of rows) {
      const v = m.read(g);
      if (m.names ? typeof v === 'boolean' : num(v)) ((m.names ? v : v >= cut) ? a : b).push(g);
    }
    return [a,b];
  }
  const choose = (name, options, val, aria) => '<label class="pgs-select"><select aria-label="' + esc(aria)
    + '" data-study-change="' + name + '">' + options.map(([v, t]) => '<option value="' + esc(String(v))
      + '"' + (v === val ? ' selected' : '') + '>' + esc(t) + '</option>').join('') + '</select>' + down + '</label>';
  const pick = (name, value, inner, current, attributes = '') => '<button type="button" data-study-action="' + name
    + '" data-choice="' + esc(String(value)) + '"' + (current == null ? '' : ' aria-pressed="' + (current === value) + '"') + attributes + '>' + inner + '</button>';
  const heading = (main, detail) => '<div class="pgs-heading"><h4>' + main + '</h4>' + (detail ? '<span>' + detail + '</span>' : '') + '</div>';
  function result(c,g) { return g.value === c.line ? 'at' : g.value > c.line ? 'over' : 'under'; }
  function tally(c, rows) {
    const n = {over:0,under:0,at:0};
    rows.forEach(g => n[result(c,g)]++);
    return n;
  }
  function day(g) {
    const d = /^(\d{4})-(\d\d)-(\d\d)/.exec(g.date);
    const month = d && 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ')[+d[2]-1];
    return month ? month + ' ' + Number(d[3]) + ', ' + d[1] : text(g.date);
  }

  // Quantiles use linear interpolation over sorted observations (inclusive).
  function distribution(rows) {
    const a = rows.map(r => r.value).sort((a,b) => a-b);
    function q(p) {
      const i = (a.length - 1)*p, lo = Math.floor(i);
      return a[lo] + (a[Math.ceil(i)] - a[lo])*(i-lo);
    }
    return {min:a[0], q1:q(.25), median:q(.5), q3:q(.75), max:a[a.length-1], avg:mean(rows)};
  }
  const percent = ratio => pretty(100 * ratio, 1) + '%';
  // Use the same denominator as Results. Equal-to-line outcomes stay in the
  // game log and the distribution, but never in the directional hit rate.
  function sample(c, rows) {
    const n = tally(c, rows), s = side(c), total = n.over + n.under;
    const hits = s && active(c) ? n[s] : null;
    const record = hits == null ? n.over + ' over · ' + n.under + ' under' : hits + '/' + total + ' ' + cap(s);
    return {n,total,hits,rate:total && hits != null ? hits / total : null,
      text:!active(c) ? '' : total ? record + (n.at ? ' · ' + n.at + ' at line' : '') : 'All at line'};
  }
  // This is a descriptive comparison, not a forecast or a change in price.
  // Skip percentages on tiny samples and compare like with like on both sides.
  function profile(c, cohorts, names) {
    const compare = active(c), s = side(c);
    const ds = cohorts.map(distribution), samples = cohorts.map(gs=>sample(c,gs));
    const rates = samples.every(g=>g.rate != null && g.total >= 5);
    const single = ds.length === 1, hasTies = compare && samples.some(g=>g.n.at);
    const summary = ds.map((d, i) => {
      const rows = cohorts[i], g = samples[i];
      const context = nLabel(c, rows.length);
      const average = '<strong>' + one(d.avg) + '</strong>';
      const fill = rates ? '<div class="pgs-track" aria-hidden="true"><i style="width:' + g.rate*100 + '%"></i></div>' : '';
      const group = esc(names[i]);
      return '<div class="pgs-value pgs-' + i + '"><div class="pgs-key">' + group + '</div>' +
        (rates ? '<div class="pgs-rate">' + percent(g.rate) + '</div>' + fill :
          '<div class="pgs-total">' + average + ' avg</div><span>' + context + '</span>') +
        (g.text ? pick('games', i, '<b>' + esc(g.text) + '</b>' + right, null,
          ' class="pgs-open-games" aria-label="View ' + esc(names[i] + ', ' + context + ', ' + g.text) + '"') : '') +
        (rates ? '<div class="pgs-total" aria-label="' + esc(names[i] + ' average ' + one(d.avg)) + '">' + average + '</div>' : '') + '</div>';
    }).join('');
    const header = rates ? 'Share of past games' : (compare ? 'Past results' : 'Recorded averages');
    const splitLabel = !compare ? '' : (c.line !== c.offeredLine ? 'Test line ' : s ? cap(s) + ' ' : 'Line ') + c.line;
    const info = '<div class="pgs-caption"><span>' + header + '</span>' +
      (splitLabel ? '<span class="pgs-threshold">' + esc(splitLabel) + '</span>' : '') + '</div>';
    const range = d => d.max === d.min ? pretty(d.min,5) : pretty(d.min,5) + ' to ' + pretty(d.max,5);
    const table = (label,read) => '<div><b class="pgs-0">' + read(ds[0]) + '</b><span>' + label + '</span>' +
      (single ? '' : '<b class="pgs-1">' + read(ds[1]) + '</b>') + '</div>';
    const notes = hasTies && s && samples.some(g=>g.total) ? '<p class="pgs-basis">Results exactly on the line are not counted in the share.</p>' : '';
    return '<div class="pgs-hero' + (single ? ' pgs-solo' : '') + (rates ? ' pgs-hits' : '') + '">' + info +
      '<div class="pgs-side">' + summary + (rates ? '<span class="pgs-avg-label">Average</span>' : '') + '</div>' +
      '<div class="pgs-stats">' + table('Median',d=>pretty(d.median,6)) + table('Range',range) + '</div>' +
      notes + spread(c, names, ds) + '</div>';
  }
  function spread(c, names, ds) {
    const compare = active(c);
    const lo = Math.min(...ds.map(d=>d.min), compare ? c.line : Infinity);
    const hi = Math.max(...ds.map(d=>d.max), compare ? c.line : -Infinity);
    const pos = value => hi > lo ? 1 + (value - lo) * 98 / (hi - lo) : 50;
    const mark = ds.map((d, i) => {
      const band = (a,b) => 'left:' + pos(a) + '%;width:' + (pos(b)-pos(a)) + '%';
      const desc = names[i] + ', low ' + pretty(d.min,5) + ', lower quartile ' + pretty(d.q1,7) +
        ', median ' + pretty(d.median,6) + ', upper quartile ' + pretty(d.q3,7) + ', high ' + pretty(d.max,5);
      return '<div class="pgs-plot-key pgs-' + i + '">' + esc(names[i]) + '</div>' +
        '<div role="img" class="pgs-lane pgs-' + i + '" aria-label="' + esc(desc) + '"><i style="' + band(d.min,d.max)
        + '"></i><b style="' + band(d.q1,d.q3) + '"></b><span style="left:' + pos(d.median) + '%"></span></div>';
    }).join('');
    return '<details class="pgs-spread"><summary>' + sliders + 'Result distribution' + down + '</summary>' +
      '<div class="pgs-plot' + (compare ? ' has-mark' : '') + '"' + (compare ? ' style="--at:' + pos(c.line) + '%"' : '') + '>' + mark +
      (compare ? '<i class="pgs-line"></i><span class="pgs-offer-mark">' + esc(basis(c) + c.line) + '</span>' : '') + '</div>' +
      '<div class="pgs-scale' + (hi === lo ? ' is-point' : '') + '" aria-hidden="true"><span>' + pretty(lo,5) + '</span>' +
      (hi > lo ? '<span>' + pretty(hi,5) + '</span>' : '') + '</div>' +
      '<div class="pgs-legend"><span>Median</span><span>Middle 50%</span><span>Range</span></div></details>';
  }
  function windows(c, list, n) {
    if (list.length <= 5) return '';
    const ln = list.length;
    const options = [5,10,20].filter(k => k < ln);
    return '<div class="pgs-choices" role="group" aria-label="Recent sample">' +
      [...options,ln].map(v => pick('span',v,v === ln ? 'All ' + ln : 'Last ' + v,n)).join('') + '</div>';
  }
  const WORK = new Set(['targets','rush_att','pass_att','offense_snaps','red_zone_targets','red_zone_carries','pass_air_yds']);
  function breakdown(c, cohorts, measures, options) {
    if (cohorts.length < 2) return '';
    const lines = [];
    for (const m of measures) {
      const sets = cohorts.map(gs => gs.map(m.read).filter(num));
      if (sets.some(s => !s.length)) continue;
      // Work a football player never does is not a change. A 0 in one sample only is.
      if (/^(nfl|cfb)$/.test(c.r.sport) && WORK.has(m.key) && sets.every(s => s.every(v => v === 0))) continue;
      const vals = sets.map(s => s.reduce((a,b)=>a+b,0)/s.length);
      const part = sets.some((s,i) => s.length !== cohorts[i].length);
      const display = i => (m.key === 'minutes' && c.r.sport === 'nhl' ? m.fmt(vals[i]) : one(vals[i]) +
        (m.key.endsWith('_pct') || m.key.endsWith('possession') ? '%' : '')) +
        (part ? '<small>in ' + sets[i].length + '</small>' : '');
      const inner = '<b class="pgs-0">' + display(0) + '</b><span>' + esc(m.label) + (m.key === 'temperature_f' ? ' (°F)' : m.key === 'wind_mph' ? ' (mph)' : '') + '</span><b class="pgs-1">' + display(1) + '</b>';
      lines.push(options.some(k=>k.key === m.key) ? pick('measure',m.key,inner + right,null,' aria-label="' + esc(m.label + ', ' +
        m.fmt(vals[0]) + ' in ' + sets[0].length + ' vs ' + m.fmt(vals[1]) + ' in ' + sets[1].length + '. Compare by ' + m.label.toLowerCase()) + '"') : '<div>' + inner + '</div>');
    }
    if (!lines.length) return '';
    return '<section class="pgs-section">' + heading('What changed?', 'Averages') +
      '<div class="pgs-keys"><b class="pgs-0">Last ' + cohorts[0].length + '</b><b class="pgs-1">Previous ' + cohorts[1].length + '</b></div>' +
      '<div class="pgs-stats">' + lines.join('') + '</div></section>';
  }

  const boxLabels = {
    points:'Points',assists:'Assists',rebounds:'Rebounds',threes:'Threes made',steals:'Steals',
    blocks:'Blocks',turnovers:'Turnovers',fouls:'Fouls',pass_cmp:'Completions',pass_yds:'Pass yards',
    pass_td:'Pass TDs',pass_int:'Interceptions',rush_yds:'Rush yards',rec:'Receptions',rec_yds:'Receiving yards',
    rush_td:'Rush TDs',rec_td:'Receiving TDs',goals:'Goals',saves:'Saves',goals_allowed:'Goals allowed',
    hits:'Hits',penalty_minutes:'Penalty minutes',plus_minus:'Plus/minus',power_play_points:'Power play points',
    batter_strikeouts:'Strikeouts',batter_walks:'Walks',pitcher_strikeouts:'Strikeouts',earned_runs:'Earned runs',
    hits_allowed:'Hits allowed',walks_allowed:'Walks allowed',rbi:'RBI',runs:'Runs',home_runs:'Home runs',
    total_bases:'Total bases',stolen_bases:'Stolen bases',tackles:'Tackles',passes:'Passes',crosses:'Crosses',
    clearances:'Clearances',games_won:'Games won',sets_won:'Sets won',aces:'Aces',double_faults:'Double faults',
    break_points_won:'Break points won'
  };
  function details(c, g, measures) {
    const cells = [];
    function item(name,v) {
      cells.push('<div><dt>' + esc(name) + '</dt><dd>' + esc(String(v)) + '</dd></div>');
    }
    if (typeof g.starter === 'boolean') item('Role',g.starter?'Starter':'Bench');
    if (typeof g.home === 'boolean') item('Venue',g.home?'Home':'Away');
    if (g.surface && text(g.surface)) item('Surface', text(g.surface));
    for (const m of measures) {
      const v = m.read(g);
      if (num(v)) item(m.label,m.fmt(v));
    }
    for (const [k,name] of Object.entries(boxLabels)) {
      const v = g.stats?.[k];
      if (k !== c.r.market.stat && num(v)) item(name,pretty(v,4));
    }
    return cells.length ? '<dl class="pgs-box">' + cells.join('') + '</dl>' : '';
  }
  function single(c, g, measures) {
    const ctx = [day(g),text(g.opponent) && 'vs ' + text(g.opponent)].filter(Boolean).join(' · ');
    return '<div class="pgs-hero pgs-single"><div class="pgs-key pgs-0">' + esc(ctx) + '</div>'
      + '<div class="pgs-total"><strong>' + esc(String(g.value)) + '</strong> ' + esc(title(c)) + '</div>'
      + details(c,g,measures) + '</div>';
  }
  function gameList(c, cohorts, names, prefs, m, measures) {
    const ix = prefs.group === 1 && cohorts.length > 1 ? 1 : 0;
    const gs = cohorts[ix], tallyMode = active(c), n = tally(c,gs);
    const mask = tallyMode && ['under','over','at'].includes(prefs.outcome) && n[prefs.outcome] ? prefs.outcome : 'all';
    const items = mask === 'all' ? gs : gs.filter(g=>result(c,g) === mask);
    const tags = !tallyMode ? '' : '<div class="pgs-outcomes" role="group" aria-label="Show results relative to the line">'
      + pick('outcome','all','All <b>' + gs.length + '</b>',mask)
      + ['under','at','over'].map(k => (n[k] || k !== 'at') ? pick('outcome',k,(k === 'at' ? 'At line' : cap(k))
        + ' <b>' + n[k] + '</b>',mask,n[k] ? '' : ' disabled') : '').join('') + '</div>';
    const limit = prefs.more ? items.length : 5;
    const row = g => {
      const who = [g.home === false ? 'at' : g.home === true ? 'vs' : '', text(g.opponent)].filter(Boolean);
      const sub = [text(g.opponent) ? who.join(' ') : '', text(g.surface), m && !m.names ? m.fmt(m.read(g)) : ''].filter(Boolean);
      const margin = g.value - c.line;
      const info = gs.length > 1 || cohorts.length > 1 ? details(c,g,measures) : '';
      const dir = result(c,g);
      const correct = tallyMode && side(c) && margin !== 0 ? (dir === side(c) ? ' is-hit' : ' is-miss') : '';
      const delta = margin ? '<span>' + cap(dir) + '</span> ' + (margin > 0 ? '+' : '−') + pretty(Math.abs(margin),5) : 'At line';
      const line = '<span>' + esc(day(g)) + (sub.length ? '<small>' + esc(sub.join(' · ')) + '</small>' : '') + '</span><strong>' + esc(String(g.value)) + '</strong>'
        + (tallyMode ? '<span class="pgs-diff' + correct + '">' + delta + '</span>' : '');
      return '<li>' + (info ? '<details class="pgs-expand"><summary>' + line + right + '</summary>' + info + '</details>'
        : '<div class="pgs-static">' + line + '</div>') + '</li>';
    };
    const back = prefs.fromSample != null ? pick('back',prefs.fromSample,'Summary ' + icon('M12 19V5m-6 6 6-6 6 6',15),null,' class="pgs-back"') : '';
    return '<section class="pgs-section pgs-log" tabindex="-1" aria-label="' + esc(names[ix]) + '">' + heading(rowName(c,2) === 'matches' ? 'Match log' : 'Game log',
      back || (tallyMode ? esc(basis(c) + c.line) : esc(label(c,gs)))) +
      (cohorts.length > 1 ? '<div class="pgs-choices" role="group" aria-label="Compare game logs">' + names.map((n,i) => pick('group',i,esc(n),ix)).join('') + '</div>' : '')
      + tags + '<div class="pgs-rowhead"><span>Date' + (m && !m.names ? ' · ' + esc(m.label) : '') + '</span><span>Result</span>' + (tallyMode ? '<span>' + esc(basis(c) + c.line) + '</span>' : '') + '</div>'
      + '<ol>' + items.slice(0, limit).map(row).join('') + '</ol>'
      + (items.length > 5 ? pick('more','',prefs.more ? 'Show fewer' : 'Show all ' + nLabel(c,items.length)) : '') + '</section>';
  }

  function trends(c, model, prefs) {
    const {rows, measures, options} = model;
    const n = prefs.span === 'all' ? rows.length : Math.min(rows.length, prefs.span || 5), twin = rows.length >= n*2;
    const cohorts = [rows.slice(0,n)], names = [n === rows.length ? 'All ' + n : 'Last ' + n];
    if (twin) { cohorts.push(rows.slice(n,2*n)); names.push('Previous ' + n); }
    const change = twin ? mean(cohorts[0])-mean(cohorts[1]) : null;
    return heading('Recent form',twin ? '<b class="pgs-change">' + (Math.abs(change)<.05 ? 'Same average' : 'Avg ' + (change > 0 ? 'up ' : 'down ') + one(Math.abs(change))) + '</b>' : nLabel(c,n)) +
      windows(c,rows,n) + (rows.length === 1 ? single(c,rows[0],measures) : profile(c,cohorts,names)) + breakdown(c,cohorts,measures,options)
      + gameList(c,cohorts,names,prefs,null,measures);
  }
  // A later box score can insert new cutoffs before a member's selection.
  // Match the observed value itself, never a position in the old menu.
  function cutoffIndex(metric, prefs) {
    if (metric.names) return null;
    const i = prefs.measure === metric.key ? metric.values.indexOf(prefs.cut) : -1;
    return i < 0 ? metric.at : i;
  }
  function compare(c, model, prefs) {
    const {rows, options} = model, metric = options.find(o=>o.key === prefs.measure) || options[0];
    const index = cutoffIndex(metric, prefs);
    const cut = metric.values?.[index];
    const cohorts = splitOn(rows,metric,cut), names = metric.names || [metric.fmt(cut) + ' or more', 'Below ' + metric.fmt(cut)];
    const n = cohorts[0].length + cohorts[1].length;
    let picker = '';
    if (!metric.names && metric.values.length > 1) {
      picker = '<div class="pgs-cut">' + pick('step',-1,icon('M5 12h14'),null,' aria-label="Lower cutoff"' + (!index?' disabled':'')) +
        choose('cut',metric.values.map((v,i)=>[i, metric.fmt(v)]), index,'Split at ' + metric.label.toLowerCase()) +
        pick('step',1,icon('M5 12h14M12 5v14'),null,' aria-label="Raise cutoff"' + (index===metric.values.length-1?' disabled':'')) + '</div>';
    }
    return heading(rowName(c,2) === 'matches' ? 'Compare matches' : 'Compare games', n + ' of ' + rows.length) +
      '<div class="pgs-controls">' + choose('metric',options.map(m=>[m.key,m.label]),metric.key,'Compare by') + picker + '</div>'
      + profile(c,cohorts,names)
      + '<p class="pgs-note">' + (n !== rows.length ? nLabel(c,rows.length-n) + ' without this detail excluded. ' : '')
      + (Math.min(...cohorts.map(s=>s.length)) < 3 ? 'One group has fewer than three results. ' : '')
      + '</p>'
      + gameList(c,cohorts,names,prefs,metric,model.measures);
  }

  // Only the source's validated match rows, keeping the supplier's team names.
  // A keeper's own team must not be guessed from a shortened name.
  function teamRows(c) {
    const rows = c.context?.details?.soccer?.team_form;
    if (c.r.sport !== 'soccer' || !Array.isArray(rows)) return [];
    const groups = new Map(), teams = new Set();
    for (const g of rows) {
      const label = /^(.+) · (Shots|Shots on target|Corners|Cards|xG) for \/ against · last (5|10)$/.exec(text(g?.label));
      const v = /^(\d+(?:\.\d+)?) \/ (\d+(?:\.\d+)?)$/.exec(text(g?.value));
      if (!label || !v || !num(+v[1]) || !num(+v[2])) continue;
      const [,name,k,size] = label;
      teams.add(name);
      const key = size + '|' + k;
      if (!groups.has(key)) groups.set(key,{name:k,size,values:new Map()});
      const values = groups.get(key).values;
      values.set(name,values.has(name) ? null : [+v[1],+v[2]]);
    }
    if (teams.size !== 2) return [];
    return [...groups.values()].filter(g=>g.values.size === 2 && [...g.values.values()].every(Boolean));
  }
  function teamCompare(c, model, prefs) {
    const list = model.teams, windows = [...new Set(list.map(g=>g.size))].sort((a,b)=>+a-+b);
    const selected = windows.includes(prefs.teamWindow) ? prefs.teamWindow : windows[0];
    const items = list.filter(g=>g.size === selected);
    const [a,b] = items[0].values.keys();
    const order = ['Shots on target','Shots','xG','Corners','Cards'];
    const body = items.sort((x,y) => order.indexOf(x.name)-order.indexOf(y.name)).map(g=>{
      const l = g.values.get(a), r = g.values.get(b), max = Math.max(...l,...r,1);
      return '<div class="pgs-team"><h5>' + esc(g.name) + '</h5>' + ['For','Allowed'].map((name,i) =>
        '<div><b class="pgs-0">' + pretty(l[i]) + '</b><i class="pgs-0"><i style="width:' + l[i]*100/max + '%"></i></i><span>' + name +
        '</span><i class="pgs-1"><i style="width:' + r[i]*100/max + '%"></i></i><b class="pgs-1">' + pretty(r[i]) + '</b></div>').join('') + '</div>';
    }).join('');
    return '<section class="pgs-section">' + heading('Team form','Per match')
      + (windows.length === 1 ? '<p>Last ' + selected + ' matches</p>' :
        '<div class="pgs-choices" role="group" aria-label="Team form window">' + windows.map(w=>pick('team',w,'Last '+w,selected)).join('') + '</div>')
      + '<div class="pgs-keys"><b class="pgs-0">' + esc(a) + '</b><b class="pgs-1">' + esc(b) + '</b></div>'
      + body + '<p class="pgs-note">Team averages from football-data. For and allowed share one scale per stat.</p></section>';
  }
  const counts = new Set(('points assists rebounds threes pra pr pa ra steals blocks stocks turnovers goals saves shots shots_on_goal ' +
    'shots_on_target chances_created tackles passes crosses fouls yellow_cards red_cards fouls_suffered attempted_dribbles ' +
    'aces double_faults games_won games_played sets_played sets_won break_points_won tie_breakers_played blocked_shots ' +
    'faceoffs_won shots_against power_play_points goals_allowed pass_cmp pass_att pass_td pass_int rush_att rec receptions ' +
    'targets rush_td rec_td rush_rec_td pass_rush_rec_td solo_tackles sacks_taken home_runs hits total_bases batter_walks ' +
    'batter_strikeouts stolen_bases rbi hits_runs_rbi pitcher_outs pitcher_strikeouts walks_allowed hits_allowed earned_runs runs ' +
    'breakpoints_won passes_attempted goals_assists clearances shots_assisted').split(' '));
  // A half line can tie only on a stat that is itself scored in parts.
  const inParts = m => /(?:^|[ _])per[ _]|fantasy|fpts|sacks?\b(?!_taken)|%|percent|\brat(?:e|ing)|\btime\b|minutes|distance|average/i.test(m.stat + ' ' + (m.stat_label || ''));
  const countLine = (m, l) => counts.has(m.stat) || Number.isInteger(l * 2) && !Number.isInteger(l) && !inParts(m);
  // Yards and plus/minus can end below 0, so their Under has no floor.
  const belowZero = m => /plus|yds|yards|longest/i.test(m.stat + ' ' + (m.stat_label || ''));
  const setMarket = c => c.r.sport === 'tennis' && c.r.market.stat === 'games_won' && c.r.market.period === 'set1';
  function setScores(c, prefs) {
    const lost = prefs.set === 'lost';
    const scores = [0,1,2,3,4,5,6].map(i => [i,i<5 ? 6 : 7]);
    return '<section class="pgs-section">' + heading('First set scores','Player first')
      + '<div class="pgs-choices" role="group" aria-label="First set outcome">' + pick('set','won','Won the set',lost?'lost':'won')
      + pick('set','lost','Lost the set',lost?'lost':'won') + '</div><div class="pgs-scores">'
      + scores.map(([low,high]) => {
        const value = lost ? low : high, tag = result(c,{value});
        return '<span class="pgs-score"><b>' + value + ' : ' + (lost ? high : low) + '</b><span>' +
          (tag === 'at' ? 'At line' : cap(tag)) + '</span></span>';
      }).join('') + '</div><p class="pgs-note">Examples for a standard set with a tiebreak. A 6 : 7 loss still counts as six games won.</p></section>';
  }
  function context(c) {
    const src = c.doc.context?.rows;
    if (!Array.isArray(src)) return '';
    const allowed = c.r.sport === 'soccer' ? 'Regulation time averages' : 'Recorded game averages';
    const rows = src.filter(g=>g?.group === allowed && num(g.value) && text(g.label) && g.label.length < 96).slice(0,6);
    if (!rows.length) return '';
    return '<section class="pgs-section">' + heading(allowed,'') + '<dl class="pgs-facts">' +
      rows.map(g=>'<div><dt>'+esc(window.scoutNames?.measureName?.(g.label) || g.label)+'</dt><dd>'+pretty(g.value)+'</dd></div>').join('') + '</dl></section>';
  }
  function guide(c, prefs) {
    const l = c.line, integer = countLine(c.r.market, l), whole = Number.isInteger(l), signed = belowZero(c.r.market);
    const threshold = (name,str) => {
      const blocked = c.r.offer[name.toLowerCase()]?.offered === false;
      return '<div' + (blocked ? ' class="is-off"' : '') + '><span>' + name + '</span><b>' + esc(str) + '</b>'
        + (blocked ? '<small>Not offered</small>' : '') + '</div>';
    };
    const t = c.context?.details?.tennis, court = text(t?.surface) || text(c.context?.tonight?.surface);
    const format = [t?.best_of,c.context?.tonight?.best_of,c.r.event?.best_of].find(n=>[3,5].includes(n));
    const extra = c.r.sport === 'tennis' ? [text(c.r.event?.competition_label),court,text(t?.court),text(t?.round),format?'Best of '+format:''].filter(Boolean).join(' · ') : '';
    const sides = ['over','under'].filter(s=>c.r.offer[s]?.offered === true);
    return '<section class="pgs-guide">' + heading('Reading the line',esc(basis(c) + l))
      + (extra ? '<p>' + esc(extra) + '</p>' : '') + '<div class="pgs-goals">'
      + (l > 0 || !integer || signed ? threshold('Under', integer ? (l <= 1 && !signed ? '0' : (Math.ceil(l)-1) + ' or fewer') : 'Below ' + l) : '')
      + threshold('Over', integer ? (Math.floor(l)+1) + ' or more' : 'Above ' + l) + '</div>'
      + '<p class="pgs-note">' + (sides.length === 1 ? 'Only ' + cap(sides[0]) + ' is offered. ' : '')
      + ((whole || !integer) ? 'Exactly ' + l + ' is on the line. Check the book’s tie rules. ' : '')
      + 'No matching ' + rowName(c,2) + ' on file for this stat and period.</p></section>'
      + (setMarket(c) ? setScores(c,prefs) : '') + context(c);
  }
  function current(c) {
    if (c.historyUntil !== c.r.history_until) return false;
    if (c.historyUntil == null) return true;
    return num(c.historyUntil) && (window.scoutNow ? window.scoutNow() : Date.now()) < 1000*c.historyUntil;
  }
  function research(c) {
    const rows = c.filtered.filter(g=>g && num(g.value) && !g.zero_filled).sort((a,b)=>text(b.date).localeCompare(text(a.date)));
    const measures = metrics(c), options = groups(c,rows,measures);
    return {rows, measures, options, teams:teamRows(c)};
  }
  function prefsFor(c) {
    // splits.prepare owns one context per approved card and revision. Its
    // history array changes when the companion arrives. Keep choices only,
    // and calculate every displayed number again from the current rows.
    const stamp = JSON.stringify([c.line,c.side,c.filters,c.comparable,c.r.market.period]);
    const old = state.get(c);
    if (old && old.stamp === stamp) return old;
    const v = {stamp,study:{},conditions:{}};
    state.set(c,v);
    return v;
  }
  function render(c, model, tab) {
    const {rows, options, teams} = model, compareMode = tab === 'conditions', prefs = prefsFor(c)[tab];
    const filtered = Object.keys(c.filters).length > 0;
    let lead = '<div class="pgs-kicker">' + (compareMode ? sliders : pulse) + '<span>' + esc(title(c)) + '</span>'
      + (rows.length ? badge('',label(c,rows)) : badge('',c.period || 'This offer')) + '</div>';
    if (rows.length && (!active(c) || c.line !== c.offeredLine || filtered)) {
      const statuses = [!active(c) ? 'The history covers a different period from this offer.' :
        c.line !== c.offeredLine ? 'Testing ' + c.line + '. The offered line is ' + c.offeredLine + '.' : '',
        filtered ? rows.length + ' match your Results filters.' : ''].filter(Boolean);
      lead += '<p class="pgs-note">' + esc(statuses.join(' ')) + '</p>';
    }
    const focus = compareMode ? (options.length ? compare(c,model,prefs) : '') + (teams.length ? teamCompare(c,model,prefs) : '') :
      rows.length ? trends(c,model,prefs) + (setMarket(c) && active(c) ? setScores(c,prefs) : '') : guide(c,prefs);
    const said = text(c.doc.history?.research_note), note = V.researchNote ? V.researchNote(c.r, said) : said;
    if (rows.length && day(rows[0])) {
      const latest = text(rows[0].date).slice(0,10), before = Date.parse(c.r.event?.start_utc);
      const delay = before - Date.parse(latest);
      const trail = delay > 21*86400000 ? ' · ' + Math.floor(delay/604800000) + ' weeks before this event' : '';
      lead += '<div class="pgs-through">Through ' + esc(day(rows[0])) + trail + '</div>';
    }
    const foot = [note, c.filtered.length !== rows.length ? 'Unrecorded results excluded.' : ''].filter(Boolean).join(' ');
    return '<div class="pgs" data-study-view="' + tab + '">' + lead + focus +
      (foot ? '<p class="pgs-note">' + esc(foot) + '</p>' : '') +
      '<div class="pgs-links">' + (compareMode ? section('study',rows.length?'Recent form':'Line guide') :
        options.length || teams.length ? section('conditions',options.length?'Compare ' + rowName(c,2):'Compare teams') : '') +
      section('results',filtered ? 'Edit filters':'Results') + '</div></div>';
  }

  function brief(c, model) {
    const {rows, options} = model;
    const msg = rows.length ? 'Trends' : 'Line guide';
    const tag = rows.length >= 5 ? 'Last 5 · ' + one(mean(rows.slice(0,5))) + ' avg' :
      rows.length ? nLabel(c,rows.length) : setMarket(c) ? 'First set scores' : basis(c) + c.line;
    return '<div class="pgs-quick"><button type="button" data-study-go="study">' + pulse + '<span><b>' + esc(msg) + '</b><small>'
      + esc(tag + (rows.length && !active(c) ? ' · ' + label(c,rows) : '')) + '</small></span>' + right + '</button>'
      + (options.length || model.teams.length ? '<button type="button" data-study-go="conditions">' + sliders + '<span><b>Compare</b><small>'
        + esc(options[0]?.label || 'Team form') + '</small></span>' + right + '</button>' : '') + '</div>';
  }
  function controls(c, event) {
    const t = event.target.closest?.('[data-study-action],[data-study-change],[data-study-go]');
    if (!t || (!!t.dataset.studyChange !== (event.type === 'change'))) return;
    const box = c.box, tab = box.dataset.v3tab;
    if (!current(c) || !box.contains(t) || box.hasAttribute('data-v3wait') || box.dataset.id !== c.id ||
        c.head.__v3Card?.doc !== c.doc || !box.isConnected) return;
    const go = dest => {
      const b = Array.from(box.querySelectorAll(':scope > .v3p-tabs3 [data-v3p-tab]')).find(v=>v.dataset.v3pTab === dest);
      if (b) b.click();
    };
    if (t.dataset.studyGo) return go(t.dataset.studyGo);
    if (!['study','conditions'].includes(tab) || !t.closest('.pgs')) return;
    const key = t.dataset.studyAction || t.dataset.studyChange, value = t.dataset.choice ?? t.value;
    if (t.getAttribute('aria-pressed') === 'true' && ['span','group','outcome','team','set'].includes(key)) return;
    const store = prefsFor(c), prefs = store[tab], model = research(c);
    const metric = model.options.find(m=>m.key === prefs.measure) || model.options[0];
    if (key === 'measure' || key === 'metric') {
      if (!model.options.some(m=>m.key === value)) return;
      store.conditions = {measure:value};
      if (key === 'measure') return go('conditions');
    } else if (key === 'cut' || key === 'step') {
      if (!metric?.values) return;
      const i = key === 'step' ? cutoffIndex(metric,prefs) + Number(value) : Number(value);
      if (!Number.isInteger(i) || i < 0 || i >= metric.values.length) return;
      store.conditions = {...prefs,measure:metric.key,cut:metric.values[i],group:0,outcome:'all',more:false};
    } else if (key === 'games') {
      prefs.group = prefs.fromSample = Number(value);
      prefs.more = false;
      prefs.outcome = 'all';
    } else if (key === 'back') delete prefs.fromSample;
    else if (key === 'span') store.study = {span:Number(value) === model.rows.length ? 'all' : Number(value)};
    else if (key === 'set') prefs.set = value;
    else if (key === 'team') prefs.teamWindow = value;
    else if (key === 'outcome') { prefs.outcome = value; prefs.more = false; }
    else if (key === 'group') { prefs.group = +value; prefs.outcome = 'all'; prefs.more = false; }
    else if (key === 'more') prefs.more = !prefs.more;
    else return;
    const parent = t.closest('.v3p-extra');
    if (!parent || parent.dataset.panel !== tab) return;
    // Update only this tab. Keep the menu, main chart position, and sticky
    // actions intact, including on iPhone when the native picker dismisses.
    const top = box.scrollTop, before = t.getBoundingClientRect().top;
    const html = render(c,model,tab);
    if (parent.__html !== html) {
      const template = document.createElement('template');
      template.innerHTML = html;
      if (parent.firstElementChild && V.player?.updatePanel) {
        V.player.updatePanel(parent.firstElementChild,template.content.firstElementChild);
      } else {
        const expanded = parent.querySelector('.pgs-spread')?.open;
        parent.replaceChildren(template.content);
        if (expanded) parent.querySelector('.pgs-spread')?.setAttribute('open','');
      }
      parent.__html = html;
    }
    if (key === 'games' || key === 'back') {
      // Explicit links move inside this card, never the enclosing page.
      const toLog = key === 'games';
      const anchor = parent.querySelector(toLog ? '.pgs-log' : '.pgs-hero');
      const focus = toLog ? anchor : parent.querySelectorAll('.pgs-open-games')[Number(value)];
      if (anchor) {
        const tabs = box.querySelector(':scope > .v3p-tabs3');
        const top = box.getBoundingClientRect().top;
        const inset = tabs ? tabs.offsetHeight + (parseFloat(getComputedStyle(tabs).top) || 0) : 0;
        box.scrollTop += anchor.getBoundingClientRect().top - top - inset - 12;
        focus?.focus({preventScroll:true});
      }
      return;
    }
    const focus = Array.from(parent.querySelectorAll('[data-study-action],[data-study-change]')).find(b=>
      b.dataset.studyAction === t.dataset.studyAction && b.dataset.studyChange === t.dataset.studyChange && b.dataset.choice === t.dataset.choice);
    const target = focus?.disabled ? parent.querySelector('[data-study-change="cut"]') : focus;
    if (target && target !== document.activeElement) target.focus({preventScroll:true});
    // Opening more rows should show the new games below the current view.
    // Other controls stay at the height the member touched.
    const desired = focus && key !== 'more' ? box.scrollTop + focus.getBoundingClientRect().top - before : top;
    if (Math.abs(box.scrollTop - desired) > .5) box.scrollTop = desired;
  }
  const mounted = new WeakMap();
  V.playerStudy = (c, cur) => {
    if (!c || !sports.has(c.r.sport) || !current(c) || c.r.pair || c.doc.pair_history || c.r.cs2_research_only) return null;
    const model = research(c);
    if (!model.rows.length && (c.rows.length || !num(c.line))) return null;
    const panels = {study:cur === 'study' ? render(c,model,'study') : ' ', studyLabel:model.rows.length?'Trends':'Line guide'};
    if (model.options.length || model.teams.length) {
      panels.conditions = cur === 'conditions' ? render(c,model,'conditions') : ' ';
      panels.conditionsLabel = model.options.length ? 'Compare' : 'Team form';
    }
    const box = c.box;
    if (!mounted.has(box)) {
      const act = e => {
        const study = mounted.get(box);
        if (study) controls(study, e);
      };
      box.addEventListener('click',act);
      box.addEventListener('change',act);
    }
    mounted.set(box,c);
    return {panels, brief:brief(c,model)};
  };
  // Keep the chart and the split preview on the same basis as Trends.
  // The chart can include source-filled zeros. Make that difference explicit.
  V.playerStudy.readout = (c, rows) => {
    if (!sports.has(c.r.sport) || c.r.pair || c.doc?.pair_history) return null;
    if (!active(c) || !rows.length || rows.some(g=>!num(g?.value))) return '';
    const g = sample(c, rows), s = side(c), filled = rows.filter(r=>r.zero_filled).length;
    const record = !g.total || !s ? 'Line ' + c.line + ' · <b>' + esc(g.text) + '</b>' :
      cap(s) + ' ' + c.line + ' · <b>' + (g.total >= 5 ? percent(g.rate) + '</b> (' + g.hits + '/' + g.total + ')' :
        g.hits + '/' + g.total + '</b>') + (g.n.at ? ' · ' + g.n.at + ' at line' : '');
    return '<span class="pgs-past">' + record + '</span>' +
      (filled ? '<span>' + filled + ' unlisted ' + (filled === 1 ? 'result' : 'results') + ' counted as zero</span>' : '');
  };
})();
