/* Member player research. One selected, approved line document owns this state.
   All derived counts and thresholds are for display only. No grade calculation,
   mutation of the offer, selection, card history, or writes to the server. */
(function () {
  'use strict';
  const V = window.ScoutV3;
  if (!V) return;
  const esc = V.esc;
  const num = Number.isFinite;
  const validPct = x => num(x) && x >= 0 && x <= 100;
  const fmt = (v, digits = 2) => num(v) ? String(+v.toFixed(digits)) : '—';
  /* averages and percentages carry one decimal everywhere on a card ("33.0%" beside "55.8%"); per-round and K/D ratios two */
  const one = v => num(v) ? v.toFixed(1) : '—';
  const two = v => num(v) ? v.toFixed(2) : '—';
  const niceDay = s => {
    const m = /^(\d{4})-(\d\d)-(\d\d)/.exec(plain(s)), at = m ? new Date(Date.UTC(+m[1], m[2] - 1, +m[3])) : null;
    return at ? at.toLocaleDateString('en-US', {month: 'short', day: 'numeric', timeZone: 'UTC',
      ...(+m[1] === new Date().getFullYear() ? {} : {year: 'numeric'})}) : plain(s);
  };
  const avg = vs => vs.length ? vs.reduce((a, b) => a + b, 0) / vs.length : null;
  const delta = v => (v > 0 ? '+' : '') + one(v);
  const plain = v => typeof v === 'string' && v.trim() ? v.trim() : '';
  const unique = xs => [...new Set(xs)];
  const isList = a => Array.isArray(a) && a.length;
  const fieldTitle = s => s.replace(/_/g, ' ').replace(/^./, c => c.toUpperCase());
  const mapName = m => plain(m).replace(/^de_/i, '').replace(/^./, c => c.toUpperCase());
  const list = v => (Array.isArray(v) ? v : [v]).filter(x => x !== null && x !== undefined)
    .map(x => num(x) ? String(x) : plain(x)).filter(Boolean);
  const bool = (v, yes, no) => v === true ? yes : v === false ? no : '';
  const keyCount = x => Object.keys(x).length;
  const oddsLabels = ['Below 20%', '20–<40%', '40–<60%', '60–<80%', '80–100%'];
  const bucket = x => validPct(x) ? Math.min(4, Math.floor(x / 20)) : -1;
  const rankBand = n => [[1, 10], [11, 20], [21, 30], [31, 50], [51, 100], [101, 10000]].find(ab => n >= ab[0] && n <= ab[1]);
  const numericLabels = {
    rounds: 'Rounds', opponent_rank: 'Opponent rank', win_pct: 'Pregame win chance (%)',
    minutes: 'Minutes', usage: 'Usage', usage_pct: 'Usage (%)', game_total: 'Game total', spread: 'Spread',
    rest_days: 'Days of rest', defense_rank: 'Defense rank', qb_rating: 'QB rating', red_zone: 'Red zone',
    red_zone_targets: 'Red zone targets', share_pct: 'Team kill share (%)', finish: 'Team finish by kills',
    hs: 'Headshots', kd: 'K/D', kpr: 'Kills / round', adr: 'ADR', kast: 'KAST', hs_pct: 'Headshots (%)',
    pass_att: 'Pass attempts', pass_cmp: 'Pass completions', kill_spread: 'Kill margin',
    pass_yds: 'Passing yards', pass_td: 'Passing touchdowns', pass_int: 'Interceptions thrown',
    rush_att: 'Rush attempts', rush_yds: 'Rushing yards', rush_td: 'Rushing touchdowns',
    rec: 'Receptions', rec_td: 'Receiving touchdowns', rec_yds: 'Receiving yards',
    pass_rush_yds: 'Passing + rushing yards', rush_rec_yds: 'Rushing + receiving yards',
    rush_rec_td: 'Rushing + receiving touchdowns', pass_rush_rec_td: 'Passing + rushing + receiving touchdowns',
    longest_completion: 'Longest completion', shot_attempts: 'Shot attempts',
    free_throw_attempts: 'Free throw attempts', three_attempts: 'Three-point attempts',
    final_total: 'Final total', margin: 'Final margin',
    red_zone_carries: 'Red zone carries', pass_air_yds: 'Air yards', offense_snaps: 'Offensive snaps',
    wind_mph: 'Wind (mph)', temperature_f: 'Temperature (°F)',
    defensive_rating: 'Defensive rating', possession: 'Team possession (%)', opponent_possession: 'Opponent possession (%)',
    first_serve_pct: 'First serves in (%)', sets_played: 'Sets played', sets_won: 'Sets won',
    shots_on_target: 'Shots on target', shots_on_goal: 'Shots on goal', damage: 'Damage', healing: 'Healing'
  };
  const mapFlags = {high_round: 'Long map', overtime: 'Overtime', blowout: 'Blowout'};
  const flagKeys = Object.keys(mapFlags);
  const flagHints = {
    cs2: {high_round: '24+ rounds on a selected map', blowout: 'Margin of 8+ rounds on a selected map'},
    valorant: {
      high_round: '24+ rounds on a selected map',
      overtime: 'More than 24 rounds on a selected map',
      blowout: '18 or fewer rounds on a selected map'
    },
    cod: {
      high_round: '10+ rounds on a selected Search & Destroy map',
      blowout: '7 or fewer rounds on a selected Search & Destroy map'
    }
  };
  const categoryLabels = {
    lan: 'Location', best_of: 'Format', maps_won: 'Maps won', maps_played: 'Maps played',
    maps: 'Maps', modes: 'Game mode', map_side: 'Game side',
    ...mapFlags, result: 'Result', map_one: 'Map 1 result', home: 'Venue',
    opponent: 'Opponent', team: 'Team', event: 'Event', season: 'Season', role: 'Role',
    champion: 'Champion', hero: 'Hero', agent: 'Agent', surface: 'Surface', handedness: 'Handedness',
    starter: 'Starting lineup', roof: 'Roof', with_teammates: 'With teammate', without_teammates: 'Without teammate',
    opponent_handedness: 'Opponent handedness', odds: 'Odds band'
  };
  function categories(g, k) {
    if (k === 'maps') return unique(list(g.maps).map(mapName));
    if (k === 'modes') {
      if (!isList(g.modes) || g.modes.some(m => !plain(m)) || (isList(g.maps) && g.maps.length !== g.modes.length)) return [];
      return unique(g.modes.map(plain));
    }
    if (k === 'map_side') {
      // Never convert a mixed series into a single-side observation.
      const sides = isList(g.map_sides) ? g.map_sides : [g.map_side];
      if (!sides.every(x => x === 'Blue' || x === 'Red')
          || (isList(g.map_sides) && isList(g.map_details) && g.map_sides.length !== g.map_details.length)
          || (g.map_side != null && sides.some(x => x !== g.map_side))) return [];
      return unique(sides).length === 1 ? [sides[0]] : ['Both sides'];
    }
    if (k === 'best_of') return num(g.best_of) ? ['Bo' + g.best_of] : [];
    if (k === 'lan') return list(bool(g.lan, 'LAN', 'Online'));
    if (k === 'home') return list(bool(g.home, 'Home', 'Away'));
    if (k === 'starter') return list(bool(g.starter, 'Starter', 'Bench'));
    if (flagKeys.includes(k)) return list(bool(g[k], 'Yes', 'No'));
    if (k === 'result') return list(({W: 'Win', L: 'Loss', D: 'Draw'})[g.result]);
    if (k === 'map_one') {
      // A series winner or a kill advantage does not identify who won map 1.
      const first = Array.isArray(g.map_details) ? g.map_details.filter(m => m?.n === 1) : [];
      return first.length === 1 ? list(bool(first[0].won, 'Win', 'Loss')) : [];
    }
    if (k === 'odds') return list(oddsLabels[bucket(g.win_pct)]);
    if (k === 'champion') return list(g.champs || g.champion);
    if (k === 'hero') return list(g.heroes || g.hero);
    if (k === 'agent') return list(g.agents || g.agent);
    return list(g[k]);
  }
  function numberAt(g, key) {
    const v = key.startsWith('stats.') ? g.stats?.[key.slice(6)] : g[key];
    return num(v) && (!['win_pct', 'stats.possession', 'stats.opponent_possession'].includes(key) || validPct(v)) ? v : null;
  }
  function fieldsFor(c) {
    const rows = c.rows, fields = new Map();
    for (const [key, title] of Object.entries(categoryLabels)) {
      if ((key === 'modes' && c.r.sport !== 'cod') || (key === 'map_side' && c.r.sport !== 'lol')) continue;
      const label = ['lol', 'dota'].includes(c.r.sport) ? title.replace(/^Map/, 'Game') : title;
      const counts = new Map();
      for (const g of rows) for (const v of unique(categories(g, key))) counts.set(v, (counts.get(v) || 0) + 1);
      if (!counts.size) continue;
      const values = [...counts.keys()].sort((a, b) => key === 'odds' ? oddsLabels.indexOf(a) - oddsLabels.indexOf(b)
        : a.localeCompare(b, 'en', {numeric: true}));
      fields.set(key, {key, label, counts, values});
    }
    const statKeys = unique(rows.flatMap(g => Object.keys(g.stats || {}))).filter(k => /^[a-z][a-z0-9_]{0,48}$/.test(k));
    const keys = ['opponent_rank', 'rounds', 'win_pct', 'share_pct', 'finish', 'value']
      .concat(statKeys.filter(k => !['opponent_rank', 'rounds', 'win_pct', 'share_pct', 'finish'].includes(k)).map(k => 'stats.' + k));
    for (const key of keys) {
      const raw = key.replace(/^stats\./, ''), values = rows.map(g => numberAt(g, key)).filter(num).sort((a, b) => a - b);
      if (!values.length || (key.startsWith('stats.') && rows.every(g => numberAt(g, key) === g.value))) continue;
      const label = key === 'value' ? c.stat || 'Result value' : numericLabels[raw] || fieldTitle(raw);
      fields.set(key, {key, label, values, min: values[0], max: values[values.length - 1], numeric: true});
    }
    return fields;
  }
  /* Missing context is never a negative flag, a zero or a match. Categories are
     OR within a group, AND between groups. Map selections require all named maps. */
  function filterRows(c, filters) {
    const tests = Object.entries(filters).map(([key, selected]) => {
      const f = c.fields.get(key);
      if (!f || !isList(selected)) return () => false;
      if (f.numeric) return g => {
        const v = numberAt(g, key);
        return num(v) && v >= selected[0] && v <= selected[1];
      };
      return g => {
        const values = categories(g, key);
        return ['maps', 'with_teammates', 'without_teammates'].includes(key) ? selected.every(v => values.includes(v)) : selected.some(v => values.includes(v));
      };
    });
    return tests.length ? c.rows.filter(g => tests.every(test => test(g))) : c.rows;
  }
  function tonight(c) {
    const t = c.research?.tonight || {}, out = {};
    for (const k of ['lan', 'best_of', 'maps', 'home', 'surface', 'handedness', 'opponent_handedness', 'role', 'starter', 'roof']) {
      const v = categories(t, k);
      if (c.fields.has(k) && v.length) out[k] = v;
    }
    const band = num(t.opponent_rank) && rankBand(t.opponent_rank);
    if (band && c.fields.has('opponent_rank')) out.opponent_rank = band;
    if (!keyCount(out) && c.fields.has('odds')) {
      const label = oddsLabels[bucket(tonightOdds(c))];
      if (label) out.odds = [label];
    }
    return out;
  }
  function tonightOdds(c) { return validPct(c.context?.tonight?.win_pct) ? c.context.tonight.win_pct : null; }
  function researchContext(c, feed) {
    if (!c.research) return null;
    const r = c.r, t = {...c.research.tonight};
    const start = Math.min(Date.parse(r.event.start_utc || ''), Date.parse(r.event.lock_utc || r.event.start_utc || ''));
    const now = Date.now() + (feed?.served && feed?.at ? feed.served - feed.at : c.timeOffset || 0);
    let until = Math.min(start, Date.parse(t.odds_expires_at || ''));
    if (!(now < until && validPct(t.win_pct) && (r.sport !== 'cs2' || !t.odds_seen_at || Date.parse(t.odds_seen_at) <= now))) {
      for (const key of ['win_pct', 'opponent_pct', 'draw_pct', 'market_quotes', 'odds_source', 'odds_kind', 'odds_expires_at']) delete t[key];
    }
    /* The shared event quote may arrive after the supplemental document. Resolve
       both team names and include the draw when removing a bookmaker's margin. */
    const metrics = window.ScoutMetrics, row = feed?.doc?.events?.[r.event.id];
    const price = metrics && feed?.doc?.sport === r.sport && now < start ? metrics.price(row, now) : null;
    const team = r.player.team || (r.sport === 'tennis' && r.player.name);
    if (price && plain(price.source) && Date.parse(price.at) <= now
        && (!validPct(t.win_pct) || !t.odds_seen_at || Date.parse(price.at) >= Date.parse(t.odds_seen_at))
        && team && price.teams.includes(team) && Array.isArray(r.event.teams)
        && r.event.teams.length === 2 && price.teams.every(name => r.event.teams.includes(name))) {
      const i = price.teams.indexOf(team);
      until = Math.min(start, Date.parse(price.until));
      const probs = price.kind === 'chance' ? price.quotes : price.ps;
      t.win_pct = 100 * probs[i];
      if (probs.length === 3) {
        t.opponent_pct = 100 * probs[1 - i];
        t.draw_pct = 100 * probs[2];
        t.market_quotes = {team: price.quotes[i], opponent: price.quotes[1 - i], draw: price.quotes[2]};
      } else {
        delete t.draw_pct; delete t.market_quotes;
        // A late team quote can replace both halves of the original price.
        // Do not pair either selection with a stale or differently named rival.
        if (r.player.opponent && price.teams[1-i] === r.player.opponent) t.opponent_pct = 100 * probs[1-i];
        else delete t.opponent_pct;
      }
      t.odds_source = price.source;
      t.odds_seen_at = price.at;
      t.odds_kind = price.kind;
      t.odds_expires_at = new Date(until).toISOString();
    }
    if (validPct(t.win_pct) && until - now < 2147483647 && c.expiresAt !== until) {
      clearTimeout(c.expiry);
      c.expiresAt = until;
      c.expiry = setTimeout(() => { if (selected(c)) c.redraw(); }, until - now + 25);
    }
    return {...c.research, tonight: t};
  }
  function caption(c, key, vals) {
    const f = c.fields.get(key);
    const text = f?.numeric ? vals[0] === vals[1] ? String(vals[0]) : vals.join('–') : vals.join(key === 'maps' ? ' + ' : ', ');
    const likely = key === 'maps' && c.r.sport === 'cs2' && categories(c.research?.tonight || {}, key).join(' + ') === text;
    return (likely ? 'Projected maps' : f?.label || fieldTitle(key)) + ' · ' + text;
  }
  function identity(r) {
    return {sport: r.sport, book: r.offer.platform, id: r.offer.offer_id, revision: r.offer.revision,
      stat: r.market.stat, period: r.market.period, player: r.player.key, event_id: r.event.id,
      ...(r.history_until == null ? {} : {history_until: r.history_until})};
  }
  let active = null;
  function selected(c) {
    const h = c.box.querySelector(':scope > .h-card-head');
    return active === c && c.historyUntil === c.r.history_until && c.box.isConnected && c.box.dataset.id === c.id && h?.__v3Card?.doc === c.doc;
  }
  function release() {
    const c = active;
    active = null;
    if (!c) return;
    c.controller?.abort();
    c.chartResize?.disconnect();
    c.logResize?.disconnect();
    clearTimeout(c.timer);
    clearTimeout(c.expiry);
    cancelEstimate(c);
    clearTimeout(c.estimateExpiry);
    if (c.dialog) { c.dialog.close(); c.dialog.remove(); }
  }
  function safeSeries(rows) {
    return Array.isArray(rows) && rows.every(g => g && num(g.value) && typeof g.date === 'string' && /^\d{4}-\d\d-\d\d/.test(g.date)
      && (g.opponent == null || typeof g.opponent === 'string')
      && ['maps', 'champs', 'heroes', 'agents'].every(k => g[k] == null || (Array.isArray(g[k]) && g[k].every(v => v == null || typeof v === 'string')))
      && (g.values == null || (Array.isArray(g.values) && g.values.every(v => v == null || num(v))))
      && (g.map_details == null || (Array.isArray(g.map_details) && g.map_details.every(d => d && typeof d === 'object'))));
  }
  function populate(c) {
    const data = c.research, hist = c.doc.history || {}, original = c.r.history || {};
    /* Sort a copy only. Preserve source order for same-date appearances. */
    c.rows = isList(data?.series) ? data.series.slice().sort((a, b) => b.date.localeCompare(a.date)) : c.source;
    /* The optional feed is deliberately small. Keep a card-only workload or
       map split for the inspector only on an unambiguous, exact result. */
    if (c.rows !== c.source && c.source.some(g => g.splits || g.volume)) {
      c.rows = c.rows.map(g => {
        const saved = c.source.filter(row => row.date === g.date && row.opponent === g.opponent && row.value === g.value
          && (!row.team || !g.team || row.team === g.team));
        return saved.length === 1 ? {...saved[0], ...g} : g;
      });
    }
    /* a past meeting can carry the feed's other spelling of tonight's opponent: the card shows one (the server names them, TEN-2) */
    const spelled = isList(c.r.player.opponent_names) ? c.r.player.opponent_names : [];
    if (spelled.length) c.rows = c.rows.map(g => spelled.includes(g.opponent) ? {...g, opponent: c.r.player.opponent} : g);
    c.fields = fieldsFor(c);
    const scope = hist.scope || original.scope;
    const settles = h => c.r.sport === 'soccer' && c.r.market.period === 'full_game' && h?.settles_line === true;   /* the server's word: no extra time in this match */
    c.comparable = (data?.comparable !== false || settles(data)) && [[hist.scope, hist], [original.scope, original], [data?.history_scope, data]]
      .every(([s, h]) => !s || s === c.r.market.period || s === 'regulation' && settles(h));
    c.scope = hist.scope_label || original.scope_label || (c.comparable ? c.period : fieldTitle(plain(data?.history_scope) || scope || ''));
  }
  /* cardswitch-1223: a prop the member comes back to within two minutes shows its research at once and asks the server nothing */
  const kept = new Map(), KEEP_MS = 120000, SWITCH = document.documentElement.getAttribute('data-pg-switch') === '1';
  const researchQuery = e => String(new URLSearchParams({sport: e.sport, book: e.book, id: e.id, rev: e.revision}));
  /* speed-1222 (SCOUT_FAST_PAGES): the tap sends this beside the card's own request (the server reads the same line for both, once).
     One at a time; load() takes it only for exactly the same line and revision, and checks its answer as before. */
  const send = window.fetch;
  let asked = null;
  function ask(r) {
    if (window.scoutFast !== true || typeof send !== 'function') return;
    const e = r && r.offer && r.market && r.player && r.event ? identity(r) : null;
    if (!e || !Object.values(e).every(v => v != null && v !== '')) return;
    const query = researchQuery(e), same = JSON.stringify(e) + ']';
    if ([...kept].some(([k, v]) => k.endsWith(same) && Date.now() - v.at < KEEP_MS)) return;      /* load() shows what it kept */
    if (asked && asked.query === query && Date.now() - asked.at < 10000) return;
    if (asked) asked.controller.abort();
    const controller = new AbortController(), mine = asked = {query, controller, at: Date.now()};
    mine.answer = send.call(window, '/api/upgrade/player-research?' + query, {credentials: 'same-origin', cache: 'no-store', signal: controller.signal})
      .then(res => { mine.received = Date.now(); return res; });
    mine.answer.catch(() => { if (asked === mine) asked = null; });
  }
  document.addEventListener('scout-card-ask', e => { try { ask(e.detail.record); } catch (_) { /* load() asks itself */ } });
  function taken(query) {
    const a = asked;
    if (!a || a.query !== query || Date.now() - a.at >= 10000) return null;
    asked = null;
    return a;
  }
  async function load(c) {
    if (c.researchState === 'loading' || !selected(c)) return;
    const expected = identity(c.r);
    const slot = JSON.stringify([c.head.__v3Card?.member, expected]), had = SWITCH && kept.get(slot);
    if (had && Date.now() - had.at < KEEP_MS) {
      c.research = had.data; c.timeOffset = had.offset; c.researchState = had.state; populate(c);
      return;
    }
    if (!c.fetch || !Object.values(expected).every(v => v != null && v !== '')) return;
    const query = researchQuery(expected), early = taken(query);
    const controller = early ? early.controller : new AbortController();
    c.controller = controller;
    c.researchState = 'loading';
    c.timer = setTimeout(() => controller.abort(), 15000);
    try {
      const res = early ? await early.answer : await c.fetch.call(window, '/api/upgrade/player-research?' + query, {
        credentials: 'same-origin', cache: 'no-store', signal: controller.signal
      });
      if (!res.ok) throw new Error('unavailable');
      const served = Date.parse(res.headers.get('X-Served-At') || '');
      if (num(served)) c.timeOffset = served - (early?.received || Date.now());
      const data = await res.json();
      if (!selected(c)) return;
      if (!data?.identity || !Object.entries(expected).every(([k, v]) => data.identity[k] === (v ?? null))
          || (expected.sport === 'cs2' && data.source !== 'HLTV') || (data.series != null && !safeSeries(data.series))
          || (expected.sport === 'cs2' && data.series?.some(g => g.source && g.source !== 'HLTV'))
          || (data.comparable === true && data.history_scope && data.history_scope !== expected.period)) {
        throw new Error('wrong research');
      }
      c.research = data;
      c.researchState = isList(data.series) || keyCount(data.matchup || {}) || keyCount(data.details || {}) || data.past ? 'ready' : 'empty';
      if (SWITCH) { kept.delete(slot); kept.set(slot, {data, at: Date.now(), offset: c.timeOffset, state: c.researchState}); while (kept.size > 12) kept.delete(kept.keys().next().value); }
      populate(c);
    } catch (_) {
      if (!selected(c)) return;
      c.research = null;
      c.researchState = 'error';
      populate(c);
    } finally {
      clearTimeout(c.timer);
    }
    /* Never carry an index across a longer or differently ordered result set.
       Keep a tapped bar only when its game can be uniquely identified. */
    const old = c.filtered?.[c.selectedIndex];
    const matches = old && old.date && old.opponent ? filterRows(c, c.filters).map((g, index) =>
      g.date === old.date && g.opponent === old.opponent && g.value === old.value ? index : -1).filter(i => i >= 0) : [];
    adopt(c);
    c.context = researchContext(c, c.teamOdds);
    if (c.dialog?.open) refreshDialog(c);
    c.redraw(true, false, matches.length === 1 ? matches[0] : -1);
  }
  /* cardswitch-1223: the games the member picked (map, opponent, LAN) stay picked on the player's next prop when it has such games */
  function adopt(c) {
    if (!c.want) return;
    const w = Object.fromEntries(Object.entries(c.want).filter(([k]) => k !== 'value'));
    if (keyCount(w) && Object.keys(w).every(k => c.fields.has(k)) && filterRows(c, w).length) c.filters = w;
    else if (keyCount(w) && c.researchState === 'loading') return;
    c.want = null;
  }
  function prepare(opts) {
    // A held price may lose just its 1P log. Discard the old study and
    // inspector as well, even when the accepted card is the very same object.
    const retired = active && opts.doc === active.doc && active.historyUntil !== opts.r.history_until;
    if (!active || retired || opts.id !== active.id || opts.doc !== active.doc || opts.box !== active.box) {
      const old = active;
      release();
      const c = active = {...opts, historyUntil: opts.r.history_until, offeredLine: opts.line, research: null, researchState: 'empty', filters: {},
        sortKey: 'date', sortDir: -1, dialog: null};
      if (SWITCH && old && opts.card && old.card === opts.card) c.want = old.want || old.filters;
      populate(c);
      if (!retired) load(c);
      adopt(c);
    }
    const c = active;
    c.side = opts.side;
    c.head = opts.head;
    c.redraw = opts.redraw;
    c.selectedIndex = opts.selectedIndex;
    c.teamOdds = opts.teamOdds;
    c.context = researchContext(c, opts.teamOdds);
    c.filtered = filterRows(c, c.filters);
    c.changed = c.line !== c.offeredLine || !!keyCount(c.filters);
    if (!c.box.__v3SplitHandlers) {
      c.box.__v3SplitHandlers = true;
      c.box.addEventListener('click', handleClick);
      c.box.addEventListener('input', handleInput);
      c.box.addEventListener('change', e => { if (e.target.matches('[data-split-line]')) commitLine(e.target); });
      c.box.addEventListener('keydown', handleKey);
    }
    return c;
  }

  const button = (action, label, attrs = '') => '<button type="button" data-split-action="' + action + '" ' + attrs + '>' + label + '</button>';
  const icon = path => '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + path + '</svg>';
  const sliders = icon('<path d="M3 6h5m4 0h9M3 12h10m4 0h4M3 18h2m4 0h12"/><circle cx="10" cy="6" r="2"/><circle cx="15" cy="12" r="2"/><circle cx="7" cy="18" r="2"/>');
  const closeIcon = icon('<path d="m6 6 12 12M18 6 6 18"/>');
  const moon = icon('<path d="M20.5 14A9 9 0 0 1 10 3.5 9 9 0 1 0 20.5 14Z"/>');
  const bookmark = icon('<path d="M6 4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v17l-6-4-6 4Z"/>');
  const stepSize = c => Number.isInteger(c.offeredLine * 2) ? .5 : .1;
  function matchingOffer(c) {
    const r = c.r, offers = c.head.__v3Card?.offers;
    if (!isList(offers) || !c.comparable || !c.side || !r.event.id || !r.player.key || !r.market.stat || !r.market.period) return null;
    const now = Date.now() + (c.timeOffset || 0);
    /* No interpolation. An offered alternative belongs to its own book, period and
       side. A held, expired or missing number is never backfilled from a sibling. */
    const matches = offers.filter(other => {
      const s = other?.scout, o = other?.offer;
      return s && o && other.sport === r.sport && other.player?.key === r.player.key && other.event?.id === r.event.id
        && other.market?.stat === r.market.stat && other.market?.period === r.market.period
        && o.platform && o.offer_id && (num(o.line) || plain(o.line)) && +o.line === c.line
        && !(Date.parse(other.event.start_utc) <= now) && !(Date.parse(o.expires_at) <= now)
        && o[c.side]?.offered === true && s.side === c.side && !s.hold && !s.chance_withheld && !s.letter_held
        && s.offer_fact?.actionable !== false && !s.offer_fact?.chance_withheld && !s.rotation_split && !other.forecast_pending
        && num(s.p_side) && s.p_side >= 0 && s.p_side <= 1
        && !(other.sport === 'soccer' && o.platform === 'underdog' && (!o.over?.offered || !o.under?.offered))
        && !s.line_chance && !other.research_only && (!other.extra || other.extra.graded === true)
        && !['held', 'closed', 'removed', 'expired', 'unavailable'].includes(other.state?.kind)
        && typeof s.grade === 'string' && /^[ABCDF][+-]?$/.test(s.grade.trim());
    });
    return matches.find(o => o.offer.platform === r.offer.platform) || matches[0] || null;
  }
  /* Mirror upgrade.js printedChanceOf and chanceNote. A whole-number line may
     have a separate published probability excluding pushes. Never derive the
     opposite side, approximate a missing grade, or use a filtered frequency. */
  function offerChance(hit) {
    const s = hit.scout, shown = s.shown?.basis === 'excl_push' && num(s.shown.p_push) ? s.shown : null;
    const p = (shown || s)['p_' + s.side];
    if (!num(p) || p < 0 || p > 1 || (shown && (shown.p_push < 0 || shown.p_push > 1))) return '';
    const pct = v => (v * 100).toFixed(1) + '%';
    return ' · ' + pct(p) + (shown ? ' ' + (plain(shown.label) || 'excluding pushes') + ' · push ' + pct(shown.p_push) : '');
  }
  function gradeNote(c) {
    if (!c.comparable || c.line === c.offeredLine) return '';
    const hit = matchingOffer(c);
    let msg = 'No published grade for this side and line.';
    if (hit) {
      const type = plain(hit.market.line_type);
      const tag = (plain(hit.offer.platform_label) || hit.offer.platform) + (type && type !== 'standard' ? ' · ' + fieldTitle(type) : '');
      msg = 'Published offer · ' + tag + ' · ' + fieldTitle(hit.scout.side) + ' ' + c.line + ' · ' + hit.scout.grade + offerChance(hit);
    }
    return '<div class="v3s-offer" role="status"><span>' + esc(msg) + '</span>'
      + button('original', 'Reset to ' + esc(c.offeredLine)) + '</div>';
  }
  function sample(c, rows) {
    const counts = ['cs2','lol'].includes(c.r.sport) ? rows.map(g => g.split_maps || g.map_details?.length
      || (isList(g.maps) && g.maps.every(Boolean) ? g.maps.length : g.maps_played)) : [];
    const maps = counts.length && counts.every(n => Number.isInteger(n) && n > 0) ? counts.reduce((sum, n) => sum + n, 0) : null;
    const unit = c.r.sport === 'lol' ? 'game' : 'map';
    const small = (maps ?? rows.length) < 8;
    return rows.length && small ? '<span class="v3s-thin">Small sample · ' + (maps != null ? maps + ' ' + unit + (maps === 1 ? '' : 's')
      : rows.length + ' ' + (rows.length === 1 ? ({games: 'game', matches: 'match', series: 'series'})[c.unit] : c.unit)) + '</span>' : '';
  }
  function rates(c, rows) {
    if (!c.comparable || c.line == null || !rows.length) return '';
    const past = V.playerStudy?.readout?.(c, rows);
    if (past != null) return past;
    const decided = rows.filter(g => g.value !== c.line);
    const hits = decided.filter(g => c.side === 'under' ? g.value < c.line : g.value > c.line);
    const label = c.side === 'under' ? 'Under' : 'Over';
    return decided.length ? '<span>' + (c.research?.split_market ? 'Past · ' : '') + label + ' ' + esc(c.line) + ' · <b>' + one(100 * hits.length / decided.length)
      + '%</b> (' + hits.length + '/' + decided.length + ')</span>' : '<span>All pushes</span>';
  }
  function cancelEstimate(c) {
    if (!c.requestedEstimate) return;
    clearTimeout(c.requestedEstimate.debounce);
    c.requestedEstimate.controller.abort();
    c.requestedEstimate = null;
  }
  function updateEstimate(c, draftRows) {
    if (!plain(c.research?.split_market) || !['cs2', 'lol'].includes(c.r.sport)) return;
    requestEstimate(c, draftRows);
  }
  /* A verified distribution read is a separate, read-only answer. The server
     selects its own records by ID. Neither values nor client probabilities go
     into the request, and no answer can write the card, offer, or slip. */
  const probability = v => num(v) && v >= 0 && v <= 1;
  const percent = p => (100 * p).toFixed(1) + '%';
  const sameNumber = (a, b, distance) => num(a) && num(b) && Math.abs(a - b) <= distance + 1e-9;
  function officialOf(c) {
    const r = c.r, s = r.scout || {}, o = r.offer, side = s.side;
    const now = Date.now() + (c.timeOffset || 0);
    const expiry = Math.min(...[r.event.start_utc, r.event.lock_utc, o.expires_at].filter(Boolean).map(v => Date.parse(v)));
    if (!c.head.__v3Card?.member || !c.comparable || !(now < expiry) || !num(c.offeredLine)
        || !num(expiry) || (r.event.status && r.event.status !== 'scheduled')
        || !['over','under'].includes(side) || c.side !== side || o.over?.offered !== true || o.under?.offered !== true
        || s.hold || s.letter_held || s.chance_withheld || s.offer_fact?.actionable === false || s.offer_fact?.chance_withheld
        || s.rotation_split || s.line_chance || r.forecast_pending || r.research_only || (r.extra && r.extra.graded !== true)
        || ['held','closed','removed','expired','unavailable'].includes(r.state?.kind)) return null;
    const shown = s.shown?.basis === 'excl_push' && probability(s.shown.p_push) ? s.shown : s;
    const chance = shown['p_' + side], printed = c.box.querySelector('#hub-decision .h-dec-chance>b');
    if (!probability(chance) || !probability(s.p_side) || !printed?.getClientRects().length || printed.textContent.trim() !== percent(chance)) return null;
    const gradeCell = printed.parentElement.querySelector('.h-dec-pick .h-grade,.h-dec-pick .h-grade-text,.v3p-lean');
    const unitCell = printed.parentElement.querySelector('.v3p-sk>b');
    const grade = gradeCell?.getClientRects().length ? gradeCell.textContent.trim() : '';
    const units = unitCell?.getClientRects().length ? unitCell.textContent.trim() : '';
    const published = [/^([ABCDF][+-]?|Lean(?: Over| Under)?)$/i.test(grade) ? grade : '',
      /^\d+(?:\.\d+)?U$/.test(units) ? units : ''].filter(Boolean).join(' · ');
    return {side, chance, published, expiry, line: c.offeredLine, excludesPush: shown !== s};
  }
  function verifyEstimate(req, result) {
    const x = result?.split_chance, expected = req.identity, rows = req.rows, ids = req.ids;
    if (!result?.identity || !Object.keys(expected).every(k => result.identity[k] === expected[k])
        || result.market !== req.market || result.line !== req.line || result.n !== rows.length
        || !Array.isArray(result.ids) || result.ids.length !== ids.length || new Set(result.ids).size !== ids.length
        || !ids.every(id => result.ids.includes(id)) || result.maps !== req.maps || result.thin !== false) return '';
    const ordered = rows.map(g => g.value).sort((a, b) => a - b), middle = Math.floor(rows.length / 2);
    const median = rows.length % 2 ? ordered[middle] : (ordered[middle] + ordered[middle - 1]) / 2;
    if (result.over !== ordered.filter(v => v > req.line).length || result.under !== ordered.filter(v => v < req.line).length
        || result.push !== ordered.filter(v => v === req.line).length || !sameNumber(result.avg, avg(ordered), .0005)
        || !sameNumber(result.median, median, .0005)) return '';
    if (x?.available === false) return '<small>' + esc(plain(x.reason).slice(0, 170) || 'No estimate for this sample.') + '</small>';
    const official = x?.official, at = official?.at_this_line;
    if (x?.available !== true || x.thin !== false || x.maps !== req.maps || x.line !== req.line
        || !['over', 'under'].includes(x.side) || ![x.p_side, x.p_over, x.p_under, x.p_push].every(probability)
        || x.p_side !== x['p_' + x.side] || !num(x.projection) || x.projection < 0
        || !sameNumber(x.p_over + x.p_under + (req.identity.sport === 'lol' ? x.p_push : 0), 1, .0012)
        || official?.line !== req.official.line || official.side !== req.official.side
        || !sameNumber(official.p_side, req.official.chance, .0005)) return '';
    /* On the full sample only a read which reproduces the published base
       distribution at the requested line is accepted. */
    if (req.full) {
      const ref = req.line === req.official.line ? official : at;
      if (!ref || ref.side !== x.side || !sameNumber(ref.p_side, x.p_side, .0005)) return '';
    }
    const scoped = !req.full, label = scoped ? 'Sample estimate' : 'Test line estimate';
    const facts = scoped ? req.maps + ' ' + req.unit + ' · ' + ids.length + ' series · Sample projection\u00a0' + one(x.projection)
      : 'Original model at the test line';
    const pushes = x.p_push > 0 ? ' · Push ' + percent(x.p_push) + (req.identity.sport === 'cs2' ? ' excluded' : '') : '';
    return '<div class="v3s-verified' + (scoped ? ' is-sample' : '') + '"><b>' + percent(x.p_side) + '</b>'
      + '<div><strong>' + label + ' · ' + fieldTitle(x.side) + ' ' + esc(req.line) + '</strong>'
      + '<small>' + esc(facts + pushes) + '</small></div></div>';
  }
  async function fetchEstimate(c, req) {
    if (!selected(c) || c.requestedEstimate !== req || !officialOf(c)) return;
    const timeout = setTimeout(() => req.controller.abort(), 10000);
    try {
      const res = await c.fetch.call(window, '/api/upgrade/player-split?' + req.query, {
        credentials: 'same-origin', cache: 'no-store', signal: req.controller.signal
      });
      if (!res.ok) throw new Error('unavailable');
      const result = await res.json();
      req.content = verifyEstimate(req, result);
    } catch (_) {
      req.content = '';
    } finally {
      clearTimeout(timeout);
    }
    if (!selected(c) || c.requestedEstimate !== req || req.line !== c.line) return;
    req.content ||= '<small>The selected results could not be verified for an estimate.</small>';
    req.loaded = Date.now();
    updateEstimate(c);
  }
  function requestEstimate(c, draftRows) {
    const draft = !!draftRows || c.dialog?.open;
    const box = draft ? c.dialog.querySelector('[data-split-estimate=preview]') : c.box.querySelector('.v3s-tools [data-split-estimate=chart]');
    if (!box || !selected(c) || (!draft && c.box.dataset.v3tab !== 'results')) { cancelEstimate(c); return; }
    const official = officialOf(c), filters = draft ? c.draft : c.filters;
    const rows = draftRows || (draft ? filterRows(c, c.draft) : c.shown || []);
    const fixed = official && draft ? '<div class="v3s-official">Official · ' + fieldTitle(official.side) + ' ' + esc(official.line)
      + ' <strong>' + percent(official.chance) + '</strong>' + (official.published ? ' · ' + esc(official.published) : '')
      + (official.excludesPush ? ' · Excludes pushes' : '') + '</div>' : '';
    const paint = content => {
      const html = fixed + content;
      if (box.__estimate !== html) { box.innerHTML = html; box.__estimate = html; }
    };
    const stop = message => { cancelEstimate(c); paint(message ? '<small>' + esc(message) + '</small>' : ''); };
    const filtered = !!keyCount(filters);
    if (!official || !rows.length || (!filtered && c.line === c.offeredLine)) return stop('');
    if (draft && c.drag) return stop('Release the slider to check this sample.');
    /* A stepper without a split reads the whole saved distribution. After
       filtering, an explicit L5/L10/etc. selection must also narrow the IDs. */
    const sample = filtered ? rows : c.rows, ids = sample.map(g => g.research_id);
    if (!num(c.line) || c.line < 0 || c.line > 1000 || !/^\d{1,4}(?:\.\d{1,5})?$/.test(String(c.line))) return stop('This test line has no verified estimate.');
    if (!verifiedScope(c)) return stop('These results do not have a verified sample.');
    const maps = sample.reduce((n, g) => n + g.split_maps, 0), unit = c.r.sport === 'lol' ? 'games' : 'maps';
    if (maps < 8) return stop(maps + ' ' + (maps === 1 ? unit.slice(0, -1) : unit) + ' · An estimate needs at least 8 ' + unit + '.');
    const id = identity(c.r);
    const query = new URLSearchParams({sport: id.sport, book: id.book, id: id.id, rev: id.revision, line: c.line, ids: ids.join(',')}).toString();
    const prev = c.requestedEstimate;
    if (!prev || prev.query !== query || prev.official.chance !== official.chance || prev.official.side !== official.side
        || (prev.loaded && Date.now() - prev.loaded > 120000)) {
      cancelEstimate(c);
      const req = c.requestedEstimate = {query, ids, maps, unit, line: c.line, rows: sample, full: sample.length === c.rows.length,
        identity: id, market: c.research.split_market, official, controller: new AbortController()};
      req.debounce = setTimeout(() => fetchEstimate(c, req), 400);
      clearTimeout(c.estimateExpiry);
      const remaining = official.expiry - Date.now() - (c.timeOffset || 0);
      if (remaining <= 2147483600) c.estimateExpiry = setTimeout(() => {
        if (selected(c)) updateEstimate(c);
      }, remaining + 50);
    }
    paint(c.requestedEstimate.content || '<small>Checking the selected results…</small>');
  }
  function verifiedScope(c) {
    const raw = c.research.series, stat = c.r.market.stat;
    const scope = ({map1: '1', maps12: '12', maps13: '123'})[c.r.market.period];
    if (!scope || c.research.split_market !== stat + ':' + scope || !isList(raw) || raw.length > 150 || raw.length !== c.rows.length) return false;
    const prefix = plain(raw[0].research_id).split('.')[0];
    if (!/^[0-9a-f]{14}$/.test(prefix)) return false;
    return raw.every((g, i) => {
      const maps = g.split_maps, details = g.map_details;
      return g.research_id === prefix + '.' + i && (maps === scope.length
          || (c.r.sport === 'lol' && scope === '123' && maps === 2 && g.best_of === 3))
        && isList(details) && details.length === maps && (!isList(g.values) || g.values.length === maps)
        && details.every((d, n) => d.n === n + 1 && Number.isInteger(d[stat]) && d[stat] >= 0)
        && details.reduce((sum, d) => sum + d[stat], 0) === g.value;
    });
  }
  // The research sample can be shorter than the saved season or the
  // forecast sample. Only date the rows actually available in this chart.
  function sampleSince(c) {
    if (c.r.sport !== 'cs2' || !isList(c.research?.series) || !c.rows.length) return '';
    const day = plain(c.rows[c.rows.length - 1].date).slice(0, 10);
    const stamp = Date.parse(day + 'T00:00:00Z');
    return num(stamp) && new Date(stamp).toISOString().slice(0, 10) === day ? 'since ' + niceDay(day) : '';
  }
  // A core can change organizations. Name a prior team only for verified
  // roster meetings with enough distinct players from the current core.
  function priorTeams(hh) {
    if (!plain(hh?.opponent) || !isList(hh?.core?.players) || !isList(hh.series)) return '';
    const players = new Set(hh.core.players.map(plain).filter(Boolean));
    const minimum = Math.max(3, Number.isInteger(hh.core.min) ? hh.core.min : 3);
    const names = unique(hh.series.filter(g => g?.via === 'roster' && isList(g.faced)
      && unique(g.faced.map(plain).filter(name => players.has(name))).length >= minimum)
      .map(g => plain(g.opponent)).filter(name => name && name.toLowerCase() !== hh.opponent.trim().toLowerCase()));
    return names.length ? 'Faced ' + minimum + '+ of ' + hh.opponent + '’s current players when they played as ' + names.join(', ') + '.' : '';
  }
  function controls(c, shown) {
    c.shown = shown;
    const count = keyCount(c.filters), preset = tonight(c), since = sampleSince(c);
    const top = button('open', sliders + 'Splits' + (count ? ' · ' + count : ''), 'aria-haspopup="dialog" class="v3s-filter" aria-label="Split filters' + (count ? ' · ' + count + ' active' : '') + '"')
      + (keyCount(preset) ? button('tonight', moon + 'Tonight', 'aria-label="Tonight’s setting" title="' + esc(Object.entries(preset).map(([k, vs]) => caption(c, k, vs)).join(', ')) + '"') : '');
    const stepper = !c.comparable || c.line == null || c.offeredLine < 0 ? '' : '<div class="v3s-step" role="group" aria-label="Test a line">'
      + button('lower', '−', 'aria-label="Lower test line" ' + (c.line < stepSize(c) ? 'disabled' : ''))
      + '<label><span>Test line</span><input type="number" inputmode="decimal" aria-label="Test line" data-split-line min="0" step="any" value="' + esc(c.line) + '"></label>'
      + button('raise', '+', 'aria-label="Raise test line"') + '</div>';
    const chips = Object.entries(c.filters).map(([k, vs]) => {
      const title = caption(c, k, vs);
      return button('remove', '<span>' + esc(title) + '</span>' + closeIcon, 'data-field="' + esc(k) + '" aria-label="Remove ' + esc(title) + '"');
    }).join('');
    const note = !c.comparable ? '<p class="v3s-scope">' + (c.r.sport === 'soccer' && /regulation/i.test(c.scope)
      ? 'Regulation time only. The offered line covers a different period.'
      : esc(c.scope || 'History') + ' covers a different period from this offer.') + '</p>' : '';
    return '<section class="v3s-tools v3s" aria-label="Explore past results">'
      + '<div class="v3s-row">' + top + stepper + '</div>' + gradeNote(c) + note
      + (c.researchState === 'loading' ? '<span class="v3s-sr" role="status">Loading additional split fields</span>' : '')
      + (c.researchState === 'error' ? '<div class="v3s-more">Extra context unavailable.' + button('retry', 'Retry') + '</div>' : '')
      + (chips ? '<div class="v3s-chips">' + chips + button('clear', 'Clear all') + '</div>' : '')
      + '<div class="v3s-readout" aria-live="polite"><span class="v3s-count">' + (count ? '<b>' + c.filtered.length + ' of ' + c.rows.length + '</b> ' + esc(c.unit) + ' match'
        + (shown.length < c.filtered.length ? ' · Last ' + shown.length : '') : 'Last ' + shown.length + ' of ' + c.rows.length)
      + (since ? ' · All ' + esc(since) : '') + '</span>' + rates(c, shown) + sample(c, shown) + '</div>'
      + '<div class="v3s-estimate" data-split-estimate="chart" aria-live="polite"></div></section>';
  }
  function segments(g) {
    if (!isList(g.maps) || g.maps.length < 2 || !isList(g.values) || g.maps.length !== g.values.length || !(g.value > 0)
        || !g.values.every(x => num(x) && x >= 0) || Math.abs(g.values.reduce((a, b) => a + b, 0) - g.value) > 1e-6) return null;
    const names = g.maps.map((m, i) => 'M' + (i + 1) + (mapName(m) ? ' ' + mapName(m) : '') + ' · ' + g.values[i]);
    const html = g.values.map((x, i) => {
      if (!x) return '';
      const value = String(x), name = mapName(g.maps[i]);
      // The exact, full map label remains on the parent button and in its
      // detail row, including on bars too short or narrow for interior text.
      const tag = '<span class="v3s-slice' + (value.length > 2 ? ' is-wide' : '') + '"><strong>' + esc(value)
        + '</strong>' + (name ? '<span>' + esc(name) + '</span>' : '') + '</span>';
      return '<span class="v3s-part" style="height:' + (x * 100 / g.value).toFixed(4)
        + '%" title="' + esc(names[i]) + '" aria-hidden="true">' + tag + '</span>';
    }).join('');
    return {label: names.join(', '), html};
  }
  function flags(g) {
    return flagKeys.filter(k => g[k] === true).map(k => mapFlags[k]).join(' · ');
  }
  function compareLog(x, y, dir) {
    const missingX = x == null || x === '', missingY = y == null || y === '';
    if (missingX || missingY) return +missingX - +missingY;
    return dir * (num(x) && num(y) ? x - y : String(x).localeCompare(String(y), 'en', {numeric:true}));
  }
  function sortLog(c, key) {
    // Preserve the live scroll container, focus and chart. Replacing the
    // entire player card when sorting a long table can jump to its top in iOS.
    const table = c.logTable?.querySelector('table'), data = c.logData;
    const column = data?.used.find(([k]) => k === key);
    if (!table || !column || data.rows.length !== table.tBodies[0].rows.length) return;
    c.sortDir = c.sortKey === key ? -c.sortDir : (['date', 'value'].includes(key) ? -1 : 1);
    c.sortKey = key;
    const body = table.tBodies[0], get = column[2], dir = c.sortDir;
    const ordered = [...body.rows].map(row => ({row, i:+row.dataset.v3sRow, value:get(data.rows[+row.dataset.v3sRow])}));
    ordered.sort((a,b) => compareLog(a.value, b.value, dir) || a.i - b.i);
    body.replaceChildren(...ordered.map(x => x.row));
    [...table.tHead.rows[0].cells].forEach((cell, i) => {
      const [k, name] = data.used[i];
      if (k === key) cell.setAttribute('aria-sort', dir === 1 ? 'ascending' : 'descending');
      else cell.removeAttribute('aria-sort');
      cell.firstElementChild.textContent = name + (k === key ? (dir === 1 ? ' ↑' : ' ↓') : '');
    });
  }
  function log(c, rows, stat) {
    const columns = [
      ['date', 'Date', g => plain(g.date).slice(0, 10)],
      ['opponent', 'Opponent', g => g.opponent],
      ['value', stat || 'Value', g => g.value],
      ['at', 'At line', g => !c.comparable || c.line == null ? '' : g.value === c.line ? 'Push' : g.value > c.line ? 'Over' : 'Under'],
      ['flags', 'Flags', flags]
    ];
    const first = ['maps', 'opponent_rank', 'rounds', 'win_pct'];
    const byPriority = field => first.includes(field.key) ? first.indexOf(field.key) : first.length;
    for (const f of [...c.fields.values()].sort((a, b) => byPriority(a) - byPriority(b))) {
      const k = f.key;
      if (flagKeys.includes(k) || ['opponent', 'odds', 'value'].includes(k)) continue;
      if (k === 'maps') columns.push([k, f.label, g => (g.maps || []).map((m, i) => [mapName(m), num(g.values?.[i]) ? g.values[i] : ''].join(' ').trim()).join(' · ')]);
      else columns.push([k, f.label, f.numeric ? g => numberAt(g, k) : g => categories(g, k).join(', ')]);
    }
    const used = columns.filter(([, , get]) => rows.some(g => { const v = get(g); return v != null && v !== ''; }));
    const sort = used.find(([key]) => c.sortKey === key) || used[0];
    if (!sort) return '';
    const dir = sort[0] === c.sortKey ? c.sortDir : -1;
    c.logData = {rows, used};
    const ordered = rows.map((g, i) => ({g, i, value:sort[2](g)})).sort((a,b) => compareLog(a.value, b.value, dir) || a.i - b.i);
    const th = used.map(([k, name]) => '<th scope="col"' + (sort[0] === k ? ' aria-sort="' + (dir === 1 ? 'ascending' : 'descending') + '"' : '') + '>'
      + button('sort', esc(name) + (sort[0] === k ? (dir === 1 ? ' ↑' : ' ↓') : ''), 'data-field="' + esc(k) + '"') + '</th>').join('');
    const jump = '<label class="v3s-jump" hidden>Jump to column<select aria-label="Jump to game log column"><option value="">Choose a stat</option>'
      + used.map(([, name], i) => '<option value="' + i + '">' + esc(name) + '</option>').join('') + '</select></label>';
    return '<details class="v3p-c2__tbl v3s-log"><summary>Game log · ' + rows.length + (rows.length === 1 ? ' result' : ' results') + '</summary>' + jump
      + '<div class="v3p-c2__scroll" tabindex="0" role="region" aria-label="Sortable game log"><table><thead><tr>' + th + '</tr></thead><tbody>'
      + ordered.map(({g,i}) => '<tr data-v3s-row="' + i + '">' + used.map(([k, , get]) => {
        const v = get(g);
        /* the prop's own results keep what was recorded, as the bars do: 18.46 at 18.5 is an Under, never "18.5 Under" */
        const val = v == null || v === '' ? '—' : esc(num(v) ? k === 'value' ? +v.toFixed(2) : /(^|[._])(kd|kpr|rating)$/.test(k) ? two(v) : Number.isInteger(v) ? v : one(v) : k === 'date' ? niceDay(v) : v);
        return '<td class="sc-num">' + (k === 'at' ? '<span class="v3s-at is-' + v.toLowerCase() + '">' + val + '</span>' : val) + '</td>';
      }).join('') + '</tr>').join('') + '</tbody></table></div></details>';
  }
  function bindLog(c, table) {
    if (table === c.logTable) return;
    c.logTable = table;
    c.logResize?.disconnect();
    if (!table) return;
    const scroll = table.querySelector('.v3p-c2__scroll'), jump = table.querySelector('.v3s-jump');
    const picker = jump.querySelector('select'), columns = table.querySelectorAll('thead th');
    const update = () => {
      if (!table.open || !scroll.clientWidth) return;
      jump.hidden = scroll.scrollWidth <= scroll.clientWidth + 1;
      scroll.style.setProperty('--log-date', Math.ceil(columns[0].getBoundingClientRect().width) + 'px');
    };
    const show = (i, align) => {
      if (!columns[i]) return;
      if (i === 0) { scroll.scrollLeft = 0; return; }
      const cell = columns[i].getBoundingClientRect(), left = columns[0].getBoundingClientRect().right;
      if (align || cell.left < left || cell.right > scroll.getBoundingClientRect().right)
        scroll.scrollLeft += cell.left - left;
    };
    picker.addEventListener('change', () => {
      if (picker.value !== '') show(Number(picker.value), true);
      picker.value = '';
    });
    scroll.addEventListener('focusin', e => {
      const th = e.target.closest('th');
      if (th) show(th.cellIndex, false);
    });
    table.addEventListener('toggle', update);
    if (window.ResizeObserver) {
      c.logResize = new ResizeObserver(update);
      c.logResize.observe(scroll);
      c.logResize.observe(scroll.querySelector('table'));
    }
    update();
  }
  // The card can repaint on an offer update. Decorate each new plot only once.
  // Preserve the original button, accessible label and per-map contents.
  function preparePlot(c) {
    const plot = c.box.querySelector('.v3p-top2 .v3p-c2__plot');
    if (!plot || plot.hasAttribute('data-split-chart')) return;
    const bars = [...plot.querySelectorAll('[data-v3p-bar]')];
    if (!bars.length) return;
    plot.setAttribute('data-split-chart', '');
    const width = (selector, min, padding, digit = 7.6) => Math.max(min, ...[...plot.querySelectorAll(selector)].map(el =>
      Math.ceil([...el.textContent].reduce((w, ch) => w + (ch === '.' ? 3.5 : digit), padding))));
    const axis = width('.v3p-c2__axis span', 24, 7);
    /* Grader's own bar stands between the newest game and the line's label, in a column of its own: no game, never counted as one */
    if (plot.clientWidth && plot.clientWidth < 260) {   /* a phone under 360px: the games need all of the room, and the number is said above */
      plot.querySelector('.v3p-c2__proj')?.remove();
      plot.classList.remove('has-proj');
    }
    const proj = width('.v3p-c2__proj b', 0, 3, 6.7);
    const line = width('.v3p-c2__line em', 0, proj ? 32 : 36);
    /* "slide" (ui_v3.py LAUNCH): ten games stand side by side on every phone from 375px, so the finger reaches each one without a swipe */
    const ten = / slide /.test(' ' + (document.documentElement.dataset.launch || '') + ' ') ? (proj ? 18 : 20) : 24;
    const step = width('[data-v3p-bar] b', bars.length > 10 ? (proj ? 34 : 36) : ten, 3, 6.7);
    plot.style.setProperty('--split-axis', axis + 'px');
    plot.style.setProperty('--split-line', line + 'px');
    if (proj) plot.style.setProperty('--split-proj', Math.max(proj, 40) + 'px');
    let scroll = plot.closest('.v3s-scroll');
    if (!scroll && (bars.length >= 7 || step > 34)) {
      scroll = document.createElement('div');
      scroll.className = 'v3s-scroll';
      plot.before(scroll);
      scroll.append(plot);
    }
    if (scroll) {
      scroll.__grid = {plot, step, line, axis, proj, n: bars.length, narrow: ten < 24};
      const range = document.createElement('div');
      range.className = 'v3s-window';
      range.hidden = true;
      range.setAttribute('aria-hidden','true');
      range.innerHTML = '<i><b></b></i><span> </span>';
      scroll.after(range);
      scroll.__grid.range = range;
      scroll.addEventListener('scroll', () => rangePosition(scroll), {passive:true});
      for (const tick of plot.querySelectorAll('.v3p-c2__axis span')) {
        const label = document.createElement('i');
        label.textContent = tick.textContent;
        tick.replaceChildren(label);
      }
      scroll.setAttribute('role','region');
      scroll.setAttribute('aria-label','Recent results, oldest on the left');
    }
    const detail = plot.closest('.v3p-c2')?.querySelector('.v3p-c2__detail');
    if (!detail || bars.length < 2) return;
    const nav = document.createElement('div');
    nav.className = 'v3s v3s-browse';
    const move = direction => button(direction,
      '<svg aria-hidden="true" width="18" height="18" viewBox="0 0 20 20" fill="none"><path d="'
      + (direction === 'older' ? 'M12.5 4 6.5 10l6 6' : 'M7.5 4l6 6-6 6')
      + '" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>');
    nav.innerHTML = move('older') + move('newer');
    detail.before(nav);
    nav.lastElementChild.before(detail);
    browseTargets(nav, bars);
  }
  function browseTargets(nav, bars) {
    const at = bars.findIndex(el => el.getAttribute('aria-pressed') === 'true');
    const set = (b, index, label) => {
      b.dataset.index = index;
      b.setAttribute('aria-disabled', String(index < 0 || index >= bars.length));
      b.setAttribute('aria-label', label + ' result');
    };
    set(nav.firstElementChild, at < 0 ? 0 : at - 1, at < 0 ? 'Oldest' : 'Older');
    set(nav.lastElementChild, at < 0 ? bars.length - 1 : at + 1, at < 0 ? 'Newest' : 'Newer');
  }
  // A game selected in the fantasy detail, on the chart or via the arrows must
  // also be the one we rematch if the full history arrives after the tap.
  function picked(box, index, bars) {
    V.researchCalls?.picked?.(box, bars);
    if (!active || active.box !== box || active.id !== box.dataset.id) return;
    active.selectedIndex = index;
    const nav = box.querySelector('.v3p-top2 .v3s-browse');
    if (nav) browseTargets(nav, bars);
    const chart = bars[0]?.closest('.v3s-scroll');
    if (chart?.__grid?.dates) {
      showSelectedDate(chart);
      rangePosition(chart);
    }
  }
  function rangePosition(chart) {
    const grid = chart.__grid, {n, range, visible, stride} = grid;
    if (range.hidden || !stride) return;
    const first = Math.max(0, Math.min(n - visible, Math.round(chart.scrollLeft / stride)));
    if (grid.first === first) return;
    grid.first = first;
    // A date may extend beyond its bar. Suppress labels for the two
    // off-screen neighbours rather than showing a clipped date at the edge.
    for (const [i, label] of grid.shownDates) {
      const visibility = i >= first && i < first + visible ? 'visible' : 'hidden';
      if (label.style.visibility !== visibility) label.style.visibility = visibility;
    }
    range.style.setProperty('--window-start', (100 * first / n) + '%');
    range.lastElementChild.firstChild.data = 'Swipe · ' + (first + 1) + '–' + (first + visible) + ' of ' + n;
  }
  // A chart tap moves the set of labelled dates. Reuse widths from layout
  // and avoid remeasuring bars when the selected result changes.
  function showSelectedDate(chart) {
    const grid = chart.__grid;
    if (!grid?.dates) return;
    const {dates, spacing, word, n, apart} = grid;
    const activeIndex = dates.findIndex(el => el.parentElement.getAttribute('aria-pressed') === 'true');
    const anchor = activeIndex < 0 ? n - 1 : activeIndex;
    grid.shownDates = [];
    grid.first = null;
    dates.forEach((el, i) => {
      const show = (anchor - i) % spacing === 0 && !(i === 0 && grid.hideFirst);
      if (show) grid.shownDates.push([i, el]);
      const visibility = show ? 'visible' : 'hidden';
      if (el.style.visibility !== visibility) el.style.visibility = visibility;
    });
    if (word) {
      const date = dates[n - 1];
      const separate = apart && date.style.visibility !== 'hidden';
      date.style.translate = separate ? -apart / 2 + 'px' : '';
      word.style.translate = separate ? apart / 2 + 'px' : '';
    }
  }
  function layoutHistory(chart) {
    const width = chart.clientWidth;
    if (!width || !chart.__grid || width === chart.__width) return;
    const {plot, step, line, axis, proj, n, range} = chart.__grid;
    // Size the visible window to whole results, even after phone rotation.
    // A clipped sliver of an adjacent game looks like an extra column.
    const room = width - axis - line;
    const visible = Math.max(1, Math.min(n, Math.floor((room - proj) / step)));
    // As wide as a game where the games leave the room for it.
    const even = room / (visible + 1), own = !proj ? 0 : even >= step ? Math.min(58, Math.max(proj, even)) : proj;
    const usable = room - own;
    const end = !chart.__width || chart.scrollLeft + chart.__width >= chart.scrollWidth - 2;
    chart.__width = width;
    const stride = Math.max(step, usable / visible);
    plot.style.minWidth = (stride * n + own + line) + 'px';
    const dates = [...plot.querySelectorAll('[data-v3p-bar] small')];
    if (proj) plot.style.setProperty('--split-proj', own + 'px');
    const word = proj ? plot.querySelector('.v3p-c2__proj small') : null;
    const widths = dates.map(el => el.offsetWidth);
    const spacing = Math.max(1, Math.ceil((Math.max(...widths) + 7) / stride));
    const apart = !word ? 0 : Math.max(0, (widths[n - 1] - stride) / 2 + 7 - (own - word.offsetWidth) / 2);
    Object.assign(chart.__grid, {stride, visible, dates, word, spacing, apart,
      hideFirst: chart.__grid.narrow && widths[0] > stride + 4});
    showSelectedDate(chart);
    const canScroll = chart.scrollWidth > width + 1;
    chart.tabIndex = canScroll ? 0 : -1;
    if (end) chart.scrollLeft = chart.scrollWidth;
    range.hidden = !canScroll;
    range.style.setProperty('--window-size', (100 * visible / n) + '%');
    rangePosition(chart);
    const hint = chart.closest('.v3p-c2')?.querySelector('.v3p-c2__detail.is-hint p');
    if (hint) {
      if (!hint.__tip) hint.__tip = hint.textContent;
      hint.textContent = canScroll ? 'Tap a bar or use the arrows.' : hint.__tip;
    }
  }
  function goToBar(c, at, focusAction) {
    const buttons = c.box.querySelectorAll('.v3p-top2 [data-v3p-bar]'), bar = buttons[at];
    if (!bar) return;
    const index = bar.dataset.v3pBar;
    bar.click();
    const target = c.box.querySelector('.v3p-top2 [data-v3p-bar="' + index + '"]');
    const scroll = target?.closest('.v3s-scroll');
    if (scroll) {
      const pos = target.getBoundingClientRect(), bounds = scroll.getBoundingClientRect();
      const margin = Math.min(bounds.width / 3, Math.max(44, scroll.querySelector('.v3p-c2__axis i')?.offsetWidth || 0));
      if (at === 0) scroll.scrollLeft = 0;
      else if (at === buttons.length - 1) scroll.scrollLeft = scroll.scrollWidth;
      else if (pos.left < bounds.left + margin) scroll.scrollLeft -= bounds.left + margin - pos.left;
      else if (pos.right > bounds.right - margin) scroll.scrollLeft += pos.right - bounds.right + margin;
    }
    if (focusAction) c.box.querySelector('.v3s-browse [data-split-action="' + focusAction + '"]')?.focus({preventScroll:true});
  }
  function capture(c) {
    const box = c.box, table = box.querySelector('.v3s-log'), chart = box.querySelector('.v3s-scroll'), focus = document.activeElement;
    return {table, chart, top: box.scrollTop, logOpen: table?.open, left: table?.querySelector('.v3p-c2__scroll')?.scrollLeft,
      chartLeft: chart && chart.clientWidth && chart.scrollWidth > chart.clientWidth ? chart.scrollLeft : null,
      chartN: chart?.querySelector('.v3p-c2__bars')?.dataset.n,
      focus: box.contains(focus) && focus.closest('.v3p-top2') ? focus : null};
  }
  function restore(c, old) {
    updateEstimate(c);
    preparePlot(c);
    const box = c.box, table = box.querySelector('.v3s-log'), chart = box.querySelector('.v3s-scroll');
    if (table && table !== old.table && old.logOpen) {
      table.open = true;
      table.querySelector('.v3p-c2__scroll').scrollLeft = old.left || 0;
    }
    bindLog(c, table);
    if (c.chart !== chart) {
      c.chartResize?.disconnect();
      c.chart = chart;
      if (chart) {
        layoutHistory(chart);
        if (old.chartN === chart.querySelector('.v3p-c2__bars')?.dataset.n && old.chartLeft != null) {
          chart.scrollLeft = old.chartLeft;
          if (chart.__grid) rangePosition(chart);
        }
        if (window.ResizeObserver) {
          c.chartResize = new ResizeObserver(() => { if (selected(c) && c.chart === chart) layoutHistory(chart); });
          c.chartResize.observe(chart);
        }
      }
    }
    if (old.focus && !old.focus.isConnected) {
      const key = old.focus.dataset, action = key.splitAction;
      const find = (attr, val) => [...box.querySelectorAll('.v3p-top2 [' + attr + ']')].find(el => el.getAttribute(attr) === val
        && (!key.field || el.dataset.field === key.field));
      const dest = action ? find('data-split-action', action) : key.v3pN ? find('data-v3p-n', key.v3pN)
        : key.v3pBar ? find('data-v3p-bar', key.v3pBar) : old.focus.matches('[data-split-line]') ? box.querySelector('[data-split-line]')
        : old.focus.matches('.v3s-log summary') ? table?.querySelector('summary') : null;
      if (action || dest) {
        const next = dest && !dest.disabled ? dest : box.querySelector('[data-split-action=open]');
        next?.focus({preventScroll: true});
      }
    }
  }

  /* Save the filter recipe only. A saved split carries no offer, historical rows,
     tested threshold or grade. Without an account key it stays in this card. */
  function storageKey(c) {
    const member = c.head.__v3Card?.member;
    return member ? 'scout-player-splits:v1:' + JSON.stringify([member, c.r.sport, c.r.market.stat, c.r.market.period]) : null;
  }
  function validRecipe(p) {
    return p && typeof p.name === 'string' && p.name.trim() && p.name.length <= 40 && p.filters && typeof p.filters === 'object'
      && keyCount(p.filters) > 0 && keyCount(p.filters) < 100 && Object.entries(p.filters).every(([k, v]) =>
        /^(stats\.)?[a-z][a-z0-9_]{0,48}$/.test(k) && k !== 'constructor' && isList(v) && v.length <= 300
        && ((v.length === 2 && v.every(num) && v[0] <= v[1]) || v.every(x => typeof x === 'string' && x.length < 256)));
  }
  function savedFor(c) {
    const key = storageKey(c);
    if (!key) return c.memory || [];
    try {
      const data = JSON.parse(localStorage.getItem(key) || '[]');
      return Array.isArray(data) ? data.filter(validRecipe).slice(0, 25) : [];
    } catch (_) { return []; }
  }
  function save(c, recipes) {
    const key = storageKey(c);
    if (!key) { c.memory = recipes; return true; }
    try { localStorage.setItem(key, JSON.stringify(recipes)); return true; }
    catch (_) { return false; }
  }
  function presetsHTML(c) {
    const saved = savedFor(c);
    if (!saved.length) return '';
    return '<div class="v3s-saved">' + saved.map((p, i) => {
      const valid = Object.keys(p.filters).every(k => c.fields.has(k) && !!c.fields.get(k).numeric === num(p.filters[k][0]));
      const name = esc(p.name);
      return '<div>' + button('saved', name + (valid ? '' : ' · unavailable'), 'data-index="' + i + '"' + (valid ? '' : ' disabled'))
        + button('forget', closeIcon, 'data-index="' + i + '" aria-label="Delete preset ' + name + '"') + '</div>';
    }).join('') + '</div>';
  }
  function histogram(c) {
    const f = c.fields.get(c.metric);
    if (!f || !f.numeric) return '';
    const range = c.draft[f.key] || [f.min, f.max], vs = f.values;
    const lo = Math.min(f.min, range[0]), hi = Math.max(f.max, range[1]);
    const bins = Array(16).fill(0);
    vs.forEach(v => { bins[Math.min(15, Math.floor(16 * (v - lo) / (hi - lo || 1)))]++; });
    const max = Math.max(...bins);
    /* Sliders share a linear scale with the histogram, even for unevenly spaced
       observations. The ends can include a wider saved range from another player. */
    const step = [1, .1, .01, .001, .0001, .00001, .000001].find(size =>
      vs.concat(range).every(n => Math.abs(n / size - Math.round(n / size)) < 1e-7)) || 'any';
    const ranges = ['From', 'To'].map((label, i) => '<label><span>' + label + '</span><input type="range" min="' + lo + '" max="' + hi
      + '" step="' + step + '" value="' + range[i] + '" data-bound="' + i + '" aria-label="' + esc(f.label) + (i ? ' maximum' : ' minimum')
      + '" aria-valuetext="' + esc(range[i]) + '"' + (vs.length < 2 ? ' disabled' : '') + '><output>' + esc(range[i]) + '</output></label>').join('');
    return '<div class="v3s-hist" role="img" aria-label="' + esc(f.label + ' · ' + vs.length + ' recorded, ' + f.min + ' to ' + f.max) + '">'
      + bins.map((count, i) => '<span data-bucket="' + i + '" style="height:' + (count * 100 / max).toFixed(2) + '%" title="' + count + ' results"></span>').join('')
      + '</div><div class="v3s-distribution" aria-hidden="true"><span>' + esc(lo) + '</span><span>'
      + vs.length + ' recorded</span><span>' + esc(hi) + '</span></div><div class="v3s-bounds">' + ranges + '</div>';
  }
  function updateDialog(c) {
    const d = c.dialog, rows = filterRows(c, c.draft), total = rows.length;
    updateEstimate(c, rows);
    d.querySelector('[data-split-count]').innerHTML = '<b>' + total + ' of ' + c.rows.length + ' ' + esc(c.unit) + '</b>'
      + (total ? '<span>Avg ' + one(avg(rows.map(g => g.value))) + '</span>' : '')
      + rates(c, rows) + sample(c, rows);
    const chips = Object.entries(c.draft).map(([k, vs]) => {
      const name = esc(caption(c, k, vs));
      return button('undo', '<span>' + name + '</span>' + closeIcon, 'data-field="' + esc(k) + '" aria-label="Remove ' + name + '"');
    }).join('');
    d.querySelector('[data-split-draft]').innerHTML = chips;
    d.querySelector('[data-split-action=apply]').textContent = 'Show ' + total + (total === 1 ? ' result' : ' results');
    d.querySelector('[data-split-action=reset]').disabled = !keyCount(c.draft);
    d.querySelector('[data-split-action=save]').disabled = !keyCount(c.draft);
    d.querySelector('[data-split-action=bookmark]').disabled = !keyCount(c.draft);
    d.querySelectorAll('[data-split-action=pick]').forEach(b => {
      b.setAttribute('aria-pressed', String(!!c.draft[b.dataset.field]?.includes(b.dataset.value)));
    });
    const f = c.fields.get(c.metric);
    if (!f) return;
    const input = d.querySelector('[data-bound]');
    if (!input) return;
    const range = c.draft[f.key] || [f.min, f.max], step = (+input.max - +input.min) / 16;
    d.querySelectorAll('[data-bound]').forEach(el => {
      const ratio = (+el.value - +el.min) / (+el.max - +el.min || 1);
      el.style.setProperty('--bound', (ratio * 100) + '%');
    });
    d.querySelectorAll('[data-bucket]').forEach(el => {
      const low = +input.min + +el.dataset.bucket * step;
      el.classList.toggle('is-out', low > range[1] || low + step < range[0]);
    });
  }
  function refreshDialog(c) {
    const d = c.dialog, body = d.querySelector('.v3s-content');
    const focused = body.contains(document.activeElement) ? document.activeElement : null;
    const open = new Set([...body.querySelectorAll('details[open]')].map(el => el.dataset.group));
    const name = body.querySelector('[data-preset-name]')?.value || '', top = body.scrollTop;
    const numbers = [...c.fields.values()].filter(f => f.numeric && (f.min !== f.max || c.draft[f.key]));
    if (!numbers.some(f => f.key === c.metric)) c.metric = numbers[0]?.key;
    const numeric = numbers.length ? '<section class="v3s-range"><label class="v3s-choose">Stat range<select aria-label="Stat range" data-split-metric>'
      + numbers.map(f => '<option value="' + esc(f.key) + '"' + (f.key === c.metric ? ' selected' : '') + '>' + esc(f.label) + '</option>').join('')
      + '</select></label><div data-split-plot>' + histogram(c) + '</div></section>' : '';
    const preset = tonight(c);
    const groups = [...c.fields.values()].filter(f => !f.numeric && (f.values.length > 1 || c.draft[f.key] || f.counts.get(f.values[0]) < c.rows.length));
    const categoriesHtml = groups.map((f, index) => {
      const numerous = f.values.length > 8;
      const hint = f.key === 'maps' ? 'Includes every selected map' : f.key === 'with_teammates' ? 'Each selected teammate played minutes on this team.'
        : f.key === 'without_teammates' ? 'Each selected teammate was listed with zero minutes or did not play. Unlisted players are excluded.'
        : f.key === 'map_side' ? 'Blue or Red requires that side in every game of the selected period.'
        : f.key === 'modes' ? 'Includes series with at least one of the selected modes.'
        : flagHints[c.r.sport === 'val' ? 'valorant' : c.r.sport]?.[f.key] || '';
      const hintId = 'v3s-hint-' + f.key;
      return '<details data-group="' + esc(f.key) + '"' + (open.has(f.key) || (!numerous && index < 3) ? ' open' : '') + '><summary>' + esc(f.label)
        + '<span>' + f.values.length + '</span></summary>' + (hint ? '<p id="' + esc(hintId) + '">' + esc(hint) + '</p>' : '')
        + '<div class="v3s-options" role="group" aria-label="' + esc(f.label) + '"'
        + (hint ? ' aria-describedby="' + esc(hintId) + '"' : '') + '>' + f.values.map(v =>
          button('pick', esc(v) + '<small>' + f.counts.get(v) + '</small>', 'data-field="' + esc(f.key) + '" data-value="' + esc(v) + '"')).join('')
        + '</div></details>';
    }).join('');
    d.querySelector('header p').textContent = [c.stat, c.scope || c.period, plain(c.research?.source)].filter(Boolean).join(' · ');
    body.innerHTML = '<p class="v3s-help">Filters use recorded values only. Percentages exclude pushes.</p>'
      + (keyCount(preset) ? button('preview', moon + 'Tonight’s setting') : '')
      + '<div data-saved-list>' + presetsHTML(c) + '</div><div class="v3s-chips" data-split-draft></div>'
      + numeric + categoriesHtml
      + '<section class="v3s-recipe"><label for="v3s-name">Save this split</label><div><input id="v3s-name" data-preset-name maxlength="40" placeholder="Preset name" value="' + esc(name) + '">'
      + button('save', 'Save') + '</div><p>' + (storageKey(c) ? 'Saved on this device for this sport, stat and period.' : 'Available until you close this card.')
      + '</p><p data-save-status role="status"></p></section>';
    body.scrollTop = top;
    updateDialog(c);
    if (focused) {
      const next = [...body.querySelectorAll('input,select,button,summary')].find(el => el.tagName === focused.tagName
        && (el.tagName === 'SUMMARY' ? el.parentElement.dataset.group === focused.parentElement.dataset.group
          : ['splitAction', 'field', 'value', 'bound', 'presetName', 'index'].every(k => el.dataset[k] === focused.dataset[k])));
      (next || d.querySelector('[data-split-action=apply]')).focus({preventScroll: true});
    }
  }
  function openDialog(c, trigger) {
    if (c.dialog?.open) return;
    const dialog = document.createElement('dialog');
    dialog.className = 'v3s v3s-modal';
    dialog.setAttribute('aria-labelledby', 'v3s-title');
    dialog.innerHTML = '<header><div><h4 id="v3s-title">Split filters</h4><p></p></div>'
      + button('cancel', closeIcon, 'aria-label="Close split filters" autofocus') + '</header>'
      + '<div class="v3s-estimate" data-split-estimate="preview" aria-live="polite"></div><div class="v3s-content"></div>'
      + '<footer><div class="v3s-readout" aria-live="polite" data-split-count></div><div>' + button('reset', 'Reset')
      + button('bookmark', bookmark, 'aria-label="Name and save this split" title="Name and save this split"')
      + button('apply', 'Show results', 'class="v3s-primary"') + '</div></footer>';
    c.dialog = dialog;
    c.draft = {...c.filters};
    refreshDialog(c);
    dialog.addEventListener('pointerdown', event => {
      if (!event.target.matches('[data-bound]')) return;
      c.drag?.abort();
      const drag = c.drag = new AbortController();
      const finish = () => {
        drag.abort();
        if (c.drag === drag) c.drag = null;
        if (selected(c) && c.dialog === dialog && dialog.open) updateEstimate(c);
      };
      for (const name of ['pointerup','pointercancel','blur']) {
        window.addEventListener(name, finish, {signal: drag.signal});
      }
    });
    dialog.addEventListener('close', () => {
      c.drag?.abort(); c.drag = null;
      dialog.remove();
      if (c.dialog === dialog) c.dialog = null;
      if (selected(c)) {
        updateEstimate(c);
        const back = trigger?.isConnected && c.box.dataset.v3tab !== 'results' ? trigger : c.box.querySelector('[data-split-action=open]');
        back?.focus({preventScroll: true});
      }
    }, {once: true});
    c.box.appendChild(dialog);
    dialog.showModal();
    if (trigger) dialog.querySelector('[data-split-metric]')?.focus();
  }
  function handleInput(event) {
    const c = active, t = event.target;
    if (!c || !selected(c) || !c.dialog?.contains(t)) return;
    if (t.matches('[data-split-metric]')) {
      c.metric = t.value;
      c.dialog.querySelector('[data-split-plot]').innerHTML = histogram(c);
      updateDialog(c);
    } else if (t.matches('[data-bound]')) {
      const f = c.fields.get(c.metric), inputs = [...c.dialog.querySelectorAll('[data-bound]')];
      const i = +t.dataset.bound;
      if (+inputs[0].value > +inputs[1].value) inputs[1 - i].value = t.value;
      const range = inputs.map(el => {
        const v = +el.value;
        el.nextElementSibling.textContent = v;
        el.setAttribute('aria-valuetext', String(v));
        return v;
      });
      if (range[0] === f.min && range[1] === f.max) delete c.draft[f.key];
      else c.draft[f.key] = range;
      updateDialog(c);
    }
  }
  function changeLine(c, value) {
    if (c.offeredLine == null || !num(value) || value < 0 || value > 1000000) return;
    if (c.line !== value) cancelEstimate(c);
    c.line = value;
    c.redraw(false);
  }
  function commitLine(input) {
    const c = active;
    if (!c || !selected(c)) return;
    const value = input.valueAsNumber;
    if (num(value) && value >= 0 && value <= 1000000) changeLine(c, value);
    else input.value = c.line;
  }
  function handleKey(e) {
    const c = active, t = e.target;
    if (!c || !selected(c)) return;
    if (e.key === 'Enter' && !e.isComposing && t.matches('[data-preset-name]')) {
      e.preventDefault(); c.dialog.querySelector('[data-split-action=save]').click();
    } else if (e.key === 'Enter' && t.matches('[data-split-line]')) {
      e.preventDefault(); commitLine(t);
    } else if (t.matches('.v3p-top2 [data-v3p-bar]') && !e.altKey && !e.metaKey && !e.ctrlKey &&
               ['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) {
      e.preventDefault();
      const bars = [...c.box.querySelectorAll('.v3p-top2 [data-v3p-bar]')];
      goToBar(c, e.key === 'Home' ? 0 : e.key === 'End' ? bars.length - 1 : bars.indexOf(t) + (e.key === 'ArrowLeft' ? -1 : 1));
    } else if (t.matches('[data-v3p-tab]') && ['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) {
      e.preventDefault();
      const tabs = [...c.box.querySelectorAll('[data-v3p-tab]')], i = tabs.indexOf(t);
      const index = e.key === 'Home' ? 0 : e.key === 'End' ? tabs.length - 1 : (i + (e.key === 'ArrowLeft' ? -1 : 1) + tabs.length) % tabs.length;
      tabs[index].click();
    }
  }
  function editPresets(c, buttonEl, action) {
    const d = c.dialog, nameEl = d.querySelector('[data-preset-name]'), status = d.querySelector('[data-save-status]');
    const recipes = savedFor(c), index = +buttonEl.dataset.index;
    if (action === 'saved') {
      if (!recipes[index]) return;
      c.draft = {...recipes[index].filters};
      refreshDialog(c);
      d.querySelector('[data-split-action=apply]').focus({preventScroll: true});
      return;
    }
    if (action === 'forget') recipes.splice(index, 1);
    else {
      const name = nameEl.value.trim();
      if (!name) { status.textContent = 'Enter a name to save this split.'; nameEl.focus(); return; }
      if (recipes.some(p => p.name.toLowerCase() === name.toLowerCase())) { status.textContent = 'That name is in use. Try another.'; return; }
      if (recipes.length >= 25) { status.textContent = 'Delete a saved split before adding another.'; return; }
      if (!validRecipe({name, filters: c.draft})) { status.textContent = 'Choose a filter first.'; return; }
      recipes.unshift({name, filters: c.draft});
    }
    if (!save(c, recipes)) { status.textContent = 'This browser could not save changes. Your active split is still available.'; return; }
    status.textContent = action === 'forget' ? 'Preset deleted.' : 'Split saved.';
    d.querySelector('[data-saved-list]').innerHTML = presetsHTML(c);
    if (action === 'forget') d.querySelector('[data-split-action=saved], [data-split-action=cancel]')?.focus({preventScroll: true});
    else nameEl.value = '';
  }
  function handleClick(event) {
    const c = active, t = event.target.closest('[data-split-action]');
    if (!c || !selected(c) || !t || t.disabled || !c.box.contains(t)) return;
    const action = t.dataset.splitAction, key = t.dataset.field;
    if (action === 'older' || action === 'newer') {
      if (t.getAttribute('aria-disabled') !== 'true') goToBar(c, Number(t.dataset.index), action);
      return;
    }
    if (action === 'open') return openDialog(c);
    if (action === 'explore' && c.fields.get(key)?.numeric) {
      c.metric = key;
      return openDialog(c, t);
    }
    if (action === 'retry') { load(c); c.redraw(); return; }
    if (action === 'performer') {
      const value = t.dataset.value;
      if (!['champion', 'hero'].includes(key) || !c.fields.get(key)?.values.includes(value)) return;
      c.filters = {[key]: [value]};
      c.redraw(true, true);
      c.box.querySelector('[data-v3p-tab=results]')?.click();
      return;
    }
    if (action === 'odds') {
      const value = oddsLabels[+t.dataset.splitBin];
      if (!value || !c.fields.has('odds')) return;
      c.filters = {odds: [value]};
      c.redraw(true, true);
      c.box.querySelector('[data-v3p-tab=results]')?.click();
      return;
    }
    if (action === 'sort') return sortLog(c, key);
    if (action === 'lower' || action === 'raise') {
      changeLine(c, +(c.line + (action === 'lower' ? -1 : 1) * stepSize(c)).toFixed(6));
      return;
    }
    if (action === 'original') return changeLine(c, c.offeredLine);
    if (action === 'remove') { delete c.filters[key]; c.redraw(true); return; }
    if (action === 'clear') { c.filters = {}; c.redraw(true); return; }
    if (action === 'tonight') { c.filters = tonight(c); c.redraw(true, true); return; }
    if (!c.dialog?.contains(t)) return;
    if (action === 'bookmark') { c.dialog.querySelector('[data-preset-name]').focus(); return; }
    if (action === 'cancel') { c.dialog.close(); return; }
    if (action === 'apply') {
      c.filters = {...c.draft};
      c.dialog.close(); c.redraw(true, true);
      if (c.box.dataset.v3tab !== 'results') c.box.querySelector('[data-v3p-tab=results]')?.click();
      return;
    }
    if (action === 'pick') {
      const value = t.dataset.value, chosen = new Set(c.draft[key] || []);
      if (chosen.has(value)) chosen.delete(value); else chosen.add(value);
      if (chosen.size) c.draft[key] = [...chosen]; else delete c.draft[key];
      updateDialog(c);
    } else if (action === 'reset' || action === 'undo' || action === 'preview') {
      if (action === 'undo') delete c.draft[key];
      else c.draft = action === 'preview' ? tonight(c) : {};
      refreshDialog(c);
      if (action !== 'reset') c.dialog.querySelector('[data-split-action=apply]').focus({preventScroll: true});
    } else if (['save', 'forget', 'saved'].includes(action)) editPresets(c, t, action);
  }

  /* These tabs use the full verified sample, independent of any Results filters.
     Role ratios pool paired totals only, so missing values cannot become zeros. */
  function panel(c, title, note, content) {
    return '<section class="v3s v3s-panel"><h4>' + esc(title) + '</h4><p>' + esc(note) + '</p>'
      + content + '<p>Historical context only. These splits do not change the grade.</p></section>';
  }
  function oddsPanel(c) {
    const known = c.rows.filter(g => validPct(g.win_pct));
    if (!known.length) return '';
    const overall = avg(c.rows.map(g => g.value)), tonight = tonightOdds(c);
    const groups = oddsLabels.map((label, i) => {
      const past = known.filter(g => bucket(g.win_pct) === i);
      const mean = past.length >= 3 ? avg(past.map(g => g.value)) : null;
      const change = num(mean) && overall > 0 ? Math.round(1000 * (mean / overall - 1)) / 10 : null;
      return {label, n:past.length, mean, change, now:i === bucket(tonight),
        actuals:past.length < 3 ? past.map(g => fmt(g.value)) : []};
    });
    const top = Math.max(0, ...groups.map(g => g.mean || 0));
    const base = Math.min(0, ...groups.map(g => g.mean || 0));
    const height = value => (100 * Math.abs(value) / (top - base || 1)).toFixed(3) + '%';
    const deltaLabel = change => num(change) ? delta(change) + '%' : '—';
    const short = ['<20%', '20–40%', '40–60%', '60–80%', '80%+'];
    const countsOnly = !groups.some(g => num(g.mean));
    const cs2 = c.r.sport === 'cs2', showChange = !cs2 || groups.some(g => num(g.change));
    const mixed = cs2 && !countsOnly && groups.some(g => g.actuals.length);
    const chart = '<div class="v3s-buckets' + (countsOnly ? ' is-counts' : cs2 ? ' is-series' : '') + '" role="group" aria-label="Results by pregame win chance">'
      + groups.map(({label, n, mean, now, actuals},i) => {
        const low = cs2 ? (n ? ' · Actual ' + actuals.join(', ') : '') : ' · Fewer than three results';
        const tip = (now ? 'Tonight · ' : '') + label + ' · ' + n + (n === 1 ? ' result' : ' results')
          + (num(mean) ? ' · Average ' + one(mean) : low);
        const fill = num(mean) ? '<i style="height:' + height(mean) + ';bottom:' + height(Math.min(0,mean)-base) + '"></i>'
          : '<em>n=' + n + '</em>';
        return button('odds', (cs2 && !num(mean) ? '' : '<b>' + one(mean) + '</b>') + '<span>' + fill + '</span><small>' + esc(short[i]) + '</small>',
          'data-split-bin="' + i + '" class="' + (now ? 'is-now' : '') + '" aria-label="' + (n ? 'Show ' : '')
          + esc(tip) + '" title="' + esc(tip) + '"' + (n ? '' : ' disabled'));
      }).join('') + '</div>';
    const rows = groups.map(({label,n,mean,now,change,actuals}, i) => {
      if (cs2 && !n) return '';
      // For one or two priced series show the exact scores together, with
      // no average or comparison to a larger sample implied by the columns.
      const score = mixed && actuals.length
        ? '<td class="v3s-actual" colspan="' + (showChange ? 2 : 1) + '"><small>Actual</small>' + actuals.join(', ') + '</td>'
        : '<td>' + one(mean) + '</td>' + (showChange ? '<td>' + deltaLabel(change) + '</td>' : '');
      return '<tr' + (now ? ' class="is-now"' : '') + '><th scope="row">' + esc(label) + (now ? '<small>Tonight</small>' : '')
        + '</th><td>' + n + '</td>' + score
        + '<td>' + (n ? button('odds', 'Show', 'data-split-bin="' + i + '" aria-label="Show ' + n + ' results at ' + esc(label) + '"') : '') + '</td></tr>';
    }).join('');
    const note = c.stat + ' by pregame win chance. Odds recorded for ' + known.length + ' of ' + c.rows.length + ' ' + c.unit + '.';
    const t = c.context?.tonight, at = Date.parse(t?.odds_seen_at);
    const source = cs2 ? [plain(t?.odds_source), num(at) ? 'Checked ' + new Date(at).toLocaleTimeString([], {hour:'numeric', minute:'2-digit'}) : ''].filter(Boolean).join(' · ') : '';
    // When every group is too small to average, the actual priced series
    // still answer the question. At most two per bucket, ten in all.
    const sparse = cs2 && countsOnly;
    const table = sparse ? '<thead><tr><th>Series</th><th>Win chance</th><th>' + esc(c.stat) + '</th></tr></thead><tbody>'
      + known.map(g => '<tr><th scope="row">' + esc(niceDay(g.date)) + (plain(g.opponent) ? '<small>' + esc(g.opponent) + '</small>' : '')
        + '</th><td>' + one(g.win_pct) + '%</td><td>' + fmt(g.value) + '</td></tr>').join('')
      : '<thead><tr><th>Win chance</th><th>Count</th><th>Avg</th>' + (showChange ? '<th>vs avg</th>' : '') + '<th><span class="v3s-sr">Results</span></th></tr></thead><tbody>' + rows;
    return panel(c, 'Performance by odds', note, '<div class="v3s-facts"><div><small>' + (cs2 ? 'Average across all ' + c.rows.length + ' series' : 'Overall average') + '</small><b>' + one(overall) + '</b></div>'
      + (num(tonight) ? '<div><small>' + (cs2 ? 'Win chance now' : 'Tonight’s win chance') + '</small><b>' + one(tonight) + '%</b>'
        + (source ? '<small>' + esc(source) + '</small>' : '') + '</div>' : '') + '</div>'
      + '<div class="v3s-odds">' + chart + '<div class="v3s-table"><table>' + table + '</tbody></table></div></div>'
      + '<p>' + (sparse ? 'Each group has fewer than three results, so individual series are shown.' : (mixed ? 'Groups with fewer than three series show actual results.' : 'Averages need three results.')
        + (showChange ? ' Percentages compare each group with the overall average.' : '')) + ' Choose a group to replace the active split.</p>');
  }
  function ratio(rows, a, b, scale = 1) {
    const paired = rows.filter(g => num(g[a]) && num(g[b]));
    const total = paired.reduce((n, g) => n + g[b], 0);
    return total > 0 ? scale * paired.reduce((n, g) => n + g[a], 0) / total : null;
  }
  function fact(label, text, note) {
    return '<div><small>' + esc(label) + '</small><b>' + esc(text) + '</b>' + (note ? '<small>' + esc(note) + '</small>' : '') + '</div>';
  }
  function meter(label, value, max, text, marker) {
    return '<div class="v3s-meter"><span>' + esc(label) + '</span><div aria-hidden="true"><i style="width:'
      + Math.max(0, Math.min(100, 100 * value / (max || 1))).toFixed(2) + '%"></i>'
      + (num(marker) && marker >= 0 ? '<b style="left:' + (100 * marker / (max || 1)).toFixed(2) + '%"></b>' : '')
      + '</div><strong>' + esc(text) + '</strong></div>';
  }
  /* Series totals cannot identify one champion's damage. Use only games where
     both the exact champion/hero and the individual measurement were recorded. */
  function characterPerformance(c) {
    const field = c.r.sport === 'lol' ? 'champion' : c.r.sport === 'dota' ? 'hero' : '';
    if (!field) return '';
    return ['damage', 'healing'].map(stat => {
      const groups = new Map();
      for (const row of c.rows) for (const map of row.map_details || []) {
        const name = plain(map[field]);
        if (!name || !Number.isInteger(map[stat]) || map[stat] < 0) continue;
        if (!groups.has(name)) groups.set(name, []);
        groups.get(name).push(map[stat]);
      }
      if (!groups.size) return '';
      const ordered = [...groups].sort(([a,x], [b,y]) => y.length - x.length || a.localeCompare(b));
      const n = ordered.reduce((sum, [, values]) => sum + values.length, 0);
      const caption = fieldTitle(stat) + ' by ' + field;
      const body = ordered.map(([name, values]) => '<tr><th scope="row">' + esc(name) + '</th><td>' + values.length
        + '</td><td>' + esc(avg(values).toLocaleString('en-US', {maximumFractionDigits: 1})) + '</td><td>'
        + (c.fields.get(field)?.values.includes(name) ? button('performer', 'Show', 'data-field="' + field + '" data-value="' + esc(name)
          + '" aria-label="Show series with ' + esc(name) + '"') : '') + '</td></tr>').join('');
      return '<h5>' + caption + '</h5><p>Average per game · ' + n + (n === 1 ? ' recorded game' : ' recorded games')
        + '. Show replaces the split with series featuring that ' + field + '.</p>'
        + '<div class="v3s-table v3s-characters" tabindex="0" role="region" aria-label="' + caption + '"><table><thead><tr><th>'
        + fieldTitle(field) + '</th><th>Games</th><th>Avg</th><th><span class="v3s-sr">Results</span></th></tr></thead><tbody>'
        + body + '</tbody></table></div>';
    }).join('');
  }
  function roleMaps(c) {
    const ranks = [], shares = [];
    if (['cs2','lol','dota'].includes(c.r.sport)) for (const g of c.rows) {
      const maps = g.map_details || [];
      if (maps.some(d => !Number.isInteger(d.n) || d.n < 1 || d.n > 5)
          || unique(maps.map(d => d.n)).length !== maps.length) continue;
      for (const d of maps) {
        if (!Number.isInteger(d.kills) || d.kills < 0 || !Number.isInteger(d.team_kills) || d.kills > d.team_kills) continue;
        if (d.team_kills > 0 && validPct(d.share_pct) && Math.abs(d.share_pct - 100 * d.kills / d.team_kills) <= .06) shares.push(d);
        if (d.team_kills > 0 && c.r.sport !== 'dota' && Number.isInteger(d.finish) && d.finish >= 1 && d.finish <= 5) ranks.push(d.finish);
      }
    }
    return {ranks, share: ratio(shares,'kills','team_kills',100), n:shares.length,
      unit: count => (c.r.sport === 'cs2' ? 'map' : 'game') + (count === 1 ? '' : 's')};
  }
  function rankChart(c, evidence, series) {
    if (c.r.sport === 'dota') return '';
    const ranks = evidence.ranks.length ? evidence.ranks : series;
    if (!ranks.length) return '';
    const basis = evidence.ranks.length ? evidence.unit(ranks.length) : 'series';
    const counts = Array.from({length:5}, (_,i) => ranks.filter(n => n === i+1).length);
    const max = Math.max(...counts);
    const label = counts[0] + ' of ' + ranks.length + ' ' + basis + ' ranked first or tied for first.';
    return '<h5>Team rank by kills</h5><p>' + esc(label) + '</p>'
      + '<ol class="v3s-ranks" aria-label="Kill rank distribution by ' + esc(basis) + '">'
      + counts.map((n,i) => '<li aria-label="Rank ' + (i+1) + ', ' + n + ' of ' + ranks.length + '">'
        + '<b>' + one(100*n/ranks.length) + '%</b><span aria-hidden="true"><i style="height:' + (100*n/max).toFixed(2)
        + '%"></i></span><small>#' + (i+1) + ' · ' + n + '</small></li>').join('') + '</ol>';
  }
  const iceTime = minutes => { const s = Math.round(minutes * 60); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };
  /* What this card's own saved games and matchup rows hold about a football player's work, when the research rows do not have it. */
  function cardWorkload(c, job, have) {
    const s = c.doc?.sports_card, out = [], part = {targets: 'Avg targets', rush_att: 'Avg carries', pass_att: 'Avg pass attempts'}[s?.part];
    const recent = (Array.isArray(s?.games) ? s.games : []).filter(g => g?.pl && num(g.p)).slice(0, 10).map(g => g.p);
    if (part && recent.some(v => v > 0) && !have.some(([label]) => label === part)) out.push([part, one(avg(recent)), avg(recent), '', 'Last ' + recent.length + (recent.length === 1 ? ' game' : ' games')]);
    const snaps = (Array.isArray(s?.engine?.rows) ? s.engine.rows : []).find(x => x?.key === 'snap_share_l3' && x.status !== 'proxy' && x.value > 0 && x.value <= 1);
    if (snaps && job && job !== 'QB') out.push(['Snap share', one(snaps.value * 100), snaps.value, '%', 'Last 3 games']);
    return out;
  }
  function rolePanel(c) {
    const rows = c.rows, role = plain(c.research?.tonight?.role || c.r.player.role);
    const maps = roleMaps(c), shares = rows.map(g => g.share_pct).filter(validPct);
    const finishes = rows.map(g => g.finish).filter(n => Number.isInteger(n) && n >= 1 && n <= 5);
    const roster = (Array.isArray(c.research?.teammates) ? c.research.teammates : []).filter(t => t && plain(t.name)
      && validPct(t.share_pct) && num(t.kills) && num(t.maps)).sort((a, b) => b.kills - a.kills);
    const summary = rows.filter(g => g.stats).map(g => ({...g.stats, rounds: g.rounds ?? g.stats.rounds}));
    const numbers = [['K/D', ratio(summary, 'kills', 'deaths')], ['Kills / round', ratio(summary, 'kills', 'rounds')],
      ['Headshots', ratio(summary, 'hs', 'kills', 100), '%'], ['Avg rating', avg(summary.map(g => g.rating).filter(num))]].map(([k, v, s]) => [k, s ? one(v) : two(v), v, s]);
    const results = ['W', 'L'].map(k => rows.filter(g => g.result === k));
    const roles = [true, false].map(start => rows.filter(g => g.starter === start));
    const sports = {minutes: 'Avg minutes', usage_pct: 'Avg usage', offense_snaps: 'Avg offensive snaps',
      red_zone_targets: 'Avg red zone targets', red_zone_carries: 'Avg red zone carries', pass_att: 'Avg pass attempts'};
    /* audit-cards-1231: a football player's job decides the measures. A workload that is 0 in every game is not part of it;
       a 0 in one game stays in the log and in the average. Hockey counts ice time on the clock. */
    const football = /^(nfl|cfb)$/.test(c.r.sport), job = /^(WR|TE|RB|HB|FB|QB)/.exec(role.toUpperCase())?.[1] || '';
    if (football && /WR|TE|RB|HB|FB/.test(job)) sports.targets = 'Avg targets';
    if (football && /RB|HB|FB|QB/.test(job)) sports.rush_att = 'Avg carries';
    for (const [key, label] of Object.entries(sports)) {
      const recorded = summary.map(g => g[key]).filter(num);
      if (!recorded.length || football && recorded.every(v => v === 0)) continue;
      const mean = avg(recorded), clock = c.r.sport === 'nhl' && key === 'minutes';
      numbers.push([clock ? 'Avg ice time' : label, clock ? iceTime(mean) : one(mean), mean, key === 'usage_pct' ? '%' : '']);
    }
    if (football) numbers.push(...cardWorkload(c, job, numbers));
    const mapData = new Map();
    if (c.r.sport === 'cs2') for (const g of rows) {
      for (const d of g.map_details || []) {
        const name = mapName(d.name);
        if (!name || !num(d.kills) || !num(d.rounds) || !(d.rounds > 0)) continue;
        if (!mapData.has(name)) mapData.set(name, []);
        mapData.get(name).push(d);
      }
    }
    const performance = characterPerformance(c);
    if (!performance && !maps.ranks.length && !maps.n && !shares.length && !finishes.length && !roster.length && !mapData.size && !numbers.some(([, , v]) => num(v))
        && !roles.some(group => group.length) && !(role && results.some(group => group.length))) return '';
    const matches = roster.filter(t => t.name.toLowerCase() === plain(c.r.player.name).toLowerCase());
    const self = matches.length === 1 ? matches[0] : null;
    let html = '<div class="v3s-facts">'
      + (role && !/^player$/i.test(role) ? fact('Role', role) : '')
      + (self ? fact('By team kills', (roster.filter(t => t.kills > self.kills).length + 1) + ' of ' + roster.length) : '')
      + (num(maps.share) ? fact('Kill share', one(maps.share) + '%', maps.n + ' ' + maps.unit(maps.n))
        : shares.length ? fact('Avg kill share', one(avg(shares)) + '%', shares.length + ' series') : '')
      + numbers.filter(([, , v]) => num(v)).map(([name, text, , suffix, note]) => fact(name, text + (suffix || ''), note)).join('') + '</div>';
    html += rankChart(c,maps,finishes);
    function comparison(title, groups, labels) {
      if (!groups.some(group => group.length)) return '';
      const means = groups.map(group => avg(group.map(g => g.value))), line = c.comparable ? c.offeredLine : null;
      const max = Math.max(0, line, ...means) * 1.08;
      return '<h5>' + esc(c.stat) + ' by ' + title + '</h5>' + (num(line) ? '<p>Average · vertical mark at the offered line of ' + esc(line) + '</p>' : '<p>Average from recorded results</p>')
        + means.map((mean, i) => num(mean) ? meter(labels[i] + ' (' + groups[i].length + ')', mean, max, one(mean), line) : '').join('');
    }
    html += comparison('starting status', roles, ['Starter', 'Bench']) + comparison('result', results, ['Wins', 'Losses']);
    if (roster.length) html += '<h5>Team kill share</h5><p>Latest recorded complete lineup together · maps per player</p>'
      + roster.map(t => meter(t.name + ' (' + t.maps + ')', t.share_pct, 100, one(t.share_pct) + '%')).join('');
    if (mapData.size) {
      const mapStats = [...mapData].map(([map, games]) => [map, games.length, ratio(games, 'kills', 'rounds')]);
      const max = Math.max(...mapStats.map(([, , kpr]) => kpr));
      html += '<h5>Kills per round</h5><p>Selected maps · appearances in parentheses</p>'
        + mapStats.map(([map, count, value]) => meter(map + ' (' + count + ')', value, max, two(value))).join('');
    }
    return panel(c, 'Player role', 'Across ' + rows.length + ' ' + c.unit + ' ' + (sampleSince(c) || 'on file') + '. Each measure uses only recorded values.', html + performance);
  }

  /* Additional sport records are optional and independent of the history filters.
     Retain absent fields as unknown, including periods without a recorded game. */
  const records = xs => Array.isArray(xs) ? xs.filter(x => x && typeof x === 'object') : [];
  const positiveCount = n => Number.isInteger(n) && n > 0;
  function localMoment(value) {
    const at = Date.parse(plain(value));
    return num(at) ? new Date(at).toLocaleString('en-US', {
      month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short'
    }) : '';
  }
  function sportPanel(title, intro, body, data) {
    const source = [plain(data?.source), localMoment(data?.as_of)].filter(Boolean).join(' · ');
    return '<section class="v3s v3s-panel v3s-sport"><h4>' + esc(title) + '</h4>'
      + (intro ? '<p>' + esc(intro) + '</p>' : '') + body
      + '<p>' + (source ? esc(source) + ' · ' : '') + 'Research only. The grade is unchanged.</p></section>';
  }
  function explore(c, keys) {
    const key = keys.find(k => {
      const f = c.fields.get(k);
      return f?.numeric && f.min !== f.max;
    });
    return key ? button('explore', sliders + 'Filter by ' + esc(c.fields.get(key).label.toLowerCase()), 'data-field="' + esc(key) + '"') : '';
  }
  function weatherPanel(c, w) {
    if (!w) return '';
    const place = unique([plain(w.venue), [plain(w.city), plain(w.state)].filter(Boolean).join(', ')].filter(Boolean));
    const fields = [
      ['Temperature', num(w.temperature_f) ? fmt(w.temperature_f, 1) + '°F' : '', '<path d="M9 14V5a3 3 0 1 1 6 0v9a5 5 0 1 1-6 0Z"/><path d="M12 10v7"/><circle cx="12" cy="18" r="1"/>'],
      ['Wind', num(w.wind_mph) && w.wind_mph >= 0 ? fmt(w.wind_mph, 1) + ' mph' : '', '<path d="M3 8h9a3 3 0 1 0-3-3M2 12h17a2.5 2.5 0 1 0-2.5-2.5M5 16h9a2.5 2.5 0 1 1-2.5 2.5"/>'],
      ['Precipitation', validPct(w.precipitation_pct) ? one(w.precipitation_pct) + '%' : '', '<path d="M12 2C9 7 5 11 5 15a7 7 0 0 0 14 0c0-4-4-8-7-13Z"/><path d="M9 15a3 3 0 0 0 3 3"/>']
    ].filter(([,v]) => v);
    const site = [bool(w.indoor, 'Indoor venue', 'Outdoor venue'), plain(w.surface)].filter(Boolean).join(' · ');
    const forecast = localMoment(w.forecast_for), sky = plain(w.sky);
    if (!fields.length && !sky) return '';      /* a venue alone is no weather */
    const when = [sky, forecast ? 'Forecast for ' + forecast : ''].filter(Boolean).join(' · ');
    const body = (fields.length ? '<div class="v3s-conditions">' + fields.map(([label, value, path]) =>
      '<div>' + icon(path) + '<small>' + esc(label) + '</small><b>' + esc(value) + '</b></div>').join('') + '</div>' : '')
      + (when ? '<p>' + esc(when) + '</p>' : '')
      + (w.indoor === true && (fields.length || sky) ? '<p>Outdoor conditions only. This venue is indoors.</p>' : '')
      + explore(c, ['stats.wind_mph', 'stats.temperature_f']);
    return sportPanel(place.join(' · ') || 'Game weather', site, body, w);
  }
  /* Locations identify aggregate zones, never individual shot coordinates. */
  function shotCourt(zones) {
    const positions = {'at rim': [160, 48], 'restricted area': [160, 48], 'short midrange': [160, 94],
      'long midrange': [79, 116], 'corner three': [27, 53], 'above break three': [160, 206],
      'above the break three': [160, 206], 'above break': [160, 206], 'non corner three': [160, 206]};
    const labels = new Map();
    for (const z of zones) {
      const name = z.name.toLowerCase().replace(/[- ]+/g, ' ');
      if (!Object.hasOwn(positions, name)) continue;
      const [x, y] = positions[name], k = x + '-' + y;
      if (labels.has(k)) return '';
      const wide = z.pct >= 100 ? 58 : 50;
      labels.set(k, '<g transform="translate(' + x + ' ' + y + ')"><rect x="' + -wide / 2 + '" y="-12" width="' + wide + '" height="24" rx="7"/>'
        + '<text y="4" text-anchor="middle">' + one(z.pct) + '%</text></g>');
    }
    if (!labels.size) return '';
    return '<figure class="v3s-court" aria-hidden="true"><svg viewBox="-4 -4 328 236" xmlns="http://www.w3.org/2000/svg">'
      + '<g class="v3s-markings"><rect width="320" height="228" rx="8"/><path d="M109 0v122h102V0M19 0v92a152 152 0 0 0 282 0V0"/>'
      + '<circle cx="160" cy="122" r="38"/><path d="M134 26v8a26 26 0 0 0 52 0v-8M141 26h38"/><circle cx="160" cy="32" r="5"/></g>'
      + '<g class="v3s-zones">' + [...labels.values()].join('') + '</g></svg><figcaption>Field goal percentage by zone</figcaption></figure>';
  }
  function shootingPanel(c, data) {
    if (!data) return {};
    const zones = records(data.zones).filter(z => plain(z.name) && positiveCount(z.attempts) && Number.isInteger(z.made)
      && z.made >= 0 && z.made <= z.attempts).map(z => ({...z, name: plain(z.name), pct: z.made * 100 / z.attempts}));
    const tracking = records(data.tracking).filter(t => plain(t.label) && num(t.value) && positiveCount(t.n));
    if (!zones.length && !tracking.length) return {};
    const note = [positiveCount(data.games) ? data.games + (data.games === 1 ? ' game' : ' games') : '',
      positiveCount(data.days) ? 'Last ' + data.days + ' days' : ''].filter(Boolean).join(' · ');
    let body = '';
    if (zones.length) {
      const opp = plain(c.r.player.opponent) || 'Opponent';
      const ranks = zones.some(z => positiveCount(z.opp_rank) && positiveCount(z.teams) && z.opp_rank <= z.teams);
      const compare = zones.some(z => validPct(z.opp_allowed_pct));
      const court = shotCourt(zones);
      body = '<div class="v3s-shot-view">' + court + '<div><div class="v3s-shot-key"><span>Player</span>'
        + (compare ? '<span>' + esc(opp) + ' allowed</span>' : '') + '</div>'
        + zones.map(z => {
          const showRank = positiveCount(z.opp_rank) && positiveCount(z.teams) && z.opp_rank <= z.teams;
          const allowed = validPct(z.opp_allowed_pct) ? z.opp_allowed_pct : null;
          const detail = [num(allowed) ? one(allowed) + '% allowed' : '',
            num(allowed) && positiveCount(z.opp_attempts) ? z.opp_attempts + ' shots' : '',
            showRank ? '#' + z.opp_rank + ' of ' + z.teams : ''].filter(Boolean).join(' · ');
          return '<div class="v3s-shot"><strong>' + esc(z.name) + '</strong><span>' + z.made + ' / ' + z.attempts + ' · <b>'
            + one(z.pct) + '%</b></span><div aria-hidden="true"><i style="width:' + fmt(z.pct) + '%"></i>'
            + (num(allowed) ? '<b style="left:' + fmt(allowed) + '%"></b>' : '') + '</div>'
            + (detail ? '<small>' + esc(detail) + '</small>' : '') + '</div>';
        }).join('') + '</div></div>'
        + (ranks ? '<p>Defense rank compares field goal percentage allowed in each zone. #1 allows the lowest percentage.</p>' : '');
    }
    if (tracking.length) body += (zones.length ? '<h5>Tracked plays</h5>' : '') + '<div class="v3s-facts">'
      + tracking.map(t => fact(window.scoutNames?.measureName?.(t.label) || t.label, one(t.value), [plain(t.unit), t.n + (t.n === 1 ? ' game' : ' games')].filter(Boolean).join(' · '))).join('') + '</div>';
    body += explore(c, ['stats.shot_attempts', 'stats.three_attempts', 'stats.usage_pct', 'stats.minutes']);
    return {shooting: sportPanel(zones.length ? 'Shooting by zone' : 'Tracked plays', note, body, data),
      shootingLabel: zones.length ? 'Shooting' : 'Tracking'};
  }
  function tennisPanel(c, data) {
    if (!data) return {};
    const players = records(data.players).filter(p => plain(p.name));
    if (!players.length || players.length > 2 || unique(players.map(p => plain(p.name).toLowerCase())).length !== players.length) return {};
    const matches = plain(c.r.player.name).toLowerCase();
    if (players.length === 2 && plain(players[1].name).toLowerCase() === matches) players.reverse();
    const surface = plain(data.surface);
    const context = [surface, [3, 5].includes(data.best_of) ? 'Best of ' + data.best_of : '', plain(data.court), plain(data.round)].filter(Boolean);
    const fields = [
      ['Rank', p => positiveCount(p.rank) ? '#' + p.rank : ''],
      ['Ranking points', p => Number.isInteger(p.points) && p.points >= 0 ? p.points.toLocaleString('en-US') : ''],
      ['Seed', p => positiveCount(p.seed) ? String(p.seed) : ''],
      ['Plays', p => plain(p.handedness)],
      ['Last 10', p => plain(p.last10)], ['Streak', p => plain(p.streak)], ['Season', p => plain(p.season)],
      ['Head-to-head', p => plain(p.h2h)], ['Surface', p => plain(p.surface)],
      ['Surface season', p => plain(p.season_surface)], ['Surface H2H', p => plain(p.h2h_surface)]
    ].filter(([, get]) => players.some(get));
    if (!fields.length) return {};
    const title = players.length === 2 ? 'Player comparison' : 'Player profile';
    let body = '<table class="v3s-tennis"><thead><tr><th scope="col">Record</th>'
      + players.map(p => '<th scope="col">' + esc(p.name) + '</th>').join('') + '</tr></thead><tbody>'
      + fields.map(([label, get]) => '<tr><th scope="row">' + esc(label) + '</th>'
        + players.map(p => '<td>' + esc(get(p) || '—') + '</td>').join('') + '</tr>').join('') + '</tbody></table>';
    const groups = new Map();
    for (const row of c.rows) {
      if (!positiveCount(row.opponent_rank)) continue;
      const band = rankBand(row.opponent_rank);
      if (!band) continue;
      if (!groups.has(band[0])) groups.set(band[0], {max: band[1], values: []});
      groups.get(band[0]).values.push(row.value);
    }
    if (groups.size) {
      const means = [...groups].sort(([a], [b]) => a - b).map(([lo, group]) =>
        [lo === 101 ? '101+' : lo + '–' + group.max, group.values.length, avg(group.values)]);
      const max = Math.max(...means.map(([, , value]) => value));
      body += '<h5>' + esc(c.stat) + ' by opponent rank</h5><p>Recorded averages · matches in parentheses</p>'
        + means.map(([label, n, value]) => meter(label + ' (' + n + ')', value, max, one(value))).join('');
    }
    body += explore(c, ['opponent_rank', 'stats.sets_played', 'stats.sets_won']);
    return {court: sportPanel(title, context.join(' · '), body, data),
      courtLabel: players.length === 2 || plain(players[0].name).toLowerCase() === plain(c.r.player.opponent).toLowerCase() ? 'Opponent' : 'Profile'};
  }
  function soccerMarket(c) {
    const t = c.context?.tonight, q = t?.market_quotes, kind = t?.odds_kind;
    if (!q || ![t.win_pct, t.draw_pct, t.opponent_pct].every(validPct) || !c.priceText) return '';
    const team = plain(c.r.player.team), teams = list(c.r.event.teams);
    if (teams.length !== 2 || !teams.includes(team) || teams[0] === teams[1]) return '';
    const other = teams.find(name => name !== team);
    const quotes = [[team, q.team, t.win_pct], ['Draw', q.draw, t.draw_pct], [other, q.opponent, t.opponent_pct]];
    if (!quotes.every(([, v]) => num(v) && ((kind === 'chance' && v > 0 && v < 1)
        || (kind === 'american' && Math.abs(v) >= 100) || (kind === 'decimal' && v > 1)))) return '';
    const title = kind === 'chance' ? 'Match chances' : 'Three-way moneyline';
    return '<div class="v3s-prices"><h5>' + title + '</h5><p>' + esc([plain(t.odds_source),
      kind === 'chance' ? 'Market chances' : 'Percentages exclude the book’s margin'].filter(Boolean).join(' · ')) + '</p>'
      + '<div class="v3s-facts">' + quotes.map(([label, v, pct]) =>
        fact(label, c.priceText(kind, v), kind !== 'chance' ? one(pct) + '%' : '')).join('') + '</div></div>';
  }
  function soccerRole(role) {
    if (/^(g|gk|goalkeeper|keeper)$/i.test(role)) return 'Goalkeepers';
    if (/^(d|df|cb|lb|rb|def|defender|centre[- ]back|center[- ]back|left[- ]back|right[- ]back)$/i.test(role)) return 'Defenders';
    if (/^(m|mf|cm|cdm|cam|mid|midfielder|midfielider|central midfielder|defensive midfielder|attacking midfielder)$/i.test(role)) return 'Midfielders';
    if (/^(f|fw|st|cf|fwd|forward|striker|center forward|centre forward)$/i.test(role)) return 'Forwards';
    return '';
  }
  function soccerList(players) {
    return players.length ? '<ul class="v3s-players">' + players.map(p => '<li><span>' + esc(p.name) + '</span>'
      + (plain(p.role) ? '<small>' + esc(p.role) + '</small>' : '') + '</li>').join('') + '</ul>' : '';
  }
  function soccerTeam(name, players) {
    const starters = players.filter(p => p.starter === true), bench = players.filter(p => p.starter === false);
    const other = players.filter(p => typeof p.starter !== 'boolean');
    const roles = ['Forwards', 'Midfielders', 'Defenders', 'Goalkeepers'].map(label =>
      [label, starters.filter(p => soccerRole(plain(p.role)) === label)]);
    /* A pitch needs all eleven starters and known roles. No depth chart,
       formation or expected starters are inferred from an incomplete roster. */
    const full = starters.length === 11 && unique(starters.map(p => plain(p.name).toLowerCase())).length === 11;
    const pitch = full && roles[3][1].length === 1 && roles.every(([,xs]) => xs.length)
      && roles.reduce((n,[,xs]) => n + xs.length, 0) === starters.length;
    const heading = full ? 'Starting XI' : starters.length + (starters.length === 1 ? ' listed starter' : ' listed starters');
    const group = (label, rows) => rows.length ? '<details><summary>' + label + ' · ' + rows.length + '</summary>'
      + soccerList(rows) + '</details>' : '';
    return '<div class="v3s-team"><h5>' + esc(name) + '</h5>'
      + (starters.length ? '<p>' + heading + (pitch ? ' · Grouped by role' : '') + '</p>' : '')
      + (pitch ? '<div class="v3s-pitch">' + roles.map(([title, rows]) => '<ul aria-label="' + title + '">'
        + rows.map(p => '<li><span aria-hidden="true"></span>' + esc(p.name) + '</li>').join('') + '</ul>').join('') + '</div>'
        + group('Player roles', starters) : soccerList(starters))
      + group('Substitutes', bench) + group('Other listed players', other) + '</div>';
  }
  function soccerShots(c) {
    /* The server pairs markets only on the same historical event, period and
       player. Leave out incomplete pairs, never substitute missing shots. */
    const recorded = c.rows.map(g => {
      const shots = c.r.market.stat === 'shots' ? g.value : g.stats?.shots;
      const target = c.r.market.stat === 'shots_on_target' ? g.value : g.stats?.shots_on_target;
      return {shots, target, opponent: plain(g.opponent), date: g.date.slice(0, 10)};
    }).filter(g => Number.isInteger(g.shots) && Number.isInteger(g.target) && g.target >= 0 && g.shots >= g.target);
    if (!recorded.length) return '';
    const shown = recorded.slice(0, 10), max = Math.max(1, ...shown.map(g => g.shots));
    const count = shown.reduce((sum, g) => sum + g.target, 0), total = shown.reduce((sum, g) => sum + g.shots, 0);
    const scope = plain(c.scope) || plain(c.period);
    return '<h5>Shots on target</h5><p>' + esc(scope ? scope + ' · ' : '') + recorded.length + ' of ' + c.rows.length
      + ' matches have both counts. ' + count + ' of ' + total + ' shots on target in the latest ' + shown.length
      + (shown.length === 1 ? ' match.' : ' matches.') + '</p><ul class="v3s-soccer-shots">'
      + shown.map(g => '<li><span>' + esc(g.opponent || niceDay(g.date)) + (g.opponent ? '<small>' + esc(niceDay(g.date)) + '</small>' : '') + '</span>'
        + '<div aria-hidden="true"><span style="width:' + fmt(100 * g.shots / max) + '%"><i style="width:'
        + fmt(100 * g.target / (g.shots || 1)) + '%"></i></span></div><strong>' + g.target + '<span class="v3s-sr"> on target</span> / '
        + g.shots + '<span class="v3s-sr"> shots</span></strong></li>').join('') + '</ul>';
  }
  function soccerPossession(c) {
    const paired = c.rows.map(g => g.stats).filter(s => validPct(s?.possession) && validPct(s.opponent_possession));
    if (!paired.length) return '';
    return '<h5>Possession</h5><p>Paired averages · ' + paired.length + ' of ' + c.rows.length + ' matches with both teams recorded</p>'
      + '<div class="v3s-facts">' + fact('Player’s team', one(avg(paired.map(s => s.possession))) + '%')
      + fact('Opponent', one(avg(paired.map(s => s.opponent_possession))) + '%') + '</div>';
  }
  function soccerPanel(c, data) {
    const sides = new Map(), form = records(data?.team_form).filter(g => plain(g.label) && (plain(g.value) || num(g.value)));
    for (const p of records(data?.lineup)) {
      const name = plain(p.name), team = plain(p.team);
      if (!name || !team) continue;
      if (!sides.has(team)) sides.set(team, []);
      sides.get(team).push(p);
    }
    const price = soccerMarket(c), shots = soccerShots(c), possession = soccerPossession(c);
    if (!sides.size && !form.length && !price && !shots && !possession) return {};
    const intro = sides.size ? 'Only players listed by the source appear here.' : '';
    let body = '';
    if (sides.size) body += '<div class="v3s-squads">' + [...sides].map(([team, rows]) => soccerTeam(team, rows)).join('') + '</div>';
    if (form.length) body += '<h5>Recent team form</h5><dl class="v3s-team-form">'
      + form.map(g => '<div><dt>' + esc(g.label) + '</dt><dd>' + esc(g.value) + '</dd></div>').join('') + '</dl>';
    body += shots + possession;
    if (body) body += explore(c, ['stats.possession', 'stats.opponent_possession', 'stats.shots_on_target', 'stats.shots']);
    const label = priced => sides.size ? 'Lineups' : shots && !form.length && !priced && !possession ? 'Shots' : 'Teams';
    const make = text => text ? sportPanel(sides.size ? 'Match lineups' : 'Match details', intro, text, data) : '';
    /* bare: the same tab without the match price, for a card whose Matchup tab already prints it (player.js paint3) */
    return {lineups: make(price + body), lineupsLabel: label(!!price), lineupsBare: price ? make(body) : null, lineupsBareLabel: label(false)};
  }
  function panels(c) {
    if (!c.research) return {};
    const extras = c.rows.length ? {odds: oddsPanel(c), role: rolePanel(c)} : {};
    const data = c.research.details || {};
    if (c.r.sport === 'nba') Object.assign(extras, shootingPanel(c, data.shooting));
    if (['nfl', 'cfb'].includes(c.r.sport)) extras.weather = weatherPanel(c, data.weather);
    if (c.r.sport === 'tennis') Object.assign(extras, tennisPanel(c, data.tennis));
    if (c.r.sport === 'soccer') Object.assign(extras, soccerPanel(c, data.soccer));
    return extras;
  }
  V.splits = {prepare, release, picked, panels, controls, log, segments, flags, capture, restore, priorTeams};
})();
