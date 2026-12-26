/* Native scrolling in the app tour. Each scene has one vertical reading area.
   The price selection and the visited demos never share a state object. */
window.pgFlow = t => {
  'use strict';
  const {root,S,D,P,icon,esc,face,logo} = t;
  const q = s => root.querySelector(s);
  const body = q('.tour-scroll'), frame = q('.frame');
  const review = q('.member-reviews')?.outerHTML || '';
  const arrow = icon('', '<path d="m9 6 6 6-6 6"/>');
  const close = '<button type="button" data-sheet-close aria-label="Close">' + icon('','<path d="M6 6l12 12M18 6 6 18"/>') + '</button>';
  // Back returns to the same line, even if the board is several screens long.
  // Keep one snapshot per chapter in this tab only. Never store a checkout.
  const places = new Map();
  const surface = () => S.step === -1 ? q('#cover .inspect') || q('#cover') : body;
  const edition = () => [S.step,S.feature,S.expanded,S.mode,S.sport].join('/');
  root.addEventListener('click',e => {
    if (S.in || S.step === t.LAST || !e.target.closest('#skip,#dock [data-act=next],#dock [data-act=carry]')) return;
    const pane = surface();
    if (!pane) return;
    const active = q('.row.open .rmain');
    places.set(S.step,{key:edition(),top:pane.scrollTop,left:q('.sports')?.scrollLeft,
      open:active && [...t.slip.querySelectorAll('.row .rmain')].indexOf(active)});
  },true);
  let scene, returning;
  const back = Last.back, after = Last.afterScene;
  Last.back = was => {
    returning = was.step > S.step && !S.in ? places.get(S.step) : null;
    return back(was);
  };
  function resume(spot) {
    if (!spot || spot.key !== edition()) return;
    const pane = surface();
    if (!pane) return;
    if (S.step === 3) {
      const tabs = q('.sports');
      if (tabs && spot.left != null) tabs.scrollLeft = spot.left;
      const entry = Number.isInteger(spot.open) && t.slip.querySelectorAll('.row .rmain')[spot.open];
      if (entry && entry.dataset.act === 'open') {
        entry.closest('.row').classList.add('open');
        entry.setAttribute('aria-expanded','true');
      }
    }
    pane.scrollTop = spot.top;
  }
  Last.afterScene = () => {
    after();
    const key = [S.step,S.players,S.expanded,root.dataset.stage].join('/');
    if (key !== scene) {
      body.scrollTop = frame.scrollTop = 0;
      if (S.step === -1 && !S.expanded && q('#cover')) q('#cover').scrollTop = 0;
      scene = key;
    }
    resume(returning);
    returning = null;
    if (!root.hasAttribute('data-neat')) {
      q('.plan-footer')?.remove();
      if (t.more.nextElementSibling === t.field) t.slip.after(t.more);
    }
  };
  const reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
  const behavior = () => reduced() ? 'instant' : 'smooth';
  const reveal = el => {
    if (el?.isConnected) el.scrollIntoView({block:'nearest',inline:'nearest',behavior:behavior()});
  };
  t.slip.addEventListener('click',e => {
    const b = e.target.closest('button[data-act]');
    if (!b || S.step !== 3) return;
    if (b.dataset.act === 'sport') {
      const y = Math.min(body.scrollTop,q('#slip').offsetTop);
      requestAnimationFrame(() => { if (S.step === 3) body.scrollTop = Math.max(0,y); });
    }
    if (b.dataset.act === 'open') requestAnimationFrame(() => {
      const row = b.closest('.row.open');
      if (!row) return;
      if (reduced()) return reveal(row);
      const ended = () => { if (row.classList.contains('open') && S.step === 3) reveal(row); };
      const transitions = row.querySelector('.fold')?.getAnimations() || [];
      Promise.all(transitions.map(a => a.finished)).then(ended,() => {});
    });
  });

  // Offer a useful route immediately. Nothing gets saved as a preference or
  // changes the member's board. A visitor can still run the full tour.
  const original = Last.acts.start;
  Last.acts.start = (id,trigger,event) => {
    if (!trigger?.closest('#dock') || S.step !== -1 || S.in || S.players || S.expanded ||
        !q('#cover') || !root.hasAttribute('data-cover')) return original(id,trigger,event);
    const player = P[S.feature] || P.nba;
    const all = D.modes.filter(m => m.legs.length), top = all.find(m => m.id === 'top');
    const groups = [
      ['inspect',face(player),'Check a player’s grade',player.name + ' · ' + player.stat],
      P.nfl?.lines.length > 1 && ['compare',logo('underdog') + logo('prizepicks'),'Compare two lines','See how half a catch changes the grade.'],
      top && ['auto',top.legs.slice(0,3).map(face).join(''),'Auto-build a slip','Start with a complete slip in one tap.'],
      ['question',q('.ask-open svg').outerHTML,'Ask Genie','Ask about the board or a player.'],
      ['board',icon('', '<path d="M3 4h18v16H3zM3 10h18M9 10v10"/>'),'Browse the board','See the lines by sport.']
    ].filter(Boolean);
    const d = t.openPanel('tour-path',trigger,
      '<header><h2 id="tour-path-title" tabindex="-1">Where do you want to start?</h2>' + close + '</header>' +
      '<div class="path-menu">' + groups.map(([action,art,name,description]) =>
        '<button type="button" data-go="' + action + '"><span aria-hidden="true">' + art + '</span><span><b>' +
        esc(name) + '</b><small>' + esc(description) + '</small></span>' + arrow + '</button>').join('') + '</div>' +
      '<div class="path-bottom"><button type="button" data-go="full">Take the full tour' + arrow + '</button></div>');
    if (!d) return original(id,trigger,event);
    d.addEventListener('click',e => {
      const go = e.target.closest('[data-go]')?.dataset.go;
      if (!go || !d.open) return;
      d.close();
      if (go === 'full') original(id,trigger,event);
      else if (go === 'board') { S.sport = 'all'; t.go(3); }
      else if (go === 'question') Last.acts.question('',trigger);
      else if (groups.some(g => g[0] === go)) Last.acts[go]();
    });
  };

  // The receipt stays below the choices at every height. Keep reviews of
  // the store separate from Apple's product and price.
  t.planFooter = () => {
    // The trial buttons precede prices on screen and in the tab sequence.
    if (t.more.nextElementSibling !== t.field) t.field.before(t.more);
    q('.plan-footer')?.remove();
    if (!review) return;
    const quote = D.whop_quotes?.[0];
    frame.insertAdjacentHTML('beforeend','<section class="plan-footer" aria-label="Store feedback">' +
      (quote ? '<figure><blockquote>“' + esc(quote.text) + '”</blockquote><figcaption>' + esc(quote.by) +
        ' · 1Time Esports</figcaption></figure>' : '') + review + '</section>');
  };
  t.lockPreview = on => {
    root.querySelectorAll('.plan-try,.plan-footer').forEach(b => { b.inert = on; });
    if (on) t.closePanel();
  };
  // The catalog and the smaller set of props in the replay are different.
  // Read exactly the advertised sports and books. A logo alone is not a feed.
  Last.acts.coverage = (_,trigger) => {
    if (!trigger || trigger.closest('[inert]') || S.step !== t.LAST || !root.hasAttribute('data-neat')) return;
    const d = t.openPanel('tour-coverage', trigger, '<header><h2 id="tour-coverage-title" tabindex="-1">Board coverage</h2>' + close +
      '</header><div class="ask-switch" role="group" aria-label="Show coverage">' +
      '<button type="button" data-list="sports">Sports · ' + D.sports.length + '</button>' +
      '<button type="button" data-list="apps">Apps and books · ' + D.apps.length + '</button></div>' +
      '<div class="catalog" tabindex="0" role="region" aria-label="Coverage list"><p>Available lines change with the schedule and the book.</p>' +
      '<ul aria-live="polite"></ul></div>');
    if (!d) return;
    const ball = 'M2 12h20M12 2v20M5 5q6 7 0 14M19 5q-6 7 0 14';
    const sports = {
      nba:ball, cbb:ball, wnba:ball,
      mlb:'M5 5q8 7 0 14M19 5q-8 7 0 14M6 8l3-2m6 0 3 2M6 16l3 2m6 0 3-2',
      tennis:'M2 10a8 8 0 0 0 8-8m4 20a8 8 0 0 1 8-8',
      soccer:'M12 7l5 4-2 6H9l-2-6 5-4v-5M7 11 3 9m14 2 4-2M9 17l-3 3m9-3 3 3'
    };
    const badge = s => {
      if (sports[s]) return icon('', '<circle cx="12" cy="12" r="10"/><path d="' + sports[s] + '"/>');
      if (s === 'nfl' || s === 'cfb') return icon('', '<path d="M3 21C1 9 9 1 21 3c2 12-6 20-18 18ZM4 13l7 7m2-16 7 7m-11 4 6-6m-5 2 3 3m0-6 3 3"/>');
      if (s === 'nhl') return icon('', '<ellipse cx="12" cy="9" rx="9" ry="4"/><path d="M3 9v6a9 4 0 0 0 18 0V9m-14 5v4m3-4v4"/>');
      return icon('', '<path d="M7 6h10q3 0 4 5l1 6q0 4-4 1l-3-3H9l-3 3q-4 3-4-1l1-6q1-5 4-5Zm-2 5h5m-2-2v4m7-2h.1M18 10h.1"/>');
    };
    const pane = d.querySelector('.catalog');
    const show = k => {
      const apps = k === 'apps';
      d.querySelectorAll('[data-list]').forEach(b => b.setAttribute('aria-pressed',String(b.dataset.list === k)));
      pane.querySelector('ul').innerHTML = (apps
        ? D.apps.map(([key,name]) => logo(key) + esc(name))
        : D.sports.map(s => badge(s) + esc(t.SPORT[s] || s))
      ).map(row => '<li>' + row + '</li>').join('');
      pane.scrollTop = 0;
    };
    d.addEventListener('click',e => {
      const k = e.target.closest('[data-list]')?.dataset.list;
      if (k && d.open) show(k);
    });
    show('sports');
  };
  Last.acts.planBuild = (_,trigger) => {
    if (!trigger || trigger.closest('[inert]') || S.step !== t.LAST || !root.hasAttribute('data-neat')) return;
    const modes = D.modes.filter(m => m.legs.length).sort((a,b) => Number(a.id === 'around') - Number(b.id === 'around'));
    if (!modes.length) return;
    const d = t.openPanel('trial-build',trigger,'<header><h2 id="trial-build-title" tabindex="-1">Try Auto-build</h2>' + close +
      '</header><div class="build-scroll"><div class="trial-result" aria-live="polite"></div><div class="trial-modes" role="group" aria-label="Build mode">' +
      modes.map(m => '<button type="button" data-try="' + esc(m.id) + '">' + icon('',m.icon) + esc(m.name) + '</button>').join('') + '</div></div>');
    if (!d) return;
    const show = mode => {
      const {legs,seen,fit} = mode;
      d.querySelector('.trial-result').innerHTML = window.pgBuildReceipt(t,mode) + '<p>' +
        esc(seen.toLocaleString('en-US')) + ' lines checked. ' + esc(fit.toLocaleString('en-US')) +
        ' fit this build.</p><small>' + (mode.id === 'around' && legs.find(l => l.anchor) ?
        'Built around ' + esc(legs.find(l => l.anchor).name) + '’s pick.' : 'Grader chose all ' + legs.length + ' picks.') + '</small>';
      d.querySelectorAll('[data-try]').forEach(b => b.setAttribute('aria-pressed',String(mode.id === b.dataset.try)));
    };
    show(modes.find(m => m.id === S.mode) || modes.find(m => m.id === 'top') || modes[0]);
    d.addEventListener('click',e => {
      const b = e.target.closest('[data-try]');
      const mode = b && modes.find(m => m.id === b.dataset.try);
      if (mode && d.open) { show(mode); d.querySelector('.build-scroll').scrollTo({top:0,behavior:behavior()}); }
    });
  };
};
