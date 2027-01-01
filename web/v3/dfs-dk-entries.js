/* Local DraftKings Edit Entries file only. No new rows or contest submission.
   KB0010800: use that slate's IDs. The entries file carries its own salary
   table in the Instructions column, alongside (not below) the entry rows.
   https://support.draftkings.com/dk/en-us/how-do-i-upload-or-edit-multiple-lineups-at-once?id=kb_article_view&sysparm_article=KB0010800 */
(function (root) {
  'use strict';
  const CSV = root.PGDfsCSV || (typeof require === 'function' && require('./dfs-csv.js'));
  const Rules = root.PGDfsRules || (typeof require === 'function' && require('./dfs-rules.js'));
  const meta = ['Entry ID','Contest Name','Contest ID','Entry Fee'];
  const pool = ['Position','Name + ID','Name','ID','Roster Position','Salary','Game Info','TeamAbbrev','AvgPointsPerGame'];
  const badFile = () => {throw Error('Choose the original DraftKings Edit Entries CSV with its player list and reserved entry IDs.');};
  const mismatch = () => {throw Error('This file does not match the current DraftKings slate. Download both files for the same slate.');};
  const closed = () => {throw Error('Check the game times. Only upcoming DraftKings slates can be filled.');};
  const invalid = () => {throw Error('Check the player slots, availability and salary. Rebuild the lineup before exporting.');};
  const wrongEntry = () => {throw Error('Select each entry once from this DraftKings file.');};
  const digits = x => typeof x === 'string' && /^[1-9]\d{0,19}$/.test(x);
  const playerId = x => digits(x) && x.length <= 12;
  const compact = s => s.trim().replace(/ +/g,' ');
  const slot = s => s.replaceAll('D/ST','DST').replace(/SUPER FLEX|SUPERFLEX|S-FLEX/g,'SFLX');
  const exactSet = (a,b) => a.length === b.length && new Set(a).size === a.length && b.every(x => a.includes(x));
  const eastern = new Intl.DateTimeFormat('en-US', {timeZone:'America/New_York',
    year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  function wall(t) {
    const val = {};
    for (const x of eastern.formatToParts(t)) val[x.type] = +x.value;
    return Date.UTC(val.year,val.month-1,val.day,val.hour,val.minute);
  }
  function event(g,t) {
    const stamp = wall(t), zone = t-stamp === 4*3600000 ? 'EDT' : 'EST';
    // A generic ET timestamp in the repeated hour is not enough to prove lock.
    const fold = wall(t-3600000) === stamp || wall(t+3600000) === stamp;
    return info => {
      const m = /^([A-Z0-9&.-]+)\s*@\s*([A-Z0-9&.-]+)\s+(\d{1,2})\/(\d{1,2})\/(\d{4})\s+(\d{1,2}):(\d{2})\s*(AM|PM)\s+(ET|EDT|EST)$/.exec(info);
      if (!m || m[1] !== g.away || m[2] !== g.home || +m[6]<1 || +m[6]>12 || +m[7]>59 ||
          (m[9] === 'ET' ? fold : m[9] !== zone)) return false;
      const date = new Date(stamp);
      return +m[5] === date.getUTCFullYear() && +m[3] === date.getUTCMonth()+1 && +m[4] === date.getUTCDate() &&
        +m[6] % 12 + (m[8] === 'PM' ? 12 : 0) === date.getUTCHours() && +m[7] === date.getUTCMinutes();
    };
  }

  // Rebuild this proof on export as well as on preview. No identity inferred
  // from a contest title, an athlete's name alone, or earlier preview state.
  function verify({slate:s,rules,players,starts,now}) {
    const canonical = Rules.forSlate(s);
    if (!canonical || s.site !== 'draftkings' || !/^csv-[a-f0-9]{24}$/.test(s.id) ||
        !Array.isArray(s.games) || s.games.length > 64 || !Array.isArray(players) ||
        players.length < canonical.slots.length || players.length > 4096 ||
        JSON.stringify(rules) !== JSON.stringify(canonical)) mismatch();
    if (!Number.isFinite(now) || !(starts instanceof Map) || starts.size !== s.games.length) closed();
    const ids = new Map(), games = new Map(), teams = new Set(), names = new Set();
    const gameIds = new Set(), single = s.format === 'showdown';
    let first = Infinity;
    for (const g of s.games) {
      const t = Date.parse(g?.start);
      if (!(t > now) || t % 60000 || starts.get(g.id) !== t || games.has(g.id) ||
          g.id !== g.away+'_'+g.home+'_'+new Date(t).toISOString().slice(0,10) ||
          g.locked || g.started || g.cancelled || g.canceled || g.postponed ||
          (g.lock_utc != null && !(Date.parse(g.lock_utc) > now))) closed();
      for (const team of [g.away,g.home]) {
        if (!/^[A-Z0-9][A-Z0-9&.-]{0,11}$/.test(team) || teams.has(team)) mismatch();
        teams.add(team);
      }
      games.set(g.id, {g,check:event(g,t)});
      first = Math.min(first,t);
    }
    if (s.locked || Date.parse(s.start) !== first || (s.lock_utc != null && !(Date.parse(s.lock_utc) > now))) closed();
    for (const p of players) {
      const game = games.get(p?.game), g = game?.g;
      if (!g || !playerId(p.id) || p.id !== p.draft_id || typeof p.name !== 'string' || !p.name ||
          ![g.away,g.home].includes(p.team) || p.opponent !== (p.team === g.away ? g.home : g.away) ||
          !Number.isInteger(p.salary) || p.salary < 1 || p.salary > rules.cap ||
          !Array.isArray(p.positions) || !p.positions.length || new Set(p.positions).size !== p.positions.length ||
          !p.positions.every(pos => rules.slots.some(x => x.positions.includes(pos)))) mismatch();
      const key = p.team+'|'+p.name.normalize('NFC').toLowerCase();
      if (names.has(key) || ids.has(p.id)) mismatch();
      names.add(key);
      gameIds.add(g.id);
      const allowed = single ? [rules.slots[1].name] :
        [...new Set(rules.slots.filter(x => p.positions.some(pos => x.positions.includes(pos))).map(x => x.name))];
      ids.set(p.id, {p,game,allowed,cost:p.salary});
      if (single) {
        if (!playerId(p.captain_id) || ids.has(p.captain_id) || !Number.isInteger(p.captain_salary) ||
            p.captain_salary !== 1.5*p.salary || p.captain_salary > rules.cap) mismatch();
        ids.set(p.captain_id, {p,game,allowed:['CPT'],cost:p.captain_salary});
      } else if (p.captain_id != null || p.captain_salary != null) mismatch();
    }
    if (gameIds.size !== games.size) mismatch();
    return ids;
  }

  function matchPlayer(cells,ids,seen,sport) {
    if (cells.length !== pool.length || cells.some(s => s.length>160 || /[\t\r\n]/.test(s))) badFile();
    const [pos,full,name,id,roster,cost,info,team,avg] = cells.map(s => s.trim());
    const item = ids.get(id);
    if (!item || seen.has(id)) mismatch();
    const {p,game,allowed} = item;
    const slots = slot(roster).split('/').map(x => sport === 'nhl' && /^(LW|RW)$/.test(x) ? 'W' : x);
    if (compact(full) !== p.name+' ('+id+')' || compact(name) !== p.name || team !== p.team ||
        cost !== String(item.cost) || !exactSet(slot(pos).split('/'),p.positions) ||
        !exactSet(slots,allowed) || !game.check(info) ||
        (avg && avg !== 'N/A' && !/^-?\d{1,3}(?:\.\d{1,6})?$/.test(avg))) mismatch();
    seen.add(id);
  }

  // Existing rows may contain IDs or the provider's Name + ID form. Stored
  // lineups can include an injured player. New assignments never may.
  function roster(cells,ids,rules,existing,now) {
    if (!Array.isArray(cells) || cells.length !== rules.slots.length) invalid();
    const used = new Set(), teams = new Set(), games = new Set(), skaters = new Set(), selected = [];
    let salary = 0;
    for (const [i,cell] of cells.entries()) {
      if (typeof cell !== 'string') invalid();
      const id = existing && !digits(cell) ? /\(([1-9]\d{0,11})\)$/.exec(compact(cell))?.[1] : cell;
      const p = ids.get(id)?.p;
      if (!p || used.has(p.id) || (!existing && id !== p.id)) invalid();
      const target = rules.slots[i].name === 'CPT' ? p.captain_id : p.id;
      const item = ids.get(target);
      if (!item || !item.allowed.includes(rules.slots[i].name)) invalid();
      if (existing) {
        if (id !== target || (cell !== id && compact(cell) !== p.name+' ('+id+')')) mismatch();
      } else if (p.out || p.locked || p.unavailable || (p.lock_utc != null && !(Date.parse(p.lock_utc)>now)) ||
                 /^(o|out|injured reserve|ir|inactive|doubtful|suspended|susp|na|il|d|pup)$/i.test(p.status || '')) invalid();
      used.add(p.id);
      teams.add(p.team);
      games.add(p.game);
      if (!p.positions.includes('G')) skaters.add(p.team);
      salary += item.cost;
      selected.push(target);
    }
    if (salary > rules.cap || teams.size < (rules.minTeams || 1) || games.size < (rules.minGames || 1) ||
        skaters.size < (rules.minSkaterTeams || 0)) invalid();
    return {selected,salary};
  }

  function separate(rows,rules,contestId) {
    const header = rows[0], end = meta.length + rules.slots.length;
    const offset = end+1;
    if (!header || !meta.every((v,i) => header[i] === v) || header[end] !== '' ||
        header[offset] !== 'Instructions' || header.slice(offset+1).some(Boolean) ||
        !rules.slots.every((s,i) => slot(header[meta.length+i]) === s.name)) badFile();
    const entries = new Map(), contests = new Map(), salaries = [];
    let grid = false;
    for (let i=1; i<rows.length; i++) {
      const row = rows[i], side = row.slice(offset);
      if (row[end]) badFile();
      if (side.some(Boolean)) {
        if (!grid && pool.every((v,j) => side[j] === v) && !side.slice(pool.length).some(Boolean)) grid = true;
        else if (grid) {
          if (salaries.length >= 4096 || side.length !== pool.length ||
              side.some(s => s.length>160 || /[\t\r\n]/.test(s))) badFile();
          salaries.push(side);
        }
        else if (side.slice(1).some(Boolean) || i>32) badFile();
      }
      if (!row.slice(0,end).some(Boolean)) continue;
      const [id,name,contest,fee] = row, cells = row.slice(meta.length,end);
      if (!digits(id) || !digits(contest) || !name || name.length>256 || /[\t\r\n]/.test(name) ||
          !/^(?:free|\$?(?:0|[1-9]\d{0,7}|[1-9]\d{0,2}(?:,\d{3}){1,2})(?:\.\d{1,2})?)$/i.test(fee) ||
          entries.has(id) || cells.length !== rules.slots.length || entries.size>=500) badFile();
      const other = contests.get(contest);
      if ((contestId != null && String(contestId) !== contest) ||
          (other && (other.name !== name || other.fee !== fee))) mismatch();
      const occupied = cells.some(Boolean);
      const entry = {id,contest,name,fee,occupied};
      contests.set(contest,entry);
      entries.set(id,{entry,row});
    }
    if (!entries.size || !salaries.length) badFile();
    return {entries,salaries};
  }

  function read(options) {
    const ids = verify(options), {rules,slate,now} = options;
    const rows = CSV.parse(options.text), seen = new Set();
    const {entries,salaries} = separate(rows,rules,slate.contest);
    for (const side of salaries) matchPlayer(side,ids,seen,slate.sport);
    if (seen.size !== ids.size) mismatch();
    for (const {entry,row} of entries.values()) {
      if (entry.occupied) roster(row.slice(meta.length,meta.length+rules.slots.length),ids,rules,true,now);
    }
    return {entries,rows,ids};
  }

  // Only the embedded public player catalog can leave this tab. Never build
  // the salary upload by dropping columns from the original entry rows.
  // Exact Eastern start validation remains with the ordinary salary importer.
  function salaryFile(text) {
    const rows = CSV.parse(text), header = rows[0];
    if (!header.some(v => /^(entry id|contest name|contest id|entry fee|instructions)$/i.test(v.trim()))) {
      if (rows.some(row => row.includes('Entry ID') || row.indexOf('Name + ID') > pool.length)) badFile();
      return null;
    }
    const formats = [];
    for (const sport of ['nba','nfl','cfb','cbb','nhl']) {
      for (const format of ['classic','showdown']) {
        const rules = Rules.forSlate({site:'draftkings',sport,format});
        if (rules.slots.every((s,i) => slot(header[meta.length+i] || '') === s.name)) formats.push(rules);
      }
    }
    if (!formats.length) badFile();
    const rules = formats[0], single = rules.slots[0].name === 'CPT';
    const {entries,salaries} = separate(rows,rules);
    const lookup = new Map(), games = new Set(), names = new Map(), captain = new Map();
    for (const cells of salaries) {
      const [base,full,name,id,positions,cost,game,team,avg] = cells.map(x => x.trim());
      const fixture = /^([A-Z0-9][A-Z0-9&.-]{0,11}) *@ *([A-Z0-9][A-Z0-9&.-]{0,11}) +\d{1,2}\/\d{1,2}\/\d{4} +\d{1,2}:\d{2} *(AM|PM) +E[SD]?T$/.exec(game);
      if (!fixture || fixture[1] === fixture[2] || (team !== fixture[1] && team !== fixture[2]) ||
          !playerId(id) || lookup.has(id) || !/^[\p{L}\p{N}][\p{L}\p{N}\p{Mn} '’.,()-]{0,99}$/u.test(name) ||
          compact(full) !== compact(name)+' ('+id+')' || !/^[1-9]\d{0,4}$/.test(cost) || +cost>rules.cap ||
          (avg && avg !== 'N/A' && (!/^-?\d{1,3}(?:\.\d{1,6})?$/.test(avg) || +avg < -100 || +avg > 300))) badFile();
      const pos = slot(base).split('/'), slots = slot(positions).split('/').map(s => /^(LW|RW)$/.test(s) ? 'W' : s);
      const special = single && positions === 'CPT';
      if (new Set(pos).size !== pos.length || !formats.some(r => {
        if (!pos.every(s => r.slots.some(x => x.positions.includes(s)))) return false;
        const eligible = single ? [r.slots[special ? 0 : 1].name] :
          [...new Set(r.slots.filter(x => pos.some(s => x.positions.includes(s))).map(x => x.name))];
        return exactSet(slots,eligible);
      })) badFile();
      const p = {id,name:compact(name),game,team,positions:pos};
      const key = team+'|'+p.name.normalize('NFC').toLowerCase(), group = special ? captain : names;
      if (group.has(key)) badFile();
      const item = {p,cost:+cost,allowed:slots};
      group.set(key,item);
      lookup.set(id,item);
      games.add(game);
    }
    if (names.size < rules.slots.length || (single ? games.size !== 1 || captain.size !== names.size : games.size < 2)) badFile();
    for (const [key,c] of captain) {
      const base = names.get(key);
      if (!base || base.p.name !== c.p.name || !exactSet(base.p.positions,c.p.positions) || c.cost !== 1.5*base.cost) badFile();
      base.p.captain_id = c.p.id;
      c.p = base.p;
    }
    for (const {entry,row} of entries.values()) {
      if (entry.occupied) roster(row.slice(meta.length,meta.length+rules.slots.length),lookup,rules,true);
    }
    const csv = CSV.stringify([pool,...salaries]);
    if (new TextEncoder().encode(csv).length>512*1024) badFile();
    return csv;
  }

  function inspect(options) {
    return {entries:Array.from(read(options).entries.values(), item => item.entry)};
  }
  function fill(options) {
    const {entries,rows,ids} = read(options), {assignments,rules,now} = options;
    if (!Array.isArray(assignments) || !assignments.length || assignments.length > entries.size) wrongEntry();
    const assigned = new Set();
    for (const a of assignments) {
      const current = entries.get(a?.id);
      if (!current || assigned.has(a.id) || (a.contest != null && a.contest !== current.entry.contest)) wrongEntry();
      const l = a.lineup;
      if (!l || l.ok === false || !Number.isFinite(l.points)) invalid();
      const {selected,salary} = roster(l.ids,ids,rules,false,now);
      if (salary !== l.salary) invalid();
      for (const [i,value] of selected.entries()) current.row[meta.length+i] = value;
      assigned.add(a.id);
    }
    return {csv:CSV.stringify(rows),count:assigned.size};
  }
  root.PGDfsDKEntries = Object.freeze({inspect,fill,salaryFile});
  if (typeof module === 'object' && module.exports) module.exports = root.PGDfsDKEntries;
})(globalThis);
