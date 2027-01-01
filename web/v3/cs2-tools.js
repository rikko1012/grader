/* cs2-tools.js (SCOUT_TOOLS_NEW): the CS2 prop grader, the slate and match research as sections of the board's page. tools-new.js asks for this
   file when one of them is opened and calls T.grader / T.slate / T.matches(section, params). Nothing is graded here: a listed line shows the
   board's own record (window.GraderBoard), any other line shows /api/grade's answer. */
(function () {
  'use strict';
  const V = window.ScoutV3, T = V && V.tools, D = document;
  if (!T) return;
  const esc = V.esc, B = () => window.GraderBoard, num = (x) => typeof x === 'number' && isFinite(x);
  const f1 = (x) => (num(x) ? x.toFixed(1) : '–'), pc = (x) => (num(x) ? (100 * x).toFixed(1) + '%' : '–');
  const Side = (s) => (s === 'over' ? 'Over' : s === 'under' ? 'Under' : '');
  const STAT = {kills: 'Kills', hs: 'Headshots'}, SCOPE = {1: ['map1', 'Map 1'], 12: ['maps12', 'Maps 1-2'], 123: ['maps13', 'Maps 1-3']};
  const APP = {underdog: 'Underdog', prizepicks: 'PrizePicks'}, LETTER = /^(?:[AB][+-]?|C|D)$/;
  const store = (box, k, v) => { try { if (v === undefined) return JSON.parse(box.getItem(k)); box.setItem(k, JSON.stringify(v)); } catch (e) { /* storage blocked */ } return null; };
  let box = null, params = null, tool = '';

  /* ---------------------------------------------------------------- reading */
  /* one refusal alone never says the session ended: /auth/me is asked first, as the board does */
  let asked = null;
  const signedIn = () => {
    if (!asked) {
      asked = fetch('/auth/me', {credentials: 'same-origin'}).then((r) => (r.ok ? r.json() : {}), () => ({})).then((d) => !!d.member);
      asked.then(() => setTimeout(() => { asked = null; }, 1000));
    }
    return asked;
  };
  async function once(url, ms, signal) {
    const c = new AbortController(), t = setTimeout(() => c.abort(), ms), stop = () => c.abort();
    if (signal) signal.addEventListener('abort', stop);
    try {
      const r = await fetch(url, {credentials: 'same-origin', headers: {Accept: 'application/json'}, signal: c.signal});
      let doc = null;
      try { doc = await r.json(); } catch (e) { /* not an answer of ours */ }
      return {status: r.status, doc, wait: Number(r.headers.get('Retry-After')) || 0};
    } catch (e) {
      return {status: 0, doc: null};
    } finally { clearTimeout(t); if (signal) signal.removeEventListener('abort', stop); }
  }
  /* -> {doc} or {error, retry, signin}. A network fault, a 502 / 503 / 504 and one refusal are asked once more */
  async function read(url, ms, signal) {
    let x = await once(url, ms, signal);
    const again = x.status === 0 || x.status >= 502 && x.status <= 504 || x.status === 401 && await signedIn();
    if (again && !(signal && signal.aborted)) {
      await new Promise((ok) => setTimeout(ok, 800 + Math.random() * 700));
      if (!(signal && signal.aborted)) x = await once(url, ms, signal);
    }
    if (signal && signal.aborted) return {gone: true};
    if (x.status === 200 && x.doc) return {doc: x.doc};
    if (x.status === 401) return x.doc && x.doc.signed_in || await signedIn() ? {error: 'This did not load. Try again.', retry: true} : {error: 'Your session has ended.', signin: true};
    if (x.status === 429) return {error: 'That was a lot at once. Wait a minute, then try again.', retry: true};
    if (x.status === 400 || x.status === 404) return {error: say(x.doc && x.doc.error) || 'Check the name and the line.', names: x.doc && x.doc.suggestions || [], final: true};
    return {error: 'This did not load. Check your connection and try again.', retry: true};
  }
  /* a server's sentence as a member may read it, or '' */
  const NEVER = /hit\srate|no bet|no play|skip it|shadow|stand-?in for undefined|traceback|exception|bo3\.gg|faceit|unsure|unverified|not confirmed/i;
  function say(t) {
    t = String(t || '').trim();
    if (!t || t.length > 260 || NEVER.test(t)) return '';
    return t.replace(/\b(?:his|her)\b/gi, 'the').replace(/\b(?:he|she|him)\b/gi, 'the player').replace(/\s[-–]\s/g, ', ').replace(/\bUD\b/g, 'Underdog');
  }

  /* ---------------------------------------------------------------- the board's lines */
  const recs = () => { const all = V.boardRecs ? V.boardRecs() : {}; return Object.keys(all).filter((k) => k.startsWith('cs2|')).map((k) => all[k]); };
  const keyOf = (r) => [r.sport, r.offer.platform, r.offer.offer_id].join('|');
  const board = {state: 'idle'};
  function loadBoard() {
    if (board.state !== 'ready') board.state = 'loading';
    const job = B() ? B().load('cs2') : Promise.resolve(false);
    return job.then((ok) => ok, () => false).then((ok) => { board.state = ok || recs().length ? 'ready' : 'error'; board.failed = !ok; return ok; });
  }
  const low = (s) => String(s || '').trim().toLowerCase();
  const flat = (s) => low(s).normalize('NFD').replace(/[\u0300-\u036f]/g, '');
  const nameIs = (r, n) => flat(r.player.name) === flat(n) || flat(r.player.key) === flat(n);
  const typeOf = (r) => r.market.line_type || 'standard';
  /* a listed line for what was typed: the same player, stat, maps, type and number. The app and match that were named decide; else Underdog's, then the next match */
  function listed(q) {
    const got = recs().filter((r) => nameIs(r, q.p) && r.market.stat === q.t && r.market.period === SCOPE[q.sc][0] && typeOf(r) === q.lt && Number(r.offer.line) === Number(q.l) &&
      (!q.bk || r.offer.platform === q.bk) && (!q.vs || q.vs === r.player.opponent || (r.event.teams || []).includes(q.vs) || (r.player.aka || []).includes(q.vs)));
    return got.sort((a, b) => Date.parse(a.event.start_utc) - Date.parse(b.event.start_utc) || (a.offer.platform === 'underdog' ? -1 : 1))[0] || null;
  }
  const query = (r) => ({p: r.player.name, l: String(r.offer.line), t: r.market.stat, lt: typeOf(r), sc: Object.keys(SCOPE).find((k) => SCOPE[k][0] === r.market.period) || '12',
    bk: r.offer.platform, tm: r.player.team || '', vs: r.player.opponent || '', st: r.event.start_utc || ''});

  /* ---------------------------------------------------------------- one line's numbers, the same wherever they are shown
     A listed line: the record the board draws (chance, letter, stake). A typed line of a prop that is listed at another number: its own
     chance only, as the board reads a side line. A typed line of a prop nobody lists: the grade as it was sent. A goblin or a demon never has a
     letter or a stake, whatever its record holds. */
  /* everystake-0101: every line prints a stake; these tools still choose by the model's own */
  const paid = (a) => (a.funded == null ? Number(a.stake) > 0 : a.funded);
  function ofRecord(r) {
    const s = r.scout || {}, look = B() ? B().look(r) : {}, off = look.kind === 'fact', std = typeOf(r) === 'standard';
    return {rec: r, key: keyOf(r), pid: r.player.id, name: r.player.name, team: r.player.team, opp: r.player.opponent, role: r.player.role, start: r.event.start_utc, bo: r.event.best_of, event: r.event.competition,
      stat: r.market.stat, scope: r.market.period_label, line: r.offer.line, type: typeOf(r), app: r.offer.platform, side: off ? null : s.side, p: s.side ? s.p_side : null, push: s.p_push,
      letter: std && !off && LETTER.test(s.grade || '') ? s.grade : '', stake: !std || look.stake == null ? null : look.stake, funded: std && look.funded, proj: s.projection, refuse: B() ? B().refuse(r) : 'not offered',
      l10: ten(B()?.tallies?.(r)?.l10, off ? null : s.side), note: off && s.side ? Side(s.side) + ' is not offered on this line.' : !s.side ? 'This line is being graded. Look again in a minute.' : ''};
  }
  const ten = (h, side) => (h && h.n && side ? h[side] + ' of ' + h.n : '–');
  const home = (q) => recs().filter((r) => nameIs(r, q.p) && r.market.stat === q.t && r.market.period === SCOPE[q.sc][0] && typeOf(r) === 'standard' && (!q.vs || q.vs === r.player.opponent))
    .sort((a, b) => Math.abs(a.offer.line - q.l) - Math.abs(b.offer.line - q.l))[0];
  const hisId = (n) => (recs().find((r) => nameIs(r, n)) || {player: {}}).player.id;
  function ofGrade(d, q) {
    const v = d.verdict || {}, g = d.grade || {}, pb = d.player_block || {}, nm = d.next_match || {}, side = v.side === 'More' ? 'over' : v.side === 'Less' ? 'under' : null;
    const at0 = home(q), std = (g.line_type || q.lt) === 'standard', same = std && at0 && Number(at0.offer.line) === Number(q.l), aside = !std || at0 && !same, own = same ? ofRecord(at0) : null, letter = own ? own.letter : !aside && v.state !== 'SCOUT' && LETTER.test(v.grade || '') && v.grade !== 'C' ? v.grade : '';
    const at = at0 && !same ? [0, at0.offer.line] : /line, ([\d.]+)/.exec(v.stake_reason || '');
    return {rec: null, pid: hisId(q.p) || d.hltv && d.hltv.hltv_id || ((pb.data_source || d.data_source) === 'hltv' && pb.player ? pb.player.id : null), name: pb.player && pb.player.nick || q.p, team: pb.playing_for || pb.current_team, opp: nm.opponent, role: d.role_label, start: nm.start, bo: nm.bo, event: nm.event,
      stat: g.prop || q.t, scope: SCOPE[g.scope || q.sc][1], line: num(g.line) ? g.line : Number(q.l), type: g.line_type || q.lt, app: q.bk, side, p: v.p, push: d.dist_view && d.dist_view.push, letter,
      stake: own ? own.stake : !aside && side && num(v.units) && !v.side_unavailable ? String(v.units) : null, proj: g.withheld ? null : g.lambda_final, refuse: 'not listed', l10: own ? own.l10 : ten(count(series(d), Number(g.line || q.l)), side), nomatch: v.state === 'SCOUT',
      note: v.side_unavailable && side ? Side(side) + ' is not offered on this line.' : at ? 'The letter is given at the standard line, ' + at[1] + '. Here you see the chance only.' : ''};
  }
  const word = (a) => (a.side ? (a.letter ? '' : 'Lean ') + Side(a.side) : '');
  const stakeOf = (a) => '<small>' + (a.letter ? '' : esc(word(a))) + (a.stake != null ? (a.letter ? 'Stake ' : ' · ') + '<b>' + esc(a.stake) + 'U</b>' : '') + '</small>';
  const lean = (a) => (word(a) + ' ' + a.line).trim();
  const bet = (a) => (Side(a.side) ? Side(a.side) + ' ' : '') + a.line;
  const kindOf = (a, sep) => (a.type && a.type !== 'standard' ? (sep || ' ') + a.type : '');           /* goblin, demon: said wherever the line is */

  /* ---------------------------------------------------------------- shared pieces */
  function face(pid, name, cls) {
    return '<span class="c2-face ' + (cls || '') + '" data-c2-pid="' + esc(pid || '') + '"><i aria-hidden="true">' + esc(String(name || '').slice(0, 2).toUpperCase()) + '</i></span>';
  }
  const mark = (team) => '<span class="c2-mark" data-c2-team="' + esc(team || '') + '" aria-hidden="true">' + esc(String(team || '').slice(0, 1).toUpperCase()) + '</span>';
  /* faces and team marks from the page's own picture list (faces.js); what is not there keeps its letters */
  function pictures(again) {
    if (!box || !V.duoPhoto) return;
    let missing = false;
    box.querySelectorAll('[data-c2-pid],[data-c2-team]').forEach((n) => {
      if (n.querySelector('img')) return;
      const f = V.duoPhoto(n.dataset.c2Pid || '', n.dataset.c2Team || ''), url = n.dataset.c2Team != null ? f.logo : f.portrait;
      if (!url) { missing = true; return; }
      const im = D.createElement('img');
      im.alt = ''; im.decoding = 'async'; im.loading = 'lazy';
      im.onload = () => n.classList.add('is-in'); im.onerror = () => im.remove();
      im.src = url; n.appendChild(im);
    });
    if (missing && !again) setTimeout(() => pictures(true), 1800);
  }
  function when(iso) {
    const t = new Date(iso), now = new Date();
    if (!iso || isNaN(t)) return '';
    const h = t.toLocaleTimeString('en-US', {hour: 'numeric', minute: '2-digit'}), days = Math.round((new Date(t).setHours(0, 0, 0, 0) - new Date(now).setHours(0, 0, 0, 0)) / 864e5);
    return days === 0 ? 'Today ' + h : days > 0 && days < 7 ? t.toLocaleDateString('en-US', {weekday: 'short'}) + ' ' + h : t.toLocaleDateString('en-US', {month: 'short', day: 'numeric'}) + ', ' + h;
  }
  const day = (s) => { const t = new Date(String(s).slice(0, 10) + 'T12:00:00Z'); return isNaN(t) ? '–' : t.toLocaleDateString('en-US', {month: 'short', day: 'numeric', timeZone: 'UTC'}); };
  const map = (m) => { const n = String(m || '').replace(/^de_/, ''); return n === 'dust2' ? 'Dust 2' : n ? n[0].toUpperCase() + n.slice(1) : '–'; };
  const kind = (a) => (a.letter ? a.letter[0].toLowerCase() : 'n');
  const seal = (a) => (a.letter ? '<b class="c2-chip c2-' + kind(a) + '" aria-label="Grade ' + esc(a.letter) + '">' + esc(a.letter) + '</b>' : '');
  const fig = (label, value, tone) => '<span class="c2-fig' + (tone ? ' ' + tone : '') + '"><small>' + label + '</small><b>' + value + '</b></span>';
  function gap(a) { return num(a.proj) && num(Number(a.line)) ? a.proj - a.line : null; }
  const signed = (x) => (num(x) ? (x > 0 ? '+' : x < 0 ? '−' : '') + Math.abs(x).toFixed(1) : '–');
  const btn = (act, text, more, cls) => '<button type="button" class="c2-btn ' + (cls || '') + '" data-c2="' + act + '"' + (more || '') + '>' + text + '</button>';
  function seg(label, name, now, list) {
    return '<div class="c2-seg" role="group" aria-label="' + label + '">' + list.map(([v, t]) => '<button type="button" data-c2="set" data-k="' + name + '" data-v="' + v + '" aria-pressed="' + (String(now) === String(v)) + '">' + t + '</button>').join('') + '</div>';
  }
  const pick = (label, name, now, list) => '<label class="c2-field"><span>' + label + '</span><select data-c2-set="' + name + '">' + list.map(([v, t]) => '<option value="' + v + '"' + (String(now) === String(v) ? ' selected' : '') + '>' + t + '</option>').join('') + '</select></label>';
  const wide = (label, head, rows) => '<div class="c2-wide" tabindex="0" role="region" aria-label="' + esc(label) + '"><table><thead><tr>' + head.map((h) => '<th scope="col">' + h + '</th>').join('') + '</tr></thead><tbody>' +
    rows.map((r) => '<tr' + (r.cls ? ' class="' + r.cls + '"' : '') + '>' + r.map((c, i) => (i ? '<td>' + c + '</td>' : '<th scope="row">' + c + '</th>')).join('') + '</tr>').join('') + '</tbody></table></div>';
  const part = (title, body, sub) => (body ? '<section class="c2-part"><h3>' + title + (sub ? ' <small>' + sub + '</small>' : '') + '</h3>' + body + '</section>' : '');
  const fact = (k, v) => (v || v === 0 ? '<div><dt>' + k + '</dt><dd>' + v + '</dd></div>' : '');
  const facts = (h) => (h ? '<dl class="c2-facts">' + h + '</dl>' : '');
  function problem(e, act) {
    return '<div class="sc-errbox" role="alert">' + V.ICON.alert + '<p>' + esc(e.error) + '</p>' + (e.signin ? '<a class="sc-btn" href="/auth/login">Sign in with Whop</a>' : e.retry ? '<button type="button" class="sc-btn" data-c2="' + act + '">Try again</button>' : '') + '</div>' +
      (e.names && e.names.length ? '<p class="c2-sub">Did you mean</p><div class="c2-row">' + e.names.slice(0, 5).map((n) => btn('name', esc(n), ' data-v="' + esc(n) + '"', 'is-small')).join('') + '</div>' : '');
  }
  const TABS = [['grader', 'One prop'], ['slate', 'Slate'], ['matches', 'Matches']], TITLE = {grader: 'Prop grader', slate: 'Slate', matches: 'Match research'}, SUB = {grader: 'Any CS2 player, any line', slate: 'Up to 15 props at once', matches: 'Every open line, match by match'};
  function frame(body) {
    return '<div class="c2"><header class="c2-head"><div><h1 tabindex="-1">' + TITLE[tool] + '</h1><p>' + SUB[tool] + '</p></div></header><nav class="c2-tabs" aria-label="CS2 tools">' +
      TABS.map(([k, t]) => '<a href="/#/tools?v3=' + k + '"' + (k === tool ? ' aria-current="page"' : '') + '>' + t + '</a>').join('') + '</nav>' + body + '</div>';
  }
  const on = () => box && !box.hidden && box.querySelector('.c2');
  const $ = (s) => box && box.querySelector(s);
  /* the address holds what is asked, so a reload, a shared link and the app's own place bring it back */
  function address(q) {
    const s = new URLSearchParams({v3: tool});
    Object.keys(q).forEach((k) => { if (q[k]) s.set(k, q[k]); });
    params = s.toString();
    try { history.replaceState(history.state, '', location.pathname + location.search + '#/tools?' + params); } catch (e) { /* history blocked */ }
  }
  function copy(text, done) {
    const ok = () => V.toast(done), no = () => V.toast('Copying is blocked in this browser.');
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(ok, no); else no();
  }
  const pickLine = (a) => a.name + ' ' + (word(a) || '') + ' ' + a.line + ' ' + STAT[a.stat] + ' ' + a.scope + (a.type !== 'standard' ? ' ' + a.type : '') + ' · ' + pc(a.p) + (a.letter ? ' · ' + a.letter : '') + (a.stake != null ? ' · ' + a.stake + 'U' : '');
  const openCard = (key, tab) => '<button type="button" class="c2-btn" data-hub="expand" data-id="' + esc(key) + '">' + (tab || 'Player card') + '</button>';

  /* ================================================================ the prop grader */
  const G = {q: null, a: null, d: null, err: null, busy: false, tab: store(sessionStorage, 'scout-c2-tab') || 'overview', mp: null, set: {}};
  const EMPTY = () => ({p: '', l: '', t: store(localStorage, 'cs2s_prop') === 'hs' ? 'hs' : 'kills', lt: 'standard', sc: '12', bk: '', tm: '', vs: '', st: ''});
  const TRY = [['ZywOo', '27.5', 'kills'], ['donk', '30.5', 'kills'], ['m0NESY', '14.5', 'hs']];
  const TYPES = [['standard', 'Standard'], ['goblin', 'Goblin'], ['demon', 'Demon']], MAPS = [['12', 'Maps 1-2'], ['123', 'Maps 1-3'], ['1', 'Map 1']];
  const recent = () => { const seen = {}, l = store(localStorage, 'cs2s_hist'); return (Array.isArray(l) ? l : []).filter((x) => { const k = low(x && x.p) + '|' + (x && x.t); return x && x.p && !seen[k] && (seen[k] = 1); }).slice(0, 8); };
  function remember(a, q) {
    const old = recent().filter((x) => low(x.p) !== low(a.name) || x.t !== a.stat);
    store(localStorage, 'cs2s_hist', [{p: a.name, l: a.line, t: a.stat, lt: a.type, sc: q.sc, g: a.nomatch ? 'SCOUT' : a.letter || 'LEAN', s: a.side === 'over' ? 'More' : 'Less', u: Number(a.stake) || 0, pc: a.p, at: Date.now()}].concat(old).slice(0, 8));
  }
  T.grader = function (sec, q) {
    if (!enter('grader', sec, q)) return;
    const was = store(sessionStorage, 'scout-c2-form'), n = EMPTY();
    if (q.get('p')) {
      ['p', 'l', 'bk', 'tm', 'vs', 'st'].forEach((k) => { n[k] = q.get(k) || ''; });
      n.t = q.get('t') === 'hs' ? 'hs' : 'kills'; n.lt = /^(?:goblin|demon)$/.test(q.get('lt')) ? q.get('lt') : 'standard'; n.sc = SCOPE[q.get('sc')] ? q.get('sc') : '12';
      if (!APP[n.bk]) n.bk = '';
    } else if (was && was.p) Object.assign(n, was, {bk: '', tm: '', vs: '', st: ''});
    if (n.p && G.a && G.q && same(n, G.q)) Object.assign(n, G.q); else if (q.get('p')) Object.assign(G, {a: null, d: null, err: null, mp: null});
    G.q = n; G.open = !q.get('p');
    box.innerHTML = frame('<form class="c2-form" autocomplete="off" novalidate><div class="c2-asked" id="c2-asked" hidden></div><div class="c2-who-in"><label class="c2-field"><span>Player</span><input id="c2-player" type="text" maxlength="40" placeholder="ZywOo" autocapitalize="none" autocorrect="off" spellcheck="false" role="combobox" aria-expanded="false" aria-controls="c2-names" aria-autocomplete="list"></label>' +
      '<ul id="c2-names" role="listbox" aria-label="Players" hidden></ul></div><div id="c2-lines" class="c2-lines"></div>' +
      '<div class="c2-in2"><label class="c2-field"><span>Line</span><input id="c2-line" type="text" inputmode="decimal" maxlength="6" placeholder="27.5"></label><div id="c2-stat" class="c2-field"></div></div>' +
      '<div class="c2-in2">' + pick('Maps', 'sc', n.sc, MAPS) + pick('Line type', 'lt', n.lt, TYPES) + '</div><button type="submit" class="c2-btn is-main">Grade</button></form><div id="c2-out" aria-live="polite"></div><div id="c2-more"></div>');
    $('#c2-player').value = n.p; $('#c2-line').value = n.l;
    paintForm(); paintAnswer(); paintMore(); focusTitle();
    loadBoard().then(() => { if (tool !== 'grader' || !on()) return; paintForm(); if (q.get('p') && n.p && n.l && !G.a && !G.busy) grade(); else if (G.a) relook(); });
  };
  const same = (a, b) => low(a.p) === low(b.p) && Number(a.l) === Number(b.l) && a.t === b.t && a.lt === b.lt && a.sc === b.sc && (a.vs || '') === (b.vs || '') && (a.bk || '') === (b.bk || '');
  /* the board's lines in its own order: previous and next from the one on screen */
  function turn(n) {
    const l = recs().filter((x) => x.scout.side && B().look(x).kind !== 'fact'), i = G.a && G.a.key ? l.findIndex((x) => keyOf(x) === G.a.key) : -1;
    return i < 0 || l.length < 2 ? null : l[(i + n + l.length) % l.length];
  }
  /* once a line is graded the form steps aside: what was asked, and Change */
  function step(done, what) {
    const f = $('.c2-form'), a = $('#c2-asked');
    if (!f) return;
    f.classList.toggle('is-done', !!done); if (!a) return;
    a.hidden = !done; a.innerHTML = what ? '<p>' + what + '</p><span>' + (turn(0) ? btn('turn', '‹', ' data-v="-1" aria-label="Previous line on the board"', 'is-text is-arrow') + btn('turn', '›', ' data-v="1" aria-label="Next line on the board"', 'is-text is-arrow') : '') + btn('change', 'Change', '', 'is-text') + '</span>' : '';
  }
  function paintForm() {
    const q = G.q, el = $('#c2-stat');
    if (!el) return;
    step(!G.open && (G.a || G.busy), '<b>' + esc(q.p) + ' ' + esc(q.l) + '</b> ' + STAT[q.t] + (q.sc !== '12' ? ', ' + SCOPE[q.sc][1] : '') + (q.lt !== 'standard' ? ', ' + q.lt : ''));
    el.innerHTML = '<span id="c2-stat-l">Stat</span>' + seg('Stat', 't', q.t, [['kills', 'Kills'], ['hs', 'Headshots']]);
    ['sc', 'lt'].forEach((k) => { $('[data-c2-set="' + k + '"]').value = q[k]; });
    const mine = q.p ? recs().filter((r) => nameIs(r, q.p)).sort((a, b) => Date.parse(a.event.start_utc) - Date.parse(b.event.start_utc) || (a.market.stat === 'kills' ? -1 : 1)) : [];
    $('#c2-lines').innerHTML = !mine.length ? (q.p.length > 1 && board.state === 'ready' && recs().some((r) => flat(r.player.name).startsWith(flat(q.p))) ? '' : q.p.length > 1 && board.state === 'ready' && G.known === low(q.p) ? '<p class="c2-sub">Not listed on an app right now. Type a line.</p>' : '')
      : '<p class="c2-sub">Listed now</p><div class="c2-scroll">' + mine.map((r) => '<button type="button" class="c2-pill' + (G.a && G.a.key === keyOf(r) && !G.open ? ' is-now' : '') + '" data-c2="posted" data-id="' + esc(keyOf(r)) + '"><small>' + esc(r.offer.platform_label) + '</small><b>' + esc(r.offer.line) + '</b> ' + STAT[r.market.stat] +
        (typeOf(r) !== 'standard' ? ' ' + typeOf(r) : '') + (r.market.period !== 'maps12' ? ' ' + esc(r.market.period_label) : '') + '</button>').join('') + '</div>';
  }
  function paintMore() {
    const h = recent(), el = $('#c2-more'), tray = compareHtml();
    if (!el) return;
    el.innerHTML = tray + (h.length ? '<section class="c2-part"><h3>Recent ' + btn('forget', 'Clear', '', 'is-text') + '</h3><div class="c2-list">' + h.map((x, i) => '<button type="button" class="c2-line" data-c2="recent" data-i="' + i + '"><b>' + esc(x.p) + '</b><span>' + (x.g === 'LEAN' || x.g === 'SCOUT' ? 'Lean ' : '') +
      (x.s === 'More' ? 'Over ' : 'Under ') + esc(x.l) + ' ' + STAT[x.t === 'hs' ? 'hs' : 'kills'] + '</span><em>' + pc(x.pc) + '</em></button>').join('') + '</div></section>'
      : G.a || G.busy ? '' : '<section class="c2-part"><h3>Try one</h3><div class="c2-row">' + TRY.map((x, i) => btn('try', x[0] + ' ' + x[1] + ' ' + STAT[x[2]], ' data-i="' + i + '"', 'is-small')).join('') + '</div></section>') +
      '<details class="c2-how"><summary class="t-more">How grades work</summary><p>The projection is the total Grader expects, from the player’s official maps on HLTV: kills per round with recent months counting most, headshots per kill, the opponent, and LAN or online.</p>' +
      '<p>The chance compares that projection with your line. On a whole number, landing on it is a push. Kills chances stop at 78%.</p><p>Letters: A+ from 80%, A 74%, A- 68%, B+ 63%, B 57%, B- 55%. Under that it reads Lean Over or Lean Under. D: the only side offered is under 50%. Letters and stakes are for the standard line only.</p>' +
      '<p>Stakes: A+ 3U, A 2U, A- 1.5U, B+ 1U, B, B- and a lean 0.5U, D 0.1U. A stand-in, few recent maps or a weak price can lower the stake, never the chance.</p><p>Every chance is the model’s estimate.</p></details>';
  }
  let run = null, clock = null;
  async function grade() {
    const q = G.q, line = Number(String(q.l).replace(',', '.'));
    names([]);
    if (!q.p.trim()) return miss('#c2-player', 'Type a player.');
    if (!(line > 0)) return miss('#c2-line', 'Type the line, for example 27.5.');
    q.p = q.p.trim(); q.l = String(line);
    if (run) run.abort();
    G.open = false;
    const mine = run = new AbortController(), rec = listed(q);
    if (rec) { const r = query(rec); q.p = r.p; if (!q.vs) Object.assign(q, {tm: r.tm, vs: r.vs, st: r.st, gradeBk: r.bk}); }
    Object.assign(G, {busy: true, err: null, d: null, mp: null, a: rec ? ofRecord(rec) : null, t0: Date.now()});
    store(sessionStorage, 'scout-c2-form', q); store(localStorage, 'cs2s_prop', q.t);
    address({p: q.p, l: q.l, t: q.t, lt: q.lt === 'standard' ? '' : q.lt, sc: q.sc === '12' ? '' : q.sc, bk: q.bk, tm: q.tm, vs: q.vs, st: q.st});
    $('#c2-player').value = q.p; $('#c2-line').value = q.l;
    paintForm(); paintAnswer(); paintMore();
    clearInterval(clock); clock = setInterval(() => { const n = $('[data-c2-s]'); if (n) n.textContent = Math.round((Date.now() - G.t0) / 1000) + ' s'; }, 1000);
    const x = await read('/api/grade?' + new URLSearchParams(Object.entries({player: q.p, line: q.l, prop: q.t, line_type: q.lt, maps: q.sc, match: q.match || '', opponent: q.vs, team: q.tm, start: q.st, book: q.bk || q.gradeBk || ''}).filter((e) => e[1])), 90000, mine.signal);
    if (x.gone || run !== mine) return;
    clearInterval(clock); G.busy = false;
    if (x.doc) { G.d = x.doc; const r = listed(q); G.a = r ? ofRecord(r) : ofGrade(x.doc, q); if (G.a.side) remember(G.a, q); } else G.err = x;
    if (G.err) G.open = true;
    if (tool === 'grader' && on()) { paintForm(); paintAnswer(); paintMore(); }
  }
  /* the board was read again: a listed line's answer follows it */
  function relook() { const r = G.q && listed(G.q); if (G.a && !G.busy && (r || G.d && !G.a.rec)) { const n = r ? ofRecord(r) : ofGrade(G.d, G.q); if (JSON.stringify([n.p, n.letter, n.stake, n.side]) !== JSON.stringify([G.a.p, G.a.letter, G.a.stake, G.a.side]) || r && !G.a.rec) { G.a = n; paintAnswer(); } } }
  function miss(sel, text) { const el = $(sel); G.err = null; G.open = true; paintForm(); $('#c2-out').innerHTML = '<p class="c2-hint" role="alert">' + text + '</p>'; if (el) el.focus(); }
  const missing = (d) => { const g = d && d.grade || {}; return !!(g.withheld || !('p_more' in g)); };

  /* why a stake is lower than its letter: the server's own short reasons, in member words */
  const CAPS = [[/small sample|recent Maps|no Maps 1-2/, 'few recent maps'], [/thin market/, 'little betting on this match'], [/bookmaker price/, 'only one bookmaker’s price'], [/no betting market/, 'no betting market for this match'], [/stand-in/, 'a stand-in'],
    [/long break/, 'a month or more without an official map'], [/recent record disagrees|FORM FIGHT|TAPE FIGHT/i, 'the last 10 at this line point the other way'], [/same-match|exposure/, 'other picks on the same team'], [/not on the listed team/, 'not on this team’s roster'], [/AWPer on a headshot/, 'an AWPer on a headshots line']];
  function lower(v, g) {
    const t = [v.cap_reason, v.stake_reason, g.zero_reason, g.form_fight || g.tape_fight ? 'TAPE FIGHT' : ''].join('; '), w = CAPS.filter((c) => c[0].test(t)).map((c) => c[1]);
    return w.length ? 'Lower stake: ' + w.join(', ') + '.' : '';
  }
  function answerHead(a, d) {
    const other = num(a.p) ? 1 - a.p : null, over = a.side === 'over' ? a.p : other, lines = [];
    const g = d && d.grade || {}, pb = d && d.player_block || {}, nm = d && d.next_match || {}, v = d && d.verdict || {};
    if (a.note) lines.push(a.note);
    if (a.nomatch) lines.push('No match scheduled for this team yet, so there is nothing to enter.');
    if (a.type !== 'standard') lines.push('Goblin and demon lines are Over only.');
    if (pb.standin_for) lines.push('Stand-in for ' + pb.standin_for + '.');
    if (d && a.stake != null) lines.push(lower(v, g));
    if (v.kept_from_board || d && d.hltv_outage) lines.push('This is the last grade for the line' + (v.graded_at ? ', from ' + when(v.graded_at) : '') + '.');
    if (nm.bo === 1 && g.scope !== '1') lines.push('This match is a best of 1. Grade Map 1 instead.');
    if (g.scope === '123') lines.push(nm.bo === 5 ? 'Best of 5: maps 1 to 3 are always played.' : 'Map 3 counts in full. If the series ends 2-0 Underdog voids the pick' + (num(g.p_map3) ? ' (map 3 is played ' + pc(g.p_map3) + ' of the time).' : '.'));
    if (a.stat === 'hs' && a.line >= 24) lines.push(a.line + ' headshots is the size of a kills line.');
    if (a.stat === 'kills' && a.line <= 12 && g.scope !== '1') lines.push(a.line + ' kills is the size of a headshots line.');
    if (d && !a.rec && a.refuse === 'not listed' && !a.nomatch) lines.push('No app lists this exact line right now.');
    const can = a.rec && !a.refuse, onSlip = a.rec && B().on(a.rec);
    const own = a.rec && !onSlip && window.scoutOwnAdd ? window.scoutOwnAdd(a.rec) : '';        /* a pick for the member's own slip at 0U */
    return '<div class="c2-who">' + face(a.pid, a.name, 'is-big') + '<div><h2>' + esc(a.name) + '</h2><p>' + [a.role, a.team && a.opp ? esc(a.team) + ' vs ' + esc(a.opp) : esc(a.team || '')].filter(Boolean).join(' · ') + '</p><p>' + [when(a.start), a.rec ? esc(a.rec.offer.platform_label) : 'Typed line'].filter(Boolean).join(' · ') + '</p></div>' +
      '<div class="c2-bet"><b>' + esc(bet(a)) + '</b><span>' + STAT[a.stat] + '</span><span class="c2-dim">' + esc(a.scope) + (a.type !== 'standard' ? ' · ' + a.type[0].toUpperCase() + a.type.slice(1) : '') + '</span></div></div>' +
      '<div class="c2-nums">' + seal(a) + '<span class="c2-pct"><b>' + pc(a.p) + '</b>' + stakeOf(a) + '</span>' +
      fig('Proj', f1(a.proj)) + fig('Vs line', signed(gap(a)), gap(a) == null ? '' : gap(a) > 0 === (a.side === 'over') ? 'is-good' : 'is-poor') + fig('Last 10', a.l10) + '</div>' +
      (num(over) ? '<div class="c2-two" role="img" aria-label="Over ' + pc(over) + ', Under ' + pc(1 - over) + '"><i style="width:' + (100 * over).toFixed(1) + '%"></i><i></i></div><p class="c2-two-l"><span><b>Over</b> ' + pc(over) + '</span>' + '<span><b>Under</b> ' + pc(1 - over) + '</span></p>' : '') +
      (lines.some(Boolean) ? '<ul class="c2-say">' + lines.filter(Boolean).map((t) => '<li>' + esc(t) + '</li>').join('') + '</ul>' : '') +
      '<div class="c2-acts">' + (a.rec ? btn('add', onSlip ? 'On slip' : own && !(window.scoutSize && window.scoutSize.on()) ? 'Add 0U' : 'Add to slip', (own ? ' data-own-0u aria-label="' + esc(own) + '"' : '') + (can && !onSlip ? '' : ' disabled'), 'is-main') + openCard(a.key) : '') + btn('copy-pick', 'Copy pick') + btn('copy-link', 'Copy link') + btn('compare', inTray(a) ? 'In compare' : 'Compare', ' aria-pressed="' + inTray(a) + '"') + '</div>';
  }
  function paintAnswer() {
    const el = $('#c2-out'), a = G.a, d = G.d;
    if (!el) return;
    if (!a && !G.busy && !G.err) { el.innerHTML = ''; return; }
    let h = '';
    if (a && a.side && !(d && !a.rec && missing(d) && !num(a.p))) h = '<article class="c2-card c2-ans">' + answerHead(a, d) + '</article>';
    else if (a && !G.busy) h = '<div class="c2-note" role="status"><p><b>' + esc(a.name) + ' ' + esc(a.line) + ' ' + STAT[a.stat] + '</b></p><p>' + esc(a.note || (d && d.verdict && say(d.verdict.reason)) || 'There is no grade for this line right now.') + '</p>' + btn('again', 'Try again') + '</div>';
    if (G.busy) h += '<p class="c2-hint" role="status">' + (a ? 'Loading the details' : 'Grading ' + esc(G.q.p) + ' ' + esc(G.q.l)) + ' <span data-c2-s>0 s</span>' + (a ? '' : '<br>A player without a match coming up can take a minute the first time.') + '</p><div class="c2-wait" aria-hidden="true">' + '<i></i>'.repeat(a ? 3 : 5) + '</div>';
    if (G.err) h += problem(G.err, 'again');
    if (d && a) h = '<div class="c2-2"><div>' + h + nearby(d, a) + '</div><div>' + detail(d, a) + '</div></div>';
    el.innerHTML = h; pictures(); lastMark();
  }
  function lastMark() { const s = $('.c2-scroll .is-now'); if (s) s.parentNode.scrollLeft = s.offsetLeft - s.parentNode.clientWidth / 2 + s.offsetWidth / 2; }
  function nearby(d, a) {
    const l = (d.ladder || []).filter((x) => num(x.line) && num(x.p));
    if (l.length < 2 || missing(d)) return '';
    return '<section class="c2-part"><h3>Nearby lines</h3><div class="c2-scroll" role="group" aria-label="Nearby lines">' + btn('step', '−1', ' data-v="-1" aria-label="Line down 1"', 'is-small') + l.map((x) => {
      const now = Number(x.line) === Number(a.line), r = listed(Object.assign({}, G.q, {l: String(x.line)})), n = now ? a : r ? ofRecord(r) : {side: x.side === 'More' ? 'over' : 'under', p: x.p, letter: ''};
      return '<button type="button" class="c2-pill' + (now ? ' is-now' : '') + '" data-c2="near" data-v="' + x.line + '"' + (now ? ' aria-current="true"' : '') + '><small>' + esc(word(n)) + (n.letter ? ' · ' + n.letter : '') + '</small><b>' + x.line + '</b> ' + pc(n.p) + '</button>';
    }).join('') + btn('step', '+1', ' data-v="1" aria-label="Line up 1"', 'is-small') + '</div></section>';
  }
  const PARTS = [['overview', 'Overview'], ['history', 'History'], ['match', 'Match'], ['lines', 'Lines']];
  function detail(d, a) {
    const t = PARTS.some((p) => p[0] === G.tab) ? G.tab : 'overview';
    return '<div class="c2-tabs c2-sub-tabs" role="tablist" aria-label="Details">' + PARTS.map(([k, n]) => '<button type="button" role="tab" id="c2-t-' + k + '" aria-controls="c2-tab" aria-selected="' + (k === t) + '" data-c2="tab" data-v="' + k + '">' + n + '</button>').join('') +
      '</div><div id="c2-tab" role="tabpanel" aria-labelledby="c2-t-' + t + '">' + ({overview, history: past, match: matchTab, lines: linesTab}[t](d, a) || '<p class="c2-hint">Nothing here for this line yet.</p>') + '</div>';
  }
  /* the last matches as this line counts them */
  function series(d) {
    const pb = d.player_block || {}, sc = (d.grade || {}).scope || '12', f = sc === '123' ? pb.recent_form_123 : pb.recent_form;
    if (pb.data_source && pb.data_source !== 'hltv') return [];
    return ((f && f.series) || []).map((x) => Object.assign({}, x, {total: sc === '1' ? (x.values || [])[0] : x.total})).filter((x) => num(x.total));
  }
  const count = (l, line) => ({over: l.filter((x) => x.total > line).length, under: l.filter((x) => x.total < line).length, n: l.filter((x) => x.total !== line).length});
  const met = (d, a) => ((d.grade || {}).scope === '123' ? [] : ((d.h2h || {}).series || []).map((x) => Object.assign({}, x, {total: (d.grade || {}).scope === '1' ? (x.values || [])[0] : x.total})).filter((x) => num(x.total)));
  function overview(d, a) {
    const dv = d.dist_view || {}, l = series(d), c10 = count(l, a.line), c5 = count(l.slice(0, 5), a.line), hh = met(d, a).filter((x) => x.same_roster !== false && !x.regional), ch = count(hh, a.line), sorted = l.map((x) => x.total).sort((x, y) => x - y);
    const avg = l.length ? sorted.reduce((s, x) => s + x, 0) / l.length : null, med = l.length ? (sorted[(l.length - 1) >> 1] + sorted[l.length >> 1]) / 2 : null, det = (d.grade || {}).detail || {}, side = a.side, k = side || 'over';
    const why = [], against = [], put = (good, t) => (good ? why : against).push(t), diff = gap(a);
    if (num(diff) && side) put(diff > 0 === (side === 'over'), 'Projection ' + f1(a.proj) + ', ' + Math.abs(diff).toFixed(1) + (diff > 0 ? ' above' : ' below') + ' the line');
    if (c10.n >= 5 && side) put(c10[side] * 2 >= c10.n, Side(side) + ' in ' + c10[side] + ' of the last ' + c10.n);
    if (ch.n && side) put(ch[side] * 2 >= ch.n, Side(side) + ' in ' + ch[side] + ' of ' + ch.n + ' against ' + a.opp + ' with this roster');
    const col = (t, xs, cls) => (xs.length ? '<div class="' + cls + '"><h4>' + t + '</h4><ul>' + xs.map((x) => '<li>' + esc(x) + '</li>').join('') + '</ul></div>' : '');
    const whole = Number(a.line) % 1 === 0;
    return part('At a glance', (why.length + against.length ? '<div class="c2-why">' + col('For ' + Side(side), why, 'is-for') + col('Against', against, 'is-against') + '</div>' : '') +
      facts(fact('Expected range', num(dv.lo) && num(dv.hi) ? dv.lo + ' to ' + dv.hi + ' <small>8 times in 10</small>' : '') + fact('Over needs', whole ? Number(a.line) + 1 + ' or more, ' + Number(a.line) + ' pushes' : Math.ceil(a.line) + ' or more') + fact('Push', num(a.push) && a.push > .0005 ? pc(a.push) + ' <small>lands on ' + esc(a.line) + '</small>' : '') +
        fact('Last ' + (l.length || 10), l.length ? f1(avg) + ' average · ' + f1(med) + ' median' : '') + fact(Side(k) + ', last 5', c5.n ? c5[k] + ' of ' + c5.n : '') +
        fact('Graded', a.rec && a.rec.scout.forecast_at ? esc(when(a.rec.scout.forecast_at)) : '') + fact('Line seen', a.rec && a.rec.offer.seen_at ? esc(when(a.rec.offer.seen_at)) : '') + fact('Team wins', num(det.p_win) && !/^NO/.test((d.grade || {}).market_quality || '') ? pc(det.p_win) : '') + fact('Headshots', num((d.player_block || {}).overall && d.player_block.overall.hs_all_envs) ? pc(d.player_block.overall.hs_all_envs / 100) + ' of kills' : ''))) +
      part('Where the total lands', spread(dv, a)) + scripts(d, a);
  }
  function spread(dv, a) {
    const p = (dv.pmf || []).filter((x) => x[1] > .0004);
    if (p.length < 5) return '';
    const top = Math.max.apply(null, p.map((x) => x[1])), lo = p[0][0], hi = p[p.length - 1][0], n = hi - lo + 1, w = 100 / n, x = (v) => ((v - lo + .5) * w).toFixed(2);
    return '<div class="c2-dist"><p><span class="u">Under</span><span class="o">Over</span></p><div class="c2-bars" role="img" aria-label="Chance of each total. Line ' + esc(a.line) + '. Most likely around ' + f1(dv.mean) + '.">' +
      p.map((v) => '<i class="' + (v[0] > a.line ? 'o' : v[0] < a.line ? 'u' : 'p') + '" style="left:' + ((v[0] - lo) * w).toFixed(2) + '%;width:' + w.toFixed(2) + '%;height:' + (100 * v[1] / top).toFixed(1) + '%"></i>').join('') + '<em style="left:' + x(a.line) + '%"></em></div>' +
      '<div class="c2-axis"><span>' + lo + '</span><span class="c2-at" style="left:' + Math.max(12, Math.min(88, x(a.line))) + '%">Line ' + esc(a.line) + '</span><span>' + hi + '</span></div></div>';
  }
  const cap = (s) => { s = String(s || '').replace(/\s*\(overlaps.*\)$/, ''); return s ? s[0].toUpperCase() + s.slice(1) : ''; };
  function scripts(d, a) {
    const s = d.simulation || {}, r = (s.rounds || {}).rows || [], ov = (v) => pc(num(v) ? (a.side === 'under' ? 1 - v : v) : null), k = a.side ? Side(a.side) : 'Over', unit = STAT[a.stat];
    return part('If the series goes', (s.scenarios || []).length ? wide('Match scripts', ['Series', 'Chance', unit, k], s.scenarios.map((x) => [esc(cap(x.label)), pc(x.chance), f1(x.avg), ov(x.p_over)])) : '') +
      part('If the maps run', r.length ? wide('Map length', ['Maps', 'Chance', 'Rounds', unit, k], r.map((x) => [esc(x.label) + '<small>' + esc(x.note) + '</small>', pc(x.chance), f1(x.rounds), f1(x.avg), ov(x.p_over)])) : '');
  }
  function past(d, a) {
    const l = series(d), pb = d.player_block || {}, ov = pb.overall || {}, hc = d.hltv_context || {}, hh = met(d, a), hs = a.stat === 'hs', line = Number(a.line), top = Math.max.apply(null, l.map((x) => x.total).concat(line)) * 1.12;
    const res = (x) => (x.total > line ? '<b class="o">Over</b>' : x.total < line ? '<b class="u">Under</b>' : 'Push'), c = count(l, line), row = (x) => [esc(day(x.date)) + '<small>' + esc(x.opponent || '') + '</small>', '<b>' + x.total + '</b>', res(x), esc((x.maps || []).map(map).join(', ')), esc((x.values || []).join(' + ') || '–'), num(x.hs_pct) ? x.hs_pct.toFixed(1) + '%' : '–', x.result === 'W' ? 'Won' : x.result === 'L' ? 'Lost' : x.result ? 'Split' : '–'];
    const win = ov.form_windows_all_envs || ov.form_windows || {}, mt = Object.keys(pb.map_table || {}), mp = {}, env = hc.environment || {}, rb = hc.rank_band || {};
    (hc.prop_maps || []).forEach((m) => { mp[m.map] = m; });
    const hl = d.hltv || {}, eco = hc.eco || {}, op = pb.opening || {}, head = ['Match', 'Total', 'At ' + esc(a.line), 'Maps', 'Each map', 'HS', 'Series'];
    const bo3 = pb.data_source && pb.data_source !== 'hltv';
    return part('Last ' + (l.length || 10), l.length ? '<div class="c2-form10" role="img" aria-label="Over in ' + c.over + ' and Under in ' + c.under + ' of the last ' + l.length + ' at ' + esc(a.line) + '"><em style="bottom:' + (100 * line / top).toFixed(1) + '%"><span>' + esc(a.line) + '</span></em>' +
      l.slice(0, 10).reverse().map((x) => '<span><i class="' + (x.total > line ? 'o' : x.total < line ? 'u' : 'p') + '" style="height:' + (100 * x.total / top).toFixed(1) + '%"><b>' + x.total + '</b></i></span>').join('') + '</div>' + wide('Last matches', head, l.map(row)) : '<p class="c2-hint">No matches on record for these maps.</p>', c.n ? 'Over ' + c.over + ' · Under ' + c.under + (l.length - c.n ? ' · Push ' + (l.length - c.n) : '') : '') +
      part('Against ' + esc(a.opp || 'this team'), hh.length ? wide('Head to head', head, hh.map((x) => { const r = row(x); r[0] = esc(day(x.date)) + '<small>' + esc(x.opponent || '') + (x.regional ? ', same region' : x.same_roster === false ? ', other roster' : '') + '</small>'; return r; })) : '') +
      (bo3 ? '' : part('By months', Object.keys(win).length ? wide('By months', ['Window', 'Maps', 'Kills a round', 'HS'], [['3m', '3 months'], ['6m', '6 months'], ['12m', '12 months']].filter((w) => win[w[0]]).map((w) => [w[1], win[w[0]].maps, num(win[w[0]].kpr) ? win[w[0]].kpr.toFixed(2) : '–', num(win[w[0]].hs_pct) ? win[w[0]].hs_pct.toFixed(1) + '%' : '–'])) : '') +
      part('By map', mt.length ? wide('By map', ['Map', 'Maps', 'Kills a round', 'HS', 'Rating'], mt.map((k) => [k, pb.map_table[k]]).sort((x, y) => y[1].maps_played - x[1].maps_played).map((x) => [esc(map(x[0])), x[1].maps_played, num(x[1].kpr) ? x[1].kpr.toFixed(2) : '–', num(x[1].hs_pct) ? x[1].hs_pct.toFixed(1) + '%' : '–', mp[map(x[0])] ? mp[map(x[0])].rating.toFixed(2) : '–'])) : '') +
      part('Player numbers', facts(fact('Rating', num(hl.rating) ? hl.rating.toFixed(2) : num(ov.rating) ? ov.rating.toFixed(2) : '') + fact('Damage a round', f1(hl.adr || ov.adr)) + fact('KAST', num(hl.kast || ov.kast) ? (hl.kast || ov.kast).toFixed(1) + '%' : '') + fact('Deaths a round', num(ov.dpr) ? ov.dpr.toFixed(2) : '') + fact('Kills to deaths', num(eco.kd) ? eco.kd.toFixed(2) + (num(eco.ekd) ? ' <small>' + eco.ekd.toFixed(2) + ' eco adjusted</small>' : '') : '') +
        fact('Round swing', num(hl.round_swing) ? signed(hl.round_swing) + '%' : '') + fact('First duels won', num(op.duel_win) ? pc(op.duel_win) : '') + fact('First kills a round', num(op.kills_per_round) ? op.kills_per_round.toFixed(2) : '') + fact('Trade kills a round', num(pb.trade_pr) ? pb.trade_pr.toFixed(2) : '') + fact('Share of team kills', num(pb.team_kill_share) ? pc(pb.team_kill_share) : '') +
        fact('LAN', env.lan && num(env.lan.kpr) ? env.lan.kpr.toFixed(2) + ' kills a round <small>' + env.lan.maps + ' maps</small>' : '') + fact('Online', env.online && num(env.online.kpr) ? env.online.kpr.toFixed(2) + ' kills a round <small>' + env.online.maps + ' maps</small>' : '') +
        fact('Teams near #' + rb.opp_rank, num(rb.kpr) ? rb.kpr.toFixed(2) + ' kills a round <small>' + rb.maps + ' maps</small>' : '')), hl.maps ? 'last ' + (hl.window === '3m' ? '3 months' : esc(hl.window || '')) + ', ' + hl.maps + ' maps' : '') +
      part('Last maps', (hc.last5 || []).length ? wide('Last maps', ['Map', 'Date', 'Against', 'Score', 'K-D', 'Rating'], hc.last5.map((m) => [esc(m.map), esc(day(m.date)), esc(m.opponent), esc(m.score), esc(m.kd), num(m.rating) ? m.rating.toFixed(2) : '–'])) : ''));
  }
  /* a veto forecast or the confirmed maps (also on a match in Match research) */
  function vetoHtml(v, only) {
    if (!v || !v.state) return '';
    const maps = (l) => '<div class="c2-row">' + l.map(([n, p]) => '<span class="c2-tag">' + esc(n) + ' <b>' + p + '</b></span>').join('') + '</div>', slots = (v.slots || []).filter((s) => !only || /^Map(?: 1)?$/.test(s.slot));
    return ((v.confirmed || []).length ? '<h4>Confirmed</h4>' + maps(v.confirmed.map((c) => [c.name, esc(c.slot) + (c.by ? ', ' + esc(c.by) : '')])) : '') + ((v.bans || []).length ? '<p class="c2-sub">Removed: ' + v.bans.map((b) => esc(b.name) + (b.by ? ' (' + esc(b.by) + ')' : '')).join(', ') + '</p>' : '') +
      slots.map((s) => '<h4>' + esc(s.slot) + ', expected</h4>' + maps(s.top.slice(0, 5).map((m) => [m[1], pc(m[2])]).concat(s.other > .0005 ? [['Other', pc(s.other)]] : []))).join('') +
      ((v.combos || []).length && !only ? '<h4>Most likely series</h4><ol class="c2-ol">' + v.combos.map((c) => '<li><span>' + c[0].map(esc).join(', ') + '</span><b>' + pc(c[1]) + '</b></li>').join('') + (num(v.combos_other) ? '<li><span>Any other</span><b>' + pc(v.combos_other) + '</b></li>' : '') + '</ol>' : '') +
      ((v.facts || []).some(say) ? '<ul class="c2-say">' + v.facts.map(say).filter(Boolean).map((f) => '<li>' + esc(f) + '</li>').join('') + '</ul>' : '');
  }
  function matchTab(d, a) {
    const nm = d.next_match || {}, pb = d.player_block || {}, o = d.odds || {}, pr = (d.odds_info || {}).prices || {}, mo = d.match_options || [], hc = d.hltv_context || {}, mc = d.map_chances, rk = hc.ranking || {}, ork = hc.opp_ranking || {}, lc = pb.lineup_check || {}, sc = (d.grade || {}).scope;
    const awp = /(\d+(?:\.\d+)?)% of (\d+) kills with the AWP/.exec(pb.awp_note || ''), mates = Object.keys(pb.teammate_ratings || {}), mw = ((hc.h2h || {}).map_win_rates || []), wr = (x) => (x && x.played ? Math.round(100 * x.won / x.played) + '% of ' + x.played : '–');
    const src = (d.odds_info || {}).label || (o.book ? o.book[0].toUpperCase() + o.book.slice(1) : 'price');
    return (mo.length > 1 ? part('Which match', '<div class="c2-row">' + mo.map((m) => btn('match', 'vs ' + esc(m.opponent) + ' · ' + esc(when(m.start)), ' data-v="' + esc(m.slug) + '" data-vs="' + esc(m.opponent) + '" data-st="' + esc(m.start) + '" aria-pressed="' + (m.slug === nm.slug) + '"', 'is-small')).join('') + '</div>') : '') +
      part(a.opp ? esc(a.team) + ' vs ' + esc(a.opp) : 'Match', nm.opponent ? facts(fact('Starts', esc(when(nm.start))) + fact('Event', esc(nm.event || '')) + fact('Format', nm.bo ? 'Best of ' + nm.bo : '') + fact('Maps', (nm.maps || []).length ? nm.maps.map((m) => esc(map(m))).join(', ') : 'Not announced') + fact('World rank', rk.rank && ork.rank ? '#' + rk.rank + ' vs #' + ork.rank : '') +
        fact('Win chance', o.found && num(o.team_prob) ? esc(o.team) + ' ' + pc(o.team_prob) + ' <small>' + esc(src) + ', margin removed</small>' : '') + fact('Odds', num(pr.odds_team) && num(pr.odds_opp) ? pr.odds_team.toFixed(2) + ' vs ' + pr.odds_opp.toFixed(2) : '') +
        ['map1', 'map2'].map((k) => fact(k === 'map1' ? 'Wins map 1' : 'Wins map 2', o.maps && o.maps[k] ? pc(o.maps[k].team_prob) : '')).join('')) + [d.match_note, d.schedule_heads_up].map(say).filter(Boolean).map((t) => '<p class="c2-sub">' + esc(t) + '</p>').join('') : '<p class="c2-hint">No match is scheduled for ' + esc(a.team || 'this team') + ' yet.</p>') +
      (nm.opponent && !a.nomatch ? '<section class="c2-part" id="c2-players">' + playersHtml() + '</section>' : '') +
      part('Map veto', vetoHtml(d.veto, sc === '1')) + part('Maps on HLTV', mc && (mc.maps || []).length ? '<div class="c2-row">' + mc.maps.map((m) => '<span class="c2-tag">' + esc(m.name) + ' <b>' + esc(m.pct) + '%</b></span>').join('') + '</div>' + (mc.veto && mc.veto.maps ? '<p class="c2-sub">Likeliest: ' + mc.veto.maps.map((m) => esc(m.name)).join(', ') + (mc.veto.pct != null ? ' (' + esc(mc.veto.pct) + '%)' : '') + '</p>' : '') : '', 'chance to be played') +
      part('Map wins', mw.length ? wide('Map wins', ['Map', esc(a.team), esc(a.opp)], mw.map((m) => [esc(m.map), wr(m.team), wr(m.opponent)])) : '') +
      part('Lineup', facts(fact('On the roster', lc.on_team_roster === true ? 'Yes' : lc.on_team_roster === false ? 'No' : '') + fact('Same as last lineup', num(lc.last_lineup_overlap) ? lc.last_lineup_overlap + ' of 5' : '') + fact('AWP', awp ? awp[1] + '% of ' + awp[2] + ' kills' : '') + fact('Role', esc(d.role_label || '')) + mates.map((n) => fact(esc(n), num(pb.teammate_ratings[n]) ? pb.teammate_ratings[n].toFixed(2) + ' rating' : '')).join('')));
  }
  function linesTab(d, a) {
    const c = d.comparison || {}, of = (c.offers || []).filter((o) => num(o.line)), k = a.side || 'over', w = c.one_worse;
    return part('On the apps now', of.length ? wide('Lines on the apps', ['App', 'Line', 'Over', 'Under', 'Opened'], of.map((o) => { const over = num(o.over_if_decided) ? o.over_if_decided : o.p_over; return [esc(APP[o.source] || 'Underdog') + (o.alt || o.odds_type && o.odds_type !== 'standard' ? '<small>' + esc(o.odds_type || 'other line') + '</small>' : ''), '<b>' + o.line + '</b>', pc(over), pc(num(over) ? 1 - over : null), num(o.open_line) ? o.open_line : '–']; })) +
      '<p class="c2-sub">For ' + (k === 'over' ? 'an Over the lower line is easier' : 'an Under the higher line is easier') + '.</p>' : '<p class="c2-hint">No app lists this player for this stat right now.</p>') +
      part('One line harder', w && num(w.chance) ? '<p class="c2-sub">' + Side(k) + ' ' + esc(w.line) + ' is ' + pc(w.chance) + '.</p>' : '') + part('Projection', facts(fact('Grader', f1(a.proj)) + fact('Your line', esc(a.line)) + fact('Difference', signed(gap(a)))));
  }
  /* ---- the players of this match: asked for when the Match tab is opened, not with every grade */
  const M = {bk: 'underdog', prop: 'both', side: 'both', sort: 'chance'};
  function playersHtml() {
    const x = G.mp, d = G.d, h = '<h3>Players in this match</h3>';
    if (!x) return h + btn('players', 'Show both teams');
    if (x.busy) return h + '<div class="c2-wait" role="status" aria-label="Loading both teams">' + '<i></i>'.repeat(4) + '</div>';
    if (x.error) return h + problem(x, 'players');
    const props = M.prop === 'both' ? ['kills', 'hs'] : [M.prop], by = {};
    recs().forEach((r) => { by[r.offer.platform + '|' + r.offer.offer_id] = r; });
    const read1 = (e, p) => { const c = e[p] || {}, r = by[M.bk + '|' + String(c.row_id || '').replace(/^pp:/, '')] || by[M.bk + '|' + c.row_id]; return r ? ofRecord(r) : c.line == null || !c.side ? {proj: c.proj, line: c.line} : {side: c.side === 'More' ? 'over' : 'under', p: c.p, proj: c.proj, line: c.line, letter: '', stake: null};      /* not on the board: side and chance only */ };
    const show = (a) => a.side && (M.side === 'both' || a.side === M.side), best = (e) => Math.max.apply(null, props.map((p) => { const a = read1(e, p); return show(a) && num(a.p) ? a.p : -1; }));
    const cell = (a) => [f1(a.proj), a.line == null ? '–' : '<b>' + a.line + '</b>', !a.side ? (a.line == null ? 'No line' : '–') : !show(a) ? '–' : (a.key ? '<button type="button" class="c2-cell" data-hub="expand" data-id="' + esc(a.key) + '">' : '<span class="c2-cell">') + '<b class="' + (a.side === 'over' ? 'o' : 'u') + '">' + word(a) + '</b> ' + pc(a.p) + (a.letter ? ' ' + a.letter : '') + (a.stake != null ? ' <small>' + a.stake + 'U</small>' : '') + (kindOf(a) ? ' <small>' + esc(kindOf(a)) + '</small>' : '') + (a.key ? '</button>' : '</span>')];
    const empty = !(x.doc.teams || []).some((t) => (t.players || []).length);
    return h + '<div class="c2-filters c2-in2">' + pick('App', 'm.bk', M.bk, [['underdog', 'Underdog'], ['prizepicks', 'PrizePicks']]) + pick('Stat', 'm.prop', M.prop, [['both', 'Both stats'], ['kills', 'Kills'], ['hs', 'Headshots']]) + pick('Side', 'm.side', M.side, [['both', 'Both sides'], ['over', 'Over'], ['under', 'Under']]) + pick('Sort', 'm.sort', M.sort, [['chance', 'Chance'], ['name', 'Name']]) + '</div>' +
      (empty ? '<p class="c2-hint">No projections for these teams yet.</p>' : x.doc.teams.map((t) => {
        const ps = (t.players || []).slice().sort((p, q) => (M.sort === 'name' ? p.nick.localeCompare(q.nick) : best(q) - best(p))), s = t.summary || {}, picks = ps.filter((e) => !e.benched).flatMap((e) => props.map((p) => read1(e, p))).filter((a) => show(a) && paid(a));
        return '<h4 class="c2-team">' + mark(t.team) + esc(t.team) + (s.complete ? '<small>' + props.map((p) => f1(s[p]) + ' ' + STAT[p].toLowerCase()).join(', ') + ' expected</small>' : '') + '</h4>' + wide(t.team, ['Player'].concat(props.flatMap((p) => [p === 'hs' ? 'HS proj' : 'Kills proj', 'Line', 'Pick'])), ps.map((e) => { const r = [esc(e.nick) + (e.benched ? '<small>Benched</small>' : '')].concat(props.flatMap((p) => cell(read1(e, p)))); if (low(e.nick) === low(G.a && G.a.name)) r.cls = 'is-now'; return r; })) +
          (picks.length ? '<p class="c2-sub">' + picks.length + (picks.length === 1 ? ' pick' : ' picks') + ' on one team: ' + picks.filter((a) => a.side === 'over').length + ' Over, ' + picks.filter((a) => a.side === 'under').length + ' Under, ' + +picks.reduce((n, a) => n + Number(a.stake), 0).toFixed(2) + 'U in all.</p>' : '');
      }).join('') + '<p class="c2-sub">Picks from one match tend to win or lose together.</p>');
  }
  async function loadPlayers() {
    const d = G.d, nm = d && d.next_match || {}, pb = d && d.player_block || {}, mine = G.mp = {busy: true}, team = pb.playing_for || pb.current_team || '';
    const at = () => { const el = $('#c2-players'); if (el && G.mp === mine) { el.innerHTML = playersHtml(); pictures(); } };
    at();
    const x = await read('/api/match_compare?' + new URLSearchParams({team_slug: nm.team_slug || '', opp_slug: nm.opponent_slug || '', team, opponent: nm.opponent || '', start: nm.start || '', maps: (d.grade || {}).scope || '12', book: M.bk, match: nm.slug || ''}), 45000);
    mine.busy = false; Object.assign(mine, x.final ? {error: 'Both teams did not load.', retry: true} : x); at();
  }

  /* ---- compare: picks side by side, kept for this visit */
  const tray = () => store(sessionStorage, 'scout-c2-compare') || [], trayKey = (a) => [low(a.name), a.stat, a.scope, a.line, a.type, a.app || ''].join('|');
  const inTray = (a) => tray().some((x) => x.k === trayKey(a));
  function flip(a) {
    const l = tray(), k = trayKey(a), i = l.findIndex((x) => x.k === k);
    if (i >= 0) l.splice(i, 1);
    else if (l.length >= 6) { V.toast('Compare holds 6 picks. Take one out first.'); return; }
    else l.push({k, key: a.key || '', name: a.name, pid: a.pid, team: a.team, opp: a.opp, start: a.start, stat: a.stat, scope: a.scope, line: a.line, type: a.type, app: a.app, side: a.side, p: a.p, letter: a.letter, stake: a.stake, proj: a.proj});
    store(sessionStorage, 'scout-c2-compare', l);
  }
  function compareHtml() {
    const all = V.boardRecs ? V.boardRecs() : {}, l = tray().map((x) => Object.assign({}, x, x.key && all[x.key] ? ofRecord(all[x.key]) : {}, {k: x.k}));
    if (!l.length) return '';
    const row = (t, f) => [t].concat(l.map(f));
    return part('Compare', wide('Compare', [''].concat(l.map((a) => esc(a.name))), [row('Pick', (a) => '<b>' + word(a) + ' ' + esc(a.line) + '</b>'), row('Stat', (a) => STAT[a.stat] + '<small>' + esc(a.scope + kindOf(a, ' · ')) + '</small>'), row('Chance', (a) => pc(a.p)), row('Grade', (a) => a.letter || '–'), row('Stake', (a) => (a.stake == null ? '–' : a.stake + 'U')), row('Projection', (a) => f1(a.proj)), row('Vs line', (a) => signed(gap(a))),
      row('Match', (a) => (a.opp ? esc(a.team) + ' vs ' + esc(a.opp) : '–') + '<small>' + esc(when(a.start)) + '</small>'), row('App', (a) => esc(APP[a.app] || 'Typed')), row('', (a) => btn('untray', 'Remove', ' data-v="' + esc(a.k) + '" aria-label="Remove ' + esc(a.name) + '"', 'is-text'))]) + btn('tray-clear', 'Clear compare', '', 'is-text'));
  }

  /* ---- names while typing */
  let nameTimer = null, nameRun = null, found = [], at = -1;
  function names(l) {
    found = l; at = -1;
    const el = $('#c2-names'), input = $('#c2-player');
    if (!el) return;
    el.hidden = !l.length; input.setAttribute('aria-expanded', String(!!l.length)); input.removeAttribute('aria-activedescendant');
    el.innerHTML = l.map((x, i) => '<li role="option" id="c2-n' + i + '" aria-selected="false" data-c2="pick-name" data-i="' + i + '"><b>' + esc(x.nick) + '</b><span>' + esc([x.name, x.country].filter(Boolean).join(' · ')) + '</span></li>').join('');
  }
  function lookup() {
    const q = $('#c2-player').value.trim();
    clearTimeout(nameTimer); if (nameRun) nameRun.abort();
    if (q.length < 2) { names([]); return; }
    nameTimer = setTimeout(async () => {
      const mine = nameRun = new AbortController(), seen = {}, near = recs().filter((r) => flat(r.player.name).includes(flat(q)) && !seen[r.player.key] && (seen[r.player.key] = 1)).slice(0, 4).map((r) => ({nick: r.player.name, name: r.player.team + ' vs ' + r.player.opponent}));
      if (near.length) names(near);
      const x = await read('/api/search?q=' + encodeURIComponent(q), 12000, mine.signal);
      if (x.gone || nameRun !== mine || !on() || D.activeElement !== $('#c2-player')) return;
      const l = x.doc && (x.doc.results || x.doc) || [];
      if (Array.isArray(l)) names(near.concat(l.filter((n) => n && n.nick && !near.some((m) => low(m.nick) === low(n.nick)))).slice(0, 8));
    }, 250);
  }
  function choose(x) { G.q = Object.assign(EMPTY(), {p: x.nick, t: G.q.t, lt: G.q.lt, sc: G.q.sc, l: G.q.l}); G.known = low(x.nick); $('#c2-player').value = x.nick; names([]); paintForm(); if (!recs().some((r) => nameIs(r, x.nick))) $('#c2-line').focus(); }

  /* ================================================================ the slate */
  const S = {text: '', rows: [], busy: false, sort: 'p', run: 0};
  const MAX = 15;
  function parse(text) {
    return text.split(/\n+/).map((s) => s.trim()).filter(Boolean).slice(0, MAX).map((s) => {
      const m = /^(.+?)\s+(\d+(?:[.,]\d+)?)\s*(.*)$/.exec(s), r = m ? low(m[3]) : '';
      if (!m) return {bad: s};
      return {p: m[1].trim(), l: String(Number(m[2].replace(',', '.'))), t: /\b(?:hs|h|headshots?)\b/.test(r) ? 'hs' : 'kills', tSet: /\b(?:hs|h|headshots?|k|kills?)\b/.test(r), lt: /goblin/.test(r) ? 'goblin' : /demon/.test(r) ? 'demon' : 'standard',
        sc: /\b(?:m13|1-3|maps?\s*1-3|maps?\s*123)\b/.test(r) ? '123' : /\b(?:bo1|m1|map\s*1)\b/.test(r) ? '1' : '12', bk: /\b(?:pp|prizepicks)\b/.test(r) ? 'prizepicks' : /\b(?:ud|underdog)\b/.test(r) ? 'underdog' : '', tm: '', vs: '', st: ''};
    });
  }
  T.slate = function (sec, q) {
    if (!enter('slate', sec, q)) return;
    if (!S.text) S.text = store(sessionStorage, 'scout-c2-slate') || '';
    box.innerHTML = frame('<div class="c2-form"><label class="c2-field"><span>Your props, one per line</span><textarea id="c2-text" rows="5" spellcheck="false" autocapitalize="none" placeholder="ZywOo 27.5 K&#10;ropz 22.5 HS&#10;donk 30.5&#10;m0NESY 14.5 hs goblin"></textarea></label>' +
      '<div id="c2-prev" aria-live="polite"></div><button type="button" class="c2-btn is-main" data-c2="slate-go">Grade slate</button></div><div id="c2-out" aria-live="polite"></div>');
    $('#c2-text').value = S.text; preview(); slateLook(true); focusTitle();
    loadBoard().then(() => { if (tool === 'slate' && on()) { preview(); slateLook(true); } });
  };
  /* the board was read again: the listed lines of the slate follow it */
  function slateLook(draw) {
    const was = JSON.stringify(S.rows.map((x) => x.a && [x.a.key, x.a.p, x.a.letter, x.a.stake, x.a.side, x.a.proj, x.a.refuse]));
    if (!S.busy) S.rows.forEach((x) => { const r = x.q && !x.wait && listed(x.q); if (r) { x.a = ofRecord(r); x.err = null; } });
    if (draw || was !== JSON.stringify(S.rows.map((x) => x.a && [x.a.key, x.a.p, x.a.letter, x.a.stake, x.a.side, x.a.proj, x.a.refuse]))) slateOut();
  }
  function preview() {
    const el = $('#c2-prev'), l = parse(S.text), over = S.text.split(/\n+/).filter((s) => s.trim()).length - MAX;
    if (!el) return;
    step(!S.open && S.rows.length);
    el.innerHTML = l.length ? '<ul class="c2-prev">' + l.map((q) => (q.bad ? '<li class="is-bad"><b>' + esc(q.bad) + '</b><span>Needs a player and a line</span></li>' : '<li><b>' + esc(q.p) + ' ' + esc(q.l) + '</b><span>' + STAT[q.t] + ', ' + SCOPE[q.sc][1] + (q.lt !== 'standard' ? ', ' + q.lt : '') + (board.state === 'ready' ? (listed(q) ? ' · on the board' : '') : '') + '</span></li>')).join('') + '</ul>' + (over > 0 ? '<p class="c2-sub">The first ' + MAX + ' lines are graded.</p>' : '')
      : '<p class="c2-sub">Player, line, then K or HS. Kills and Maps 1-2 when you leave it out. Add M13, BO1, goblin or demon if it needs it. Up to ' + MAX + ' lines.</p>';
  }
  async function gradeSlate(only) {
    const id = only ? S.run : ++S.run;
    if (!only) {
      const l = parse(S.text);
      if (!l.length) { $('#c2-out').innerHTML = '<p class="c2-hint" role="alert">Type at least one line first, for example ZywOo 27.5 K.</p>'; $('#c2-text').focus(); return; }
      S.open = false;
      S.rows = l.map((q) => (q.bad ? {bad: q.bad} : {q, wait: true}));
    } else only.forEach((x) => { x.wait = true; x.err = null; });
    S.busy = true; preview();
    if (board.state !== 'ready') await loadBoard();
    const todo = (only || S.rows).filter((x) => x.wait), next = async () => {
      for (let x = todo.shift(); x && S.run === id; x = todo.shift()) {
        const rec = listed(x.q);                                       /* a listed line is already graded: nothing is asked for it */
        if (rec) x.a = ofRecord(rec);
        else {
          const r = await read('/api/grade?' + new URLSearchParams(Object.entries({player: x.q.p, line: x.q.l, prop: x.q.t, line_type: x.q.lt, maps: x.q.sc, book: x.q.bk}).filter((e) => e[1])), 90000);
          if (S.run !== id) return;
          if (r.doc) { x.a = ofGrade(r.doc, x.q); if ((r.doc.next_match || {}).bo === 1 && x.q.sc !== '1') x.a.note = 'Best of 1: grade Map 1.'; } else x.err = r;
        }
        x.wait = false;
        if (x.a && x.a.side) remember(x.a, x.q);
        slateOut();
      }
    };
    slateOut();
    await Promise.all([next(), next()]);
    if (S.run === id) { S.busy = false; slateOut(); }
  }
  const SORTS = [['p', 'Chance'], ['name', 'Player'], ['start', 'Match time'], ['stake', 'Stake'], ['proj', 'Projection']];
  function ordered() {
    const v = (x) => (S.sort === 'name' ? 0 : S.sort === 'start' ? -(Date.parse(x.a.start) || 9e15) : S.sort === 'stake' ? Number(x.a.stake) || 0 : S.sort === 'proj' ? (num(x.a.proj) ? x.a.proj : -1) : num(x.a.p) ? x.a.p : -1), last = (x) => (x.wait ? 1 : x.a && x.a.side ? (x.a.nomatch ? 2 : 0) : 3);
    return S.rows.slice().sort((x, y) => last(x) - last(y) || (last(x) ? 0 : S.sort === 'name' ? x.a.name.localeCompare(y.a.name) : v(y) - v(x)));
  }
  const usable = () => S.rows.filter((x) => x.a && x.a.side && paid(x.a) && !x.a.nomatch).map((x) => x.a);
  function slateOut() {
    const el = $('#c2-out');
    if (!el || tool !== 'slate') return;
    if (!S.rows.length) { el.innerHTML = ''; return; }
    const done = S.rows.filter((x) => !x.wait).length, good = usable(), adds = good.filter((a) => a.rec && !a.refuse && !B().on(a.rec));
    el.innerHTML = '<div class="c2-bar"><p>' + (S.busy ? 'Graded ' + done + ' of ' + S.rows.length : S.rows.length + (S.rows.length === 1 ? ' line' : ' lines')) + '</p>' + (S.busy || S.open ? '' : btn('change', 'Edit lines', '', 'is-text')) + pick('Sort', 'sort', S.sort, SORTS) + '</div><div class="c2-cards">' + ordered().map((x) => {
      const i = S.rows.indexOf(x);
      if (x.bad) return '<div class="c2-card c2-mini"><b>' + esc(x.bad) + '</b><p>Needs a player and a line.</p></div>';
      if (x.wait) return '<div class="c2-card c2-mini" aria-busy="true"><b>' + esc(x.q.p) + ' ' + esc(x.q.l) + '</b><p>Grading</p></div>';
      if (x.err) return '<div class="c2-card c2-mini"><b>' + esc(x.q.p) + ' ' + esc(x.q.l) + ' ' + STAT[x.q.t] + '</b><p>' + esc(x.err.error) + '</p><div class="c2-row">' + (x.err.names || []).slice(0, 4).map((n) => btn('slate-name', esc(n), ' data-i="' + i + '" data-v="' + esc(n) + '"', 'is-small')).join('') + (x.err.retry ? btn('slate-retry', 'Try again', ' data-i="' + i + '"', 'is-small') : '') + '</div></div>';
      return rowCard(x.a, i);
    }).join('') + '</div>' + (S.busy ? '' : '<div class="c2-acts">' + (adds.length ? btn('slate-add', 'Add ' + adds.length + ' to slip', '', 'is-main') : '') + (good.length ? btn('slate-copy', 'Copy ' + good.length + (good.length === 1 ? ' pick' : ' picks')) : '') + '</div>');
    pictures();
  }
  /* one line as the board's card reads it: who and which bet, then the numbers */
  function rowCard(a, i) {
    const to = a.key ? 'data-hub="expand" data-id="' + esc(a.key) + '"' : 'data-c2="slate-open" data-i="' + i + '"';
    return '<button type="button" class="c2-card c2-pick" ' + to + ' aria-label="' + esc(pickLine(a)) + '"><span class="c2-who">' + face(a.pid, a.name) + '<span class="c2-id"><b>' + esc(a.name) + '</b><small>' + esc(a.team && a.opp ? a.team + ' vs ' + a.opp : a.team || '') + '</small><small>' + esc([when(a.start), a.rec ? a.rec.offer.platform_label : 'Typed line'].filter(Boolean).join(' · ')) + '</small></span><span class="c2-bet"><b>' + esc(bet(a)) + '</b><span>' + STAT[a.stat] + ' <i>' + esc(a.scope + kindOf(a, ' · ')) + '</i></span></span></span>' +
      '<span class="c2-nums">' + seal(a) + '<span class="c2-pct"><b>' + pc(a.p) + '</b>' + stakeOf(a) + '</span>' + fig('Proj', f1(a.proj)) + fig('Vs line', signed(gap(a)), gap(a) == null || !a.side ? '' : gap(a) > 0 === (a.side === 'over') ? 'is-good' : 'is-poor') + fig('Last 10', a.l10) + '</span>' +
      (a.nomatch || a.note ? '<small class="c2-why1">' + esc(a.nomatch ? 'No match scheduled' : a.note) + '</small>' : '') + '</button>';
  }

  /* ================================================================ match research */
  const R = {q: '', bk: '', t: '', m: '', sd: '', g: '', o: 'start', x: '', open: ''}, vetos = {}; let more = false;
  const RK = ['bk', 't', 'm', 'sd', 'g', 'o', 'x', 'q', 'open'];
  T.matches = function (sec, q) {
    if (!enter('matches', sec, q)) return;
    if (RK.some((k) => q.get(k))) RK.forEach((k) => { R[k] = q.get(k) || (k === 'o' ? 'start' : ''); });
    else if (enter.fresh) { const was = store(localStorage, 'scout-c2-view') || {}; RK.forEach((k) => { if (k !== 'open' && k !== 'q' && typeof was[k] === 'string') R[k] = was[k]; }); }
    if (!APP[R.bk]) R.bk = '';
    if (!SCOPE[R.m]) R.m = '';
    box.innerHTML = frame('<div class="c2-tools"><label class="c2-field c2-find"><span class="sc-sr">Search a player or team</span><input id="c2-find" type="search" placeholder="Player or team" autocapitalize="none"></label><button type="button" class="c2-btn" data-c2="filters" aria-expanded="false" aria-controls="c2-filters">Filters</button></div><div id="c2-filters" hidden></div><div id="c2-out"></div>');
    $('#c2-find').value = R.q; filters(); matches(); focusTitle();
    loadBoard().then(() => { if (tool === 'matches' && on()) matches(); });
  };
  const DEF = () => !(R.bk || R.t || R.m || R.sd || R.g || R.x || R.o !== 'start');
  function filters() {
    const el = $('#c2-filters'), n = [R.bk, R.t, R.m, R.sd, R.g, R.x].filter(Boolean).length + (R.o !== 'start' ? 1 : 0), b = $('[data-c2="filters"]');
    if (!el) return;
    el.hidden = !more; b.setAttribute('aria-expanded', String(more)); b.textContent = n ? 'Filters ' + n : 'Filters';
    el.innerHTML = '<div class="c2-in2">' + pick('App', 'r.bk', R.bk, [['', 'Both apps'], ['underdog', 'Underdog'], ['prizepicks', 'PrizePicks']]) + pick('Stat', 'r.t', R.t, [['', 'Both stats'], ['kills', 'Kills'], ['hs', 'Headshots']]) + pick('Maps', 'r.m', R.m, [['', 'Any maps']].concat(MAPS)) + pick('Side', 'r.sd', R.sd, [['', 'Both sides'], ['over', 'Over'], ['under', 'Under']]) +
      pick('Grade', 'r.g', R.g, [['', 'Any'], ['A', 'A or better'], ['A-', 'A- or better'], ['B+', 'B+ or better'], ['B', 'B or better'], ['B-', 'B- or better'], ['70', '70% or better'], ['65', '65% or better'], ['60', '60% or better'], ['55', '55% or better'], ['u', 'With a stake']]) + pick('Show', 'r.x', R.x, [['', 'All lines'], ['moved', 'Line moved'], ['differ', 'Apps differ'], ['new', 'New in the last hour'], ['ready', 'Graded lines'], ['watch', 'Watched players']]) + pick('Order', 'r.o', R.o, [['start', 'Start time'], ['chance', 'Best chance'], ['lines', 'Most lines']]) + '</div><div class="c2-row">' + btn('r-link', 'Copy this view') + (DEF() ? '' : btn('v-name', 'Save this view') + btn('r-clear', 'Reset filters', '', 'is-text')) + '</div>' +
      (naming && !DEF() ? '<div class="c2-view-in"><label class="c2-field"><span>Name</span><input id="c2-view" type="text" maxlength="40" autocomplete="off"></label>' + btn('v-save', 'Save', '', 'is-main') + '</div>' : '') +
      (views().length ? '<div class="c2-views" role="group" aria-label="Saved views">' + views().map((x, i) => '<span>' + btn('v-use', esc(x.n), ' data-i="' + i + '" aria-pressed="' + (sig(x.v) === sig(R)) + '"', 'is-small') + btn('v-drop', '×', ' data-i="' + i + '" aria-label="Delete saved view ' + esc(x.n) + '"', 'is-text') + '</span>').join('') + '</div>' : '');
  }
  /* named views, kept in this browser. The old page's own come along: what each of them filtered, in the words used here */
  let naming = false;
  const VK = 'scout-c2-views', KEEP = ['bk', 't', 'm', 'sd', 'g', 'o', 'x', 'q'], sig = (v) => KEEP.map((k) => v[k] || (k === 'o' ? 'start' : '')).join('|');
  function views() {
    const l = store(localStorage, VK);
    if (Array.isArray(l)) return l.filter((x) => x && x.n && x.v).slice(0, 12);
    const old = store(localStorage, 'cs2s_views');
    return (Array.isArray(old) ? old : []).filter((x) => x && x.n && x.v).slice(0, 12).map(({n, v}) => ({n: String(n), v: {bk: APP[v.bk] ? v.bk : '', t: STAT[v.p] ? v.p : '', m: SCOPE[v.sc] ? String(v.sc) : '', sd: v.sd === 'More' ? 'over' : v.sd === 'Less' ? 'under' : '',
      g: v.g || (Number(v.c) ? String(Math.round(100 * v.c)) : Number(v.b) ? 'u' : ''), o: v.s === 't' ? 'start' : 'chance', x: {bump: 'moved', gap: 'differ', fresh: 'new', watch: 'watch'}[(v.k || [])[0]] || '', q: String(v.q || '')}}));
  }
  const saveViews = (l) => { store(localStorage, VK, l.slice(0, 12)); filters(); };
  const RANK = ['A+', 'A', 'A-', 'B+', 'B', 'B-', 'C', 'D'];
  const prop = (r) => [r.event.id, r.player.key, r.market.stat, r.market.period].join('|');
  function watched() { try { const g = window.GraderBell && window.GraderBell(); return new Set((g && g.watch || []).map((w) => low(typeof w === 'string' ? w.split('|').pop() : w && (w.player || w.name || w.key)))); } catch (e) { return new Set(); } }
  function groups() {
    const all = recs().filter((r) => !(Date.parse(r.event.lock_utc || r.event.start_utc) <= Date.now())), by = {}, lines = {}, w = R.x === 'watch' ? watched() : null, q = flat(R.q);
    all.forEach((r) => { if (typeOf(r) === 'standard') (lines[prop(r)] = lines[prop(r)] || new Set()).add(Number(r.offer.line)); });
    all.forEach((r) => {
      const a = ofRecord(r);
      if (R.bk && r.offer.platform !== R.bk || R.t && r.market.stat !== R.t || R.sd && a.side !== R.sd || R.m && r.market.period !== SCOPE[R.m][0] || R.g && !(R.g === 'u' ? a.side && paid(a) : Number(R.g) ? a.side && a.p >= R.g / 100 : a.letter && RANK.indexOf(a.letter) <= RANK.indexOf(R.g)) || R.x === 'moved' && r.offer.moved_from == null || R.x === 'new' && !(Date.now() - Date.parse(r.offer.new_at) < 36e5) ||
        R.x === 'differ' && (lines[prop(r)] || {size: 0}).size < 2 || R.x === 'ready' && !(a.side && (r.state || {}).kind === 'ok') || w && !w.has(low(r.player.key)) && !w.has(low(r.player.name)) || q && ![r.player.name, r.player.team, r.player.opponent, r.event.label, r.event.competition].some((t) => flat(t).includes(q))) return;
      (by[r.event.id] = by[r.event.id] || {id: r.event.id, e: r.event, rows: []}).rows.push(a);
    });
    const top = (m) => Math.max.apply(null, m.rows.map((a) => (a.side && paid(a) && num(a.p) ? a.p : 0)));
    return {n: all.length, list: Object.values(by).sort((x, y) => (R.o === 'chance' ? top(y) - top(x) : R.o === 'lines' ? y.rows.length - x.rows.length : 0) || Date.parse(x.e.start_utc) - Date.parse(y.e.start_utc))};
  }
  function matches() {
    const el = $('#c2-out'), all = groups();
    if (!el) return;
    if (!all.n) {
      el.innerHTML = board.state === 'loading' || board.state === 'idle' ? '<div class="c2-wait is-tall" role="status" aria-label="Loading matches">' + '<i></i>'.repeat(5) + '</div>' : board.state === 'error' ? problem({error: 'The matches did not load.', retry: true}, 'r-again')
        : '<div class="c2-note" role="status"><p><b>No CS2 matches have lines right now.</b></p><p>Lines go up as the apps post them. You can still grade any player.</p><a class="c2-btn" href="/#/tools?v3=grader">Grade a prop</a></div>';
      return;
    }
    el.innerHTML = (board.failed ? '<p class="c2-hint">The newest lines did not load. ' + btn('r-again', 'Try again', '', 'is-text') + '</p>' : '') + (all.list.length ? '<div class="c2-cards c2-games">' + all.list.map(game).join('') + '</div>' : '<div class="c2-note" role="status"><p><b>No lines match these filters.</b></p>' + btn('r-clear', 'Reset filters') + '</div>');
    pictures(); if (R.open) loadVeto(R.open);
  }
  function game(m) {
    const e = m.e, open = R.open === m.id, t = e.teams || [], seen = {}, lines = m.rows.length, best = m.rows.filter((a) => a.side && paid(a) && !a.refuse).sort((a, b) => b.p - a.p).filter((a) => !seen[low(a.name)] && (seen[low(a.name)] = 1)).slice(0, 3);
    const head = '<button type="button" class="c2-game" data-c2="game" data-id="' + esc(m.id) + '" aria-expanded="' + open + '"><span class="c2-vs">' + t.slice(0, 2).map((n) => '<span>' + mark(n) + '<b>' + esc(n) + '</b></span>').join('') + '</span><span class="c2-when"><b>' + esc(when(e.start_utc)) + '</b><small>' + (e.best_of ? 'Best of ' + e.best_of + ' · ' : '') + lines + (lines === 1 ? ' line' : ' lines') + '</small></span></button>';
    if (!open) return '<section class="c2-card c2-match">' + head + (best[0] ? '<button type="button" class="c2-best" data-hub="expand" data-id="' + esc(best[0].key) + '"><small>Best chance</small><b>' + esc(best[0].name) + '</b> ' + esc(lean(best[0])) + ' ' + STAT[best[0].stat] + ' <em>' + pc(best[0].p) + (best[0].letter ? ' ' + best[0].letter : '') + '</em></button>' : '') + '</section>';
    const starts = {}; m.rows.forEach((a) => { starts[a.rec.offer.platform_label] = a.start; });
    const apps = Object.keys(starts), clash = apps.length > 1 && Math.abs(Date.parse(starts[apps[0]]) - Date.parse(starts[apps[1]])) > 6e4;
    const teams = t.slice(0, 2).map((n) => [n, m.rows.filter((a) => a.team === n)]), rest = m.rows.filter((a) => !t.slice(0, 2).includes(a.team));
    if (rest.length) teams.push(['Other', rest]);
    return '<section class="c2-card c2-match is-open">' + head + '<p class="c2-sub">' + esc(e.competition || '') + '</p>' + (clash ? '<p class="c2-sub">' + apps.map((k) => esc(k) + ' ' + esc(when(starts[k]))).join(', ') + '. Each app locks at its own time.</p>' : '') +
      (best.length > 1 ? '<h4>Best chances here</h4><div class="c2-list">' + best.map((a) => '<button type="button" class="c2-line" data-hub="expand" data-id="' + esc(a.key) + '"><b>' + esc(a.name) + '</b><span>' + esc(lean(a)) + ' ' + STAT[a.stat] + '</span><em>' + pc(a.p) + (a.letter ? ' ' + a.letter : '') + '</em></button>').join('') + '</div>' : '') +
      teams.filter((x) => x[1].length).map(([n, rows]) => {
        const by = {}; rows.forEach((a) => { (by[low(a.name)] = by[low(a.name)] || []).push(a); });
        return '<h4 class="c2-team">' + mark(n) + esc(n) + '</h4><div class="c2-men">' + Object.values(by).sort((x, y) => Math.max.apply(null, y.map((a) => a.p || 0)) - Math.max.apply(null, x.map((a) => a.p || 0))).map((l) => '<div class="c2-man">' + face(l[0].pid, l[0].name) + '<div><b>' + esc(l[0].name) + '</b>' + (l[0].role ? '<small>' + esc(l[0].role) + '</small>' : '') + '</div><div class="c2-props">' +
          l.sort((x, y) => (x.stat === y.stat ? (x.app === 'underdog' ? -1 : 1) : x.stat === 'kills' ? -1 : 1)).map((a) => '<div><button type="button" data-hub="expand" data-id="' + esc(a.key) + '" aria-label="' + esc(pickLine(a) + ', ' + a.rec.offer.platform_label) + '"><span><b>' + esc(bet(a)) + '</b> ' + STAT[a.stat] + '<small>' + esc(a.rec.offer.platform_label) + (a.type !== 'standard' ? ' · ' + a.type : '') + ' · Proj ' + f1(a.proj) + (a.rec.offer.moved_from != null ? ' · was ' + esc(a.rec.offer.moved_from) : '') + '</small></span><span class="c2-r"><b>' + pc(a.p) + '</b><small>' + (a.letter ? esc(a.letter) : esc(word(a) || '–')) + (a.stake != null ? ' · ' + esc(a.stake) + 'U' : '') + '</small></span></button><button type="button" class="c2-tick" data-c2="tick" data-k="' + esc(a.key) + '" aria-pressed="' + inTray(a) + '" aria-label="Compare ' + esc(a.name + ' ' + bet(a) + ' ' + STAT[a.stat] + kindOf(a) + ', ' + a.rec.offer.platform_label) + '">' + (inTray(a) ? V.ICON.check : V.ICON.plus) + '</button></div>').join('') + '</div></div>').join('') + '</div>';
      }).join('') + '<div id="c2-tray">' + compareHtml() + '</div><div id="c2-veto">' + vetoPart(m.id) + '</div><p class="c2-sub">Picks from one match tend to win or lose together.</p></section>';
  }
  const vetoPart = (id) => { const v = vetos[id]; return !v || v.busy ? '<div class="c2-wait" role="status" aria-label="Loading the map veto"><i></i><i></i></div>' : v.error ? problem(v, 'veto-again') : v.html ? '<h3>Map veto</h3>' + v.html : ''; };
  async function loadVeto(id, force) {
    if (vetos[id] && !force && (vetos[id].busy || Date.now() - vetos[id].at < 300000)) return;
    const put = () => { const el = $('#c2-veto'); if (el && R.open === id) el.innerHTML = vetoPart(id); };
    vetos[id] = {busy: true}; put();
    const x = /^hltv:\d+$/.test(id) ? await read('/api/veto?match=' + encodeURIComponent(id), 15000) : {doc: {}};
    vetos[id] = x.doc ? {html: vetoHtml(x.doc.veto), at: Date.now()} : Object.assign({at: Date.now()}, x); put();
  }
  const rAddress = () => { store(localStorage, 'scout-c2-view', R); address(RK.reduce((o, k) => { if (R[k] && !(k === 'o' && R[k] === 'start')) o[k] = R[k]; return o; }, {})); };

  /* ================================================================ one set of listeners */
  let opened = false;                                                    /* the tool the page itself opened with stays where the app puts it (app-like.js) */
  const $id = (x) => D.getElementById(x), tops = {};
  let popped = 0;
  window.addEventListener('popstate', () => { popped = Date.now(); });
  D.addEventListener('scroll', (e) => { if (e.target.id === 'hub-center' && on() && box.offsetParent) tops[tool] = e.target.scrollTop; }, {capture: true, passive: true});
  /* opened by a tap: from the top. Back with the browser's or the phone's Back: where it was, as soon as the page is long enough again */
  function place(want) {
    const c = $id('hub-center'), until = Date.now() + 2500, mine = place.run = {};
    if (!c) return;
    c.scrollTop = want;
    const more = () => { if (place.run !== mine || !want || c.scrollTop >= want - 2 || Date.now() > until) return; c.scrollTop = want; setTimeout(more, 60); };
    ['wheel', 'touchstart', 'keydown'].forEach((n) => c.addEventListener(n, () => { if (place.run === mine) place.run = null; }, {once: true, passive: true}));
    more();
  }
  function focusTitle() { const h = $('h1'); if (enter.fresh) { if (h) h.focus({preventScroll: true}); if (opened) place(enter.top); } opened = true; }
  /* true = this tool has to be drawn; false = it is on screen as asked */
  function enter(name, sec, q) {
    const p = new URLSearchParams(q).toString();
    if (!sec.c2) { sec.c2 = true; wire(sec); }
    enter.top = Date.now() - popped < 600 && tops[name] || 0;
    if (tool === name && params === p && sec.querySelector('.c2')) { if (enter.top && $id('hub-center').scrollTop !== enter.top) place(enter.top); return false; }
    enter.fresh = tool !== name || !sec.querySelector('.c2');
    box = sec; tool = name; params = p;
    return true;
  }
  const trayOut = () => { paintAnswer(); paintMore(); if (tool === 'matches') matches(); };
  const change = () => { if (tool === 'grader') { G.open = true; paintForm(); $('#c2-player').focus(); $('#c2-player').select(); } else { S.open = true; preview(); slateOut(); $('#c2-text').focus(); } };
  const fill = (x) => { G.q = Object.assign(EMPTY(), x); $('#c2-player').value = G.q.p; $('#c2-line').value = G.q.l; grade(); };
  const share = (q) => location.origin + '/?' + new URLSearchParams(Object.entries({p: q.p, l: q.l, t: q.t, lt: q.lt === 'standard' ? '' : q.lt, sc: q.sc === '12' ? '' : q.sc, bk: q.bk, tm: q.tm, vs: q.vs, st: q.st}).filter((e) => e[1]));
  const ACT = {
    set(b) {
      const m = b.dataset.k, v = b.dataset.v;
      G.q[m] = v; Object.assign(G.q, {tm: '', vs: '', st: '', bk: ''}); store(localStorage, 'cs2s_prop', G.q.t); paintForm(); again('[data-k="' + m + '"][data-v="' + v + '"]');
    },
    posted(b) { const r = V.boardRecs()[b.dataset.id]; if (r) fill(query(r)); },
    recent(b) { const x = recent()[+b.dataset.i]; if (x) fill({p: x.p, l: String(x.l), t: x.t === 'hs' ? 'hs' : 'kills', lt: x.lt || 'standard', sc: SCOPE[x.sc] ? x.sc : '12'}); },
    try(b) { const x = TRY[+b.dataset.i]; fill({p: x[0], l: x[1], t: x[2]}); }, forget() { store(localStorage, 'cs2s_hist', []); paintMore(); },
    name(b) { G.q.p = b.dataset.v; fill(G.q); }, 'pick-name'(b) { choose(found[+b.dataset.i]); }, again() { grade(); }, change, turn(b) { const x = turn(+b.dataset.v); if (x) { fill(query(x)); again('[data-c2="turn"][data-v="' + b.dataset.v + '"]'); } },
    near(b) { if (Number(b.dataset.v) !== Number(G.q.l)) fill(Object.assign({}, G.q, {l: b.dataset.v, bk: ''})); }, step(b) { const l = Number(G.q.l) + Number(b.dataset.v); if (l > 0) fill(Object.assign({}, G.q, {l: String(l), bk: ''})); },
    tab(b) { G.tab = b.dataset.v; store(sessionStorage, 'scout-c2-tab', G.tab); paintAnswer(); again('#c2-t-' + G.tab); }, players: loadPlayers,
    match(b) { fill(Object.assign({}, G.q, {match: b.dataset.v, vs: b.dataset.vs, st: b.dataset.st, bk: ''})); },
    add() { if (G.a && G.a.rec) { B().add(G.a.rec); paintAnswer(); } }, 'copy-pick'() { copy(pickLine(G.a), 'Pick copied'); }, 'copy-link'() { copy(share(G.q), 'Link copied'); },
    compare() { flip(G.a); paintAnswer(); paintMore(); again('[data-c2="compare"]'); }, untray(b) { store(sessionStorage, 'scout-c2-compare', tray().filter((x) => x.k !== b.dataset.v)); trayOut(); }, 'tray-clear'() { store(sessionStorage, 'scout-c2-compare', []); trayOut(); },
    tick(b) { const r = V.boardRecs()[b.dataset.k], n = tray().length; if (!r) return; flip(ofRecord(r)); const l = tray().length; if (l !== n) V.toast(l > n ? 'Added to compare: ' + l + ' of 6' : 'Removed from compare'); matches(); again('.c2-tick[data-k="' + b.dataset.k + '"]'); },
    'slate-go'() { gradeSlate(); }, 'slate-retry'(b) { gradeSlate([S.rows[+b.dataset.i]]); },
    'slate-name'(b) { const x = S.rows[+b.dataset.i], was = x.q.p; x.q.p = b.dataset.v; S.text = S.text.split('\n').map((l) => (low(l).startsWith(low(was) + ' ') ? b.dataset.v + l.trim().slice(was.length) : l)).join('\n'); $('#c2-text').value = S.text; store(sessionStorage, 'scout-c2-slate', S.text); preview(); gradeSlate([x]); },
    'slate-open'(b) { const x = S.rows[+b.dataset.i]; T.open('/#/tools?' + new URLSearchParams(Object.entries({v3: 'grader', p: x.a.name, l: x.q.l, t: x.q.t, lt: x.q.lt === 'standard' ? '' : x.q.lt, sc: x.q.sc === '12' ? '' : x.q.sc, bk: x.q.bk}).filter((e) => e[1]))); },
    'slate-add'() { let n = 0; usable().forEach((a) => { if (a.rec && !a.refuse && !B().on(a.rec) && B().add(a.rec)) n++; }); V.toast(n ? 'Added ' + n + ' to your slip' : 'Nothing was added'); slateOut(); }, 'slate-copy'() { const l = usable(); copy(l.map(pickLine).join('\n'), 'Copied ' + l.length + (l.length === 1 ? ' pick' : ' picks')); },
    game(b) { R.open = R.open === b.dataset.id ? '' : b.dataset.id; rAddress(); matches(); const n = [].find.call(box.querySelectorAll('.c2-game'), (g) => g.dataset.id === b.dataset.id); if (n) { n.focus({preventScroll: true}); const y = n.getBoundingClientRect().top; if (y < 60) n.scrollIntoView({block: 'start'}); } },
    filters() { more = !more; filters(); }, 'r-clear'() { Object.assign(R, {q: '', bk: '', t: '', m: '', sd: '', g: '', o: 'start', x: ''}); $('#c2-find').value = ''; naming = false; rAddress(); filters(); matches(); }, 'v-name'() { naming = !naming; filters(); again(naming ? '#c2-view' : '[data-c2="v-name"]'); },
    'v-save'() { const n = $('#c2-view').value.trim().slice(0, 40), v = KEEP.reduce((o, k) => { o[k] = R[k]; return o; }, {}); if (!n) { $('#c2-view').focus(); return; } naming = false; saveViews([{n, v}].concat(views().filter((x) => x.n !== n && sig(x.v) !== sig(v)))); V.toast('View saved'); again('[data-c2="v-use"]'); },
    'v-use'(b) { const x = views()[+b.dataset.i]; if (!x) return; Object.assign(R, x.v, {open: ''}); $('#c2-find').value = R.q; rAddress(); filters(); matches(); again('[data-c2="v-use"][data-i="' + b.dataset.i + '"]'); },
    'v-drop'(b) { const l = views(), x = l.splice(+b.dataset.i, 1)[0]; saveViews(l); if (x) V.toast('View deleted'); again('[data-c2="r-link"]'); }, 'r-link'() { copy(location.origin + '/#/tools?' + params, 'Link copied'); },
    'r-again'() { board.state = 'loading'; matches(); loadBoard().then(() => { if (tool === 'matches' && on()) matches(); }); }, 'veto-again'() { loadVeto(R.open, true); }
  };
  function again(sel) { const n = $(sel); if (n) n.focus({preventScroll: true}); }
  function wire(sec) {
    sec.addEventListener('click', (e) => {
      const b = e.target.closest('[data-c2]');
      if (b && !b.disabled && ACT[b.dataset.c2]) ACT[b.dataset.c2](b);
    });
    sec.addEventListener('submit', (e) => { e.preventDefault(); grade(); });
    sec.addEventListener('change', (e) => {
      const k = e.target.dataset && e.target.dataset.c2Set;
      if (!k) return;
      if (k === 'sort') { S.sort = e.target.value; slateOut(); again('[data-c2-set="sort"]'); } else if (k.startsWith('m.')) { M[k.slice(2)] = e.target.value; if (k === 'm.bk') loadPlayers(); else { $('#c2-players').innerHTML = playersHtml(); pictures(); } again('[data-c2-set="' + k + '"]'); } else if (k.startsWith('r.')) { R[k.slice(2)] = e.target.value; rAddress(); filters(); matches(); again('[data-c2-set="' + k + '"]'); } else { G.q[k] = e.target.value; Object.assign(G.q, {tm: '', vs: '', st: '', bk: ''}); }
    });
    let t = null;
    sec.addEventListener('input', (e) => {
      const i = e.target.id, v = e.target.value;
      if (i === 'c2-player') { G.q = Object.assign(EMPTY(), {p: v, l: G.q.l, t: G.q.t, lt: G.q.lt, sc: G.q.sc}); paintForm(); lookup(); }
      if (i === 'c2-line') { G.q.l = v.replace(',', '.'); Object.assign(G.q, {tm: '', vs: '', st: '', bk: ''}); }
      if (i === 'c2-text') { S.text = v; store(sessionStorage, 'scout-c2-slate', v); preview(); }
      if (i === 'c2-find') { clearTimeout(t); t = setTimeout(() => { R.q = v.trim(); rAddress(); matches(); }, 150); }
    });
    sec.addEventListener('keydown', (e) => {
      if (e.target.id === 'c2-text' && e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); gradeSlate(); }
      if (e.target.id === 'c2-view' && e.key === 'Enter') { e.preventDefault(); ACT['v-save'](); }
      if (e.target.id !== 'c2-player' || !found.length) return;
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault(); at = (at + (e.key === 'ArrowDown' ? 1 : -1) + found.length) % found.length;
        sec.querySelectorAll('#c2-names li').forEach((n, i) => { n.setAttribute('aria-selected', String(i === at)); if (i === at) n.scrollIntoView({block: 'nearest'}); });
        e.target.setAttribute('aria-activedescendant', 'c2-n' + at);
      } else if (e.key === 'Enter' && at >= 0) { e.preventDefault(); choose(found[at]); } else if (e.key === 'Escape') { e.stopPropagation(); names([]); }
    });
    sec.addEventListener('focusout', (e) => { if (e.target.id === 'c2-player') setTimeout(() => { if (D.activeElement !== e.target) names([]); }, 200); });
    D.addEventListener('keydown', (e) => {                              /* K and H choose the stat, as on the old page */
      if (tool !== 'grader' || !on() || e.ctrlKey || e.metaKey || e.altKey || /^(?:INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || $id('hub-card') && !$id('hub-card').hidden) return;
      const v = {k: 'kills', h: 'hs'}[low(e.key)], b = v && $('[data-k="t"][data-v="' + v + '"]');
      if (b) b.click();
    });
    let due = 0;
    D.addEventListener('scout-v3-recs', () => {                          /* the board was read again */
      if (!on() || due) return;
      due = setTimeout(() => { due = 0; if (!on()) return; if (tool === 'matches') matches(); else if (tool === 'grader') { if (D.activeElement !== $('#c2-player')) paintForm(); relook(); } else if (tool === 'slate') slateLook(); }, 300);
    });
    setInterval(() => { if (on() && !D.hidden) loadBoard().then(() => { if (tool === 'matches' && on() && board.failed) matches(); }); }, 60000);
  }
})();
