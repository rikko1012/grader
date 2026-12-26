/* Ask about the published replay. A board row is one featured offer. Other
   books have their own lines and grades, and only the featured threshold has
   saved counts. Only the two game logs can be recounted at another line. */
window.pgAskReplay = (t, selection, question) => {
  'use strict';
  const {player, line, sport} = selection;
  const {D, SPORT, appName, one, Side} = t;
  const plain = s => String(s || '').toLowerCase().replace(/['’]s\b/g, '').replace(/[^a-z0-9+.-]+/g, ' ').replace(/\.(?!\d)/g, '').trim();
  const raw = String(question || '').slice(0, 300);
  const normalized = raw.toLowerCase().replace(/\b([abcd])['’]s\b/g,'$1 grades')
    .replace(/\b(higher|greater) than\b/g,'more than').replace(/\blower than\b/g,'less than')
    .replace(/>=|≥/g,' at least ').replace(/<=|≤/g,' at most ').replace(/>/g,' above ').replace(/</g,' below ').replace(/\s+/g,' ');
  const percent = normalized.match(/\b(?:(above|over|under|below|at least|more than|less than|at most)\s+)?(\d+(?:\.\d+)?)\s*(%|percent)\s*(\+|or (?:higher|more|above|lower|less|below))?/);
  const threshold = percent || (/[<>≥≤]|\b(chance|probability|percent)\b/i.test(raw) &&
    normalized.match(/\b(above|below|at least|at most|more than|less than) (\d+(?:\.\d+)?)\b/));
  const q = plain(threshold ? normalized.replace(threshold[0], ' ') : normalized)
    .replace(/\b(above|more than) (?=\d)/g,'over ').replace(/\b(below|less than) (?=\d)/g,'under ')
    .replace(/\b(prize picks|under dog|fan duel|bet rivers|draft kings)\b/g, w => w.replace(' ',''))
    .replace(/\bshots? on goal\b/g,'sog').replace(/\b(3[ -]?(pt|point)\w*|three[ -]pointer\w*|3s)\b/g,'threes')
    .replace(/\b(last|past|previous) (five|ten|twenty)\b/g, (_,w,n) => w + ' ' + ({five:5,ten:10,twenty:20})[n]);
  const has = word => !!word && (' ' + q + ' ').includes(' ' + plain(word) + ' ');
  const answer = (title, text, items, player, line) => ({title, text, items: items?.slice(0, 5), player, line});
  const help = () => answer('Ask about the replay', 'I couldn’t match that to the sample board. Try a player’s name, a grade or recent results.');
  const main = p => p.lines.find(l => l.app === p.app);
  const graded = l => l?.g && Number.isFinite(l.p);
  const offer = l => (l.side ? Side(l.side) + ' ' : '') + one(l.line);
  const market = p => p.stat + (p.per && p.per !== 'Full game' ? ' · ' + p.per : '');
  const rating = l => graded(l) ? one(l.p) + '% · ' + l.g : 'No grade';
  const item = (p, l, value = rating(l), detail = appName(l.app)) =>
    ({label: p.name, value, detail: offer(l) + ' ' + market(p) + ' · ' + detail, player: p, line: l});
  // A door card, expanded study and board row can be separate copies of the
  // same prop. Resolve the exact book and threshold again after a drill-in.
  const sameProp = (a,b) => a && b && ['sport','name','team','opp','per','stat'].every(k => a[k] === b[k]);
  const selectedFor = p => sameProp(player,p) && line && p.lines.find(l => l.app === line.app && l.line === line.line);
  const enrich = p => {
    const full = D.props[p.sport];
    return sameProp(full,p) && p.app === full.app && p.proj === full.proj && p.lines.length === full.lines.length &&
      p.lines.every(l => full.lines.some(r => ['app','line','side','p','g','from'].every(k => l[k] === r[k]))) ? full : p;
  };
  const rows = D.board.map(enrich);
  if (!q && !threshold) return help();
  if ((normalized.match(/%|\bpercent\b/g) || []).length > 1)
    return answer('Choose one cutoff', 'Try “NBA lines above 60%” or “Best last 10”.');
  if (/\b(injur\w*|hurt|inactive|questionable|starting|lineups?|out|news|weather|today|tonight|tomorrow|live|now|current\w*|future|upcoming|next (game|week|match)|will|when|schedule|final score|won|odds|prices?|payouts?|parlays?|stake|units?|locks?|guarant\w*|risk.free)\b/.test(q))
    return answer('Replay only', 'I can check saved lines, grades and past results. Try “Which lines moved?” or ask about a player’s projection.');

  const leagues = Object.keys(SPORT).filter(s => has(s) || has(SPORT[s]));
  if (leagues.length > 1) return answer('Choose a sport', 'Ask about one replay board at a time or try “Top 3 lines across all sports”.');
  const league = leagues[0] || (/\b(women basketball|wnba)\b/.test(q) ? 'wnba' : /\b(college basketball|ncaab|cbb)\b/.test(q) ? 'cbb' :
    /\bbasketball\b/.test(q) ? 'nba' : /\b(college football|ncaaf)\b/.test(q) ? 'cfb' : /\bfootball\b/.test(q) ? 'nfl' :
    /\bhockey\b/.test(q) ? 'nhl' : /\b(counter[ -]?strike|cs 2)\b/.test(q) ? 'cs2' : '');
  if (league && !D.counts[league] || /\b(baseball|cricket|rugby|boxing|mma|ufc|mlb|tennis|golf|pga|f1|nascar|league of legends|valorant|call of duty)\b/.test(q))
    return answer('Sport unavailable', 'There are no lines for that sport in the replay. Try ' + Object.keys(D.counts).map(s => SPORT[s] || s).join(', ') + '.');
  const books = D.apps.filter(([id, label]) => has(id) || has(label) || id === 'prizepicks' && has('pp') ||
    id === 'underdog' && has('ud') || id === 'unibet_au' && has('unibet')).map(([id]) => id);
  const stats = [
    [/\bthrees\b/, '3-pointers made'],
    [/\b(assists?|ast)\b/, 'Assists'], [/\b(rebounds?|reb)\b/, 'Rebounds'], [/\b(points?|pts)\b/, 'Points'],
    [/\b(receptions?|catch|catches)\b/, 'Receptions'], [/\b(rec|receiving) yards?\b/, 'Receiving yards'],
    [/\brush(ing)? yards?\b/, 'Rush yards'], [/\brush(ing)? attempts?\b/, 'Rush attempts'],
    [/\b(headshots?|hs)\b/, 'Headshots'], [/\bkills?\b/, 'Kills'], [/\b(shots? on goal|sog)\b/, 'Shots on goal'],
    [/\bshots?\b/, 'Shots'], [/\bgoals?\b/, 'Goals'], [/\b(interceptions?|ints?)\b/, 'Interceptions'],
    [/\b(pass(ing)? )?(tds?|touchdowns?)\b/, 'Pass TDs'], [/\bpasses\b/, 'Passes attempted']
  ].filter(([re]) => re.test(q));
  if (stats.length > 1) return answer('Choose one stat', 'I can compare the same stat across books or players. Try “Highest projected assists in the NBA?”');
  const stat = stats[0]?.[1];
  const over = /\bovers\b|\bover\b(?! (?:the )?(?:last|past|previous)\b)/.test(q);
  const dir = over === /\bunders?\b/.test(q) ? '' : over ? 'over' : 'under';
  const number = q.match(/\b(?:over|under|line|at) (\d+(?:\.\d+)?)\b/) || q.match(/\b(\d+\.\d+)\b/);
  const move = /\b(move\w*|moving|changed?|shifts?|drop\w*|rose|risen|bumped|open(ed|ing)?)\b/.test(q);
  const moved = o => Number.isFinite(o.from) && o.line !== o.from &&
    (!/\b(up|rose|risen)\b/.test(q) || o.line > o.from) && (!/\b(down|drop\w*)\b/.test(q) || o.line < o.from);
  const compare = books.length > 1 || /\b(books?|apps?|platforms?|elsewhere|compar\w*|(better|best|higher|lower|highest|lowest) lines?|easier|other lines?)\b/.test(q);
  const proj = /\b(project\w*|forecast\w*|predict\w*|expected)\b/.test(q) && !/\b(chance|probability|likely)\b/.test(q);
  const last = q.match(/\b(?:l|last|past|previous)\s*(\d+)\b/);
  const h2h = /\b(h2h|head[ -]to[ -]head|against (this|that) (team|opponent))\b/.test(q);
  const season = /\b(season|szn)\b/.test(q);
  const history = last || h2h || season || /\b(recent|form|histor\w*|past|results?|often|average|avg|streak|straight|cleared|went|how many times|push(es)?|ties?)\b/.test(q) ||
    /\b(hits?|hitting)\b/.test(q) && !/\b(chance|likely|probability|model)\b/.test(q);
  const n = last ? +last[1] : 10;
  if (last && (h2h || season || !n || n > 20) || h2h && season)
    return answer('Choose one period', 'Try the last 5, 10 or 20 results, head-to-head or the season where saved.');
  const windowKey = h2h ? 'h2h' : season ? 'szn' : 'l' + n;
  const period = h2h ? 'Head-to-head' : season ? 'Season' : 'Last ' + n;
  function record(p, l, side) {
    if (!['over','under'].includes(side) || !Number.isFinite(l.line)) return;
    if (!h2h && !season && n > 0 && p.vals?.length >= n && p.vals.every(Number.isFinite)) {
      const vals = p.vals.slice(-n);
      return {n, hits: vals.filter(v => side === 'over' ? v > l.line : v < l.line).length,
        ties: vals.filter(v => v === l.line).length, vals};
    }
    const h = p.hist?.[windowKey];
    if (!Number.isInteger(h?.n) || h.n < 1 || l.line !== main(p)?.line) return;
    const other = h[side === 'over' ? 'under' : 'over'];
    const half = l.line % 1 === .5;
    const hits = h[side] ?? (half && Number.isInteger(other) ? h.n - other : null);
    if (Number.isInteger(hits) && hits >= 0 && hits <= h.n) {
      if (other != null && (!Number.isInteger(other) || other < 0 || hits + other > h.n || half && hits + other !== h.n)) return;
      return {n: h.n, hits, ties: half ? 0 : Number.isInteger(other) ? h.n - hits - other : null};
    }
  }
  const match = l => (!number || l.line === +number[1]) && (!books.length || books.includes(l.app));
  const names = rows.filter(p => !league || p.sport === league);
  const exact = names.filter(p => has(p.name));
  const found = exact.length ? exact : names.filter(p => plain(p.name).split(' ').some(w => w.length >= 2 && has(w)));
  // A partial name or stat is not a license to answer the rest of an
  // unrelated request (e.g. "James Harden", "Kyrie salary", or "NFL news").
  const words = [league, ...found.map(p => p.name), ...books.flatMap(id => [id, appName(id)]),
    ...names.flatMap(p => [p.team,p.opp]).filter(has)].map(plain).join(' ').split(' ');
  const vocabulary = [
    /^(?:a|b|c|d|i|am|is|it|he|she|we|me|on|to|do|of|as|an|vs|by|at|in|go|up|or|if|so|all|any|and|the|are|can|may|for|get|has|had|got|did|his|her|him)$/,
    /^(?:how|was|who|why|our|you|my|one|out|let|be|than|that|what|them|this|here|your|they|their|these|among|does|have|about|which|where|with|from|were|could|would)$/,
    /^(?:want|need|make|made|many|give|else|show|find|tell|list|please|break|down|see|check|look|like|only|other|through|across|whole|another|between|there|more|less|times?|some|three|anyone|perform\w*|doing)$/,
    /^(?:board|sports?|replay|sample|saved|slate|model|grades?|graded|explain|reason|mean|leans?|breakdown|chances?|likely|probabilit\w+|percent\w*|rated|rates?|confidence|why|behind|data)$/,
    /^(?:picks?|plays?|props?|sides?|lines?|offers?|numbers?|overs?|unders?|forecast\w*|project\w*|predict\w*|expect\w*|stats?|totals?|count|best|top|highest|lowest|most|leaders?|strongest|rank\w*)$/,
    /^(?:biggest|worst|safest|high|low|better|higher|lower|easier|elsewhere|apps?|books?|platforms?|compar\w*|different|difference|move\w*|moving|change\w*|shifts?|drop\w*|rose|risen|bumped|open\w*)$/,
    /^(?:last|past|previous|recent|form|histor\w*|results?|hits?|hitting|often|average|avg|streak|straight|cleared|went|push\w*|ties?|season|szn|l\d+|h2h|players?|games?|teams?|teammates?|role|position)$/,
    /^(?:opponents?|rivals?|match\w*|playing|face\w*|against|per|maps?|stack|duel|head|versus|college|basketball|football|hockey|counter|strike|cs|threes?|pts?|points?|assists?|ast|rebounds?|reb|receptions?)$/,
    /^(?:catch|catches|rec|receiving|yards?|rush|rushing|attempts?|headshots?|hs|kills?|shots?|sog|goals?|interceptions?|int|passes|pass|passing|tds?|touchdowns?|pp|ud|unibet)$/,
    /^(?:dallas|mavs|mavericks|philadelphia|sixers|76ers|portland|blazers|chargers|49ers|niners|san|francisco)$/
  ];
  if (!found.length && /\b(?!(?:what|who|where|how|that|this|let|it|player|team|line|prop|board|[abcd])['’])[a-z]+['’]s\b/i.test(raw))
    return answer('Player unavailable', 'I can only check players in this replay. Try a name from the board.');
  if (has('why') && (player || found.length)) words.push('not','instead');
  if (q.split(/[ +\-]+/).some(w => w && !/^\d+(\.\d+)?$/.test(w) && !vocabulary.some(re => re.test(w)) && !words.includes(w))) return help();
  if (found.length > 1) {
    const choices = found.flatMap(p => {
      const l = [selectedFor(p), main(p), ...p.lines].find(o => o && match(o));
      return l ? [item(p, l)] : [];
    });
    return answer('Matching players', choices.length ? 'Choose a line to ask about that player.' :
      'No matching offers in the replay. Try a full name or a different book.', choices);
  }
  const rank = /\b(best|top|highest|lowest|most|leaders?|strongest|rank\w*|biggest|worst|safest)\b/.test(q);
  const grade = (q.match(/\b(?:grades? (?:of )?([abcd][+-]?)|([abcd][+-]?)[ -](?:grades?|rated|or better|overs|unders)|([abcd][+-]))(?= |$)/) ||
    []).slice(1).find(Boolean)?.toUpperCase() || (/\bleans?\b/.test(q) ? 'Lean' : '');
  const teammate = /\b(teammates?|else on (his|her|their|this|the) team)\b/.test(q) && (found[0] || player);
  const board = league || threshold || /\b(board|slate|all sports|players|props|lines moved|teams|teammates|grades)\b/.test(q) ||
    (/\b(overs|unders)\b/.test(q) && !/\b(his|her|their)\b/.test(q)) ||
    (has('picks') && !has('prize picks')) || (rank && !compare && !/\b(his|her|this player)\b/.test(q)) ||
    (grade && /\b(show|list|find|any|which|all)\b/.test(q));
  const p = !teammate && (found[0] || (!board && player ? enrich(player) : null));
  if (p) {
    const name = p.name, primary = main(p);
    const selected = selectedFor(p);
    const offers = p.lines.filter(match);
    const l = [selected, primary].find(x => x && match(x)) || offers[0];
    function reply(text, items, kind, side = l?.side, h) {
      const a = answer(name, text, items, p, l || selected || primary);
      if (!kind) return a;
      a.kind = kind;
      const r = h || record(p, l, side);
      // An integer threshold with a one-sided count tells us nothing about
      // pushes. Leave that field absent so the chart cannot imply zero ties.
      if (r) a.evidence = {hits:r.hits, n:r.n, side, period:h2h || season ? period : 'Last ' + r.n,
        ...(r.vals ? {values:r.vals} : {}),
        ...(Number.isInteger(r.ties) ? {pushes:r.ties} : {})};
      return a;
    }
    if (!l) return reply('I don’t have that offer for ' + name + '. Try “Compare lines” to check the saved books and thresholds.');
    if (stat && p.stat !== stat)
      return reply('This replay has ' + market(p).toLowerCase() + ' for ' + name + '. Ask “Compare books” to see the saved lines.');
    const pick = offer(l) + ' ' + market(p).toLowerCase();
    const duel = p.duel;
    if (duel && /\b(rivals?|matchup|match-up|per map|stack up|opponents?|versus|vs|duel)\b/.test(q) && !history && !compare && !move)
      return reply(name + ' averaged ' + one(duel.me) + ' ' + duel.what.toLowerCase() + ' over ' + duel.maps + ' maps in ' +
        duel.days + ' days. Here’s ' + p.opp + ' in the same window.', duel.rivals.map(([label, detail, v]) => ({label, value: one(v), detail})), 'matchup');
    if (!compare && !move && !h2h && /\b(team|role|position|opponent|match[ -]?up|playing|face[ds]?|versus|vs|against)\b/.test(q)) {
      if (history) return reply('This card has no opponent list for that window. Try “Head-to-head” for the saved matchup count.');
      const role = {PG:'Point guard', SG:'Shooting guard', PF:'Power forward', SF:'Small forward', C:'Center',
        WR:'Wide receiver', QB:'Quarterback', FB:'Fullback', RB:'Running back'}[p.role] || p.role;
      return reply([SPORT[p.sport], role, p.team + ' vs ' + p.opp].filter(Boolean).join(' · ') + '. ' + appName(l.app) + ' listed ' + pick + '.', null, 'matchup');
    }
    if (move || compare) {
      const visible = move ? (books.length < 2 && /\b(this line|this offer|it)\b/.test(q) ? [l] : offers).filter(moved) : offers;
      if (!visible.length) return reply('There’s no recorded move for this offer. Try “Compare books”.');
      const direction = dir || l.side || primary.side;
      const missing = books.filter(id => !visible.some(o => o.app === id));
      const note = missing.length ? ' No matching ' + (move ? 'move' : 'line') + ' for ' + missing.map(appName).join(', ') + '.' : '';
      const difference = visible.length === 1 ? 'One saved offer.' : visible.every(o => o.line === visible[0].line) ?
        'Every book shown has the same line.' : 'For ' + Side(direction) + ', a ' + (direction === 'over' ? 'lower' : 'higher') + ' line is easier to clear.';
      const heading = move ? 'Recorded changes by book.' : history ? period + ' at each saved line.' : difference;
      return reply(market(p) + '. ' + heading + note, visible.map(o => {
        const row = {label:appName(o.app), value:offer(o), detail:rating(o), player:p, line:o};
        if (move) row.value = one(o.from) + ' → ' + one(o.line);
        else if (history) {
          const side = dir || o.side || primary.side, h = record(p, o, side);
          row.detail = Side(side) + ' ' + one(o.line);
          row.value = h ? h.hits + '/' + h.n : 'No data';
        } else if (dir && o.side && o.side !== dir) row.detail = 'No ' + Side(dir) + ' grade';
        return row;
      }));
    }
    if (history) {
      const side = dir || l.side || primary.side, h = record(p, l, side);
      if (!h) return reply('No matching results for ' + period.toLowerCase() + ' at ' + one(l.line) + '. Try the original ' +
        appName(primary.app) + ' line or ask for the projection.');
      const summary = market(p) + ' · ' + Side(side) + ' ' + one(l.line) + ' in ' + h.hits + ' of ' + h.n +
        (h2h ? ' meetings with ' + p.opp : season ? ' season results' : ' recent results') + ' (' + +one(100*h.hits/h.n) + '%).';
      const results = text => reply(text, null, 'history', side, h);
      if (/\b(streak|straight)\b/.test(q)) {
        if (!h.vals) return results(summary + ' The order of those results isn’t saved.');
        let run = 0;
        for (const v of h.vals.slice().reverse()) {
          if (side === 'over' ? v <= l.line : v >= l.line) break;
          run++;
        }
        return results(summary + ' ' + run + ' straight at the end of this sample.');
      }
      const avg = h.vals ? ' Average ' + one(h.vals.reduce((a,b) => a + b) / h.n) + '.' :
        /\b(average|avg)\b/.test(q) ? ' Individual values aren’t saved here.' : '';
      const ties = h.ties ? ' ' + h.ties + (h.ties === 1 ? ' tie.' : ' ties.') : /\b(push(es)?|ties?)\b/.test(q) ?
        h.ties === 0 ? ' No ties.' : ' Ties weren’t counted separately.' : '';
      return results(summary + ties + avg);
    }
    if (!found.length && !proj && !books.length && !dir && !/\b(chance|grade|why|explain|breakdown|line|player|model|probability|likely|pick|side|percent|prop|stats)\b/.test(q)) return help();
    const projection = market(p) + ' · Projection ' + one(p.proj) + '. ';
    if (!graded(l)) return reply(projection + appName(l.app) + ' listed ' + one(l.line) + ' without a saved grade.', null, proj ? 'projection' : null);
    if (dir && dir !== l.side) return reply('The saved model chance on ' + appName(l.app) + ' is for ' + offer(l) + ' only (' + one(l.p) + '%).');
    const scale = ['nba','nfl'].includes(p.sport) && /\b(grade|why|explain)\b/.test(q) ?
      ({A:' An A starts at 60%.', B:' A B starts at 55.59% and an A at 60%.', C:' A C starts at 53.45% and a B at 55.59%.', Lean:' A C starts at 53.45%.'}[l.g] || '') : '';
    return reply(projection + 'The model put ' + offer(l) + ' on ' + appName(l.app) + ' at ' + one(l.p) + '% (' + l.g + ').' + scale, null, proj ? 'projection' : 'grade');
  }

  const scope = league || teammate?.sport || (/\b(all sports|whole board|across sports)\b/.test(q) ? 'all' : sport || 'all');
  const group = scope === 'all' ? 'Sample board' : (SPORT[scope] || scope) + ' sample';
  const pool = rows.filter(p => scope === 'all' || p.sport === scope);
  const team = teammate?.team || pool.find(p => has(p.team))?.team || Object.entries({
    DAL:'dallas|mavericks|mavs',PHI:'philadelphia|sixers|76ers',POR:'portland|blazers',LAC:'chargers',SF:'49ers|niners|san francisco'
  }).find(([,aliases]) => aliases.split('|').some(has))?.[0];
  if (!pool.length) return answer(group, 'There are no replay lines here. Try another sport.');
  if (!(board || rank || grade || team || move || proj || history || dir || stat || books.length || /\b(chance|grades|lines|sports)\b/.test(q))) return help();
  if (/\b(how many|count|total)\b/.test(q) && !stat && !grade && !dir && !move && !team && !books.length && !history && !threshold) {
    if (has('players')) return answer(group, 'This replay shows ' + new Set(pool.map(p => p.name)).size + ' players.');
    const counts = Object.entries(D.counts).filter(([sp]) => scope === 'all' || sp === scope);
    const total = counts.reduce((a,[,v]) => a + v.graded, 0);
    return answer(group, total.toLocaleString('en-US') + ' lines were graded across ' + counts.length +
      (counts.length === 1 ? ' board. ' : ' boards. ') + pool.length + ' examples are shown here.');
  }
  const meets = value => {
    if (!threshold) return true;
    const target = +threshold[2], sense = threshold[1] || threshold[4];
    if (!sense) return value === target;
    if (['at most','or lower','or less','or below'].includes(sense)) return value <= target;
    if (['under','below','less than'].includes(sense)) return value < target;
    return ['over','above','more than','greater than'].includes(sense) ? value > target : value >= target;
  };
  const letters = ['A+','A','A-','B+','B','B-','C+','C','C-','D'];
  const grades = grade && has('or better') && letters.includes(grade) ? letters.slice(0, letters.indexOf(grade) + 1) : [grade];
  const results = [];
  for (const p of pool) {
    if ((stat && p.stat !== stat) || (team && p.team !== team) || p.name === teammate?.name) continue;
    const list = books.length || move ? p.lines.filter(l => !books.length || books.includes(l.app)) : [main(p)];
    for (const l of list) {
      if (number && l.line !== +number[1] || dir && l.side !== dir || grade && !grades.includes(l.g)) continue;
      if (!history && !meets(l.p)) continue;
      if (move) {
        if (moved(l)) results.push({score: Math.abs(l.line - l.from), row: item(p, l, one(l.from) + ' → ' + one(l.line))});
      } else if (graded(l)) {
        if (history) {
          const h = record(p, l, l.side);
          if (h && meets(100*h.hits/h.n)) results.push({score: h.hits / h.n, row: item(p, l, h.hits + '/' + h.n)});
        } else results.push({score: proj ? p.proj : l.p, row: item(p, l, proj ? one(p.proj) : rating(l))});
      }
    }
  }
  if (!results.length) return answer(group, 'No matching lines in this sample. Try a different filter or a player’s name.');
  const markets = new Set(results.map(({row: {player: p}}) => [p.sport,p.stat,p.per].join('|')));
  if (proj && !move && !history && markets.size > 1)
    return answer(group, 'Choose one sport and stat to compare projections. Try “Highest projected assists in the NBA?”');
  // Moves in yards cannot be ranked against moves in points or receptions.
  if (move && markets.size > 1) {
    if (rank) return answer(group, 'Choose a sport and stat to rank moves. Try “Biggest move in NFL receptions?”');
    const moves = new Map();
    for (const {row} of results) if (!moves.has(row.player)) moves.set(row.player, row);
    return answer(group, 'Recorded moves for ' + moves.size + ' players. One example per player.', [...moves.values()]);
  }
  const low = /\b(lowest|worst)\b/.test(q);
  results.sort((a,b) => low ? a.score - b.score : b.score - a.score);
  const count = Math.min(5, +(q.match(/\b(?:top|best|worst) ([1-9])\b/)?.[1] || 5), results.length);
  const by = move ? 'size of recorded move' : history ? 'share of results on the shown side · ' + period :
    proj ? 'projection · ' + market(results[0].row.player) : 'model chance';
  return answer(group, 'Showing ' + count + ' of ' + results.length + ' by ' + by + (low ? ', lowest first.' : '.'),
    results.slice(0, count).map(r => r.row));
};
