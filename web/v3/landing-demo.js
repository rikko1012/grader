/* Prop Grader ad-visitor landing (SCOUT_LANDING_AD). Inlined by landing_v3.py. Every number drawn here comes from the dated saved
   example inlined as #lad-data (web/v3/landing-demo.json: the member board of 2026-11-25 18:32 UTC, finished games) and the
   payout tables landing_v3 adds from payout_reference.py. Nothing is read from the network, nothing is stored in the browser,
   no probability is animated from one value to another: a changed line shows the value saved for that line, or none.

   Hero demo: Pick a sport -> Find the prop -> Open the card -> Read the case (the saved results drawn against the line) -> Change
   the period (Maps 1-2 -> Map 1: the board, the card, the history and the caption switch to the Map 1 example, saved on its own
   board and date, DATA.period) -> Add to slip. It plays once more after the first
   pass and then stops. Pause control; the step buttons jump to any step; any click, tap or key inside the demo hands it to the
   visitor (the tour stops); it waits while the demo is off screen or the tab is hidden; reduced motion shows the final step with
   no movement. Phones get one surface: the board, or the card with Back. */
(() => {
  'use strict';
  const D = document, $ = (s, r) => (r || D).querySelector(s), $$ = (s, r) => [...(r || D).querySelectorAll(s)];
  const RM = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const f1 = n => Number(n).toFixed(1);
  const safe = fn => { try { fn(); } catch (e) { /* one broken block never stops the others */ } };

  safe(() => {
    const code = new URLSearchParams(location.search).get('signin_error');
    if (!code) return;
    const msg = {expired: 'Sign-in expired. Please try again.', whop: 'Whop sign-in did not complete. Please try again.',
      no_account: 'Whop did not return your account. Please try again.'};
    const el = D.getElementById('signin-error');
    el.textContent = Object.prototype.hasOwnProperty.call(msg, code) ? msg[code] : 'Sign-in did not complete. Please try again.';
    el.hidden = false;
  });

  let DATA = null;
  try { DATA = JSON.parse($('#lad-data').textContent); } catch (e) { DATA = null; }
  if (!DATA || !Array.isArray(DATA.rows)) return;
  const ROWS = DATA.rows, CARD = DATA.card || {};
  /* the second saved period (Map 1, its own saved board and date): rows and one card, drawn only when the period is picked */
  const PERIOD = DATA.period && Array.isArray(DATA.period.rows) ? DATA.period : null;
  const PROWS = PERIOD ? PERIOD.rows : [];
  const byId = Object.fromEntries(ROWS.concat(PROWS).map(r => [r.id, r]));
  const CARDS = {};
  if (CARD.id) CARDS[CARD.id] = CARD;
  if (PERIOD && PERIOD.card && PERIOD.card.id) CARDS[PERIOD.card.id] = PERIOD.card;
  const PER_ALL = [['maps12', 'Maps 1–2'], ['map1', 'Map 1']];
  const PER_TXT = {'Maps 1–2': 'Maps 1–2: the kills from the first two maps of the series added together. A third map never counts.',
    'Map 1': 'Map 1: the first map only. The line, the projection, the estimate and the history are all Map 1 numbers, so the example changes with the period.',
    'Full game': 'Full game: the whole game. NBA and NFL rows in this example are full-game lines.'};
  const LABEL = {maps12: `Saved example · ${DATA.date || ''} · ${DATA.scope || ''}`,
    map1: PERIOD ? `Saved example · ${PERIOD.date} · ${PERIOD.scope}` : ''};
  const APP = {pp: 'PrizePicks', ud: 'Underdog'}, SPORT = {all: 'All', cs2: 'CS2', nba: 'NBA', nfl: 'NFL'};
  const POWER = DATA.power || {}, FLEX = DATA.flex || {};
  const minus = g => String(g).replace('-', '−');
  const grade = o => o.g ? `<span class="sc-grade sc-grade--sm">${esc(minus(o.g))}</span>`
    : `<span class="sc-grade sc-grade--sm sc-grade--lean">Lean ${esc(o.side)}</span>`;
  const av = n => `<span class="sc-avatar" aria-hidden="true"><span class="sc-avatar__face">${esc(String(n)[0].toUpperCase())}</span></span>`;
  const hitsCls = (k, n) => k / n >= 0.6 ? ' is-pos' : k / n <= 0.4 ? ' is-neg' : '';
  const hits = (k, n) => `<span class="sc-hits${hitsCls(k, n)}"><b>${k}</b><em>/${n}</em></span>`;
  const PLUS = '<svg viewBox="0 0 16 16" aria-hidden="true"><path class="p" d="M8 3v10M3 8h10"/><path class="c" d="M3.5 8.5l3 3 6-7"/></svg>';
  const appOf = (r, app) => r[app] ? app : r.pp ? 'pp' : 'ud';   // two Map 1 rows have one app only (doc PrizePicks, HObbit Underdog)
  const offer = (r, app) => r[appOf(r, app)];
  /* L-window hits for a card that has its game-by-game series: values strictly beyond the line on the Grader's side; a value on
     the line is a push and is counted apart, never as a hit or a miss */
  const tally = (line, side, n, card) => {
    const xs = ((card || CARD).last20 || []).slice(0, n);
    return {hit: xs.filter(v => side === 'Under' ? v < line : v > line).length, push: xs.filter(v => v === line).length, n: xs.length};
  };
  const be = n => POWER[n] ? 100 * Math.pow(1 / POWER[n], 1 / n) : null;   // break-even per leg for a PrizePicks Power entry

  /* ================================================================== hero demo */
  safe(() => {
    const demo = $('#demo'), stage = $('.lad-stage', demo);
    if (!demo || !stage) return;
    const S = {sport: 'all', app: 'pp', per: 'maps12', sel: null, view: 'board', win: 10, slip: [], step: -1, reveal: false};
    const steps = $$('[data-step]', demo), pauseBtn = $('[data-act="pause"]', demo), stepsBox = $('.lad-steps', demo);
    const STEP_NAMES = steps.map(b => b.textContent), LAST = steps.length - 1;
    const capEl = $('.lad-cap', demo), capTail = ' Finished games, not current picks.';
    const live = $('.lad-live', demo), nowEl = $('.lad-now', demo);
    const say = t => { if (live && live.textContent !== t) live.textContent = t; };

    $('.lad-sports', demo).innerHTML = Object.keys(SPORT).map(k => `<button type="button" class="sc-pill" data-sport="${k}" aria-pressed="false">${SPORT[k]}</button>`).join('');
    $('.lad-apps', demo).innerHTML = ['pp', 'ud'].map(a => `<button type="button" class="sc-pill" data-app="${a}" aria-pressed="false">${APP[a]}</button>`).join('');
    const perBox = $('.lad-pers', demo);
    if (perBox && PERIOD) perBox.innerHTML = PER_ALL.map(([k, t]) => `<button type="button" class="sc-pill" data-per="${k}" aria-pressed="false">${t}</button>`).join('');

    /* the board: the period picks which saved board is shown (Maps 1–2: Nov 25; Map 1: its own saved board and date) */
    function list() {
      if (S.per === 'map1') return PROWS.filter(r => S.sport === 'all' || r.sport === S.sport);
      return ROWS.filter(r => S.sport === 'all' || r.sport === S.sport);
    }
    function rows() {
      const xs = list();
      $('.lad-rows', demo).innerHTML = xs.length ? xs.map(r => {
        const a = appOf(r, S.app), o = offer(r, S.app), on = S.slip.some(l => l.id === r.id), alt = a !== S.app ? ` on ${APP[a]}` : '';
        /* a row the selected app does not list shows the other app's line, named in the market column (wide) and under the name
           (tablet / phone, where the market column is hidden), so it never reads as the selected app's line */
        return `<li class="lad-row${r.id === S.sel ? ' on' : ''}" data-id="${r.id}">
          <button type="button" class="lad-pick" data-act="open" aria-pressed="${r.id === S.sel}" aria-label="Open ${esc(r.name)}, ${esc(r.stat)} ${esc(r.per)}${alt}">${av(r.name)}<span class="lad-who"><b>${esc(r.name)}</b><small>${esc([S.sport === 'all' ? SPORT[r.sport] : '', r.role, r.match].filter(Boolean).join(' · '))}${alt ? `<span class="lad-alt"> · ${APP[a]} line</span>` : ''}</small></span></button>
          <span class="lad-mk">${esc(r.stat)}<small>${esc(r.per)}${a !== S.app ? ' · ' + APP[a] : ''}</small></span>
          <span class="lad-ln">${o.line}</span>
          <span class="lad-sd"><span class="lad-side ${o.side === 'Over' ? 'ov' : 'un'}">${o.side}<span class="ln2"> ${o.line}</span></span><b>${f1(o.p)}%</b></span>
          <span class="lad-gr">${grade(o)}</span>
          <button type="button" class="lad-add" data-act="add" aria-pressed="${on}" aria-label="${on ? 'Remove' : 'Add'} ${esc(r.name)} ${o.side} ${o.line}${alt} ${on ? 'from' : 'to'} slip">${PLUS}</button></li>`;
      }).join('') : `<li class="lad-empty">${S.per === 'map1' ? 'The Map 1 example has CS2 rows only. NBA and NFL rows are full-game lines: pick Maps 1–2 to see them.' : 'No saved rows for this sport.'}</li>`;
      $$('[data-sport]', demo).forEach(b => b.setAttribute('aria-pressed', String(b.dataset.sport === S.sport)));
      $$('[data-app]', demo).forEach(b => b.setAttribute('aria-pressed', String(b.dataset.app === S.app)));
      $$('[data-per]', demo).forEach(b => b.setAttribute('aria-pressed', String(b.dataset.per === S.per)));
      if (capEl && LABEL[S.per]) { const t = LABEL[S.per] + '.' + capTail; if (capEl.textContent !== t) capEl.textContent = t; }
    }

    function chart(r, o) {
      const C = CARDS[r.id];
      if (!C || !Array.isArray(C.last20) || o.side == null) return '';
      const xs = C.last20.slice().reverse();                   // oldest left, newest right
      const top = Math.max(...xs, o.line) * 1.08, t = tally(o.line, o.side, S.win, C);
      const bars = xs.map((v, i) => {
        const age = xs.length - 1 - i;                         // 0 = newest
        const hit = o.side === 'Under' ? v < o.line : v > o.line;
        return `<i class="${hit ? 'hit' : ''}${age >= S.win ? ' out' : ''}" style="height:${(v / top * 100).toFixed(1)}%;--k:${i}" title="${v}"></i>`;
      }).join('');
      return `<p class="lad-h4">Saved results against this line</p>
        <div class="lad-win" role="group" aria-label="History window">${[5, 10, 20].map(n => `<button type="button" data-win="${n}" aria-pressed="${S.win === n}">L${n}</button>`).join('')}</div>
        <div class="lad-chart${S.reveal && !RM ? ' reveal' : ''}" role="img" aria-label="Last ${S.win} ${esc(r.per)} kill totals: ${t.hit} of ${t.n} ${o.side} ${o.line}">${bars}<span class="lnm" style="bottom:${(o.line / top * 100).toFixed(1)}%"><span>${o.line}</span></span></div>
        <div class="lad-hits"><span>L${S.win}: ${hits(t.hit, t.n)} ${o.side} ${o.line}${t.push ? ` · ${t.push} on the line` : ''}</span><span>${['L5', 'L10', 'L20'].map((k, i) => { const x = tally(o.line, o.side, [5, 10, 20][i], C); return `${k} ${x.hit}/${x.n}`; }).join(' · ')}</span></div>
        <p class="lad-note">${esc(C.last20_note || '')}. Recent results are context; the model estimate is the forecast.</p>`;
    }

    function card() {
      const box = $('.lad-card', demo), r = byId[S.sel];
      if (!r) {
        box.innerHTML = `<div class="lad-chd">${av('?')}<div><h3>Player card</h3><p>Open a player from the board.</p></div></div>
          <p class="lad-note">The card shows the projection, the Grader’s side, the model estimate and grade at the exact line, and the results behind them.</p>`;
        return;
      }
      const C = CARDS[r.id];
      const a = appOf(r, S.app), o = offer(r, S.app), oa = a === 'pp' ? 'ud' : 'pp', other = r[oa];
      const on = S.slip.some(l => l.id === r.id);
      let scale = '';
      if (r.proj != null) {
        const gap = r.proj - o.line, lo = Math.min(r.proj, o.line) - 4, hi = Math.max(r.proj, o.line) + 4, at = v => ((v - lo) / (hi - lo) * 100).toFixed(1);
        scale = `<div class="lad-scale"><div class="lad-scale-l"><span>Projection <b>${f1(r.proj)}</b></span><span>Line <b>${o.line}</b></span></div>
          <div class="lad-track" aria-hidden="true"><i class="ln" style="left:${at(o.line)}%"></i><i class="pj" style="left:${at(r.proj)}%"></i></div>
          <span>Projection ${f1(Math.abs(gap))} ${gap >= 0 ? 'above' : 'below'} the line</span></div>`;
      }
      const hist = chart(r, o) || (o.hit != null ? `<p class="lad-h4">Saved results against this line</p><div class="lad-hits"><span>L10: ${hits(o.hit, 10)} ${o.side} ${o.line}</span></div><span class="sc-meter" aria-hidden="true"><i style="width:${o.hit * 10}%"></i></span>` : '');
      const fx = C && Array.isArray(C.factors) ? `<details class="lad-fx"><summary>Factors: ${C.factors.filter(f => f[2]).length} in this grade, ${C.factors.filter(f => !f[2]).length} context</summary><table><tbody>${C.factors.map(f => `<tr><td>${esc(f[0])}</td><td>${esc(f[1])}</td><td class="${f[2] ? 'used' : ''}">${f[2] ? 'Used' : 'Weight 0'}</td></tr>`).join('')}</tbody></table></details>` : '';
      const oth = other ? `<div class="lad-oth">${APP[oa]} line <b>${other.line}</b>${other.from != null ? ` (opened ${other.from})` : ''} · ${other.side} <b>${f1(other.p)}%</b> · ${other.g ? 'Grade ' + esc(minus(other.g)) : 'Lean ' + other.side}</div>` : '';
      const ptx = (PER_TXT[r.per] || '').replace(/^[^:]+:\s*/, '');
      const per = `<p class="lad-per"><b>${esc(r.per)}</b> ${esc(ptx.charAt(0).toUpperCase() + ptx.slice(1))}</p>`;
      const when = r.per === 'Map 1' && PERIOD ? `<p class="lad-when">Saved example · ${esc(PERIOD.date)}</p>` : '';
      box.innerHTML = `<button type="button" class="lad-back" data-act="back">‹ Board</button>
        <div class="lad-chd">${av(r.name)}<div><h3>${esc(r.name)}</h3><p>${esc([r.role, r.team].filter(Boolean).join(' · ') || SPORT[r.sport])}</p></div></div>
        <p class="lad-cmatch">${esc(r.match)} · ${esc(r.stat)}, ${esc(r.per)} · ${APP[a]} ${o.line}</p>${when}
        <div class="lad-dec"><small>Grader side</small><strong>${o.side} ${o.line}</strong><span class="p"><b>${f1(o.p)}%</b> model estimate</span>${grade(o)}</div>
        ${per}${scale}${hist}${oth}${fx}
        <button type="button" class="lad-cadd" data-act="add-card" aria-pressed="${on}">${on ? 'In your slip' : `Add ${o.side} ${o.line} to slip`}</button>`;
    }

    function tray(fresh) {
      const t = $('.lad-tray', demo), n = S.slip.length;
      if (!n) { t.innerHTML = '<span class="t">Slip · empty. Press + on a row or Add on the card.</span>'; return; }
      const apps = new Set(S.slip.map(l => l.app)), boards = new Set(S.slip.map(l => byId[l.id].per === 'Map 1' ? 'map1' : 'maps12'));
      let pay;
      if (boards.size > 1) pay = '<span class="lad-pay">Legs from two saved examples<b>Not priced as one entry</b></span>';
      else if (apps.size > 1) pay = '<span class="lad-pay">Two apps<b>One entry per app</b></span>';
      else if (n === 1) pay = '<span class="lad-pay">Add one more<b>2+ picks</b></span>';
      else if ([...apps][0] === 'pp' && POWER[n]) pay = `<span class="lad-pay">PrizePicks Power · ${n} picks · break-even ${f1(be(n))}% a leg<b>${POWER[n]}× if every leg hits</b></span>`;
      else pay = `<span class="lad-pay">${APP[[...apps][0]]} · ${n} picks<b>Priced in Slip Studio</b></span>`;
      t.innerHTML = `<span class="t">Slip · ${n}</span><ul class="lad-legs">${S.slip.map(l => { const r = byId[l.id], o = r[l.app] || offer(r, l.app); return `<li class="lad-leg${l.id === fresh && !RM ? ' new' : ''}"><b>${esc(r.name)}</b><span>${o.side} ${o.line}<small> · ${esc(r.per)}${apps.size > 1 ? ' · ' + APP[l.app] : ''}</small></span><button type="button" data-act="drop" data-id="${r.id}" aria-label="Remove ${esc(r.name)} from slip">×</button></li>`; }).join('')}</ul>${pay}`;
    }

    function paint(opt) {
      opt = opt || {};
      rows();
      if (opt.card !== false) card();
      tray(opt.fresh);
      stage.dataset.view = S.view;
      steps.forEach((b, i) => { b.classList.toggle('done', i < S.step); if (i === S.step) b.setAttribute('aria-current', 'step'); else b.removeAttribute('aria-current'); });
      stepsBox.dataset.now = S.step >= 0 ? `Step ${S.step + 1} of ${steps.length} · ${STEP_NAMES[S.step]}` : 'Saved example';
      if (nowEl) nowEl.textContent = S.step >= 0 ? `${S.step + 1} · ${STEP_NAMES[S.step]}` : '';    // phone: the buttons show numbers only
    }

    function enter(box) { if (!RM && box) { box.classList.remove('enter'); void box.offsetWidth; box.classList.add('enter'); } }
    function hint(el) { if (!RM && el) { el.classList.remove('lad-pill-hint'); void el.offsetWidth; el.classList.add('lad-pill-hint'); } }
    function openCard(id, animate) {
      S.sel = id; S.view = 'card'; S.reveal = !!animate;
      paint();
      if (animate) enter($('.lad-card', demo));
      const r = byId[id], o = offer(r, S.app);
      say(`${r.name} card: ${o.side} ${o.line}, ${f1(o.p)}% model estimate, ${o.g ? 'grade ' + minus(o.g) : 'Lean ' + o.side}.`);
    }
    function toggle(id) {
      const r = byId[id], a = appOf(r, S.app), i = S.slip.findIndex(l => l.id === id);
      if (i >= 0) { S.slip.splice(i, 1); paint(); say(`${r.name} removed from the slip.`); }
      else { S.slip.push({id, app: a}); paint({fresh: id}); say(`${r.name} ${r[a].side} ${r[a].line} added. Slip: ${S.slip.length}.`); }
    }
    /* the period: the board switches to that period's saved board and the card moves to that period's own example with its
       explanation (each saved row belongs to one period, so the old card cannot stay). When the sport filter leaves no example on
       the new board, the card waits for a pick. The view (board or card) stays as the visitor left it. */
    function setPer(k, animate) {
      if (!PERIOD || k === S.per) return;
      S.per = k;
      if (!list().some(r => r.id === S.sel)) {
        const ex = k === 'map1' ? PTARGET : TARGET;
        S.sel = ex && list().some(r => r.id === ex) ? ex : null;
        if (!S.sel) S.view = 'board';
      }
      S.reveal = !!animate;
      paint();
      if (animate) { $$('.lad-row', demo).forEach(li => li.classList.add('flash')); if (S.sel) enter($('.lad-card', demo)); }
      const r = byId[S.sel], o = r && offer(r, S.app);
      say(`Period: ${k === 'map1' ? 'Map 1' : 'Maps 1–2'}. ${LABEL[k]}.${r ? ` ${r.name} card: ${r.per}, ${o.side} ${o.line}, ${f1(o.p)}% model estimate.` : ''}`);
    }

    /* the tour: each step's whole state, so a jump to any step is exact */
    const TARGET = CARD.id && byId[CARD.id] ? CARD.id : ROWS[0].id, TSPORT = byId[TARGET].sport, TAPP = CARD.app || 'pp';
    const PTARGET = PERIOD && PERIOD.card && byId[PERIOD.card.id] ? PERIOD.card.id : null;
    const PSTEP = PTARGET ? steps.findIndex(b => b.dataset.key === 'period') : -1;
    function setStep(k, animate, speak) {
      S.step = k; S.app = TAPP; S.win = 10; S.reveal = false;
      S.sport = k >= 0 ? TSPORT : 'all';
      const inPer = PSTEP >= 0 && k >= PSTEP;
      S.per = inPer ? 'map1' : 'maps12';
      const tgt = inPer ? PTARGET : TARGET;
      S.sel = k >= 2 ? tgt : null;
      S.view = k >= 2 ? 'card' : 'board';
      S.slip = k >= LAST ? [{id: tgt, app: TAPP}] : [];
      if (k === 3 || k === PSTEP) S.reveal = true;
      paint({fresh: k === LAST ? tgt : null});
      const row = $(`.lad-row[data-id="${tgt}"]`, demo);
      if (k === 1 && row) row.classList.add('hl');
      if (k === 0 && animate) hint($(`[data-sport="${TSPORT}"]`, demo));
      if ((k === 2 || k === PSTEP) && animate) enter($('.lad-card', demo));
      if (k === PSTEP && animate) hint($('[data-per="map1"]', demo));
      if (speak) say(`Step ${k + 1} of ${steps.length}: ${STEP_NAMES[k]}.`);   // only a visitor's step click speaks; the timed tour is silent
    }

    const T = {timer: null, playing: false, owner: false, visible: false, passes: 0};
    const STEP_MS = 2800, HOLD_MS = 4200, MAX_PASSES = 2;
    function canRun() { return T.playing && T.visible && !D.hidden; }
    function schedule() {
      clearTimeout(T.timer); T.timer = null;
      if (!canRun()) return;
      const last = S.step >= LAST;
      T.timer = setTimeout(() => {
        if (!canRun()) return;
        if (last) {
          T.passes += 1;
          if (T.passes >= MAX_PASSES) { stop(false); return; }
          setStep(0, true);
        } else setStep(S.step + 1, true);
        schedule();
      }, last ? HOLD_MS : STEP_MS);
    }
    function setPauseUi() {
      pauseBtn.setAttribute('aria-pressed', String(!T.playing));
      $('span', pauseBtn).textContent = T.playing ? 'Pause' : 'Play';
      pauseBtn.setAttribute('aria-label', T.playing ? 'Pause tour' : 'Play tour');
    }
    function play() { T.playing = true; T.owner = false; if (S.step >= LAST || S.step < 0) { T.passes = 0; setStep(0, true); } setPauseUi(); schedule(); }
    function stop(byVisitor) { T.playing = false; if (byVisitor) T.owner = true; clearTimeout(T.timer); T.timer = null; setPauseUi(); }

    pauseBtn.addEventListener('click', () => { if (T.playing) stop(true); else play(); });
    steps.forEach((b, i) => b.addEventListener('click', () => { stop(true); setStep(i, true, true); }));

    /* the rows and the slip are redrawn on every action, which drops keyboard focus to <body>: after a row's open or +, or a
       slip leg's x, focus goes back to the same control (or the nearest one left), never during the timed tour */
    const narrow = () => matchMedia('(max-width: 759px)').matches;
    function refocus(b, li) {
      if (D.activeElement && D.activeElement !== D.body && D.activeElement.isConnected) return;
      let ts = [];
      if (b.dataset.act === 'open' && li) ts = [narrow() ? $('.lad-back', demo) : $(`.lad-row[data-id="${li.dataset.id}"] .lad-pick`, demo)];
      else if (b.dataset.act === 'add' && li) ts = [$(`.lad-row[data-id="${li.dataset.id}"] .lad-add`, demo)];
      else if (b.dataset.act === 'drop') {
        const xs = $$('.lad-tray [data-act="drop"]', demo), i = Number(b.dataset.i || 0);
        ts = [xs[Math.min(i, xs.length - 1)], $(`.lad-row[data-id="${b.dataset.id}"] .lad-add`, demo), $('.lad-cadd', demo)];
      }
      const t = ts.find(x => x && x.offsetParent !== null);
      if (t) t.focus();
    }
    stage.addEventListener('click', e => {
      const b = e.target.closest('button');
      if (!b || !stage.contains(b)) return;
      stop(true);
      const li = b.closest('.lad-row');
      if (b.dataset.act === 'drop') b.dataset.i = String($$('.lad-tray [data-act="drop"]', demo).indexOf(b));
      if (b.dataset.sport) { S.sport = b.dataset.sport; if (!list().some(r => r.id === S.sel) && S.view === 'board') S.sel = null; paint({card: false}); }
      else if (b.dataset.app) { S.app = b.dataset.app; paint(); }
      else if (b.dataset.per) setPer(b.dataset.per, true);
      else if (b.dataset.act === 'open' && li) openCard(li.dataset.id, true);
      else if (b.dataset.act === 'add' && li) toggle(li.dataset.id);
      else if (b.dataset.act === 'add-card' && S.sel) { toggle(S.sel); const n = $('.lad-cadd', demo); if (n) n.focus(); }
      else if (b.dataset.act === 'drop') toggle(b.dataset.id);
      else if (b.dataset.act === 'back') { S.view = 'board'; paint({card: false}); const r = $(`.lad-row[data-id="${S.sel}"] .lad-pick`, demo); if (r) r.focus(); }
      else if (b.dataset.win) { S.win = Number(b.dataset.win); S.reveal = false; card(); const w = $(`[data-win="${S.win}"]`, demo); if (w) w.focus(); }
      if (e.detail === 0) refocus(b, li);          // keyboard-made clicks only: a mouse or touch click never scrolls the page to a control
    });
    stage.addEventListener('keydown', e => { if (e.key !== 'Tab' && e.key !== 'Shift') stop(true); });
    stage.addEventListener('pointerdown', () => stop(true), {passive: true});
    stage.addEventListener('wheel', () => stop(true), {passive: true});

    $$('[data-try]').forEach(a => a.addEventListener('click', e => {
      e.preventDefault();
      stop(true);
      if (S.step < 0) setStep(0, false);
      demo.scrollIntoView({behavior: RM ? 'auto' : 'smooth', block: 'start'});
      const first = $(`[data-sport="${TSPORT}"]`, demo) || $('[data-step]', demo);
      setTimeout(() => first && first.focus({preventScroll: true}), RM ? 0 : 450);
    }));

    if ('IntersectionObserver' in window) {
      new IntersectionObserver(es => es.forEach(en => { T.visible = en.isIntersecting; if (T.visible) schedule(); else { clearTimeout(T.timer); T.timer = null; } }),
        {threshold: 0.3}).observe(demo);
    } else T.visible = true;
    D.addEventListener('visibilitychange', () => { if (D.hidden) { clearTimeout(T.timer); T.timer = null; } else schedule(); });

    if (RM) { setStep(LAST, false); T.playing = false; setPauseUi(); }
    else { setStep(0, false); T.playing = true; setPauseUi(); schedule(); }
    window.__ladDemo = {state: S, tour: T, setStep, last: LAST};      // tests read the demo's state; nothing else uses it
  });

  /* ================================================================== reviews carousel: no clones; auto only while visible, not
     hovered or focused, never after the visitor touches it, never under reduced motion */
  safe(() => {
    const sec = $('#reviews'), win = sec && $('.lad-rv-win', sec), track = sec && $('.lad-rv-track', sec);
    if (!sec || !win || !track || !track.children.length) return;
    const pauseB = $('[data-rv="pause"]', sec);
    const C = {auto: !RM, owner: false, hover: false, focus: false, visible: false, timer: null};
    const step = () => { const c = track.children[0]; return c ? c.getBoundingClientRect().width + 16 : 300; };
    const atEnd = () => win.scrollLeft + win.clientWidth >= win.scrollWidth - 4;
    function go(dir) {
      if (dir > 0 && atEnd()) win.scrollTo({left: 0, behavior: RM ? 'auto' : 'smooth'});
      else if (dir < 0 && win.scrollLeft <= 2) win.scrollTo({left: win.scrollWidth, behavior: RM ? 'auto' : 'smooth'});
      else win.scrollBy({left: dir * step(), behavior: RM ? 'auto' : 'smooth'});
    }
    const ui = () => { pauseB.setAttribute('aria-pressed', String(!C.auto)); pauseB.textContent = C.auto ? 'Pause' : 'Play'; };
    function tick() {
      clearTimeout(C.timer); C.timer = null;
      if (!C.auto || C.hover || C.focus || !C.visible || D.hidden) return;
      C.timer = setTimeout(() => { if (C.auto && !C.hover && !C.focus && C.visible && !D.hidden) go(1); tick(); }, 6000);
    }
    const take = () => { C.auto = false; C.owner = true; ui(); tick(); };
    $('[data-rv="prev"]', sec).addEventListener('click', () => { take(); go(-1); });
    $('[data-rv="next"]', sec).addEventListener('click', () => { take(); go(1); });
    pauseB.addEventListener('click', () => { C.auto = !C.auto; if (C.auto) C.owner = false; ui(); tick(); });
    win.addEventListener('pointerdown', take, {passive: true});
    win.addEventListener('wheel', take, {passive: true});
    win.addEventListener('keydown', e => { if (e.key === 'ArrowRight') { take(); go(1); e.preventDefault(); } else if (e.key === 'ArrowLeft') { take(); go(-1); e.preventDefault(); } });
    sec.addEventListener('mouseenter', () => { C.hover = true; tick(); });
    sec.addEventListener('mouseleave', () => { C.hover = false; tick(); });
    sec.addEventListener('focusin', () => { C.focus = true; tick(); });
    sec.addEventListener('focusout', () => { C.focus = sec.contains(D.activeElement); tick(); });
    if ('IntersectionObserver' in window) new IntersectionObserver(es => es.forEach(en => { C.visible = en.isIntersecting; tick(); }), {threshold: 0.4}).observe(win);
    D.addEventListener('visibilitychange', tick);
    ui();
    window.__ladReviews = C;
  });

  const DEMOS = {
    /* Find: side, app and "lines differ" filters over the saved rows */
    find(box) {
      const F = {side: 'Both', app: 'pp', differ: false};
      function draw(flash) {
        const list = ROWS.filter(r => {
          const o = offer(r, F.app);
          if (F.side !== 'Both' && o.side !== F.side) return false;
          if (F.differ && !(r.pp && r.ud && r.pp.line !== r.ud.line)) return false;
          return true;
        });
        box.innerHTML = `<div class="lad-dh"><h4>Board</h4><div class="lad-ctl" role="group" aria-label="Filters">
            ${['Both', 'Over', 'Under'].map(s => `<button type="button" class="sc-pill" data-side="${s}" aria-pressed="${F.side === s}">${s === 'Both' ? 'Both sides' : s}</button>`).join('')}
            <button type="button" class="sc-pill" data-differ aria-pressed="${F.differ}">Lines differ</button></div></div>
          <div class="lad-ctl" role="group" aria-label="App" style="margin-bottom:8px">${['pp', 'ud'].map(a => `<button type="button" class="sc-pill" data-app="${a}" aria-pressed="${F.app === a}">${APP[a]}</button>`).join('')}</div>
          <div>${list.map(r => { const o = offer(r, F.app), a = appOf(r, F.app); const gap = r.pp && r.ud && r.pp.line !== r.ud.line;
            return `<div class="lad-mrow${flash ? ' flash' : ''}"><span><b>${esc(r.name)}</b><small>${esc(SPORT[r.sport])} · ${esc(r.stat)}, ${esc(r.per)}${a !== F.app ? ' · ' + APP[a] : ''}</small></span><span class="hide-ph">${gap ? `<span class="lad-gapchip">PP ${r.pp.line} · UD ${r.ud.line}</span>` : ''}</span><span>${o.side} ${o.line} · <b>${f1(o.p)}%</b></span>${grade(o)}</div>`; }).join('') || '<p class="lad-count">No saved rows match these filters.</p>'}</div>
          <p class="lad-count">${list.length} of ${ROWS.length} saved rows shown</p>`;
      }
      box.addEventListener('click', e => {
        const b = e.target.closest('button'); if (!b) return;
        if (b.dataset.side) F.side = b.dataset.side; else if (b.hasAttribute('data-differ')) F.differ = !F.differ; else if (b.dataset.app) F.app = b.dataset.app; else return;
        draw(!RM);
        const n = $(b.dataset.side ? `[data-side="${b.dataset.side}"]` : b.dataset.app ? `[data-app="${b.dataset.app}"]` : '[data-differ]', box); if (n) n.focus();
      });
      draw(false);
    },
    /* Understand: the saved series against either app's line, three windows, and the factor list */
    understand(box) {
      const r = byId[CARD.id];
      if (!r || !Array.isArray(CARD.last20)) { box.hidden = true; return; }
      const U = {app: CARD.app || 'pp', win: 10};
      function draw(anim) {
        const o = r[U.app], xs = CARD.last20.slice().reverse(), top = Math.max(...xs, o.line) * 1.08, t = tally(o.line, o.side, U.win);
        box.innerHTML = `<div class="lad-dh"><h4>${esc(r.name)} · ${esc(r.stat)}, ${esc(r.per)}</h4><div class="lad-ctl" role="group" aria-label="Line">${['pp', 'ud'].map(a => `<button type="button" class="sc-pill" data-app="${a}" aria-pressed="${U.app === a}">${APP[a]} ${r[a].line}</button>`).join('')}</div></div>
          <div class="lad-dec"><small>Grader side at ${APP[U.app]} ${o.line}</small><strong>${o.side} ${o.line}</strong><span class="p"><b>${f1(o.p)}%</b> model estimate · projection ${f1(r.proj)}</span>${grade(o)}</div>
          <div class="lad-win" role="group" aria-label="History window">${[5, 10, 20].map(n => `<button type="button" data-win="${n}" aria-pressed="${U.win === n}">L${n}</button>`).join('')}</div>
          <div class="lad-chart${anim && !RM ? ' reveal' : ''}" style="height:120px" role="img" aria-label="${t.hit} of ${t.n} ${o.side} ${o.line}">${xs.map((v, i) => { const age = xs.length - 1 - i, hit = o.side === 'Under' ? v < o.line : v > o.line; return `<i class="${hit ? 'hit' : ''}${age >= U.win ? ' out' : ''}" style="height:${(v / top * 100).toFixed(1)}%;--k:${i}"></i>`; }).join('')}<span class="lnm" style="bottom:${(o.line / top * 100).toFixed(1)}%"><span>${o.line}</span></span></div>
          <div class="lad-hits"><span>L${U.win}: ${hits(t.hit, t.n)} ${o.side} ${o.line}${t.push ? ` · ${t.push} on the line` : ''}</span><span>${esc(CARD.last20_note || '')}</span></div>
          <details class="lad-fx" open><summary>Factors behind the grade</summary><table><tbody>${(CARD.factors || []).map(f => `<tr><td>${esc(f[0])}</td><td>${esc(f[1])}</td><td class="${f[2] ? 'used' : ''}">${f[2] ? 'Used' : 'Weight 0'}</td></tr>`).join('')}</tbody></table></details>
          <p class="lad-note">Changing the line re-counts the same saved results and shows the estimate saved for that line. The model estimate is the forecast; the counts are context.</p>`;
      }
      box.addEventListener('click', e => {
        const b = e.target.closest('button'); if (!b) return;
        if (b.dataset.app) { U.app = b.dataset.app; draw(true); } else if (b.dataset.win) { U.win = Number(b.dataset.win); draw(false); } else return;
        const n = $(b.dataset.app ? `[data-app="${U.app}"]` : `[data-win="${U.win}"]`, box); if (n) n.focus();
      });
      draw(true);
    },
    /* Build: Auto-build's controls on the saved PrizePicks rows of the Nov 25 board (the hero rows plus the saved 'pool': CS2 rows
       graded B or better, NBA / NFL rows with a letter). As in the member builder: one leg per player and one per match in a slip;
       No repeat props uses each prop once across the batch; with reuse allowed a used leg ranks lower and the same slip is never
       built twice; a slip that cannot be filled is not padded, the batch says why. Then the recheck of a leg saved at the opening line. */
    build(box) {
      const B = {legs: 2, slips: 1, type: 'power', reuse: 'none', side: 'Either', mix: 'any', out: null, rc: 'idle'};
      const MOVED = ROWS.find(r => r.ud && r.ud.from != null && r.ud.from !== r.ud.line);
      const seen = new Set(), POOL = [];
      for (const r of ROWS.concat(DATA.pool || [])) {
        if (!r.pp || !r.pp.g || seen.has(r.id)) continue;
        seen.add(r.id); POOL.push(r);
      }
      const key = s => s.map(r => r.id).sort().join('|');
      function make() {
        const ok = r => (B.side === 'Either' || r.pp.side === B.side.replace(/s only$/, '')) && (B.mix === 'any' || r.sport === 'cs2');
        const elig = POOL.filter(ok), used = new Set(), built = [], keys = new Set();
        let why = '';
        for (let k = 0; k < B.slips; k++) {
          const cand = elig.filter(r => B.reuse === 'allow' || !used.has(r.id))
            .sort((a, b) => (used.has(a.id) - used.has(b.id)) || (b.pp.p - a.pp.p));
          const s = [], players = new Set(), matches = new Set();
          for (const r of cand) {
            if (s.length >= B.legs) break;
            if (players.has(r.name) || matches.has(r.match)) continue;
            players.add(r.name); matches.add(r.match); s.push(r);
          }
          if (s.length < B.legs) {
            const left = new Set(cand.map(r => r.match)).size;
            why = `Slip ${k + 1} could not be filled: ${left} match${left === 1 ? '' : 'es'} still ${left === 1 ? 'has' : 'have'} an unused ${B.side === 'Either' ? '' : B.side.replace(/s only$/, '') + ' '}prop, and a slip takes one leg per match.${B.reuse === 'none' && k > 0 ? ' No repeat props keeps each prop to one slip.' : ''}`;
            break;
          }
          if (keys.has(key(s))) { why = `Slip ${k + 1} would repeat an earlier slip, so it is not built.`; break; }
          keys.add(key(s)); s.forEach(r => used.add(r.id)); built.push(s);
        }
        return {slips: built, why, elig: elig.length, matches: new Set(elig.map(r => r.match)).size};
      }
      const pick = (name, vals, cur, lab) => `<div class="lad-ctl" role="group" aria-label="${lab}">${vals.map(([v, t, dis]) => `<button type="button" class="sc-pill" data-${name}="${v}" aria-pressed="${String(cur) === String(v)}"${dis ? ' disabled' : ''}>${t}</button>`).join('')}</div>`;
      function pay(n) {
        if (B.type === 'flex') return FLEX[n] ? `Flex ${n}-pick <b>${FLEX[n][0]}×</b> all hit, <b>${FLEX[n][1]}×</b> one miss` : '';
        return POWER[n] ? `Power ${n}-pick <b>${POWER[n]}×</b> · break-even <b>${f1(be(n))}%</b> a leg` : '';
      }
      function draw(fresh) {
        const o = B.out;
        box.innerHTML = `<div class="lad-dh"><h4>Auto-build</h4><span class="lad-count" style="margin:0">PrizePicks · ${POOL.length} saved rows · ${esc(DATA.date || '')}</span></div>
          <div class="lad-bgrid">
            <div><p class="lad-lab">Picks per slip</p>${pick('legs', [2, 3, 4, 5, 6].map(n => [n, String(n)]), B.legs, 'Picks per slip')}</div>
            <div><p class="lad-lab">Slips</p>${pick('slips', [1, 2, 4].map(n => [n, String(n)]), B.slips, 'Slips in the batch')}</div>
            <div><p class="lad-lab">Entry</p>${pick('type', [['power', 'Power'], ['flex', 'Flex', B.legs < 3]], B.type, 'Entry type')}</div>
            <div><p class="lad-lab">Prop reuse</p>${pick('reuse', [['none', 'No repeat props'], ['allow', 'Allow across slips']], B.reuse, 'Prop reuse')}</div>
            <div><p class="lad-lab">Side</p>${pick('bside', ['Either', 'Overs only', 'Unders only'].map(x => [x, x === 'Either' ? 'Either side' : x]), B.side, 'Side')}</div>
            <div><p class="lad-lab">Sports</p>${pick('mix', [['any', 'Any mix'], ['cs2', 'CS2 only']], B.mix, 'Sport mix')}</div>
          </div>
          <button type="button" class="lad-btn" data-build style="margin-top:14px">Generate ${B.slips === 1 ? 'a slip' : B.slips + ' slips'}</button>
          ${o ? `<p class="lad-count" role="status">${o.slips.length} of ${B.slips} slip${B.slips === 1 ? '' : 's'} built from ${o.elig} eligible rows in ${o.matches} matches.</p>
            ${o.slips.map((s, k) => `<div class="lad-bslip${fresh && !RM ? ' lad-leg new' : ''}" style="--k:${k}"><div class="lad-bsh"><b>Slip ${k + 1}</b><span>${pay(B.legs)}</span></div>
              ${s.map(r => `<div class="lad-sl"><span><b>${esc(r.name)}</b><small>${esc(r.match)} · ${esc(r.stat)}, ${esc(r.per)}</small></span><span>${r.pp.side} ${r.pp.line} · <b>${f1(r.pp.p)}%</b></span>${grade(r.pp)}</div>`).join('')}</div>`).join('')}
            ${o.why ? `<p class="lad-short">${esc(o.why)}</p>` : ''}` : ''}
          ${MOVED ? `<div class="lad-rc"><h5>Recheck before tracking</h5>
            <p>${esc(MOVED.name)} ${MOVED.ud.side} on Underdog, saved at the opening line.</p>
            <div class="mv${B.rc === 'done' ? ' go' : ''}">${B.rc === 'idle' ? `<b>${MOVED.ud.side} ${MOVED.ud.from}</b> <span>opening line</span>` : `<s>${MOVED.ud.from}</s> <span aria-hidden="true">→</span> <b>${MOVED.ud.line}</b> <span>line moved</span>`}</div>
            ${B.rc === 'idle' ? '<div class="lad-rc-act"><button type="button" class="lad-btn2" data-rc="run">Recheck</button></div>'
              : B.rc === 'done' ? `<p>At ${MOVED.ud.line} the saved estimate is <b>${f1(MOVED.ud.p)}%</b>, ${MOVED.ud.g ? 'grade ' + esc(minus(MOVED.ud.g)) : 'Lean ' + MOVED.ud.side + ' (no letter)'}. Keep the leg at the new line or take it out.</p><div class="lad-rc-act"><button type="button" class="lad-btn2" data-rc="keep">Keep at ${MOVED.ud.line}</button><button type="button" class="lad-btn2" data-rc="drop">Remove leg</button></div>`
              : `<p>${B.rc === 'keep' ? `Kept at ${MOVED.ud.line}. The slip tracks the line you saved.` : 'Removed. The slip keeps its other legs.'}</p><div class="lad-rc-act"><button type="button" class="lad-btn2" data-rc="reset">Show again</button></div>`}</div>` : ''}
          <p class="lad-note">The controls on saved rows, highest saved estimate first. The member Auto-build works on the live board, ranks each leg by how its chance band has done on settled results, and rechecks every leg on the server.</p>`;
      }
      box.addEventListener('click', e => {
        const b = e.target.closest('button'); if (!b || b.disabled) return;
        const d = b.dataset;
        if (d.legs) { B.legs = Number(d.legs); if (B.legs < 3) B.type = 'power'; B.out = null; }
        else if (d.slips) { B.slips = Number(d.slips); B.out = null; }
        else if (d.type) { B.type = d.type; }
        else if (d.reuse) { B.reuse = d.reuse; B.out = null; }
        else if (d.bside) { B.side = d.bside; B.out = null; }
        else if (d.mix) { B.mix = d.mix; B.out = null; }
        else if (b.hasAttribute('data-build')) { B.out = make(); draw(true); const n = $('[data-build]', box); if (n) n.focus(); return; }
        else if (d.rc) { B.rc = d.rc === 'run' ? 'done' : d.rc === 'reset' ? 'idle' : d.rc; draw(); const n = $('[data-rc]', box); if (n) n.focus(); return; }
        else return;
        const k = Object.keys(d)[0], v = d[k];
        draw();
        const n = $(`[data-${k.replace(/[A-Z]/g, c => '-' + c.toLowerCase())}="${v}"]`, box); if (n) n.focus();
      });
      draw();
    },
    /* Compare: (1) both apps' lines for one prop; the better line for the Grader's side is marked (higher for an Under, lower for
       an Over); the estimate shown is the one saved at each line. (2) sportsbook prices saved at the exact same line: the best price
       for the Grader's side is marked only when two or more books price that exact line and differ; otherwise nothing is marked. */
    compare(box) {
      const two = ROWS.filter(r => r.pp && r.ud && r.proj != null), PR = Array.isArray(DATA.prices) ? DATA.prices : [];
      if (!two.length && !PR.length) { box.hidden = true; return; }
      let cur = two.length ? two[0].id : null, pi = 0;
      function lines(anim) {
        if (!cur) return '';
        const r = byId[cur], pp = r.pp, ud = r.ud, side = pp.side;
        const best = pp.line === ud.line ? null : (side === 'Under') === (pp.line > ud.line) ? 'pp' : 'ud';
        const q = (a, o) => `<div class="lad-q${best === a ? ' best' : ''}"><small>${APP[a]}</small><strong>${o.line}</strong><small>${o.side} · ${f1(o.p)}% · ${o.g ? 'Grade ' + esc(minus(o.g)) : 'Lean ' + o.side}${o.from != null ? ` · opened ${o.from}` : ''}</small><span class="tag"${best === a ? '' : ' hidden'}>Better line for ${side}</span></div>`;
        return `<div class="lad-dh"><h4>Same prop, two apps</h4></div>
          <div class="lad-ctl" role="group" aria-label="Player">${two.map(x => `<button type="button" class="sc-pill" data-p="${x.id}" aria-pressed="${x.id === cur}">${esc(x.name)}</button>`).join('')}</div>
          <p class="lad-count">${esc(r.match)} · ${esc(r.stat)}, ${esc(r.per)} · projection ${f1(r.proj)}</p>
          <div class="lad-cq${anim && !RM ? ' lad-leg new' : ''}">${q('pp', pp)}${q('ud', ud)}</div>
          <p class="lad-note">${best ? `For ${side === 'Under' ? 'an Under the higher' : 'an Over the lower'} line is the better one.` : 'Both apps list the same line.'} The projection stays the same; the line changes the estimate and the letter.</p>`;
      }
      function prices(anim) {
        const x = PR[pi];
        if (!x) return '';
        const books = x.quotes.filter(q => q.kind === 'book' && q.dec), top = books.length > 1 ? Math.max(...books.map(q => q.dec)) : null;
        const marked = top != null && books.some(q => q.dec !== top);
        const row = q => { const b = marked && q.dec === top; return `<tr class="${b ? 'best' : ''}${b && anim && !RM ? ' flash' : ''}"><th scope="row">${esc(q.book)}</th><td>${x.line}</td><td>${q.kind === 'book' ? `<b>${esc(q.price)}</b>` : '<span class="lad-pke">Pick’em</span>'}</td><td>${b ? `Best ${x.side} price` : q.kind === 'book' ? '' : 'Payout table, no price'}</td></tr>`; };
        return `<div class="lad-dh lad-dh2"><h4>Sportsbook prices at the exact line</h4></div>
          <div class="lad-ctl" role="group" aria-label="Prop">${PR.map((p, i) => `<button type="button" class="sc-pill" data-pi="${i}" aria-pressed="${i === pi}">${esc(p.name)}</button>`).join('')}</div>
          <p class="lad-count">${esc(x.match)} · ${esc(x.stat)} ${x.line}, ${esc(x.per)} · Grader side ${x.side} · ${f1(x.p)}% · grade ${esc(minus(x.g))}</p>
          <div class="lad-qt"><table><thead><tr><th scope="col">Book</th><th scope="col">Line</th><th scope="col">${x.side}</th><th scope="col"><span class="sr-only">Note</span></th></tr></thead><tbody>${x.quotes.map(row).join('')}</tbody></table></div>
          <p class="lad-note">${marked ? `Only books listing exactly ${x.line} are compared, and the best ${x.side} price is marked.` : books.length === 1 ? `Only ${esc(books[0].book)} priced this exact line, so there is nothing to compare and nothing is marked.` : 'The books agree on this line, so nothing is marked.'} Saved ${esc(DATA.date || '')}; a price gap is not there on every prop.</p>`;
      }
      function draw(which) { box.innerHTML = lines(which === 'l') + prices(which === 'p'); }
      box.addEventListener('click', e => {
        const b = e.target.closest('button'); if (!b) return;
        if (b.dataset.p) { cur = b.dataset.p; draw('l'); }
        else if (b.dataset.pi) { pi = Number(b.dataset.pi); draw('p'); }
        else return;
        const n = $(b.dataset.p ? `[data-p="${cur}"]` : `[data-pi="${pi}"]`, box); if (n) n.focus();
      });
      draw();
    },
    /* Save: a tracked slip's legs (saved line, waiting to settle) and the states a leg can settle to; saved views */
    save(box) {
      const legs = ROWS.filter(r => r.sport !== 'cs2' || r.id === CARD.id).slice(0, 3);
      const V = ['CS2 · PrizePicks · B or better', 'NBA · Unders', 'All sports · Lines differ'];
      let view = 0;
      function draw() {
        box.innerHTML = `<div class="lad-dh"><h4>My picks · tracked slip</h4><span class="lad-count" style="margin:0">Saved lines</span></div>
          <div class="lad-slip">${legs.map(r => `<div class="lad-sl"><span><b>${esc(r.name)}</b><small>${esc(SPORT[r.sport])} · ${esc(r.stat)}, ${esc(r.per)}</small></span><span>${r.pp.side} ${r.pp.line}</span><span class="sc-chip">Tracked</span></div>`).join('')}</div>
          <ul class="lad-states"><li><b>Won / Lost</b>Settled at the line you saved</li><li><b>Pushed</b>Landed on the line; counted apart</li><li><b>Void</b>The app voided the leg</li></ul>
          <p class="lad-h4">Saved views</p>
          <div class="lad-views" role="group" aria-label="Saved views">${V.map((v, i) => `<button type="button" class="sc-pill" data-v="${i}" aria-pressed="${i === view}">${esc(v)}</button>`).join('')}</div>
          <p class="lad-note">Example layout on saved rows; settlement states are the ones My picks uses. Views shown here are examples of what a member saves.</p>`;
      }
      box.addEventListener('click', e => { const b = e.target.closest('[data-v]'); if (b) { view = Number(b.dataset.v); draw(); const n = $(`[data-v="${view}"]`, box); if (n) n.focus(); } });
      draw();
    }
  };

  /* ================================================================== feature jobs: tabs (arrow keys, Home / End) + one demo each */
  safe(() => {
    const tabs = $$('.lad-jtabs [role=tab]');
    if (!tabs.length) return;
    const drawn = {};
    function select(t, focus) {
      tabs.forEach(x => { const on = x === t; x.setAttribute('aria-selected', String(on)); x.tabIndex = on ? 0 : -1; D.getElementById(x.getAttribute('aria-controls')).hidden = !on; });
      if (focus) t.focus();
      const p = D.getElementById(t.getAttribute('aria-controls')), box = $('.lad-jdemo', p), k = box && box.dataset.demo;
      if (k && !drawn[k] && DEMOS[k]) { drawn[k] = true; safe(() => DEMOS[k](box)); }
    }
    tabs.forEach((t, i) => {
      t.addEventListener('click', () => select(t, false));
      t.addEventListener('keydown', e => {
        const j = e.key === 'ArrowRight' ? (i + 1) % tabs.length : e.key === 'ArrowLeft' ? (i - 1 + tabs.length) % tabs.length : e.key === 'Home' ? 0 : e.key === 'End' ? tabs.length - 1 : -1;
        if (j >= 0) { e.preventDefault(); select(tabs[j], true); }
      });
    });
    select(tabs[0], false);
  });
})();
