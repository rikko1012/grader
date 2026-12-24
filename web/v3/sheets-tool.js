/* sheets-tool.js (SCOUT_TOOLS_NEW, bundle nba-tools): the NBA / NFL Sheets in the hub, and the kit the compare and player pages share.
   Asked for by tools-new.js when one of them is opened. The rows, sorts and filters are the old page's own (web/sports/*.js, first in this
   bundle) on the same member API; nothing is computed twice.
   One rule on top (kit.board): on an ordinary line the side, the chance, the letter and the stake are the board's own record of that very
   line, found by its id. A line the board does not hold has none of them. Goblins, demons and alternates never carry a letter. */
(function () {
  'use strict';
  const V = window.ScoutV3, T = V && V.tools, S = window.SportsStats, L = window.SportsLabels, R = window.SportsRows, X = window.SportsSheets, C = window.SportsCompare;
  if (!T || T.kit) return;
  const esc = V.esc, nn = x => x !== null && x !== undefined && isFinite(x);
  const txt = s => String(s).replace(/—/g, '–');
  const pct = p => txt(S.pct(p)), line = x => txt(S.line(x)), num = (x, d) => txt(S.num(x, d)), age = (t, n) => txt(S.age(t, n)), when = (t, o) => txt(S.localTime(t, o));
  const DAY = {weekday: 'short', hour: 'numeric', minute: '2-digit'}, SIDE = {over: 'Over', under: 'Under'}, STD = /^(standard|balanced|main|ladder_rung)$/;
  const LGS = {nba: 'NBA', nfl: 'NFL'}, TTL = 120000;

  /* ------------------------------------------------------------------------------------------------ reading the member API */
  let tok = null, exp = 0, base = '', minting = null;
  const mem = new Map();
  const fail = (kind, status) => Object.assign(new Error(kind), {kind, status: status || 0});
  const lost = () => fail(navigator.onLine === false ? 'offline' : 'network');
  /* one refusal alone never says the session ended: /auth/me is asked, as the board does */
  const member = () => fetch('/auth/me', {credentials: 'same-origin', cache: 'no-store'}).then(r => r.json()).then(d => !!d.member, () => true);
  const refused = async st => fail(await member() ? 'busy' : 'auth', st);
  function token(force) {
    if (!force && tok && Date.now() / 1000 < exp - 60) return Promise.resolve();
    return minting || (minting = fetch('/api/sports/token', {credentials: 'same-origin', cache: 'no-store'}).then(async r => {
      const b = await r.json().catch(() => ({}));
      if (r.status === 401 || r.status === 403) throw await refused(r.status);
      if (!r.ok || !b.token) throw fail('busy', r.status);
      tok = b.token; exp = b.exp; base = b.api_base || '';
    }, () => { throw lost(); }).finally(() => { minting = null; }));
  }
  /* -> {data, at, kept}: kept = the read failed and this is the last answer */
  function get(path, params, fresh) {
    const url = path + '?' + new URLSearchParams(params), hit = mem.get(url);
    if (hit && hit.busy) return hit.busy;
    if (hit && !fresh && Date.now() - hit.at < TTL) return Promise.resolve(hit);
    const once = async again => {
      await token(again);
      const r = await fetch(base + url, {headers: {Authorization: 'Bearer ' + tok}, cache: 'no-store'}).catch(() => { throw lost(); });
      const b = await r.json().catch(() => null);
      if (r.status === 401 && !again) return once(true);
      if (r.status === 401 || r.status === 403) throw await refused(r.status);
      if (r.status === 404) throw fail('none', 404);
      if (r.status === 503) throw fail(b && b.error === 'snapshot_not_ready' ? 'building' : 'busy', 503);
      if (!r.ok || !b) throw fail('busy', r.status);
      return {data: b, at: Date.now()};
    };
    const go = once(false).then(v => { mem.set(url, v); if (mem.size > 40) mem.delete(mem.keys().next().value); return v; }, e => {
      if (hit && e.kind !== 'auth' && e.kind !== 'none') { mem.set(url, hit); return {data: hit.data, at: hit.at, kept: e.kind}; }
      mem.delete(url); throw e;
    });
    mem.set(url, Object.assign({}, hit, {busy: go}));
    return go;
  }
  const WHY = {offline: 'You are offline. Connect to the internet and try again.', building: 'This is still being built. It is ready in a few minutes.', none: 'There is nothing here right now.',
    network: 'This did not load. Check your connection.', busy: 'This did not load.'};
  function error(el, e, retry) {
    if (!(e && e.kind)) console.error(e);
    if (e && e.kind === 'auth') el.innerHTML = '<div class="sc-errbox" role="alert">' + V.ICON.alert + '<p>Your session has ended.</p><a class="sc-btn" href="/auth/login">Sign in with Whop</a></div>';
    else V.state(el, 'error', {text: WHY[e && e.kind] || WHY.busy, retry});
  }
  const kept = v => v.kept ? `<p class="vt-say" role="status">${v.kept === 'offline' ? 'You are offline.' : 'The update did not load.'} This is from ${esc(age(new Date(v.at).toISOString()))}. <button type="button" class="vt-link" data-vt="again">Try again</button></p>` : '';

  /* ------------------------------------------------------------------------------------------------ the board's own record of a line */
  const hex = b => Array.from(new Uint8Array(b), x => x.toString(16).padStart(2, '0')).join('');
  const ids = new Map();
  async function idOf(plat, oid) {
    const k = plat + '|' + oid;
    if (!ids.has(k)) ids.set(k, 's-' + hex(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(k))).slice(0, 24));
    return ids.get(k);
  }
  const oidOf = r => C.offerIdOf(r.rid, r.book);
  const plain = r => STD.test(r.variant || 'standard') && !r.oneSided;
  /* the sport's board (the hub's own read), then every ordinary row's id. -> true once the letters can be drawn */
  async function letters(lg, rows) {
    const have = () => Object.keys(V.boardRecs()).some(k => k.startsWith(lg + '|') && k.includes('|s-'));
    if (window.GraderBoard && !have() && await window.GraderBoard.load(lg).catch(() => false)) await new Promise(ok => {      /* the records follow the answer */
      const see = () => { if (have()) done(); }, done = () => { document.removeEventListener('scout-v3-recs', see); ok(); };
      document.addEventListener('scout-v3-recs', see); setTimeout(done, 3000); see();
    });
    if (window.crypto && crypto.subtle) await Promise.all(rows.filter(r => plain(r) && (r.book === 'prizepicks' || r.book === 'underdog')).map(r => idOf(r.book, oidOf(r))));
    return have();
  }
  const recOf = (lg, r) => { const id = ids.get(r.book + '|' + oidOf(r)), x = id && V.boardRecs()[lg + '|' + r.book + '|' + id]; return x && x.offer.line === r.line ? x : null; };
  /* r = a SportsRows.propRow. Its shown numbers become the board's; `ready` false = the board is not here yet */
  function board(lg, r, ready) {
    const mu = r.scout ? r.scout.mu : null, iv = r.scout ? r.scout.iv : null, at = r.scout ? r.scout.at : null;
    Object.assign(r, {grade: null, letter: '', stake: null, note: '', sortKey: null, noLean: null, notValidated: null, rec: null, wait: false, key2: ''});
    if (r.oneSided) return r;
    if (!plain(r)) { r.held = r.heldCode = null; return r; }
    r.held = r.heldCode = null; r.edge = r.gapPts = r.pLean = r.mLean = r.conf = r.lean = null; r.gap = false; r.chanceWithheld = false;
    const b = ready && recOf(lg, r), s = b && b.scout;
    r.wait = !ready;
    r.scout = nn(mu) ? {po: null, pu: null, pp: null, mu, iv, at} : null; r.shown = null;
    if (!b) return r;
    r.rec = b; r.key2 = lg + '|' + r.book + '|' + b.offer.offer_id;
    const d = s.shown && s.shown.basis === 'excl_push' ? s.shown : s, look = window.GraderBoard.look(b);
    r.scout = Object.assign({}, r.scout, {mu: nn(s.projection) ? s.projection : mu, iv: s.range80 || iv, at: s.forecast_at || at, po: null, pu: null, pp: null});
    if (!s.chance_withheld && nn(d.p_over) && nn(d.p_under)) {
      Object.assign(r.scout, {po: d.p_over, pu: d.p_under, pp: s.p_push});
      r.shown = {po: d.p_over, pu: d.p_under, pp: s.p_push, basis: d === s ? 'incl_push' : 'excl_push'};
    }
    const mc = b.market_chance;
    if (mc && nn(mc.p_over) && nn(mc.p_under)) r.market = {po: mc.p_over, pu: mc.p_under, pp: mc.p_push || 0, n: Array.isArray(mc.sources) ? mc.sources.length : nn(mc.sources) ? mc.sources : mc.n || 0};
    /* the board's pair leaves a push out (whole lines): the books' pair is read the same way, or the two would not compare */
    const ms = r.market ? r.market.po + r.market.pu : 0;
    if (r.shown && ms > 0 && ms < .9995 && r.shown.po + r.shown.pu > .9995) { r.shown.basis = 'excl_push'; r.market = Object.assign({}, r.market, {po: r.market.po / ms, pu: r.market.pu / ms, pp: 0}); }
    if (s.std) r.note = 'Graded at ' + line(s.std.line !== undefined ? s.std.line : s.std.n);
    else if (look.kind === 'hold') r.note = s.hold && (s.hold.short || s.hold.label) || '';
    else if (/^[abcd]$/.test(look.kind)) r.letter = look.kind.toUpperCase();
    r.stake = r.note ? null : look.stake;
    if (s.side && r.shown) {
      r.lean = s.side; r.leanOffered = !!(r.offered && r.offered[s.side === 'over' ? 0 : 1]);
      const o = s.side === 'over', m = r.market, sum = m && m.po + m.pu;
      r.pLean = o ? r.shown.po : r.shown.pu;
      if (m && sum > 0) {
        r.mLean = o ? m.po : m.pu; r.edge = 100 * (r.pLean - r.mLean);
        r.gapPts = 100 * (r.shown.po - m.po); r.gap = Math.abs(r.gapPts) >= R.GAP_PTS - 1e-9;
      }
      r.conf = R.confidence(r, Date.now());
    }
    return r;
  }
  const wait = '<i class="vt-wait" aria-hidden="true"></i>';
  /* the pick in one cell: letter, side and stake as on the board */
  function pick(r, big) {
    if (r.wait) return wait;
    if (r.note) return `<span class="vt-note">${esc(r.note)}</span>`;
    const st = r.stake !== null && r.stake !== undefined ? `<small>${big ? 'Stake ' : ''}${esc(r.stake)}U</small>` : '';
    if (r.oneSided) return `<span class="vt-note">${esc(r.oneSided)}</span>`;
    if (!r.lean) return '<span class="vt-none">–</span>';
    const off = r.leanOffered === false ? '<small>Not offered here</small>' : '';
    if (!plain(r)) return `<span class="vt-side ${r.lean}">${SIDE[r.lean]}</span>${off}`;
    if (r.letter) return `<span class="vt-pick"><b class="vt-l ${r.letter.toLowerCase()}">${r.letter}</b><span><b class="vt-side ${r.lean}">${SIDE[r.lean]}</b>${off || st}</span></span>`;
    return `<span class="vt-pick"><span><b class="vt-side ${r.lean}">Lean ${SIDE[r.lean]}</b>${off || st}</span></span>`;
  }

  /* ------------------------------------------------------------------------------------------------ faces and team marks (our own copies) */
  const pics = {};
  const pic = (lg, pid) => { const p = pics[lg] && pics[lg].p, f = p && Object.prototype.hasOwnProperty.call(p, pid) && p[pid]; return f || null; };
  function face(lg, pid, name, size) {
    const f = pic(lg, pid), init = String(name || '').split(/\s+/).map(x => x[0] || '').slice(0, 2).join('').toUpperCase();
    return `<span class="vt-face" style="--s:${size}px" data-face="${esc(lg + '|' + pid)}"><i aria-hidden="true">${esc(init)}</i>${f && f[0] ? img(f[0]) : ''}</span>`;
  }
  const img = src => `<img src="${esc(src)}" alt="" loading="lazy" decoding="async">`;
  document.addEventListener('error', e => { if (e.target.closest && e.target.closest('.vt-face,.vt-mark')) e.target.remove(); }, true);
  const mark = (lg, pid) => { const f = pic(lg, pid); return `<span class="vt-mark" data-mark="${esc(lg + '|' + pid)}">${f && f[1] ? img(f[1]) : ''}</span>`; };
  function faces(lg, root) {
    if (pics[lg]) return;
    pics[lg] = {};
    fetch(`/img/index/${lg}.json`, {credentials: 'same-origin'}).then(r => r.ok ? r.json() : null).then(d => {
      if (!d || !d.p || !Object.keys(d.p).length) { delete pics[lg]; return; }
      pics[lg] = d;
      root.querySelectorAll('[data-face],[data-mark]').forEach(n => {
        const k = n.dataset.face || n.dataset.mark, f = !n.querySelector('img') && k.startsWith(lg + '|') && pic(lg, k.slice(4)), s = f && f[n.dataset.face ? 0 : 1];
        if (s) n.insertAdjacentHTML('beforeend', img(s));
      });
    }, () => { delete pics[lg]; });
  }

  /* ------------------------------------------------------------------------------------------------ one page per tool, kept while the others show */
  let shown = null, popped = 0;
  const scroller = () => { const c = document.getElementById('hub-center'); return c && c.scrollHeight > c.clientHeight && /auto|scroll/.test(getComputedStyle(c).overflowY) ? c : document.scrollingElement; };
  document.addEventListener('scroll', () => { if (shown) shown.vtTop = scroller().scrollTop; }, {capture: true, passive: true});
  window.addEventListener('popstate', () => { popped = Date.now(); });
  T.leave = () => { shown = null; };
  function page(sec, name) {
    let el = sec.querySelector(`:scope>[data-tool="${name}"]`), made = !el;
    sec.querySelectorAll(':scope>:not([data-tool])').forEach(n => n.remove());
    if (made) {
      el = document.createElement('div'); el.className = 'vt vt-' + name; el.dataset.tool = name; sec.appendChild(el);
      el.addEventListener('click', e => { const b = e.target.closest('[data-vt]'); if (b && !b.disabled && el.vtDo && el.vtDo[b.dataset.vt]) { e.preventDefault(); el.vtDo[b.dataset.vt](b, e); } });
    }
    const top = shown !== el && Date.now() - popped < 600 && el.vtTop || 0, move = shown !== el && T.went;
    sec.querySelectorAll(':scope>[data-tool]').forEach(n => { n.hidden = n !== el; });
    shown = el;
    if (move) scroller().scrollTop = top;
    return el;
  }
  const leagues = () => { const a = window.GraderBoard ? window.GraderBoard.sports() : ['nba', 'nfl']; return Object.keys(LGS).filter(l => a.includes(l)); };
  const league = q => { const a = leagues(), l = q.get('lg'); return a.includes(l) ? l : a.includes(UI.lg) ? UI.lg : a[0]; };
  const href = (tool, o) => '#/tools?' + new URLSearchParams(Object.assign({v3: tool}, o));
  const band = (title, meta, more) => `<header class="vt-head"><div><h1 tabindex="-1">${title}</h1><p>${meta}</p></div>${more || ''}</header>`;
  const lgPills = (tool, lg, o) => leagues().length < 2 ? '' : `<div class="vt-seg" role="group" aria-label="League">${leagues().map(l => `<a href="${esc(href(tool, Object.assign({lg: l}, o)))}" data-swap${l === lg ? ' aria-current="page"' : ''}>${LGS[l]}</a>`).join('')}</div>`;
  const select = (key, label, opts, cur) => `<label class="vt-field"><span>${esc(label)}</span><select data-key="${key}">${opts.map(o => `<option value="${esc(o[0])}"${String(o[0]) === String(cur) ? ' selected' : ''}>${esc(o[1])}</option>`).join('')}</select></label>`;
  /* a table that scrolls inside itself says so at its edge only while there is more */
  const wrap = (html, cls) => `<div class="vt-wrap ${cls || ''}" tabindex="0" role="region" aria-label="Table, scrolls sideways">${html}</div>`;

  /* ------------------------------------------------------------------------------------------------ compare: what is on the list */
  const cmpItem = r => ({p: r.book, o: oidOf(r), l: r.line, r: r.rid, k: r.key, pid: r.pid, n: r.player, st: r.stat, e: r.event});
  const canCompare = r => !!(r.rid && r.book && plain(r));
  const cmpBtn = (lg, it, word) => { const on = C.has(C.list(lg), it), what = `${it.n} ${L.statLabel(it.st)} ${line(it.l)}`;
    return `<button type="button" class="vt-cmp${word ? ' vt-btn' : ''}" data-vt="cmp" data-lg="${lg}" data-it="${esc(JSON.stringify(it))}" aria-pressed="${on}" aria-label="${on ? 'Remove from Compare' : 'Compare'}: ${esc(what)}">${on ? V.ICON.check : V.ICON.plus}${word ? `<span>${on ? 'In Compare' : 'Compare'}</span>` : ''}</button>`; };
  const cmpLink = lg => { const n = C.list(lg).length; return `<a class="vt-btn vt-cmplink" href="${esc(href('compare', {lg}))}">Compare${n ? ` <b>${n}</b>` : ''}</a>`; };
  function cmpToggle(b) {
    const lg = b.dataset.lg, it = JSON.parse(b.dataset.it), cur = C.list(lg);
    if (C.has(cur, it)) { C.save(lg, C.remove(cur, it)); V.toast('Removed from Compare'); }
    else {
      const x = C.add(cur, it, C.MAX);
      if (x.status === 'full') { V.toast(`Compare holds ${C.MAX} props. Remove one first.`); return; }
      C.save(lg, x.list); V.toast(`Added to Compare: ${x.list.length} of ${C.MAX}`);
    }
    marks(b.closest('section'));
  }
  function marks(root) {
    root.querySelectorAll('.vt-cmp').forEach(b => { b.outerHTML = cmpBtn(b.dataset.lg, JSON.parse(b.dataset.it), b.classList.contains('vt-btn')); });
    root.querySelectorAll('.vt-cmplink').forEach(a => { a.outerHTML = cmpLink(new URLSearchParams(a.getAttribute('href').split('?')[1]).get('lg')); });
  }

  /* ------------------------------------------------------------------------------------------------ Sheets */
  const LS = 'scout.sports.sheets.v1', PAGE = 150;             /* the old page's own key: its saved filters come along */
  let UI = {};
  try { UI = JSON.parse(localStorage.getItem(LS) || '{}') || {}; } catch (e) { UI = {}; }
  X.keys.pick = r => nn(r.pLean) ? r.pLean : null;
  const save = () => { try { localStorage.setItem(LS, JSON.stringify(UI)); } catch (e) { /* storage off */ } };
  const ui = (lg, sheet) => UI[lg + ':' + sheet] || (UI[lg + ':' + sheet] = Object.assign({sort: sheet === 'consistent' ? 'r10' : 'edge', dir: 'desc'}, X.filterDefaults(sheet)));
  const TITLE = {prizepicks: 'PrizePicks', underdog: 'Underdog', consistent: 'Most consistent'};
  /* key, head, number?, the cell */
  const COLS = [
    ['pick', 'Pick', 0, r => r.key2 ? `<button type="button" class="vt-open" data-hub="slip-card" data-id="${esc(r.key2)}" aria-label="Open ${esc(r.player)}">${pick(r)}</button>` : pick(r)],
    ['cmp', '', 0, (r, lg) => canCompare(r) ? cmpBtn(lg, cmpItem(r)) : ''],
    ['over', 'Over', 1, r => r.wait ? wait : r.offered && !r.offered[0] ? '<span class="vt-none">Under only</span>' : cell(r, 'over')],
    ['under', 'Under', 1, r => r.wait ? wait : r.offered && !r.offered[1] ? '<span class="vt-none">Over only</span>' : cell(r, 'under')],
    ['proj', 'Proj', 1, r => r.scout && nn(r.scout.mu) ? num(r.scout.mu, 1) : '–'],
    ['l10', 'Last 10', 1, (r, lg) => { const h = r.hit && r.hit.l10; return h && h.n ? `${h.o} over, ${h.u} under<small>${h.p ? h.p + ' push · ' : ''}${h.n} games${seasons(h, lg)}</small>` : '–'; }],
    ['market', 'Books', 1, r => r.market ? `${pct(r.market.po)} over<small>${pct(r.market.pu)} under · ${S.plural(r.market.n, 'book')}</small>` : '–'],
    ['edge', 'vs books', 1, r => r.wait ? wait : nn(r.edge) ? `<b class="${r.edge > 0 ? 'vt-up' : ''}">${R.edgeText(r.edge)}</b>${r.gap ? '<small>Far from the books</small>' : ''}` : '–'],
    ['conf', 'Confidence', 1, r => r.conf && nn(r.conf.score) ? `<span title="${esc(r.conf.why.join('; '))}">${r.conf.score} of 5</span>` : r.wait ? wait : '–'],
    ['game', 'Game', 0, r => `${esc(r.matchup)}<small>${esc(when(r.start, DAY))}</small>`]];
  const cell = (r, side) => { const c = X.chanceCell(r, side); return c.p === null ? '–' : `<span${c.title ? ` title="${esc(c.title)}"` : ''}${r.lean === side ? ' class="vt-on"' : ''}>${pct(c.p)}</span>`; };
  const seasons = (h, lg) => { const s = h.seasons || []; return s.length > 1 ? ' · ' + esc(s.map(x => R.seasonLabel(x, lg)).join(' + ')) : ''; };
  const who = (lg, pid, name, team, pos, stat) => `<a class="vt-who" href="${esc(href('player', {id: pid, lg, stat}))}">${face(lg, pid, name, 32)}<span><b>${esc(name)}</b><small>${esc([L.teamTag(team, lg), pos].filter(Boolean).join(' · '))}</small></span></a>`;
  const mult = m => m ? [m[0] ? 'Over ' + S.mult(m[0]) : '', m[1] ? 'Under ' + S.mult(m[1]) : ''].filter(Boolean).join(' · ') : '';
  const kind = r => { const v = X.variantLabel(r.variant); return [v === 'Standard' ? '' : v, mult(r.mult)].filter(Boolean).join(' · '); };
  const head = (key, label, right, st) => { const on = st.sort === key; return `<th scope="col" class="c-${key}${right ? ' num' : ''}"${key === 'cmp' || key === 'pick2' ? '' : ` aria-sort="${on ? st.dir === 'asc' ? 'ascending' : 'descending' : 'none'}"`}>${key === 'cmp' ? '<span class="sc-sr">Compare</span>' : `<button type="button" data-vt="sort" data-sort="${key}">${label}<i aria-hidden="true">${on ? st.dir === 'asc' ? '↑' : '↓' : ''}</i></button>`}</th>`; };

  T.sheets = function (sec, q) {
    const lg = league(q), sheet = TITLE[q.get('sheet')] ? q.get('sheet') : TITLE[UI.last] ? UI.last : 'prizepicks', id = lg + ':' + sheet, el = page(sec, 'sheets');
    if (el.vtId === id) { if (el.vtList !== C.list(lg).length) { el.vtList = C.list(lg).length; marks(el); } return; }
    el.vtId = id; UI.last = sheet; UI.lg = lg; save(); el.vtList = C.list(lg).length;
    const st = ui(lg, sheet), cons = sheet === 'consistent';
    let D = null, all = [], ready = false, open = false, max = PAGE, seq = 0;
    if (UI[id].dir_ === undefined && cons) st.dir_ = 'any';
    el.innerHTML = band('Sheets', cons ? 'How recent games went at today’s line' : 'Every open line in one table', lgPills('sheets', lg, {sheet})) +
      `<nav class="vt-tabs" aria-label="Sheets">${Object.keys(TITLE).map(s => `<a href="${esc(href('sheets', {lg, sheet: s}))}" data-swap${s === sheet ? ' aria-current="page"' : ''}>${TITLE[s]}</a>`).join('')}</nav><div class="vt-body"></div>`;
    const body = el.querySelector('.vt-body'), $ = s => body.querySelector(s);
    faces(lg, el);
    async function load(fresh) {
      const mine = ++seq;
      if (!D) V.state(body, 'loading', {rows: 8, label: 'Loading the sheet'});
      let v;
      try { v = await get('/api/sports/sheets', {league: lg, sheet}, fresh); } catch (e) { if (mine === seq && el.vtId === id) error(body, e, () => load(true)); return; }
      if (mine !== seq || el.vtId !== id) return;
      D = v.data;
      const rows = cons ? D.rows : X.buildRows(D), got = cons ? null : letters(lg, rows);
      ready = false;
      if (got) ready = await Promise.race([got, new Promise(ok => setTimeout(ok, 1500))]) || false;
      if (mine !== seq || el.vtId !== id) return;
      all = cons ? rows : rows.map(r => board(lg, r, ready));
      frame(v);
      if (got && !ready) { const ok = await got; if (mine !== seq || el.vtId !== id) return; ready = true; all = X.buildRows(D).map(r => board(lg, r, true)); paint(); if (!ok) $('.vt-note0').innerHTML = '<p class="vt-say" role="status">The grades did not load. <button type="button" class="vt-link" data-vt="again">Try again</button></p>'; }
    }
    function opts() {
      const seen = {};
      all.forEach(r => { seen[r.stat || r.st] = L.STAT[r.stat || r.st] || L.statLabel(r.statLabel || r.sl); });
      const stats = [['all', 'All stats']].concat(Object.keys(seen).sort((a, b) => seen[a] < seen[b] ? -1 : 1).map(k => [k, seen[k]]));
      const evs = [['all', 'All games']].concat(Object.keys(D.events || {}).sort((a, b) => (D.events[a].s || '') < (D.events[b].s || '') ? -1 : 1).map(k => [k, X.matchup(D.events, k, lg)]));
      const ok = (o, v) => o.some(x => x[0] === v);
      if (!ok(stats, st.stat)) st.stat = 'all';                  /* a saved game or stat that is no longer on the sheet hides nothing */
      if (!ok(evs, st.ev)) st.ev = 'all';
      return select('stat', 'Stat', stats, st.stat) + select('ev', 'Game', evs, st.ev) + (cons
        ? select('dir_', 'Side', [['any', 'Over or Under'], ['over', 'Over'], ['under', 'Under']], st.dir_) + select('min', 'Last 10 at least', [['0', 'Any'], ['60', '6 of 10'], ['70', '7 of 10'], ['80', '8 of 10'], ['90', '9 of 10']], st.min) +
          `<label class="vt-check"><input type="checkbox" data-key="l20"${st.l20 ? ' checked' : ''}><span>Has 20 games</span></label>`
        : select('variant', 'Type', [['all', 'All types'], ['standard', 'Standard'], ['goblin', 'Goblin'], ['demon', 'Demon'], ['alternate', 'Alternate']].concat(sheet === 'underdog' ? [['over only', 'Over only']] : []), st.variant) +
          select('lean', 'Pick', [['any', 'Any'], ['lean', 'Has a side'], ['over', 'Over'], ['under', 'Under']], st.lean) +
          `<label class="vt-check"><input type="checkbox" data-key="gap"${st.gap ? ' checked' : ''}><span>Far from the books</span></label>`);
    }
    /* phones: the heads scroll out of sight, so the order is a choice too */
    const sortBy = () => select('sort', 'Sort by', cons ? [['r10', 'Last 10'], ['r20', 'Last 20'], ['cplayer', 'Player'], ['stat', 'Stat'], ['dir', 'Side'], ['avail', 'Games'], ['game', 'Game']]
      : [['edge', 'Chance vs the books'], ['pick', 'Chance of the pick'], ['over', 'Over'], ['under', 'Under'], ['l10', 'Last 10'], ['market', 'Books'], ['proj', 'Projection'], ['conf', 'Confidence'], ['player', 'Player'], ['stat', 'Stat'], ['line', 'Line'], ['game', 'Game']], st.sort).replace('vt-field', 'vt-field vt-sortby');
    function frame(v) {
      body.innerHTML = `${kept(v)}<div class="vt-note0"></div><div class="vt-bar"><label class="vt-search"><span class="sc-sr">Player or team</span><input type="search" id="vt-q" data-key="q" autocomplete="off" placeholder="Player or team" value="${esc(st.q)}"></label>
        <button type="button" class="vt-btn vt-fbtn" data-vt="filters" aria-expanded="${open}">Filters</button>${cons ? '' : cmpLink(lg)}</div>
        <div class="vt-filters"${open ? '' : ' data-shut'}>${opts()}${sortBy()}<button type="button" class="vt-btn" data-vt="reset">Reset filters</button></div>
        <p class="vt-count"><b aria-live="polite"></b><span>Updated ${esc(age(D.built_at))}</span></p><p class="vt-sortnote" hidden></p>
        ${wrap(`<table class="vt-table"><caption class="sc-sr">${TITLE[sheet]} lines, sort by any head</caption><thead></thead><tbody></tbody></table>`, 'vt-sheet')}
        <button type="button" class="vt-btn vt-more" data-vt="more" hidden></button>
        <details class="vt-det"><summary>${cons ? 'What each column counts' : 'How to read this sheet'}</summary>${cons ? '<ul><li><b>Line.</b> The PrizePicks standard line. Where there is none, Underdog’s main line.</li><li><b>Last 10 and Last 20.</b> How many of the player’s newest games finished on that side of today’s line. A push counts for neither side.</li><li><b>Who is listed.</b> Players with ten games or more. This is history, not a prediction.</li></ul>'
          : `<ul><li><b>Pick.</b> The side, letter and stake on the board. Goblins, demons and alternates have no letter.</li><li><b>Over and Under.</b> Grader’s chance at that line.</li><li><b>Books.</b> What sportsbook prices say at the same line. They do not list goblins or demons.</li>
             <li><b>vs books.</b> Grader’s chance minus the books’ chance on the picked side, in points out of 100. Edge on the board is a different number: it counts the payout.</li><li><b>Far from the books.</b> The two are 10 points or more apart.</li><li><b>Last 10.</b> The player’s last ten games against this line.</li>
             <li><b>Confidence.</b> 1 to 5: higher with a higher chance and a bigger lead over the books, lower with few games or an old line.</li></ul>`}</details>`;
      paint();
    }
    function paint() {
      const pickSort = body.querySelector('[data-key="sort"]'); if (pickSort && pickSort.value !== st.sort) pickSort.value = st.sort;
    const f = cons ? X.consistentFilter(all, {stat: st.stat, ev: st.ev, dir: st.dir_, min: st.min, q: st.q, l20: st.l20}) : X.filterRows(all, st);
      const es = cons ? st : X.effectiveSort(f, st), rows = X.sortRows(f, es.sort, es.dir, D.events), vis = cons ? null : X.visibleCols(f), atDef = X.filtersAtDefault(st, sheet);
      const cols = cons ? null : COLS.filter(c => vis[c[0]] !== false || c[0] !== 'proj' && all.some(r => r.wait) && c[0] !== 'market' && c[0] !== 'l10');
      $('thead').innerHTML = `<tr>${cons ? [['cplayer', 'Player'], ['stat', 'Line'], ['dir', 'Side'], ['r10', 'Last 10', 1], ['r20', 'Last 20', 1], ['last', 'Newest first'], ['avail', 'Games', 1], ['game', 'Game']].map(c => c[0] === 'last' ? '<th scope="col" class="c-last">Newest first</th>' : head(c[0], c[1], c[2], es)).join('')
        : head('player', 'Player', 0, es) + head('stat', 'Stat', 0, es).replace('c-stat', 'c-stat is-own') + head('line', 'Line', 1, es) + cols.map(c => head(c[0], c[1], c[2], es)).join('')}</tr>`;
      $('tbody').innerHTML = rows.slice(0, max).map(cons ? consRow : r => `<tr><th scope="row">${who(lg, r.pid, r.player, r.team, r.ro || r.pos, r.stat)}</th><td class="c-stat is-own">${esc(L.STAT[r.stat] || L.statLabel(r.statLabel))}<small>${esc(kind(r))}</small></td><td class="num c-line"><b>${line(r.line)}</b><small class="vt-ph">${esc(L.STAT[r.stat] || L.statLabel(r.statLabel))}${kind(r) ? `<br>${esc(kind(r)).replace(/ · /g, '<br>')}` : ''}</small></td>` +
        cols.map(c => `<td class="c-${c[0]}${c[2] ? ' num' : ''}">${c[3](r, lg)}</td>`).join('') + '</tr>').join('') ||
        `<tr><td colspan="20" class="vt-empty">${all.length ? 'No lines match these filters.' : 'No open lines on this sheet right now.'}${all.length && !atDef ? ' <button type="button" class="vt-btn" data-vt="reset">Reset filters</button>' : ''}</td></tr>`;
      $('.vt-filters [data-vt="reset"]').disabled = atDef;
      const n = Object.keys(X.filterDefaults(sheet)).filter(k => k !== 'q' && String(st[k] || '') !== String(X.filterDefaults(sheet)[k] || '')).length;
      $('.vt-fbtn').textContent = n ? `Filters · ${n}` : 'Filters';
      $('.vt-count b').textContent = `${S.int(rows.length)} of ${S.int(cons ? D.count : all.length)} lines`;
      const note = $('.vt-sortnote'); note.hidden = !es.fallback || !rows.length; note.textContent = es.fallback ? 'Sorted by last 10: no line here has a book price yet.' : '';
      const more = $('.vt-more'); more.hidden = rows.length <= max; more.textContent = `Show ${Math.min(PAGE, rows.length - max)} more`;
    }
    const share = (w, side) => `${side === 'under' ? w.u : w.o} of ${w.n}`;
    const consRow = r => `<tr><th scope="row">${who(lg, r.pid, r.n, r.tm, r.ro || r.pos, r.st)}</th><td class="c-line"><b>${line(r.l)}</b><small>${esc(L.STAT[r.st] || L.statLabel(r.sl))}</small><small>${r.plat === 'prizepicks' ? 'PrizePicks' : 'Underdog'}</small></td><td><b class="vt-side ${r.side}">${SIDE[r.side]}</b></td>
      <td class="num"><b>${share(r.l10, r.side)}</b><small>${pct(r.r10)}${r.l10.p ? ` · ${r.l10.p} push` : ''}${seasons(r.l10, lg)}</small></td><td class="num">${r.r20 === null ? `–<small>${r.l20.n} games</small>` : `${share(r.l20, r.side)}<small>${pct(r.r20)}</small>`}</td>
      <td class="c-last"><span class="vt-last">${(r.l10.last || []).map(v => `<i class="${S.outcome(v, r.l) === r.side ? r.side : ''}">${line(v)}</i>`).join('')}</span></td><td class="num">${r.avail}</td><td class="c-game">${esc(X.matchup(D.events, r.e, lg))}<small>${esc(when(r.s, DAY))}</small></td></tr>`;
    body.oninput = e => { if (e.target.dataset.key === 'q') { st.q = e.target.value; max = PAGE; save(); paint(); } };
    body.onchange = e => { const k = e.target.dataset.key; if (k === 'sort') st.dir = /^(c?player|game|stat|dir)$/.test(e.target.value) ? 'asc' : 'desc'; if (k && k !== 'q') { st[k] = e.target.type === 'checkbox' ? e.target.checked : e.target.value; max = PAGE; save(); paint(); } };
    el.vtDo = {
      again: () => load(true), cmp: cmpToggle,
      filters: b => { open = !open; b.setAttribute('aria-expanded', open); $('.vt-filters').toggleAttribute('data-shut', !open); },
      reset: () => { Object.assign(st, X.filterDefaults(sheet)); save(); $('#vt-q').value = ''; $('.vt-filters').innerHTML = opts() + sortBy() + '<button type="button" class="vt-btn" data-vt="reset">Reset filters</button>'; paint(); },
      more: () => { max += PAGE; paint(); },
      sort: b => { const k = b.dataset.sort, cur = cons ? st : X.effectiveSort(all, st); if (cur.sort === k) st.dir = cur.dir === 'asc' ? 'desc' : 'asc'; else st.dir = /^(c?player|game|stat|type|dir)$/.test(k) ? 'asc' : 'desc'; st.sort = k; save(); paint(); $(`[data-sort="${k}"]`).focus({preventScroll: true}); }
    };
    load();
  };
  T.kit = {esc, nn, pct, line, num, age, when, txt, DAY, SIDE, LGS, get, error, kept, letters, board, pick, face, mark, faces, page, league, href, band, lgPills, select, wrap, cmpBtn, cmpItem, cmpToggle, canCompare, marks, who, oidOf, plain, mult, wait};
})();
