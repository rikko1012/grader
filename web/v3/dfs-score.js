/* Full-game salary contest scoring only. See www.fanduel.com/rules (including
   the separate college tables) and www.draftkings.com/help/rules for each sport.
   This computes base points. The lineup solver owns the captain multiplier.
   A prop line, a different app's fantasy total and missing data are never means. */
(function (root) {
  'use strict';
  const finite = Number.isFinite;
  const round = n => Math.round(n * 10000) / 10000;
  const probability = n => finite(n) && n >= 0 && n <= 1;
  const empty = message => ({points: null, type: 'none', parts: [], missing: [message]});

  // For an integer-valued stat only, exact P(X >= cutoff). The feed's Over
  // is unconditional and whole numbers may carry separate mass on the line.
  function atLeast(item, cutoff) {
    if (!item || !probability(item.over)) return null;
    if (item.push != null && (!probability(item.push) || item.over + item.push > 1.000001)) return null;
    if (item.line === cutoff && probability(item.push)) return Math.min(1, item.over + item.push);
    if (item.line === cutoff - 1 || (item.line === cutoff - 0.5 && !item.push)) return item.over;
    return null;
  }

  // Keep an actual quote for the breakdown. Never interpolate, select the
  // highest probability or use a conflicting threshold from the same forecast.
  function bonusLine(main, cutoff) {
    if (!Array.isArray(main.bonusLines) || !probability(main.over) || !probability(main.push)) return null;
    let result = null;
    for (const line of main.bonusLines) {
      const p = atLeast(line, cutoff);
      if (p === null) continue;
      if ((cutoff > main.line ? p > main.over + .0002 : p + .0002 < main.over + main.push) ||
          (result && Math.abs(result.p - p) > .0002)) return null;
      if (!result) result = {line, p};
    }
    return result;
  }

  function score(sport, site, player, stats) {
    const dk = site === 'draftkings';
    if ((!dk && site !== 'fanduel') || !['nba', 'cbb', 'nfl', 'cfb', 'nhl'].includes(sport)
        || !player || (player.site && player.site !== site) || (player.sport && player.sport !== sport)) {
      return empty('No matching contest rules');
    }
    if (player.out) return empty('Unavailable for this slate');
    const pos = Array.isArray(player.positions) ? player.positions : [];
    const goalie = sport === 'nhl' && pos.includes('G');
    if (goalie && (player.unavailable || player.inactive || player.withdrawn || player.locked ||
        player.available === false || player.prior_only || /^(?:O|OUT|INACTIVE|IR|DNP|SCRATCHED)$/i.test(player.status || '')))
      return empty('Unavailable for this slate');
    const parts = [], missing = [];
    let lower = 0, upper = 0, bounded = true, core = false, partial = false, paired = 0;

    function read(key) {
      if (!stats || !Object.prototype.hasOwnProperty.call(stats, key)) return null;
      const v = stats[key];
      if (goalie && (v?.prior_only || v?.inactive || v?.withdrawn || v?.stale || v?.unsupported)) return null;
      return v && typeof v === 'object' && (!v.period || v.period === 'full_game') ? v : null;
    }
    function has(key) {
      const v = read(key);
      return !!(v && finite(v.mean) && Math.abs(v.mean) <= 10000 &&
          (v.mean >= 0 || ['pass_yds', 'rec_yds', 'rush_yds', 'rush_rec_yds', 'points_allowed_score'].includes(key)));
    }
    function part(key, label, weight, v, mean, event) {
      const line = finite(v.line) ? v.line : null;
      const source = typeof v.source === 'string' && v.source ? v.source : 'Board';
      const item = {stat: key, label, mean, line, weight, points: round(mean * weight), source};
      if (event) item.probability = true;
      parts.push(item);
      if (!event && finite(v.lo) && finite(v.hi) && v.lo <= mean && v.hi >= mean
          && v.lo >= -10000 && v.hi <= 10000) {
        lower += Math.min(v.lo * weight, v.hi * weight);
        upper += Math.max(v.lo * weight, v.hi * weight);
      } else bounded = false;
    }
    function add(key, label, weight, optional) {
      if (!has(key)) {
        if (!optional) missing.push(label);
        return false;
      }
      const v = read(key);
      part(key, label, weight, v, v.mean);
      return true;
    }
    // A named binary event's mean is already a probability. A raw stat's mean
    // alone cannot price a threshold, even when the mean is above it.
    function event(key, label, weight, count, cutoff) {
      const binary = read(key), raw = count && read(count);
      let v = binary, p = atLeast(binary, 1);
      if (p === null && v && probability(v.mean)) p = v.mean;
      if (p === null && raw) {
        p = atLeast(raw, cutoff);
        v = raw;
        if (p === null && !binary) {
          const other = bonusLine(raw, cutoff);
          if (other) { p = other.p; v = other.line; }
        }
      }
      if (p === null) {
        missing.push(label);
        return false;
      }
      part(key, label, weight, v, p, true);
      return true;
    }
    // A combined market can replace the equally weighted components only.
    // Never add a combination on top of either leg.
    function pair(first, firstLabel, second, secondLabel, combo, comboLabel, weight, optional) {
      if (has(combo) && !(has(first) && has(second))) {
        add(combo, comboLabel, weight);
        // One equivalent projection can cover two required scoring terms.
        if (!optional) paired++;
        return true;
      }
      const one = add(first, firstLabel, weight, optional && optional !== first);
      const two = add(second, secondLabel, weight, optional && optional !== second);
      return one || two;
    }

    if (sport === 'nba' || sport === 'cbb') {
      const p = add('points', 'Points', 1);
      const r = add('rebounds', 'Rebounds', dk ? 1.25 : 1.2);
      const a = add('assists', 'Assists', 1.5);
      pair('steals', 'Steals', 'blocks', 'Blocks', 'stocks', 'Steals + blocks', dk || sport === 'cbb' ? 2 : 3);
      add('turnovers', 'Turnovers', dk ? -0.5 : -1);
      if (dk) {
        add('threes', 'Made threes', 0.5);
        event('double_double', 'Double-double', 1.5);
        event('triple_double', 'Triple-double', 3);
      }
      core = p && r && a && has('turnovers') &&
        (has('stocks') || (has('steals') && has('blocks')));
      partial = p && (r || a);
    } else if (sport === 'nhl') {
      if (goalie) {
        // Both NHL feeds normalize Goals Against to goals_allowed. Preserve
        // legacy full-game inputs, but never add or average two estimates.
        const allowed = read('goals_allowed'), legacy = read('goals_against');
        if (allowed && legacy && allowed.mean !== legacy.mean) return empty('Conflicting goals allowed projections');
        const saves = add('saves', 'Saves', dk ? 0.7 : 0.8);
        const against = add(allowed ? 'goals_allowed' : 'goals_against', 'Goals allowed', dk ? -3.5 : -4);
        const win = event('win', 'Win', dk ? 6 : 12);
        event('shutout', 'Shutout', dk ? 4 : 8);
        if (dk) {
          event('overtime_loss', 'Overtime loss', 2);
          event('saves_35_plus', '35+ saves', 3, 'saves', 35);
        }
        core = saves && against && win;
        partial = saves && against;
      } else {
        const goals = add('goals', 'Goals', dk ? 8.5 : 12);
        const assists = add('assists', 'Assists', dk ? 5 : 8);
        const shots = add('shots_on_goal', 'Shots on goal', dk ? 1.5 : 1.6);
        add('blocked_shots', 'Blocked shots', dk ? 1.3 : 1.6);
        add('short_handed_points', 'Shorthanded points', 2);
        if (dk) {
          add('shootout_goals', 'Shootout goals', 1.5);
          event('hat_trick', 'Hat trick', 3, 'goals', 3);
          event('shots_on_goal_5_plus', '5+ shots', 3, 'shots_on_goal', 5);
          event('blocked_shots_3_plus', '3+ blocks', 3, 'blocked_shots', 3);
          event('points_3_plus', '3+ points', 3, 'points', 3);
        } else add('power_play_points', 'Power play points', 0.5);
        core = goals && assists && shots;
        partial = goals && (assists || shots);
      }
    } else if (pos.includes('K')) {
      // Kicking points already include field goals at three and extra points.
      if (has('kicking_points')) {
        add('kicking_points', 'Kicking points', 1);
        paired++;
      }
      else {
        add('field_goals', 'Field goals', 3);
        add('extra_points', 'Extra points', 1);
      }
      const mid = add('field_goals_40_49', 'Field goals from 40 to 49 yards', 1);
      const long = add('field_goals_50_plus', 'Field goals from 50+ yards', 2);
      partial = has('kicking_points') || (has('field_goals') && has('extra_points'));
      core = partial && mid && long;
    } else if (sport === 'nfl' && pos.includes('DST')) {
      // A team score's mean is not an expected points-allowed tier. Only
      // accept an explicit fantasy contribution for that nonlinear term.
      const pa = add('points_allowed_score', 'Points allowed tiers', 1);
      const sacks = add('sacks', 'Sacks', 1);
      const ints = add('defensive_ints', 'Interceptions', 2);
      add('fumble_recoveries', 'Fumble recoveries', 2);
      add('defensive_td', 'Defense and return touchdowns', 6);
      add('safeties', 'Safeties', 2);
      add(dk ? 'blocked_kicks' : 'blocked_punts', dk ? 'Blocked kicks' : 'Blocked punts', 2);
      add('conversion_returns', 'Conversion returns', 2);
      core = pa && sacks && ints && has('fumble_recoveries');
      partial = pa && sacks && ints;
    } else {
      const qb = pos.includes('QB'), rb = pos.includes('RB');
      const receiver = pos.includes('WR') || pos.includes('TE');
      const bonuses = dk || sport === 'nfl';
      if (qb || has('pass_yds') || has('pass_td')) {
        add('pass_yds', 'Passing yards', 0.04);
        add('pass_td', 'Passing touchdowns', 4);
        add('pass_int', 'Interceptions thrown', -1);
        if (bonuses) event('pass_yds_300_plus', '300+ passing yards', 3, 'pass_yds', 300);
      }
      pair('rush_yds', 'Rushing yards', 'rec_yds', 'Receiving yards',
           'rush_rec_yds', 'Rush + receiving yards', 0.1, rb ? null : qb ? 'rush_yds' : 'rec_yds');
      const catches = add('rec', 'Receptions', dk ? 1 : 0.5, qb);
      const td = pair('rush_td', 'Rushing touchdowns', 'rec_td', 'Receiving touchdowns',
                      'rush_rec_td', 'Rush + receiving touchdowns', 6, rb ? null : receiver ? 'rec_td' : 'rush_td');
      add('fumbles_lost', 'Fumbles lost', dk ? -1 : -2);
      if (bonuses) {
        if (!receiver || has('rush_yds')) event('rush_yds_100_plus', '100+ rushing yards', 3, 'rush_yds', 100);
        if (!qb || has('rec_yds')) event('rec_yds_100_plus', '100+ receiving yards', 3, 'rec_yds', 100);
      }
      add('two_point_conversions', 'Two-point conversions', 2);
      add('return_td', 'Return touchdowns', 6);
      add('offensive_fumble_td', 'Fumble recovery touchdowns', 6);
      if (qb) {
        const rushing = has('rush_yds') || has('rush_rec_yds');
        core = has('pass_yds') && has('pass_td') && has('pass_int') && rushing &&
          (has('rush_td') || has('rush_rec_td'));
        partial = has('pass_yds') && (has('pass_td') || rushing);
      } else if (rb || receiver) {
        const yards = has('rush_rec_yds') || has(rb ? 'rush_yds' : 'rec_yds');
        const roleScores = has('rush_rec_td') || has(rb ? 'rush_td' : 'rec_td');
        core = yards && roleScores && catches && (!rb ||
          ((has('rec_yds') || has('rush_rec_yds')) && (has('rec_td') || has('rush_rec_td'))));
        partial = yards && (td || catches || (rb && has('rec_yds')));
      }
    }

    // Coverage is based on role-specific scoring terms, not available rows.
    // An average is an alternative, never an extra term in the projected score.
    const count = parts.length + paired;
    const coverage = {count, total: count + missing.length, core, complete: core && !missing.length};
    const average = finite(player.average) && player.average >= -100 && player.average <= 300
      ? round(player.average) : null;
    if (!core && !partial) {
      if (average !== null) {
        const source = dk ? 'DraftKings' : 'FanDuel';
        const points = average;
        return {points, type: 'average', parts: [{stat: 'average', label: 'Fantasy points per game',
          mean: player.average, line: null, weight: 1, points, source}], missing, coverage, average};
      }
      return {points: null, type: 'none', parts, missing, coverage};
    }
    const points = round(parts.reduce((sum, p) => sum + p.points, 0));
    const result = {points, type: core ? 'projection' : 'partial', parts, missing, coverage};
    if (!core && average !== null) result.average = average;
    // Bounds describe the displayed components moving together. Adding
    // independent percentiles would not create a player confidence interval.
    if (bounded) {
      result.low = round(lower);
      result.high = round(upper);
      result.rangeKind = 'components';
    }
    return result;
  }

  const api = Object.freeze({score});
  root.PGDfsScore = api;
  if (typeof module === 'object' && module.exports) module.exports = api;
})(globalThis);
