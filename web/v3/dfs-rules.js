/* Full-game salary rosters. Only normalized Players List / Salaries formats
   with a verified slot layout and cap belong here. No pick'em equivalents.
   DraftKings: https://www.draftkings.com/help/rules (sport > Classic or
   Showdown Captain Mode). FanDuel: https://www.fanduel.com/rules and
   https://www.fanduel.com/research/fanduel-launches-new-single-game-daily-fantasy-format
   https://www.fanduel.com/research/fantasy-football-strategy
   https://www.fanduel.com/research/fanduel-single-game-daily-fantasy-basketball-helper-pacers-at-lakers-12-9-23
   The last article confirms the basketball cap and Classic roster size.
   The newer six-slot MVP announcement supersedes its old single-game slots. */
(function (root) {
  'use strict';

  const slot = (name, positions = name) => ({name, positions: positions.split('/')});
  const many = (n, name, positions) => Array.from({length: n}, () => slot(name, positions));
  const full = {
    nba: 'PG/SG/SF/PF/C', nfl: 'QB/RB/WR/TE/K/DST', nhl: 'C/W/LW/RW/D/G',
    cbb: 'G/F', cfb: 'QB/RB/WR/K'
  };

  function classic(sport, fd) {
    switch (sport) {
      case 'nba':
        return fd ? [...many(2, 'PG'), ...many(2, 'SG'), ...many(2, 'SF'), ...many(2, 'PF'), slot('C')]
          : [slot('PG'), slot('SG'), slot('SF'), slot('PF'), slot('C'), slot('G', 'PG/SG'),
            slot('F', 'SF/PF'), slot('UTIL', full.nba)];
      case 'nfl':
        return [slot('QB'), ...many(2, 'RB'), ...many(3, 'WR'), slot('TE'), slot('FLEX', 'RB/WR/TE'), slot('DST')];
      case 'cfb':
        return [slot('QB'), ...many(2, 'RB'), ...many(3, 'WR'), slot('FLEX', 'RB/WR'), slot('SFLX', 'QB/RB/WR')];
      case 'cbb':
        return [...many(3, 'G'), ...many(3, 'F'), ...many(2, 'UTIL', full.cbb)];
      case 'nhl':
        return [...many(2, 'C'), ...many(3, 'W', 'W/LW/RW'), ...many(2, 'D'), slot('G'), slot('UTIL', 'C/W/LW/RW/D')];
    }
  }

  function forSlate(slate) {
    const {site, sport, format, games} = slate || {};
    const fd = site === 'fanduel', single = format === 'showdown';
    if ((!fd && site !== 'draftkings') || (!single && format !== 'classic') ||
        typeof sport !== 'string' || !Object.prototype.hasOwnProperty.call(full, sport) ||
        (fd && sport !== 'nba' && sport !== 'nfl')) return null;
    const cap = fd ? 60000 : 50000;
    if (slate.cap !== undefined && slate.cap !== cap) return null;
    if (games !== undefined && (!Array.isArray(games) || (single ? games.length !== 1 : games.length < 2))) return null;
    if (single) {
      const special = {...slot(fd ? 'MVP' : 'CPT', full[sport]), cost: 1.5, multiplier: 1.5};
      const flex = fd || sport === 'nfl' || sport === 'nhl' ? 'FLEX' : 'UTIL';
      return {cap, slots: [special, ...many(5, flex, full[sport])], minTeams: 2};
    }
    const slots = classic(sport, fd);
    if (fd) return {cap, slots, minTeams: 3, maxTeam: 4};
    if (sport === 'nhl') return {cap, slots, minSkaterTeams: 3};
    return {cap, slots, minGames: 2};
  }

  if (typeof module === 'object' && module.exports) module.exports = {forSlate};
  else root.PGDfsRules = {forSlate};
})(typeof window === 'undefined' ? null : window);
