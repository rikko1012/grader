(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const data = JSON.parse($('pg-tour-data').textContent);
  const root = $('tour'), topbar = $('topbar'), stage = $('stage'), dock = $('dock');
  const loginUrl = '/auth/login?next=%2F%23%2Fboard';
  const replayDate = new Date(data.date+'T12:00:00Z').toLocaleDateString('en-US',{month:'short',day:'numeric',year:'numeric',timeZone:'UTC'});
  const esc = v => String(v ?? '').replace(/[<>&'"]/g, c => ({'<':'&lt;','>':'&gt;','&':'&amp;',"'":'&#39;','"':'&quot;'})[c]);
  const SPORT_LABELS = {
    nba:'NBA', nfl:'NFL', mlb:'MLB', nhl:'NHL', wnba:'WNBA', cbb:'CBB', cfb:'CFB',
    soccer:'Soccer', tennis:'Tennis', cs2:'CS2', lol:'LoL', dota:'Dota 2', valorant:'Valorant', cod:'CoD'
  };
  const PAINS = [
    {id:'bars', ico:'📊', text:'Green L5 & L10 bars still lose when the matchup shifts', fixTitle:'Independent model grade & projection', fixBody:'Graded props show a letter (A+ to C), the model’s chance and a projection.'},
    {id:'oneleg', ico:'🎯', text:'One coin-flip leg keeps killing my whole slip', fixTitle:'Auto-Build slip engine screens weak legs', fixBody:'Auto-Build ranks legs across your apps, drops low-grade C legs and checks sharp-book agreement before you lock.'},
    {id:'lines', ico:'⚡', text:'I lock lines without seeing half-point gaps on other apps', fixTitle:'Cross-app line edge & exchange prices', fixBody:'Compare PrizePicks, Underdog, Sleeper, FanDuel, DraftKings, Kalshi, Polymarket & Novig side by side.'},
    {id:'esports', ico:'🎮', text:'My stat app barely covers CS2, LoL, Dota or live alerts', fixTitle:'Esports matchups and alerts', fixBody:'Full CS2 role duels, LoL, Dota 2, Valorant & CoD alongside NBA, NFL, Soccer, Tennis, NHL, CBB & CFB. Ask Genie about a prop or follow a line.'},
    {id:'slow', ico:'⏱️', text:'Checking matchups, books and tracking slips takes too long', fixTitle:'Board, Auto-Build, Alerts & Tracking in one app', fixBody:'Research, build slips, get line-move alerts and log receipts with our transparent public record.'}
  ];
  // State
  let step = 0; // 0:welcome, 1:pains, 2:fixes, 3:personalize, 4:preview, 5:plans
  let selectedPains = [];
  let selectedSports = [];
  let selectedApps = [];
  let homeApp = 'underdog';
  let fromHome = false;
  let selectedBar = {}; // {cardKey: index}
  let expandedCard = null;
  let showcaseTab = 'slips'; // slips | edge | board | tools
  let chosenPlan = (data.plans.find(p => p.key === 'weekly') || data.plans[0] || {}).key || 'weekly';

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
      if (q.line === c.line && h && h.n && Number.isInteger(h[q.side])) slots.push([lbl, h[q.side], h.n]);
      else slots.push([lbl, null, 0]);
    }
    const five = slots.slice(0, 5);
    return '<div class="hist-strip">' + five.map(([lbl, h, n]) => {
      if (!n) return '<div class="hist-cell"><small>' + lbl + '</small><b>N/A</b></div>';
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
      : 'Tap a bar for the game result';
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
    const qs = new URLSearchParams([...new URLSearchParams(location.search)].filter(([k])=>/^utm_(source|medium|campaign|term|content)$/.test(k))).toString();
    if (!qs || qs.length < 2) return raw;
    return raw + (raw.includes('?') ? '&' : '?') + qs;
  }

  function renderHeader() {
    if (step === 0) {
      topbar.innerHTML = '<div class="brand-lockup"><img src="/icon-192.png" alt="" width="30" height="30"><span>Prop Grader</span></div>' +
        '<a class="signin-pill" href="' + loginUrl + '">Sign in</a>';
      return;
    }
    if (fromHome && step>=4) { topbar.innerHTML = '<button class="back-btn" data-act="back" aria-label="Back">←</button><strong>Prop Grader</strong><a class="signin-pill" href="'+loginUrl+'">Sign in</a>'; return; }
    const pct = Math.round((step / 5) * 100);
    const r = 6, c = 2 * Math.PI * r, d = (pct / 100) * c;
    topbar.innerHTML = '<button type="button" class="back-btn" data-act="back" aria-label="Back">←</button>' +
      '<a class="signin-pill" href="' + loginUrl + '">Already subscribed?</a>' +
      '<div class="step-pill" aria-label="Step ' + step + ' of 5">' +
        '<svg class="step-ring" viewBox="0 0 16 16"><circle cx="8" cy="8" r="' + r + '" fill="none" stroke="rgba(132,184,255,.25)" stroke-width="2.2"/>' +
        '<circle cx="8" cy="8" r="' + r + '" fill="none" stroke="#76dcff" stroke-width="2.2" stroke-dasharray="' + d.toFixed(1) + ' ' + c.toFixed(1) + '"/></svg>' +
        step + '/5</div>';
  }

  function probRing(p, grade) {
    const pct = Math.max(0, Math.min(100, Number(p)));
    const r = 23, circ = 2 * Math.PI * r, dash = (pct / 100) * circ;
    return '<div class="ring-wrap" data-grade="' + esc(grade) + '" aria-label="' + pct.toFixed(1) + '% model estimate, grade ' + esc(grade) + '">' +
      '<svg width="56" height="56" viewBox="0 0 56 56"><circle cx="28" cy="28" r="' + r + '" fill="none" stroke="rgba(132,184,255,.16)" stroke-width="4.5"/>' +
      '<circle class="ring-prog" cx="28" cy="28" r="' + r + '" fill="none" stroke="#3de4ad" stroke-width="4.5" stroke-linecap="round" stroke-dasharray="' + dash.toFixed(1) + ' ' + circ.toFixed(1) + '"/></svg>' +
      '<div class="ring-val"><b>' + pct.toFixed(0) + '%</b><small>' + esc(grade) + '</small></div></div>';
  }

  function renderStep0(partial = false) {
    const c = data.examples.nfl || data.examples.nba;
    const lines = (c && c.lines || []).filter(l => l.side && Number.isFinite(l.p));
    const q = lines.find(l => l.app === homeApp) || lines[0];
    const [score, count] = data.store || [];
    const chips = data.apps.slice(0, 12).map(([id, name]) => '<span class="marquee-chip">' + badge(id, name) + esc(name) + '</span>').join('');
    const delta = lines.length >= 2 && lines[0].side===lines[1].side ? Math.abs(lines[0].p - lines[1].p).toFixed(1) : null;

    const stg = partial ? '' : ' stagger';

    stage.innerHTML = '<div>' +
      '<div class="center' + stg + '" style="--i:0"><div class="eyebrow"><span class="live-dot"></span>Model grades · Auto-Build · ' + data.sports.length + ' sports</div>' +
      '<h1 class="hero-h1">SEE THE GRADE <em>before you lock</em></h1>' +
      '<p class="sub center" style="margin-top:8px">' + (delta ? 'Compare the same player across books. See how half a reception changes the grade.' : 'Compare projections and past games, then try Auto-Build.') + '</p>' +
      (score ? '<div class="proof-pill"><b>★ ' + esc(score) + '</b> · ' + esc(count) + ' reviews on Whop · 1Time Esports</div>' : '') +
      '</div>' +
      (c && q ? '<article class="prop-card tilted" style="--i:1">' +
        '<div class="card-top">' + avatar(c) +
        '<div class="card-who"><strong>' + esc(c.name) + ' (' + esc(c.role) + ')</strong><span>' + esc(c.team) + ' vs ' + esc(c.opp) + ' · ' + esc(c.stat) + ' · Replay ' + esc(replayDate) + '</span></div>' +
        probRing(q.p, q.g) + '</div>' +
        '<div class="verdict-grid">' +
          '<div class="v-box"><small>Model Proj</small><b>' + (Number.isFinite(c.proj) ? c.proj.toFixed(1) : 'N/A') + '</b></div>' +
          '<div class="v-box"><small>' + esc(q.label) + ' Line</small><b>' + (q.side === 'under' ? 'U ' : 'O ') + q.line.toFixed(1) + '</b></div>' +
          '<div class="v-box"><small>Gap to line</small><b>' + (Number.isFinite(c.proj) ? (c.proj>q.line?'+':'') + (c.proj-q.line).toFixed(1) : 'N/A') + '</b></div>' +
        '</div>' +
        (delta ? '<div class="delta-banner"><span>Tap a book to compare</span><b>' + delta + ' pt shift</b></div>' : '') +
        (lines.length >= 2 ? '<div class="book-row" role="group" aria-label="Compare lines">' + lines.slice(0, 2).map(l =>
          '<button type="button" class="book-btn" data-act="home-app" data-id="' + esc(l.app) + '" aria-pressed="' + (l.app === q.app) + '">' +
          badge(l.app, l.label) + '<span>' + esc(l.label) + '</span><b>' + l.line.toFixed(1) + '</b></button>'
        ).join('') + '</div>' : '') +
      '</article>' : '') +
      '<div class="cap-pills' + stg + '" style="--i:2">' +
        '<button class="cap-pill" data-act="quick" data-id="board">Graded Cards ↗</button>' +
        '<button class="cap-pill" data-act="quick" data-id="slips">Try Auto-Build ↗</button>' +
        '<button class="cap-pill" data-act="quick" data-id="edge">Line Edge ↗</button>' +
        '<button class="cap-pill" data-act="quick" data-id="tools">Genie AI + Alerts ↗</button>' +
      '</div>' +
      '<div class="marquee' + stg + '" style="--i:3" aria-hidden="true"><div class="marquee-track">' + chips + chips + '</div></div>' +
    '</div>';

    dock.innerHTML = '<button type="button" class="cta shimmer" data-act="next">See everything inside →</button>' +
      '<div class="dock-sub"><span>Already have Prop Grader?</span><a href="' + loginUrl + '">Sign in</a></div>';

  }
  let mode = "";

  function renderStep1(partial = false) {
    const any = selectedPains.length > 0;
    const stg = partial ? '' : ' stagger';
    stage.innerHTML = '<div>' +
      '<div class="' + stg + '" style="--i:0"><div class="eyebrow">Quick check</div>' +
      '<h1>What slows <em>you down?</em></h1>' +
      '<p class="sub">Choose all that apply so we tailor your preview.</p></div>' +
      '<div class="opt-list">' + PAINS.map((p, idx) => {
        const on = selectedPains.includes(p.id);
        return '<button type="button" class="opt-row' + stg + '" style="--i:' + (idx + 1) + '" data-act="pain" data-id="' + p.id + '" aria-pressed="' + on + '">' +
          '<span class="opt-ico" aria-hidden="true">' + p.ico + '</span>' +
          '<span class="opt-txt">' + esc(p.text) + '</span>' +
          '<span class="opt-chk" aria-hidden="true">✓</span></button>';
      }).join('') + '</div></div>';
    dock.innerHTML = '<button type="button" class="cta blue' + (any ? ' shimmer' : ' dim') + '" data-act="next">' +
      (any ? 'Show me the fixes' : 'Continue') + '</button>';
  }

  function renderStep2() {
    const picked = selectedPains.length ? PAINS.filter(p => selectedPains.includes(p.id)) : PAINS.slice(0, 3);
    stage.innerHTML = '<div>' +
      '<div class="stagger" style="--i:0"><div class="eyebrow">Built for how you play</div>' +
      '<h1>Here’s how <em>Prop Grader</em> fixes that.</h1>' +
      '<p class="sub">' + (selectedPains.length ? 'You picked ' + selectedPains.length + ' of ' + PAINS.length + ' research goals.' : 'Independent model grades plus cross-app line comparisons in one place.') + '</p></div>' +
      '<div class="fix-list">' + picked.map((p, idx) =>
        '<div class="fix-card stagger" style="--i:' + (idx + 1) + '"><div class="fix-tag">' + esc(p.text) + '</div><h3>' + esc(p.fixTitle) + '</h3><p>' + esc(p.fixBody) + '</p></div>'
      ).join('') + '</div>' +
      '<div class="quote-strip">' + (data.quotes || []).slice(0, 2).map((q, idx) =>
        '<div class="quote-box stagger" style="--i:' + (idx + 4) + '"><p>“' + esc(q.text) + '”</p><small>★★★★★ · ' + esc(q.by) + '</small></div>'
      ).join('') + '</div></div>';
    dock.innerHTML = '<button type="button" class="cta blue shimmer" data-act="next">Pick my sports &amp; apps</button>';
  }

  function renderStep3(partial = false) {
    const stg = partial ? '' : ' stagger';
    stage.innerHTML = '<div>' +
      '<div class="' + stg + '" style="--i:0"><div class="eyebrow">Personalize your board</div>' +
      '<h1>Which <em>sports &amp; apps</em> do you use?</h1>' +
      '<p class="sub">Choose your favorites. The demo covers NBA, NFL and CS2 on PrizePicks and Underdog.</p></div>' +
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
    dock.innerHTML = '<button type="button" class="cta blue shimmer" data-act="build-preview">Try Auto-Build</button>';
  }
  let demoBook = '', size = 2, run = -1, allSports = false;
  const displaySport = id => SPORT_LABELS[id] || id.toUpperCase();
  const bookName = id => data.apps.find(a => a[0] === id)?.[1] || id;
  const choices = () => Object.keys(data.builds);
  const scope = () => allSports ? [] : selectedSports;

  function modeView() {
    const m = data.modes.find(x=>x.id===mode);
    const match = x=> (!selectedApps.length || selectedApps.includes(x.app)) &&
      (!selectedSports.length || x.legs.every(l=>selectedSports.includes(l.sport)));
    if (m) {
      const header = `<button class="tour-link" data-act="modes">‹ One tap to build</button>`;
      if (mode==='top') return header + buildView();
      if (mode==='watch') return header + '<article class="feature-card"><h3>My watchlist</h3><p>Star players on the board, then choose My watchlist to build from their eligible lines.</p></article>';
      return header + `<article class="feature-card"><div class="eyebrow">${esc(bookName(m.app))} · Replay</div>
        <h3>${esc(m.name)}</h3><p>${m.seen} lines checked · ${m.fit} eligible</p>
        ${m.legs.map(l=>`<div class="slip-leg"><div><small>${displaySport(l.sport)} · ${esc(l.per)}</small><strong>${esc(l.name)}</strong><span>${l.side==='under'?'Under':'Over'} ${l.line} ${esc(l.stat)}</span></div><div class="leg-grade"><b>${esc(l.g)}</b>${l.p}%</div></div>`).join('')}
        ${m.why.length?`<h3>Why these go together</h3><p>${esc(m.why[0])} Linked picks can also lose together.</p>`:''}</article>`;
    }
    const list=data.modes.filter(x=>allSports || match(x) || ['watch','top'].includes(x.id));
    return `<div class="bm"><h3>One tap to build</h3>
      ${!list.some(x=>!['watch','top'].includes(x.id)) && !allSports ? '<p class="bm-note">No preset slips match these filters. Try Top picks or see all demo modes.</p>':''}<div class="bm-row bm-lead">${list.map(x=>`
      <button class="bm-b" data-act="mode" data-id="${x.id}"><i aria-hidden="true"><svg viewBox="0 0 24 24">${x.icon}</svg></i><span><b>${esc(x.name)}</b><small>${esc(x.description)}</small></span></button>`).join('')}</div>
      ${list.length<data.modes.length || allSports?`<button class="tour-link" data-act="scope">${allSports?'Use my choices':'See all demo modes'}</button>`:''}
      <p class="bm-note">Linked picks tend to hit together and miss together.</p></div>`;
  }

  function buildView() {
    const pool = data.builds[demoBook];
    const sports = pool ? [...new Set(pool.legs.map(l => l.sport))].sort().filter(k => !scope().length || scope().includes(k)) : [];
    const key = sports.join(',') + '/';
    const combos = pool?.options[key + size] || [];
    const chosen = run < 0 || !combos.length ? [] : combos[run % combos.length].map(i => pool.legs[i]);
    const eligible = pool?.legs.filter(l => sports.includes(l.sport)) || [];
    const switches = choices().map(k => `<button class="book-btn" data-act="demo-book" data-id="${esc(k)}" aria-pressed="${demoBook===k}">${badge(k,bookName(k))}${esc(bookName(k))}</button>`).join('');
    const rows = chosen.map((l,i) => `<div class="slip-leg stagger" style="--i:${i+1}"><div><small>${displaySport(l.sport)} · ${esc(l.match)}</small><strong>${esc(l.name)}</strong><span>${l.side==='over'?'Over':'Under'} ${l.line} ${esc(l.stat)} · ${esc(l.per)}</span></div><div class="leg-grade"><b>${esc(l.grade)}</b>${l.p.toFixed(1)}%</div></div>`).join('');
    const message = !pool ? 'Choose a demo app below. Your selected books have no slips in this replay.' :
      !combos.length ? 'This replay has too few separate games for that combination. Try another size, sport or app.' :
      'One player per matchup. No repeated teams or Lean picks.';
    return `<div class="feature-card builder">
      <div class="eyebrow">Auto-Build · Historical replay</div>
      <h3>${chosen.length ? 'Your '+size+' picks' : 'Build a slip'}</h3>
      <p>${esc(message)}</p><div class="book-row">${switches}</div>
      <div class="slip-modes">${[2,3].map(n=>`<button class="slip-mode" data-act="slip-mode" data-id="${n}" aria-pressed="${size===n}">${n} picks</button>`).join('')}</div>
      <div class="pool-info">${sports.length ? esc(sports.map(displaySport).join(' · '))+' · '+eligible.length+' graded legs' : 'No matching legs'}
      ${selectedSports.length ? '<button data-act="scope">'+(allSports?'Use my sports':'All demo sports')+'</button>':''}</div>
      ${combos.length ? `<button class="cta build-action" data-act="generate">${chosen.length ? (combos.length>1?'Build another ↻':'Reset slip'):'Auto-Build '+size+' picks'}</button>` : ''}
      ${rows ? `<div class="slip-legs">${rows}</div><p class="caption">Percentages are estimates for individual picks.</p>` : ''}
    </div>`;
  }


  function renderStep4(partial = false) {
    const keys = Object.keys(data.examples).filter(k => data.sports.includes(k) && (!scope().length || scope().includes(k)));
    const selected = selectedApps.length && !allSports;
    const filterLines = c => c.lines.filter(l=>l.side && Number.isFinite(l.p) && Number.isFinite(l.line));
    const tabs = [['slips','Auto-Build'],['edge','Line Edge'],['board','Graded Cards'],['tools','Alerts + AI']];
    const stg = partial ? '' : ' stagger';
    let body = '';
    if (showcaseTab === 'board') {
      body = keys.map(k => {
        const c = data.examples[k];
        const q = filterLines(c).filter(l=>!selected || selectedApps.includes(l.app)).sort((a,b)=>b.p-a.p)[0];
        if (!q) return '';
        const open = expandedCard === k;
        const rival = c.duo?.rivals?.[0];
        return `<article class="preview-card"><button class="preview-toggle" data-act="expand" data-id="${k}" aria-expanded="${open}">
          <div class="card-top">${avatar(c)}<div class="card-who"><strong>${esc(c.name)}</strong><span>${displaySport(k)} · ${q.side==='under'?'Under':'Over'} ${q.line} ${esc(c.stat)}</span></div>${probRing(q.p,q.g)}</div>
          ${histStrip(c,q)}<div class="tap-hint"><span>${esc(q.label)} · Proj. ${c.proj}</span><span>${open?'Close ↑':rival?'Role duel ↓':'Game log ↓'}</span></div></button>
          ${!open?'':rival?`<div class="card-top">${avatar(rival)}<strong>${esc(rival.name)} · ${esc(rival.team)}</strong></div>${rival.stats.map(([stat,x,y])=>`<div class="slip-leg"><b>${esc(x)}</b>${esc(stat)}<strong>${esc(y)}</strong></div>`).join('')}`:miniChart(c,q,k)}</article>`;
      }).join('');
      if (body) body='<div class="preview-stack">'+body+'</div>';
      if (scope().includes('dota') && data.shots.dota && (!selected || selectedApps.includes('prizepicks'))) {
        body += '<img class="board-shot" src="'+esc(data.shots.dota)+'" alt="Dota 2 board replay">';
      }
    } else if (showcaseTab === 'slips') {
      body = modeView();
    } else if (showcaseTab === 'edge') {
      body = keys.map(k=>{
        const c=data.examples[k], lines=filterLines(c);
        if (lines.length<2 || (selected && !lines.some(l=>selectedApps.includes(l.app)))) return '';
        const [a,b]=lines;
        if (a.side!==b.side) return '';
        const q=lines.find(x=>x.app===homeApp)||a;
        return `<article class="feature-card"><h3>${esc(c.name)} · ${esc(c.stat)}</h3><p>${esc(c.team)} vs ${esc(c.opp)} · ${esc(a.side)} · Projection ${c.proj}</p>
          ${[a,b].map(l=>`<button class="slip-leg" data-act="home-app" data-id="${esc(l.app)}" aria-pressed="${q===l}">${badge(l.app,l.label)}<strong>${esc(l.label)} ${l.line.toFixed(1)}</strong><b>${l.p}% · ${esc(l.g)}</b></button>`).join('')}
          ${c.games?miniChart(c,q,k):''}
          <p class="caption">Changing the line moves the model estimate by ${Math.abs(a.p-b.p).toFixed(1)} percentage points.</p></article>`;
      }).join('');
    } else {
      body = '<div class="feature-card"><h3>Follow a line</h3><p>Set an alert on the board to catch a line change. Open the player card to compare the new number with the projection.</p><div class="slip-leg"><strong>Ask Genie</strong><span>“What changed for this player?”</span></div><h3>Track the result</h3><p>Keep a record of the line you picked and check the outcome after the game.</p></div>';
    }
    if (!body) body='<div class="feature-card"><h3>No matching replay</h3><p>This tour includes historical NBA, NFL and CS2 examples. Try the full demo without changing your preferences.</p><button class="cta build-action" data-act="scope">Explore all examples</button></div>';
    const filterBooks = mode==='top' && demoBook && showcaseTab==='slips' ? [demoBook] : selectedApps;
    const filters = allSports ? [] : [...selectedSports.map(displaySport),...filterBooks.map(bookName)];
    stage.innerHTML = `<div><div class="${stg}"><div class="eyebrow">Board replay · ${esc(replayDate)}</div>
      <h1>More than a <em>player card.</em></h1><p class="sub">${filters.length?'Your choices · '+esc(filters.join(' / ')):'Explore the app with historical lines.'}</p></div>
      <div class="pillar-tabs" role="group" aria-label="Product features">${tabs.map(([id,label])=>`<button class="pillar-tab" data-act="tab" data-id="${id}" aria-pressed="${showcaseTab===id}">${label}</button>`).join('')}</div>
      <div class="showcase-panel">${body}</div></div>`;
    dock.innerHTML = '<button class="cta" data-act="next">See membership options</button>';
  }


  function renderStep5(partial = false) {
    const plan = data.plans.find(p => p.key === chosenPlan) || data.plans[0];
    const badges = {weekly:'Start here', monthly:'Flexible', yearly:'Best value'};
    const subTxt = {weekly:'Billed weekly', monthly:'Billed monthly', yearly:'Billed yearly'};
    const chips = data.apps.slice(0, 7).map(([id, name]) => badge(id, name)).join('');
    const stg = partial ? '' : ' stagger';
    stage.innerHTML = '<div>' +
      '<div class="' + stg + '" style="--i:0"><div class="eyebrow"><span class="live-dot"></span>Full membership · All ' + data.sports.length + ' sports</div>' +
      '<h1>Choose your <em>membership.</em></h1></div>' +
      '<div class="' + stg + '" style="--i:1;display:flex;align-items:center;gap:6px;margin-top:12px">' + chips + '<span style="font-size:.76rem;color:var(--soft);font-weight:600">+ ' + Math.max(0, data.apps.length - 7) + ' more apps &amp; books</span></div>' +
      '<ul class="perks' + stg + '" style="--i:2">' +
        '<li><i>✓</i><span>Graded props show a letter (A+ to C), the model’s chance and a projection across ' + data.sports.length + ' sports</span></li>' +
        '<li><i>✓</i><span>Auto-Build slip engine with weak-leg screening &amp; sharp-book agreement checks</span></li>' +
        '<li><i>✓</i><span>Cross-app line comparison across PrizePicks, Underdog, Sleeper, books &amp; exchanges</span></li>' +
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
    dock.innerHTML = '<a class="cta blue shimmer" href="' + esc(href) + '" rel="noopener">Continue to Whop · ' + esc(plan ? plan.price + per : 'Join') + '</a>' +
      '<div class="dock-sub"><span>Already a member?</span><a href="' + loginUrl + '">Sign in</a></div>' +
      '<nav class="legal-links" aria-label="Policies"><a href="/privacy">Privacy</a><a href="/terms">Terms</a><a href="/contact">Support</a></nav>';
  }

  function render() {
    root.dataset.step = String(step);
    renderHeader();
    [renderStep0, renderStep1, renderStep2, renderStep3, renderStep4, renderStep5][step]();
    window.scrollTo(0, 0);
    if(step) { const h=stage.querySelector('h1'); h.tabIndex=-1; h.focus({preventScroll:true}); }
  }
  root.addEventListener('click', e => {
    const btn = e.target.closest('[data-act]');
    if (!btn) return;
    const act = btn.dataset.act, id = btn.dataset.id;
    const pos=btn.getBoundingClientRect().top;
    queueMicrotask(()=>{
      if (btn.isConnected) return;
      const replacement = [...root.querySelectorAll('[data-act]')].find(x=>x.dataset.act===act && x.dataset.id===id && x.dataset.idx===btn.dataset.idx);
      if (replacement && !['next','back'].includes(act)) {
        replacement.focus({preventScroll:true});
        if (['sport','app','bar','plan'].includes(act)) window.scrollBy(0,replacement.getBoundingClientRect().top-pos);
      }
    });
    if (act === 'next' && step < 5) { step++; render(); }
    else if (act === 'build-preview' || act === 'quick') {
      demoBook = selectedApps.find(k=>data.builds[k]) || (selectedApps.length ? '' : choices()[0]);
      allSports = false; run = -1; size = 2; showcaseTab = id || 'slips';
      if (selectedApps.length) homeApp=selectedApps[0];
      mode=''; fromHome = act === 'quick'; step = 4; render();
    }

    else if (act === 'back' && step>0) { step = (step===4 && fromHome) ? 0 : step-1; render(); }

    else if (act==='mode' || act==='modes') {
      mode=id||''; run=-1; renderStep4(); window.scrollTo(0,0);
    }
    else if (act==='home-app') { homeApp=id; if(step===0) renderStep0(true); else renderStep4(true); }
    else if (act === 'bar') {
      const ck = btn.dataset.card, idx = Number(btn.dataset.idx);
      selectedBar[ck] = selectedBar[ck] === idx ? null : idx;
      renderStep4(true);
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
    else if (['slip-mode','demo-book','generate','scope'].includes(act)) {
      if (act==='slip-mode') size = Number(id);
      if (act==='demo-book') demoBook = id;
      if (act==='scope') {
        allSports=!allSports;
        demoBook=allSports || !selectedApps.length ? choices()[0] : selectedApps.find(k=>data.builds[k])||'';
      }
      run = act==='generate' ? (btn.textContent==='Reset slip' ? -1 : run+1) : -1;
      renderStep4(true);
    }
    else if (act === 'plan') {
      chosenPlan = id;
      renderStep5(true);
    }
  });
  render();
})();
