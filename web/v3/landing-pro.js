/* Prop Grader landing, the 2026-12-01 upgrade pass (landing_v3.pro_enabled): the sports switcher (WAI-ARIA tabs: click, arrow
   keys, Home / End), the "how it works" steps (their scenes play in turn), the tool tiles (each plays once in view) and the
   scroll reveals of the new blocks. No fetch, no storage; every block is server-rendered in its finished frame, so with
   scripts off, with reduced motion, or without IntersectionObserver everything is shown at once and nothing moves. */
(() => {
  'use strict';
  if (!document.body.classList.contains('pro')) return;
  const $$ = (s, r) => [...(r || document).querySelectorAll(s)];
  const RM = matchMedia('(prefers-reduced-motion: reduce)').matches || !('IntersectionObserver' in window);

  /* ---- sports switcher ---- */
  const sp = document.getElementById('sp');
  if (sp) {
    const tabs = $$('[role="tab"]', sp), panels = $$('[role="tabpanel"]', sp);
    const pick = (t, focus) => {
      tabs.forEach(x => { const on = x === t; x.setAttribute('aria-selected', on ? 'true' : 'false'); x.tabIndex = on ? 0 : -1; });
      panels.forEach(p => { const on = p.id === t.getAttribute('aria-controls'); p.hidden = !on; p.classList.toggle('in', on); });
      if (focus) t.focus();
      if (t.scrollIntoView && t.parentElement.scrollWidth > t.parentElement.clientWidth) t.scrollIntoView({block: 'nearest', inline: 'center', behavior: RM ? 'auto' : 'smooth'});
    };
    tabs.forEach((t, i) => {
      t.addEventListener('click', () => pick(t, false));
      t.addEventListener('keydown', e => {
        const k = e.key, n = tabs.length;
        const j = k === 'ArrowRight' ? (i + 1) % n : k === 'ArrowLeft' ? (i + n - 1) % n : k === 'Home' ? 0 : k === 'End' ? n - 1 : -1;
        if (j < 0) return;
        e.preventDefault(); pick(tabs[j], true);
      });
    });
  }

  /* ---- how it works on phones: three dots under the swipe row say there is more to the side and which card is in view ---- */
  const hwRow = document.getElementById('hw');
  if (hwRow) {
    const cards = $$('.hw-s', hwRow), dots = document.createElement('div');
    dots.className = 'hw-dots'; dots.setAttribute('aria-hidden', 'true');
    cards.forEach((_, i) => { const d = document.createElement('i'); if (!i) d.className = 'on'; dots.appendChild(d); });
    hwRow.after(dots);
    let raf = 0;
    hwRow.addEventListener('scroll', () => {
      if (raf) return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        const mid = hwRow.scrollLeft + hwRow.clientWidth / 2;
        let best = 0, gap = Infinity;
        cards.forEach((c, i) => { const x = Math.abs(c.offsetLeft + c.offsetWidth / 2 - mid); if (x < gap) { gap = x; best = i; } });
        [...dots.children].forEach((el, i) => el.classList.toggle('on', i === best));
      });
    }, {passive: true});
  }

  /* ---- the three-device hero (phones and tablets): its loop runs only while it is on screen and the tab is in front ---- */
  const dv3 = document.getElementById('dv3');
  if (dv3 && 'IntersectionObserver' in window) {
    let seen = false;
    const sync = () => dv3.classList.toggle('run', seen && !document.hidden);
    new IntersectionObserver(es => { seen = es[0].isIntersecting; sync(); }, {threshold: 0.15}).observe(dv3);
    document.addEventListener('visibilitychange', sync);
  }

  /* ---- reveals ---- */
  const targets = $$('.pro-facts ul, .pro-hd, .hw, .tl-grid, .sp, .why-t, .why-cta');
  targets.forEach(el => el.classList.add('pro-rv'));
  if (RM) { targets.forEach(el => el.classList.add('seen', 'done')); return; }
  const io = new IntersectionObserver(es => es.forEach(e => {
    if (!e.isIntersecting) return;
    e.target.classList.add('seen'); io.unobserve(e.target);
    setTimeout(() => e.target.classList.add('done'), 1200);          /* hover transitions lose the stagger delay afterwards */
  }), {threshold: 0.08, rootMargin: '0px 0px -6% 0px'});
  targets.forEach(el => io.observe(el));

  /* ---- how it works: one step is "on" at a time and its scene plays. Side by side (wide screens) the steps take turns on a
     timer while the block is in view, and a pointer or keyboard focus holds a step; stacked (narrow screens) a step plays as
     it scrolls into view. ---- */
  const hw = document.getElementById('hw');
  if (hw) {
    const steps = $$('.hw-s', hw), wide = matchMedia('(min-width: 1101px)'), T = 3800;
    let cur = -1, timer = null, held = false, vis = false;
    hw.style.setProperty('--hw-t', T + 'ms');
    const set = n => {
      cur = n;
      steps.forEach(s => s.classList.remove('on'));
      void hw.offsetWidth;                                           /* restart the scene's animations */
      steps[n].classList.add('on');
    };
    const tick = () => { if (!held && vis && wide.matches && !document.hidden) set((cur + 1) % steps.length); };
    const run = () => { clearInterval(timer); timer = setInterval(tick, T); };
    new IntersectionObserver(es => {
      vis = es[0].isIntersecting;
      if (vis && wide.matches) { hw.classList.add('live'); set(cur < 0 ? 0 : cur); run(); } else { clearInterval(timer); timer = null; }
    }, {threshold: 0.3}).observe(hw);
    const each = new IntersectionObserver(es => es.forEach(e => {
      if (!wide.matches && e.isIntersecting) { const k = steps.indexOf(e.target); if (k !== cur) set(k); }
    }), {threshold: 0.6});
    steps.forEach((s, k) => {
      each.observe(s);
      const hold = () => { held = true; if (cur !== k) set(k); };
      const free = () => { held = false; if (timer) run(); };
      s.addEventListener('pointerenter', e => { if (e.pointerType === 'mouse') hold(); });
      s.addEventListener('pointerleave', free);
      s.addEventListener('focusin', hold);
      s.addEventListener('focusout', free);
      s.addEventListener('click', () => { if (cur !== k) set(k); if (timer) run(); });
    });
  }

  /* ---- tool tiles: each scene plays once when the tile is in view, and again under a mouse ---- */
  const tiles = $$('.tl-grid li');
  const tio = new IntersectionObserver(es => es.forEach(e => {
    if (!e.isIntersecting) return;
    e.target.classList.add('play'); e.target.dataset.at = String(performance.now()); tio.unobserve(e.target);
  }), {threshold: 0.7});
  tiles.forEach(t => tio.observe(t));
  if (matchMedia('(hover: hover) and (pointer: fine)').matches) {
    tiles.forEach(t => t.addEventListener('pointerenter', () => {
      if (!t.classList.contains('play') || performance.now() - Number(t.dataset.at || 0) < 2600) return;
      t.classList.remove('play'); void t.offsetWidth; t.classList.add('play'); t.dataset.at = String(performance.now());
    }));
  }
})();
