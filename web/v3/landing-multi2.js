/* Prop Grader multi-sport landing, second pass (SCOUT_LANDING_MULTI2). Inlined by landing_multi2.py in place of
   landing-multi.js. Its own scripts: the sport tabs of the saved-example board, the three-device group (one entrance, loops
   only while on screen, a small pointer parallax) and the three demos (the card's results bars over the last 5 / 10 / 20, the
   moved line, the slip). Every number is in the page already (server-rendered from web/v3/landing-multi2.json): nothing is
   fetched, nothing is stored. With script off, with reduced motion
   or without IntersectionObserver every block is its finished frame. */
(() => {
  'use strict';
  const D = document, $ = (s, r) => (r || D).querySelector(s), $$ = (s, r) => [...(r || D).querySelectorAll(s)];
  const IO = 'IntersectionObserver' in window;
  const RM = matchMedia('(prefers-reduced-motion: reduce)').matches || !IO;

  /* ---- the saved-example board: sport tabs ---- */
  const root = D.getElementById('board');
  if (root) {
    const tabs = $$('[role="tab"]', root), panels = $$('[role="tabpanel"]', root);
    const show = (i, focus) => {
      tabs.forEach((t, j) => {
        t.setAttribute('aria-selected', j === i ? 'true' : 'false');
        t.tabIndex = j === i ? 0 : -1;
        panels[j].hidden = j !== i;
      });
      if (focus) tabs[i].focus();
    };
    tabs.forEach((t, i) => {
      t.addEventListener('click', () => show(i, false));
      t.addEventListener('keydown', e => {
        const d = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
        if (!d) return;
        e.preventDefault();
        show((i + d + tabs.length) % tabs.length, true);
      });
    });
  }

  /* ---- the player card: L5 / L10 / L20 are buttons, as on the member card; the open one sets how many past games the chart
     shows and the count in the sentence above it (both printed by the server: the script only switches) ---- */
  const say = D.getElementById('mc-say'), wins = $$('.c2-w'), chart = $('.c2-bars');
  const open = b => {
    wins.forEach(x => { const on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-pressed', on ? 'true' : 'false'); });
    if (say) say.textContent = b.dataset.k + ' of ' + b.dataset.n;
    if (chart) ['5', '10', '20'].forEach(w => chart.classList.toggle('w' + w, w === b.dataset.w));
  };
  let touched = false;
  wins.forEach(b => b.addEventListener('click', () => { touched = true; if (say) say.setAttribute('aria-live', 'polite'); open(b); }));   /* announced only when the visitor opens a window, never by the timer */

  if (RM) return;

  /* ---- numbers count up to the value the server printed ---- */
  const count = (el, from, to, ms, dp) => {
    const t0 = performance.now(), text = el.dataset.final || (el.dataset.final = el.textContent);
    const step = now => {
      const k = Math.min(1, (now - t0) / ms), e = 1 - Math.pow(1 - k, 3);
      el.textContent = k < 1 ? (from + (to - from) * e).toFixed(dp) : text;
      if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  };

  /* ---- the phone: a tour of the member app, looped. Real screens cut into strips (web/landing/multi2-tour-*.webp): the NBA
     board scrolls, a tap opens the NFL board, then CS2, then back to NBA; a tap on a player opens the card, which scrolls and
     opens its own tabs; Back returns to the board. Every frame is a function of one clock that only runs while the phone is
     on screen and the tab is visible, and that waits before the first switch until the later strips have loaded. Sizes are
     the app's own, in CSS px of a 390 x 810 phone (the window between the two bars is 694 high). ---- */
  const mkTour = root => {
    const vp = $('.mtr-vp', root), first = vp && $('img', vp);
    if (!first) return null;
    /* data-skip="nfl" (the server sets it until the saved NFL game has been played): the NFL strip is never asked for and its
       scene is cut out of the clock - from the NBA board the tap goes straight to CS2 */
    const NFL = root.dataset.skip !== 'nfl', CUT = NFL ? 0 : 2.95;
    const T = 28 - CUT, VH = 694, VW = 390, HEAD = 826.5, TB = 49, later = [];
    const pic = (k, w, h, into) => { const i = new Image(w, h); i.decoding = 'async'; i.alt = ''; i.style.opacity = '0'; i.src = '/landing/multi2-tour-' + k + '.webp'; (into || vp).appendChild(i); later.push(i); return i; };
    const nba = [first, 1568], nfl = NFL ? [pic('nfl', 780, 2950), 1475] : null, cs2 = [pic('cs2', 780, 2820), 1410];
    const card = D.createElement('div'); card.className = 'mtr-c'; vp.appendChild(card);
    const head = pic('card', 780, 1653, card);
    const panes = [['results', 575], ['minutes', 1350], ['lines', 1386], ['stats', 1331]].map(([k, h]) => [pic('card-' + k, 780, h * 2, card), h]);
    const bar = D.createElement('div'); bar.className = 'mtr-tb'; card.appendChild(bar);
    const bars = pic('tabs', 780, 392, bar);
    const tap = D.createElement('i'); tap.className = 'mtr-tap'; vp.appendChild(tap);
    /* [second, scroll offset] */
    const S_NBA = [[0.7, 0], [2.7, 640], [2.8, 640], [3.45, 0], [10.45, 0], [11.35, 760], [12.6, 760], [12.6, 0]];
    const S_NFL = [[4.3, 0], [5.95, 600], [6.05, 600], [6.65, 0]];
    const S_CS2 = [[7.5, 0], [9.0, 560], [9.1, 560], [9.65, 0]];
    /* the Results pane is shorter than the window: the card stops where the pane's last line meets the bottom bar (RES) */
    const RES = 756;
    const S_CARD = [[13.0, 0], [14.4, RES], [16.4, RES], [16.4, HEAD], [16.7, HEAD], [18.4, 1500], [18.9, 1500], [18.9, HEAD], [19.2, HEAD], [21.0, 1540],
      [21.5, 1540], [21.5, HEAD], [21.8, HEAD], [25.0, 1500], [25.15, 1500], [26.15, 0]];
    /* [second, x, y] inside the window: the NFL, CS2 and NBA tabs, the player's row, the card's own tabs, Back */
    const TAPS = [NFL ? [3.75, 347, 95] : [-9, 0, 0], [6.95, 127, 95], [9.95, 276, 95], [11.75, 96, 463], [16.2, 127, 95], [18.7, 290, 25], [21.3, 354, 25], [26.5, 49, 34]];
    const ez = x => x < 0.5 ? 4 * x * x * x : 1 - Math.pow(2 - 2 * x, 3) / 2;
    const at = (kf, t) => {
      for (let i = 0; i < kf.length; i++) {
        if (t < kf[i][0]) return i ? kf[i - 1][1] + (kf[i][1] - kf[i - 1][1]) * ez((t - kf[i - 1][0]) / (kf[i][0] - kf[i - 1][0])) : kf[0][1];
      }
      return kf[kf.length - 1][1];
    };
    const up = (t, a, d) => Math.min(1, Math.max(0, (t - a) / d));
    const move = (el, y, h) => { el.style.transform = 'translate3d(0,' + (y / h * 100).toFixed(3) + '%,0)'; };
    const render = tt => {
      const t = NFL || tt < 3.5 ? tt : tt + CUT;
      move(nba[0], -at(S_NBA, t), nba[1]);
      if (nfl) { move(nfl[0], -at(S_NFL, t), nfl[1]); nfl[0].style.opacity = up(t, 3.95, 0.16) * (t < 7.4 ? 1 : 0); }
      move(cs2[0], -at(S_CS2, t), cs2[1]);
      cs2[0].style.opacity = up(t, 7.15, 0.16) * (1 - up(t, 10.15, 0.16));
      const o = up(t, 11.95, 0.24) * (1 - up(t, 26.7, 0.24)), s = at(S_CARD, t);
      const p = t < 16.4 ? 0 : t < 18.9 ? 1 : t < 21.5 ? 2 : t < 27 ? 3 : 0;
      card.style.opacity = ez(o); card.style.visibility = o ? 'visible' : 'hidden';
      card.style.transform = 'translate3d(0,' + ((1 - ez(o)) * 6).toFixed(3) + '%,0)';
      move(head, -s, HEAD); head.style.opacity = '1';
      move(bar, Math.max(HEAD - s, 0), TB);
      bars.style.opacity = '1'; bars.style.transform = 'translate3d(0,' + (-25 * p) + '%,0)';
      panes.forEach(([el, h], i) => { el.style.opacity = i === p ? '1' : '0'; if (i === p) move(el, HEAD + TB - s, h); });
      let a = 0, k = 1;
      for (const [tp, x, y] of TAPS) {
        if (t > tp - 0.5 && t < tp + 0.45) {
          a = t < tp ? up(t, tp - 0.5, 0.2) : 1 - up(t, tp, 0.45);
          k = t < tp ? 1.3 - 0.45 * up(t, tp - 0.3, 0.3) : 0.85 + 0.9 * up(t, tp, 0.45);
          tap.style.left = (x / VW * 100).toFixed(2) + '%'; tap.style.top = (y / VH * 100).toFixed(2) + '%';
        }
      }
      tap.style.opacity = a.toFixed(3); tap.style.transform = 'scale(' + k.toFixed(3) + ')';
    };
    let t = 0, last = 0, on = false, ready = false, raf = 0;
    Promise.all(later.map(i => new Promise((ok, no) => { if (i.complete && i.naturalWidth) ok(); else { i.onload = ok; i.onerror = no; } })
      .then(() => i.decode ? i.decode().catch(() => 0) : 0))).then(() => { ready = true; }, () => 0);
    const frame = now => {
      raf = 0;
      if (!on) return;
      t += Math.min(0.1, Math.max(0, (now - last) / 1000)); last = now;
      if (!ready && t > 3.5) t = 3.5;                                   /* the board waits at its top for the other screens */
      if (t >= T) t -= T;
      render(t);
      raf = requestAnimationFrame(frame);
    };
    render(0);
    return v => { on = v; if (on && !raf) { last = performance.now(); raf = requestAnimationFrame(frame); } };
  };

  /* ---- the three devices ---- */
  const mdv = D.getElementById('mdv');
  if (mdv) {
    let seen = false;
    const mtr = D.getElementById('mtr'), tour = mtr ? mkTour(mtr) : null;
    mdv.classList.add('arm');
    const sync = () => { const on = seen && !D.hidden; mdv.classList.toggle('run', on); if (tour) tour(on); };
    new IntersectionObserver(es => {
      seen = es[0].isIntersecting;
      if (seen) mdv.classList.add('in');
      sync();
    }, {threshold: 0.01, rootMargin: "0px 0px 200px 0px"}).observe(mdv);
    D.addEventListener('visibilitychange', sync);
    if (matchMedia('(hover: hover) and (pointer: fine)').matches) {    /* parallax: the near devices move a little more */
      const layers = [['.mdv-lap', 6], ['.mdv-tab', 12], ['.mdv-ph', 16]].map(([s, k]) => [$(s, mdv), k]).filter(x => x[0]);
      const hero = mdv.closest('section') || mdv;
      let raf = 0, mx = 0, my = 0;
      const paint = () => { raf = 0; layers.forEach(([el, k]) => { el.style.setProperty('--px', (mx * k).toFixed(1) + 'px'); el.style.setProperty('--py', (my * k * 0.6).toFixed(1) + 'px'); }); };
      hero.addEventListener('pointermove', e => {
        const r = hero.getBoundingClientRect();
        mx = (e.clientX - r.left) / r.width - 0.5; my = (e.clientY - r.top) / r.height - 0.5;
        if (!raf) raf = requestAnimationFrame(paint);
      }, {passive: true});
      hero.addEventListener('pointerleave', () => { mx = my = 0; if (!raf) raf = requestAnimationFrame(paint); });
    }
  }

  /* ---- the demos: each plays when it scrolls into view and again the next time it comes back ---- */
  let cycle = 0;
  const play = el => {
    el.classList.remove('arm'); el.classList.add('play');
    const kind = el.dataset.demo;
    if (kind === 'card') {
      const p = $('[data-count]', el);
      if (p) count(p, 50, parseFloat(p.dataset.count), 1100, 1);
      clearInterval(cycle);
      if (!touched && wins.length > 1) {                               /* then L5, L10 and L20 take turns: the same line, recounted */
        let i = wins.findIndex(b => b.classList.contains('on'));
        cycle = setInterval(() => { if (touched || D.hidden) return; i = (i + 1) % wins.length; open(wins[i]); }, 2600);
      }
    } else if (kind === 'lines') {
      $$('li[data-from]', el).forEach(li => { const b = $('b', li); if (b) setTimeout(() => count(b, parseFloat(li.dataset.from), parseFloat(b.dataset.final || b.textContent), 900, 1), 700); });
    } else if (kind === 'slip') {
      const n = D.getElementById('ms-n'), legs = $$('.ms-leg', el).length;
      if (n) { n.textContent = '0'; for (let i = 1; i <= legs; i++) setTimeout(() => { n.textContent = String(i); }, 110 * i + 200); }
    }
  };
  const rest = el => { el.classList.remove('play'); el.classList.add('arm'); if (el.dataset.demo === 'card') clearInterval(cycle); };
  const demos = $$('[data-demo]');
  demos.forEach(el => {
    $$('.ml-t li, .ms-leg', el).forEach((li, i) => li.style.setProperty('--i', i));
    el.classList.add('arm');
  });
  const dio = new IntersectionObserver(es => es.forEach(e => {
    const on = e.target.classList.contains('play');
    if (e.isIntersecting && e.intersectionRatio >= 0.3 && !on) play(e.target);
    else if (!e.isIntersecting && on) rest(e.target);
  }), {threshold: [0, 0.3]});
  demos.forEach(el => dio.observe(el));

  /* ---- reveals of this page's own blocks ---- */
  const rv = $$('.mu-facts ul, .mu-hd, .mb, .bn-c');
  rv.forEach(el => el.classList.add('mu-rv'));
  const rio = new IntersectionObserver(es => es.forEach(e => {
    if (!e.isIntersecting) return;
    e.target.classList.add('seen'); rio.unobserve(e.target);
  }), {threshold: 0.06, rootMargin: '0px 0px -5% 0px'});
  rv.forEach(el => rio.observe(el));
})();
