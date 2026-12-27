/* App-only shortcuts into the real tour. All calculations below refer to its
   exact recorded markets. Never infer a forecast or combine different builds. */
window.pgReplay = function (t) {
  'use strict';
  const {S, D, F, root, field, legend, one, esc, Side, logo, appName, icon, more, slip} = t;
  const $ = s => root.querySelector(s);
  // Keep the hands-free builds together. The one that starts with a
  // member's own pick is optional, and its archived order stays intact.
  const built = D.modes.filter(m => m.legs.length)
    .sort((a,b) => Number(a.id === 'around') - Number(b.id === 'around'));
  const best = built.find(m => m.id === 'top') || built[0];
  const line = p => p.lines.find(x => x.app === p.app);
  const count = n => n.toLocaleString('en-US');
  const replay = document.createElement('div');
  replay.className = 'readout';
  field.append(replay);
  // These are counts either side of a half line, never a made-up game sequence.
  function historyFor(p, l, key) {
    const h = p.hist[key];
    if (!h || !Number.isInteger(h.n) || h.n < 1 || h.n > 20 || !Number.isInteger(h[l.side]) ||
        h[l.side] < 0 || h[l.side] > h.n || l.line % 1 !== .5) return;
    const over = l.side === 'over' ? h.over : h.n - h.under;
    return {over, under: h.n - over, n: h.n};
  }
  function windowSize(key, audible) {
    const p = D.door[S.door], l = line(p), h = historyFor(p, l, key);
    if (!h || S.step !== -1) return;
    for (const b of replay.querySelectorAll('[data-id]')) b.setAttribute('aria-pressed', String(b.dataset.id === key));
    const text = Side(l.side) + ' in ' + h[l.side] + ' of the last ' + h.n;
    legend.innerHTML = '<span><b>' + text + '</b></span>';
    field.toggleAttribute('data-range', key !== 'l10');
    const points = n => '<i></i>'.repeat(n);
    replay.querySelector('.counts').innerHTML = key === 'l10' ? '' :
      '<div>' + points(h.over) + '</div><div>' + points(h.under) + '</div>';
    if (audible) {
      t.buzz(8); t.speak(p.name + '. ' + text + ' at ' + one(l.line) + '. Model chance stays ' + one(l.p) + '%.');
    }
  }
  Last.evidence = (p, l) => {
    const diff = p.proj - l.line;
    const windows = ['l5', 'l10', 'l20'].map(k => [k, historyFor(p, l, k)]).filter(([, h]) => h);
    replay.innerHTML = '<div class="counts" aria-hidden="true"></div><div class="metrics"><span>Projection<b>' + one(p.proj) +
      '</b></span><span>vs line<b>' + (diff > 0 ? '+' : '') + one(diff) + '</b></span></div>' +
      '<div class="periods" role="group" aria-label="Past results at this line">' + windows.map(([k, h]) =>
        '<button type="button" data-act="range" data-id="' + k + '" aria-label="Last ' + h.n + ' results">L' + h.n + '</button>').join('') + '</div>';
    windowSize('l10', false);
  };
  replay.addEventListener('pointerdown', e => { if (e.target.closest('button')) e.stopPropagation(); });
  // Carry the chosen feature through to the plan screen. Back always goes to
  // the screen that was used, including a direct trip from the welcome page.
  const start = Last.acts.start;
  // null opens the study's matching pick, '' keeps a deliberately closed note closed.
  // A row's position alone cannot identify the same offer after a reload.
  const legKey = (m,l) => JSON.stringify([m.id,m.app,l.sport,l.name,l.team,l.match,l.stat,l.per,l.line,l.side,l.p,l.g]);
  S.replayLeg = typeof t.saved?.replayLeg === 'string' ? t.saved.replayLeg : null;
  const reset = () => { S.k = 1; S.mode = S.route = S.study = S.app = ''; S.replayLeg = null; S.calls = {}; S.sport = 'all'; };
  Object.assign(Last.acts, {
    start(...args) { reset(); start(...args); },
    range: key => windowSize(key, true),
    compare() { reset(); S.route = 'lines'; if (S.book === 'prizepicks') S.app = S.book; t.buzz(8); t.go(1); },
    auto() {
      if (!best) return;
      reset(); S.route = 'auto'; S.mode = best.id; S.k = t.turns + 2; t.buzz(8); t.go(2);
      announceBuild(best);
    }
  });
  Last.afterScene = () => {
    if (comparison?.open) comparison.close();
    if (S.step !== -1) field.removeAttribute('data-range');
    if (S.step !== -1) root.removeAttribute('data-expanded');
    if (S.step !== 2 || root.dataset.stage !== 'slip') root.removeAttribute('data-builder');
    if (S.step === -1) { reset(); if (S.expanded) S.study = S.feature; t.store(); }
    root.dataset.path = S.route;
    if (S.step >= 0 && S.step < t.LAST) {
      const stage = ['Grade', 'Compare', S.mode ? 'Auto-build' : 'Slip'][S.step];
      $('#when').textContent = stage ? stage + '  ·  Replay' : 'Replay';
    }
  };
  Last.boardTitle = total => t.talk('Explore the board.', '', 'A sample from <b>' + total + '</b> graded lines. Tap a player for the evidence.');
  Last.recap = () => {
    const m = built.find(x => x.id === S.mode);
    if (m) return window.pgBuildReceipt(t, m);
    const p = t.HERO, rows = p.lines.filter(l => l.g && Number.isFinite(l.p)).sort((a, b) => b.line - a.line);
    if (!(S.app || S.route === 'lines') || rows.length < 2 || p.sport !== 'nfl') return '';
    return '<div class="peek recap proof-pair"><div class="phead"><b>Replay · ' + esc(p.name) + ' · ' + esc(p.stat) + '</b></div>' +
      rows.slice(0, 2).map(l => '<div class="offer-row">' + logo(l.app) + '<b>' + esc(appName(l.app)) + '</b><span>' + Side(l.side) +
        ' ' + one(l.line) + '</span><strong>' + one(l.p) + '%</strong>' + t.letter(l.g) + '</div>').join('') + '</div>';
  };
  Last.builder = () => {
    root.dataset.builder = '';
    t.foot({cta: 'Explore the board'});
    more.innerHTML = '<div class="build"><div id="leg-note" aria-live="polite"></div><div class="build-path"></div>' +
      '<h2>A full slip in one tap</h2><p id="built"></p>' +
      '<div class="modes" role="group" aria-label="Replay an Auto-build" aria-describedby="built">' + built.map(m =>
        '<button class="chip" type="button" data-act="generate" aria-controls="slip" data-id="' + esc(m.id) + '">' +
        icon('', m.icon) + '<span>' + esc(m.name) + '</span></button>').join('') + '</div>' +
        '</div>';
    showBuild(S.mode, true);
    const m = built.find(x => x.id === S.mode);
    const i = m?.legs.findIndex(l => S.replayLeg === null ?
      S.study === 'nba' && Last.studiedLeg?.(m,l) : legKey(m,l) === S.replayLeg);
    if (i >= 0) showLeg(i);
  };
  const checks = m => '<b>' + count(m.seen) + '</b> lines checked. <b>' + count(m.fit) + '</b> fit this build.';
  const sameOffer = (a,b) => ['line','side','g','p'].every(k => a[k] === b[k]);
  // The replay board covers only some of the picks. Its history belongs to
  // the original book and line, and a name alone is never a match.
  function evidence(m,l) {
    const matches = D.board.filter(p => p.app === m.app && p.opp &&
      ['sport','name','team','stat','per'].every(k => p[k] === l[k]) &&
      [' at ',' vs '].some(v => [p.team + v + p.opp,p.opp + v + p.team].includes(l.match)) &&
      p.lines.some(x => x.app === m.app && sameOffer(x,l)));
    if (matches.length !== 1) return '';
    const p = matches[0], h = p.hist && historyFor(p,l,'l10');
    return Number.isFinite(p.proj) && h && h.n === 10 ?
      'Projection <b>' + one(p.proj) + '</b> · ' + Side(l.side) + ' in <b>' + h[l.side] + ' of the last 10</b>' : '';
  }
  function startingPick(m) {
    const marked = m.id === 'around' && m.legs.filter(l => l.anchor === true);
    return marked && marked.length === 1 ? marked[0] : null;
  }
  function pinPick(group, selector, m) {
    const first = startingPick(m);
    if (!first) return;
    const face = group.querySelectorAll(selector)[m.legs.indexOf(first)]?.querySelector('.face');
    if (!face) return;
    const wrap = document.createElement('span');
    wrap.className = 'first-photo';
    face.replaceWith(wrap);
    wrap.append(face);
    wrap.insertAdjacentHTML('beforeend',
      '<span class="pick-pin" role="img" aria-label="Starting pick" title="Starting pick">' + icon('',m.icon) + '</span>');
  }
  function announceBuild(m) {
    t.speak(m.name + ' replay on ' + appName(m.app) + '. ' + m.legs.length + ' picks. ' +
      m.legs.map(l => l.name + ' ' + Side(l.side) + ' ' + one(l.line) + ' ' + l.stat).join(', '));
  }
  function describeBuild(m, first, sports) {
    if (first) return 'Built around ' + first.name + ' ' + first.side + ' ' + one(first.line) + ' ' + first.stat.toLowerCase() + '.';
    if (m.id === 'around') return 'Pick one line and Grader fills the rest of the slip.';
    if (m.id === 'top') return 'Grader chose all ' + m.legs.length + ' picks for you. Tap another mode to rebuild the slip.';
    if (m.id === 'mixed') return 'Grader combined ' + sports.length + ' sports in one PrizePicks slip.';
    if (m.id === 'soon') return 'Grader picked only from games starting in the next few hours.';
    return m.description;
  }
  function showBuild(id, quiet) {
    const m = built.find(b => b.id === id);
    if (!m && !quiet) return;
    S.mode = m ? m.id : '';
    if (!quiet) S.replayLeg = '';
    t.store();
    more.querySelectorAll('.chip').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.id === S.mode)));
    if (!m) {
      t.talk('Swapped.', 'No Leans left.', 'Try another way to build this slip.');
      $('#built').textContent = 'Tap a mode to let Grader build a whole new slip.';
      return;
    }
    t.talk('Auto-build.', '', checks(m));
    $('#when').textContent = 'Auto-build  ·  Replay';
    if (built.length > 1 && window.HTMLDialogElement?.prototype.showModal) {
      t.sub.insertAdjacentHTML('beforeend', '<button type="button" class="compare-builds" data-act="compareBuilds" aria-haspopup="dialog">' +
        icon('', '<path d="M3 7h17l-4-4m5 14H4l4 4"/>') + 'Compare builds</button>');
    }
    // The shared renderer skips the deal on Back, reload and reduced motion.
    // A fresh shortcut tap gets all its rows immediately, just like a mode tap.
    t.hang(m.legs.map(l => [l, l]), m.app, appName(m.app), -1, 'deal');
    const sports = [...new Set(m.legs.map(l => t.SPORT[l.sport]))];
    const summary = m.legs.length + ' picks · ' + sports.join(' + ');
    const panel = slip.querySelector('.panel');
    panel.setAttribute('role', 'group');
    panel.setAttribute('aria-label', m.name + ' replay on ' + appName(m.app) + ', ' + summary);
    panel.querySelector('.cols').insertAdjacentHTML('afterbegin', '<b class="slip-count">' + esc(summary) + '</b>');
    // Show the exact team, period and threshold on demand. Each leg stays
    // attached to its original book, even if a name appears in two builds.
    const first = startingPick(m);
    slip.querySelectorAll('.rmain').forEach((row, i) => {
      const b = document.createElement('button'), leg = m.legs[i];
      b.type = 'button'; b.className = 'rmain'; b.dataset.act = 'leg'; b.dataset.id = String(i);
      b.setAttribute('aria-expanded', 'false');
      b.setAttribute('aria-controls','leg-note');
      b.setAttribute('aria-label', leg.name + ', ' + Side(leg.side) + ' ' + one(leg.line) + ' ' + leg.stat +
        ', model chance ' + one(leg.p) + '%, ' + leg.g + (leg === first ? '. Starting pick' : '') + '. Check this leg.');
      b.append(...row.childNodes); row.replaceWith(b);
    });
    pinPick(slip, '.rmain', m);
    showLeg(null);
    more.querySelector('.build h2').textContent = m.id === 'top' ? 'Still building by hand?' :
      m.id === 'around' ? 'Start with one pick' : 'A full slip in one tap';
    $('#built').textContent = describeBuild(m, first, sports);
    if (!quiet) {
      t.pluck(950, F.W * .62); t.buzz(10);
      announceBuild(m);
    }
  }
  // Only repeat the build totals when its header has changed to a player's
  // history. Otherwise show the actual split of this slip, one segment per leg.
  function buildSummary(m, proof) {
    if (proof) return [[m.seen,'checked'],[m.fit,'fit'],[m.legs.length,'selected']].map(([n,label]) =>
      '<span><b>' + count(n) + '</b>' + label + '</span>').join(icon('', '<path d="M3 12h17m-6-6 6 6-6 6"/>'));
    const total = m.legs.length, under = m.legs.filter(l => l.side === 'under').length;
    if (under + m.legs.filter(l => l.side === 'over').length !== total) return '';
    const label = (n, side) => '<span><b>' + count(n) + '</b>' + side + (n === 1 ? '' : 's') + '</span>';
    return label(under,'Under') + '<div aria-hidden="true" class="build-split">' +
      '<i></i>'.repeat(under) + '<i class="up"></i>'.repeat(total - under) + '</div>' + label(total - under,'Over');
  }
  function showLeg(index, remember = false) {
    const mode = built.find(b => b.id === S.mode), leg = mode?.legs[index];
    const note = more.querySelector('#leg-note');
    if (!note || !mode) return;
    if (remember) { S.replayLeg = leg ? legKey(mode,leg) : ''; t.store(); }
    const proof = leg && evidence(mode,leg);
    t.sub.firstElementChild.innerHTML = proof || checks(mode);
    more.querySelector('.build-path').innerHTML = leg ? buildSummary(mode, proof) : '';
    slip.querySelectorAll('[data-act="leg"]').forEach((row,i) => row.setAttribute('aria-expanded',String(i === index)));
    if (!leg) {
      note.className = 'leg-idle';
      note.innerHTML = icon('', '<path d="M9 12V6a2 2 0 1 1 4 0v5l4 1q4 1 3 5l-1 4H9l-5-7q-1-3 2-2l3 2m-3-5a5 5 0 0 1 4-8"/>') +
        'Tap a pick to see what it takes to hit.';
      return;
    }
    const match = [t.SPORT[leg.sport], leg.match, leg.per].filter(Boolean).join(' · ');
    const limit = leg.side === 'over' ? Math.floor(leg.line) + 1 + ' or more' : Math.ceil(leg.line) - 1 + ' or fewer';
    const number = Number.isInteger(leg.line) ? ' ' + leg.line + ' ties the line.' : '';
    const desc = limit + ' ' + leg.stat.toLowerCase() + '.' + number;
    note.className = 'leg-open';
    note.innerHTML = t.face(leg) + '<div><small>' + esc(match) + '</small><b>' + esc(leg.name) + '</b> ' + esc(desc) +
      (proof ? '<span class="sr"> ' + proof + '</span>' : '') + '</div>';
    if (remember) note.scrollIntoView({block:'nearest',behavior:t.calm ? 'instant' : 'smooth'});
  }
  Last.acts.leg = (id,b) => {
    if (!root.hasAttribute('data-builder') || !b.closest('#slip')) return;
    showLeg(b.getAttribute('aria-expanded') === 'true' ? null : Number(id), true);
    t.buzz(7);
  };
  Last.acts.generate = (id,button,event) => {
    if (id === S.mode || !built.some(m => m.id === id)) return;
    t.drop(); showBuild(id, false);
    const page = root.querySelector('.tour-scroll');
    // Reveal the changed picks after a touch below the fold. Keyboard users
    // stay on the focused mode switch and hear the full slip announcement.
    if (event?.detail && page?.scrollTop && slip.getBoundingClientRect().top < page.getBoundingClientRect().top) {
      page.scrollTo({top:0,behavior:t.calm ? 'instant' : 'smooth'});
    }
  };

  // Compare two whole builds. A preview never edits the slip or its receipt.
  // The same offer can occur at a different position in another build.
  let comparison;
  const kept = (m,n) => m.legs.filter(l => m.app === n.app && n.legs.some(r =>
    ['sport','name','team','match','stat','per'].every(k => l[k] === r[k]) && sameOffer(l,r)));
  const book = m => '<span>' + logo(m.app) + esc(appName(m.app)) + '</span>';
  const mix = m => [...new Set(m.legs.map(l => l.sport))].map(s =>
    m.legs.filter(l => l.sport === s).length + ' ' + esc(t.SPORT[s])).join(' · ');

  Last.acts.compareBuilds = (_, trigger) => {
    const current = built.find(m => m.id === S.mode);
    if (!current || comparison?.open) return;
    const options = built.filter(m => m !== current);
    if (!options.length) return;
    const next = options.find(m => kept(m,current).length) || options[0];
    const d = comparison = document.createElement('dialog');
    d.className = 'build-diff';
    d.setAttribute('aria-labelledby','diff-title');
    d.innerHTML = '<header><h2 id="diff-title" tabindex="-1" autofocus>Compare builds</h2><button type="button" data-act="dismissBuild" aria-label="Close comparison">' +
      icon('', '<path d="M6 6l12 12M18 6 6 18"/>') + '</button></header>' +
      '<div class="diff-now"><div class="diff-label"><b><small>Current</small> ' + esc(current.name) + '</b>' + book(current) + '</div>' +
      '<div class="diff-team" role="group" aria-label="Current picks">' + current.legs.map(l =>
        '<div><div>' + t.face(l) + t.letter(l.g) + '</div><b>' + esc(l.name) + '</b></div>').join('') + '</div></div>' +
      '<div class="diff-options" role="group" aria-label="Preview a different build">' +
      options.map(m => '<button type="button" data-act="previewBuild" data-id="' + esc(m.id) + '">' + esc(m.name) + '</button>').join('') + '</div>' +
      '<div class="diff-preview" aria-live="polite" aria-atomic="true"></div>' +
      '<button type="button" class="diff-use" data-act="useBuild">Use this build' + icon('next') + '</button>';
    pinPick(d, '.diff-team > div', current);
    root.append(d);
    d.addEventListener('close', () => {
      d.remove();
      // WebKit does not focus the opener on a tap the way it does on Enter.
      if (trigger?.offsetWidth && !root.querySelector('dialog[open]')) trigger.focus({preventScroll:true});
    }, {once:true});
    d.addEventListener('click', e => {
      const r = d.getBoundingClientRect();
      if (e.target === d && (e.clientY < r.top || e.clientX < r.left || e.clientX > r.right)) d.close();
    });
    preview(current,next);
    d.showModal();
    t.sheetPull?.(d);
    t.buzz(7);
  };
  function preview(current,next) {
    const shared = kept(current,next), added = next.legs.length - shared.length;
    const summary = shared.length === 1 ? esc(shared[0].name) + ' stays' :
      shared.length ? shared.length + ' picks stay' : 'All ' + added + ' picks change';
    comparison.querySelectorAll('[data-act=previewBuild]').forEach(b =>
      b.setAttribute('aria-pressed',String(b.dataset.id === next.id)));
    comparison.querySelectorAll('.diff-team > div').forEach((b,i) =>
      b.classList.toggle('retained',shared.includes(current.legs[i])));
    comparison.querySelector('.diff-preview').innerHTML =
      '<div class="diff-label"><b>' + summary + '</b>' + book(next) + '</div>' +
      '<p>' + mix(current) + '<span class="sr"> changes to </span>' + icon('next') + mix(next) + '</p>' +
      '<div class="diff-rows" role="group" aria-label="Preview picks, model chances and grades">' +
      next.legs.map(l => t.row(l,l)).join('') + '</div>';
    pinPick(comparison, '.diff-rows .rmain', next);
    const use = comparison.querySelector('.diff-use');
    use.dataset.id = next.id;
    use.setAttribute('aria-label','Use this build, ' + next.name);
  }
  Last.acts.previewBuild = id => {
    const current = built.find(m => m.id === S.mode), next = built.find(m => m.id === id);
    if (!comparison?.open || !current || !next || next === current) return;
    preview(current,next);
    t.buzz(7);
  };
  Last.acts.dismissBuild = () => comparison.close();
  Last.acts.useBuild = id => {
    if (!comparison?.open) return;
    comparison.close();
    Last.acts.generate(id);
    $('.compare-builds')?.focus({preventScroll:true});
  };
};
