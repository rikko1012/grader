(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const data = JSON.parse($('pg-tour-data').textContent);
  const root = $('tour'), topbar = $('topbar'), stage = $('stage'), dock = $('dock');
  const loginUrl = '/auth/login?next=%2F%23%2Fboard';
  const esc = v => String(v ?? '').replace(/[<>&'"]/g, c => ({'<':'&lt;','>':'&gt;','&':'&amp;',"'":'&#39;','"':'&quot;'})[c]);

  const SPORT_LABELS = {
    nba:'NBA', nfl:'NFL', mlb:'MLB', nhl:'NHL', wnba:'WNBA', cbb:'CBB', cfb:'CFB',
    soccer:'Soccer', tennis:'Tennis', cs2:'CS2', lol:'LoL', dota:'Dota 2', valorant:'Valorant', cod:'CoD'
  };
  const PAINS = [
    {id:'oneleg', ico:'🎯', text:'One weak leg keeps killing my slip', fixTitle:'Spot weak legs before you lock', fixBody:'Every prop gets an independent A+ to C model grade and projection, so coin-flip legs stand out immediately.'},
    {id:'l5only', ico:'📊', text:'I only check L5 on my pick’em app', fixTitle:'Five history windows on every card', fixBody:'See L5, L10, L20, H2H and Season results side by side instead of guessing off five games.'},
    {id:'lines', ico:'⚡', text:'I take whatever line my app shows first', fixTitle:'Compare lines across apps & books', fixBody:'See half-point gaps across PrizePicks, Underdog, Sleeper, Dabble, FanDuel, DraftKings and exchanges in one view.'},
    {id:'tailing', ico:'🔍', text:'I tail picks without seeing the model numbers', fixTitle:'Projection, edge and reasons on every row', fixBody:'Open any player card to inspect the game log, matchup context and why the model leans Over or Under.'},
    {id:'slow', ico:'⏱️', text:'Research across sports takes way too long', fixTitle:'One graded board for every sport', fixBody:'Filter by sport, app, grade or line movement in seconds — built for phone and desktop.'}
  ];

  // State
  let step = 0; // 0:welcome, 1:pains, 2:fixes, 3:personalize, 4:preview, 5:plans
  let selectedPains = [];
  let selectedSports = [];
  let selectedApps = [];
  let homeApp = 'underdog';
  let expandedCard = null;
  let chosenPlan = (data.plans.find(p => p.key === 'weekly') || data.plans[0] || {}).key || 'weekly';

  function badge(id, label) {
    const letters = (label || id || '').slice(0, 2).toUpperCase();
    return '<span class="book-badge" aria-hidden="true">' + esc(letters) +
      '<img src="/book-logos/v1/' + esc(id) + '" alt="" width="28" height="28" onerror="this.remove()"></span>';
  }

  function avatar(c) {
    const init = (c.name || '?').trim().split(/\s+/).map(s => s[0]).join('').slice(0, 2).toUpperCase();
    const img = c.portrait ? '<img src="/iphone/' + esc(c.portrait) + '" alt="" width="46" height="46" onerror="this.remove()">' : '';
    return '<span class="avatar" aria-hidden="true">' + esc(init) + img + '</span>';
  }

  function probRing(p, grade) {
    const pct = Math.max(0, Math.min(100, Number(p) || 50));
    const r = 22, circ = 2 * Math.PI * r, dash = (pct / 100) * circ;
    return '<div class="ring-wrap" aria-label="' + pct.toFixed(1) + '% model estimate, grade ' + esc(grade) + '">' +
      '<svg width="54" height="54" viewBox="0 0 54 54"><circle cx="27" cy="27" r="' + r + '" fill="none" stroke="rgba(132,184,255,.16)" stroke-width="4.5"/>' +
      '<circle cx="27" cy="27" r="' + r + '" fill="none" stroke="#3de0a9" stroke-width="4.5" stroke-linecap="round" stroke-dasharray="' + dash.toFixed(1) + ' ' + circ.toFixed(1) + '"/></svg>' +
      '<div class="ring-val"><b>' + pct.toFixed(0) + '%</b><small>' + esc(grade) + '</small></div></div>';
  }

  function gameStats(c, line, side, n) {
    const games = (c.games || []).slice(-n);
    let hits = 0, ties = 0;
    for (const [, v] of games) {
      if (v === line) ties++;
      else if ((side === 'under' && v < line) || (side !== 'under' && v > line)) hits++;
    }
    return {games, n: games.length, hits, ties};
  }

  function histStrip(c, q) {
    const slots = [];
    if (c.games && c.games.length) {
      for (const n of [5, 10, 20]) {
        const s = gameStats(c, q.line, q.side, n);
        if (s.n) slots.push(['L' + n, s.hits, s.n]);
      }
    }
    for (const [k, lbl] of [['h2h', 'H2H'], ['szn', 'SZN']]) {
      const h = c.hist && c.hist[k];
      if (h && h.n && Number.isInteger(h[q.side])) slots.push([lbl, h[q.side], h.n]);
      else slots.push([lbl, null, 0]);
    }
    const five = slots.slice(0, 5);
    return '<div class="hist-strip">' + five.map(([lbl, h, n]) => {
      if (!n) return '<div class="hist-cell"><small>' + lbl + '</small><b>—</b></div>';
      const pct = h / n;
      const cls = pct >= 0.6 ? ' hi' : pct < 0.4 ? ' lo' : '';
      return '<div class="hist-cell' + cls + '"><small>' + lbl + '</small><b>' + h + '/' + n + '</b></div>';
    }).join('') + '</div>';
  }

  function miniChart(c, q, n = 10) {
    const s = gameStats(c, q.line, q.side, n);
    if (!s.games.length) return '';
    const max = Math.max(q.line, ...s.games.map(g => g[1])) * 1.22;
    const cut = Math.min(92, Math.max(8, (q.line / max) * 100));
    const sideWord = q.side === 'under' ? 'Under' : 'Over';
    return '<div class="mini-chart"><div class="chart-head"><span>Last ' + s.n + ' games · ' + sideWord + ' ' + q.line.toFixed(1) + '</span><b>' + s.hits + '/' + s.n + ' cleared</b></div>' +
      '<div class="bars-box"><div class="line-cut" style="--cut:' + cut.toFixed(1) + '%"><span>' + q.line.toFixed(1) + '</span></div>' +
      s.games.map(([, v]) => {
        const cls = v === q.line ? 'tie' : ((q.side === 'under' && v < q.line) || (q.side !== 'under' && v > q.line)) ? 'hit' : 'miss';
        const h = Math.max(6, (v / max) * 100);
        return '<div class="bar-col"><span class="bar-fill ' + cls + '" style="--h:' + h.toFixed(1) + '%"><i>' + v + '</i></span></div>';
      }).join('') + '</div></div>';
  }

  function checkoutUrl(raw) {
    if (!raw) return loginUrl;
    const qs = window.location.search;
    if (!qs || qs.length < 2) return raw;
    return raw + (raw.includes('?') ? '&' : '?') + qs.slice(1);
  }

  function renderHeader() {
    if (step === 0) {
      topbar.innerHTML = '<div class="brand-lockup"><img src="/icon-192.png" alt="" width="30" height="30"><span>Prop Grader</span></div>' +
        '<a class="signin-pill" href="' + loginUrl + '">Sign in</a>';
      return;
    }
    const pct = Math.round((step / 5) * 100);
    const r = 6, c = 2 * Math.PI * r, d = (pct / 100) * c;
    topbar.innerHTML = '<button type="button" class="back-btn" data-act="back" aria-label="Back">←</button>' +
      '<a class="signin-pill" href="' + loginUrl + '">Already subscribed?</a>' +
      '<div class="step-pill" aria-label="Step ' + step + ' of 5">' +
        '<svg class="step-ring" viewBox="0 0 16 16"><circle cx="8" cy="8" r="' + r + '" fill="none" stroke="rgba(132,184,255,.25)" stroke-width="2.2"/>' +
        '<circle cx="8" cy="8" r="' + r + '" fill="none" stroke="#76d4ff" stroke-width="2.2" stroke-dasharray="' + d.toFixed(1) + ' ' + c.toFixed(1) + '"/></svg>' +
        step + '/5</div>';
  }

  function renderStep0() {
    const c = data.examples.nfl || data.examples.nba;
    const lines = (c && c.lines || []).filter(l => l.side && Number.isFinite(l.p));
    const q = lines.find(l => l.app === homeApp) || lines[0];
    const [score, count] = data.store || [];
    const chips = data.apps.slice(0, 12).map(([id, name]) => '<span class="marquee-chip">' + badge(id, name) + esc(name) + '</span>').join('');

    stage.innerHTML = '<div class="fade-in">' +
      '<div class="center"><div class="eyebrow">Real model grades · ' + data.sports.length + ' sports</div>' +
      '<h1 class="hero-h1">SEE WHICH LINES <em>actually clear</em> BEFORE YOU LOCK</h1>' +
      (score ? '<div class="proof-pill"><b>★ ' + esc(score) + '</b> · ' + esc(count) + ' reviews on Whop · 1Time Esports</div>' : '') +
      '</div>' +
      (c && q ? '<article class="prop-card tilted">' +
        '<div class="card-top">' + avatar(c) +
        '<div class="card-who"><strong>' + esc(c.name) + ' (' + esc(c.role) + ')</strong><span>' + esc(c.team) + ' vs ' + esc(c.opp) + ' · ' + esc(c.stat) + '</span></div>' +
        probRing(q.p, q.g) + '</div>' +
        (lines.length >= 2 ? '<div class="book-row" role="group" aria-label="Compare lines">' + lines.slice(0, 2).map(l =>
          '<button type="button" class="book-btn" data-act="home-app" data-id="' + esc(l.app) + '" aria-pressed="' + (l.app === q.app) + '">' +
          badge(l.app, l.label) + '<span>' + esc(l.label) + '</span><b>' + l.line.toFixed(1) + '</b></button>'
        ).join('') + '</div>' : '') +
        miniChart(c, q, 10) +
        histStrip(c, q) +
      '</article>' : '') +
      '<div class="marquee" aria-hidden="true"><div class="marquee-track">' + chips + chips + '</div></div>' +
    '</div>';

    dock.innerHTML = '<button type="button" class="cta" data-act="next">Get started →</button>' +
      '<div class="dock-sub"><span>Already have Prop Grader?</span><a href="' + loginUrl + '">Sign in</a></div>';
  }

  function renderStep1() {
    const any = selectedPains.length > 0;
    stage.innerHTML = '<div class="fade-in">' +
      '<div class="eyebrow">Quick check</div>' +
      '<h1>What’s been <em>costing</em> your slips?</h1>' +
      '<p class="sub">Choose all that apply so we tailor your preview.</p>' +
      '<div class="opt-list">' + PAINS.map(p => {
        const on = selectedPains.includes(p.id);
        return '<button type="button" class="opt-row" data-act="pain" data-id="' + p.id + '" aria-pressed="' + on + '">' +
          '<span class="opt-ico" aria-hidden="true">' + p.ico + '</span>' +
          '<span class="opt-txt">' + esc(p.text) + '</span>' +
          '<span class="opt-chk" aria-hidden="true">✓</span></button>';
      }).join('') + '</div></div>';

    dock.innerHTML = '<button type="button" class="cta blue' + (any ? '' : ' dim') + '" data-act="next">' +
      (any ? 'That’s me — show the fix →' : 'Continue →') + '</button>';
  }

  function renderStep2() {
    const picked = selectedPains.length ? PAINS.filter(p => selectedPains.includes(p.id)) : PAINS.slice(0, 3);
    stage.innerHTML = '<div class="fade-in">' +
      '<div class="eyebrow">Built for how you play</div>' +
      '<h1>Here’s how <em>Prop Grader</em> fixes that.</h1>' +
      '<p class="sub">' + (selectedPains.length ? 'You picked ' + selectedPains.length + ' of ' + PAINS.length + ' — every card addresses them directly.' : 'Independent model grades plus cross-app line comparisons in one place.') + '</p>' +
      '<div class="fix-list">' + picked.slice(0, 3).map(p =>
        '<div class="fix-card"><div class="fix-tag">' + esc(p.text) + '</div><h3>' + esc(p.fixTitle) + '</h3><p>' + esc(p.fixBody) + '</p></div>'
      ).join('') + '</div>' +
      '<div class="quote-strip">' + (data.quotes || []).slice(0, 2).map(q =>
        '<div class="quote-box"><p>“' + esc(q.text) + '”</p><small>★★★★★ · ' + esc(q.by) + '</small></div>'
      ).join('') + '</div></div>';

    dock.innerHTML = '<button type="button" class="cta blue" data-act="next">Pick my sports &amp; apps →</button>';
  }

  function renderStep3() {
    stage.innerHTML = '<div class="fade-in">' +
      '<div class="eyebrow">Personalize your board</div>' +
      '<h1>Which <em>sports &amp; apps</em> do you use?</h1>' +
      '<p class="sub">Tap your favorites (or continue to see everything).</p>' +
      '<div class="sec-lbl">Sports (' + (selectedSports.length || 'All ' + data.sports.length) + ')</div>' +
      '<div class="sport-grid">' + data.sports.map(id => {
        const on = selectedSports.includes(id);
        return '<button type="button" class="sport-pill" data-act="sport" data-id="' + esc(id) + '" aria-pressed="' + on + '">' +
          '<span>' + esc(SPORT_LABELS[id] || id.toUpperCase()) + '</span><span class="opt-chk" aria-hidden="true">✓</span></button>';
      }).join('') + '</div>' +
      '<div class="sec-lbl">Pick’em apps &amp; sportsbooks (' + (selectedApps.length || 'All ' + data.apps.length) + ')</div>' +
      '<div class="app-grid">' + data.apps.map(([id, name]) => {
        const on = selectedApps.includes(id);
        return '<button type="button" class="app-tile" data-act="app" data-id="' + esc(id) + '" aria-pressed="' + on + '">' +
          badge(id, name) + '<span>' + esc(name) + '</span></button>';
      }).join('') + '</div></div>';

    dock.innerHTML = '<button type="button" class="cta blue" data-act="next">Show my preview board →</button>';
  }

  function orderedExamples() {
    const order = ['nfl', 'nba', 'cs2'].filter(k => data.examples[k]);
    return order.sort((a, b) => {
      const ia = selectedSports.indexOf(a), ib = selectedSports.indexOf(b);
      if (ia === -1 && ib === -1) return 0;
      if (ia === -1) return 1;
      if (ib === -1) return -1;
      return ia - ib;
    });
  }

  function renderStep4() {
    const keys = orderedExamples();
    stage.innerHTML = '<div class="fade-in">' +
      '<div class="eyebrow">Live research preview · Archived Dec 17</div>' +
      '<h1>Tap any card to <em>inspect</em> the log.</h1>' +
      '<p class="sub">Every live board card pairs the model estimate, letter grade, five history windows and app lines.</p>' +
      '<div class="preview-stack">' + keys.map(k => {
        const c = data.examples[k];
        const q = (c.lines || []).find(l => selectedApps.includes(l.app) && l.side) || (c.lines || []).find(l => l.side) || c.lines[0];
        if (!q) return '';
        const open = expandedCard === k;
        return '<button type="button" class="preview-btn" data-act="expand" data-id="' + k + '" aria-expanded="' + open + '">' +
          '<div class="card-top">' + avatar(c) +
          '<div class="card-who"><strong>' + esc(c.name) + '</strong><span>' + esc((SPORT_LABELS[k] || k).toUpperCase()) + ' · ' + esc(q.side === 'under' ? 'Under ' : 'Over ') + q.line.toFixed(1) + ' ' + esc(c.stat) + '</span></div>' +
          probRing(q.p, q.g) + '</div>' +
          histStrip(c, q) +
          (open && c.games ? miniChart(c, q, 10) : '') +
          '<div class="tap-hint"><span>' + esc(q.label) + ' · Proj ' + (Number.isFinite(c.proj) ? c.proj.toFixed(1) : '—') + '</span><span>' + (open ? 'Hide game log ▲' : 'Inspect 10-game log ▼') + '</span></div>' +
        '</button>';
      }).join('') + '</div></div>';

    dock.innerHTML = '<button type="button" class="cta" data-act="next">Unlock every graded prop →</button>';
  }

  function renderStep5() {
    const plan = data.plans.find(p => p.key === chosenPlan) || data.plans[0];
    const badges = {weekly:'Most popular', monthly:'Save 38%', yearly:'Best value'};
    const subTxt = {weekly:'Billed weekly', monthly:'Billed monthly', yearly:'2 months free'};
    const chips = data.apps.slice(0, 7).map(([id, name]) => badge(id, name)).join('');

    stage.innerHTML = '<div class="fade-in">' +
      '<div class="eyebrow">Full membership · All ' + data.sports.length + ' sports</div>' +
      '<h1>Unlock every <em>graded prop.</em></h1>' +
      '<div style="display:flex;align-items:center;gap:6px;margin-top:12px">' + chips + '<span style="font-size:.76rem;color:var(--soft);font-weight:600">+ ' + Math.max(0, data.apps.length - 7) + ' more apps &amp; books</span></div>' +
      '<ul class="perks">' +
        '<li><i>✓</i><span>Independent model estimates &amp; A+ to C grades across ' + data.sports.length + ' sports &amp; esports</span></li>' +
        '<li><i>✓</i><span>Cross-app line comparison across PrizePicks, Underdog, Sleeper, Dabble &amp; sportsbooks</span></li>' +
        '<li><i>✓</i><span>Full player cards: L5, L10, L20, H2H, Season, matchup context &amp; line history</span></li>' +
        '<li><i>✓</i><span>Auto-build slip tools + 1Time Esports Discord community included</span></li>' +
      '</ul>' +
      '<div class="plan-grid" role="group" aria-label="Membership plans">' + data.plans.map(p => {
        const on = p.key === chosenPlan;
        return '<button type="button" class="plan-card" data-act="plan" data-id="' + esc(p.key) + '" aria-pressed="' + on + '">' +
          (badges[p.key] ? '<div class="plan-badge">' + badges[p.key] + '</div>' : '') +
          '<span>' + esc(p.label) + '</span><strong>' + esc(p.price) + '</strong><small>' + esc(subTxt[p.key] || p.period) + '</small></button>';
      }).join('') + '</div>' +
      '<p class="trust-note">Checkout on Whop under <strong>1Time Esports</strong> · Instant access · Cancel anytime in Whop.</p>' +
    '</div>';

    const href = checkoutUrl(plan && plan.url);
    const per = plan ? (plan.key === 'weekly' ? '/wk' : plan.key === 'monthly' ? '/mo' : '/yr') : '';
    dock.innerHTML = '<a class="cta blue" href="' + esc(href) + '" rel="noopener">Continue to Whop · ' + esc(plan ? plan.price + per : 'Join') + ' →</a>' +
      '<div class="dock-sub"><span>Already a member?</span><a href="' + loginUrl + '">Sign in</a></div>' +
      '<nav class="legal-links" aria-label="Policies"><a href="/privacy">Privacy</a><a href="/terms">Terms</a><a href="/contact">Support</a></nav>';
  }

  function render() {
    root.dataset.step = String(step);
    renderHeader();
    [renderStep0, renderStep1, renderStep2, renderStep3, renderStep4, renderStep5][step]();
    window.scrollTo(0, 0);
  }

  root.addEventListener('click', e => {
    const btn = e.target.closest('[data-act]');
    if (!btn) return;
    const act = btn.dataset.act, id = btn.dataset.id;
    if (act === 'next' && step < 5) { step++; render(); }
    else if (act === 'back' && step > 0) { step--; render(); }
    else if (act === 'home-app') { homeApp = id; renderStep0(); }
    else if (act === 'pain') {
      selectedPains = selectedPains.includes(id) ? selectedPains.filter(x => x !== id) : [...selectedPains, id];
      renderStep1();
    }
    else if (act === 'sport') {
      selectedSports = selectedSports.includes(id) ? selectedSports.filter(x => x !== id) : [...selectedSports, id];
      renderStep3();
    }
    else if (act === 'app') {
      selectedApps = selectedApps.includes(id) ? selectedApps.filter(x => x !== id) : [...selectedApps, id];
      renderStep3();
    }
    else if (act === 'expand') {
      expandedCard = expandedCard === id ? null : id;
      renderStep4();
    }
    else if (act === 'plan') {
      chosenPlan = id;
      renderStep5();
    }
  });

  render();
})();
