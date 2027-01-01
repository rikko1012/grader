/* Local FanDuel CSV Edit only. The member supplies both the original entries
   template and a Players List. No roster submission, account or file storage.
   https://www.fanduel.com/rules (Scripts, Lineup Restrictions) */
(function (root) {
  'use strict';
  const node = typeof module === 'object' && module.exports;
  const ruleBook = node ? require('./dfs-rules.js') : null;
  const bad = message => {throw new Error(message);};
  const fileError = () => bad('Choose the original FanDuel CSV Edit template with entry IDs and the full player list.');
  const slateError = () => bad('The FanDuel entries and Players List must be for the same slate, games and salaries.');
  const rosterError = () => bad('Check the FanDuel contest format, roster positions and salary cap.');
  const timeError = () => bad('Confirm the first FanDuel lock and the game times before filling entries.');
  const out = /^(?:O|OUT|IR|IR-LT|INJURED RESERVE|OUT FOR SEASON|SUSPENDED|SUSP|SUS|PUP|INACTIVE|NFI|COVID|IL|DNP|NA|N\/A|D|DOUBTFUL)$/i;
  const numericID = v => typeof v === 'string' && /^[1-9]\d{0,18}$/.test(v);
  const normalized = s => s.trim().toUpperCase();
  const same = (a,b) => Array.isArray(a) && a.length === b.length && b.every((v,i) => a[i] === v);
  const slot = s => normalized(s).replace(/^(?:D\/ST|DEF)$/, 'DST').replace(/^ANYFLEX$/, 'FLEX');
  const stamp = s => typeof s === 'string' && /(?:Z|[+-]\d\d:\d\d)$/.test(s) ? Date.parse(s) : NaN;
  const blank = cells => cells.every(v => v === '');
  const entryHead = ['entry_id','contest_id','contest_name','entry_fee'];
  const poolHead = ['Player ID + Player Name','Id','Position','First Name','Nickname','Last Name','FPPG','Played',
    'Salary','Game','Team','Opponent','Injury Indicator','Injury Details'];
  const tails = [['Tier','','','Roster Position'],['Min Exposure','Max Exposure','Projected Ownership','Roster Position']];

  function checkSlate({slate, rules, now, starts, players}, practice) {
    if (slate?.site !== 'fanduel' || !numericID(slate.id) || !Array.isArray(slate.games) ||
        !Array.isArray(players) || !players.length || players.length > 2500) slateError();
    const spec = (ruleBook || root.PGDfsRules).forSlate(slate);
    if (practice) {
      if (spec || !practice.allowed(slate)) rosterError();
    } else if (!spec || !rules || rules.custom || !Array.isArray(rules.slots) ||
        rules.cap !== spec.cap || rules.minTeams !== spec.minTeams || rules.maxTeam !== spec.maxTeam ||
        rules.slots.length !== spec.slots.length || spec.slots.some((s,i) => {
          const r = rules.slots[i];
          return r?.name !== s.name || !same(r.positions,s.positions) || r.cost !== s.cost || r.multiplier !== s.multiplier;
        })) rosterError();

    const first = stamp(slate.start), games = new Map(), teams = new Set();
    // The member clock is anchored to performance.now(), including fractions of a millisecond.
    if (!Number.isFinite(now) || now < 1e12 || !(first > now) || !(starts instanceof Map)) timeError();
    const windowMs = slate.sport === 'nfl' && slate.format === 'classic' ? 604800000 : 86400000;
    for (const game of slate.games) {
      if (!game?.away || !game.home || game.away === game.home || game.id !== game.away+'@'+game.home ||
          teams.has(game.away) || teams.has(game.home)) slateError();
      teams.add(game.away); teams.add(game.home);
      const t = starts.get(game.id);
      // An unmatched later game cannot supply a player. It need not prevent
      // use of an already verified lineup from other games on the same slate.
      if (t != null && (!Number.isSafeInteger(t) || t < first || t-first >= windowMs)) timeError();
      if (game.start != null && stamp(game.start) !== t) timeError();
      games.set(game.id,game);
    }
    if (![...games.keys()].some(k => starts.get(k) === first) ||
        [...starts.keys()].some(k => !games.has(k))) timeError();

    const pool = new Map(), names = new Set(), fixtures = new Set();
    for (const p of players) {
      const g = games.get(p?.game);
      if (!g || typeof p.id !== 'string' || !/^[1-9]\d{0,11}-[1-9]\d{0,11}$/.test(p.id) ||
          !p.id.startsWith(slate.id+'-') || pool.has(p.id) || typeof p.name !== 'string' || !p.name.trim() ||
          !Number.isSafeInteger(p.salary) || p.salary < 100 || p.salary > (spec ? spec.cap : 60000) ||
          !(p.team === g.away && p.opponent === g.home || p.team === g.home && p.opponent === g.away)) slateError();
      const key = JSON.stringify([p.team,p.name.trim().toLowerCase().replace(/\s+/g,' ')]);
      if (names.has(key)) slateError();
      names.add(key); fixtures.add(g.id);
      pool.set(p.id,p);
    }
    if (fixtures.size !== games.size) slateError();
    return {pool,spec};
  }

  function positionList(position,eligible,slate) {
    const single = slate.format === 'showdown', nfl = slate.sport === 'nfl';
    const split = value => normalized(value).replace(/D\/ST/g,'DST').split('/').map(s => {
      const pos = s.trim();
      return nfl && ['DEF','D'].includes(pos) ? 'DST' : pos;
    });
    const positions = split(position), allowed = split(eligible);
    const roles = nfl ? ['QB','WR','TE','RB','DST',...(single?['K']:[])] : ['PG','SG','SF','PF','C'];
    if (!positions.every(p => roles.includes(p)) || positions.length > 3) rosterError();
    if (single) {
      if (allowed.length !== 2 || !allowed.includes('MVP') || !allowed.some(p => ['FLEX','ANYFLEX'].includes(p))) rosterError();
    } else if (eligible && !allowed.every(p => roles.includes(p) || nfl && p === 'FLEX')) rosterError();
    return [...new Set(positions.filter(p => single || !eligible || allowed.includes(p)))];
  }

  // A header with repeated roster slots is legal here. The instructions and
  // player block run down the right, alongside (and past) the editable entries.
  function documentParts(text) {
    const rows = root.PGDfsCSV.parse(text), header = rows[0];
    const end = header.indexOf('',4), side = end+1;
    if (end < 7 || end > 14) rosterError();
    if (!same(header.slice(0,4),entryHead) || header[end] !== '' || header[side] !== 'Instructions' ||
        !blank(header.slice(side+1))) fileError();
    const entries = [], index = new Map(), contests = new Map(), catalog = new Map();
    let tail = null, slateID = '';
    for (let i = 1; i < rows.length; i++) {
      const row = rows[i];
      if (blank(row)) continue;
      if (row.length <= end || row[end] !== '') fileError();
      if (!blank(row.slice(0,end))) {
        const [id,contest,name,fee] = row;
        if (!numericID(id) || index.has(id) || !name.trim() || name.length > 220 ||
            /[<>\p{Cc}\p{Cf}]/u.test(name) || !/^\$?\d{1,7}(?:\.\d{1,2})?$/.test(fee)) fileError();
        const [prefix,contestID,...rest] = contest.split('-');
        if (!numericID(prefix) || (slateID && prefix !== slateID) || !numericID(contestID) || rest.length) slateError();
        slateID = prefix;
        const existing = contests.get(contest);
        if (existing && (existing.name !== name || existing.fee !== fee)) fileError();
        const entry = {id,contest,name,fee,occupied:!blank(row.slice(4,end))};
        entries.push(entry); index.set(id,{entry,row}); contests.set(contest,entry);
      }

      const cells = row.slice(side);
      if (blank(cells)) continue;
      if (!tail) {
        if (cells[0] !== poolHead[0]) {
          if (!blank(cells.slice(1))) fileError();
          continue; // Never interpret the instructions as local actions.
        }
        if (!same(cells.slice(0,poolHead.length),poolHead)) fileError();
        tail = tails.find(t => same(cells.slice(poolHead.length,poolHead.length+t.length),t));
        if (!tail || !blank(cells.slice(poolHead.length+tail.length))) fileError();
        continue;
      }
      if (cells.length < 18 || !blank(cells.slice(18)) || tail[0] === 'Tier' && !blank(cells.slice(14,17))) fileError();
      if (catalog.size >= 2500 || catalog.has(cells[1]) || !/^[1-9]\d{0,11}-[1-9]\d{0,11}$/.test(cells[1]) ||
          cells[0] !== cells[1]+':'+cells[4]) slateError();
      catalog.set(cells[1],cells);
    }
    if (!entries.length || !tail || catalog.size < end-4) fileError();
    for (const id of catalog.keys()) if (!id.startsWith(slateID+'-')) slateError();
    for (const {row} of index.values()) {
      const taken = new Set();
      for (const value of row.slice(4,end)) {
        if (value === '') continue;
        const key = value.split(':',1)[0], ref = catalog.get(key);
        if (!ref || taken.has(key) || value !== key && value !== ref[0]) slateError();
        taken.add(key);
      }
    }
    return {rows,entries,index,contests,catalog,slateID,headers:header.slice(4,end)};
  }

  function read(args, practice) {
    const {slate,text} = args || {}, {pool,spec} = checkSlate(args || {},practice);
    const {rows,entries,index,contests,catalog,slateID,headers} = documentParts(text);
    if (slateID !== slate.id || catalog.size !== pool.size) slateError();
    if (!practice && !same(headers.map(slot),spec.slots.map(s => s.name))) rosterError();
    const eligibility = [], unavailable = new Set();
    for (const cells of catalog.values()) {
      const [,id,position,,name,,,,salary,game,team,opp,status] = cells;
      const p = pool.get(id);
      if (!p || p.name !== name || p.game !== normalized(game) ||
          p.team !== normalized(team) || p.opponent !== normalized(opp) || String(p.salary) !== salary) slateError();
      if (practice) {
        if (out.test(status.trim()) && !p.out && !out.test(p.status)) slateError();
        eligibility.push({position,roster:cells[17],positions:p.positions});
      } else {
        const positions = positionList(position,cells[17],slate);
        if (!positions.length || !same(p.positions,positions)) rosterError();
      }
      if (slate.format === 'showdown' && (p.captain_salary !== p.salary*1.5 || p.captain_id !== id)) rosterError();
      if (p.out || p.unavailable || out.test(p.status) || out.test(status.trim())) unavailable.add(id);
    }
    if (practice) {
      // Only retain normalized slots and contest references. Never transfer
      // fees, names, entry IDs or editable rows into the practice tool.
      return {slots:practice.templateSlots(slate,headers,eligibility),contests:[...contests.keys()]};
    }
    return {rows,entries,index,pool,spec,unavailable};
  }

  function inspect(args) {return {entries:read(args).entries};}
  function inspectPractice(args) {
    const practice = node ? require('./dfs-custom.js') : root.PGDfsCustom;
    if (!practice) rosterError();
    return read(args,practice);
  }

  // CSV Edit contains private entries on the left. A salary import can
  // receive only these player columns, rebuilt from the right-hand catalog.
  const salaryHead = ['Id','Position','Nickname','Salary','Game','Team','Opponent',
    'Injury Indicator','Roster Position','FPPG','Played'];
  function salaryPool(rows) {
    const games = new Map(), teams = new Map(), ids = new Set(), names = new Set(), players = [];
    let prefix = '';
    for (const fields of rows) {
      const [id,position,name,salary,game,team,opponent,status,roster,average,played] = fields;
      const [away,home,...rest] = game.split('@'), key = JSON.stringify([team,name.toLowerCase().replace(/\s+/g,' ')]);
      if (ids.has(id) || names.has(key) || !/^[1-9]\d{0,11}-[1-9]\d{0,11}$/.test(id) ||
          (prefix && !id.startsWith(prefix+'-')) || !/^[1-9]\d{2,4}$/.test(salary) || Number(salary)>60000 ||
          !/^[\p{L}\p{N}][\p{L}\p{M}\p{N} .,‘’'"&()/-]{0,95}$/u.test(name) || !/\p{L}/u.test(name) ||
          /\d{7}/.test(name) || rest.length || away===home ||
          (team!==away || opponent!==home) && (team!==home || opponent!==away) ||
          ![team,opponent].every(t=>/^[A-Z0-9][A-Z0-9&. '()-]{0,15}$/.test(t)&&/[A-Z]/.test(t)) ||
          (teams.has(team) && teams.get(team)!==game) ||
          (status && !out.test(status) && !/^(P|Q|GTD|DTD|S|IR-R|ACTIVE|QUESTIONABLE|PROBABLE|GTD-LT|DAY TO DAY)$/.test(status)) ||
          (average && !/^-?\d{1,3}(?:\.\d{1,16})?$/.test(average)) ||
          (played && !/^\d{1,4}$/.test(played))) fileError();
      prefix=id.split('-')[0];
      ids.add(id);names.add(key);teams.set(team,game);
      games.set(game,{id:game,away,home});
      players.push({id,name,team,opponent,game,position,roster,out:out.test(status)});
    }
    if (!prefix || players.length>2500 || games.size>64 || teams.size!==games.size*2) fileError();
    return {id:prefix,games:[...games.values()],players};
  }

  function positions(p,slate) {
    const {position,roster} = p, {sport} = slate;
    if (sport==='nba' || sport==='nfl') {
      const values=positionList(position,roster,slate);
      if (!values.length) rosterError();
      return values;
    }
    if (slate.format!=='classic' || !['cfb','cbb','nhl'].includes(sport)) rosterError();
    const split = raw => raw.split('/').map(k=>sport==='cfb'&&k==='TE'?'WR':k);
    const roles = sport==='cfb'?['QB','RB','WR']:sport==='nhl'?['W','LW','RW','C','D','G']:['G','F','C'];
    const base = split(position), eligible = split(roster || position);
    if (sport==='nhl' && eligible.includes('W')) eligible.push('LW','RW');
    const actual = [...new Set(base.filter(p=>eligible.includes(p)))];
    if (!actual.length || base.length>3 || base.some(x=>!roles.includes(x))) rosterError();
    return actual;
  }

  function salaryFile(text) {
    if (typeof text!=='string' || !/^(?:\ufeff)?[ \t]*"?entry_id"?|(?:^|,)"?contest_(?:id|name)"?,/i.test(text.slice(0,256).split(/[\r\n]/,1)[0])) return null;
    const {catalog,headers}=documentParts(text);
    const rows=[...catalog.values()].map(c=>[c[1],normalized(c[2]),c[4],c[8],normalized(c[9]),
      normalized(c[10]),normalized(c[11]),normalized(c[12]),normalized(c[17]),c[6],c[7]]);
    const {games,players}=salaryPool(rows);
    const format=games.length===1?'showdown':'classic';
    const practice=node?require('./dfs-custom.js'):root.PGDfsCustom;
    const valid=['nba','nfl','cfb','cbb','nhl'].some(sport=>{
      const slate={site:'fanduel',sport,format,games};
      const spec=(ruleBook || root.PGDfsRules).forSlate(slate);
      if (spec&&!same(headers.map(slot),spec.slots.map(s=>s.name))) return false;
      if (!spec&&!practice?.allowed(slate)) return false;
      try {
        const eligibility=players.map(p=>({...p,positions:positions(p,slate)}));
        if (!spec) practice.templateSlots(slate,headers,eligibility);
        return true;
      } catch {return false;}
    });
    if (!valid) rosterError();
    const csv=root.PGDfsCSV.stringify([salaryHead,...rows]);
    if (new TextEncoder().encode(csv).length>1000000) fileError();
    return csv;
  }

  // The date is not in a Players List. Use only the signed-in board's
  // unique canonical game and player matches, never names from a game label.
  function startTime(text,data,now) {
    if (!Number.isFinite(now) || now<1e12 || !Number.isFinite(data?.now) || now<data.now ||
        !(data.expires>now) || !Array.isArray(data.groups) || data.paused===true) return null;
    try {
      const D=node?require('./desk-data.js'):root.PGDeskData;
      const raw=root.PGDfsCSV.parse(salaryFile(text)||text);
      const head=raw.shift().map(normalized), columns=salaryHead.map(key=>head.indexOf(normalized(key)));
      if (columns.slice(0,7).some(k=>k<0) || new Set(head.filter(Boolean)).size!==head.filter(Boolean).length) return null;
      const values=raw.filter(row=>!blank(row)).map(row=>{
        if (row.length!==head.length) fileError();
        return columns.map((k,i)=>k<0?'':i===2?row[k].trim():normalized(row[k]));
      });
      const {id,games,players}=salaryPool(values);
      const slate={site:'fanduel',sport:data.sport,format:games.length===1?'showdown':'classic',id,games};
      const names=new Set();
      for (const p of players) {p.positions=positions(p,slate);names.add(D.fold(p.name));}
      // This lower bound is only for the matcher's date window. No timestamp
      // may leave this function until every fixture has been proved below.
      let anchor=Infinity;
      for (const g of data.groups) if (g.sport===data.sport && Number.isSafeInteger(g.start) &&
          g.start>now && names.has(D.fold(g.name))) anchor=Math.min(anchor,g.start);
      if (!Number.isFinite(anchor)) return null;
      const {matched,starts}=D.match({...data,now},players,{...slate,start:anchor});
      if (starts.size!==games.length) return null;
      const seen=new Set(),events=new Map();
      for (const p of players) {
        const m=matched.get(p.id);
        if (!m) continue;
        if (!m.event || !(m.start>now) || m.start!==starts.get(p.game) ||
            events.has(p.game)&&events.get(p.game)!==m.event) return null;
        events.set(p.game,m.event);seen.add(p.team);
      }
      if (seen.size!==games.length*2 || new Set(events.values()).size!==games.length) return null;
      return Math.min(...starts.values());
    } catch {return null;}
  }

  function fill(args) {
    const {rows,index,pool,spec,unavailable} = read(args);
    const {assignments,starts,now} = args;
    const done = new Set();
    if (!Array.isArray(assignments) || !assignments.length || assignments.length > index.size)
      bad('Choose existing FanDuel entries to fill.');
    for (const item of assignments) {
      const target = index.get(item?.id), line = item?.lineup;
      if (!target || done.has(item.id) || item.contest !== undefined && item.contest !== target.entry.contest)
        bad('Select each entry once from the current FanDuel file.');
      done.add(item.id);
      if (!line || line.ok === false || !Number.isFinite(line.points) || !Array.isArray(line.ids) ||
          line.ids.length !== spec.slots.length || new Set(line.ids).size !== line.ids.length) rosterError();
      const counts = new Map();
      let salary = 0;
      for (const [i,s] of spec.slots.entries()) {
        const id = line.ids[i], p = pool.get(id);
        if (!p || !s.positions.some(pos => p.positions.includes(pos))) rosterError();
        if (unavailable.has(id)) bad('A selected player is unavailable. Rebuild the lineup.');
        if (!(starts.get(p.game) > now)) timeError();
        salary += p.salary*(s.cost || 1);
        const total = (counts.get(p.team) || 0)+1;
        if (total > (spec.maxTeam || spec.slots.length)) rosterError();
        counts.set(p.team,total);
      }
      if (!Number.isSafeInteger(salary) || salary !== line.salary || salary > spec.cap || counts.size < spec.minTeams) rosterError();
      // FanDuel CSV Edit accepts a player ID alone. Retain every other cell,
      // including the embedded catalog and all non-selected rows.
      for (let i = 0; i < line.ids.length; i++) target.row[4+i] = line.ids[i];
    }
    return {csv:root.PGDfsCSV.stringify(rows),count:done.size};
  }

  root.PGDfsFDEntries = Object.freeze({inspect,fill,inspectPractice,salaryFile,startTime});
  if (node) module.exports = root.PGDfsFDEntries;
})(globalThis);
