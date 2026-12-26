/* App-only shortcuts into the real tour. All calculations below refer to its
   exact recorded markets. Never infer a forecast or combine different builds. */
window.pgReplay = function (t) {
  'use strict';
  const {S, D, F, root, field, legend, one, esc, Side, logo, appName, icon, more, slip} = t;
  const $ = s => root.querySelector(s);
  const built = D.modes.filter(m => m.legs.length);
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
  const reset = () => { S.k = 1; S.mode = S.route = S.study = S.app = ''; S.calls = {}; S.sport = 'all'; };
  Object.assign(Last.acts, {
    start(...args) { reset(); start(...args); },
    range: key => windowSize(key, true),
    compare() { reset(); S.route = 'lines'; if (S.book === 'prizepicks') S.app = S.book; t.buzz(8); t.go(1); },
    auto() {
      if (!best) return;
      reset(); S.route = 'auto'; S.mode = best.id; S.k = t.turns + 2; t.buzz(8); t.go(2);
    }
  });
  Last.afterScene = () => {
    if (S.step !== -1) field.removeAttribute('data-range');
    if (S.step !== -1) root.removeAttribute('data-expanded');
    if (S.step !== 2 || root.dataset.stage !== 'slip') root.removeAttribute('data-builder');
    if (S.step === -1) { reset(); t.store(); }
    root.dataset.path = S.route;
    if (S.step >= 0 && S.step < t.LAST) {
      const stage = ['Grade', 'Compare', root.hasAttribute('data-builder') ? 'Auto-build' : 'Slip'][S.step];
      $('#when').textContent = stage ? stage + '  ·  Replay' : 'Replay';
    }
  };
  Last.boardTitle = total => t.talk('Explore the board.', '', '<b>' + total + '</b> graded lines in this replay. Tap a player for the evidence.');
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
    more.innerHTML = '<div class="build"><h2>Choose a build</h2><p id="built"></p>' +
      '<div class="modes" role="group" aria-label="Replay an Auto-build">' + built.map(m =>
        '<button class="chip" type="button" data-act="generate" data-id="' + esc(m.id) + '">' +
        icon('', m.icon) + '<span>' + esc(m.name) + '</span></button>').join('') + '</div>' +
        '<div id="leg-note" aria-live="polite"></div></div>';
    showBuild(S.mode, true);
  };
  function showBuild(id, quiet) {
    const m = built.find(b => b.id === id);
    if (!m && !quiet) return;
    S.mode = m ? m.id : '';
    t.store();
    more.querySelectorAll('.chip').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.id === S.mode)));
    if (!m) {
      t.talk('Swapped.', 'No Leans left.', 'Try another way to build this slip.');
      $('#built').textContent = 'Choose a mode to replay a real build.';
      return;
    }
    t.talk('Auto-build.', '', '<b>' + count(m.seen) + '</b> lines checked. <b>' + count(m.fit) + '</b> fit this build.');
    t.hang(m.legs.map(l => [l, l]), m.app, appName(m.app), -1, quiet ? '' : 'deal');
    // Show the exact team, period and threshold on demand. Each leg stays
    // attached to its original book, even if a name appears in two builds.
    slip.querySelectorAll('.rmain').forEach((row, i) => {
      const b = document.createElement('button'), leg = m.legs[i];
      b.type = 'button'; b.className = 'rmain'; b.dataset.act = 'leg'; b.dataset.id = String(i);
      b.setAttribute('aria-expanded', 'false');
      b.setAttribute('aria-controls','leg-note');
      b.setAttribute('aria-label', leg.name + ', ' + Side(leg.side) + ' ' + one(leg.line) + ' ' + leg.stat +
        ', model chance ' + one(leg.p) + '%, ' + leg.g + '. Check this leg.');
      b.append(...row.childNodes); row.replaceWith(b);
    });
    showLeg(null);
    $('#built').textContent = m.description;
    if (!quiet) {
      t.pluck(950, F.W * .62); t.buzz(10);
      t.speak(m.name + ' on ' + appName(m.app) + '. ' + m.legs.map(l => l.name + ' ' + Side(l.side) + ' ' + one(l.line)).join(', '));
    }
  }
  function showLeg(index) {
    const mode = built.find(b => b.id === S.mode), leg = mode?.legs[index];
    const note = more.querySelector('#leg-note');
    if (!note || !mode) return;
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
    note.innerHTML = t.face(leg) + '<div><small>' + esc(match) + '</small><b>' + esc(leg.name) + '</b> ' + esc(desc) + '</div>';
    more.scrollTop = 0;
  }
  Last.acts.leg = (id,b) => {
    if (!root.hasAttribute('data-builder') || !b.closest('#slip')) return;
    showLeg(b.getAttribute('aria-expanded') === 'true' ? null : Number(id));
    t.buzz(7);
  };
  Last.acts.generate = id => { if (id !== S.mode) { t.drop(); showBuild(id, false); } };
};
