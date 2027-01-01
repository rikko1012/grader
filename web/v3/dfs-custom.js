/* Local practice constraints for a normalized FanDuel Players List.
   A salary list identifies players, not the cap or roster composition.
   Contest dates, player availability and projection freshness stay with
   the desk. The same worker enforces salary, team counts and unique IDs. */
(function (root) {
  'use strict';

  const common = typeof module === 'object' && module.exports;
  const rules = common ? require('./dfs-rules.js') : root.PGDfsRules;
  const specs = {
    cbb: {roles: ['G', 'F', 'C'], example: 'G/F'},
    cfb: {roles: ['QB', 'RB', 'WR'], example: 'RB/WR',
      note: 'WR includes tight ends in this import. Separate TE slots are unsupported.'},
    nhl: {roles: ['C', 'W', 'LW', 'RW', 'D', 'G'], example: 'C/W',
      note: 'W includes LW and RW. Give goalies a separate G slot.'}
  };
  const own = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key);

  function allowed(slate) {
    if (slate?.site !== 'fanduel' || slate.format !== 'classic' ||
        typeof slate.sport !== 'string' || !own(specs, slate.sport) ||
        (slate.period != null && slate.period !== 'full_game') ||
        !Array.isArray(slate.games) || slate.games.length < 2 || slate.games.length > 64 ||
        !rules || rules.forSlate(slate)) return false;
    const teams = new Set();
    for (const g of slate.games) {
      if (!g || !g.home || !g.away || g.id !== g.away + '@' + g.home) return false;
      for (const team of [g.away, g.home]) {
        if (typeof team !== 'string' || !team.trim() || teams.has(team)) return false;
        teams.add(team);
      }
    }
    return true;
  }

  function read(inputs, key) {
    const values = typeof inputs?.getAll === 'function' ? inputs.getAll(key) :
      inputs && own(inputs, key) ? [inputs[key]] : [];
    if (!values.length) return '';
    const [value] = values;
    if (values.length !== 1 || (typeof value !== 'string' && !Number.isSafeInteger(value))) {
      throw Error('Enter one value per practice field.');
    }
    return String(value).trim();
  }

  // Keep the literal order and multiplicity of an imported entry header.
  // Players List normalization drops flex markers, so require the catalog
  // to prove that a position union selects exactly the same player IDs.
  function templateSlots(slate, headers, catalog) {
    const fail = () => {throw Error('These roster slots do not match the salary list. Enter practice rules manually.');};
    if (!allowed(slate) || !Array.isArray(headers) || !Array.isArray(catalog) ||
        headers.length < 3 || headers.length > 10 || catalog.length < headers.length) fail();
    const sport = slate.sport, roles = specs[sport].roles;
    const flex = sport === 'cfb' ? 'SUPERFLEX' : 'UTIL';
    const normalize = raw => {
      if (typeof raw !== 'string' || !/^[a-zA-Z]+$/.test(raw.trim())) fail();
      const label = raw.trim().toUpperCase();
      if (sport === 'cfb' && ['SFLX','SFLEX'].includes(label)) return flex;
      return label;
    };
    const expand = label => sport === 'nhl' && label === 'W' ? ['W','LW','RW'] : [label];
    function split(raw, roster) {
      if (typeof raw !== 'string') fail();
      const labels = raw.split('/').map(normalize).map(x => sport === 'cfb' && x === 'TE' ? 'WR' : x);
      if (labels.some(x => !roles.includes(x) && !(roster && x === flex))) fail();
      return [...new Set(labels)];
    }
    const pool = catalog.map(({position, roster, positions}) => {
      const eligible = split(roster, true), base = split(position, false);
      const valid = base.filter(x => eligible.flatMap(expand).includes(x));
      if (!valid.length || !Array.isArray(positions) || valid.length !== positions.length ||
          valid.some((x,i) => x !== positions[i]) ||
          eligible.some(x => x !== flex && !expand(x).some(p => base.includes(p))) ||
          (sport === 'nhl' && base.includes('G') && (base.length > 1 || eligible.includes(flex)))) fail();
      return {positions:valid, flexible:eligible.includes(flex)};
    });
    const uses = (row, label) => expand(label).some(p => row.positions.includes(p));
    const count = new Map();
    return headers.map(raw => {
      const key = normalize(raw);
      if (key !== flex && !roles.includes(key)) fail();
      let slot = [key];
      if (key === flex) {
        slot = roles.filter(p => pool.some(r => r.flexible && uses(r,p)) &&
          !pool.some(r => !r.flexible && uses(r,p)));
        if (sport === 'nhl' && slot.includes('W')) slot = slot.filter(p => !['LW','RW'].includes(p));
        if (!slot.length || pool.some(row => row.flexible !== slot.some(p => uses(row,p)))) fail();
      }
      const token = slot.join('/');
      count.set(token, (count.get(token) || 0) + 1);
      if (pool.filter(row => slot.some(p => uses(row,p))).length < count.get(token)) fail();
      return token;
    }).join(' ');
  }

  function forSlate(slate, inputs, prefill) {
    if (!allowed(slate)) throw Error('Choose a multi-game FanDuel CBB, CFB or NHL salary list for practice.');
    const spec = specs[slate.sport], amount = read(inputs, 'cap'), raw = read(inputs, 'slots');
    if (!/^\$?(?:[1-9]\d{2,5}|[1-9]\d{0,2},\d{3})$/.test(amount)) {
      throw Error('Enter the whole-dollar salary cap from your contest.');
    }
    const cap = Number(amount.replace(/[$,]/g, ''));
    if (cap > 120000 || (slate.cap != null && slate.cap !== cap)) {
      throw Error('Check the contest cap. Practice supports up to $120,000.');
    }
    if (!raw || raw.length > 180 || !/^[A-Za-z/,\s]+$/.test(raw) ||
        raw.split(',').some(x => !x.trim())) {
      throw Error('Enter each slot in order. Separate slots with spaces or commas.');
    }
    const tokens = raw.toUpperCase().split(/\s*,\s*|\s+/);
    if (tokens.length < 3 || tokens.length > 10) throw Error('Practice supports 3 to 10 roster slots.');
    if (cap < 100 * tokens.length) throw Error('The cap cannot cover even the minimum player salaries.');
    const slots = tokens.map((token, index) => {
      const labels = token.split('/');
      if (slate.sport === 'cfb' && labels.includes('TE')) throw Error(spec.note);
      if (!labels.every(role => spec.roles.includes(role))) {
        throw Error('Check slot ' + (index + 1) + '. Use ' + spec.roles.join(', ') +
          '. For a flexible slot, list the eligible positions, like ' + spec.example + '.');
      }
      if (new Set(labels).size !== labels.length) throw Error('List each position just once within a slot.');
      if (slate.sport === 'nhl' && labels.includes('G') && labels.length > 1) {
        throw Error('Keep goalies in a separate G slot.');
      }
      const positions = slate.sport === 'nhl' && labels.includes('W') ?
        [...new Set([...labels, 'LW', 'RW'])] : labels;
      return {name: token.length > 5 ? 'Flex' + (index + 1) : token, positions};
    });
    const min = read(inputs, 'minTeams'), max = read(inputs, 'maxTeam');
    if (prefill && (!min || !max || raw !== prefill.slots)) {
      throw Error('Confirm the roster and both team limits for this contest.');
    }
    const teams = slate.games.length * 2, upper = Math.min(slots.length, teams);
    if (min && (!/^(?:[3-9]|10)$/.test(min) || Number(min) > upper)) {
      throw Error('Choose a minimum of 3 to ' + upper + ' different teams.');
    }
    if (max && !/^[1-4]$/.test(max)) throw Error('Use 1 to 4 players per team.');
    const minTeams = Number(min || 3), maxTeam = Number(max || 4);
    if (maxTeam * teams < slots.length) throw Error('Too few teams to fill those slots at this limit.');
    return {custom: true, cap, slots, minTeams, maxTeam};
  }

  function form(slate, prefill) {
    if (!allowed(slate)) return '';
    const spec = specs[slate.sport];
    const slots = prefill?.slots;
    if (prefill && (typeof slots !== 'string' || slots.length > 180 ||
        !/^[A-Z/]+(?: [A-Z/]+){2,9}$/.test(slots))) return '';
    const required = prefill ? ' required' : '';
    // Only static, allowlisted strings are interpolated. Never echo CSV or user input.
    return '<form class="pgd-custom" aria-label="Custom practice roster" autocomplete="off">' +
      '<h3>Custom practice roster</h3>' +
      '<p class="pgd-note">Use the salary cap and slots from your full-game contest. ' +
      'These practice rules are unverified by FanDuel.</p>' +
      '<div class="pgd-custom-fields">' +
      '<label class="pgd-field"><span>Salary cap ($)</span>' +
      '<input class="pgd-input" name="cap" type="text" inputmode="numeric" maxlength="8" required></label>' +
      '<label class="pgd-field pgd-custom-slots"><span>Roster slots in order</span>' +
      '<input class="pgd-input" name="slots" type="text" autocapitalize="characters" spellcheck="false" ' +
      'maxlength="180" required aria-describedby="pgd-custom-roles"' +
      (prefill ? ' readonly value="' + slots + '"' : '') + '></label>' +
      '<label class="pgd-field"><span>Minimum teams</span>' +
      '<input class="pgd-input" name="minTeams" type="number" min="3" max="' + Math.min(10, slate.games.length * 2) +
      '" step="1" inputmode="numeric" aria-describedby="pgd-custom-teams"' + required + '></label>' +
      '<label class="pgd-field"><span>Max per team</span>' +
      '<input class="pgd-input" name="maxTeam" type="number" min="1" max="4" step="1" ' +
      'inputmode="numeric" aria-describedby="pgd-custom-teams"' + required + '></label></div>' +
      (prefill ? '<p class="pgd-note" id="pgd-custom-roles">Roster from CSV Edit · ' + slots + '</p>' :
      '<p class="pgd-note" id="pgd-custom-roles">Use ' + spec.roles.join(', ') +
      '. Separate 3 to 10 slots with spaces. A slash combines positions in one slot, like ' +
      spec.example + '.' + (spec.note ? ' ' + spec.note : '') + '</p>') +
      '<p class="pgd-note" id="pgd-custom-teams">Practice requires at least 3 teams and up to 4 players per team. ' +
      (prefill ? 'Enter both limits from your contest.' : 'Fill in team limits only for stricter rules.') + '</p>' +
      '<button type="submit" class="pgd-btn pgd-primary">' +
      (prefill ? 'Confirm contest rules for practice' : 'Apply practice rules') + '</button></form>';
  }

  const api = Object.freeze({allowed, templateSlots, forSlate, form});
  if (common) module.exports = api;
  else root.PGDfsCustom = api;
})(typeof window === 'undefined' ? null : window);
