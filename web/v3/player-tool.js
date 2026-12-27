/* player-tool.js (SCOUT_TOOLS_NEW, bundle nba-tools): the full player page in the hub, and "with and without a teammate", which Compare shows too.
   Everything the old player page held: the player's stats and every line on them, the pick, game history at any line, splits, games without a
   teammate, the matchup, minutes and role, the injury report, book prices, other lines, what the projection uses, and where it came from.
   Numbers: the member API's own (web/sports/stats.js); the pick, chance, letter and stake are the board's (kit.board). */
(function () {
  'use strict';
  const V = window.ScoutV3, T = V && V.tools, K = T && T.kit, S = window.SportsStats, L = window.SportsLabels, R = window.SportsRows, C = window.SportsCompare, W = window.SportsWithout;
  if (!K || T.player) return;
  const {esc, nn, pct, line, num, ago, when, txt, SIDE, href} = K, day = t => txt(S.shortDate(t)), DAYY = {month: 'short', day: 'numeric', year: '2-digit'}, book = p => esc(S.bookName(p).replace(/_/g, ' ').replace(/^[a-z]/, c => c.toUpperCase()).replace(/ au$/, ' AU')), PERIOD = {q1: '1st quarter', q2: '2nd quarter', q3: '3rd quarter', q4: '4th quarter', first_half: '1st half', second_half: '2nd half'}, period = s => PERIOD[s] || s.replace(/_/g, ' ');
  const word = o => o ? `<b class="vt-side ${o}">${o === 'push' ? 'Push' : SIDE[o]}</b>` : '–', tag = o => o ? L.teamTag(o.abbr, String(o.team_id || o.id || '').split(':')[0]) || o.name || '' : '', opp = g => (g.home === false ? '@ ' : 'vs ') + tag(g.opponent);
  const words = s => txt(s === null || s === undefined ? '' : s).replace(/\bhis\b/g, 'the player’s').replace(/\bhe\b/g, 'the player').replace(/ - /g, ', ')
    .replace(/box-score usage proxy/, 'usage estimate from the box score').replace(/\bproxy\b/g, 'estimate');
  const table = (heads, rows, cap) => K.wrap(`<table class="vt-table vt-mini"><caption class="sc-sr">${esc(cap)}</caption><thead><tr>${heads.map(h => `<th scope="col"${h[1] ? ' class="num"' : ''}>${h[0]}</th>`).join('')}</tr></thead><tbody>${rows.map(r => r.sep ? `<tr class="vt-sep"><td colspan="${heads.length}">${r.sep}</td></tr>` : `<tr${r.on ? ' class="is-on"' : ''}>${(r.c || r).map((c, i) => i ? `<td${heads[i][1] ? ' class="num"' : ''}>${c}</td>` : `<th scope="row">${c}</th>`).join('')}</tr>`).join('')}</tbody></table>`);
  /* bars: newest on the right, a dashed line at the prop's line. The table under it says the same in words */
  function bars(list, at, say) {
    const top = Math.max(...list.map(x => x.v), nn(at) ? at : 0) * 1.12 || 1, few = list.length <= 10;
    return `<div class="vt-bars${few ? ' few' : ''}" role="img" aria-label="${esc(say)}"><div class="vt-bars__in">${nn(at) ? `<span class="vt-bars__at" style="bottom:${(100 * at / top).toFixed(1)}%"><b>${line(at)}</b></span>` : ''}${list.map(x => `<span class="vt-b1 ${x.k || ''}${x.brk ? ' brk' : ''}" title="${esc(x.t)}"><i style="height:${Math.max(1, 100 * x.v / top).toFixed(1)}%"></i></span>`).join('')}</div>${few ? `<div class="vt-bars__x">${list.map(x => `<span><b>${esc(x.n)}</b>${esc(x.x)}</span>`).join('')}</div>` : ''}</div>`;
  }

  /* ------------------------------------------------------------------------------------------------ with and without a teammate */
  K.without = function (box, lg, P, games, o) {
    const team = P.team && P.team.team_id, stats = [], seen = {};
    (P.markets || []).forEach(m => { if (!seen[m.stat]) { seen[m.stat] = 1; stats.push([m.stat, L.STAT[m.stat] || m.stat_label, m]); } });
    const say = t => { box.innerHTML = `<p class="vt-say">${t}</p>`; };
    if (!team || !stats.length) { say('No open lines to compare.'); return; }
    const first = m => { const q = (m.quotes || [])[0] || (m.alternates || [])[0]; return q ? q.line : null; };
    V.state(box, 'loading', {rows: 3});
    const go = () => K.get('/api/sports/without', {league: lg, team}).then(v => {
      const idx = v.data, mates = W.teammates(idx, games, P.player_id);
      if (!mates.length) { say('No teammate missed any of this player’s games.'); return; }
      const s0 = stats.find(s => s[0] === o.stat) || stats[0], st = {mate: mates[0].pid, stat: s0[0], line: s0[0] === o.stat && nn(o.line) ? o.line : first(s0[2])};
      box.innerHTML = `<div class="vt-filters vt-in">${K.select('mate', 'Without', mates.map(m => [m.pid, `${m.name}, missed ${m.missed}`]), st.mate)}${K.select('stat', 'Stat', stats, st.stat)}<label class="vt-field"><span>Line</span><input type="number" step="0.5" min="0" inputmode="decimal" data-key="line" value="${nn(st.line) ? st.line : ''}"></label></div><div aria-live="polite"></div>`;
      const out = box.lastChild;
      const paint = () => {
        const open = !!out.querySelector('details[open]'), r = W.split(idx, games, st.mate, st.stat, st.line), name = mates.find(m => m.pid === st.mate).name, at = nn(st.line);
        const col = (t, x) => `<div><h4>${esc(t)}</h4><p><b>${num(x.mean, 1)}</b> average</p><small>Middle ${num(x.median, 1)} · ${S.plural(x.n, 'game')}</small>${x.n && at ? `<small>${x.o} over, ${x.u} under${x.p ? `, ${x.p} push` : ''} at ${line(st.line)}</small><small>Over in ${pct(x.o / x.n)}</small>` : ''}</div>`;
        out.innerHTML = `<div class="vt-two">${col('Without ' + name, r.w)}${col('All other games', r.o)}</div>` + (r.w.n && r.w.n < 5 ? `<p class="vt-fine">Only ${S.plural(r.w.n, 'game')} without ${esc(name)}.</p>` : '') +
          (r.w.n ? `<details class="vt-det vt-sub"${open ? ' open' : ''}><summary>The ${S.plural(r.w.n, 'game')} without ${esc(name)}</summary><div>` + table([['Date'], ['Opponent'], [esc(L.STAT[st.stat] || L.statLabel(st.stat)), 1], [at ? 'At ' + line(st.line) : 'Result'], ['Teammate']], r.without.map(x => [esc(when(x.g.start_utc, DAYY)), esc(opp(x.g)), line(x.v), at ? word(S.outcome(x.v, st.line)) : '–', x.why === 'dnp' ? 'Did not play' : 'No stat line']), 'Games without ' + name) + '</div></details>'
            : `<p class="vt-say">No game with this stat that ${esc(name)} missed.</p>`);
      };
      box.oninput = e => { if (e.target.dataset.key === 'line') { const x = parseFloat(e.target.value); st.line = isFinite(x) ? x : null; paint(); } };
      box.onchange = e => {
        const k = e.target.dataset.key; if (k !== 'mate' && k !== 'stat') return;
        st[k] = e.target.value;
        if (k === 'stat') { st.line = first(stats.find(s => s[0] === st.stat)[2]); box.querySelector('[data-key="line"]').value = nn(st.line) ? st.line : ''; }
        paint();
      };
      paint();
    }, e => { if (e.kind === 'none') say('No finished games of this team are held yet.'); else K.error(box, e, go); });
    return go();
  };

  /* ------------------------------------------------------------------------------------------------ the page */
  const ODD = /^(standard|balanced|main|ladder_rung|one_sided)$/, SOURCE = {espn_gamelog: 'ESPN game log', espn: 'ESPN box score'};
  const PLAIN = {market_only_baseline: 'The chance comes from market prices for this player and stat.', kalshi_quote_time_unknown: 'Kalshi gives no time for its prices, so their age counts from when Grader read them.', between_rungs: 'The line sits between two Kalshi steps, so both are used.',
    same_line: 'Kalshi lists this exact line.', one_sided_shift: 'Read from the nearest Kalshi step and moved to this line.', line_gap_beyond_fitted_range: 'The nearest Kalshi step is far from this line.',
    statistical_only: 'Built from the player’s own game statistics.', deterministic_quadrature: 'Over, Under and Push are read from one projection at this line.'};

  T.player = function (sec, q) {
    const pid = q.get('id') || '', lg = K.LGS[q.get('lg')] ? q.get('lg') : /^nfl:/.test(pid) ? 'nfl' : /^nba:/.test(pid) ? 'nba' : K.league(q), el = K.page(sec, 'player'), id = lg + '|' + pid, want = [q.get('stat'), q.get('market'), q.get('q')].join('|');
    el.vtAt = q.toString();
    if (el.vtId === id) { if (el.vtWant !== want) { el.vtWant = want; if (el.vtPick) el.vtPick(q); } if (el.vtBack) K.back(el); return; }
    el.vtId = id; el.vtWant = want; el.vtPick = null; el.vtLive = null;
    el.innerHTML = `<button type="button" class="vt-back" data-vt="back">${V.ICON.chev}Back</button>` + '<div class="vt-body"></div>';
    const body = el.querySelector('.vt-body'), shut = {};
    let P, games = [], bad = null, list = [], m, pick, sel, own = null, all = false, win = 10, ready = false, rows = new Map(), feats = null, seq = 0, got0 = 0;
    K.faces(lg, el);
    async function load(fresh) {
      const mine = ++seq, here = () => mine === seq && el.vtId === id;
      if (!P) V.state(body, 'loading', {rows: 7, label: 'Loading the player'});
      let v, past, off = null;
      try {
        if (!pid) throw Object.assign(new Error(), {kind: 'none'});
        const hist = K.get('/api/sports/history', {league: lg, id: pid}, fresh).then(h => h.data.games, e => { off = e; return []; });
        v = await K.get('/api/sports/player', {league: lg, id: pid}, fresh); past = await hist;
        if (!v.data.markets.length) throw Object.assign(new Error(), {kind: 'none'});
      } catch (e) {
        if (!here()) return;
        P = null; got0 = e.kind === 'none' ? Date.now() : 0;
        if (e.kind === 'none') noLines(); else K.error(body, e, () => load(true));
        return;
      }
      if (!here()) return;
      const asked = K.letters(lg, v.data.markets.flatMap(x => x.quotes.concat(x.alternates).map(y => ({variant: y.variant, rid: y.record_id, book: y.platform})))), known = await Promise.race([asked, new Promise(ok => setTimeout(ok, 1500))]) || false;
      if (!here()) return;
      P = Object.assign({}, v.data, {kept: v}); games = past; bad = off; ready = known; got0 = v.kept || off ? 0 : v.at;
      K.redraw(el);
      if (!ready) { const ok = await asked; if (!here()) return; ready = true; K.redraw(el); if (!ok) body.insertAdjacentHTML('afterbegin', '<p class="vt-say vt-nog" role="status">The grades did not load. <button type="button" class="vt-link" data-vt="again">Try again</button></p>'); }
    }
    const noLines = () => { body.innerHTML = `<div class="vt-none0"><b>This player has no open lines</b><p>Lines may have been taken down, or the game has started.</p><p><a class="vt-btn vt-main" href="${esc(href('sheets', {lg}))}">Open the ${K.LGS[lg]} sheets</a></p></div>`; };
    /* what is held, as of now: started games and prices past their time are left out, and what the member chose stays */
    const starts = x => { const e = P.next_event && P.next_event.event_id === x.event_id ? P.next_event : (P.events || {})[x.event_id] || {}; return e.start_utc || e.s; };
    const open = () => P.markets.filter(x => !K.gone(starts(x))), held = () => open().map(x => x.key + shownQuotes(x).map(y => y.record_id)).join();
    let drawn = '';
    function soft() {
      if (!P) return;
      drawn = held(); rows.clear();
      list = open().sort((a, b) => (b.primary - a.primary) || (a.stat_label < b.stat_label ? -1 : 1));
      if (!list.length) { el.vtPick = null; noLines(); return; }
      list.forEach(x => shownQuotes(x).forEach(y => rows.set(y.record_id, K.board(lg, rowOf(x, y), ready))));
      el.vtPick = p => { choose(p); draw(); };
      choose(new URLSearchParams(el.vtAt)); K.hold(body, draw);
    }
    el.vtLive = {at: () => got0, load, holds: true, over: () => !!P && held() !== drawn, draw: () => { ready = ready || K.have(lg); soft(); }};
    /* a book's line only while it has a price that is still good (the old page's rule) */
    const sides = y => { const o = {}; y.sides.forEach(x => { o[x.side] = x; }); return {o: o.over || {}, u: o.under || {}}; };
    const shownQuotes = x => x.quotes.concat(x.alternates).filter(y => { const {o, u} = sides(y);
      return S.quoteShown({p: y.platform, t: y.last_seen_at, k: nn(o.bid) ? [o.bid, o.ask] : null, d: o.price_format === 'decimal' || u.price_format === 'decimal' ? [o.offered ? o.price : null, u.offered ? u.price : null] : null}, Date.now()); });
    const range = (ca, mean, iv) => ca && nn(ca.mu) && nn(mean) ? {mu: ca.mu, iv: Array.isArray(iv) ? iv.map(x => nn(x) ? Math.round(100 * Math.max(0, x + ca.mu - mean)) / 100 : x) : iv, moved: true} : {mu: mean, iv};
    /* a player-file quote as the row the kit knows */
    function rowOf(x, y) {
      const {o, u} = sides(y), win10 = n => { const w = S.windowSummary(games, x.stat, y.line, n); return {n: w.n, o: w.over, u: w.under, p: w.push}; }, full = !x.scope || x.scope === 'full_game';
      const r = {pid: P.player_id, player: P.player, team: P.team && P.team.abbr || x.team, stat: x.stat, key: x.key, event: x.event_id, rid: y.record_id, book: y.platform, line: y.line, variant: y.variant, offered: [!!o.offered, !!u.offered], q: y, m: x,
        oneSided: y.variant === 'one_sided' ? (o.offered ? 'Over only' : 'Under only') : '', mult: [o.multiplier, u.multiplier], hit: full ? {l10: win10(10), l5: win10(5)} : null, fresh: true};
      return fill(r);
    }
    function fill(r) {
      const y = r.q, f = P.forecasts[y.forecast_id], lr = y.line_read, src = f || lr && P.forecasts[lr.f], ca = y.cal, n = ca && nn(ca.po) ? ca : f ? {po: f.p_over, pu: f.p_under, pp: f.p_push} : lr ? {po: lr.po, pu: lr.pu, pp: lr.pp} : {}, no = R.chanceWithheld(y), mk = r.m.market ? S.marketFor(r.m.market, y.record_id) : null, a = src ? range(ca, src.projection_mean, (src.detail || {}).interval) : {};
      r.scout = src ? {po: no ? null : n.po, pu: no ? null : n.pu, pp: no ? null : n.pp, mu: a.mu, iv: a.iv, at: src.forecast_at} : null; r.moved = a.moved;
      r.shown = r.scout && nn(r.scout.po) ? {po: n.po, pu: n.pu, pp: n.pp, basis: 'incl_push'} : null;
      r.lean = y.x && y.x.ln && !no ? y.x.ln : null; r.leanOffered = r.lean ? r.offered[r.lean === 'over' ? 0 : 1] : null;
      r.market = mk && S.marketShown(mk) ? {po: mk.po, pu: mk.pu, pp: mk.pp, n: mk.n} : null;
      r.isBook = S.isBook(y.platform); r.edge = null; r.key2 = '';
      return r;
    }
    function choose(p) {
      const was = m, wasSel = sel;
      m = S.playerMarket(list, p.get('stat') || list[0].stat, p.get('market'), p.get('q')); pick = shownQuotes(m).sort((a, b) => rank(a) - rank(b));
      sel = pick.find(y => y.record_id === p.get('q')) || p.get('q') && wasSel && was.key === m.key && pick.find(y => y.platform === wasSel.platform && y.offer_id === wasSel.offer_id) || pick.find(y => rows.get(y.record_id).key2) || pick.find(y => y.forecast_id) || pick[0] || null;
      if (!was || m.key !== was.key || !sel || !wasSel || sel.platform + sel.offer_id !== wasSel.platform + wasSel.offer_id) own = null;
      if (!was || m.key !== was.key) all = false;
    }
    const alt = y => !ODD.test(y.variant || 'standard'), rank = y => (alt(y) ? 10 : 0) + (y.platform === 'prizepicks' ? 0 : y.platform === 'underdog' ? 1 : 2);
    const go = o => T.open(href('player', Object.assign({id: pid, lg, stat: m.stat}, o)), true);
    const same = r => r.shown;

    function draw() {
      const y = sel, r = y && rows.get(y.record_id), f = y && P.forecasts[y.forecast_id], ln = own !== null ? own : y ? y.line : null, full = !m.scope || m.scope === 'full_game', ev = P.next_event, act = document.activeElement, keepF = act && body.contains(act) && act.dataset.f;
      body.querySelectorAll('details[data-d]').forEach(d => { shut[d.dataset.d] = d.open; });
      const was = ['wo', 'fact'].map(k => body.querySelector(`[data-d="${k}"]`)), key = [m.key, ln].join(), key2 = [m.key, y && y.record_id, P.built_at].join();
      const det = (k, t, html, on) => html ? `<details class="vt-det" data-d="${k}"${(k in shut ? shut[k] : on) ? ' open' : ''}><summary>${t}</summary><div>${html}</div></details>` : '';
      const name = L.STAT[m.stat] || m.stat_label, scope = full ? '' : period(m.scope);
      body.innerHTML = `${K.kept(P.kept)}<div class="vt-id">${K.face(lg, pid, P.player, 64)}<div><h1 tabindex="-1">${esc(P.player)}</h1><p>${K.mark(lg, pid)}${esc([P.role || P.position, P.team && P.team.name].filter(Boolean).join(' · '))}</p>${P.injury ? `<p class="vt-inj">${esc(txt(L.injuryText(P.injury.status, P.injury.detail)))}</p>` : ''}</div></div>
        ${ev ? `<p class="vt-next"><span>${ev.home === false ? 'At' : 'Against'} <b>${esc(ev.opponent ? ev.opponent.name || ev.opponent.abbr : 'opponent to be named')}</b>, ${esc(when(ev.start_utc, {weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'}))}</span><button type="button" class="vt-link" data-vt="game">All props in this game</button></p>` : ''}
        <div class="vt-tabs vt-stats" role="group" aria-label="Stat">${list.map((x, i) => `<button type="button" data-vt="stat" data-f="s${i}" data-i="${i}" aria-pressed="${x === m}">${esc(L.STAT[x.stat] || x.stat_label)}${!x.scope || x.scope === 'full_game' ? '' : ` <small>${esc(period(x.scope))}</small>`}</button>`).join('')}</div>
        <div class="vt-cols"><div class="vt-c1">${strip(r)}${y ? block(r, f) : '<p class="vt-say">No line for this stat right now.</p>'}</div>
        <div class="vt-c2">${full ? history(ln, name) + `<details class="vt-det vt-wo" data-d="wo" data-k="${esc(key)}"${shut.wo ? ' open' : ''}><summary>With and without a teammate</summary><div></div></details>` : `<p class="vt-say">Game history covers full games, so none is shown for the ${esc(scope)}.</p>`}
        ${full ? det('match', 'Matchup', matchup(ln, name)) + det('role', lg === 'nba' ? 'Minutes and role' : 'Role and chances', role()) : ''}${det('inj', 'Injury report since this projection', injuries(f))}${det('books', 'Every book on this prop', books(r))}${det('kalshi', 'Kalshi prices', kalshi())}
        ${r && f && r.shown && !r.moved ? det('dist', 'Chances at other lines', other(r, f)) : ''}${f ? det('why', 'What the projection uses', inputs(f)) : ''}${full ? `<details class="vt-det" data-d="fact" data-k="${esc(key2)}"${shut.fact ? ' open' : ''}><summary>Every factor for ${esc(name)}</summary><div></div></details>` : ''}${det('src', 'Where the numbers come from', sources(r, f))}</div></div>`;
      was.forEach(o => K.carry(o, o && body.querySelector(`[data-d="${o.dataset.d}"]`)));
      body.querySelectorAll('.vt-wo[open],[data-d="fact"][open]').forEach(d => { if (!d.querySelector('div').firstChild) lazy(d); });
      const on = body.querySelector('.vt-strip [aria-pressed="true"]'), tab = body.querySelector('.vt-stats [aria-pressed="true"]');
      [on, tab].forEach(b => { const p = b && b.parentNode; if (p && b.offsetLeft + b.offsetWidth > p.clientWidth) p.scrollLeft = b.offsetLeft - 16; });
      if (keepF) { const n = body.querySelector(`[data-f="${keepF}"]`); if (n) n.focus({preventScroll: true}); }
    }
    function lazy(d) {
      const box = d.querySelector('div');
      if (d.dataset.d === 'fact') factors(box);
      else if (bad) box.innerHTML = '<p class="vt-say">Game history did not load.</p>';
      else K.without(box, lg, P, games, {stat: m.stat, line: own !== null ? own : sel ? sel.line : null});
    }
    body.addEventListener('toggle', e => { const d = e.target; if (d.matches && d.matches('[data-d="wo"],[data-d="fact"]') && d.open && !d.querySelector('div').firstChild) lazy(d); }, true);

    const strip = r => pick.length < 2 && !r ? '' : `<div class="vt-strip" role="group" aria-label="Lines">${pick.map((y, i) => { if (!all && alt(y) && y !== sel) return ''; const x = rows.get(y.record_id), c = same(x);
      return `<button type="button" data-vt="quote" data-f="q${i}" data-q="${esc(y.record_id)}" aria-pressed="${y === sel}"><span>${book(y.platform)}</span><b>${line(y.line)}</b><small>${ODD.test(y.variant || 'standard') ? '' : esc(y.variant[0].toUpperCase() + y.variant.slice(1)) + ' · '}${x.oneSided ? x.oneSided : x.wait ? K.wait : c && nn(c.po) ? `O ${pct(c.po)} U ${pct(c.pu)}` : 'No chance'}</small></button>`; }).join('')}${!all && pick.some(y => alt(y) && y !== sel) ? `<button type="button" class="vt-allb" data-vt="all" data-f="all">${pick.filter(y => alt(y) && y !== sel).length} more lines</button>` : ''}</div>`;
    /* the pick on this line, as the board has it */
    function block(r, f) {
      const c = same(r), plain = K.plain(r), off = i => r.offered[i] ? (r.mult[i] && r.mult[i] !== 1 ? `Offered at ${S.mult(r.mult[i])}` : 'Offered') : 'Not offered', b = r.rec, s = r.scout;
      const one = (t, v, n, k) => `<div${r.lean === k ? ' class="is-on"' : ''}><span>${t}</span><b>${v}</b><small>${n}</small></div>`;
      return `<section class="vt-card vt-block"><header><div><h3>${line(r.line)} ${esc(L.STAT[m.stat] || m.stat_label)}</h3><small>${book(r.book)}${r.scout && r.scout.at ? ' · projection ' + ago(r.scout.at) : ''}</small></div>${K.pick(r, true)}</header>
        ${r.oneSided ? '<p class="vt-fine">Grader grades lines that offer both sides.</p>' : r.wait ? `<div class="vt-three">${one('Over', K.wait, '')}${one('Under', K.wait, '')}${one('Projection', K.wait, '')}</div>` : `<div class="vt-three">${one('Over', c && nn(c.po) ? pct(c.po) : '–', off(0), 'over')}${one('Under', c && nn(c.pu) ? pct(c.pu) : '–', off(1), 'under')}${c && c.pp > .0005 ? one('Push', pct(c.pp), 'Stake back') : ''}${one('Projection', s && nn(s.mu) ? num(s.mu, 1) : '–', s && nn(s.mu) && r.displayRange ? `Usually ${line(r.displayRange[0])} to ${line(r.displayRange[1])}` : '')}</div>`}
        ${!r.wait && !r.oneSided && plain && !(c && nn(c.po)) ? `<p class="vt-fine">${esc(why(r))}</p>` : ''}
        ${nn(r.edge) || r.market ? `<p class="vt-fine">${r.market ? `Books: ${pct(r.market.po)} over, ${pct(r.market.pu)} under, from ${S.plural(r.market.n, 'book')}.` : ''}${nn(r.edge) ? ` Grader is ${num(Math.abs(r.edge), 1)} points ${r.edge < 0 ? 'below' : 'above'} the books on this side.` : ''}${r.conf && nn(r.conf.score) ? ` Confidence ${r.conf.score} of 5.` : ''}</p>` : ''}
        <div class="vt-acts">${b && r.lean && r.leanOffered !== false && b.slip_ok !== false && !b.research_only && !b.view_only ? `<button type="button" class="vt-btn vt-main" data-hub="add" data-id="${esc(r.key2)}">Add to slip</button>` : ''}${r.key2 ? `<button type="button" class="vt-btn" data-hub="slip-card" data-id="${esc(r.key2)}">Open card</button>` : ''}${K.canCompare(r) ? K.cmpBtn(lg, C.itemFromPlayer(P, m, r.q), true) : ''}</div></section>`;
    }
    function why(r) {
      const y = r.q;
      if (!r.isBook && !r.rec && (y.forecast_id || y.line_read)) return 'This line is not on the board right now.';
      if (r.rec || R.chanceWithheld(y)) return 'Grader shows no chance on this line.';
      const g = txt((y.not_gradable_because || []).map(L.gateReason).filter(Boolean).join(' ') || '');
      return m.capability !== 'supported' ? 'Grader does not project this stat.' : y.gradable ? 'No projection for this line yet.' : g || 'Grader does not grade this line.';
    }

    function history(ln, name) {
      const h = x => `<section class="vt-card vt-hist"><header><h3>${esc(name)}, game by game</h3></header>${x}</section>`;
      if (bad) return h('<p class="vt-say">Game history did not load. <button type="button" class="vt-link" data-vt="again">Try again</button></p>');
      const has = g => g.participation === 'played' && g.values && nn(g.values[m.stat]);
      if (!games.some(has)) return h('<p class="vt-say">No finished games with this stat yet.</p>');
      const seas = S.seasonGames(games), pool = win === 'season' ? seas.games : games, used = win === 'season' ? pool.filter(has) : pool.filter(has).slice(0, win), sum = S.windowSummary(pool, m.stat, ln, win === 'season' ? null : win), at = nn(ln), out = pool.filter(g => g.participation === 'did_not_play').length;
      const span = win === 'season' ? L.seasonLabel(seas.season, lg) + ' season' : L.spansText(used, lg), brk = (g, i) => i > 0 && String(used[i - 1].season) !== String(g.season);
      const sp = S.splits(games.filter(g => g.participation === 'played').slice(0, 82), m.stat, ln, P.next_event && P.next_event.opponent);
      return h(`<div class="vt-winbar"><div class="vt-seg" role="group" aria-label="Games">${[5, 10, 20, 'season'].map(n => `<button type="button" data-vt="win" data-f="w${n}" data-n="${n}" aria-pressed="${win === n}">${n === 'season' ? 'Season' : 'Last ' + n}</button>`).join('')}</div>
          <label class="vt-field vt-range"><span>Games <output>${win === 'season' ? used.length : win}</output></span><input type="range" min="1" max="20" value="${win === 'season' ? 20 : win}" data-f="range" data-key="range"></label>
          <label class="vt-field vt-ln"><span>Line${own !== null ? ' (yours)' : ''}</span><input type="number" step="0.5" min="0" inputmode="decimal" value="${at ? ln : ''}" data-f="line" data-key="line"></label>${own !== null && sel ? `<button type="button" class="vt-btn" data-vt="ownoff">Back to ${line(sel.line)}</button>` : ''}</div>
        <p class="vt-sum">${at ? `<b class="vt-side over">${sum.over} over</b> <b class="vt-side under">${sum.under} under</b>${sum.push ? ` <b>${sum.push} push</b>` : ''}<span>in ${S.plural(sum.denominator, 'game')} at ${line(ln)}</span>` : ''}</p>
        ${bars(used.slice().reverse().map((g, i, a) => ({v: g.values[m.stat], n: num(g.values[m.stat], 0), k: S.outcome(g.values[m.stat], ln), x: tag(g.opponent), t: `${day(g.start_utc)} ${opp(g)}: ${num(g.values[m.stat], 0)}`, brk: i > 0 && String(a[i - 1].season) !== String(g.season)})), ln, `${name} in the last ${used.length} games, oldest first: ${used.slice().reverse().map(g => num(g.values[m.stat], 0)).join(', ')}`)}
        <dl class="vt-dl"><div><dt>Average</dt><dd>${num(sum.mean, 1)}</dd></div><div><dt>Middle</dt><dd>${num(sum.median, 1)}</dd></div><div><dt>Low to high</dt><dd>${num(sum.min, 0)} to ${num(sum.max, 0)}</dd></div><div><dt>Spread</dt><dd>${num(sum.sd, 1)}</dd></div></dl>
        <p class="vt-fine">${sum.n ? `${esc(day(sum.from))} to ${esc(day(sum.to))}` : ''}${span ? ` · ${esc(span)}` : ''}${typeof win === 'number' && sum.n < win ? ` · ${S.plural(sum.n, 'game')} held` : ''}${out ? ` · did not play in ${out}, not counted` : ''}</p>
        <details class="vt-det vt-sub" data-d="games"${shut.games ? ' open' : ''}><summary>Games as a table</summary><div>${table([['Date'], ['Opponent'], [esc(name), 1], [at ? 'At ' + line(ln) : 'Result']].concat(lg === 'nba' ? [['Minutes', 1]] : []), used.reduce((a, g, i) => { if (brk(g, i)) a.push({sep: esc(L.seasonLabel(g.season, lg)) + ' season'}); a.push([esc(day(g.start_utc)), esc(opp(g)), num(g.values[m.stat], 0), word(S.outcome(g.values[m.stat], ln))].concat(lg === 'nba' ? [num(g.parts.min, 0)] : [])); return a; }, []), 'Games')}</div></details>
        ${sp.length ? `<details class="vt-det vt-sub" data-d="splits"${shut.splits ? ' open' : ''}><summary>Home, away and other splits</summary><div>${table([['Split'], ['Games', 1], ['Average', 1], ['Middle', 1], ['Over', 1], ['Under', 1], ['Push', 1]], sp.map(x => [esc(x.label), x.n, num(x.mean, 1), num(x.median, 1), x.over, x.under, x.push]), 'Splits')}</div></details>` : ''}`);
    }
    const engine = () => { const E = P.factors && P.factors.engine; return ((E && E.by_stat || {})[m.stat] || []).filter(r => nn(r.value) || typeof r.value === 'string' || typeof r.value === 'boolean').filter(r => !/\b(questionable|doubtful|probable|day[-_ ]to[-_ ]day|unconfirmed|uncertain|not validated)\b/i.test(r.label + ' ' + r.value)); };
    const label = s => esc(words(s).replace(/ ?\(?\bproxy\b:?\)?/gi, '').replace(/Success rate/g, 'Successful plays').replace(/success rate/g, 'successful plays'));
    function matchup(ln, name) {
      const o = P.next_event && P.next_event.opponent, code = tag(o) || 'Opponent', dv = engine().filter(r => /^(dvp|dvp_rank|dvp_allowed_pg|opp_pos_allowed|opp_pos_rank|opp_pos_allowed_pg|opp_def_rank)$/.test(r.key));
      const vs = o && o.team_id ? games.filter(g => g.participation === 'played' && g.opponent && g.opponent.team_id === o.team_id && g.values && nn(g.values[m.stat])) : [], s = vs.length && S.windowSummary(vs, m.stat, ln, null);
      return (dv.length ? `<h4>${esc(code)} defense against this position</h4><ul class="vt-kv">${dv.map(r => `<li><span>${label(r.label)}</span><b>${/^(dvp|opp_pos_allowed)$/.test(r.key) ? num(r.value, 2) : /rank/.test(r.key) ? '#' + num(r.value, 0) : num(r.value, 1) + ' a game'}</b></li>`).join('')}</ul>` : '') +
        (s ? `<h4>Past games against ${esc(code)}</h4><ul class="vt-kv"><li><span>Games, ${esc(day(s.from))} to ${esc(day(s.to))}</span><b>${s.n}</b></li><li><span>Average ${esc(name)}</span><b>${num(s.mean, 1)}</b></li><li><span>Middle</span><b>${num(s.median, 1)}</b></li>${nn(ln) ? `<li><span>At ${line(ln)}</span><b>${s.over} over, ${s.under} under${s.push ? `, ${s.push} push` : ''}</b></li>` : ''}</ul>` : '');
    }
    function role() {
      const F = P.factors || {}, part = lg === 'nba' ? 'min' : /rec|targets/.test(m.stat) ? 'targets' : /rush/.test(m.stat) ? 'rush_att' : 'pass_att', lab = {min: 'Minutes', targets: 'Targets', rush_att: 'Carries', pass_att: 'Pass attempts'}[part];
      const g = games.filter(x => x.participation === 'played' && x.parts && nn(x.parts[part])).slice(0, 20).reverse(), E = engine(), groups = {}, val = v => typeof v === 'boolean' ? (v ? 'Yes' : 'No') : typeof v === 'number' ? num(v, Number.isInteger(v) ? 0 : Math.abs(v) < 10 ? 2 : 1) : esc(txt(v));
      E.forEach(r => (groups[r.group] = groups[r.group] || []).push(r));
      return (g.length > 1 ? `<h4>${lab}, last ${g.length} games</h4>` + bars(g.map(x => ({v: x.parts[part], n: num(x.parts[part], 0), x: tag(x.opponent), t: `${day(x.start_utc)} ${opp(x)}: ${num(x.parts[part], 0)}`})), null, `${lab}, oldest first: ${g.map(x => num(x.parts[part], 0)).join(', ')}`) : '') +
        (F.stats && F.stats.length ? table([['Average']].concat(F.stats[0].windows.map(w => [esc(txt(L.windowLabel(w.window, lg)).replace(/^L(?=\d)/, 'Last ')), 1])), F.stats.map(r => [esc(r.label)].concat(r.windows.map(w => `${num(w.mean, 1)}<small>${S.plural(w.n, 'game')}</small>`))), 'Averages by number of games') : '') +
        ((F.context || []).length ? `<h4>This game</h4><ul class="vt-kv">${F.context.map(c => c.key === 'teammates_out' ? `<li><span>${esc(c.label)}${(c.items || []).map(i => `<small>${esc(i.player)}, ${esc(txt(L.injuryText(i.status, i.detail)))}</small>`).join('')}</span><b>${esc(c.value)}</b></li>` : nn(c.value) || typeof c.value === 'string' || typeof c.value === 'boolean' ? `<li><span>${esc(c.label)}</span><b>${c.key === 'rest_days' ? num(c.value, 1) : typeof c.value === 'boolean' ? (c.value ? 'Yes' : 'No') : esc(c.value === 'home' ? 'Home' : c.value === 'away' ? 'Away' : c.value)}</b></li>` : '').join('')}</ul>` : '') +
        (E.length ? `<details class="vt-det vt-sub" data-d="eng"${shut.eng ? ' open' : ''}><summary>${E.length} more numbers for this game</summary><div><p class="vt-fine">For reading only. The projection does not use them. As of ${esc(when(P.factors.engine.as_of))}.</p>` + Object.keys(groups).map(k => `<h5>${esc(k)}</h5><ul class="vt-kv">${groups[k].map(r => `<li><span>${label(r.label)}${r.n || r.source ? `<small>${[r.n ? S.plural(r.n, 'game') : '', r.source ? esc(txt(r.source).replace(/ ?\(.*$/, '')) : ''].filter(Boolean).join(' · ')}</small>` : ''}</span><b>${val(r.value)}</b></li>`).join('')}</ul>`).join('') + '</div></details>' : '');
    }
    function injuries(f) {
      const x = f && P.context_check ? L.contextCheck(P.context_check, f.forecast_at, {time: S.localTime, date: S.shortDate}) : null;
      return x ? `<p class="vt-fine">${esc(txt(x.head))}</p>` + (x.rows.length ? `<ul class="vt-plain">${x.rows.map(r => `<li>${r.own ? '<b>' : ''}${esc(txt(r.text))}${r.own ? '</b>' : ''}</li>`).join('')}</ul>` : `<p>${esc(x.none)}</p>`) : '';
    }
    function books(r) {
      const mk = m.market, list = mk ? S.usableBooks(mk, Date.now()) : [];
      return list.length ? (r && r.market ? `<p>${pct(r.market.po)} over, ${pct(r.market.pu)} under at ${line(r.line)}, from ${S.plural(r.market.n, 'book')}.</p>` : '') + table([['Book'], ['Line', 1], ['Price'], ['Over', 1], ['Read']], list.map(b => [book(b.p), line(b.l), esc(txt(S.bookPrice(b))), esc(txt(S.bookChance(b))), `${ago(b.t)}<small>${b.in ? 'Counted' : 'Not counted'}</small>`]), 'Books') +
        '<p class="vt-fine">Every counted book has one equal vote. A price counts for 15 minutes, with both sides priced, moved to this line where the book’s own line differs. A line’s own book never counts for itself.</p>' : '';
    }
    function kalshi() {
      const k = m.kalshi.filter(x => { const s = x.sides && x.sides[0]; return S.rungShown(x, Date.now()) && s && (nn(s.bid) || nn(s.ask)); });
      return k.length ? table([['Over'], ['Yes bid', 1], ['Yes ask', 1], ['Volume', 1], ['Open', 1], ['Read']], k.map(x => [line(x.line), txt(S.cents(x.sides[0].bid)), txt(S.cents(x.sides[0].ask)), num(x.liquidity.volume, 0), num(x.liquidity.open_interest, 0), ago(x.last_seen_at)]), 'Kalshi prices') : '';
    }
    /* the projection's own spread and its other lines: it stands beside the board's chance, which adds the book prices, so it says which is which */
    function other(r, f) {
      const d = P.forecast_detail[f.forecast_id]; if (!d) return '';
      const b = d.pmf && !d.ladder_withheld ? d.pmf.bins.filter(x => x[2] > .0005) : [], lo = b.length && b[0][0], hi = b.length && b[b.length - 1][0] + b[b.length - 1][1] - 1, cur = own !== null ? own : f.line, rng = x => x[0] + (x[1] > 1 ? ' to ' + (x[0] + x[1] - 1) : '');
      if (!b.length && !(d.ladder || []).length) return '';
      return '<p class="vt-fine">Read from the projection alone. The chance beside the pick also counts book prices, so the two can differ.</p>' + (b.length ? `<div class="vt-dist" role="img" aria-label="Most likely values, from ${lo} to ${hi}">${b.map(x => `<i class="${x[0] > f.line ? 'over' : x[0] + x[1] - 1 < f.line ? 'under' : 'push'}" style="height:${(100 * x[2] / Math.max(...b.map(z => z[2]))).toFixed(1)}%" title="${rng(x)}: ${pct(x[2])}"></i>`).join('')}</div><div class="vt-distx"><span>${lo}</span><span><b class="vt-side under">Under ${line(f.line)}</b> <b class="vt-side over">Over ${line(f.line)}</b></span><span>${hi}</span></div>
        <details class="vt-det vt-sub" data-d="pmf"${shut.pmf ? ' open' : ''}><summary>As a table</summary><div>${table([['Value'], ['Chance', 1]], b.filter(x => x[2] >= .005).map(x => [rng(x), pct(x[2])]), 'Chance of each value')}</div></details>` : '') +
        ((d.ladder || []).length ? table([['Line'], ['Over', 1], ['Under', 1], ['Push', 1], ['<span class="sc-sr">History</span>']], d.ladder.map(x => ({on: x.line === cur, c: [line(x.line), pct(x.p_over), pct(x.p_under), pct(x.p_push), `<button type="button" class="vt-link" data-vt="ladder" data-l="${x.line}" aria-label="History at ${line(x.line)}">History</button>`]})), 'Other lines') : '');
    }
    function inputs(f) {
      const d = f.detail || {}, F = d.factors || [], why = (f.reason_codes || []).map(c => PLAIN[c]).filter(Boolean);
      return (F.length ? table([['Input'], ['Value', 1]], F.map(x => [`${esc(words(x.label))}${x.definition ? `<small>${esc(words(x.definition))}</small>` : ''}`, x.value === null ? '–' : esc(String(x.value))]), 'Inputs') : '') + (why.length ? `<h4>How the number is made</h4><ul class="vt-plain">${why.map(t => `<li>${t}</li>`).join('')}</ul>` : '') +
        (nn(d.median) ? `<p class="vt-fine">Middle value of the projection: ${num(d.median, 1)}.</p>` : '') + ((f.contributions || []).length ? table([['Input'], ['Effect', 1]], f.contributions.map(c => [esc(words(c.label || c.feature)), num(c.value, 2)]), 'Effect of each input') : '');
    }
    async function factors(box) {
      V.state(box, 'loading', {rows: 3});
      let d;
      try { d = feats = feats || await Promise.all([K.get('/api/sports/model/features', {league: lg}), K.get('/api/sports/model/registry', {league: lg})]); } catch (e) { K.error(box, e, () => factors(box)); return; }
      const art = (d[1].data.artifacts || {})[lg], used = art && art.markets && art.markets[m.stat] && art.markets[m.stat].features || [], f = sel && P.forecasts[sel.forecast_id], vals = {}, G = {used: [], tried: [], none: []};
      (f && f.detail && f.detail.factors || []).forEach(x => { if (x.id) vals[x.id] = x.value; });
      (d[0].data.features || []).filter(x => x.sport === lg && (!x.markets || x.markets.includes(m.stat))).forEach(x => {
        const e = x.observed_effect && typeof x.observed_effect === 'object' ? x.observed_effect[m.stat] : null;
        if (used.includes(x.id)) G.used.push([x, x.id in vals ? vals[x.id] === null ? '–' : String(vals[x.id]) : 'Yes']);
        else if (/^part of the sm-1 base/.test(x.treatment || '')) G.used.push([x, 'Yes']);
        else (e && (e.in_model || e.ci || e.not_evaluable_on_tune) ? G.tried : G.none).push([x, 'No']);
      });
      const T3 = {used: 'In the projection', tried: 'Looked at, not in the projection', none: 'Not in the projection'};
      box.innerHTML = Object.keys(T3).filter(k => G[k].length).map(k => `<h4>${T3[k]}</h4>` + table([['Factor'], [k === 'used' ? 'Value' : 'Used', 1]], G[k].map(x => [`${esc(words(x[0].factor))}<small>${esc(words(x[0].definition || ''))}</small>`, esc(x[1])]), T3[k])).join('') || '<p class="vt-say">No factor list for this stat.</p>';
    }
    function sources(r, f) {
      const n = {}; let recs = 0; games.forEach(g => { recs += Object.keys(g.record_ids || {}).length; (g.source || []).forEach(s => { n[s] = (n[s] || 0) + 1; }); });
      const li = (a, b) => b ? `<li><span>${a}</span><b>${b}</b></li>` : '', id = x => `<code>${esc(x)}</code>`;
      return `<ul class="vt-kv">${li('Games held', `${games.length}<small>${S.int(recs)} stat records</small>`)}${li('Game source', esc(Object.keys(n).map(s => `${SOURCE[s] || L.words(s)}, ${n[s]}`).join(' · ')))}${f ? li('Projection made', esc(when(f.forecast_at))) + li('Checked again', f.confirmed_at && f.confirmed_at > f.forecast_at ? esc(when(f.confirmed_at)) : '') : ''}${li('Page built', esc(when(P.built_at)))}${li('Data as of', esc(when(P.as_of)))}</ul>
        <details class="vt-det vt-sub" data-d="ids"${shut.ids ? ' open' : ''}><summary>Record numbers</summary><div><ul class="vt-kv vt-ids">${r ? li('Line', id(r.rid)) : ''}${f ? li('Projection', id(f.forecast_id)) + li('Model', id(f.model_version)) + li('Built from', id(f.artifact_version || '–')) + li('Data', id(f.data_version || '–')) + li('Records read', String((f.input_snapshot_ids || []).length)) : ''}${games.slice(0, 20).map(g => li(esc(day(g.start_utc) + ' ' + opp(g)), id(g.event_record_id))).join('')}</ul></div></details>`;
    }
    const setOwn = x => { own = nn(x) && !(sel && x === sel.line) ? x : null; draw(); };
    body.oninput = e => { if (e.target.dataset.key === 'range') e.target.closest('label').querySelector('output').textContent = e.target.value; };
    body.onchange = e => { if (e.target.closest('.vt-wo')) return; const k = e.target.dataset.key; if (k === 'range') { win = +e.target.value; draw(); } else if (k === 'line') setOwn(parseFloat(e.target.value)); };
    el.vtDo = {
      again: () => load(true), cmp: K.cmpToggle, ownoff: () => setOwn(null), all: () => { all = true; draw(); },
      back: () => { if (T.went) window.history.back(); else T.open(href('sheets', {lg})); },
      game: () => window.GraderBoard.game(lg, P.next_event.event_id),
      stat: b => { const x = list[+b.dataset.i]; go({stat: x.stat, market: x.key || ''}); },
      quote: b => go({stat: m.stat, market: m.key || '', q: b.dataset.q}),
      win: b => { win = b.dataset.n === 'season' ? 'season' : +b.dataset.n; draw(); },
      ladder: b => { setOwn(+b.dataset.l); const h = body.querySelector('.vt-hist'); if (h) h.scrollIntoView({block: 'start'}); }
    };
    load();
  };
})();
