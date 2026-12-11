/* Prop Grader multi-sport landing (SCOUT_LANDING_MULTI). Inlined by landing_multi.py. Its own scripts: the sport tabs of the
   saved-example board, the three-device group (one entrance, loops only while on screen, a small pointer parallax) and the
   three demos (the card's last 5 / 10 / 20 recount, the moved line, the slip). Every number is in the page already
   (server-rendered from web/v3/landing-multi.json): nothing is fetched, nothing is stored. With script off, with reduced motion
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

  /* ---- the player card: the three windows are buttons; the open one sets the sentence above them ---- */
  const say = D.getElementById('mc-say'), wins = $$('.mc-t');
  const open = (b, grow) => {
    wins.forEach(x => { const on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-pressed', on ? 'true' : 'false'); });
    const k = b.dataset.k, n = b.dataset.n, w = b.dataset.w;
    if (say) say.textContent = k + ' of the ' + (w === 'last ' + n ? w : 'last ' + n);
    const bar = $('u', b);
    if (grow && bar && !RM) {                                          /* the bar of the opened window fills again */
      const to = bar.style.transform;
      bar.style.transition = 'none'; bar.style.transform = 'scaleX(0)';
      void bar.offsetWidth;
      bar.style.transition = ''; bar.style.transform = to;
    }
  };
  let touched = false;
  wins.forEach(b => b.addEventListener('click', () => { touched = true; if (say) say.setAttribute('aria-live', 'polite'); open(b, true); }));   /* announced only when the visitor opens a window, never by the timer */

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

  /* ---- the three devices ---- */
  const mdv = D.getElementById('mdv');
  if (mdv) {
    let seen = false;
    mdv.classList.add('arm');
    const sync = () => mdv.classList.toggle('run', seen && !D.hidden);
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
      wins.forEach((b, i) => setTimeout(() => { const n = $('em', b); if (n) count(n, 0, +b.dataset.k, 600, 0); }, 250 + i * 160));
      clearInterval(cycle);
      if (!touched && wins.length > 1) {                               /* then the windows take turns: the recount */
        let i = wins.findIndex(b => b.classList.contains('on'));
        cycle = setInterval(() => { if (touched || D.hidden) return; i = (i + 1) % wins.length; open(wins[i], true); }, 2600);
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
    $$('.mc-l li, .ml-t li, .ms-leg', el).forEach((li, i) => li.style.setProperty('--i', i));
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
