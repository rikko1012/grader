/* Prop Grader ad-visitor landing (SCOUT_LANDING_AD). Inlined by landing_v3.py. Every number drawn here comes from the dated saved
   example inlined as #lad-data (web/v3/landing-demo.json: the member board of 2026-11-25 18:32 UTC, finished games) and the
   payout tables landing_v3 adds from payout_reference.py. Nothing is read from the network, nothing is stored in the browser,
   no probability is animated from one value to another: a changed line shows the value saved for that line, or none.

   Hero demo: Pick a sport -> Find the prop -> Open the card -> Read the case -> Add to slip. It plays once more after the first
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
  const ROWS = DATA.rows, CARD = DATA.card || {}, byId = Object.fromEntries(ROWS.map(r => [r.id, r]));
  const APP = {pp: 'PrizePicks', ud: 'Underdog'}, SPORT = {all: 'All', cs2: 'CS2', nba: 'NBA', nfl: 'NFL'};
  const POWER = DATA.power || {}, FLEX = DATA.flex || {};
  const minus = g => String(g).replace('-', '−');
  const grade = o => o.g ? `<span class="sc-grade sc-grade--sm">${esc(minus(o.g))}</span>`
    : `<span class="sc-grade sc-grade--sm sc-grade--lean">Lean ${esc(o.side)}</span>`;
  const av = n => `<span class="sc-avatar" aria-hidden="true"><span class="sc-avatar__face">${esc(String(n)[0].toUpperCase())}</span></span>`;
  const hitsCls = (k, n) => k / n >= 0.6 ? ' is-pos' : k / n <= 0.4 ? ' is-neg' : '';
  const hits = (k, n) => `<span class="sc-hits${hitsCls(k, n)}"><b>${k}</b><em>/${n}</em></span>`;
  const PLUS = '<svg viewBox="0 0 16 16" aria-hidden="true"><path class="p" d="M8 3v10M3 8h10"/><path class="c" d="M3.5 8.5l3 3 6-7"/></svg>';
  const offer = (r, app) => r[app] || r.pp;                     // NBA / NFL rows: PrizePicks only in the saved example
  const appOf = (r, app) => r[app] ? app : 'pp';
  /* L-window hits for the card that has its game-by-game series: values strictly beyond the line on the Grader's side; a value on
     the line is a push and is counted apart, never as a hit or a miss */
  const tally = (line, side, n) => {
    const xs = (CARD.last20 || []).slice(0, n);
    return {hit: xs.filter(v => side === 'Under' ? v < line : v > line).length, push: xs.filter(v => v === line).length, n: xs.length};
  };
  const be = n => POWER[n] ? 100 * Math.pow(1 / POWER[n], 1 / n) : null;   // break-even per leg for a PrizePicks Power entry

  /* ================================================================== hero demo */
  safe(() => {
    const demo = $('#demo'), stage = $('.lad-stage', demo);
    if (!demo || !stage) return;
    const S = {sport: 'all', app: 'pp', sel: null, view: 'board', win: 10, slip: [], step: -1, reveal: false};
    const steps = $$('[data-step]', demo), pauseBtn = $('[data-act="pause"]', demo), stepsBox = $('.lad-steps', demo);
    const STEP_NAMES = steps.map(b => b.textContent);
    const narrow = () => matchMedia('(max-width: 759px)').matches;

    $('.lad-sports', demo).innerHTML = Object.keys(SPORT).map(k => `<button type="button" class="sc-pill" data-sport="${k}" aria-pressed="false">${SPORT[k]}</button>`).join('');
    $('.lad-apps', demo).innerHTML = ['pp', 'ud'].map(a => `<button type="button" class="sc-pill" data-app="${a}" aria-pressed="false">${APP[a]}</button>`).join('');

    function rows() {
      const list = ROWS.filter(r => S.sport === 'all' || r.sport === S.sport);
      $('.lad-rows', demo).innerHTML = list.length ? list.map(r => {
        const a = appOf(r, S.app), o = offer(r, S.app), on = S.slip.some(l => l.id === r.id);
        return `<li class="lad-row${r.id === S.sel ? ' on' : ''}" data-id="${r.id}">
          <button type="button" class="lad-pick" data-act="open" aria-pressed="${r.id === S.sel}" aria-label="Open ${esc(r.name)}, ${esc(r.stat)} ${esc(r.per)}">${av(r.name)}<span class="lad-who"><b>${esc(r.name)}</b><small>${esc([SPORT[r.sport], r.role, r.match].filter(Boolean).join(' · '))}</small></span></button>
          <span class="lad-mk">${esc(r.stat)}<small>${esc(r.per)}${a !== S.app ? ' · ' + APP[a] : ''}</small></span>
          <span class="lad-ln">${o.line}</span>
          <span class="lad-sd"><span class="lad-side ${o.side === 'Over' ? 'ov' : 'un'}">${o.side}<span class="ln2"> ${o.line}</span></span><b>${f1(o.p)}%</b></span>
          <span class="lad-gr">${grade(o)}</span>
          <button type="button" class="lad-add" data-act="add" aria-pressed="${on}" aria-label="${on ? 'Remove' : 'Add'} ${esc(r.name)} ${o.side} ${o.line} ${on ? 'from' : 'to'} slip">${PLUS}</button></li>`;
      }).join('') : '<li class="lad-empty">No saved rows for this sport.</li>';
      $$('[data-sport]', demo).forEach(b => b.setAttribute('aria-pressed', String(b.dataset.sport === S.sport)));
      $$('[data-app]', demo).forEach(b => b.setAttribute('aria-pressed', String(b.dataset.app === S.app)));
    }

    function chart(r, o) {
      if (r.id !== CARD.id || !Array.isArray(CARD.last20) || o.side == null) return '';
      const xs = CARD.last20.slice().reverse();                // oldest left, newest right
      const top = Math.max(...xs, o.line) * 1.08, t = tally(o.line, o.side, S.win);
      const bars = xs.map((v, i) => {
        const age = xs.length - 1 - i;                         // 0 = newest
        const hit = o.side === 'Under' ? v < o.line : v > o.line;
        return `<i class="${hit ? 'hit' : ''}${age >= S.win ? ' out' : ''}" style="height:${(v / top * 100).toFixed(1)}%;--k:${i}" title="${v}"></i>`;
      }).join('');
      return `<p class="lad-h4">Recent results at this line</p>
        <div class="lad-win" role="group" aria-label="History window">${[5, 10, 20].map(n => `<button type="button" data-win="${n}" aria-pressed="${S.win === n}">L${n}</button>`).join('')}</div>
        <div class="lad-chart${S.reveal && !RM ? ' reveal' : ''}" role="img" aria-label="Last ${S.win} ${esc(r.per)} kill totals: ${t.hit} of ${t.n} ${o.side} ${o.line}">${bars}<span class="lnm" style="bottom:${(o.line / top * 100).toFixed(1)}%"><span>${o.line}</span></span></div>
        <div class="lad-hits"><span>L${S.win}: ${hits(t.hit, t.n)} ${o.side} ${o.line}${t.push ? ` · ${t.push} on the line` : ''}</span><span>${['L5', 'L10', 'L20'].map((k, i) => { const x = tally(o.line, o.side, [5, 10, 20][i]); return `${k} ${x.hit}/${x.n}`; }).join(' · ')}</span></div>
        <p class="lad-note">${esc(CARD.last20_note || '')}. Recent results are context; the model estimate is the forecast.</p>`;
    }

    function card() {
      const box = $('.lad-card', demo), r = byId[S.sel];
      if (!r) {
        box.innerHTML = `<div class="lad-chd">${av('?')}<div><h3>Player card</h3><p>Open a player from the board.</p></div></div>
          <p class="lad-note">The card shows the projection, the Grader’s side, the model estimate and grade at the exact line, and the results behind them.</p>`;
        return;
      }
      const a = appOf(r, S.app), o = offer(r, S.app), oa = a === 'pp' ? 'ud' : 'pp', other = r[oa];
      const on = S.slip.some(l => l.id === r.id);
      let scale = '';
      if (r.proj != null) {
        const gap = r.proj - o.line, lo = Math.min(r.proj, o.line) - 4, hi = Math.max(r.proj, o.line) + 4, at = v => ((v - lo) / (hi - lo) * 100).toFixed(1);
        scale = `<div class="lad-scale"><div class="lad-scale-l"><span>Projection <b>${f1(r.proj)}</b></span><span>Line <b>${o.line}</b></span></div>
          <div class="lad-track" aria-hidden="true"><i class="ln" style="left:${at(o.line)}%"></i><i class="pj" style="left:${at(r.proj)}%"></i></div>
          <span>Projection ${f1(Math.abs(gap))} ${gap >= 0 ? 'above' : 'below'} the line</span></div>`;
      }
      const hist = chart(r, o) || (o.hit != null ? `<p class="lad-h4">Recent results at this line</p><div class="lad-hits"><span>L10: ${hits(o.hit, 10)} ${o.side} ${o.line}</span></div><span class="sc-meter" aria-hidden="true"><i style="width:${o.hit * 10}%"></i></span>` : '');
      const fx = r.id === CARD.id && Array.isArray(CARD.factors) ? `<details class="lad-fx"><summary>Factors: ${CARD.factors.filter(f => f[2]).length} in this grade, ${CARD.factors.filter(f => !f[2]).length} context</summary><table><tbody>${CARD.factors.map(f => `<tr><td>${esc(f[0])}</td><td>${esc(f[1])}</td><td class="${f[2] ? 'used' : ''}">${f[2] ? 'Used' : 'Weight 0'}</td></tr>`).join('')}</tbody></table></details>` : '';
      const oth = other ? `<div class="lad-oth">${APP[oa]} line <b>${other.line}</b>${other.from != null ? ` (opened ${other.from})` : ''} · ${other.side} <b>${f1(other.p)}%</b> · ${other.g ? 'Grade ' + esc(minus(other.g)) : 'Lean ' + other.side}</div>` : '';
      box.innerHTML = `<button type="button" class="lad-back" data-act="back">‹ Board</button>
        <div class="lad-chd">${av(r.name)}<div><h3>${esc(r.name)}</h3><p>${esc([r.role, r.team].filter(Boolean).join(' · ') || SPORT[r.sport])}</p></div></div>
        <p class="lad-cmatch">${esc(r.match)} · ${esc(r.stat)}, ${esc(r.per)} · ${APP[a]} ${o.line}</p>
        <div class="lad-dec"><small>Grader side</small><strong>${o.side} ${o.line}</strong><span class="p"><b>${f1(o.p)}%</b> model estimate</span>${grade(o)}</div>
        ${scale}${hist}${oth}${fx}
        <button type="button" class="lad-cadd" data-act="add-card" aria-pressed="${on}">${on ? 'In your slip' : `Add ${o.side} ${o.line} to slip`}</button>`;
    }

    function tray(fresh) {
      const t = $('.lad-tray', demo), n = S.slip.length;
      if (!n) { t.innerHTML = '<span class="t">Slip · empty. Press + on a row or Add on the card.</span>'; return; }
      const apps = new Set(S.slip.map(l => l.app));
      let pay;
      const matches = new Set(S.slip.map(l => byId[l.id].match));
      if (apps.size > 1) pay = '<span class="lad-pay">Two apps<b>One entry per app</b></span>';
      else if ([...apps][0] === 'pp' && matches.size < n) pay = '<span class="lad-pay">Two legs from one match<b>PrizePicks sets its own same-match limits</b></span>';
      else if (n === 1) pay = '<span class="lad-pay">Add one more<b>2+ picks</b></span>';
      else if ([...apps][0] === 'pp' && POWER[n]) pay = `<span class="lad-pay">PrizePicks Power · ${n} picks · break-even ${f1(be(n))}% a leg<b>${POWER[n]}× if every leg hits</b></span>`;
      else pay = `<span class="lad-pay">${APP[[...apps][0]]} · ${n} picks<b>Priced in Slip Studio</b></span>`;
      t.innerHTML = `<span class="t">Slip · ${n}</span><ul class="lad-legs">${S.slip.map(l => { const r = byId[l.id], o = offer(r, l.app); return `<li class="lad-leg${l.id === fresh && !RM ? ' new' : ''}"><b>${esc(r.name)}</b><span>${o.side} ${o.line}</span><button type="button" data-act="drop" data-id="${r.id}" aria-label="Remove ${esc(r.name)} from slip">×</button></li>`; }).join('')}</ul>${pay}`;
    }

    function paint(opt) {
      opt = opt || {};
      rows();
      if (opt.card !== false) card();
      tray(opt.fresh);
      stage.dataset.view = S.view;
      steps.forEach((b, i) => { b.classList.toggle('done', i < S.step); if (i === S.step) b.setAttribute('aria-current', 'step'); else b.removeAttribute('aria-current'); });
      stepsBox.dataset.now = S.step >= 0 ? `Step ${S.step + 1} of 5 · ${STEP_NAMES[S.step]}` : 'Saved example';
    }

    function openCard(id, animate) {
      S.sel = id; S.view = 'card';
      paint();
      const box = $('.lad-card', demo);
      if (animate && !RM) { box.classList.remove('enter'); void box.offsetWidth; box.classList.add('enter'); }
    }
    function toggle(id) {
      const r = byId[id], a = appOf(r, S.app), i = S.slip.findIndex(l => l.id === id);
      if (i >= 0) { S.slip.splice(i, 1); paint(); } else { S.slip.push({id, app: a}); paint({fresh: id}); }
    }

    /* the tour: each step's whole state, so a jump to any step is exact */
    const TARGET = CARD.id && byId[CARD.id] ? CARD.id : ROWS[0].id, TSPORT = byId[TARGET].sport, TAPP = CARD.app || 'pp';
    function setStep(k, animate) {
      S.step = k; S.app = TAPP; S.win = 10; S.reveal = false;
      S.sport = k >= 0 ? TSPORT : 'all';
      S.sel = k >= 2 ? TARGET : null;
      S.view = k >= 2 ? 'card' : 'board';
      S.slip = k >= 4 ? [{id: TARGET, app: TAPP}] : [];
      if (k === 3) S.reveal = true;
      paint({fresh: k === 4 ? TARGET : null});
      const row = $(`.lad-row[data-id="${TARGET}"]`, demo);
      if (k === 1 && row) row.classList.add('hl');
      if (k === 0 && animate && !RM) { const b = $(`[data-sport="${TSPORT}"]`, demo); if (b) { b.classList.remove('lad-pill-hint'); void b.offsetWidth; b.classList.add('lad-pill-hint'); } }
      if (k === 2 && animate && !RM) { const box = $('.lad-card', demo); box.classList.remove('enter'); void box.offsetWidth; box.classList.add('enter'); }
    }

    const T = {timer: null, playing: false, owner: false, visible: false, passes: 0, held: false};
    const STEP_MS = 2600, HOLD_MS = 4200, MAX_PASSES = 2;
    function canRun() { return T.playing && T.visible && !D.hidden; }
    function schedule() {
      clearTimeout(T.timer); T.timer = null;
      if (!canRun()) return;
      const last = S.step >= 4;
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
      $('span', pauseBtn).textContent = T.playing ? 'Pause tour' : (T.owner ? 'Play tour' : 'Play tour');
    }
    function play() { T.playing = true; T.owner = false; if (S.step >= 4 || S.step < 0) { T.passes = 0; setStep(0, true); } setPauseUi(); schedule(); }
    function stop(byVisitor) { T.playing = false; if (byVisitor) T.owner = true; clearTimeout(T.timer); T.timer = null; setPauseUi(); }

    pauseBtn.addEventListener('click', () => { if (T.playing) stop(true); else play(); });
    steps.forEach(b => b.addEventListener('click', () => { stop(true); setStep(Number(b.dataset.step), true); }));

    stage.addEventListener('click', e => {
      const b = e.target.closest('button');
      if (!b || !stage.contains(b)) return;
      stop(true);
      const li = b.closest('.lad-row');
      if (b.dataset.sport) { S.sport = b.dataset.sport; paint({card: false}); }
      else if (b.dataset.app) { S.app = b.dataset.app; paint(); }
      else if (b.dataset.act === 'open' && li) openCard(li.dataset.id, true);
      else if (b.dataset.act === 'add' && li) toggle(li.dataset.id);
      else if (b.dataset.act === 'add-card' && S.sel) toggle(S.sel);
      else if (b.dataset.act === 'drop') toggle(b.dataset.id);
      else if (b.dataset.act === 'back') { S.view = 'board'; paint({card: false}); const r = $(`.lad-row[data-id="${S.sel}"] .lad-pick`, demo); if (r) r.focus(); }
      else if (b.dataset.win) { S.win = Number(b.dataset.win); S.reveal = false; card(); const w = $(`[data-win="${S.win}"]`, demo); if (w) w.focus(); }
    });
    stage.addEventListener('keydown', e => { if (e.key !== 'Tab' && e.key !== 'Shift') stop(true); });

    $$('[data-try]').forEach(a => a.addEventListener('click', e => {
      e.preventDefault();
      stop(true);
      if (S.step < 0) setStep(0, false);
      demo.scrollIntoView({behavior: RM ? 'auto' : 'smooth', block: 'start'});
      const first = $(`[data-sport="${TSPORT}"]`, demo) || $('[data-step="0"]', demo);
      setTimeout(() => first && first.focus({preventScroll: true}), RM ? 0 : 450);
    }));

    if ('IntersectionObserver' in window) {
      new IntersectionObserver(es => es.forEach(en => { T.visible = en.isIntersecting; if (T.visible) schedule(); else { clearTimeout(T.timer); T.timer = null; } }),
        {threshold: 0.3}).observe(demo);
    } else T.visible = true;
    D.addEventListener('visibilitychange', () => { if (D.hidden) { clearTimeout(T.timer); T.timer = null; } else schedule(); });

    if (RM) { setStep(4, false); S.reveal = false; card(); T.playing = false; setPauseUi(); }
    else { setStep(0, false); T.playing = true; setPauseUi(); schedule(); }
    window.__ladDemo = {state: S, tour: T, setStep};      // tests read the demo's state; nothing else uses it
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
      box.addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return; if (b.dataset.app) { U.app = b.dataset.app; draw(true); } else if (b.dataset.win) { U.win = Number(b.dataset.win); draw(false); } });
      draw(true);
    },
    /* Build: the Auto-build controls on the saved rows (highest saved estimate first, no repeat player, one per match), then the
       recheck of a leg saved at the opening line */
    build(box) {
      const B = {legs: 2, side: 'Either', built: null, rc: 'idle'};
      const MOVED = ROWS.find(r => r.ud && r.ud.from != null && r.ud.from !== r.ud.line);
      function make() {
        const pool = ROWS.filter(r => r.pp && (B.side === 'Either' || r.pp.side === B.side.replace(/s only$/, ''))).sort((a, b) => b.pp.p - a.pp.p);
        const out = [], matches = new Set();
        for (const r of pool) { if (out.length >= B.legs) break; if (matches.has(r.match)) continue; matches.add(r.match); out.push(r); }
        return out;
      }
      function draw(fresh) {
        const s = B.built, ok = s && s.length === B.legs;
        box.innerHTML = `<div class="lad-dh"><h4>Auto-build</h4><span class="lad-count" style="margin:0">PrizePicks · saved rows</span></div>
          <div class="lad-ctl" role="group" aria-label="Picks per slip">${[2, 3, 4].map(n => `<button type="button" class="sc-pill" data-legs="${n}" aria-pressed="${B.legs === n}">${n} picks</button>`).join('')}</div>
          <div class="lad-ctl" role="group" aria-label="Side" style="margin-top:6px">${['Either', 'Overs only', 'Unders only'].map(x => `<button type="button" class="sc-pill" data-bside="${x}" aria-pressed="${B.side === x}">${x === 'Either' ? 'Either side' : x}</button>`).join('')}</div>
          <button type="button" class="lad-btn" data-build style="margin-top:12px">Build a slip</button>
          ${s ? `<div class="lad-slip">${s.map(r => `<div class="lad-sl${fresh && !RM ? ' lad-leg new' : ''}"><span><b>${esc(r.name)}</b><small>${esc(r.match)} · ${esc(r.stat)}, ${esc(r.per)}</small></span><span>${r.pp.side} ${r.pp.line} · <b>${f1(r.pp.p)}%</b></span>${grade(r.pp)}</div>`).join('')}</div>
            <div class="lad-sum">${ok ? `<span>Power ${B.legs}-pick <b>${POWER[B.legs]}×</b>${FLEX[B.legs] ? ` · Flex <b>${FLEX[B.legs][0]}×</b> all hit, <b>${FLEX[B.legs][1]}×</b> one miss` : ''}</span><span>Break-even <b>${f1(be(B.legs))}%</b> a leg (Power)</span>` : `<span>Only ${s.length} of ${B.legs} legs: the saved ${B.side === 'Either' ? '' : B.side.toLowerCase().replace(' only', '') + ' '}rows cover ${s.length} match${s.length === 1 ? '' : 'es'}, and a slip takes one leg per match.</span>`}</div>` : ''}
          ${MOVED ? `<div class="lad-rc"><h5>Recheck before tracking</h5>
            <p>${esc(MOVED.name)} ${MOVED.ud.side} on Underdog, saved at the opening line.</p>
            <div class="mv${B.rc === 'done' ? ' go' : ''}">${B.rc === 'idle' ? `<b>${MOVED.ud.side} ${MOVED.ud.from}</b> <span>opening line</span>` : `<s>${MOVED.ud.from}</s> <span aria-hidden="true">→</span> <b>${MOVED.ud.line}</b> <span>line moved</span>`}</div>
            ${B.rc === 'idle' ? '<div class="lad-rc-act"><button type="button" class="lad-btn2" data-rc="run">Recheck</button></div>'
              : B.rc === 'done' ? `<p>At ${MOVED.ud.line} the saved estimate is <b>${f1(MOVED.ud.p)}%</b>, ${MOVED.ud.g ? 'grade ' + esc(minus(MOVED.ud.g)) : 'Lean ' + MOVED.ud.side + ' (no letter)'}. Keep the leg at the new line or take it out.</p><div class="lad-rc-act"><button type="button" class="lad-btn2" data-rc="keep">Keep at ${MOVED.ud.line}</button><button type="button" class="lad-btn2" data-rc="drop">Remove leg</button></div>`
              : `<p>${B.rc === 'keep' ? `Kept at ${MOVED.ud.line}. The slip tracks the line you saved.` : 'Removed. The slip keeps its other legs.'}</p><div class="lad-rc-act"><button type="button" class="lad-btn2" data-rc="reset">Show again</button></div>`}</div>` : ''}
          <p class="lad-note">This shows the controls on saved rows. The member Auto-build ranks the live board and rechecks every leg on the server.</p>`;
      }
      box.addEventListener('click', e => {
        const b = e.target.closest('button'); if (!b) return;
        if (b.dataset.legs) { B.legs = Number(b.dataset.legs); B.built = null; draw(); }
        else if (b.dataset.bside) { B.side = b.dataset.bside; B.built = null; draw(); }
        else if (b.hasAttribute('data-build')) { B.built = make(); draw(true); }
        else if (b.dataset.rc) { B.rc = b.dataset.rc === 'run' ? 'done' : b.dataset.rc === 'reset' ? 'idle' : b.dataset.rc; draw(); const n = $('[data-rc]', box); if (n) n.focus(); }
      });
      draw();
    },
    /* Compare: both apps' lines for one prop; the better line for the Grader's side is marked (higher for an Under, lower for an
       Over); the estimate shown is the one saved at each line */
    compare(box) {
      const two = ROWS.filter(r => r.pp && r.ud);
      if (!two.length) { box.hidden = true; return; }
      let cur = two[0].id;
      function draw(anim) {
        const r = byId[cur], pp = r.pp, ud = r.ud, side = pp.side;
        const best = pp.line === ud.line ? null : (side === 'Under') === (pp.line > ud.line) ? 'pp' : 'ud';
        const q = (a, o) => `<div class="lad-q${best === a ? ' best' : ''}"><small>${APP[a]}</small><strong>${o.line}</strong><small>${o.side} · ${f1(o.p)}% · ${o.g ? 'Grade ' + esc(minus(o.g)) : 'Lean ' + o.side}${o.from != null ? ` · opened ${o.from}` : ''}</small><span class="tag"${best === a ? '' : ' hidden'}>Better line for ${side}</span></div>`;
        box.innerHTML = `<div class="lad-dh"><h4>Same prop, two apps</h4></div>
          <div class="lad-ctl" role="group" aria-label="Player">${two.map(x => `<button type="button" class="sc-pill" data-p="${x.id}" aria-pressed="${x.id === cur}">${esc(x.name)}</button>`).join('')}</div>
          <p class="lad-count">${esc(r.match)} · ${esc(r.stat)}, ${esc(r.per)} · projection ${f1(r.proj)}</p>
          <div class="lad-cq${anim && !RM ? ' lad-leg new' : ''}">${q('pp', pp)}${q('ud', ud)}</div>
          <p class="lad-note">${best ? `For ${side === 'Under' ? 'an Under the higher' : 'an Over the lower'} line is the better one.` : 'Both apps list the same line.'} The projection stays the same; the line changes the estimate and the letter.</p>`;
      }
      box.addEventListener('click', e => { const b = e.target.closest('[data-p]'); if (b) { cur = b.dataset.p; draw(true); } });
      draw(false);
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
