(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const data = JSON.parse($('pg-tour-data').textContent);
  const root = $('tour'), topbar = $('topbar'), stage = $('stage'), dock = $('dock');
  const loginUrl = '/auth/login?next=%2F%23%2Fboard';
  const reducedMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const esc = v => String(v ?? '').replace(/[<>&'"]/g, c => ({'<':'&lt;','>':'&gt;','&':'&amp;',"'":'&#39;','"':'&quot;'})[c]);

  const SPORT_LABELS = {
    nba:'NBA', nfl:'NFL', mlb:'MLB', nhl:'NHL', wnba:'WNBA', cbb:'CBB', cfb:'CFB',
    soccer:'Soccer', tennis:'Tennis', cs2:'CS2', lol:'LoL', dota:'Dota 2', valorant:'Valorant', cod:'CoD'
  };
  const PAINS = [
    {id:'bars', ico:'📊', text:'Green L5 & L10 bars still lose when the matchup shifts', fixTitle:'Independent model grade & projection', fixBody:'Graded props show a letter (A+ to C), the model’s chance and a projection — not just past-game bar charts.'},
    {id:'oneleg', ico:'🎯', text:'One coin-flip leg keeps killing my whole slip', fixTitle:'Auto-Build slip engine screens weak legs', fixBody:'Auto-Build ranks legs across your apps, drops low-grade C legs and checks sharp-book agreement before you lock.'},
    {id:'lines', ico:'⚡', text:'I lock lines without seeing half-point gaps on other apps', fixTitle:'Cross-app line edge & exchange prices', fixBody:'Compare PrizePicks, Underdog, Sleeper, Dabble, FanDuel, DraftKings, Kalshi, Polymarket & Novig side by side.'},
    {id:'esports', ico:'🎮', text:'My stat app barely covers CS2, LoL, Dota or live alerts', fixTitle:'12 sports + pro esports + Genie AI', fixBody:'Full CS2 role duels, LoL, Dota 2, Valorant & CoD alongside NBA, NFL, Soccer, Tennis, NHL, CBB & CFB — plus Genie Q&A and bell alerts.'},
    {id:'slow', ico:'⏱️', text:'Checking matchups, books and tracking slips takes too long', fixTitle:'Board, Auto-Build, Alerts & Tracking in one app', fixBody:'Research, build slips, get line-move alerts and log receipts with our transparent public record.'}
  ];

  // State
  let step = 0; // 0:welcome, 1:pains, 2:fixes, 3:personalize, 4:preview, 5:plans
  let selectedPains = [];
  let selectedSports = [];
  let selectedApps = [];
  let homeApp = 'underdog';
  let userTouchedHome = false;
  let autoDemoTimer = null;
  let builderTimers = [];
  let selectedBar = {}; // {cardKey: index}
  let expandedCard = null;
  let showcaseTab = 'slips'; // slips | edge | board | tools
  let slipMode = '2p'; // 2p | 3f | 4f
  let chosenPlan = (data.plans.find(p => p.key === 'weekly') || data.plans[0] || {}).key || 'weekly';

  function clearTimers() {
    if (autoDemoTimer) { clearTimeout(autoDemoTimer); autoDemoTimer = null; }
    for (const t of builderTimers) clearTimeout(t);
    builderTimers = [];
  }

  function badge(id, label) {
    const letters = (label || id || '').slice(0, 2).toUpperCase();
    return '<span class="book-badge" aria-hidden="true">' + esc(letters) +
      '<img src="/book-logos/v1/' + esc(id) + '" alt="" width="28" height="28" onload="this.parentNode.classList.add(\'has-img\')" onerror="this.remove()"></span>';
  }

  function avatar(c) {
    const init = (c.name || '?').trim().split(/\s+/).map(s => s[0]).join('').slice(0, 2).toUpperCase();
    const img = c.portrait ? '<img src="/iphone/' + esc(c.portrait) + '" alt="" width="46" height="46" onerror="this.remove()">' : '';
    return '<span class="avatar" aria-hidden="true">' + esc(init) + img + '</span>';
  }

  function probRing(p, grade) {
    const pct = Math.max(0, Math.min(100, Number(p) || 50));
    const r = 23, circ = 2 * Math.PI * r, dash = (pct / 100) * circ;
    return '<div class="ring-wrap" aria-label="' + pct.toFixed(1) + '% model estimate, grade ' + esc(grade) + '">' +
      '<svg width="56" height="56" viewBox="0 0 56 56"><circle cx="28" cy="28" r="' + r + '" fill="none" stroke="rgba(132,184,255,.16)" stroke-width="4.5"/>' +
      '<circle class="ring-prog" cx="28" cy="28" r="' + r + '" fill="none" stroke="#3de4ad" stroke-width="4.5" stroke-linecap="round" stroke-dasharray="' + dash.toFixed(1) + ' ' + circ.toFixed(1) + '"/></svg>' +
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

  function miniChart(c, q, cardKey, n = 10) {
    const s = gameStats(c, q.line, q.side, n);
    if (!s.games.length) return '';
    const max = Math.max(q.line, ...s.games.map(g => g[1])) * 1.24;
    const cut = Math.min(90, Math.max(10, (q.line / max) * 100));
    const sideWord = q.side === 'under' ? 'Under' : 'Over';
    const sel = selectedBar[cardKey];
    const picked = Number.isInteger(sel) && s.games[sel] ? s.games[sel] : null;
    const note = picked
      ? esc(picked[0]) + ' · ' + picked[1] + ' ' + esc(c.stat.toLowerCase()) + ' (' + (picked[1] === q.line ? 'Tie' : ((q.side === 'under' && picked[1] < q.line) || (q.side !== 'under' && picked[1] > q.line)) ? 'Cleared' : 'Missed') + ')'
      : 'Tap any bar to inspect the game date';
    return '<div class="mini-chart"><div class="chart-head"><span>Last ' + s.n + ' games · ' + sideWord + ' ' + q.line.toFixed(1) + '</span><b>' + s.hits + '/' + s.n + ' cleared</b></div>' +
      '<div class="bars-box"><div class="line-cut" style="--cut:' + cut.toFixed(1) + '%"><span>' + q.line.toFixed(1) + '</span></div>' +
      s.games.map(([, v], idx) => {
        const cls = v === q.line ? 'tie' : ((q.side === 'under' && v < q.line) || (q.side !== 'under' && v > q.line)) ? 'hit' : 'miss';
        const h = Math.max(7, (v / max) * 100);
        return '<button type="button" class="bar-col" data-act="bar" data-card="' + esc(cardKey) + '" data-idx="' + idx + '" aria-pressed="' + (sel === idx) + '" aria-label="Game ' + (idx + 1) + ': ' + v + '">' +
          '<span class="bar-fill ' + cls + '" style="--h:' + h.toFixed(1) + '%;--bi:' + idx + '"><i>' + v + '</i></span></button>';
      }).join('') + '</div><div class="bar-note">' + note + '</div></div>';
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
        '<circle cx="8" cy="8" r="' + r + '" fill="none" stroke="#76dcff" stroke-width="2.2" stroke-dasharray="' + d.toFixed(1) + ' ' + c.toFixed(1) + '"/></svg>' +
        step + '/5</div>';
  }

  function renderStep0(partial = false) {
    const c = data.examples.nfl || data.examples.nba;
    const lines = (c && c.lines || []).filter(l => l.side && Number.isFinite(l.p));
    const q = lines.find(l => l.app === homeApp) || lines[0];
    const [score, count] = data.store || [];
    const chips = data.apps.slice(0, 12).map(([id, name]) => '<span class="marquee-chip">' + badge(id, name) + esc(name) + '</span>').join('');
    const delta = lines.length >= 2 ? Math.abs(lines[0].p - lines[1].p).toFixed(1) : null;
    const edgeVsBe = q ? (q.p - 54.25).toFixed(1) : null;
    const stg = partial ? '' : ' stagger';

    stage.innerHTML = '<div>' +
      '<div class="center' + stg + '" style="--i:0"><div class="eyebrow"><span class="live-dot"></span>Model grades · Auto-Build · ' + data.sports.length + ' sports</div>' +
      '<h1 class="hero-h1">SEE THE GRADE <em>before you lock</em></h1>' +
      '<p class="sub center" style="margin-top:8px">Past-game bars don’t price a line. Prop Grader gives you the projection, model chance, Auto-Build slips and cross-book edge.</p>' +
      (score ? '<div class="proof-pill"><b>★ ' + esc(score) + '</b> · ' + esc(count) + ' reviews on Whop · 1Time Esports</div>' : '') +
      '</div>' +
      (c && q ? '<article class="prop-card tilted' + stg + '" style="--i:1">' +
        '<div class="card-top">' + avatar(c) +
        '<div class="card-who"><strong>' + esc(c.name) + ' (' + esc(c.role) + ')</strong><span>' + esc(c.team) + ' vs ' + esc(c.opp) + ' · ' + esc(c.stat) + ' · From the real board</span></div>' +
        probRing(q.p, q.g) + '</div>' +
        '<div class="verdict-grid">' +
          '<div class="v-box"><small>Model Proj</small><b>' + (Number.isFinite(c.proj) ? c.proj.toFixed(1) : '—') + '</b></div>' +
          '<div class="v-box"><small>' + esc(q.label) + ' Line</small><b>' + (q.side === 'under' ? 'U ' : 'O ') + q.line.toFixed(1) + '</b></div>' +
          '<div class="v-box hi"><small>Model Edge</small><b>' + (Number(edgeVsBe) >= 0 ? '+' : '') + edgeVsBe + ' pts</b></div>' +
        '</div>' +
        (delta ? '<div class="delta-banner"><span>Tap a book — watch the grade shift</span><b>' + delta + ' pt shift</b></div>' : '') +
        (lines.length >= 2 ? '<div class="book-row" role="group" aria-label="Compare lines">' + lines.slice(0, 2).map(l =>
          '<button type="button" class="book-btn" data-act="home-app" data-id="' + esc(l.app) + '" aria-pressed="' + (l.app === q.app) + '">' +
          badge(l.app, l.label) + '<span>' + esc(l.label) + '</span><b>' + l.line.toFixed(1) + '</b></button>'
        ).join('') + '</div>' : '') +
      '</article>' : '') +
      '<div class="cap-pills' + stg + '" style="--i:2">' +
        '<span class="cap-pill">A+ to C Model Grades</span>' +
        '<span class="cap-pill">Auto-Build Slips</span>' +
        '<span class="cap-pill">Line Edge &amp; Exchanges</span>' +
        '<span class="cap-pill">Genie AI + Alerts</span>' +
      '</div>' +
      '<div class="marquee' + stg + '" style="--i:3" aria-hidden="true"><div class="marquee-track">' + chips + chips + '</div></div>' +
    '</div>';

    dock.innerHTML = '<button type="button" class="cta shimmer" data-act="next">See everything inside →</button>' +
      '<div class="dock-sub"><span>Already have Prop Grader?</span><a href="' + loginUrl + '">Sign in</a></div>';

    if (!partial && !userTouchedHome && !reducedMotion && lines.length >= 2) {
      autoDemoTimer = setTimeout(() => {
        if (step !== 0 || userTouchedHome) return;
        const other = lines.find(l => l.app !== homeApp);
        if (other) {
          homeApp = other.app;
          renderStep0(true);
        }
      }, 2400);
    }
  }

  function renderStep1(partial = false) {
    const any = selectedPains.length > 0;
    const stg = partial ? '' : ' stagger';
    stage.innerHTML = '<div>' +
      '<div class="' + stg + '" style="--i:0"><div class="eyebrow">Quick check</div>' +
      '<h1>What’s been <em>costing</em> your slips?</h1>' +
      '<p class="sub">Choose all that apply so we tailor your preview.</p></div>' +
      '<div class="opt-list">' + PAINS.map((p, idx) => {
        const on = selectedPains.includes(p.id);
        return '<button type="button" class="opt-row' + stg + '" style="--i:' + (idx + 1) + '" data-act="pain" data-id="' + p.id + '" aria-pressed="' + on + '">' +
          '<span class="opt-ico" aria-hidden="true">' + p.ico + '</span>' +
          '<span class="opt-txt">' + esc(p.text) + '</span>' +
          '<span class="opt-chk" aria-hidden="true">✓</span></button>';
      }).join('') + '</div></div>';

    dock.innerHTML = '<button type="button" class="cta blue' + (any ? ' shimmer' : ' dim') + '" data-act="next">' +
      (any ? 'That’s me — show the fix →' : 'Continue →') + '</button>';
  }

  function renderStep2() {
    const picked = selectedPains.length ? PAINS.filter(p => selectedPains.includes(p.id)) : PAINS.slice(0, 3);
    stage.innerHTML = '<div>' +
      '<div class="stagger" style="--i:0"><div class="eyebrow">Built for how you play</div>' +
      '<h1>Here’s how <em>Prop Grader</em> fixes that.</h1>' +
      '<p class="sub">' + (selectedPains.length ? 'You picked ' + selectedPains.length + ' of ' + PAINS.length + ' — every card addresses them directly.' : 'Independent model grades plus cross-app line comparisons in one place.') + '</p></div>' +
      '<div class="fix-list">' + picked.slice(0, 3).map((p, idx) =>
        '<div class="fix-card stagger" style="--i:' + (idx + 1) + '"><div class="fix-tag">' + esc(p.text) + '</div><h3>' + esc(p.fixTitle) + '</h3><p>' + esc(p.fixBody) + '</p></div>'
      ).join('') + '</div>' +
      '<div class="quote-strip">' + (data.quotes || []).slice(0, 2).map((q, idx) =>
        '<div class="quote-box stagger" style="--i:' + (idx + 4) + '"><p>“' + esc(q.text) + '”</p><small>★★★★★ · ' + esc(q.by) + '</small></div>'
      ).join('') + '</div></div>';

    dock.innerHTML = '<button type="button" class="cta blue shimmer" data-act="next">Pick my sports &amp; apps →</button>';
  }

  function renderStep3(partial = false) {
    const stg = partial ? '' : ' stagger';
    stage.innerHTML = '<div>' +
      '<div class="' + stg + '" style="--i:0"><div class="eyebrow">Personalize your board</div>' +
      '<h1>Which <em>sports &amp; apps</em> do you use?</h1>' +
      '<p class="sub">Tap your favorites (or continue to see everything).</p></div>' +
      '<div class="sec-lbl' + stg + '" style="--i:1">Sports (' + (selectedSports.length || 'All ' + data.sports.length) + ')</div>' +
      '<div class="sport-grid' + stg + '" style="--i:2">' + data.sports.map(id => {
        const on = selectedSports.includes(id);
        return '<button type="button" class="sport-pill" data-act="sport" data-id="' + esc(id) + '" aria-pressed="' + on + '">' +
          '<span>' + esc(SPORT_LABELS[id] || id.toUpperCase()) + '</span><span class="opt-chk" aria-hidden="true">✓</span></button>';
      }).join('') + '</div>' +
      '<div class="sec-lbl' + stg + '" style="--i:3">Pick’em apps &amp; sportsbooks (' + (selectedApps.length || 'All ' + data.apps.length) + ')</div>' +
      '<div class="app-grid' + stg + '" style="--i:4">' + data.apps.map(([id, name]) => {
        const on = selectedApps.includes(id);
        return '<button type="button" class="app-tile" data-act="app" data-id="' + esc(id) + '" aria-pressed="' + on + '">' +
          badge(id, name) + '<span>' + esc(name) + '</span></button>';
      }).join('') + '</div></div>';

    dock.innerHTML = '<button type="button" class="cta blue shimmer" data-act="build-preview">Show my preview board →</button>';
  }

  function runBoardBuilder() {
    clearTimers();
    if (reducedMotion) { step = 4; render(); return; }
    root.dataset.step = 'building';
    const spCount = selectedSports.length || data.sports.length;
    const apCount = selectedApps.length || data.apps.length;
    stage.innerHTML = '<div class="builder-box stagger" style="--i:0">' +
      '<div class="eyebrow"><span class="live-dot"></span>Building your board</div>' +
      '<h1>Lining up <em>your props…</em></h1>' +
      '<div class="builder-bar"><div class="builder-fill" id="bfill"></div></div>' +
      '<div class="builder-steps">' +
        '<div class="b-row" id="bs0"><span class="b-dot">✓</span><span>Loading ' + spCount + ' selected sports</span></div>' +
        '<div class="b-row" id="bs1"><span class="b-dot">✓</span><span>Comparing lines across ' + apCount + ' apps &amp; books</span></div>' +
        '<div class="b-row" id="bs2"><span class="b-dot">✓</span><span>Preparing 10-game logs &amp; model grades</span></div>' +
      '</div></div>';
    dock.innerHTML = '<button type="button" class="cta dim" data-act="skip-build">Opening preview…</button>';
    const go = (pct, id) => {
      const f = $('bfill'), r = $(id);
      if (f) f.style.width = pct + '%';
      if (r) r.classList.add('done');
    };
    builderTimers.push(setTimeout(() => go(36, 'bs0'), 140));
    builderTimers.push(setTimeout(() => go(74, 'bs1'), 520));
    builderTimers.push(setTimeout(() => go(100, 'bs2'), 920));
    builderTimers.push(setTimeout(() => { step = 4; render(); }, 1280));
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

  function renderStep4(partial = false) {
    const keys = orderedExamples();
    const stg = partial ? '' : ' stagger';
    const tabs = [
      ['slips', 'Auto-Build'],
      ['edge', 'Line Edge'],
      ['board', 'Graded Cards'],
      ['tools', 'Alerts + AI']
    ];
    let body = '';
    if (showcaseTab === 'board') {
      body = '<div class="preview-stack">' + keys.map((k, idx) => {
        const c = data.examples[k];
        const q = (c.lines || []).find(l => selectedApps.includes(l.app) && l.side) || (c.lines || []).find(l => l.side) || c.lines[0];
        if (!q) return '';
        const open = expandedCard === k;
        return '<article class="preview-card' + (open ? ' open' : '') + stg + '" style="--i:' + (idx + 1) + '">' +
          '<button type="button" class="preview-toggle" data-act="expand" data-id="' + k + '" aria-expanded="' + open + '">' +
            '<div class="card-top">' + avatar(c) +
            '<div class="card-who"><strong>' + esc(c.name) + '</strong><span>' + esc((SPORT_LABELS[k] || k).toUpperCase()) + ' · ' + esc(q.side === 'under' ? 'Under ' : 'Over ') + q.line.toFixed(1) + ' ' + esc(c.stat) + '</span></div>' +
            probRing(q.p, q.g) + '</div>' +
            histStrip(c, q) +
            '<div class="tap-hint"><span>' + esc(q.label) + ' · Proj ' + (Number.isFinite(c.proj) ? c.proj.toFixed(1) : '—') + '</span><span>' + (open ? 'Hide details ▲' : (c.games ? 'Inspect 10-game log ▼' : 'Inspect role duel ▼')) + '</span></div>' +
          '</button>' +
          (open && c.games ? miniChart(c, q, k, 10) : (open && c.duo && c.duo.rivals && c.duo.rivals[0] ? '<div class="bar-note" style="margin-top:8px">Role duel vs ' + esc(c.duo.rivals[0].name) + ' (' + esc(c.duo.rivals[0].team) + ') · ' + c.duo.maps + ' maps compared</div>' : '')) +
        '</article>';
      }).join('') + '</div>';
    } else if (showcaseTab === 'slips') {
      const legs = keys.map(k => {
        const c = data.examples[k];
        const q = (c.lines || []).find(l => l.side) || c.lines[0];
        return {name: c.name, sport: (SPORT_LABELS[k] || k).toUpperCase(), line: (q.side === 'under' ? 'Under ' : 'Over ') + q.line.toFixed(1) + ' ' + c.stat, p: q.p, g: q.g};
      });
      const shown = slipMode === '2p' ? legs.slice(0, 2) : legs;
      const avgP = shown.length ? (shown.reduce((a, b) => a + b.p, 0) / shown.length).toFixed(1) : '—';
      body = '<div class="feature-card' + stg + '" style="--i:1">' +
        '<h3>Auto-Build Slip Engine</h3>' +
        '<p>Builds slips from the highest-graded legs automatically, screens out weak C-grade legs and checks book agreement before you lock.</p>' +
        '<div class="slip-modes" role="group" aria-label="Slip type">' +
          [['2p', '2-Pick Power'], ['3f', '3-Pick Flex'], ['4f', 'Full Board']].map(([id, lbl]) =>
            '<button type="button" class="slip-mode" data-act="slip-mode" data-id="' + id + '" aria-pressed="' + (slipMode === id) + '">' + lbl + '</button>'
          ).join('') +
        '</div>' +
        '<div class="slip-legs">' + shown.map(l =>
          '<div class="slip-leg"><div><strong>' + esc(l.name) + '</strong><br><small style="color:var(--soft)">' + esc(l.sport + ' · ' + l.line) + '</small></div><b>' + esc(l.g) + ' · ' + l.p.toFixed(1) + '%</b></div>'
        ).join('') + '</div>' +
        '<div class="slip-foot"><span>Average leg estimate (' + shown.length + ' legs)</span><strong>' + avgP + '%</strong></div>' +
      '</div>';
    } else if (showcaseTab === 'edge') {
      const nfl = data.examples.nfl;
      const lines = (nfl && nfl.lines || []).filter(l => l.side && Number.isFinite(l.p));
      const a = lines[0], b = lines[1];
      const diff = a && b ? Math.abs(a.p - b.p).toFixed(1) : '6.4';
      body = '<div class="feature-card' + stg + '" style="--i:1">' +
        '<h3>Cross-App Line Edge &amp; Price Check</h3>' +
        '<p>Spot half-point line gaps across PrizePicks, Underdog, Sleeper, Dabble, FanDuel, DraftKings, Kalshi &amp; Polymarket before lines move.</p>' +
        (a && b ? '<div class="edge-row">' +
          '<div class="edge-side"><small>' + esc(a.label) + '</small><b>' + a.line.toFixed(1) + '</b><small>' + a.p.toFixed(1) + '% (' + esc(a.g) + ')</small></div>' +
          '<div class="edge-arrow">+' + diff + '% shift</div>' +
          '<div class="edge-side"><small>' + esc(b.label) + '</small><b>' + b.line.toFixed(1) + '</b><small>' + b.p.toFixed(1) + '% (' + esc(b.g) + ')</small></div>' +
        '</div>' : '') +
        '<div class="tool-list">' +
          '<div class="tool-item"><span>📉</span><div><strong>Line Movement Tracking</strong><small>See opening line vs current line and which direction books moved.</small></div></div>' +
          '<div class="tool-item"><span>⚖️</span><div><strong>Sharp Book Consensus</strong><small>Check whether sportsbooks agree with the model side on every prop.</small></div></div>' +
        '</div>' +
      '</div>';
    } else {
      body = '<div class="feature-card' + stg + '" style="--i:1">' +
        '<h3>Alerts, Genie AI &amp; Full Sport Coverage</h3>' +
        '<p>Everything you need from research to tracking, across ' + data.sports.length + ' sports &amp; esports.</p>' +
        '<div class="tool-list">' +
          '<div class="tool-item"><span>🔔</span><div><strong>Live Line &amp; Board Alerts</strong><small>Get notified when top-graded props drop or a line moves in your favor.</small></div></div>' +
          '<div class="tool-item"><span>✨</span><div><strong>Genie Prop Assistant</strong><small>Ask why any prop is graded A or B, or compare two players in seconds.</small></div></div>' +
          '<div class="tool-item"><span>🎮</span><div><strong>Pro Esports + Major Sports</strong><small>CS2 role duels, LoL, Dota 2, Valorant, CoD alongside NBA, NFL, Soccer, Tennis, NHL, CBB &amp; CFB.</small></div></div>' +
          '<div class="tool-item"><span>🧾</span><div><strong>Manual Tracking &amp; Public Record</strong><small>Track your own slips, save receipts and audit every settled model version.</small></div></div>' +
        '</div>' +
      '</div>';
    }

    stage.innerHTML = '<div>' +
      '<div class="' + stg + '" style="--i:0"><div class="eyebrow"><span class="live-dot"></span>From the real board · Dec 17</div>' +
      '<h1>More than a <em>player card.</em></h1>' +
      '<p class="sub">Try Auto-Build slips, cross-app line edge, graded cards, live alerts &amp; Genie AI.</p></div>' +
      '<div class="pillar-tabs' + stg + '" style="--i:1" role="tablist" aria-label="Product features">' + tabs.map(([id, lbl]) =>
        '<button type="button" class="pillar-tab" role="tab" data-act="tab" data-id="' + id + '" aria-selected="' + (showcaseTab === id) + '">' + lbl + '</button>'
      ).join('') + '</div>' +
      '<div class="showcase-panel">' + body + '</div>' +
    '</div>';

    dock.innerHTML = '<button type="button" class="cta shimmer" data-act="next">Unlock every tool &amp; prop →</button>';
  }

  function renderStep5(partial = false) {
    const plan = data.plans.find(p => p.key === chosenPlan) || data.plans[0];
    const badges = {weekly:'Start here', monthly:'Save 38%', yearly:'Best value'};
    const subTxt = {weekly:'Billed weekly', monthly:'Billed monthly', yearly:'2 months free'};
    const chips = data.apps.slice(0, 7).map(([id, name]) => badge(id, name)).join('');
    const stg = partial ? '' : ' stagger';

    stage.innerHTML = '<div>' +
      '<div class="' + stg + '" style="--i:0"><div class="eyebrow"><span class="live-dot"></span>Full membership · All ' + data.sports.length + ' sports</div>' +
      '<h1>Unlock the full <em>grading engine.</em></h1></div>' +
      '<div class="' + stg + '" style="--i:1;display:flex;align-items:center;gap:6px;margin-top:12px">' + chips + '<span style="font-size:.76rem;color:var(--soft);font-weight:600">+ ' + Math.max(0, data.apps.length - 7) + ' more apps &amp; books</span></div>' +
      '<ul class="perks' + stg + '" style="--i:2">' +
        '<li><i>✓</i><span>Graded props show a letter (A+ to C), the model’s chance and a projection across ' + data.sports.length + ' sports</span></li>' +
        '<li><i>✓</i><span>Auto-Build slip engine with weak-leg screening &amp; sharp-book agreement checks</span></li>' +
        '<li><i>✓</i><span>Cross-app line comparison across PrizePicks, Underdog, Sleeper, Dabble, books &amp; exchanges</span></li>' +
        '<li><i>✓</i><span>Live line-move alerts, Genie AI explanations, manual slip receipts &amp; 1Time Esports Discord</span></li>' +
      '</ul>' +
      '<div class="plan-grid' + stg + '" style="--i:3" role="group" aria-label="Membership plans">' + data.plans.map(p => {
        const on = p.key === chosenPlan;
        return '<button type="button" class="plan-card" data-act="plan" data-id="' + esc(p.key) + '" aria-pressed="' + on + '">' +
          (badges[p.key] ? '<div class="plan-badge">' + badges[p.key] + '</div>' : '') +
          '<span>' + esc(p.label) + '</span><strong>' + esc(p.price) + '</strong><small>' + esc(subTxt[p.key] || p.period) + '</small></button>';
      }).join('') + '</div>' +
      '<p class="trust-note' + stg + '" style="--i:4">Checkout on Whop under <strong>1Time Esports</strong> · Instant access · Cancel anytime in Whop.</p>' +
    '</div>';

    const href = checkoutUrl(plan && plan.url);
    const per = plan ? (plan.key === 'weekly' ? '/wk' : plan.key === 'monthly' ? '/mo' : '/yr') : '';
    dock.innerHTML = '<a class="cta blue shimmer" href="' + esc(href) + '" rel="noopener">Continue to Whop · ' + esc(plan ? plan.price + per : 'Join') + ' →</a>' +
      '<div class="dock-sub"><span>Already a member?</span><a href="' + loginUrl + '">Sign in</a></div>' +
      '<nav class="legal-links" aria-label="Policies"><a href="/privacy">Privacy</a><a href="/terms">Terms</a><a href="/contact">Support</a></nav>';
  }

  function render() {
    clearTimers();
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
    else if (act === 'build-preview') { runBoardBuilder(); }
    else if (act === 'skip-build') { step = 4; render(); }
    else if (act === 'back' && step > 0) { step--; render(); }
    else if (act === 'home-app') { userTouchedHome = true; clearTimers(); homeApp = id; renderStep0(true); }
    else if (act === 'bar') {
      const ck = btn.dataset.card, idx = Number(btn.dataset.idx);
      selectedBar[ck] = selectedBar[ck] === idx ? null : idx;
      if (step === 0) { userTouchedHome = true; clearTimers(); renderStep0(true); }
      else if (step === 4) renderStep4(true);
    }
    else if (act === 'pain') {
      selectedPains = selectedPains.includes(id) ? selectedPains.filter(x => x !== id) : [...selectedPains, id];
      renderStep1(true);
    }
    else if (act === 'sport') {
      selectedSports = selectedSports.includes(id) ? selectedSports.filter(x => x !== id) : [...selectedSports, id];
      renderStep3(true);
    }
    else if (act === 'app') {
      selectedApps = selectedApps.includes(id) ? selectedApps.filter(x => x !== id) : [...selectedApps, id];
      renderStep3(true);
    }
    else if (act === 'expand') {
      expandedCard = expandedCard === id ? null : id;
      renderStep4(true);
    }
    else if (act === 'tab') {
      showcaseTab = id;
      renderStep4(true);
    }
    else if (act === 'slip-mode') {
      slipMode = id;
      renderStep4(true);
    }
    else if (act === 'plan') {
      chosenPlan = id;
      renderStep5(true);
    }
  });

  render();
})();
